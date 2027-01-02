"""Ligne d'affaires : numéros bloqués, heures d'ouverture, annonce de fermeture
.

Le PBX pose UNE question à Odoo pour chaque appel entrant sur la ligne
(``/bf_softphone/pbx/v1/inbound``). La réponse, dans cet ordre :

1. ``block``  : l'appelant est dans la liste des numéros bloqués (appel externe) ;
2. ``closed`` : la ligne est fermée (heures, jour férié ou forçage), l'appel
   part à l'annonce de fermeture puis à la messagerie ;
3. sinon la décision « ne pas déranger » du poste (``voicemail``, ``silent``,
   ``ring``).

Un appel d'un collègue (``internal``) ne passe que par l'étape 3.

⚠️ Tout échec rend ``ring`` : un Odoo muet ne doit jamais faire perdre d'appel.
"""

import base64
import hashlib
import io
import re
import wave
from datetime import timedelta

import pytz

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

HOURS_MODES = [
    ("open", "Always open"),
    ("auto", "Follow the business hours"),
    ("closed", "Closed"),
]
ANONYMOUS_ACTIONS = [
    ("ring", "Ring as usual"),
    ("voicemail", "Send to voicemail"),
    ("block", "Block"),
]
# Ce que les opérateurs mettent à la place d'un numéro masqué.
_ANONYMES = {"", "anonymous", "restricted", "unavailable", "unknown", "private", "0"}


def normalise_number(raw):
    """Clé de comparaison d'un numéro : E.164 pour un numéro nord-américain
    (5145550142, 1-514-555-0142, +1 514… → +15145550142), « +chiffres » pour
    le reste. Rien de composable : chaîne vide."""
    texte = str(raw or "").strip()
    chiffres = re.sub(r"\D", "", texte)
    if not chiffres:
        return ""
    if texte.startswith("+"):
        return "+" + chiffres        # déjà international : rien à deviner
    if chiffres.startswith("011") and len(chiffres) > 6:
        return "+" + chiffres[3:]    # préfixe international nord-américain
    if len(chiffres) == 10:
        return "+1" + chiffres
    return "+" + chiffres


def is_anonymous(raw):
    return str(raw or "").strip().lower() in _ANONYMES or not re.sub(r"\D", "", str(raw or ""))


class BfSoftphoneBlocked(models.Model):
    _name = "bf.softphone.blocked"
    _description = "Blocked caller"
    _order = "create_date desc, id desc"
    _rec_name = "number"

    number = fields.Char(required=True, index=True,
                         help="Stored normalized (+15145550142): any way of writing it matches.")
    note = fields.Char(help="Why this number is blocked.")
    # La société PAR DÉFAUT de l'usager : c'est celle que le PBX consulte pour
    # son poste, quelle que soit la société active de la session.
    company_id = fields.Many2one("res.company", required=True, index=True,
                                 default=lambda self: self.env.user.company_id)
    active = fields.Boolean(default=True)
    hit_count = fields.Integer("Blocked calls", readonly=True, default=0)
    last_hit = fields.Datetime("Last blocked call", readonly=True)

    _sql_constraints = [
        ("number_company_uniq", "unique(number, company_id)",
         "This number is already blocked."),
    ]

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if "number" in vals:
                vals["number"] = self._checked_number(vals["number"])
        return super().create(vals_list)

    def write(self, vals):
        if "number" in vals:
            vals["number"] = self._checked_number(vals["number"])
        return super().write(vals)

    @api.model
    def _checked_number(self, raw):
        numero = normalise_number(raw)
        if len(numero) < 8:
            raise ValidationError(_("This is not a phone number: %s", raw or ""))
        return numero

    @api.model
    def _hit(self, raw, company):
        """Le blocage de ``raw`` pour ``company``, compté ; ou un recordset vide."""
        numero = normalise_number(raw)
        if len(numero) < 8:
            return self.browse()
        rec = self.sudo().search([("number", "=", numero), ("company_id", "=", company.id)], limit=1)
        if rec:
            # Le blocage est décidé ; le compteur n'est qu'une indication. Deux
            # appels simultanés du même robot se heurtent (REPEATABLE READ) : le
            # savepoint garde l'échec du second pour lui, il reste bloqué.
            try:
                with self.env.cr.savepoint():
                    self.env.cr.execute(
                        "UPDATE bf_softphone_blocked SET hit_count = hit_count + 1,"
                        " last_hit = now() at time zone 'UTC' WHERE id = %s", (rec.id,))
                rec.invalidate_recordset(["hit_count", "last_hit"])
            except Exception:  # noqa: BLE001 - compteur seulement
                pass
        return rec


class ResCompany(models.Model):
    _inherit = "res.company"

    softphone_hours_mode = fields.Selection(
        HOURS_MODES, string="Business line hours", default="open", required=True,
        help="Always open: calls ring as usual. Follow the business hours: outside "
             "them (and on public holidays of the calendar), outside calls hear the "
             "closed greeting, then go to voicemail. Closed: always so.")
    softphone_hours_calendar_id = fields.Many2one(
        "resource.calendar", string="Business line calendar",
        help="Opening hours and public holidays of the business line. Empty: the "
             "company's working hours.")
    softphone_closed_greeting = fields.Binary(
        "Closed greeting", attachment=True,
        help="WAV, 8 kHz, mono, 16 bits: what the PBX plays outside business hours.")
    softphone_closed_greeting_sha = fields.Char(readonly=True, copy=False)
    softphone_hold_music = fields.Binary(
        "Hold music", attachment=True,
        help="What a caller hears while on hold or during a transfer. Any audio "
             "file is converted to WAV 8 kHz in the browser; 5 minutes at most, "
             "played in a loop. Empty: the PBX's default music.")
    softphone_hold_music_sha = fields.Char(readonly=True, copy=False)
    softphone_anonymous_action = fields.Selection(
        ANONYMOUS_ACTIONS, string="Calls without a number", default="ring", required=True,
        help="Outside calls whose number is hidden.")

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            self._softphone_greeting_vals(vals)
        return super().create(vals_list)

    def write(self, vals):
        self._softphone_greeting_vals(vals)
        return super().write(vals)

    @api.model
    def _softphone_greeting_vals(self, vals):
        self._softphone_hold_music_vals(vals)
        if "softphone_closed_greeting" not in vals:
            return
        data = vals.get("softphone_closed_greeting")
        if not data:
            vals["softphone_closed_greeting_sha"] = False
            return
        brut = base64.b64decode(data)
        try:
            with wave.open(io.BytesIO(brut)) as w:
                forme = (w.getnchannels(), w.getsampwidth(), w.getframerate())
                duree = w.getnframes() / float(w.getframerate() or 1)
        except (wave.Error, EOFError) as exc:
            raise ValidationError(_("The closed greeting must be a WAV file (%s).", exc)) from exc
        if forme != (1, 2, 8000):
            raise ValidationError(_(
                "The closed greeting must be WAV 8 kHz, mono, 16 bits (this one: %(ch)s channel(s), "
                "%(bits)s bits, %(hz)s Hz).", ch=forme[0], bits=forme[1] * 8, hz=forme[2]))
        if duree > 90:
            raise ValidationError(_("The closed greeting lasts %d seconds: 90 at most.", int(duree)))
        vals["softphone_closed_greeting_sha"] = hashlib.sha256(brut).hexdigest()

    @api.model
    def _softphone_hold_music_vals(self, vals):
        """Musique d'attente : WAV 8 kHz mono 16 bits, 5 s à 5 min."""
        if "softphone_hold_music" not in vals:
            return
        data = vals.get("softphone_hold_music")
        if not data:
            vals["softphone_hold_music_sha"] = False
            return
        brut = base64.b64decode(data)
        try:
            with wave.open(io.BytesIO(brut)) as w:
                forme = (w.getnchannels(), w.getsampwidth(), w.getframerate())
                duree = w.getnframes() / float(w.getframerate() or 1)
                trames = w.readframes(w.getnframes())
        except (wave.Error, EOFError) as exc:
            raise ValidationError(_("The hold music must be a WAV file (%s).", exc)) from exc
        if forme != (1, 2, 8000):
            raise ValidationError(_(
                "The hold music must be WAV 8 kHz, mono, 16 bits (this one: %(ch)s channel(s), "
                "%(bits)s bits, %(hz)s Hz).", ch=forme[0], bits=forme[1] * 8, hz=forme[2]))
        if not 5 <= duree <= 300:
            raise ValidationError(_(
                "The hold music lasts %d seconds: between 5 seconds and 5 minutes.", int(duree)))
        # Réécrit en WAV nu : des octets après le bloc « data » seraient servis
        # au PBX, qui pourrait les jouer comme du bruit.
        propre = io.BytesIO()
        with wave.open(propre, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(8000)
            w.writeframes(trames)
        brut = propre.getvalue()
        vals["softphone_hold_music"] = base64.b64encode(brut)
        vals["softphone_hold_music_sha"] = hashlib.sha256(brut).hexdigest()

    def _softphone_is_closed(self, when=None):
        """Vrai si la ligne d'affaires est fermée à ``when`` (UTC naïf, défaut :
        maintenant). « auto » sans calendrier : ouverte, on ne ferme pas par défaut."""
        self.ensure_one()
        if self.softphone_hours_mode == "open":
            return False
        if self.softphone_hours_mode == "closed":
            return True
        cal = self.softphone_hours_calendar_id or self.resource_calendar_id
        if not cal:
            return False
        debut = pytz.utc.localize(when or fields.Datetime.now())
        # Congés DU calendrier seulement : par défaut Odoo prend aussi tout congé
        # sans calendrier ni ressource, de n'importe quelle société.
        ouvert = cal.sudo()._work_intervals_batch(
            debut, debut + timedelta(minutes=1),
            domain=[("time_type", "=", "leave"), ("calendar_id", "=", cal.id)])[False]
        return not list(ouvert)


class ResUsers(models.Model):
    _inherit = "res.users"

    def _softphone_inbound_action(self, origin, caller):
        """Ce que fait un appel entrant sur la ligne de ce poste (voir l'en-tête)."""
        self.ensure_one()
        if origin == "external":
            company = self.company_id
            if is_anonymous(caller):
                regle = company.softphone_anonymous_action
                if regle == "block":
                    return "block"
                if regle == "voicemail":
                    return "voicemail"
            elif self.env["bf.softphone.blocked"]._hit(caller, company):
                return "block"
            if company._softphone_is_closed():
                return "closed"
        return self._softphone_dnd_action(origin)

    @api.model
    def softphone_block_number(self, number, note=False):
        """Bloque ``number`` pour la société de l'usager (bouton des Récents)."""
        if not self.env.user.has_group("bf_softphone.group_softphone_user"):
            raise AccessError(_("Phone access not allowed."))
        Blocked = self.env["bf.softphone.blocked"].sudo().with_context(active_test=False)
        numero = Blocked._checked_number(number)
        company = self.env.user.company_id
        rec = Blocked.search([("number", "=", numero), ("company_id", "=", company.id)], limit=1)
        if rec:
            rec.active = True
        else:
            rec = Blocked.create({"number": numero, "company_id": company.id,
                                  "note": note or _("Blocked from the phone by %s", self.env.user.name)})
        return rec.id

    @api.model
    def softphone_unblock_number(self, number):
        if not self.env.user.has_group("bf_softphone.group_softphone_user"):
            raise AccessError(_("Phone access not allowed."))
        numero = normalise_number(number)
        recs = self.env["bf.softphone.blocked"].sudo().search(
            [("number", "=", numero), ("company_id", "=", self.env.user.company_id.id)])
        recs.active = False
        return bool(recs)
