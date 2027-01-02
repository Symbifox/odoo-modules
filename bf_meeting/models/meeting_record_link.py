"""Rattacher un compte rendu à sa rencontre du calendrier.

Bien des comptes rendus n'avaient pas de `calendar_event_id`. Le tableau de bord les disait « sans compte rendu »
(des comptes rendus envoyés, mais sans lien), et tout ce qui lit le lien en
était faussé : projet et catégorie, temps de parole, heures de travail, état
du consentement, mode Sensible de la page du rendez-vous.

La règle : **automatique si sûr, sinon proposé**.

- Candidats : événements actifs, pas d'une journée entière, non annulés, sans
  compte rendu, le même jour civil que le compte rendu au fuseau de son
  organisateur. Le processeur de rencontres date souvent ses fiches d'une heure
  de remplissage (00:00 ou 12:00 UTC pile) : ce jour UTC compte aussi.
- **Sûr** : une personne externe en commun (ou la même organisation externe),
  ou, entre internes seulement, deux personnes en commun.
- **Probable** : quelqu'un d'autre que l'organisateur en commun, ou un début à
  15 minutes près. Il est seulement proposé, jamais posé seul.
- Un appel ou un message vocal n'a pas de rencontre au calendrier : il n'a
  jamais de candidat (`_bf_is_call`).
- Automatique seulement s'il y a UN seul candidat sûr.

Rattacher fait aussi, côté serveur, ce que l'écran faisait à la création depuis
l'événement : organisateur, présences si la fiche n'en a aucune, et lien avec
l'OdJ de la rencontre. Sans cela, le lien ne corrigeait rien de ce qui le lit.
"""
import logging
import re
from datetime import datetime, time, timedelta

import pytz
from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

# Titres que le processeur donne aux appels et aux messages vocaux.
_CALL_TITLE = re.compile(
    r"^\s*(appel|call)\b|message vocal|voicemail|callrecord", re.IGNORECASE)
# Heures de remplissage du processeur : la date seule est fiable.
_FILLER_TIMES = (time(0, 0), time(12, 0))
# Un début à ce nombre de minutes près rend un événement « probable ».
_NEAR_MINUTES = 15
# Rattrapage quotidien : fenêtre et lot.
_CATCHUP_DAYS = 180
_CATCHUP_BATCH = 1000


class MeetingRecordLink(models.Model):
    _inherit = 'meeting.record'

    # ------------------------------------------------------------ candidats

    def _bf_is_call(self):
        self.ensure_one()
        return self.meeting_type == 'phone' or bool(_CALL_TITLE.search(self.name or ''))

    def _bf_link_partners(self):
        """Les personnes de la fiche : présences et participants (ancien champ)."""
        self.ensure_one()
        return self.attendance_ids.partner_id | self.participant_ids

    @api.model
    def _bf_internal_partners(self, partners):
        """Ceux qui sont des collègues : un usager interne, actif ou archivé.

        Archivé compris : un ancien employé reste un collègue pour les
        rencontres d'avant son départ.
        """
        users = partners.sudo().with_context(active_test=False).user_ids
        return users.filtered(lambda u: not u.share).partner_id & partners

    def _bf_link_window(self):
        """Début et fin (UTC naïf) des jours où chercher la rencontre."""
        self.ensure_one()
        tz_name = self.organizer_id.tz or self.env.user.tz or 'UTC'
        try:
            tz = pytz.timezone(tz_name)
        except pytz.UnknownTimeZoneError:
            tz = pytz.UTC
        date = self.date
        days = {pytz.UTC.localize(date).astimezone(tz).date()}
        if date.time() in _FILLER_TIMES:
            days.add(date.date())
        start = min(tz.localize(datetime.combine(d, time.min)) for d in days)
        end = max(tz.localize(datetime.combine(d, time.max)) for d in days)
        return (start.astimezone(pytz.UTC).replace(tzinfo=None),
                end.astimezone(pytz.UTC).replace(tzinfo=None))

    def _bf_event_candidates(self):
        """Les rencontres possibles de cette fiche, la plus sûre et la plus proche d'abord.

        Rend une liste de dicts ``{'event': calendar.event, 'sure': bool,
        'minutes': int}``. Lecture en sudo : le compte du processeur ne lit pas
        tous les agendas. Ce qui en sort est borné par les personnes en commun
        (un probable sans personne en commun doit commencer à 15 minutes près).
        """
        self.ensure_one()
        if self.calendar_event_id or not self.date or self._bf_is_call():
            return []
        # Copie d'un compte rendu d'ailleurs (échange par courriel ou miroir de
        # fédération) : `exchange_source_ref` est posé dès la création, alors que
        # `federation_is_mirror` ne l'est qu'après.
        if self.exchange_source_ref or (
                'federation_is_mirror' in self._fields and self.federation_is_mirror):
            return []
        start, end = self._bf_link_window()
        Event = self.env['calendar.event'].sudo()
        domain = [
            ('start', '>=', start), ('start', '<=', end),
            ('allday', '=', False),
        ]
        if 'bf_event_status' in Event._fields:
            domain.append(('bf_event_status', '!=', 'cancelled'))
        events = Event.search(domain).filtered(
            lambda e: not e.meeting_record_ids.filtered('active'))
        if not events:
            return []

        mine = self._bf_link_partners()
        organizer = self.organizer_id.partner_id
        internal = self._bf_internal_partners(mine | events.partner_ids)
        mine_ext = mine - internal
        mine_ext_orgs = mine_ext.commercial_partner_id
        precise = self.date.time() not in _FILLER_TIMES

        result = []
        for event in events:
            theirs = event.partner_ids
            theirs_ext = theirs - internal
            common = mine & theirs
            sure = bool(common & mine_ext) or bool(
                mine_ext and theirs_ext
                and mine_ext_orgs & theirs_ext.commercial_partner_id)
            minutes = int(abs((event.start - self.date).total_seconds()) // 60)
            near = precise and minutes <= _NEAR_MINUTES
            if sure or (common - organizer) or near:
                result.append({'event': event, 'sure': sure, 'minutes': minutes})
        result.sort(key=lambda c: (not c['sure'], c['minutes'], c['event'].id))
        return result

    @api.model
    def _bf_record_candidates_for_event(self, event):
        """Les comptes rendus sans rencontre qui pourraient être ceux de cet événement."""
        if not event or event.allday:
            return []
        day = timedelta(days=1, hours=14)
        records = self.search([
            ('calendar_event_id', '=', False),
            ('processing_state', '=', False),
            ('date', '>=', event.start - day),
            ('date', '<=', event.start + day),
        ])
        result = []
        for record in records:
            for cand in record._bf_event_candidates():
                if cand['event'] == event:
                    result.append({'record': record, 'sure': cand['sure'],
                                   'minutes': cand['minutes']})
        result.sort(key=lambda c: (not c['sure'], c['minutes'], c['record'].id))
        return result

    # ------------------------------------------------------------ rattacher

    def _bf_link_event(self, event, auto=False, created=False):
        """Rattacher cette fiche à `event`, et faire ce que l'écran faisait.

        - `calendar_event_id` ;
        - l'organisateur, s'il manque ;
        - les présences, si la fiche n'en a aucune : les invités qui n'ont pas
          décliné, « présent » comme à la création depuis l'événement ;
        - l'OdJ de la rencontre, s'il n'a pas encore de compte rendu, et son
          projet si la fiche n'en a pas.
        Note interne au fil : qui a rattaché, et à quoi. Aucun courriel.
        """
        self.ensure_one()
        if self.calendar_event_id:
            raise UserError(_("Ce compte rendu est déjà rattaché à une rencontre."))
        if event.meeting_record_ids.filtered('active'):
            raise UserError(_("Cette rencontre a déjà un compte rendu."))
        # Le contexte coupe la relance par les présences créées ici même.
        record = (self.sudo() if auto else self).with_context(bf_meeting_no_auto_link=True)
        vals = {'calendar_event_id': event.id}
        if not record.organizer_id and event.user_id and not event.user_id.share:
            vals['organizer_id'] = event.user_id.id
        # Présences et projet : à la main seulement. Posés par l'automate, un
        # rattachement faux déplacerait des tâches et créditerait des heures
        # « fiables » (bf_work_hours_meeting) à des invités qui n'ont jamais
        # répondu.
        # `created` : la rencontre vient d'être créée avec les présents
        # du CR pour invités ; une fiche sans présence n'en reçoit aucune
        # (l'organisateur y devenait « présent »).
        if not auto and not created and not record.attendance_ids:
            partners = event.attendee_ids.filtered(
                lambda a: a.state == 'accepted').partner_id | event.user_id.partner_id
            vals['attendance_ids'] = [
                (0, 0, {'partner_id': pid, 'status': 'present'}) for pid in partners.ids]
        agenda = event.sudo().meeting_agenda_id if auto else event.meeting_agenda_id
        if agenda and agenda.state == 'cancelled':
            agenda = agenda.browse()
        if not auto and agenda and not agenda.meeting_record_id and agenda.project_id \
                and not record.project_id:
            vals['project_id'] = agenda.project_id.id
        record.write(vals)
        if agenda and not agenda.meeting_record_id:
            agenda_vals = {'meeting_record_id': record.id}
            if agenda.state in ('draft', 'confirmed'):
                agenda_vals['state'] = 'done'
            (agenda.sudo() if auto else agenda).write(agenda_vals)
        who = _("automatiquement (même jour, mêmes personnes)") if auto \
            else _("par %s", self.env.user.name)
        # La rencontre vient d'être créée depuis ce compte
        # rendu. La note le dit, et dit qu'aucune invitation n'est partie.
        if created:
            body = Markup(_(
                "Rencontre « %(event)s » du %(date)s créée au calendrier après coup, %(who)s. "
                "Aucune invitation n'a été envoyée.")) % {
                'event': event.name or '',
                'date': self._bf_local_stamp(event.start),
                'who': who,
            }
        else:
            # Markup % échappe chaque valeur une fois, et une seule.
            body = Markup(_("Rattaché à la rencontre « %(event)s » du %(date)s, %(who)s.")) % {
                'event': event.name or '',
                'date': fields.Datetime.to_string(event.start)[:16],
                'who': who,
            }
        record.message_post(
            body=body,
            message_type='comment',
            subtype_xmlid='mail.mt_note',
        )
        return True

    def _bf_auto_link_event(self):
        """Rattacher seules les fiches qui ont UN candidat sûr. Rend le nombre rattaché.

        Ne lève jamais : un échec ici ne doit pas faire échouer la création
        d'un compte rendu ni la passe du processeur.
        """
        if self.env.context.get('bf_meeting_no_auto_link'):
            return 0
        linked = 0
        for record in self:
            if record.calendar_event_id or record.processing_state or not record.active:
                continue
            try:
                with self.env.cr.savepoint():
                    sure = [c for c in record._bf_event_candidates() if c['sure']]
                    if len(sure) == 1:
                        record._bf_link_event(sure[0]['event'], auto=True)
                        linked += 1
            except Exception:
                _logger.warning("Rattachement automatique du compte rendu %s impossible",
                                record.id, exc_info=True)
        return linked

    def _bf_local_stamp(self, value):
        """Une date UTC, à l'heure de la société, avec son fuseau (« 19:09 EST »).

        La société d'abord, comme les titres d'OdJ (`meeting.agenda._bf_local_day`,
        3.83.2) : pour un usager en Pacific/Auckland, un appel de Montréal de 19 h 09
        se lisait le lendemain à 13 h 09. À défaut, l'organisateur, puis l'usager.
        """
        self.ensure_one()
        if not value:
            return ''
        tz_name = ((self.company_id or self.env.company).partner_id.tz
                   or self.organizer_id.tz or self.env.user.tz or 'UTC')
        try:
            tz = pytz.timezone(tz_name)
        except pytz.UnknownTimeZoneError:
            tz = pytz.UTC
        return pytz.UTC.localize(value).astimezone(tz).strftime('%Y-%m-%d %H:%M %Z')

    def action_bf_link_event(self, event_id):
        """Rattacher à la main (tableau de bord), avec les droits de l'usager."""
        self.ensure_one()
        event = self.env['calendar.event'].browse(int(event_id)).exists()
        if not event:
            raise UserError(_("Cette rencontre n'existe plus."))
        self.check_access('write')
        self._bf_link_event(event, auto=False)
        return True

    # ------------------------------------------------------------ crochets

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records.filtered(lambda r: not r.calendar_event_id)._bf_auto_link_event()
        return records

    def bf_processing_fill(self, vals):
        res = super().bf_processing_fill(vals)
        # Une fiche en échec ou archivée peut disparaître en chemin.
        self.exists().filtered(lambda r: not r.calendar_event_id)._bf_auto_link_event()
        return res

    @api.model
    def _cron_bf_link_events(self):
        """Rattrapage quotidien : les fiches des 180 derniers jours sans rencontre."""
        records = self.sudo().search([
            ('calendar_event_id', '=', False),
            ('processing_state', '=', False),
            ('meeting_type', '!=', 'phone'),
            ('date', '>=', fields.Datetime.now() - timedelta(days=_CATCHUP_DAYS)),
        ], order='date desc', limit=_CATCHUP_BATCH)
        records = records.filtered(lambda r: not r._bf_is_call())
        linked = records._bf_auto_link_event()
        _logger.info("Rattachement des comptes rendus : %d sur %d", linked, len(records))
        return linked


class MeetingAttendanceLink(models.Model):
    """Les présences arrivent souvent après la fiche.

    Le processeur remplit le compte rendu, puis pose les présences par un
    appel à part : à la fin du remplissage, la fiche n'a encore personne et
    aucun candidat n'est sûr. On retente donc quand des présences arrivent sur
    une fiche sans rencontre, sans attendre le rattrapage du lendemain.
    """
    _inherit = 'meeting.attendance'

    @api.model_create_multi
    def create(self, vals_list):
        attendances = super().create(vals_list)
        attendances.meeting_id.filtered(
            lambda r: not r.calendar_event_id)._bf_auto_link_event()
        return attendances
