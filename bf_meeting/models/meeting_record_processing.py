"""Le compte rendu existe dès la prise en charge de l'enregistrement.

Entre la fin d'une rencontre et la création de son compte rendu, Odoo ne
montrait rien : 61 minutes de médiane pour une rencontre d'une heure et plus,
jusqu'à cinq heures quand la voie média du processeur a une file. Le processeur
ouvre maintenant la fiche à la mise en file, la fait avancer d'étape en étape,
et la REMPLIT SUR PLACE quand le compte rendu est prêt : même identifiant du
début à la fin.

Tant que `processing_state` est renseigné, la fiche n'est PAS un compte rendu.
Deux défenses, parce qu'un lecteur oublié traiterait, enverrait ou compterait
une fiche vide :

1. Par sa FORME, la fiche échappe aux lecteurs qu'on ne peut pas tous garder
   (scripts de l'hôte, skills, autres locataires). Elle n'a ni
   `source_filename` (le nom du fichier vit dans `processing_filename` : les
   lecteurs qui cherchent le compte rendu d'un fichier ne la trouvent pas), ni
   `source_type`, ni `report_state` (elle n'est pas un brouillon), ni projet.
   Son résumé dit en clair ce qu'elle est.
2. Par des GARDES : rien d'autre que le processeur n'écrit dessus (`write`),
   aucun geste de compte rendu ne part (`_bf_check_not_processing`), et seuls
   les gestionnaires la voient (règle `rule_meeting_record_processing`).

Ce que le processeur appelle, en XML-RPC. Chaque méthode rend une valeur
simple : une méthode qui rend None fait échouer la sérialisation APRÈS
l'écriture.

    bf_processing_open(vals)      -> id de la fiche, 0 si un vrai compte rendu
                                     porte déjà ce fichier
    bf_processing_find(fichier)   -> id de la fiche de ce fichier, 0 sinon ;
                                     n'ouvre rien
    bf_processing_stage(étape)    -> bool
    bf_processing_fill(vals)      -> bool (la fiche devient un compte rendu)
    bf_processing_fail(motif)     -> bool
    bf_processing_discard()       -> bool (enregistrement sans parole)
"""
import logging
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

_logger = logging.getLogger(__name__)

# Étapes où le traitement court encore. « failed » n'en est pas : la fiche
# attend alors un acquittement, plus rien ne viendra du processeur.
PROCESSING_RUNNING = ('queued', 'transcribing', 'correcting', 'writing')

# À poser dans tout domaine qui ne doit lire que de vrais comptes rendus.
PROCESSING_DONE = [('processing_state', '=', False)]

# Sans signe de vie depuis ce délai, le traitement est tenu pour interrompu.
# Large exprès : une fiche attend en file derrière les autres sans donner de
# nouvelles (plusieurs heures quand la file est chargée), et un échec déclaré à tort
# allume un voyant rouge pour rien.
PROCESSING_STALE_HOURS = 12

# En file, la fiche n'a aucun signe de vie à donner : le processeur ne lui parle
# qu'à la transcription. Un lot de rattrapage sur la voie média (un fichier à la
# fois) la ferait passer en échec à tort au délai ordinaire.
PROCESSING_QUEUED_STALE_HOURS = 48

PROCESSING_FIELDS = ('processing_state', 'processing_filename',
                     'processing_started', 'processing_heartbeat',
                     'processing_error')

# Ce qu'Odoo écrit de lui-même sur une fiche quand on y poste un message.
_ECRITURES_TECHNIQUES = frozenset({'message_main_attachment_id'})

PROCESSING_SUMMARY = (
    "Enregistrement en traitement : le compte rendu n'existe pas encore. "
    "Cette fiche se remplira d'elle-même à la fin du traitement.")

_REFUS_CHAMPS = ("L'état de traitement d'un compte rendu s'écrit par le "
                 "processeur de rencontres, pas à la main.")
_REFUS_EN_TRAITEMENT = (
    "« %s » est encore en traitement : le compte rendu n'existe pas encore. "
    "Attendez la fin du traitement.")
_REFUS_EN_ECHEC = (
    "Le traitement de « %s » a échoué : il n'y a pas de compte rendu. "
    "Acquittez l'échec, puis redéposez l'enregistrement.")
# Sans titre : qui tente le rattachement n'a pas toujours le droit de lire la fiche.
_REFUS_RATTACHEMENT = (
    "Ce compte rendu est encore en traitement, ou son traitement a échoué : "
    "rien ne s'y rattache tant qu'il n'existe pas.")


def _refuser_sur_une_fiche(env, meeting_ids):
    """Rien ne se rattache à une fiche en traitement, sauf par le processeur.

    Sujets, décisions, présences et tâches du processeur arrivent APRÈS le
    remplissage, sur un vrai compte rendu. Ce qu'un usager accrocherait avant
    (vue des décisions, outil d'une session, appel RPC sur un identifiant
    deviné) resterait sur le compte rendu rempli et sortirait au PDF du client.

    Lu en sudo, fiches archivées comprises : la garde ne dépend pas de ce que
    l'appelant a le droit de lire.
    """
    ids = [meeting_id for meeting_id in meeting_ids if meeting_id]
    if env.su or not ids:
        return
    if env['meeting.record'].sudo().with_context(active_test=False).search_count(
            [('id', 'in', ids), ('processing_state', '!=', False)], limit=1):
        raise UserError(_REFUS_RATTACHEMENT)


class MeetingRecord(models.Model):
    _inherit = 'meeting.record'

    processing_state = fields.Selection(
        [
            ('queued', 'En file'),
            ('transcribing', 'Transcription'),
            ('correcting', 'Correction'),
            ('writing', 'Rédaction'),
            ('failed', 'En échec'),
        ],
        string='Traitement',
        copy=False,
        index=True,
        readonly=True,
        help="Étape du traitement de l'enregistrement. Vide quand le compte "
             "rendu existe.",
    )
    processing_filename = fields.Char(
        string='Fichier en traitement',
        copy=False,
        index=True,
        readonly=True,
        help="Nom du fichier pris en charge. « Fichier source » ne le reçoit "
             "qu'à la fin du traitement.",
    )
    processing_started = fields.Datetime(
        string='Pris en charge le',
        copy=False,
        readonly=True,
    )
    processing_heartbeat = fields.Datetime(
        string='Dernier signe de vie',
        copy=False,
        readonly=True,
    )
    processing_error = fields.Char(
        string="Motif de l'échec",
        copy=False,
        readonly=True,
    )

    # ── Gardes ────────────────────────────────────────────────────────────

    @api.model
    def _bf_processing_check_caller(self):
        """Le processeur et les gestionnaires seulement."""
        if not self.env.su and not self.env.user.has_group(
                'bf_meeting.group_meeting_manager'):
            raise AccessError(_REFUS_CHAMPS)

    def _bf_check_not_processing(self):
        """Refuser un geste de compte rendu sur une fiche qui n'en est pas un."""
        for rec in self:
            if rec.processing_state == 'failed':
                raise UserError(_REFUS_EN_ECHEC % rec.display_name)
            if rec.processing_state:
                raise UserError(_REFUS_EN_TRAITEMENT % rec.display_name)

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            vals_list = [dict(vals) for vals in vals_list]
            manager = self.env.user.has_group('bf_meeting.group_meeting_manager')
            for vals in vals_list:
                if any(vals.get(f) for f in PROCESSING_FIELDS) and not manager:
                    raise AccessError(_REFUS_CHAMPS)
                # Une valeur explicite pour chaque champ réservé : un défaut de
                # contexte (`default_processing_state`) ou un `ir.default`, que
                # tout usager pose pour lui-même, passerait APRÈS une garde qui
                # ne lirait que les valeurs.
                for f in PROCESSING_FIELDS:
                    vals.setdefault(f, False)
        records = super().create(vals_list)
        if records.filtered('processing_state'):
            self._bf_processing_notify()
        self._bf_processing_retire_orphans(
            [vals.get('source_filename') for vals in vals_list
             if not vals.get('processing_state')], records.ids)
        return records

    @api.model
    def _bf_processing_retire_orphans(self, filenames, keep_ids):
        """Retirer la fiche restée à côté du compte rendu de son fichier.

        Le processeur peut créer le compte rendu sans connaître sa fiche : la
        réponse à l'ouverture s'est perdue (Odoo lent à ce moment-là), ou le
        remplissage a été refusé et le retrait qui suit n'est pas passé. Sans
        ce ménage, la fiche resterait « en traitement » puis passerait « en
        échec » à tort, à côté d'un compte rendu qui existe.

        Réservé au processeur et aux gestionnaires, comme le reste du parcours.
        """
        filenames = [name for name in filenames if name]
        if not filenames:
            return
        if not self.env.su and not self.env.user.has_group(
                'bf_meeting.group_meeting_manager'):
            return
        orphans = self.sudo().search([
            ('processing_filename', 'in', filenames),
            ('processing_state', '!=', False),
            ('id', 'not in', keep_ids),
        ])
        if not orphans:
            return
        # Ce ménage ne doit jamais coûter le compte rendu qui vient de naître.
        try:
            with self.env.cr.savepoint():
                orphans.unlink()
            _logger.info("Fiches en traitement retirées, leur compte rendu existe : %s",
                         orphans.ids)
        except Exception as exc:  # noqa: BLE001
            _logger.warning("Fiches en traitement %s non retirées : %s", orphans.ids, exc)

    def write(self, vals):
        if not self.env.su:
            if any(f in vals for f in PROCESSING_FIELDS):
                raise AccessError(_REFUS_CHAMPS)
            if set(vals) - _ECRITURES_TECHNIQUES:
                # Rien d'autre que le processeur n'écrit sur une fiche en
                # traitement : tout serait écrasé au remplissage, ou resterait
                # sur une fiche qui n'est pas un compte rendu.
                self._bf_check_not_processing()
        touche = 'processing_state' in vals or (
            'active' in vals and any(self.sudo().exists().mapped('processing_state')))
        res = super().write(vals)
        if touche:
            self._bf_processing_notify()
        return res

    def copy(self, default=None):
        # Une fiche en traitement n'a rien à dupliquer : la copie serait un
        # compte rendu sans état, au résumé d'attente.
        self._bf_check_not_processing()
        return super().copy(default)

    def unlink(self):
        # En sudo et sur ce qui existe encore : supprimer un identifiant déjà
        # supprimé ne levait rien, et cette lecture ne doit rien y changer.
        touche = any(self.sudo().exists().mapped('processing_state'))
        res = super().unlink()
        if touche:
            self._bf_processing_notify()
        return res

    # ── Ce que le processeur appelle ──────────────────────────────────────

    @api.model
    def bf_processing_open(self, vals):
        """Ouvrir la fiche d'un fichier pris en charge, ou reprendre la sienne.

        Un traitement tué en plein vol (recréation du conteneur) repart du
        même fichier : il reprend sa fiche au lieu d'en ouvrir une seconde.
        Rend 0 quand un vrai compte rendu porte déjà ce fichier : la garde
        anti-doublon du processeur tranchera à la fin, comme avant.
        """
        self._bf_processing_check_caller()
        filename = (vals.get('filename') or '').strip()
        if not filename:
            return 0
        now = fields.Datetime.now()
        ghost = self.search([
            ('processing_filename', '=', filename),
            ('processing_state', '!=', False),
        ], order='id desc', limit=1)
        if ghost:
            ghost.sudo().write({
                'processing_state': 'queued',
                'processing_heartbeat': now,
                'processing_error': False,
            })
            return ghost.id
        if self.search_count([('source_filename', '=', filename)], limit=1):
            return 0
        title = (vals.get('title') or '').strip() or filename
        record_vals = {
            # Titre posé tel quel : le calcul y accolerait le jour UTC de la
            # prise en charge, qui est le lendemain pour une rencontre du soir.
            # Le remplissage le remet à vide, et le calcul reprend.
            'name': title,
            'room_name': title,
            # La date réelle n'est connue qu'à la fin (calendrier, nom du
            # fichier) : en attendant, l'heure de prise en charge tient la
            # fiche en tête de liste et dans le filtre « Ce mois ».
            'date': now,
            'summary': PROCESSING_SUMMARY,
            # Ni brouillon, ni fichier source, ni projet : voir l'en-tête.
            'report_state': False,
            'processing_state': 'queued',
            'processing_filename': filename,
            'processing_started': now,
            'processing_heartbeat': now,
        }
        meeting_type = vals.get('meeting_type')
        if meeting_type in dict(self._fields['meeting_type'].selection):
            record_vals['meeting_type'] = meeting_type
        return self.create(record_vals).id

    @api.model
    def bf_processing_find(self, filename):
        """L'identifiant de la fiche en traitement d'un fichier, ou 0. N'ouvre rien.

        Pour le processeur qui doit fermer une fiche sans la connaître : sa
        réponse à l'ouverture s'est perdue, et le fichier sort du pipeline
        (sans parole, en échec) avant qu'une étape l'ait retrouvée.
        """
        self._bf_processing_check_caller()
        filename = (filename or '').strip()
        if not filename:
            return 0
        return self.search([
            ('processing_filename', '=', filename),
            ('processing_state', '!=', False),
        ], order='id desc', limit=1).id or 0

    def _bf_processing_ghosts(self):
        """Les fiches encore en traitement, lues avec les droits de l'appelant.

        Une fiche acquittée (archivée) n'en est plus : un signe de vie tardif
        la remettrait « en traitement » hors des listes et du voyant.
        """
        self._bf_processing_check_caller()
        return self.exists().filtered(lambda r: r.active and r.processing_state)

    def bf_processing_stage(self, stage):
        """Faire avancer la fiche. Sans effet sur un vrai compte rendu."""
        if stage not in PROCESSING_RUNNING:
            raise UserError("Étape de traitement inconnue : %s" % stage)
        # Une fiche déclarée interrompue qui donne un signe de vie repart :
        # le processeur est la source, pas le délai du cron.
        todo = self._bf_processing_ghosts()
        if todo:
            todo.sudo().write({
                'processing_state': stage,
                'processing_heartbeat': fields.Datetime.now(),
                'processing_error': False,
            })
        return bool(todo)

    def bf_processing_fail(self, error):
        """Déclarer l'échec. Sans effet sur une fiche déjà remplie."""
        todo = self._bf_processing_ghosts()
        if todo:
            todo.sudo().write({
                'processing_state': 'failed',
                'processing_heartbeat': fields.Datetime.now(),
                'processing_error': (error or 'Motif inconnu')[:500],
            })
        return bool(todo)

    def bf_processing_discard(self):
        """Retirer la fiche d'un enregistrement sans parole.

        Elle n'a jamais rien porté : c'est la seule suppression du parcours.
        Un vrai compte rendu n'est jamais retiré par ici.
        """
        self._bf_processing_check_caller()
        todo = self.with_context(active_test=False).exists().filtered(
            'processing_state')
        if todo:
            todo.sudo().unlink()
        return bool(todo)

    def bf_processing_fill(self, vals):
        """Remplir la fiche sur place : elle devient le compte rendu.

        Deux écritures dans la même transaction. La première, en sudo et sur
        les seuls champs de traitement, rend la fiche à l'état de compte rendu.
        La seconde pose le contenu avec les droits et les gardes de
        l'appelant, comme une création : rien de ce que le processeur envoie
        n'est écrit en sudo. Si elle lève, tout est annulé et la fiche reste
        en traitement.

        Refait ce que `create()` fait d'un compte rendu neuf et que `write()`
        ne refait pas seul : l'état « Brouillon », la préférence d'échange de
        la société du projet, et le titre (un calcul qui garde ce qu'il
        trouve : sans remise à vide, le titre de la fiche, « fichier, jour de
        la prise en charge », resterait sur le compte rendu). Société et
        destinataires par défaut suivent le projet dans `write()`.

        Le suivi des champs est écarté pour la transaction, comme Odoo le fait
        à toute création (`_track_discard`) : c'est la naissance du contenu,
        pas une modification. Le contexte `mail_notrack` ne suffirait pas :
        chaque écriture relève les valeurs de départ de TOUS les champs suivis,
        celle qui rend la fiche à l'état de compte rendu comprise.

        Rend False si la fiche n'est plus en traitement (remplie, archivée ou
        retirée entre-temps) : le processeur crée alors un compte rendu neuf.
        """
        self._bf_processing_check_caller()
        record = self.exists()
        if len(record) != 1 or not record.active \
                or record.processing_state not in PROCESSING_RUNNING:
            return False
        vals = dict(vals)
        for reserved in PROCESSING_FIELDS:
            vals.pop(reserved, None)
        vals.setdefault('report_state', 'draft')
        vals.setdefault('summary', False)
        if 'exchange_include_json' not in vals:
            company_id = record._bf_project_company(vals.get('project_id'))
            company = self.env['res.company'].browse(company_id) \
                if company_id else self.env.company
            # sudo : même raison que dans `create()`, la société est celle du
            # projet et le processeur n'en est pas toujours membre.
            vals['exchange_include_json'] = bool(company.sudo().meeting_exchange_default)
        if vals.get('lang') and 'lang_manual' not in vals:
            # `create()` fige toute langue fournie. `write()` ne la fige que si
            # elle diffère de la règle à cet instant : égale à la règle au
            # remplissage, elle redeviendrait suiveuse et basculerait au premier
            # changement de projet ou de destinataire, sur un contenu rédigé
            # dans la langue détectée.
            vals['lang_manual'] = True
        reset = {
            'processing_state': False,
            'processing_error': False,
            'processing_heartbeat': fields.Datetime.now(),
        }
        if 'name' not in vals:
            reset['name'] = False
        record._track_discard()
        record.sudo().write(reset)
        record.write(vals)
        self._bf_processing_retire_orphans([vals.get('source_filename')], record.ids)
        if not record.name:
            # Ni titre, ni salon, ni date dans les valeurs : le calcul n'a pas
            # été déclenché par l'écriture.
            self.env.add_to_compute(self._fields['name'], record)
        return True

    # ── Ce que l'usager voit et fait ──────────────────────────────────────

    def action_processing_acknowledge(self):
        """Acquitter un échec : la fiche est archivée, le voyant s'éteint.

        Archivée et non supprimée : le motif reste lisible dans les archives.
        Une fiche archivée ne retient plus son fichier, qui peut être redéposé.
        """
        self._bf_processing_check_caller()
        failed = self.filtered(lambda r: r.processing_state == 'failed')
        if not failed or failed != self:
            raise UserError("Seule une fiche dont le traitement a échoué s'acquitte.")
        failed.sudo().write({'active': False})
        return True

    @api.model
    def bf_processing_counts(self):
        """Ce que la pastille du menu affiche, avec les droits de l'usager."""
        if not self.env.user.has_group('bf_meeting.group_meeting_user'):
            return {'running': 0, 'failed': 0}
        return {
            'running': self.search_count(
                [('processing_state', 'in', PROCESSING_RUNNING)]),
            'failed': self.search_count([('processing_state', '=', 'failed')]),
        }

    @api.model
    def _bf_processing_notify(self):
        """Dire aux navigateurs de recompter. Jamais bloquant."""
        try:
            group = self.env.ref('bf_meeting.group_meeting_manager',
                                 raise_if_not_found=False)
            if group:
                group.sudo()._bus_send('bf_meeting.processing', {})
        except Exception as exc:  # noqa: BLE001 - un avis d'affichage, rien de plus
            _logger.warning("Avis de traitement non diffusé : %s", exc)

    @api.model
    def _cron_bf_processing_stale(self):
        """Passer en échec les traitements sans signe de vie.

        Un voyant doit toujours pouvoir s'éteindre : un traitement tué sans
        que le fichier reparte laisserait sinon une fiche « en traitement »
        pour toujours, que personne ne pourrait acquitter.
        """
        now = fields.Datetime.now()
        en_file = ('queued',)
        en_cours = tuple(s for s in PROCESSING_RUNNING if s not in en_file)
        for states, hours in ((en_cours, PROCESSING_STALE_HOURS),
                              (en_file, PROCESSING_QUEUED_STALE_HOURS)):
            stale = self.sudo().search([
                ('processing_state', 'in', states),
                ('processing_heartbeat', '<', now - timedelta(hours=hours)),
            ])
            if stale:
                stale.write({
                    'processing_state': 'failed',
                    'processing_error': (
                        "Interrompu : aucun signe de vie du traitement depuis "
                        "%d heures." % hours),
                })
                _logger.warning("Traitements tenus pour interrompus : %s", stale.ids)
        return True

    # ── Aucun geste de compte rendu sur une fiche en traitement ───────────
    # Posés à l'ENTRÉE de chaque geste : la garde de `write()` arriverait
    # après l'envoi du courriel ou le lancement de la passe de Gen.

    def action_set_reviewed(self):
        self._bf_check_not_processing()
        return super().action_set_reviewed()

    def action_send_report(self):
        self._bf_check_not_processing()
        return super().action_send_report()

    def action_send_report_direct(self):
        self._bf_check_not_processing()
        return super().action_send_report_direct()

    def action_send_report_auto(self):
        self._bf_check_not_processing()
        return super().action_send_report_auto()

    def action_mark_report_sent_manually(self):
        self._bf_check_not_processing()
        return super().action_mark_report_sent_manually()

    def action_open_refine_wizard(self):
        self._bf_check_not_processing()
        return super().action_open_refine_wizard()

    def action_refine_meeting(self, instructions=None):
        self._bf_check_not_processing()
        return super().action_refine_meeting(instructions=instructions)

    def action_auto_refine(self):
        self._bf_check_not_processing()
        return super().action_auto_refine()

    def _bf_launch_refine(self, instructions, queued_message, auto=False):
        self._bf_check_not_processing()
        return super()._bf_launch_refine(instructions, queued_message, auto=auto)

    def action_import_attendance(self):
        self._bf_check_not_processing()
        return super().action_import_attendance()

    def _bf_exchange_attachment(self):
        self._bf_check_not_processing()
        return super()._bf_exchange_attachment()

    def _get_report_data(self):
        self._bf_check_not_processing()
        return super()._get_report_data()
