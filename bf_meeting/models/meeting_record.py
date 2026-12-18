import json
import logging
import re
import threading
import unicodedata
from collections import Counter
from datetime import timedelta

from html import unescape as _unescape

from markupsafe import Markup, escape

from odoo import SUPERUSER_ID, api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.service.model import PG_CONCURRENCY_EXCEPTIONS_TO_RETRY

from odoo.addons.bf_ai_bridge.tools import transport

from .linkify import linkify_text

_logger = logging.getLogger(__name__)

# Valeurs d'envoi des courriels d'ordre du jour et de compte rendu partis par
# `mail.template.send_mail()` : le `mail.mail` est gardé après l'envoi, sinon
# son `mail.message`, et avec lui le Message-Id auquel une réponse se
# rattache, disparaît. Lu seulement : `send_mail_batch` le recopie.
KEEP_SENT_MAIL = {'auto_delete': False}

# L'étape où le raffinement des comptes rendus range la tâche qui porte la rencontre
# (temps de la séance) : jamais un élément d'action.
MEETING_REPORT_STAGE = 'Comptes rendus de rencontres'

# Seuil AA du grand texte : la sur-ligne de bannière est en 8 pt gras espacé,
# donc ce seuil-là et pas 4,5:1.
_SEUIL_SUR_FOND_SOMBRE = 3.0


def _lecteurs_externes(record):
    """Les personnes HORS de la maison qui lisent le document.

    Une personne est de la maison si elle a un compte interne (actif ou non)
    ou si c'est la fiche d'une société de la base. L'organisateur, ses
    collègues et la société elle-même ne disent rien de la langue du client.
    """
    partenaires = record.sudo()._bf_lecteurs()
    societes = record.env['res.company'].sudo().search([]).partner_id
    return partenaires.filtered(
        lambda p: p not in societes and not p.with_context(active_test=False)
        .user_ids.filtered(lambda u: not u.share))


def _langue_des_lecteurs(record, actives):
    """La langue des lecteurs externes, ou False s'ils n'en disent rien.

    Règle du 2026-10-16 : s'ils ont tous la même
    langue, on la prend ; s'ils sont mélangés, on prend l'anglais. « La même
    langue » se juge à la langue, pas au code : en_CA et en_US sont unanimes,
    et on retient alors le code le plus fréquent parmi eux. Un lecteur sans
    langue, ou dont la langue n'est pas active ici, ne compte pas.
    """
    codes = [p.lang for p in _lecteurs_externes(record) if p.lang in actives]
    if not codes:
        return False
    if len({code.split('_')[0] for code in codes}) == 1:
        return Counter(codes).most_common(1)[0][0]
    anglais = [code for code in codes if code.startswith('en')]
    if anglais:
        return Counter(anglais).most_common(1)[0][0]
    for code in ['en_US'] + [a for a in actives if a.startswith('en')]:
        if code in actives:
            return code
    return False


def _langue_automatique(record):
    """La langue que le document prend tant qu'on ne l'a pas choisie à la main.

    Dans l'ordre : celle du client du projet, celle des lecteurs externes
    (`_langue_des_lecteurs`), celle de l'organisateur (sinon de qui a créé la
    fiche), celle de la société, puis la première langue active. Chaque
    candidate n'est retenue que si elle est active dans la base.

    ⚠️ Pas la langue de qui MODIFIE : la langue se recalcule à chaque
    changement de lecteurs, et un collègue à l'interface anglaise (ou l'usager
    de l'API) qui ajoute un participant ferait basculer un document interne.
    Seule une fiche neuve, sans organisateur, prend la langue de qui la crée.

    ⚠️ Jamais une langue écrite en dur : le repli `fr_CA` d'avant levait
    « Invalid language code » à l'envoi sur toute base sans fr_CA.
    """
    actives = [code for code, _nom in record.env['res.lang'].get_installed()]
    if record.partner_id.lang in actives:
        return record.partner_id.lang
    lecteurs = _langue_des_lecteurs(record, actives)
    if lecteurs:
        return lecteurs
    societe = record.sudo().company_id or record.env.company
    origine = record._origin
    personne = record.sudo().organizer_id or (origine.sudo().create_uid if origine.id else False)
    candidats = [personne.lang] if personne else []
    if not origine.id:
        candidats.append(record.env.lang or record.env.user.lang)
    for code in candidats + [societe.partner_id.lang]:
        if code and code in actives:
            return code
    return actives[0] if actives else 'en_US'


def _langue_de_repli(record):
    """La langue d'envoi : celle de la fiche si elle est active, sinon la
    langue automatique (`_langue_automatique`)."""
    actives = [code for code, _nom in record.env['res.lang'].get_installed()]
    if record.lang and record.lang in actives:
        return record.lang
    return _langue_automatique(record)


def _rgb(hexa: str) -> tuple:
    h = (hexa or '').lstrip('#')
    if len(h) == 3:
        h = ''.join(c * 2 for c in h)
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def _luminance(rgb: tuple) -> float:
    canaux = []
    for valeur in rgb:
        v = valeur / 255
        canaux.append(v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4)
    return 0.2126 * canaux[0] + 0.7152 * canaux[1] + 0.0722 * canaux[2]


def _contraste(a: str, b: str) -> float:
    la, lb = _luminance(_rgb(a)), _luminance(_rgb(b))
    haut, bas = max(la, lb), min(la, lb)
    return (haut + 0.05) / (bas + 0.05)


def _eclaircir_jusquau_contraste(couleur: str, fond: str,
                                 seuil: float = _SEUIL_SUR_FOND_SOMBRE) -> str:
    """Éclaircir `couleur` vers le blanc jusqu'à atteindre `seuil` contre `fond`.

    Pendant exact de `assombrir_pour_texte_blanc` de bluefox_branding, qui,
    lui, résout le cas inverse (texte blanc sur un fond de marque trop pâle).
    Rendu inchangé si le contraste est déjà suffisant.
    """
    if _contraste(couleur, fond) >= seuil:
        return couleur if couleur.startswith('#') else f'#{couleur}'
    r, v, b = _rgb(couleur)
    for pas in range(1, 21):          # 20 pas de 5 % vers le blanc
        facteur = pas / 20
        melange = tuple(round(c + (255 - c) * facteur) for c in (r, v, b))
        candidat = '#%02X%02X%02X' % melange
        if _contraste(candidat, fond) >= seuil:
            return candidat
    return '#FFFFFF'                  # dernier recours : toujours lisible

# Ceiling on the free-text instructions collected by meeting.refine.wizard.
# They are pasted into the `claude -p` prompt, so an unbounded field would
# crowd out the skill body itself.
_MAX_REFINE_INSTRUCTIONS = 4000

# Ceiling on the status detail stored in `refine_message`: it is written by
# remote callers (bridge, meeting-processor) and only ever shown as one line.
_MAX_REFINE_MESSAGE = 500

# Au-delà de ce délai sans signal, une passe « en cours » est réputée perdue
# (voir `_compute_refine_in_progress`). Défaut aligné sur le plafond du pont
# (REFINE_TIMEOUT = 1 800 s) plus une marge ; surchargeable par le paramètre
# système `bf_meeting.refine_stale_minutes`. L'ancien défaut de 20 min datait
# d'un plafond de 900 s : les passes mesurées vont jusqu'à 24 min, et le bouton
# revenait avant la fin de la passe.
_REFINE_STALE_MINUTES = 35


def _refine_cutoff(env):
    """Avant cette heure, une passe « en cours » est réputée perdue."""
    try:
        ceiling = int(env['ir.config_parameter'].sudo().get_param(
            'bf_meeting.refine_stale_minutes', _REFINE_STALE_MINUTES))
    except (TypeError, ValueError):
        ceiling = _REFINE_STALE_MINUTES
    return fields.Datetime.now() - timedelta(minutes=ceiling)


def _search_refine_in_progress(env, operator, value):
    """Le domaine de `refine_in_progress`, partagé par le compte rendu et l'OdJ.

    Sans lui, Odoo ne savait pas chercher ce champ calculé : il journalisait
    un avertissement et rendait TOUTE la table, pour une seule passe en cours.
    """
    if operator not in ('=', '!=') or not isinstance(value, bool):
        raise UserError("Recherche non prise en charge sur « en cours ».")
    en_cours = [('refine_state', '=', 'queued'),
                ('refine_date', '>', _refine_cutoff(env))]
    if (operator == '=') == value:
        return en_cours
    return ['|', ('refine_state', '!=', 'queued'),
            '|', ('refine_date', '=', False),
            ('refine_date', '<=', _refine_cutoff(env))]

_REFINE_AUTO_REFUS = "Le drapeau de passe automatique ne s'écrit pas à la main."
_REFINE_ETAT_REFUS = ("L'état du raffinement s'écrit par le pont de Gen, le "
                      "meeting-processor ou un gestionnaire des rencontres.")


def _format_meeting_date_display(record):
    """Format record.date with the client's tz first and the originator's tz
    second, rendered in smaller muted characters, when they differ. Returns
    Markup so the styling survives QWeb ``t-out`` rendering (PDF report and
    mail template). record must expose date, partner_id, organizer_id,
    create_uid.

    Timezone resolution, conversion and city labelling live in the shared
    ``bf.timezone`` helper (module ``bf_timezone``)."""
    if not record.date:
        return ''
    tz_helper = record.env['bf.timezone']
    default_tz = tz_helper.default_tz()
    client_tz_name = (record.partner_id.tz if record.partner_id else None) \
        or default_tz
    organizer = record.organizer_id or record.create_uid
    originator_tz_name = (organizer.tz if organizer else None) \
        or default_tz
    fmt = "%Y-%m-%d %H:%M %Z"
    primary = tz_helper.to_tz(record.date, client_tz_name).strftime(fmt)
    if not originator_tz_name or originator_tz_name == client_tz_name:
        return escape(primary)
    secondary = tz_helper.to_tz(record.date, originator_tz_name).strftime(fmt)
    # Client time first (normal); originator time second, smaller and muted.
    # Le séparateur suit la langue du lecteur (« Auckland : » en français,
    # « Auckland: » en anglais) : `record` arrive épinglé dans cette langue.
    second = record.env._('%(city)s: %(time)s', city=tz_helper.tz_city(originator_tz_name),
                          time=secondary)
    return Markup(
        '%s <span style="font-size:0.82em;color:#9CA3AF;">(%s)</span>'
    ) % (primary, second)


class MeetingRecord(models.Model):
    """Compte rendu structuré d'une réunion."""
    _name = 'meeting.record'
    _description = 'Compte rendu de réunion'
    _inherit = ['mail.thread', 'mail.activity.mixin', 'bf.meeting.document.mixin',
                'bf.meeting.lang.mixin', 'bf.meeting.link.mixin']
    _order = 'date desc, id desc'
    # Documents envoyés avec le compte rendu : ceux d'après la rencontre.
    _bf_shared_windows = ('always', 'post', 'custom')

    name = fields.Char(
        string='Titre',
        compute='_compute_name',
        store=True,
        readonly=False,
    )
    project_id = fields.Many2one(
        'project.project',
        string='Projet',
        index=True,
        tracking=True,
    )
    company_id = fields.Many2one(
        'res.company',
        string='Société',
        default=lambda self: self.env.company,
    )
    partner_id = fields.Many2one(
        'res.partner',
        string='Client',
        related='project_id.partner_id',
        store=True,
        readonly=True,
    )
    date = fields.Datetime(
        string='Date',
        required=True,
        default=fields.Datetime.now,
        tracking=True,
    )
    duration_minutes = fields.Integer(
        string='Durée (minutes)',
    )
    room_name = fields.Char(
        string='Salon / Titre',
        tracking=True,
    )
    location = fields.Char(
        string='Lieu',
    )
    # Le lien de la visio, à part du lieu comme sur `calendar.event` : calcul
    # et règles dans `bf.meeting.link.mixin`.
    videocall_location = fields.Char(
        string='Lien de visio',
        compute='_compute_videocall_location',
        store=True,
        readonly=False,
        # Un champ calculé ne se recopie pas par défaut : « Dupliquer » une fiche
        # sans rencontre perdait son lien, que l'ancien lieu emportait.
        copy=True,
    )
    meeting_type = fields.Selection(
        [
            ('in_person', 'Présentiel'),
            ('video', 'Visio'),
            ('phone', 'Téléphonique'),
            ('hybrid', 'Hybride'),
            ('async', 'Asynchrone'),
        ],
        string='Mode',
        default='video',
        required=True,
        index=True,
        tracking=True,
        help='Mode de la rencontre. Visio par défaut (cas dominant via Noota). '
             'Téléphonique permet de lier un appel archivé via le module pont.',
    )
    meeting_type_icon = fields.Char(
        string='Icône mode',
        compute='_compute_meeting_type_icon',
        store=True,
        help='Glyphe unicode représentant le mode — utilisé en list/kanban.',
    )
    lang = fields.Selection(
        lambda self: self.env['res.lang'].get_installed(),
        string='Langue',
        compute='_compute_lang',
        store=True,
        readonly=False,
        help="Langue du compte rendu : pilote la langue du rapport PDF et du "
             "courriel d'envoi. Initialisée depuis la langue du client.",
    )

    @api.depends('meeting_type')
    def _compute_meeting_type_icon(self):
        glyphs = {
            'in_person': '👥',
            'video': '🎥',
            'phone': '📞',
            'hybrid': '🔀',
            'async': '💬',
        }
        for rec in self:
            rec.meeting_type_icon = glyphs.get(rec.meeting_type, '')

    @api.depends('partner_id', 'attendance_ids.partner_id', 'participant_ids',
                 'report_recipient_ids', 'lang_manual')
    def _compute_lang(self):
        for rec in self:
            # Envoyé : la langue reste celle que les destinataires ont reçue
            # (le portail régénère le PDF à la lecture).
            if rec.lang and (rec.lang_manual or rec.report_state == 'sent'):
                continue
            rec.lang = _langue_automatique(rec)

    _BF_CHAMPS_LANGUE = ('project_id', 'partner_id', 'attendance_ids', 'participant_ids',
                         'report_recipient_ids')

    def _bf_lecteurs(self):
        self.ensure_one()
        return (self.attendance_ids.partner_id | self.participant_ids
                | self.report_recipient_ids)

    def _bf_langue_envoi(self):
        """La langue que lisent les gabarits de courriel et les rapports."""
        self.ensure_one()
        return _langue_de_repli(self)

    def _bf_nom_fichier_pdf(self):
        """Nom du PDF, dans la langue d'envoi (`print_report_name`)."""
        self.ensure_one()
        env = self.with_context(lang=self._bf_langue_envoi()).env
        return env._(
            'Minutes_%(name)s_%(date)s',
            name=(self.room_name or '').replace(' ', '_') or env._('meeting'),
            date=self.date.strftime('%Y-%m-%d') if self.date else 'draft')
    series_name = fields.Char(
        string='Série',
        help='Nom de la série récurrente (ex. Comité de direction mensuel)',
        index=True,
    )
    organizer_id = fields.Many2one(
        'res.users',
        string='Organisateur',
    )
    # DEPRECATED (v18.0.3.38.0): the participant list on the report is now
    # driven exclusively by `attendance_ids` (Présences). This field is kept
    # only so historical records still render via the template fallback; it is
    # no longer surfaced in the UI nor populated for new records.
    participant_ids = fields.Many2many(
        'res.partner',
        'meeting_record_participant_rel',
        'meeting_id',
        'partner_id',
        string='Participants (obsolète)',
    )
    invited_ids = fields.Many2many(
        'res.partner',
        'meeting_record_invited_rel',
        'meeting_id',
        'partner_id',
        string='Invités',
    )

    # Content
    summary = fields.Text(
        string='Résumé exécutif',
    )
    structured_notes_json = fields.Text(
        string='Notes structurées (JSON)',
    )
    notes_html = fields.Html(
        string='Notes',
        compute='_compute_notes_html',
        store=True,
        sanitize_style=True,
    )
    verbatim = fields.Text(
        string='Transcription brute',
    )
    verbatim_html = fields.Html(
        string='Transcription HTML',
        sanitize_style=True,
    )
    open_questions_html = fields.Html(
        string='Questions ouvertes',
        compute='_compute_notes_html',
        store=True,
        sanitize_style=True,
    )

    # Relations
    decision_ids = fields.One2many(
        'meeting.decision',
        'meeting_id',
        string='Décisions',
    )
    topic_ids = fields.One2many(
        'meeting.topic',
        'meeting_id',
        string='Sujets',
    )
    task_ids = fields.One2many(
        'project.task',
        'meeting_id',
        string="Éléments d'action",
    )
    # Les tâches qui existaient AVANT la rencontre et dont elle a parlé.
    # `task_ids` ne peut pas les porter : c'est l'inverse de
    # `project.task.meeting_id`, un champ unique, et l'écrire arracherait la
    # tâche au compte rendu de la rencontre qui l'a créée (mesuré : un appel a
    # « volé » une tâche de mars au compte rendu qui l'avait créée). Le
    # meeting-processor les pose quand il verse une action dans une tâche
    # ouverte au lieu d'en créer une neuve.
    discussed_task_ids = fields.Many2many(
        'project.task',
        'meeting_record_discussed_task_rel',
        'meeting_id',
        'task_id',
        string="Tâches existantes discutées",
        help="Tâches déjà ouvertes avant la rencontre, dont la rencontre a parlé. "
             "Elles figurent au compte rendu (PDF, courriel, portail) à côté des "
             "éléments d'action créés par la rencontre.",
    )
    task_count = fields.Integer(
        string='Nombre de tâches',
        compute='_compute_task_count',
    )
    knowledge_item_ids = fields.Many2many(
        'project.knowledge.item',
        'meeting_record_knowledge_item_rel',
        'meeting_id',
        'knowledge_item_id',
        string='Éléments de matrice',
    )
    knowledge_item_count = fields.Integer(
        string='Éléments de matrice',
        compute='_compute_knowledge_item_count',
    )

    # Report
    report_state = fields.Selection([
        ('draft', 'Brouillon'),
        ('reviewed', 'Révisé'),
        ('sent', 'Envoyé'),
    ], string='État du rapport', default='draft', tracking=True)
    report_sent_date = fields.Datetime(
        string="Date d'envoi",
        readonly=True,
    )
    report_sent_manually = fields.Boolean(
        string='Envoi déclaré à la main',
        readonly=True,
        copy=False,
        tracking=True,
        help="Le compte rendu a été transmis hors Odoo (client de messagerie, "
             "clavardage, remise en personne) et l'envoi a été déclaré ici : "
             "aucun courriel n'est parti du système.",
    )
    review_notes = fields.Text(
        string='Notes de révision',
        help='Observations de la révision automatique ou manuelle du compte rendu.',
    )
    report_recipient_ids = fields.Many2many(
        'res.partner',
        'meeting_record_recipient_rel',
        'meeting_id',
        'partner_id',
        string='Destinataires',
    )
    partner_to_ids = fields.Char(
        string='IDs destinataires (technique)',
        compute='_compute_partner_to_ids',
        help="Utilisé par le modèle d'email, contourne la sandbox Jinja d'Odoo 18 qui refuse .mapped/.ids sur les recordsets.",
    )

    @api.depends('report_recipient_ids')
    def _compute_partner_to_ids(self):
        # Recipients come ONLY from « Destinataires ». No participant fallback:
        # auto-filling caused accidental sends to clients (cf. action_send_report_direct).
        for rec in self:
            rec.partner_to_ids = ','.join(str(pid) for pid in rec.report_recipient_ids.ids)

    # Échange entre locataires Symbifox
    exchange_include_json = fields.Boolean(
        string='Joindre la copie lisible par la machine',
        # 🔴 Défaut CONSTANT, et c'est délibéré. Un `default=lambda self:
        # self.env.company.meeting_exchange_default` fait lire `res_company`
        # au moment où Odoo pose la colonne sur les lignes EXISTANTES, et à
        # cet instant la colonne de `res.company` livrée par ce même module
        # n'existe pas encore : `column res_company.meeting_exchange_default
        # does not exist`, registre refusé, mise à jour avortée. Invisible sur
        # une base neuve, où la table est vide et où aucun défaut n'est calculé.
        # La préférence de société est appliquée dans `create` à la place.
        default=False,
        copy=False,
        help="Joint au courriel du compte rendu un fichier .json portant "
             "exactement ce que montre le PDF. Un destinataire qui a lui aussi "
             "Symbifox peut le reprendre dans ses propres Rencontres sans "
             "retaper. Il ne contient ni transcription, ni notes de révision, "
             "ni pièce jointe.",
    )
    exchange_source_ref = fields.Char(
        string="Provenance de l'échange",
        readonly=True,
        copy=False,
        index=True,
        help="Base et identifiant d'origine d'un compte rendu repris d'un "
             "autre locataire. Vide pour un compte rendu rédigé ici.",
    )
    exchange_received_html = fields.Html(
        string='Copie reçue',
        readonly=True,
        copy=False,
        sanitize=False,
        help="Provenance de la copie, et ce que le modèle local n'a pas su "
             "reprendre : éléments d'action et participants non appariés.",
    )

    # Raffinement GenFox (/refine-meeting)
    # L'ordre du jour porte le même indicateur (`meeting.agenda.refine_state`).
    # Ici il est indispensable : côté compte rendu, le pont rend la main DÈS le
    # lancement (fire-and-forget, plusieurs minutes de traitement derrière), donc
    # « la demande est partie » ne dit rien de l'état réel de la passe. Chaque
    # lanceur — bouton Odoo, pont Claude, meeting-processor — écrit son
    # avancement ici via `set_refine_state`.
    refine_state = fields.Selection([
        ('none', 'Non lancé'),
        ('queued', 'En cours'),
        ('done', 'Terminé'),
        ('error', 'Erreur'),
    ], string='Raffinement Gen', default='none', readonly=True, copy=False,
        help="Avancement de la dernière passe /refine-meeting sur ce compte "
             "rendu.")
    refine_date = fields.Datetime(
        string='Raffinement — dernier signal',
        readonly=True,
        copy=False,
        help="Horodatage du dernier changement d'état du raffinement.",
    )
    refine_message = fields.Char(
        string='Raffinement — détail',
        readonly=True,
        copy=False,
        help="Message rendu par le lanceur : cause de l'erreur, modèle "
             "utilisé, etc.",
    )
    refine_in_progress = fields.Boolean(
        string='Raffinement en cours',
        compute='_compute_refine_in_progress',
        search='_search_refine_in_progress',
        help="Vrai seulement pendant la fenêtre où la passe peut encore "
             "aboutir.",
    )
    refine_auto = fields.Boolean(
        string='Raffinement automatique en attente de résultat',
        readonly=True,
        copy=False,
        help="Vrai entre le lancement d'une passe automatique et son dernier "
             "signal. C'est ce qui dit, à la fin de la passe, qu'il faut "
             "aviser l'organisateur.",
    )

    @api.depends('refine_state', 'refine_date')
    def _compute_refine_in_progress(self):
        """« En cours » n'est vrai que dans la fenêtre où la passe peut encore
        rendre un résultat.

        Sans cette borne, un raffinement tué en vol (plafond du pont, recreate du
        conteneur, redémarrage d'Odoo) laisserait l'état à « En cours » pour
        toujours — et le bouton caché avec lui, rendant le compte rendu
        irraffinable sans passer par la base.
        """
        cutoff = _refine_cutoff(self.env)
        for rec in self:
            rec.refine_in_progress = bool(
                rec.refine_state == 'queued'
                and rec.refine_date
                and rec.refine_date > cutoff
            )

    def _search_refine_in_progress(self, operator, value):
        return _search_refine_in_progress(self.env, operator, value)

    def set_refine_state(self, state, message=''):
        """Journaliser l'avancement du raffinement.

        Méthode publique : les appelants sont des services (pont de Gen,
        meeting-processor) qui écrivent par XML-RPC avec leur propre compte.
        L'écriture de l'état est réservée aux gestionnaires des rencontres et
        au sudo (`_bf_check_refine_fields`). Renvoie False au lieu de lever sur
        un état inconnu : un appelant distant ne doit jamais faire échouer sa
        passe sur un souci d'affichage.
        """
        if state not in dict(self._fields['refine_state'].selection):
            _logger.warning("set_refine_state : état inconnu %r", state)
            return False
        self.write({
            'refine_state': state,
            'refine_date': fields.Datetime.now(),
            'refine_message': (message or '').strip()[:_MAX_REFINE_MESSAGE] or False,
        })
        # L'avis part au nom du compte système. Seul un appelant de confiance
        # arrive ici : l'écriture ci-dessus est réservée aux gestionnaires et
        # au sudo (`_bf_check_refine_fields`), et le pont, le processeur et le
        # fil d'Odoo sont gestionnaires, le cron en sudo.
        if state in ('done', 'error'):
            self.filtered('refine_auto')._bf_notify_auto_refine_outcome()
        return True

    def _bf_notify_auto_refine_outcome(self):
        """Aviser l'organisateur qu'une passe automatique est finie.

        🔴 On lit le COMPTE RENDU, pas le signal du lanceur. Le pont écrit
        « done » dès que le CLI sort avec le code 0, et une passe qui n'a rien
        fait sort aussi avec 0 : trois semaines durant, la passe du processeur
        s'est dite « terminée en 2 s » sur des comptes rendus qu'elle n'avait
        jamais lus. Le skill fait passer le compte rendu à
        « Révisé » en dernier : c'est la seule preuve qu'il est allé au bout.

        L'activité est assignée par le compte système (OdooBot), et c'est
        Odoo qui avise l'organisateur. Assignée
        sous le compte de l'appelant, elle n'aviserait personne quand
        l'appelant EST l'organisateur (Odoo n'avise pas ce qu'on s'assigne), et
        le pont écrit souvent sous le compte de l'organisateur. Le contexte
        `mail_notify_author` ne suffit pas : `mail_post_defer` met l'avis en
        file pour 30 s, et le contexte se perd dans la file.

        Jamais levé : un échec d'avis ne doit pas faire échouer l'appel du pont
        qui écrit l'état. Il laisse une note au fil et un avertissement.
        """
        activity_type = self.env.ref('bf_meeting.mail_act_meeting_review',
                                     raise_if_not_found=False)
        for rec in self:
            rec.sudo().refine_auto = False
            if rec.report_state == 'sent':
                continue
            ready = rec.refine_state == 'done' and rec.report_state == 'reviewed'
            if ready:
                summary = "Réviser le compte rendu"
                note = Markup(
                    "<p>Gen a raffiné ce compte rendu. Il est prêt à être "
                    "révisé, puis envoyé.</p>")
            elif rec.report_state == 'reviewed':
                # La passe a passé le compte rendu à « Révisé », puis le pont
                # est mort avant d'écrire la fin (le cron la déclare perdue) :
                # le travail est fait, seule sa confirmation manque.
                summary = "Réviser le compte rendu : fin de passe non confirmée"
                note = Markup(
                    "<p>Le compte rendu est passé à « Révisé », mais le pont "
                    "n'a pas confirmé la fin de la passe (%s). Le relire avant "
                    "de l'envoyer.</p>") % (rec.refine_message or "sans détail")
            elif rec.refine_state == 'done':
                # Le skill bloque lui-même « Révisé » sur un point qu'il ne
                # peut pas trancher (sigle non prouvé, langue incohérente) :
                # ce n'est pas forcément un échec, mais ce n'est pas « prêt ».
                summary = "Réviser le compte rendu : Gen ne l'a pas passé à « Révisé »"
                note = Markup(
                    "<p>La passe automatique de Gen s'est terminée sans faire "
                    "passer le compte rendu à « Révisé ». Soit elle n'est pas "
                    "allée au bout, soit elle a bloqué la révision sur un point "
                    "à trancher : sa note au fil le dit, si elle en a laissé "
                    "une.</p>")
            else:
                summary = "Raffinement Gen en échec : réviser à la main"
                note = Markup("<p>La passe automatique de Gen n'a pas abouti. "
                              "Cause : %s</p><p>Relancer avec le bouton "
                              "« Raffiner avec Gen », ou réviser à la main.</p>"
                              ) % (rec.refine_message or "erreur sans détail.")
            organizer = rec.organizer_id
            if not activity_type or not organizer or not organizer.active \
                    or organizer.share:
                rec._bf_note_de_repli(Markup("<p><b>%s</b></p>") % summary + note)
                continue
            try:
                # Sous savepoint : un échec de l'avis ne doit pas avorter la
                # transaction de l'appelant, sinon la note de repli ci-dessous
                # échouerait à son tour et l'état écrit par le pont serait
                # perdu avec elle. Les erreurs de la base (sérialisation) sont
                # relancées : Odoo rejoue alors l'appel en entier.
                with self.env.cr.savepoint():
                    rec.activity_unlink(['bf_meeting.mail_act_meeting_review'])
                    deadline = fields.Date.context_today(
                        rec.with_context(tz=organizer.tz or 'UTC'))
                    rec.with_user(SUPERUSER_ID).activity_schedule(
                        'bf_meeting.mail_act_meeting_review',
                        date_deadline=deadline, summary=summary, note=note,
                        user_id=organizer.id)
            except PG_CONCURRENCY_EXCEPTIONS_TO_RETRY:
                raise
            except Exception as exc:
                _logger.warning(
                    "Avis de fin de raffinement non posé sur le compte rendu %s : %s",
                    rec.id, exc)
                rec._bf_note_de_repli(
                    Markup("<p><b>%s</b></p>") % summary + note
                    + Markup("<p>⚠️ L'organisateur n'a pas pu être avisé "
                             "(%s).</p>") % type(exc).__name__)

    def _bf_note_de_repli(self, body):
        """Note au fil quand l'activité ne peut pas être posée. Jamais levée :
        elle ne doit pas faire échouer l'écriture de l'état qui l'a appelée."""
        try:
            with self.env.cr.savepoint():
                self.message_post(body=body, subtype_xmlid="mail.mt_note")
        except PG_CONCURRENCY_EXCEPTIONS_TO_RETRY:
            raise
        except Exception as exc:
            _logger.warning("Note de raffinement non posée sur le compte rendu %s : %s",
                            self.id, exc)

    # Source
    source_filename = fields.Char(
        string='Fichier source',
    )
    source_nc_path = fields.Char(
        string='Chemin Nextcloud',
    )
    source_type = fields.Selection([
        ('audio', 'Audio'),
        ('text', 'Texte'),
        ('talk_recording', 'Enregistrement Talk'),
    ], string='Type de source')

    # Calendar & Agenda
    calendar_event_id = fields.Many2one(
        'calendar.event',
        string='Événement calendrier',
    )
    agenda_ids = fields.One2many(
        'meeting.agenda',
        'meeting_record_id',
        string='Ordres du jour liés',
    )
    agenda_id = fields.Many2one(
        'meeting.agenda',
        string='Ordre du jour',
        compute='_compute_agenda_id',
    )

    # Attendance
    attendance_ids = fields.One2many(
        'meeting.attendance',
        'meeting_id',
        string='Présences',
    )
    attendance_count = fields.Integer(
        string='Présences',
        compute='_compute_attendance_count',
    )
    present_count = fields.Integer(
        string='Présents',
        compute='_compute_attendance_count',
    )

    # Calendar view helper
    date_delay = fields.Float(
        string='Durée (heures)',
        compute='_compute_date_delay',
        store=True,
    )

    active = fields.Boolean(default=True)

    @api.depends('room_name', 'date')
    def _compute_name(self):
        for rec in self:
            if rec.name:
                continue
            parts = []
            if rec.room_name:
                parts.append(rec.room_name)
            if rec.date:
                parts.append(rec.date.strftime('%Y-%m-%d'))
            rec.name = ' — '.join(parts) if parts else 'Nouveau compte rendu'

    @api.depends('structured_notes_json')
    def _compute_notes_html(self):
        for rec in self:
            if not rec.structured_notes_json:
                rec.notes_html = False
                rec.open_questions_html = False
                continue
            try:
                data = json.loads(rec.structured_notes_json)
            except (json.JSONDecodeError, TypeError, ValueError):
                data = None
            # `json.loads('"bonjour"')` réussit et rend une chaîne : sans ce
            # contrôle, le `.get` d'après lève AttributeError DANS un calcul
            # stocké, et la fiche devient illisible en entier.
            if not isinstance(data, dict):
                rec.notes_html = False
                rec.open_questions_html = False
                continue

            rec.notes_html = rec._render_notes_html(data)
            rec.open_questions_html = rec._render_open_questions_html(data)

    @staticmethod
    def _iter_entries(value):
        """Parcourir une valeur du JSON structuré en n'admettant qu'une liste.

        Ces deux gabarits ont été écrits pour du JSON que nous produisons
        nous-mêmes. Depuis l'échange entre locataires, la même
        colonne peut recevoir un fichier venu d'ailleurs, et les formes
        tordues font mal de deux façons mesurées :

        * une chaîne là où une liste est attendue s'itère **caractère par
          caractère** — 100 ko de texte rendaient 1 Mo de HTML, un facteur 10,
          dans un calculé STOCKÉ ;
        * un dictionnaire ou une chaîne à la place de la liste de sujets lève
          `AttributeError` dans le calcul, ce qui rend la fiche entièrement
          illisible tant que la colonne n'est pas réparée à la main.

        Une valeur qui n'est pas une liste est donc ignorée, pas devinée.
        """
        return value if isinstance(value, list) else []

    def _render_notes_html(self, data):
        """Render structured notes JSON to HTML. User-supplied strings are
        escaped to prevent XSS via crafted verbatims / structured notes.

        Points et livrables passent par `linkify_text`, qui échappe AVANT de
        lier : leurs adresses web deviennent des liens, rien d'autre ne
        devient du HTML."""
        parts = []

        for topic in self._iter_entries(data.get('topics')):
            if not isinstance(topic, dict):
                continue
            title = escape(topic.get('title', ''))
            parts.append(f'<h3>{title}</h3>')
            points = self._iter_entries(topic.get('points'))
            if points:
                parts.append('<ul>')
                for point in points:
                    parts.append(f'<li>{linkify_text(point)}</li>')
                parts.append('</ul>')

        deliverables = self._iter_entries(data.get('deliverables'))
        if deliverables:
            parts.append('<h3>Livrables</h3><ul>')
            for d in deliverables:
                desc = d if isinstance(d, str) else (
                    d.get('description', str(d)) if isinstance(d, dict) else str(d))
                parts.append(f'<li>{linkify_text(desc)}</li>')
            parts.append('</ul>')

        return Markup(''.join(parts)) if parts else False

    def _render_open_questions_html(self, data):
        """Render open questions from JSON (escaped, then linked)."""
        questions = self._iter_entries(data.get('open_questions'))
        if not questions:
            return False
        parts = ['<ul>']
        for q in questions:
            text = q if isinstance(q, str) else (
                q.get('question', str(q)) if isinstance(q, dict) else str(q))
            parts.append(f'<li>{linkify_text(text)}</li>')
        parts.append('</ul>')
        return Markup(''.join(parts))

    @api.depends('duration_minutes')
    def _compute_date_delay(self):
        for rec in self:
            rec.date_delay = (rec.duration_minutes or 60) / 60.0

    @api.depends('agenda_ids')
    def _compute_agenda_id(self):
        for rec in self:
            rec.agenda_id = rec.agenda_ids[:1]

    @api.depends('attendance_ids', 'attendance_ids.status')
    def _compute_attendance_count(self):
        for rec in self:
            rec.attendance_count = len(rec.attendance_ids)
            rec.present_count = len(rec.attendance_ids.filtered(
                lambda a: a.status == 'present'
            ))

    @api.depends('task_ids')
    def _compute_task_count(self):
        for rec in self:
            rec.task_count = len(rec.task_ids)

    def _bf_tz_lecteur(self):
        """Le fuseau du client, sinon celui par défaut : celui de l'en-tête.

        Les échéances d'un document se lisent au jour de son lecteur, jamais au
        fuseau de qui l'envoie (un envoi d'Auckland changeait le jour au Québec)."""
        self.ensure_one()
        return (self.partner_id.tz if self.partner_id else None) \
            or self.env['bf.timezone'].default_tz()

    def _is_action_item(self, task):
        """Ce qui vaut « élément d'action » aux yeux du lecteur du compte rendu.

        Deux exclusions, d'abord constatées sur le portail le 2026-09-04, puis
        sur le PDF et le courriel le 2026-10-19 :
        - une tâche annulée n'est plus un engagement : le Meeting Processor en
          dépose parfois qui sont ensuite recadrées au verbatim et annulées, et le
          lecteur les voyait encore listées comme actions à faire ;
        - la tâche qui porte le compte rendu lui-même (elle reçoit le temps de la
          séance) n'a jamais été une action. On la reconnaît à son étape, ou à son
          nom quand il est resté celui de la rencontre : la rencontre est souvent
          renommée après la création de cette tâche (raffinement du compte rendu,
          numéro de téléphone remplacé par un nom), et le nom seul la laissait
          passer.
        Les tâches terminées restent listées : elles disent ce qui a été livré
        depuis la rencontre.
        """
        self.ensure_one()
        if task.state == '1_canceled':
            return False
        # Le nom de l'étape est traduisible ; sa valeur source (`en_US`) est celle
        # qu'écrit le raffinement des comptes rendus, quelle que soit la langue.
        if task.stage_id and \
                task.stage_id.with_context(lang='en_US').name == MEETING_REPORT_STAGE:
            return False
        if (task.name or '').strip() == (self.name or '').strip():
            return False
        return True

    def _action_tasks_for_report(self):
        """Les éléments d'action, tels que le compte rendu les montre.

        Une seule définition pour le PDF, le courriel, le portail et la copie
        d'échange : quatre filtres écrits séparément finissent par diverger, et
        le lecteur lirait des listes différentes du même compte rendu (le
        portail écartait les tâches annulées, le PDF et le courriel non).
        """
        self.ensure_one()
        return self.task_ids.filtered(self._is_action_item)

    def _discussed_tasks_for_report(self):
        """Les tâches existantes discutées, telles que le compte rendu les montre.

        Même règle et mêmes quatre surfaces que `_action_tasks_for_report` ;
        une tâche déjà liée au compte rendu n'est pas répétée ici.
        """
        self.ensure_one()
        return (self.discussed_task_ids - self.task_ids).filtered(
            self._is_action_item)

    @api.depends('knowledge_item_ids')
    def _compute_knowledge_item_count(self):
        for rec in self:
            rec.knowledge_item_count = len(rec.knowledge_item_ids)

    @api.onchange('calendar_event_id')
    def _onchange_calendar_event_id_fill_attendance(self):
        """Seed Présences from the linked calendar event's invitees.

        Présences (`attendance_ids`) is the single source for the participant
        list on the report, so we seed it (status « present ») rather than the
        deprecated `participant_ids`.
        """
        for rec in self:
            if rec.calendar_event_id and not rec.attendance_ids:
                existing = rec.attendance_ids.mapped('partner_id')
                cmds = [
                    (0, 0, {'partner_id': p.id, 'status': 'present'})
                    for p in rec.calendar_event_id.partner_ids
                    if p not in existing
                ]
                if cmds:
                    rec.attendance_ids = cmds

    def _bf_project_default_recipients(self, project_id):
        """Commandes m2m pour les destinataires par défaut d'un projet.

        Rend None quand il n'y a rien à poser, pour que l'appelant puisse
        laisser la valeur d'origine intacte plutôt que de l'écraser par une
        liste vide.
        """
        if not project_id:
            return None
        project = self.env['project.project'].browse(project_id).exists()
        if not project:
            return None
        # sudo : le compte rendu d'un appel est créé par le meeting-processor,
        # qui n'a pas toujours le projet en lecture selon la société portée par
        # la requête. Sans sudo, le champ rendrait une liste vide — donc un
        # compte rendu sans destinataire, et un envoi qui refuse de partir sans
        # qu'on sache pourquoi.
        partners = project.sudo().meeting_report_recipient_ids
        return [(6, 0, partners.ids)] if partners else None

    @api.private
    def report_accent_on_dark(self):
        """Couleur d'accent lisible SUR la bannière sombre du rapport.

        La sur-ligne « COMPTE RENDU » est écrite en couleur primaire sur la
        bannière `report_brand_dark`. Avec une primaire claire le couple passe
        (#29ABE2 sur #2E3132 = 5,0:1), alors le gabarit posait la primaire telle
        quelle. Une société dont la primaire est foncée ne s'en tire pas : un
        Deep Teal #135466 sur un Deep Navy #2C3448 donne **1,47:1** — mesuré,
        illisible.

        On éclaircit donc la primaire par pas jusqu'à 3:1 (seuil AA du grand
        texte), sans jamais toucher à la primaire elle-même : elle reste vraie
        partout où elle est posée sur du clair, où elle est excellente
        (#135466 sur blanc = 8,4:1).

        Publique parce que le rendu QWeb refuse les méthodes préfixées, mais
        `@api.private` : rien à faire pour un appelant RPC.
        """
        self.ensure_one()
        company = self.company_id or self.env.company
        primaire = (company.report_brand_primary or '#714B67').strip()
        fond = (company.report_brand_dark or '#212529').strip()
        try:
            return _eclaircir_jusquau_contraste(primaire, fond)
        except (ValueError, IndexError):
            # Une couleur mal saisie ne doit pas faire tomber le rapport :
            # on rend la primaire d'origine, comme avant ce correctif.
            return primaire

    def _bf_project_company(self, project_id):
        """Société portée par le projet, quand il en porte une.

        Le compte rendu se rend à la marque de SA société : le PDF comme le
        courriel lisent `company_id` (logo de bannière, couleurs de rapport,
        nom au pied). Un projet tenu pour un client qui a sa propre société
        dans la base doit donc l'imposer — sinon le compte rendu d'un appel
        sort aux couleurs de la société du compte qui l'a créé, ce qui n'a rien
        à voir avec le sujet.

        La plupart des projets n'ont aucune société : ils rendent None ici et
        rien ne change pour eux.
        """
        if not project_id:
            return None
        project = self.env['project.project'].browse(project_id).exists()
        if not project:
            return None
        company = project.sudo().company_id
        return company.id if company else None

    @api.model_create_multi
    def create(self, vals_list):
        """Appliquer la préférence de société sur la copie d'échange, et
        hériter des destinataires par défaut du projet.

        Le défaut du champ ne peut pas la lire (voir le commentaire sur
        `exchange_include_json`), et `default_get` ne servirait que la saisie à
        l'écran : un compte rendu créé par le meeting-processor ou par XML-RPC
        n'y passe pas. C'est donc ici, où la colonne existe forcément.
        """
        vals_list = [dict(vals) for vals in vals_list]
        for vals in vals_list:
            if not vals.get('report_recipient_ids'):
                cmds = self._bf_project_default_recipients(vals.get('project_id'))
                if cmds:
                    vals['report_recipient_ids'] = cmds
            company = self._bf_project_company(vals.get('project_id'))
            if company:
                vals['company_id'] = company
            if 'exchange_include_json' in vals:
                continue
            company = self.env['res.company'].browse(vals['company_id']) \
                if vals.get('company_id') else self.env.company
            # sudo, comme pour le projet et ses destinataires ci-dessus : la
            # société vient du PROJET, et le meeting-processor n'est membre que
            # de la sienne. Sans sudo, la lecture de cette préférence refusait
            # la création de tout compte rendu d'un projet d'une autre société
            # (vérifié sous le compte du processeur).
            vals['exchange_include_json'] = bool(company.sudo().meeting_exchange_default)
        for vals in vals_list:
            self._bf_check_refine_fields(vals)
        records = super().create(vals_list)
        if not self.env.su:
            # Rattrape ce que les valeurs ne montrent pas : défaut de contexte
            # (`default_refine_auto`), `copy(default=...)`.
            if records.filtered('refine_auto'):
                raise AccessError(_REFINE_AUTO_REFUS)
            if not self.env.user.has_group("bf_meeting.group_meeting_manager") \
                    and records.filtered(lambda r: r.refine_state != 'none'
                                         or r.refine_date or r.refine_message):
                raise AccessError(_REFINE_ETAT_REFUS)
        return records

    def _bf_check_refine_fields(self, vals):
        """Réserver l'état du raffinement à ceux qui le produisent.

        `readonly` ne protège que l'interface. Par RPC, `refine_auto` ferait
        aviser l'organisateur au nom du compte système, et un `refine_date`
        reculé ferait déclarer perdue une passe vivante. Le drapeau ne
        s'écrit qu'en sudo (le lanceur) ; l'état, par un gestionnaire (le
        pont, le processeur, le fil d'Odoo) ou en sudo (le cron).
        """
        if self.env.su:
            return
        if 'refine_auto' in vals:
            raise AccessError(_REFINE_AUTO_REFUS)
        if any(f in vals for f in ('refine_state', 'refine_date', 'refine_message')) \
                and not self.env.user.has_group("bf_meeting.group_meeting_manager"):
            raise AccessError(_REFINE_ETAT_REFUS)

    def write(self, vals):
        """Cascade `project_id` change to linked action-item tasks.

        When the user moves a meeting record to a different project, the
        action items that came out of that meeting should follow. Users can
        still re-route individual tasks afterwards if needed.
        """
        self._bf_check_refine_fields(vals)
        cascade = 'project_id' in vals
        if cascade:
            old_by_record = {rec.id: rec.project_id.id for rec in self}
        res = super().write(vals)
        if cascade and 'company_id' not in vals:
            # Même raison qu'à la création : la marque du compte rendu suit la
            # société de son projet, et le projet arrive souvent après coup.
            for rec in self:
                company = rec._bf_project_company(rec.project_id.id)
                if company and rec.company_id.id != company:
                    rec.company_id = company
        if cascade and not vals.get('report_recipient_ids'):
            # Le projet arrive souvent APRÈS la création : le meeting-processor
            # crée le compte rendu d'un appel sans projet, /refine-meeting le
            # range quelques minutes plus tard, et l'épinglage de la ligne VoIP
            # le corrige au passage suivant. L'héritage posé dans create() ne
            # verrait donc jamais rien — d'où la même reprise ici.
            for rec in self:
                if rec.report_recipient_ids or rec.report_state == 'sent':
                    continue
                cmds = rec._bf_project_default_recipients(rec.project_id.id)
                if cmds:
                    rec.report_recipient_ids = cmds
        if cascade:
            new_pid = vals.get('project_id')
            for rec in self:
                if new_pid == old_by_record.get(rec.id):
                    continue
                # Only move tasks that were on the OLD project (don't drag
                # tasks already manually re-routed elsewhere).
                old_pid = old_by_record.get(rec.id)
                to_move = rec.task_ids.filtered(
                    lambda t, old=old_pid: t.project_id.id == old
                ) if old_pid else rec.task_ids
                if to_move and new_pid:
                    to_move.write({'project_id': new_pid})
        if vals.get('report_state') == 'sent':
            # L'activité « Réviser le compte rendu » n'a plus
            # d'objet une fois le compte rendu parti. Fermée, pas supprimée :
            # le fil garde qu'elle a été faite. Jamais bloquant pour l'envoi.
            # Écritures en attente vidées AVANT le savepoint : une erreur de
            # l'écriture principale ne doit pas passer pour une activité non
            # fermée.
            self.env.flush_all()
            try:
                with self.env.cr.savepoint():
                    self.activity_feedback(['bf_meeting.mail_act_meeting_review'],
                                           feedback="Compte rendu envoyé.")
            except PG_CONCURRENCY_EXCEPTIONS_TO_RETRY:
                raise
            except Exception as exc:
                _logger.warning("Activité de révision non fermée (%s) : %s",
                                self.ids, exc)
        return res

    def action_view_tasks(self):
        """Ouvrir les tâches liées à ce meeting."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': f"Tâches — {self.name}",
            'res_model': 'project.task',
            'views': [[False, 'list'], [False, 'form']],
            'domain': [('meeting_id', '=', self.id)],
            'context': {
                'default_meeting_id': self.id,
                'default_project_id': self.project_id.id,
            },
        }

    def action_view_knowledge_items(self):
        """Ouvrir les éléments de matrice liés."""
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': f"Matrice — {self.name}",
            'res_model': 'project.knowledge.item',
            'views': [[False, 'list'], [False, 'form']],
            'domain': [('id', 'in', self.knowledge_item_ids.ids)],
        }

    def action_set_reviewed(self):
        """Marquer le rapport comme révisé."""
        self.write({'report_state': 'reviewed'})

    def report_date_display_html(self):
        """Date (tz client en premier, tz organisateur en plus petit) en Markup,
        pour le gabarit de courriel du compte rendu."""
        self.ensure_one()
        return _format_meeting_date_display(self)

    def message_post(self, **kwargs):
        """Un courriel entrant n'abonne pas son auteur.

        Le relevé IMAP poste la réponse d'un client en abonnant son auteur
        (`mail_create_nosubscribe` à faux dès que l'expéditeur est connu).
        Abonné, il recevrait ensuite par courriel chaque message public du
        fil, y compris la réponse d'un AUTRE destinataire. Seul le relevé est
        visé (`from_alias`) : qui écrit depuis Odoo reste abonné.
        """
        if self.env.context.get('from_alias'):
            return super(MeetingRecord, self.with_context(
                mail_create_nosubscribe=True)).message_post(**kwargs)
        return super().message_post(**kwargs)

    def action_send_report(self):
        """Ouvrir l'assistant d'envoi du rapport par courriel."""
        self.ensure_one()
        template = self.env.ref(
            'bf_meeting.meeting_report_mail_template', raise_if_not_found=False
        )
        ctx = {
            'default_model': 'meeting.record',
            'default_res_ids': self.ids,
            'default_composition_mode': 'comment',
            'default_email_layout_xmlid': 'bf_onboarding_base.bf_mail_layout',
        }
        if template:
            ctx['default_template_id'] = template.id
        attachment = self._bf_exchange_attachment()
        if attachment:
            # `default_attachment_ids` ne survit pas : `_compute_attachment_ids`
            # du composeur se déclenche sur `template_id` et ÉCRASE la valeur
            # par défaut par les pièces du gabarit. D'où la clé de contexte, que
            # `mail.compose.message` relit après le calcul d'origine.
            ctx['bf_meeting_exchange_attachment_id'] = attachment.id
        return {
            'type': 'ir.actions.act_window',
            'name': 'Envoyer le rapport',
            'res_model': 'mail.compose.message',
            'views': [[False, 'form']],
            'target': 'new',
            'context': ctx,
        }

    def action_send_report_direct(self):
        """Envoyer le rapport directement sans assistant de composition."""
        self.ensure_one()
        template = self.env.ref(
            'bf_meeting.meeting_report_mail_template', raise_if_not_found=False
        )
        if not template:
            _logger.warning("Meeting report mail template not found")
            return True

        # Only send to the recipients explicitly listed in « Destinataires ».
        # No participant fallback: auto-filling caused accidental sends to
        # clients who were never meant to be on the recipient list.
        if not self.report_recipient_ids:
            raise UserError(
                "Aucun destinataire : ajoutez au moins une personne dans le "
                "champ « Destinataires » avant d'envoyer le compte rendu."
            )

        # Multi-company guard: the QWeb report reads project_id.name etc., which
        # is blocked by ir.rule when the project lives in a company that is not
        # in allowed_company_ids on the current request. Resolve the project's
        # company via sudo (the project ref itself is otherwise unreadable in a
        # mismatched company context) and force it into context before rendering.
        target_company = (
            self.sudo().project_id.company_id
            or self.sudo().company_id
            or self.env.company
        )
        # ⚠️ L'ORDRE compte : `env.company` est le PREMIER de
        # `allowed_company_ids`, pas un simple membre. Un `set()` ici replaçait
        # la société principale (id 1) devant la société visée et défaisait en
        # silence le `with_company()` posé plus bas : le PDF du compte rendu
        # sortait alors aux couleurs de la société principale.
        context_ids = self.env.context.get('allowed_company_ids') or [self.env.company.id]
        allowed_ids = [target_company.id] + [
            cid for cid in context_ids if cid != target_company.id
        ]
        # force_send=False: the SMTP roundtrip took 13-22s per send and, with a
        # small worker pool, stalled every other request. The mail is queued
        # (state « outgoing ») and the scheduler cron is triggered so it leaves
        # within seconds without holding an HTTP worker.
        # Le Message-Id doit survivre à l'envoi : voir KEEP_SENT_MAIL.
        email_values = dict(KEEP_SENT_MAIL)
        attachment = self._bf_exchange_attachment()
        if attachment:
            # `send_mail_batch` écrase `attachment_ids` avec `email_values`,
            # mais le PDF du compte rendu ne passe PAS par là : il arrive en
            # `attachments` (nom, données), sorti du dictionnaire après la mise
            # à jour. Le rapport survit donc à cette ligne — vérifié à l'essai.
            email_values['attachment_ids'] = [(4, attachment.id)]
        # Pas de `with_company()` ici : il serait écrasé par le `with_context`
        # qui suit. La société visée est déjà en tête d'`allowed_ids`.
        template.with_context(
            allowed_company_ids=allowed_ids,
        ).send_mail(self.id, force_send=False, email_values=email_values)
        self.env.ref('mail.ir_cron_mail_scheduler_action')._trigger()
        self.write({
            'report_state': 'sent',
            'report_sent_date': fields.Datetime.now(),
            'report_sent_manually': False,
        })
        return True

    def action_send_report_auto(self):
        """Envoyer le compte rendu sans intervention, après la revue Gen.

        Seule porte du flux automatique : le pont l'appelle sur verdict
        « send », et rien d'autre ne mène à un envoi non demandé. La garde vit
        ici, en base, et pas chez l'appelant — une consigne donnée à Gen ou une
        condition écrite dans le pont ne garde rien le jour où le déclencheur
        se trompe de compte rendu.

        Rend True si le courriel est parti, False si la rencontre n'est pas
        éligible. Jamais None : XML-RPC ne sait pas le sérialiser, et l'erreur
        de marshalling se lit alors comme un échec d'envoi.
        """
        self.ensure_one()
        # sudo sur le projet seulement : le drapeau doit être lisible même
        # quand la requête porte une autre société, sans pour autant élargir
        # les droits de l'envoi lui-même.
        project = self.sudo().project_id
        if not project or not project.meeting_autosend:
            _logger.info(
                "Envoi automatique refusé pour meeting.record #%s : le projet "
                "%s ne le permet pas.",
                self.id, project.display_name if project else '(aucun)')
            return False
        if self.report_state == 'sent':
            _logger.info(
                "Envoi automatique ignoré pour meeting.record #%s : déjà "
                "envoyé le %s.", self.id, self.report_sent_date)
            return False
        if not self.report_recipient_ids:
            _logger.info(
                "Envoi automatique refusé pour meeting.record #%s : aucun "
                "destinataire.", self.id)
            return False
        self.action_send_report_direct()
        self.message_post(
            body=Markup(
                "<p>🤖 Compte rendu <strong>envoyé automatiquement</strong> "
                "après la revue Gen, à : %s.</p>"
            ) % escape(', '.join(self.report_recipient_ids.mapped('name'))),
            message_type='comment',
            subtype_xmlid='mail.mt_note',
        )
        return True

    def action_mark_report_sent_manually(self):
        """Déclarer le compte rendu envoyé hors Odoo.

        Le compte rendu part parfois autrement que par le bouton : copié dans
        un courriel, déposé dans un fil de clavardage, remis en personne. Sans
        cette porte, son état restait « brouillon / révisé » indéfiniment et
        tous les compteurs (tableau de bord, relances) le comptaient comme
        resté à faire.

        Elle sert aussi en lot, depuis la liste : un compte rendu déjà
        « Envoyé », par Odoo ou par une déclaration précédente, est laissé tel
        quel, sans nouvelle note au fil. Rien ne part, ni ici ni dans `write` :
        seule une note interne est posée au fil.
        """
        for rec in self:
            if rec.report_state == 'sent':
                continue
            rec.write({
                'report_state': 'sent',
                'report_sent_date': rec.report_sent_date or fields.Datetime.now(),
                'report_sent_manually': True,
            })
            rec.message_post(
                body=Markup(
                    "<p>✉️ Compte rendu déclaré <strong>envoyé à la main</strong> "
                    "par %s : la transmission a eu lieu hors Odoo.</p>"
                ) % escape(self.env.user.name),
                message_type='comment',
                subtype_xmlid='mail.mt_note',
            )
        return True

    def action_unmark_report_sent_manually(self):
        """Retirer une déclaration d'envoi manuel posée par erreur."""
        for rec in self.filtered('report_sent_manually'):
            rec.write({
                'report_state': 'reviewed',
                'report_sent_date': False,
                'report_sent_manually': False,
            })
            rec.message_post(
                body=Markup(
                    "<p>↩️ Déclaration d'envoi manuel retirée par %s : "
                    "le compte rendu repasse à « révisé ».</p>"
                ) % escape(self.env.user.name),
                message_type='comment',
                subtype_xmlid='mail.mt_note',
            )
        return True

    def action_open_refine_wizard(self):
        """Ouvrir l'assistant de raffinement (champ libre de consignes).

        Remplace l'ancien dialogue `confirm=` du bouton : au lieu d'un simple
        oui/non, le gestionnaire peut signaler ce que la passe automatique
        a raté (un sigle massacré par la transcription, un prénom douteux,
        un client mal routé). La revue reste complète — les consignes s'y
        ajoutent.
        """
        self.ensure_one()
        self._check_refine_access()
        self._bf_check_no_refine_in_progress()
        return {
            "type": "ir.actions.act_window",
            "name": "Raffiner avec Gen",
            "res_model": "meeting.refine.wizard",
            "view_mode": "form",
            "target": "new",
            "context": {"default_meeting_id": self.id},
        }

    def _bridge_tenant(self):
        """Locataire annoncé au pont Claude.

        Le module tourne sur plusieurs bases et le pont n'accepte qu'une
        liste fermée de locataires ; l'ancien littéral « bf » faisait donc
        passer les demandes d'un autre locataire pour des demandes BF dans les
        journaux du pont.

        🔴 Ce n'était pas qu'une affaire de journaux. Le paramètre
        `bf_meeting.bridge_tenant`, avec « bf » par défaut, n'a jamais été posé
        nulle part : les autres bases s'annonçaient « bf », et le pont
        écrivait l'état de leur passe sur le compte rendu de MÊME NUMÉRO de la
        base « bf ». Le locataire vient désormais de `bf.ai.bridge.tenant()`, qui n'a pas de
        défaut et lève si rien n'est déclaré. L'ancien paramètre
        n'est plus lu : `bf_ai_bridge.tenant` est posé sur chaque base.
        """
        return self.env['bf.ai.bridge'].tenant()

    def _bf_check_no_refine_in_progress(self):
        """Jamais deux passes sur un même compte rendu.

        Le bouton se cache pendant une passe, mais un formulaire ouvert avant
        le lancement automatique le montre encore : deux passes doublaient
        tâche-mère et feuille de temps.
        """
        if self.refine_in_progress:
            raise UserError(
                "Une passe Gen est déjà en cours sur ce compte rendu. Attendre "
                "sa fin (le résultat arrive au fil), puis relancer au besoin.")

    def _check_refine_access(self):
        """Garde-fou commun à l'assistant et au lancement.

        Réservé aux gestionnaires (`bf_meeting.group_meeting_manager`) : la
        passe agit sur le compte rendu, ses tâches et ses liens au nom de
        l'instance.
        """
        if not self.env.user.has_group("bf_meeting.group_meeting_manager"):
            raise UserError(
                "Le raffinement automatique est réservé aux gestionnaires "
                "(groupe « Rencontres / Gestionnaire »)."
            )

    def action_refine_meeting(self, instructions=None):
        """Lancer le skill /refine-meeting via le bridge Claude.

        Le bridge est appelé en arrière-plan (thread) parce que /refine-meeting
        peut prendre plusieurs minutes ; le résultat est posté au chatter.

        `instructions` : texte libre saisi dans `meeting.refine.wizard`. Il est
        posté au chatter en note interne (trace durable, et second canal de
        lecture pour le skill) puis transmis au bridge, qui le colle dans le
        prompt entre les marqueurs `<<<CONSIGNES` / `CONSIGNES>>>`.
        """
        self.ensure_one()
        self._check_refine_access()
        self._bf_check_no_refine_in_progress()

        instructions = (instructions or "").strip()[:_MAX_REFINE_INSTRUCTIONS]
        if instructions:
            # mt_note : note interne, aucun courriel aux abonnés. Postée avant
            # le lancement pour que le skill la retrouve même si le prompt a
            # été tronqué côté bridge.
            self.message_post(
                body=Markup(
                    # <div> et non <blockquote> : le sanitizer d'Odoo
                    # marque toute blockquote comme citation de courriel
                    # (data-o-mail-quote) et le chatter la replie derrière
                    # un « … » — les consignes deviendraient invisibles.
                    "<p><b>Consignes de raffinement</b> — transmises à "
                    "Gen par %s :</p>"
                    "<div style=\"border-left:3px solid #29ABE2;"
                    "padding-left:.75em;margin:.25em 0;color:#444;\">%s</div>"
                ) % (
                    self.env.user.name,
                    escape(instructions).replace("\n", Markup("<br/>")),
                ),
                subtype_xmlid="mail.mt_note",
            )

        # Lève un UserError nommant le paramètre à corriger si la socket manque.
        self.env["bf.ai.bridge"].check_available()
        self._bf_launch_refine(
            instructions, f"Lancement demandé par {self.env.user.name}")

        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "type": "info",
                "title": "Raffinement lancé",
                "message": (
                    "Le skill /refine-meeting est en cours d'exécution"
                    + (" avec vos consignes" if instructions else "")
                    + ". Le résultat apparaîtra au chatter dans quelques "
                    "minutes."
                ),
                "sticky": False,
            },
        }

    def action_auto_refine(self):
        """Passe Gen automatique sur un brouillon que le processeur vient de finir.

        Appelée par le meeting-processor à la FIN de son brouillon,
        pas à la création : les tâches, les tâches discutées et la note de
        rapprochement sont posées après le `create`, et la passe les relit.

        Rend True si Odoo a pris le compte rendu en charge, False sinon ; les
        refus prévus ne lèvent pas, et le processeur rattrape le reste. À
        False, il garde son chemin d'avant. Odoo le prend en charge si :

        * l'appelant est gestionnaire des rencontres et peut écrire le compte
          rendu (même garde que le bouton) ;
        * Gen est en service sur l'instance (installé et allumé) ;
        * la société du compte rendu a coché `meeting_auto_refine` ;
        * le compte rendu est un brouillon jamais raffiné : UNE passe
          automatique par compte rendu, jamais de relance en boucle.

        Il lance alors la passe ; si elle ne peut pas partir (pont injoignable,
        locataire non déclaré), il avise l'organisateur de l'échec plutôt que de
        se taire. À la fin de la passe, `set_refine_state` l'avise du résultat,
        et le cron des passes perdues couvre le pont qui ne revient jamais.
        """
        if len(self) != 1:
            return False
        if not self.env.user.has_group("bf_meeting.group_meeting_manager"):
            return False
        try:
            self.check_access('write')
        except AccessError:
            return False
        if not self._bf_gen_actif():
            return False
        # Lu en sudo : le compte du processeur n'est pas forcément membre de
        # la société du compte rendu, et cet appel ne doit jamais lever.
        company = (self.company_id or self.env.company).sudo()
        if not company.meeting_auto_refine:
            return False
        if self.report_state != 'draft' or self.refine_state != 'none':
            return False
        if not self.env["bf.ai.bridge"].available():
            self._bf_auto_refine_impossible(
                "le pont de Gen est injoignable (socket absente).")
            return True
        try:
            self._bf_launch_refine(
                "", "Passe automatique : brouillon prêt.", auto=True)
        except UserError as exc:
            # Locataire non déclaré : un appel qui échoue vaut mieux qu'un
            # appel qui part sous le nom d'un autre client.
            self._bf_auto_refine_impossible(str(exc))
            return True
        return True

    def _bf_gen_actif(self):
        """Gen est-il en service sur cette instance ?

        Installé (`bf_claude_chat`) ET allumé dans ses réglages
        (`bf_claude_chat.enabled`, vrai par défaut). La case de la société ne
        s'affiche que si Gen est installé ; cette garde vaut aussi pour une
        case cochée par RPC, et pour une instance où Gen a été éteint.
        """
        if 'claude.chat.session' not in self.env:
            return False
        return self.env['ir.config_parameter'].sudo().get_param(
            'bf_claude_chat.enabled', 'True') == 'True'

    def _bf_auto_refine_impossible(self, cause):
        """La passe automatique n'a pas pu partir : le dire à l'organisateur.

        Le repli du processeur (son activité de suivi) n'a jamais fonctionné
        en production : se taire ici, c'était laisser le brouillon sans personne.
        """
        _logger.warning("Passe automatique du compte rendu %s non lancée : %s",
                        self.id, cause)
        self.sudo().write({'refine_auto': True})
        self.set_refine_state('error', f"Passe automatique non lancée : {cause}")

    @api.model
    def _cron_bf_auto_refine_lost(self):
        """Aviser des passes automatiques dont le pont n'a jamais rendu la fin.

        Un pont tué en vol, un Odoo
        redémarré au moment où le pont écrit « Terminé », une file d'attente
        perdue au redémarrage du pont : le compte rendu restait « En cours »,
        puis plus rien, et personne n'était avisé. Passé la borne de
        péremption, la passe est déclarée perdue et l'organisateur est avisé.
        """
        try:
            ceiling = int(self.env['ir.config_parameter'].sudo().get_param(
                'bf_meeting.refine_stale_minutes', _REFINE_STALE_MINUTES))
        except (TypeError, ValueError):
            ceiling = _REFINE_STALE_MINUTES
        cutoff = fields.Datetime.now() - timedelta(minutes=ceiling)
        lost = self.sudo().search([
            ('refine_auto', '=', True),
            ('refine_state', '=', 'queued'),
            ('refine_date', '<', cutoff),
        ])
        for rec in lost:
            # Une fiche à la fois : une panne sur l'une ne bloque pas les
            # autres passes perdues du même passage.
            try:
                with self.env.cr.savepoint():
                    rec.set_refine_state(
                        'error', f"Aucun signal du pont depuis {ceiling} min : la "
                                 "passe est perdue (pont ou Odoo redémarré pendant "
                                 "la passe ?).")
            except PG_CONCURRENCY_EXCEPTIONS_TO_RETRY:
                raise
            except Exception as exc:
                _logger.warning("Passe perdue non signalée sur le compte rendu %s : %s",
                                rec.id, exc)
        return len(lost)

    def _bf_launch_refine(self, instructions, queued_message, auto=False):
        """Lancer /refine-meeting par le pont, sans attendre la passe.

        Commun au bouton et à la passe automatique. Le pont rend la main dès
        le lancement ; c'est lui qui écrira `done` ou `error` en finissant.

        Le fil part APRÈS la validation de la transaction (postcommit). Parti
        avant, une réponse rapide du pont tombait sur la ligne encore
        verrouillée par la requête : Odoo tourne en REPEATABLE READ, et
        l'écriture du fil échouait sur un accès concurrent, en laissant le
        compte rendu « en cours » jusqu'à la borne de péremption.
        """
        ICP = self.env["ir.config_parameter"].sudo()
        timeout = int(ICP.get_param("bf_meeting.bridge_timeout", "480"))
        # Capturé ici : le fil détaché ci-dessous survit à ce curseur, il ne
        # peut donc plus relire la configuration.
        socket_path = self.env["bf.ai.bridge"].socket_path()

        record_id = self.id
        db_name = self.env.cr.dbname
        uid = self.env.user.id
        triggered_by = self.env.user.login + (" (passe automatique)" if auto else "")
        tenant = self._bridge_tenant()

        # Marqué « en cours » avant le lancement : le formulaire montre
        # l'indicateur dès le retour du clic, et le bouton se retire le temps
        # de la passe. `refine_auto` dit à la fin de la passe s'il faut aviser.
        self.sudo().write({'refine_auto': bool(auto)})
        if not auto:
            # Relancer à la main, c'est prendre la suite : l'activité laissée
            # par une passe automatique est fermée (le fil garde qu'elle a été
            # prise en main), pas supprimée.
            self.env.flush_all()
            try:
                with self.env.cr.savepoint():
                    self.activity_feedback(['bf_meeting.mail_act_meeting_review'],
                                           feedback="Relancé à la main avec Gen.")
            except PG_CONCURRENCY_EXCEPTIONS_TO_RETRY:
                raise
            except Exception as exc:
                _logger.warning("Activité de révision non fermée (%s) : %s",
                                self.ids, exc)
        self.set_refine_state('queued', queued_message)

        def _run():
            from odoo import api as _api, registry as _registry
            try:
                resp = transport.post(
                    socket_path, "/refine-meeting",
                    {
                        "meeting_id": record_id,
                        "tenant": tenant,
                        "triggered_by": triggered_by,
                        "user_notes": instructions,
                    },
                    timeout,
                )
                status = resp.get("status", "?")
                msg = resp.get("message", "")
            except Exception as exc:
                status, msg = "error", f"{type(exc).__name__}: {exc}"

            with _registry(db_name).cursor() as new_cr:
                new_env = _api.Environment(new_cr, uid, {})
                rec = new_env["meeting.record"].browse(record_id).exists()
                if rec:
                    rec._bf_refine_bridge_reply(status, msg)

        self.env.cr.postcommit.add(
            lambda: threading.Thread(target=_run, daemon=True).start())

    def _bf_refine_bridge_reply(self, status, msg):
        """Consigner la réponse du pont à une demande de raffinement."""
        self.ensure_one()
        # `ok` ne veut dire QUE « le pont a pris la demande » : la passe
        # elle-même dure plusieurs minutes et c'est le pont qui écrira
        # `done`/`error` en la terminant. On garde donc « en cours » ici, et on
        # n'écrase jamais un état terminal déjà posé (course théorique sur une
        # passe très courte).
        if status == "ok":
            if self.refine_state == 'queued':
                self.set_refine_state('queued', msg)
        else:
            self.set_refine_state('error', msg or status)
        body = (
            f"<p><b>Raffinement /refine-meeting</b> — statut : "
            f"<code>{escape(status)}</code></p>"
        )
        if msg:
            body += f"<p>{escape(msg)}</p>"
        self.message_post(body=Markup(body), message_type="comment")

    def action_import_attendance(self):
        """Importer les invités de l'événement calendrier comme présences."""
        self.ensure_one()
        existing = self.attendance_ids.mapped('partner_id')
        source = self.calendar_event_id.partner_ids if self.calendar_event_id \
            else self.env['res.partner']
        for partner in source:
            if partner not in existing:
                self.env['meeting.attendance'].create({
                    'meeting_id': self.id,
                    'partner_id': partner.id,
                    'status': 'present',
                })

    def action_view_agenda(self):
        """Ouvrir l'ordre du jour lié."""
        self.ensure_one()
        if self.agenda_id:
            return {
                'type': 'ir.actions.act_window',
                'name': self.agenda_id.name,
                'res_model': 'meeting.agenda',
                'res_id': self.agenda_id.id,
                'views': [[False, 'form']],
            }

    def action_view_calendar_event(self):
        """Ouvrir l'événement calendrier lié."""
        self.ensure_one()
        if self.calendar_event_id:
            return {
                'type': 'ir.actions.act_window',
                'name': self.calendar_event_id.name,
                'res_model': 'calendar.event',
                'res_id': self.calendar_event_id.id,
                'views': [[False, 'form']],
            }

    def _bf_exchange_slug(self):
        """Fragment de nom de fichier, sûr sur les trois systèmes de fichiers."""
        self.ensure_one()
        base = self.room_name or self.name or 'compte-rendu'
        base = unicodedata.normalize('NFKD', base).encode('ascii', 'ignore').decode()
        base = re.sub(r'[^A-Za-z0-9]+', '-', base).strip('-').lower()
        return (base or 'compte-rendu')[:60]

    def _bf_exchange_attachment(self):
        """Pièce jointe portant la copie lisible par la machine, ou rien.

        Rattachée au compte rendu, pas au courriel : elle reste consultable
        après coup, et un renvoi la régénère plutôt que d'en empiler une
        deuxième.
        """
        self.ensure_one()
        if not self.exchange_include_json:
            return self.env['ir.attachment']
        payload = self.env['meeting.exchange'].build_payload(self)
        raw = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=False)
        date_part = (self.date or fields.Datetime.now()).strftime('%Y-%m-%d')
        name = f"compte-rendu-{self._bf_exchange_slug()}-{date_part}.json"
        existing = self.env['ir.attachment'].search([
            ('res_model', '=', 'meeting.record'),
            ('res_id', '=', self.id),
            ('name', '=', name),
        ], limit=1)
        values = {
            'name': name,
            'raw': raw.encode('utf-8'),
            'mimetype': 'application/json',
            'res_model': 'meeting.record',
            'res_id': self.id,
            'type': 'binary',
        }
        if existing:
            existing.write(values)
            return existing
        return self.env['ir.attachment'].create(values)

    # Les sujets du PDF viennent de `structured_notes_json`; ceux du corps du courriel
    # venaient des enregistrements `meeting.topic`. Deux sources pour la même chose.
    # Mesuré le 2026-11-04 sur trois bases vivantes : 714 comptes rendus portent des
    # sujets au courriel, et 3 n'en avaient aucun au PDF — leur PDF partait déjà
    # incomplet. Depuis que le courriel ne recopie plus les sujets et
    # renvoie au PDF joint, ce repli est ce qui garantit qu'aucun sujet ne se perd.
    _BF_PUCE = re.compile(r"<li[^>]*>(.*?)</li>", re.S | re.I)

    _BF_LIEN = re.compile(r"""<a\b[^>]*?\bhref\s*=\s*(["'])(.*?)\1[^>]*>(.*?)</a\s*>""", re.S | re.I)

    @api.model
    def _bf_texte_simple(self, fragment):
        """Texte simple d'un fragment HTML : le gabarit PDF échappe ce qu'il sort.

        Un lien dont le texte n'est pas l'adresse la garde entre parenthèses,
        « le document (https://…) » : le courriel ne recopie plus les sujets, le
        PDF est le seul endroit où elle reste, et `_bf_linkify` la refait lien.
        """
        def lien(m):
            adresse = _unescape(m.group(2)).strip()
            texte = re.sub(r"\s+", " ", _unescape(re.sub(r"<[^>]+>", " ", m.group(3)))).strip()
            if not re.match(r"https?://", adresse, re.I) or adresse in texte:
                return m.group(3)
            return f"{m.group(3)} ({m.group(2).strip()})" if texte else m.group(2).strip()
        sans_balise = re.sub(r"<[^>]+>", " ", self._BF_LIEN.sub(lien, fragment or ""))
        return re.sub(r"\s+", " ", _unescape(sans_balise)).strip()

    @api.model
    def _bf_points_de_html(self, fragment):
        """Les puces d'un sujet, une par entrée. Sans puce, le bloc entier fait un point."""
        if not fragment:
            return []
        points = [p for p in (self._bf_texte_simple(x) for x in self._BF_PUCE.findall(fragment)) if p]
        if points:
            return points
        reste = self._bf_texte_simple(fragment)
        return [reste] if reste else []

    def _bf_sujets_du_rapport(self, depuis_json):
        """Les sujets du PDF : le JSON structuré d'abord, les sujets de la fiche ensuite."""
        self.ensure_one()
        sujets = [s for s in self._iter_entries(depuis_json) if isinstance(s, dict)]
        if sujets:
            return sujets
        # ⚠️ Trier explicitement : `topic_ids` fraîchement créés sortent du cache dans
        # l'ordre de création, pas dans celui de `_order` (essai test_ordre_des_sujets).
        return [
            {"title": sujet.name or "", "points": self._bf_points_de_html(sujet.points_html)}
            for sujet in self.topic_ids.sorted(lambda s: (s.sequence or 0, s.id))
        ]

    def _get_report_data(self):
        """Prepare data for the PDF report template."""
        self.ensure_one()
        data = {}
        if self.structured_notes_json:
            try:
                loaded = json.loads(self.structured_notes_json)
            except (json.JSONDecodeError, TypeError, ValueError):
                loaded = None
            if isinstance(loaded, dict):
                data = loaded

        return {
            'today': fields.Date.context_today(self).strftime('%Y-%m-%d'),
            'date_display': _format_meeting_date_display(self),
            # Le gabarit PDF fait `t-foreach` là-dessus : une chaîne s'y
            # itérerait caractère par caractère.
            'topics': self._bf_sujets_du_rapport(data.get('topics')),
            'deliverables': self._iter_entries(data.get('deliverables')),
            'open_questions': self._iter_entries(data.get('open_questions')),
            'decision_count': len(self.decision_ids),
            # Le même compte que la liste « Action items » du même PDF.
            'task_count': len(self._action_tasks_for_report()),
            'participant_count': len(self.attendance_ids) or len(self.participant_ids),
        }
