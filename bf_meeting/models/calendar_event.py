from datetime import timedelta

from markupsafe import Markup, escape

from odoo import _, api, fields, models
from odoo.osv import expression
from odoo.tools import is_html_empty

from .linkify import is_bare_url


class CalendarEvent(models.Model):
    """Extension de calendar.event pour le lien avec les comptes rendus."""
    _inherit = 'calendar.event'

    meeting_record_ids = fields.One2many(
        'meeting.record',
        'calendar_event_id',
        string='Comptes rendus (tous)',
    )
    meeting_record_id = fields.Many2one(
        'meeting.record',
        string='Compte rendu',
        compute='_compute_meeting_record_id',
        inverse='_inverse_meeting_record_id',
        help="Compte rendu lié à cette rencontre. Choisir un compte rendu "
             "existant pour le rattacher à cet événement (ou vider pour détacher).",
    )
    meeting_record_count = fields.Integer(
        string='Comptes rendus',
        compute='_compute_meeting_record_id',
    )

    meeting_agenda_ids = fields.One2many(
        'meeting.agenda',
        'calendar_event_id',
        string='Ordres du jour (tous)',
    )
    meeting_agenda_id = fields.Many2one(
        'meeting.agenda',
        string='Ordre du jour',
        compute='_compute_meeting_agenda_id',
        inverse='_inverse_meeting_agenda_id',
        help="Ordre du jour lié à cette rencontre. Choisir un OdJ existant "
             "pour le rattacher à cet événement (ou vider pour détacher).",
    )
    meeting_agenda_count = fields.Integer(
        string='Ordres du jour',
        compute='_compute_meeting_agenda_id',
    )

    bf_skip_agenda = fields.Boolean(
        string='Sans ordre du jour formel',
        help="Cocher pour les rencontres internes courtes ou récurrentes qui ne "
             "nécessitent pas d'ordre du jour formel.",
    )
    bf_skip_dashboard = fields.Boolean(
        string='Exclure du tableau de bord',
        help="Cocher pour masquer cette rencontre du tableau de bord des "
             "rencontres. Utile pour les rencontres dont on ne souhaite plus "
             "voir le suivi (one-shot, annulée en pratique, etc.) sans pour "
             "autant les marquer comme « sans OdJ formel ».",
    )
    bf_dashboard_skipped_steps = fields.Char(
        string='Étapes ignorées (tableau de bord)',
        default='',
        help="Liste séparée par virgules d'indices d'étapes (1-7) marquées "
             "comme non requises pour cette rencontre dans le tableau de bord. "
             "1=OdJ rédigé, 2=OdJ révisé, 3=OdJ envoyé, 4=Rencontre, "
             "5=CR rédigé, 6=CR révisé, 7=CR envoyé.",
    )
    bf_agenda_responsible_id = fields.Many2one(
        'res.users',
        string="Responsable de l'OdJ",
        default=lambda self: self._bf_default_responsible_id(),
        help="Personne responsable de préparer, réviser et envoyer l'ordre "
             "du jour. Par défaut : organisateur de la rencontre. Pilote le "
             "routage du digest quotidien.",
    )
    bf_minutes_responsible_id = fields.Many2one(
        'res.users',
        string='Responsable du CR',
        default=lambda self: self._bf_default_responsible_id(),
        help="Personne responsable de rédiger, réviser et envoyer le compte "
             "rendu. Par défaut : organisateur de la rencontre. Pilote le "
             "routage du digest quotidien.",
    )
    bf_needs_agenda = fields.Boolean(
        string="Besoin d'un ordre du jour",
        compute='_compute_bf_needs_agenda',
        search='_search_bf_needs_agenda',
        help="Vrai si la rencontre tombe dans l'horizon de préparation "
             "(ir.config_parameter bf_meeting.needs_agenda_horizon_days, "
             "30 jours par défaut), n'a pas d'ordre du jour lié et n'est pas "
             "marquée comme dispensée.",
    )

    # Horizon du témoin, en jours. Sans borne haute, il était vrai sur des
    # milliers de rencontres à venir d'une base réelle : des séries récurrentes
    # couraient des décennies en avant, et une poignée seulement tombait dans les
    # sept jours. Le filtre « Besoin d'un OdJ » cessait d'être une liste de travail.
    BF_NEEDS_AGENDA_HORIZON_DAYS = 30

    @api.model
    def _bf_default_responsible_id(self):
        """Utilisateur courant, seulement s'il peut réellement être responsable.

        Deux contextes produisent un « utilisateur courant » qui n'a rien à
        faire dans ce champ : un RDV pris depuis le site public est créé par
        le compte public (`share=True`), et une mise à jour de module tourne
        sous OdooBot (`active=False`). On retourne alors False et `create()`
        retombe sur l'organisateur de la rencontre.
        """
        user = self.env.user
        return user.id if (user.active and not user.share) else False

    def _bf_resolve_responsibles(self):
        """Recale les responsables OdJ/CR sur l'organisateur de la rencontre
        quand la valeur en place n'est pas un utilisateur interne actif."""
        for event in self:
            organizer = event.user_id
            if not (organizer and organizer.active and not organizer.share):
                continue
            vals = {}
            for fname in ('bf_agenda_responsible_id', 'bf_minutes_responsible_id'):
                current = event[fname]
                if not current or current.share or not current.active:
                    vals[fname] = organizer.id
            if vals:
                event.write(vals)

    @api.model_create_multi
    def create(self, vals_list):
        events = super().create(vals_list)
        events._bf_resolve_responsibles()
        # ⚠️ Un `onchange` ne se joue que dans un formulaire. Les rencontres
        # arrivent ici par la synchronisation Nextcloud, par la prise de
        # rendez-vous et par import — jamais par un formulaire. Sans ce relais,
        # une étiquette dispensant d'OdJ ne dispenserait de rien dans
        # exactement les cas où on la pose en lot.
        events._bf_apply_tag_skips()
        return events

    @api.depends('meeting_record_ids')
    def _compute_meeting_record_id(self):
        for event in self:
            event.meeting_record_id = event.meeting_record_ids[:1]
            event.meeting_record_count = len(event.meeting_record_ids)

    def _inverse_meeting_record_id(self):
        for event in self:
            target = event.meeting_record_id
            for existing in event.meeting_record_ids:
                if existing != target:
                    existing.calendar_event_id = False
            if target and target.calendar_event_id != event:
                target.calendar_event_id = event.id

    @api.depends('meeting_agenda_ids')
    def _compute_meeting_agenda_id(self):
        for event in self:
            event.meeting_agenda_id = event.meeting_agenda_ids[:1]
            event.meeting_agenda_count = len(event.meeting_agenda_ids)

    @api.model
    def default_get(self, fields_list):
        """Un OdJ par défaut ne vaut que s'il est encore à planifier.

        « Plus d'options » passe l'OdJ choisi en `default_meeting_agenda_id`,
        et ce contexte reste attaché à l'action du formulaire complet : un
        « Nouveau » depuis là reprenait le même OdJ, et l'enregistrer le
        déplaçait de la première rencontre vers la seconde.
        """
        res = super().default_get(fields_list)
        agenda_id = res.get('meeting_agenda_id')
        if agenda_id:
            agenda = self.env['meeting.agenda'].browse(agenda_id).exists()
            if not agenda or not agenda.bf_to_schedule:
                res.pop('meeting_agenda_id')
        # Les bascules « sans préparation » de la création rapide, par
        # des clés de contexte À NOUS. Un `default_bf_skip_*` suivrait le contexte
        # vers toute fiche qui porte un champ de ce nom (contact, projet, type
        # d'événement) ouverte depuis le formulaire complet.
        for cle, champ in (('bf_creation_rapide_sans_odj', 'bf_skip_agenda'),
                           ('bf_creation_rapide_hors_tableau', 'bf_skip_dashboard')):
            if self.env.context.get(cle) is True and champ in fields_list:
                res[champ] = True
        return res

    @api.onchange('meeting_agenda_id')
    def _onchange_meeting_agenda_id_fill_event(self):
        """Une rencontre neuve se remplit depuis l'ordre du jour choisi.

        Seulement une rencontre NEUVE, et seulement là où elle est vide. Une
        rencontre déjà enregistrée vient presque toujours d'un agenda synchronisé
        ou d'un rendez-vous ; son organisateur a déjà invité son monde, et lui
        ajouter des participants ici leur enverrait une seconde invitation.
        C'est alors l'OdJ qui suit la rencontre (`meeting.agenda.write`).

        ⚠️ La durée d'une rencontre neuve n'est jamais vide : le calendrier
        pose une heure par défaut. Celle de l'OdJ, quand il en a une, est un
        choix ; l'heure par défaut n'en est pas un.
        """
        for event in self:
            agenda = event.meeting_agenda_id
            if not agenda or event._origin.id:
                continue
            if not event.name:
                event.name = agenda._bf_event_title()
            # ⚠️ Une union, pas des commandes : sur une fiche neuve, une liste
            # de `link` assignée REMPLACE la valeur, et l'organisateur, invité
            # par défaut, disparaissait de sa propre rencontre.
            event.partner_ids |= agenda.participant_ids
            # « Plus d'options » rejoue cet onchange à l'ouverture du formulaire
            # complet : la durée choisie dans la création rapide doit tenir.
            # ⚠️ Pas de garde sur `default_duration` : la grille du calendrier
            # le pose TOUJOURS (`date_delay`), et la création rapide n'aurait
            # plus jamais pris la durée de l'OdJ. Seul « Plus d'options »
            # arrive avec l'OdJ déjà en contexte (notre patch JS).
            if agenda.duration_planned and not event.allday \
                    and self.env.context.get('default_meeting_agenda_id') != agenda.id:
                event.duration = agenda.duration_planned / 60.0
            # Chaque champ de l'OdJ va à son pendant. Le lien n'est
            # posé qu'en visio ou en hybride : une rencontre en personne ou au
            # téléphone n'a pas de salle virtuelle à annoncer.
            link = (agenda.videocall_location or '').strip()
            location = (agenda.location or '').strip()
            if link and agenda.meeting_type in ('video', 'hybrid'):
                if not event.videocall_location:
                    event.videocall_location = link
            elif link and not location:
                # Comme avant ce lot : hors visio, l'adresse va au lieu.
                location = link
            if location and not event.location:
                event.location = location
            if is_html_empty(event.description):
                description = agenda._bf_event_description()
                if description:
                    event.description = description

    def _inverse_meeting_agenda_id(self):
        for event in self:
            target = event.meeting_agenda_id
            for existing in event.meeting_agenda_ids:
                if existing != target:
                    existing.calendar_event_id = False
            if target and target.calendar_event_id != event:
                target.calendar_event_id = event.id

    @api.model
    def _bf_needs_agenda_horizon(self):
        """Fin de la fenêtre du témoin, ou False quand il n'y a pas de borne.

        ⚠️ Le calcul ET la recherche passent par ici. Un horizon posé d'un seul
        côté ferait mentir le filtre « Besoin d'un OdJ » par rapport à la
        bannière du formulaire, et c'est le genre d'écart qu'aucun essai ne
        voit s'il ne regarde qu'un des deux chemins.

        `0` (ou une valeur illisible) retire la borne et rend exactement le
        comportement d'avant cette borne.
        """
        brut = self.env['ir.config_parameter'].sudo().get_param(
            'bf_meeting.needs_agenda_horizon_days',
            self.BF_NEEDS_AGENDA_HORIZON_DAYS,
        )
        try:
            jours = int(brut)
        except (TypeError, ValueError):
            jours = self.BF_NEEDS_AGENDA_HORIZON_DAYS
        if jours <= 0:
            return False
        return fields.Datetime.now() + timedelta(days=jours)

    @api.depends('meeting_agenda_ids', 'bf_skip_agenda', 'start')
    def _compute_bf_needs_agenda(self):
        now = fields.Datetime.now()
        horizon = self._bf_needs_agenda_horizon()
        for event in self:
            event.bf_needs_agenda = bool(
                not event.bf_skip_agenda
                and not event.meeting_agenda_ids
                and event.start
                and event.start >= now
                and (not horizon or event.start <= horizon)
            )

    def _search_bf_needs_agenda(self, operator, value):
        if operator not in ('=', '!=') or not isinstance(value, bool):
            return [('id', '=', False)]
        positive = (operator == '=' and value) or (operator == '!=' and not value)
        now = fields.Datetime.now()
        horizon = self._bf_needs_agenda_horizon()
        domain = [
            ('bf_skip_agenda', '=', False),
            ('meeting_agenda_ids', '=', False),
            ('start', '>=', now),
        ]
        if horizon:
            domain.append(('start', '<=', horizon))
        if positive:
            return domain
        # ⚠️ Un '!' ne porte que sur le terme qui le suit : sans la forme
        # normale, il ne niait que la dispense.
        return ['!'] + expression.normalize_domain(domain)

    def _bf_all_attendees_internal(self):
        """Vrai quand aucun invité du dehors ne figure sur cette rencontre.

        ⚠️ Jumeau de `bf_calendar_invite._bf_outside_guests()`, écrit ici parce
        que ce module ne dépend pas de celui-là. Même piège tenu : `user_ids`
        masque les comptes archivés, donc `active_test=False`. Sans ça le
        partenaire d'un collègue PARTI redevient un « invité externe » et une
        rencontre d'équipe cesse d'en être une.
        """
        self.ensure_one()
        partners = self.attendee_ids.partner_id or self.partner_ids
        if not partners:
            return False
        return all(
            any(not u.share
                for u in p.with_context(active_test=False).user_ids)
            for p in partners
        )

    def _bf_agenda_link(self, partner=None):
        """Le lien vers l'ordre du jour de cette rencontre, ou False.

        Rend False dès qu'une condition manque, et c'est le point : une ligne
        « Ordre du jour » sans lien derrière est pire que pas de ligne.

        - aucun OdJ vivant (ni archivé, ni annulé) rattaché : False;
        - `partner` donné : ce partenaire doit porter un compte interne. C'est
          le chemin de l'invitation du cœur, qui rédige UN message par invité :
          la ligne ne paraît que dans la copie des collègues;
        - `partner` absent : toute la rencontre doit être interne. C'est le
          chemin d'un message unique pour toute la liste (bouton COURRIEL, avis
          de changement, rappel de la veille) et celui du `.ics`, qui est le
          même fichier pour tout le monde.

        Deux surfaces appellent avec un partenaire, et c'est le même
        raisonnement : l'invitation que le cœur rédige invité par invité
        (`calendar.attendee.bf_agenda_url`), et la copie poussée dans l'agenda
        Nextcloud d'une personne (`calendar_nextcloud_sync`, qui passe le
        propriétaire de l'agenda). Une surface par destinataire peut montrer le
        lien au collègue sans le montrer au client; un fichier unique, non.

        ⛔ C'est le lien INTERNE de la fiche, jamais celui de la page de
        contribution : son jeton est un secret partagé, il n'a rien à faire
        dans un courriel qu'un externe peut recevoir ou faire suivre.

        ⚠️ La lecture de `meeting_agenda_ids` passe par les règles
        d'enregistrement de l'appelant. Qui ne peut pas lire l'OdJ n'en met pas
        le lien dans un courriel : la ligne tombe, elle ne mène jamais à un
        refus d'accès.
        """
        agenda = self._bf_agenda_lisible(partner)
        if not agenda:
            return False
        base = self.env['ir.config_parameter'].sudo().get_param('web.base.url', '')
        if not base:
            return False
        return '%s/odoo/meeting.agenda/%s' % (base.rstrip('/'), agenda.id)

    def _bf_agenda_lisible(self, partner=None):
        """L'ordre du jour vivant de cette rencontre, s'il est montrable.

        Rend un ensemble **vide** dès qu'une condition manque. Toutes les
        surfaces qui montrent quelque chose de l'ordre du jour dans un envoi
        passent par ici : le lien (`_bf_agenda_link`) et la consigne de
        préparation (`_bf_agenda_brief_html`). Une seule décision, un seul
        endroit à corriger le jour où elle change.

        `partner` donné : ce partenaire doit porter un compte interne (surface
        par destinataire). `partner` absent : toute la rencontre doit être
        interne (fichier ou message unique pour toute la liste).
        """
        self.ensure_one()
        # 🔴 Une lecture sur un modèle sans ACL LÈVE, elle ne rend pas vide. Sans
        # cette garde, un interne qui n'a pas les Rencontres et qui invite
        # quelqu'un faisait échouer le rendu du corps de l'invitation, et le
        # courriel ne partait plus du tout, à personne (même piège que
        # dans `bf_calendar_mobile`).
        Agenda = self.env['meeting.agenda']
        if not Agenda.has_access('read'):
            return Agenda
        agenda = self.meeting_agenda_ids.filtered(
            lambda a: a.active and a.state != 'cancelled')[:1]
        if not agenda:
            return Agenda
        if partner is not None:
            if not any(not u.share
                       for u in partner.with_context(active_test=False).user_ids):
                return Agenda
        elif not self._bf_all_attendees_internal():
            return Agenda
        return agenda

    def _bf_agenda_brief_html(self, partner=None):
        """Objectifs, contexte et préparation de l'ordre du jour, ou ``False``.

        Ce qui manquait à l'invitation d'un collègue
        n'était pas un lien de plus : c'était de savoir **ce qu'il doit
        préparer** sans avoir à ouvrir quoi que ce soit. Le bloc ne paraît donc
        que là où il y a quelque chose à dire, et jamais chez un externe : il
        porte du contexte de projet.

        ⚠️ Même porte que le lien, par `_bf_agenda_lisible`. Et comme le lien,
        ça **ne lève jamais** : un bloc absent vaut mieux qu'une invitation qui
        ne part pas.

        Rend du `Markup` : les trois morceaux viennent de champs `Html` déjà
        assainis par Odoo, sauf `objectives` qui est du texte brut et qui est
        donc échappé ici, ses retours à la ligne compris.
        """
        agenda = self._bf_agenda_lisible(partner)
        if not agenda:
            return False
        morceaux = []
        objectifs = (agenda.objectives or '').strip()
        if objectifs:
            morceaux.append((_("Objectives"),
                             Markup('<br/>').join(
                                 escape(ligne) for ligne in objectifs.splitlines())))
        for titre, valeur in ((_("Context"), agenda.context_html),
                              (_("Preparation"), agenda.preparation_html)):
            if not is_html_empty(valeur):
                morceaux.append((titre, Markup(valeur)))
        if not morceaux:
            return False
        return Markup('').join(
            Markup('<p style="margin:0 0 8px 0;font-size:13px;line-height:20px;'
                   'color:#6b7280;font-weight:600;text-transform:uppercase;'
                   'letter-spacing:0.04em;">%s</p>'
                   '<div style="margin:0 0 16px 0;font-size:15px;line-height:24px;'
                   'color:#374151;font-weight:300;">%s</div>') % (titre, corps)
            for titre, corps in morceaux)

    def action_create_meeting_record(self):
        """Créer un compte rendu à partir de cet événement calendrier.

        Si l'événement a déjà un OdJ lié, le rattacher au compte rendu pour
        unifier la référence à la même rencontre.
        """
        self.ensure_one()
        partner_ids = self.attendee_ids.mapped('partner_id').ids
        duration_minutes = int((self.duration or 0) * 60)
        agenda = self.meeting_agenda_id

        vals = {
            'date': self.start,
            'room_name': self.name,
            # Une adresse seule au lieu est un lien de visio : elle n'y est pas
            # recopiée, le calcul du champ visio la reprend.
            'location': '' if is_bare_url(self.location) else (self.location or ''),
            'videocall_location': self.env['bf.meeting.link.mixin']._bf_event_video_link(self),
            'duration_minutes': duration_minutes,
            'calendar_event_id': self.id,
            # Seed Présences (the report's participant source), status « present ».
            'attendance_ids': [
                (0, 0, {'partner_id': pid, 'status': 'present'})
                for pid in partner_ids
            ],
            'organizer_id': self.user_id.id if self.user_id else False,
        }
        if agenda and agenda.project_id:
            vals['project_id'] = agenda.project_id.id
        record = self.env['meeting.record'].create(vals)

        if agenda and not agenda.meeting_record_id:
            agenda.write({
                'meeting_record_id': record.id,
                'state': 'done' if agenda.state in ('draft', 'confirmed') else agenda.state,
            })

        return {
            'type': 'ir.actions.act_window',
            'name': record.name,
            'res_model': 'meeting.record',
            'res_id': record.id,
            'views': [[False, 'form']],
        }

    def action_create_meeting_agenda(self):
        """Créer un OdJ rattaché à cet événement (le projet reste à choisir)."""
        self.ensure_one()
        partner_ids = self.attendee_ids.mapped('partner_id').ids
        duration_minutes = int((self.duration or 0) * 60)
        ctx = {
            'default_calendar_event_id': self.id,
            'default_date': self.start,
            'default_duration_planned': duration_minutes,
            'default_location': '' if is_bare_url(self.location) else (self.location or ''),
            'default_videocall_location':
                self.env['bf.meeting.link.mixin']._bf_event_video_link(self) or '',
            'default_participant_ids': [(6, 0, partner_ids)],
        }
        if self.user_id:
            ctx['default_organizer_id'] = self.user_id.id
        return {
            'type': 'ir.actions.act_window',
            'name': "Nouvel ordre du jour",
            'res_model': 'meeting.agenda',
            'view_mode': 'form',
            'views': [[False, 'form']],
            'target': 'current',
            'context': ctx,
        }

    def action_view_meeting_record(self):
        """Ouvrir le compte rendu lié."""
        self.ensure_one()
        if self.meeting_record_id:
            return {
                'type': 'ir.actions.act_window',
                'name': self.meeting_record_id.name,
                'res_model': 'meeting.record',
                'res_id': self.meeting_record_id.id,
                'views': [[False, 'form']],
            }

    def action_view_meeting_agenda(self):
        """Ouvrir l'OdJ lié."""
        self.ensure_one()
        if self.meeting_agenda_id:
            return {
                'type': 'ir.actions.act_window',
                'name': self.meeting_agenda_id.name,
                'res_model': 'meeting.agenda',
                'res_id': self.meeting_agenda_id.id,
                'views': [[False, 'form']],
            }

    # ------------------------------------------------------------------
    # Deux pastilles sur la vue Calendrier : OdJ et compte rendu
    # ------------------------------------------------------------------

    # Mêmes étapes que le tableau de bord, repliées en trois états par
    # document. Le tableau de bord en montre sept parce qu'il sert à savoir
    # QUOI faire ensuite ; une pastille de calendrier sert à savoir s'il reste
    # quelque chose à faire, et sept nuances dans une icône de dix pixels ne se
    # lisent pas.
    _BF_DOC_STATES = [
        ('none', 'Absent'),
        ('draft', 'Rédigé'),
        ('reviewed', 'Révisé'),
        ('sent', 'Envoyé'),
        ('skipped', 'Non requis'),
    ]

    bf_agenda_state = fields.Selection(
        _BF_DOC_STATES,
        string="État de l'OdJ",
        compute='_compute_bf_doc_states',
        store=True,
        help="Avancement de l'ordre du jour, résumé pour la pastille de la "
             "vue Calendrier. Reprend les étapes 1 à 3 du tableau de bord.",
    )
    bf_minutes_state = fields.Selection(
        _BF_DOC_STATES,
        string='État du compte rendu',
        compute='_compute_bf_doc_states',
        store=True,
        help="Avancement du compte rendu, résumé pour la pastille de la vue "
             "Calendrier. Reprend les étapes 5 à 7 du tableau de bord.",
    )

    # ⚠️ Aucun `default=` sur ces deux champs, et c'est délibéré : un défaut sur
    # un champ calculé stocké remplit la valeur à la création, le champ cesse
    # d'être « à calculer » et le calcul n'est jamais joué. Le symptôme serait
    # le pire possible — une valeur plausible (« Absent ») sur une rencontre qui
    # a bel et bien un OdJ. Le calcul rend déjà 'none' quand il n'y a rien.
    @api.depends('meeting_agenda_ids', 'meeting_agenda_ids.state',
                 'meeting_agenda_ids.email_sent_date',
                 'meeting_agenda_ids.active',
                 'meeting_record_ids', 'meeting_record_ids.report_state',
                 'meeting_record_ids.active',
                 'bf_skip_agenda', 'bf_skip_dashboard')
    def _compute_bf_doc_states(self):
        """Les deux états, stockés.

        ⚠️ Stockés, et c'est le point : la vue calendrier lit ses lignes par un
        `search_read` sur TOUS les champs déclarés dans l'arch. Un calcul non
        stocké se rejouerait donc par événement affiché — plusieurs centaines
        en vue mois — et chacun traverserait l'OdJ et le compte rendu. Stocké,
        c'est une colonne.

        L'OdJ lit `email_sent_date` et non `sent_date` : le second est posé à
        la simple ouverture du composeur et compterait comme envoyé un OdJ
        qu'on a seulement regardé. Voir `meeting.agenda.send_state`.
        """
        for event in self:
            # La dispense l'emporte, même quand un document existe déjà.
            #
            # C'est ce que fait déjà le tableau de bord : `bf_skip_agenda` en
            # retire la LIGNE ENTIÈRE, sans regarder s'il y a un OdJ. Les deux
            # surfaces doivent dire la même chose, sinon le bouton « Aucune
            # préparation » sort la rencontre du tableau de bord tout en
            # laissant sa pastille allumée dans la grille — ce qui s'est
            # exactement produit à l'essai.
            #
            # Et c'est la bonne lecture : une pastille répond « reste-t-il
            # quelque chose à faire ? ». Sur une rencontre dispensée, non.
            if event.bf_skip_agenda or event.bf_skip_dashboard:
                event.bf_agenda_state = 'skipped'
                event.bf_minutes_state = 'skipped'
                continue

            # Un OdJ vivant passe devant un OdJ annulé, comme dans la vue du
            # tableau de bord (`ORDER BY (ma.state = 'cancelled'), ma.id`) :
            # un OdJ annulé puis refait garde sa rencontre.
            #
            # Les archivés sont écartés À LA MAIN, comme le fait la vue
            # (`ma.active = true`) : la lecture d'un One2many ne les filtre que
            # si le contexte de l'appelant porte `active_test`, et un recalcul
            # joué sous `active_test=False` retiendrait un OdJ archivé.
            agenda = event.meeting_agenda_ids.filtered('active').sorted(
                lambda a: (a.state == 'cancelled', a.id))[:1]
            record = event.meeting_record_ids.filtered('active')[:1]

            # Un OdJ annulé (« Rencontre annulée ») sort la
            # rencontre du tableau de bord et du digest, sauf si son compte
            # rendu existe déjà. La pastille suit : sans compte rendu, plus rien
            # à faire, donc « non requis » des deux côtés ; avec un compte rendu
            # (OdJ annulé pour absence, compte rendu rédigé ensuite), l'OdJ est
            # « non requis » et le compte rendu garde son avancement.
            #
            # Seul l'OdJ annulé est lu ici. L'annulation du calendrier
            # (`bf_event_status`) vient de bf_calendar_invite, que ce module ne
            # requiert pas : un champ qui n'est pas le nôtre ne se met pas dans
            # un `@api.depends`.
            cancelled = agenda.state == 'cancelled'
            if cancelled and not record:
                event.bf_agenda_state = 'skipped'
                event.bf_minutes_state = 'skipped'
                continue

            if cancelled:
                event.bf_agenda_state = 'skipped'
            elif agenda:
                if agenda.email_sent_date:
                    event.bf_agenda_state = 'sent'
                elif agenda.state in ('confirmed', 'done'):
                    event.bf_agenda_state = 'reviewed'
                else:
                    event.bf_agenda_state = 'draft'
            else:
                event.bf_agenda_state = 'none'

            if record:
                if record.report_state == 'sent':
                    event.bf_minutes_state = 'sent'
                elif record.report_state == 'reviewed':
                    event.bf_minutes_state = 'reviewed'
                else:
                    event.bf_minutes_state = 'draft'
            else:
                event.bf_minutes_state = 'none'

    @api.model
    def _bf_recompute_cancelled_agenda_states(self):
        """Refaire les deux pastilles STOCKÉES des rencontres dont un OdJ est annulé.

        Une pastille stockée ne se recalcule qu'au changement d'une de ses
        dépendances : celles que l'ancien code avait posées sur des OdJ déjà
        annulés (« rédigé », « absent ») resteraient. Appelé par la migration
        18.0.3.71.0 ; rejouable sans effet.
        """
        events = self.with_context(active_test=False).search(
            [('meeting_agenda_ids.state', '=', 'cancelled')])
        for name in ('bf_agenda_state', 'bf_minutes_state'):
            self.env.add_to_compute(self._fields[name], events)
        self.env.flush_all()
        return len(events)

    # ------------------------------------------------------------------
    # Étiquettes qui dispensent d'OdJ et de compte rendu
    # ------------------------------------------------------------------

    @api.onchange('categ_ids')
    def _onchange_categ_ids_bf_skip(self):
        """Coche les dispenses portées par les étiquettes choisies.

        Un `onchange` et non un calcul : les deux cases restent modifiables à
        la main sur une rencontre précise, et un champ calculé les rendrait au
        prochain enregistrement. L'étiquette pose la valeur par défaut, elle ne
        la confisque pas.

        Ne décoche jamais. Retirer l'étiquette « Interne » d'une rencontre ne
        veut pas dire qu'on réclame soudain un ordre du jour formel pour elle,
        et une case qui se décoche toute seule ferait réapparaître sur le
        tableau de bord des rencontres qu'on en avait délibérément sorties.
        """
        for event in self:
            tags = event.categ_ids
            if any(tags.mapped('bf_skip_agenda')):
                event.bf_skip_agenda = True
            if any(tags.mapped('bf_skip_dashboard')):
                event.bf_skip_dashboard = True

    def write(self, vals):
        res = super().write(vals)
        if 'categ_ids' in vals:
            self._bf_apply_tag_skips()
        return res

    def _bf_apply_tag_skips(self):
        """Pose les dispenses portées par les étiquettes, sans jamais les retirer.

        Ne décoche jamais : retirer l'étiquette « Interne » d'une rencontre ne
        veut pas dire qu'on réclame soudain un ordre du jour formel pour elle,
        et une case qui se décoche toute seule ferait réapparaître sur le
        tableau de bord des rencontres qu'on en avait délibérément sorties.
        """
        for event in self:
            tags = event.categ_ids
            if not tags:
                continue
            vals = {}
            if any(tags.mapped('bf_skip_agenda')) and not event.bf_skip_agenda:
                vals['bf_skip_agenda'] = True
            if any(tags.mapped('bf_skip_dashboard')) and not event.bf_skip_dashboard:
                vals['bf_skip_dashboard'] = True
            if vals:
                event.write(vals)


class CalendarRecurrence(models.Model):
    """Une série masquée du tableau de bord des rencontres.

    Posé par « Masquer toute la série » sur une carte : la vue
    `meeting_dashboard_line` écarte toutes les occurrences de la série, celles
    qu'elle créera plus tard comprises. Recopié (`copy=True`) quand le
    calendrier coupe la série en deux (« cette occurrence et les suivantes »).
    """
    _inherit = 'calendar.recurrence'

    bf_skip_dashboard = fields.Boolean(
        string="Exclue du tableau de bord des rencontres",
        default=False,
        copy=True,
        help="Les occurrences de cette série ne paraissent plus au tableau de "
             "bord des rencontres ni dans le résumé du matin.",
    )


class CalendarAttendee(models.Model):
    """Le lien vers l'ordre du jour, à hauteur d'un invité.

    Pourquoi un champ et pas l'appel de méthode : le corps de l'invitation que
    le cœur envoie tout seul est un QWeb **en ligne** dans le `body_html` d'un
    `mail.template`, et une méthode privée y a déjà rendu « 'NoneType' object
    is not callable » (essais de `bf_calendar_invite` 6.x). Quand ce rendu
    échoue, le courriel ne part plus du tout, à personne. La lecture d'un champ,
    elle, passe partout.
    """
    _inherit = 'calendar.attendee'

    bf_agenda_url = fields.Char(
        string="Lien vers l'ordre du jour",
        compute='_compute_bf_agenda_url',
        help="Lien vers l'ordre du jour de la rencontre, vide quand il n'y en "
             "a pas, quand cet invité n'est pas un collègue interne, ou quand "
             "le lecteur n'a pas accès aux ordres du jour.",
    )

    @api.depends('event_id', 'partner_id')
    def _compute_bf_agenda_url(self):
        for attendee in self:
            attendee.bf_agenda_url = attendee.event_id._bf_agenda_link(
                attendee.partner_id) or ''
