"""Qui n'a pas confirmé.

Chaque invité porte un rôle : obligatoire (par défaut), facultatif, ou pour
information. Le rôle s'échange avec les agendas par le paramètre iCal `ROLE`
(RFC 5545 §3.2.16) : REQ-PARTICIPANT, OPT-PARTICIPANT, NON-PARTICIPANT.

L'organisateur, et lui seul, voit un signal quand un invité OBLIGATOIRE
- a refusé (rouge) ;
- n'a pas répondu alors que la rencontre est proche (orange, fenêtre réglable) ;
- a répondu « peut-être » (gris).
Chaque usager choisit où ce signal paraît (pastille au calendrier, tableau de
bord, « Votre journée »), quelles réponses comptent, et s'il ne veut voir que
les invités externes.

⛔ Rien ne part tout seul : la relance est un bouton, au plus une fois par jour
et par invité, et seulement vers les obligatoires sans réponse.
"""
import logging
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

ROLES = [
    ('req', 'Obligatoire'),
    ('opt', 'Facultatif'),
    ('info', 'Pour information'),
]
ROLE_TO_ICAL = {'req': 'REQ-PARTICIPANT', 'opt': 'OPT-PARTICIPANT', 'info': 'NON-PARTICIPANT'}
ICAL_TO_ROLE = {v: k for k, v in ROLE_TO_ICAL.items()}
# CHAIR (président de séance) reste obligatoire.
ICAL_TO_ROLE['CHAIR'] = 'req'

SIGNALS = [
    ('declined', 'Refus'),
    ('pending', 'Sans réponse'),
    ('tentative', 'Provisoire'),
]
# Le plus grave d'abord : c'est lui que porte la pastille.
SIGNAL_ORDER = ('declined', 'pending', 'tentative')
RELANCE_DELAI = timedelta(hours=20)


class CalendarAttendeeRole(models.Model):
    _inherit = 'calendar.attendee'

    bf_role = fields.Selection(
        ROLES, string="Rôle", default='req', required=True,
        help="Obligatoire : sa réponse compte pour le signal de l'organisateur. "
             "Facultatif ou pour information : il est invité, sa réponse ne "
             "déclenche rien. Transmis aux agendas (paramètre iCal ROLE).",
    )
    bf_rsvp_relance_date = fields.Datetime(
        string="Relancé le", readonly=True, copy=False,
        help="Dernière relance envoyée depuis le signal des réponses attendues.",
    )


class CalendarEventRsvp(models.Model):
    _inherit = 'calendar.event'

    bf_rsvp_signal = fields.Selection(
        SIGNALS, string="Réponses attendues",
        compute='_compute_bf_rsvp_signal',
        help="Pour l'organisateur seulement : le plus grave des signaux de ses "
             "invités obligatoires, selon ses préférences.",
    )
    bf_rsvp_detail = fields.Char(
        string="Détail des réponses attendues", compute='_compute_bf_rsvp_signal')

    # ------------------------------------------------------------- lecture

    def _bf_rsvp_is_mine(self, user):
        """Organisée par `user`, et vraiment chez nous."""
        self.ensure_one()
        if self.user_id != user or self.allday:
            return False
        if 'bf_event_status' in self._fields and self.bf_event_status == 'cancelled':
            return False
        if hasattr(self, '_bf_est_une_invitation_recue') and self._bf_est_une_invitation_recue():
            return False
        return True

    def _bf_rsvp_awaited(self, user, now=None):
        """`{signal: calendar.attendee}` des obligatoires à signaler, pour `user`.

        Vide si `user` n'organise pas, si la rencontre est passée, ou si ses
        préférences éteignent tout.
        """
        self.ensure_one()
        now = now or fields.Datetime.now()
        if not self.start or self.start < now or not self._bf_rsvp_is_mine(user):
            return {}
        prefs = user._bf_rsvp_prefs()
        organizer = user.partner_id
        attendees = self.sudo().attendee_ids.filtered(
            lambda a: a.bf_role == 'req' and a.partner_id and a.partner_id != organizer)
        if prefs['external_only']:
            attendees = attendees.filtered(
                lambda a: not a.partner_id.user_ids.filtered(lambda u: not u.share))
        found = {}
        if prefs['declined']:
            found['declined'] = attendees.filtered(lambda a: a.state == 'declined')
        if prefs['pending'] and self.start <= now + timedelta(days=prefs['window_days']):
            found['pending'] = attendees.filtered(lambda a: a.state == 'needsAction')
        if prefs['tentative']:
            found['tentative'] = attendees.filtered(lambda a: a.state == 'tentative')
        return {k: v for k, v in found.items() if v}

    def _bf_rsvp_describe(self, found):
        labels = dict(self._fields['bf_rsvp_signal']._description_selection(self.env))
        return " · ".join(
            "%s : %s" % (labels[key], ", ".join(found[key].partner_id.mapped('name')))
            for key in SIGNAL_ORDER if key in found)

    @api.depends('attendee_ids.state', 'attendee_ids.bf_role', 'user_id', 'start', 'allday')
    @api.depends_context('uid')
    def _compute_bf_rsvp_signal(self):
        user = self.env.user
        now = fields.Datetime.now()
        show = user._bf_rsvp_prefs()['show_calendar'] if user else False
        for event in self:
            found = event._bf_rsvp_awaited(user, now) if show and event.id else {}
            event.bf_rsvp_signal = next((k for k in SIGNAL_ORDER if k in found), False)
            event.bf_rsvp_detail = event._bf_rsvp_describe(found) or False

    @api.model
    def _bf_rsvp_rows(self, user, days):
        """Les rencontres de `user` qui attendent une réponse, pour le tableau
        de bord et « Votre journée ». Une liste de dicts, la plus proche d'abord."""
        now = fields.Datetime.now()
        events = self.sudo().search([
            ('user_id', '=', user.id),
            ('start', '>=', now),
            ('start', '<=', now + timedelta(days=days)),
            ('allday', '=', False),
        ], order='start asc', limit=200)
        rows = []
        for event in events:
            if 'bf_skip_dashboard' in event._fields and event.bf_skip_dashboard:
                continue
            found = event._bf_rsvp_awaited(user, now)
            if not found:
                continue
            signal = next(k for k in SIGNAL_ORDER if k in found)
            pending = found.get('pending', self.env['calendar.attendee'])
            rows.append({
                'event_id': event.id,
                'name': event.name or '',
                'date': event.start,
                'signal': signal,
                'detail': event._bf_rsvp_describe(found),
                'can_relance': bool(pending._bf_rsvp_relancables(now)),
            })
        return rows

    # ------------------------------------------------------------- relance

    def action_bf_rsvp_relancer(self):
        """Renvoie l'invitation aux obligatoires qui n'ont pas répondu.

        L'organisateur seul ; une fois par jour et par invité au plus.
        """
        self.ensure_one()
        self.check_access('write')
        if self.user_id != self.env.user:
            raise UserError(_("Seul l'organisateur relance ses invités."))
        if not self._bf_rsvp_is_mine(self.env.user):
            raise UserError(_("Cette rencontre ne se relance pas : annulée, sur une journée "
                              "entière, ou reçue d'un autre organisateur."))
        now = fields.Datetime.now()
        if not self.start or self.start < now:
            raise UserError(_("La rencontre est déjà commencée : rien à relancer."))
        if self.env['ir.config_parameter'].sudo().get_param('calendar.block_mail') \
                or self._skip_send_mail_status_update():
            raise UserError(_("Les invitations de cette rencontre ne partent pas par courriel."))
        found = self._bf_rsvp_awaited(self.env.user, now)
        cibles = found.get('pending', self.env['calendar.attendee'])
        if not cibles:
            # Hors fenêtre ou préférence éteinte : on relit les obligatoires
            # sans réponse directement, l'usager a cliqué exprès.
            cibles = self.sudo().attendee_ids.filtered(
                lambda a: a.bf_role == 'req' and a.state == 'needsAction'
                and a.partner_id != self.env.user.partner_id)
        # Seulement ceux à qui le cœur enverra vraiment : une adresse, et pas
        # soi-même (sinon « relancé » sans envoi).
        cibles = cibles._bf_rsvp_relancables(now).filtered(
            lambda a: (a.email or a.partner_id.email) and a._should_notify_attendee())
        if not cibles:
            raise UserError(_("Personne à relancer : chaque invité obligatoire sans réponse "
                              "a déjà été relancé dans la journée, ou n'a pas d'adresse."))
        cibles.sudo()._send_invitation_emails()
        # En SQL : un `write` passerait par bf_dav_server et changerait l'ETag de
        # l'événement chez tous les invités (comme `bf_ntfy_pushed_at`).
        self.env.cr.execute(
            "UPDATE calendar_attendee SET bf_rsvp_relance_date = %s WHERE id = ANY(%s)",
            (now, cibles.ids))
        cibles.invalidate_recordset(['bf_rsvp_relance_date'])
        self.message_post(
            body=_("Invitation renvoyée à : %s", ", ".join(cibles.partner_id.mapped('name'))),
            subtype_xmlid='mail.mt_note',
        )
        return len(cibles)

    # ---------------------------------------------------------------- .ics

    def _get_ics_file(self):
        """Pose `ROLE` sur chaque ATTENDEE du `.ics` (le cœur n'en écrit pas)."""
        result = super()._get_ics_file()
        try:
            import vobject
        except ImportError:  # pragma: no cover - vobject vient avec Odoo
            return result
        for event in self:
            ics = result.get(event.id)
            if not ics:
                continue
            try:
                cal = vobject.readOne(ics.decode('utf-8'))
                roles = {}
                for att in event.attendee_ids:
                    email = (att.email or att.partner_id.email or '').strip().lower()
                    if email:
                        roles[email] = ROLE_TO_ICAL.get(att.bf_role, 'REQ-PARTICIPANT')
                changed = False
                for line in cal.vevent.contents.get('attendee', []):
                    email = (line.value or '').split(':', 1)[-1].strip().lower()
                    role = roles.get(email)
                    if role:
                        line.params['ROLE'] = [role]
                        changed = True
                if changed:
                    result[event.id] = cal.serialize().encode('utf-8')
            except Exception:  # un .ics sans rôle vaut mieux que pas d'invitation
                _logger.exception("ROLE non posé dans le .ics de l'événement %s", event.id)
        return result


class CalendarAttendeeRelance(models.Model):
    _inherit = 'calendar.attendee'

    def write(self, vals):
        # Le rôle est la décision de l'organisateur. `user_can_edit` ouvre le
        # formulaire aux invités, et `calendar.attendee` leur est inscriptible :
        # sans ceci, un collègue se passait lui-même « pour information » pour
        # sortir du signal.
        if 'bf_role' in vals and not self.env.su and not self.env.user.has_group('base.group_system'):
            autres = self.filtered(lambda a: a.event_id.user_id != self.env.user)
            if autres:
                raise UserError(_("Seul l'organisateur de la rencontre fixe le rôle de ses invités."))
        return super().write(vals)

    def _bf_rsvp_relancables(self, now=None):
        now = now or fields.Datetime.now()
        return self.filtered(
            lambda a: not a.bf_rsvp_relance_date or a.bf_rsvp_relance_date <= now - RELANCE_DELAI)


class ResUsersRsvp(models.Model):
    _inherit = 'res.users'

    bf_rsvp_show_calendar = fields.Boolean(
        string="Pastille au calendrier", default=True,
        help="Sur vos rencontres, une pastille quand un invité obligatoire a "
             "refusé ou n'a pas répondu.")
    bf_rsvp_show_dashboard = fields.Boolean(
        string="Au tableau de bord des rencontres", default=True)
    bf_rsvp_show_digest = fields.Boolean(
        string="Dans « Votre journée »", default=True)
    bf_rsvp_window_days = fields.Integer(
        string="Sans réponse à moins de (jours)", default=2,
        help="Un invité qui n'a pas encore répondu n'est signalé qu'à partir de "
             "ce nombre de jours avant la rencontre.")
    bf_rsvp_signal_declined = fields.Boolean(string="Signaler les refus", default=True)
    bf_rsvp_signal_pending = fields.Boolean(string="Signaler les sans réponse", default=True)
    bf_rsvp_signal_tentative = fields.Boolean(string="Signaler les « peut-être »", default=True)
    bf_rsvp_external_only = fields.Boolean(
        string="Invités externes seulement", default=False,
        help="Ne signaler que les invités qui ne sont pas des collègues.")

    _BF_RSVP_FIELDS = [
        'bf_rsvp_show_calendar', 'bf_rsvp_show_dashboard', 'bf_rsvp_show_digest',
        'bf_rsvp_window_days', 'bf_rsvp_signal_declined', 'bf_rsvp_signal_pending',
        'bf_rsvp_signal_tentative', 'bf_rsvp_external_only',
    ]

    @property
    def SELF_READABLE_FIELDS(self):
        return super().SELF_READABLE_FIELDS + self._BF_RSVP_FIELDS

    @property
    def SELF_WRITEABLE_FIELDS(self):
        return super().SELF_WRITEABLE_FIELDS + self._BF_RSVP_FIELDS

    def _bf_rsvp_prefs(self):
        self.ensure_one()
        user = self.sudo()
        return {
            'show_calendar': user.bf_rsvp_show_calendar,
            'show_dashboard': user.bf_rsvp_show_dashboard,
            'show_digest': user.bf_rsvp_show_digest,
            # Bornée : l'usager l'écrit lui-même, et un nombre démesuré fait
            # déborder `now + timedelta`.
            'window_days': max(0, min(user.bf_rsvp_window_days or 0, 60)),
            'declined': user.bf_rsvp_signal_declined,
            'pending': user.bf_rsvp_signal_pending,
            'tentative': user.bf_rsvp_signal_tentative,
            'external_only': user.bf_rsvp_external_only,
        }
