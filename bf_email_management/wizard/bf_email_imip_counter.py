"""Proposer une autre heure à l'organisateur d'une invitation reçue .

Le geste qu'un invité fait dans Google, fait depuis Odoo : un iMIP
``METHOD:COUNTER`` (RFC 5546 §3.2.7) part à l'organisateur, avec la réponse
(oui, peut-être, non) et une note, et l'heure proposée se retient dans
l'agenda (plage de ``bf_calendar_hold``, lien mou).

Le fichier est fait depuis l'invitation REÇUE, gardée en pièce sur l'événement,
et non depuis les champs d'Odoo : l'organisateur ne reconnaît sa
rencontre que par son propre UID, son ``RECURRENCE-ID`` et son ``SEQUENCE``,
que nos champs ne gardent pas tous. Sans ce fichier, rien ne part.
"""

import base64
import logging
from datetime import date, datetime, timedelta

import pytz
from markupsafe import Markup, escape

from odoo import api, fields, models, tools
from odoo.exceptions import UserError
from odoo.tools import format_datetime, format_time

_logger = logging.getLogger(__name__)

PARTSTAT_STATE = {
    "ACCEPTED": "accepted",
    "TENTATIVE": "tentative",
    "DECLINED": "declined",
}


def _utc_naif(valeur):
    """Un DTSTART de vobject (date, datetime à fuseau ou flottant) en UTC naïf."""
    if isinstance(valeur, datetime):
        if valeur.tzinfo:
            return valeur.astimezone(pytz.utc).replace(tzinfo=None)
        return valeur
    return None


def adresse_invitee(source, uid, candidates):
    """L'adresse sous laquelle la boîte est invitée dans ``source``.

    L'organisateur ne rattache une proposition qu'à un invité qu'il connaît :
    un alias ou une seconde identité doit répondre sous l'adresse invitée, pas
    sous celle de l'usager. ``None`` si aucune ne figure.
    """
    import vobject

    cal = vobject.readOne(source)
    for vevent in cal.contents.get("vevent", []):
        prop = getattr(vevent, "uid", None)
        if prop is None or (prop.value or "").strip() != uid:
            continue
        for ligne in vevent.contents.get("attendee", []):
            valeur = (ligne.value or "").strip()
            adresse = valeur[7:] if valeur.lower().startswith("mailto:") else valeur
            if adresse.strip().lower() in candidates:
                return adresse.strip()
    return None


def nom_organisateur(source, uid):
    """Le nom (CN) de l'organisateur dans ``source``, ou ``""``."""
    import vobject

    try:
        cal = vobject.readOne(source)
    except Exception:  # noqa: BLE001 - un nom manquant n'empêche rien
        return ""
    for vevent in cal.contents.get("vevent", []):
        prop = getattr(vevent, "uid", None)
        if prop is None or (prop.value or "").strip() != uid:
            continue
        org = vevent.contents.get("organizer")
        if org:
            return ((org[0].params.get("CN") or [""])[0] or "").strip().strip('"')
    return ""


def construire_counter(source, uid, adresse, nom, partstat, debut, fin, commentaire,
                       affiche=None):
    """Le texte du COUNTER, fait depuis l'invitation reçue ``source``.

    ``debut``, ``fin`` et ``affiche`` (l'heure que l'événement d'Odoo montre)
    sont des datetimes UTC naïfs (convention d'Odoo). Lève ``ValueError`` quand
    la source ne porte pas l'UID demandé.

    Une invitation récurrente reçue devient UN événement chez nous (la collecte
    ne lit pas la RRULE) : le COUNTER nomme donc cette occurrence-là par un
    RECURRENCE-ID et ne porte ni RRULE, ni RDATE, ni EXDATE. Sans quoi il
    proposerait de déplacer toute la série.
    """
    import vobject

    cal = vobject.readOne(source)
    memes = [v for v in cal.contents.get("vevent", [])
             if getattr(v, "uid", None) is not None and (v.uid.value or "").strip() == uid]
    if not memes:
        raise ValueError("UID absent de l'invitation reçue")
    # Le VEVENT dont l'heure est celle que l'événement montre (une exception
    # de la série), sinon le maître.
    def _montre(v):
        if not affiche or "dtstart" not in v.contents:
            return False
        valeur = v.dtstart.value
        if isinstance(valeur, datetime):
            return _utc_naif(valeur) == affiche
        return isinstance(valeur, date) and valeur == affiche.date()

    cible = next((v for v in memes if _montre(v)), None)
    if cible is None:
        # ⚠️ vobject range la propriété sous « recurrence-id ».
        cible = next((v for v in memes if "recurrence-id" not in v.contents), memes[0])
    journee = "dtstart" in cible.contents and not isinstance(cible.dtstart.value, datetime)
    for vevent in list(cal.contents.get("vevent", [])):
        if vevent is not cible:
            cal.contents["vevent"].remove(vevent)
    if "method" in cal.contents:
        del cal.contents["method"]
    cal.add("method").value = "COUNTER"
    if "rrule" in cible.contents and "recurrence-id" not in cible.contents \
            and "dtstart" in cible.contents:
        rid = cible.add("recurrence-id")
        rid.value = cible.dtstart.value
        if "TZID" in cible.dtstart.params:
            rid.params["TZID"] = list(cible.dtstart.params["TZID"])
    for nom_prop in ("attendee", "valarm", "dtstart", "dtend", "duration",
                     "dtstamp", "comment", "rrule", "rdate", "exdate", "exrule"):
        if nom_prop in cible.contents:
            del cible.contents[nom_prop]
    if journee:
        # Journée entière : des dates, du même type que le RECURRENCE-ID.
        fin_jour = fin.date() if fin.date() > debut.date() else debut.date() + timedelta(days=1)
        cible.add("dtstart").value = debut.date()
        cible.add("dtend").value = fin_jour
    else:
        cible.add("dtstart").value = pytz.utc.localize(debut)
        cible.add("dtend").value = pytz.utc.localize(fin)
    cible.add("dtstamp").value = pytz.utc.localize(datetime.utcnow().replace(microsecond=0))
    ligne = cible.add("attendee")
    ligne.value = "mailto:%s" % adresse
    if nom:
        ligne.params["CN"] = [nom.replace('"', "'")]
    ligne.params["PARTSTAT"] = [partstat]
    ligne.params["ROLE"] = ["REQ-PARTICIPANT"]
    if commentaire:
        cible.add("comment").value = commentaire
    return cal.serialize()


class BfEmailImipCounter(models.TransientModel):
    _name = "bf.email.imip.counter"
    _description = "Propose another time to the organizer"

    event_id = fields.Many2one("calendar.event", string="Meeting", required=True,
                               ondelete="cascade")
    organizer = fields.Char(related="event_id.x_imip_organizer", string="Organizer")
    start = fields.Datetime(string="From", required=True)
    stop = fields.Datetime(string="To", required=True)
    partstat = fields.Selection(
        [("TENTATIVE", "Maybe"), ("DECLINED", "No"), ("ACCEPTED", "Yes")],
        string="Your answer", required=True, default="TENTATIVE",
        help="What the organizer reads next to your proposal, as in "
             "Google: \"has replied Maybe and proposed a new time\".",
    )
    note = fields.Text(string="Note", help="Optional. Sent to the "
                                           "organizer with the proposal.")

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        event = self.env["calendar.event"].browse(res.get("event_id")).exists()
        if event:
            res.setdefault("start", event.start)
            res.setdefault("stop", event.stop)
        return res

    # ------------------------------------------------------------------

    def _source_ics(self):
        """Le dernier ``.ics`` reçu pour cet événement, en texte."""
        self.ensure_one()
        piece = self.env["ir.attachment"].sudo().search([
            ("res_model", "=", "calendar.event"),
            ("res_id", "=", self.event_id.id),
            ("mimetype", "=", "text/calendar"),
            ("name", "=like", "invitation-%"),
        ], order="id desc", limit=1)
        if not piece or not piece.datas:
            return ""
        return base64.b64decode(piece.datas).decode("utf-8", "replace")

    def _check(self):
        self.ensure_one()
        event = self.event_id
        if not event.x_imip_uid or not event.x_imip_organizer:
            raise UserError(self.env._(
                "This meeting was not received as an invitation: there is "
                "no organizer to propose another time to."))
        event.check_access("write")
        if event.user_id != self.env.user:
            raise UserError(self.env._(
                "Only the person this invitation was sent to can propose another time."))
        if not self.start or not self.stop or self.stop <= self.start:
            raise UserError(self.env._("The proposed time must end after it starts."))
        if self.start <= fields.Datetime.now():
            raise UserError(self.env._("The proposed time is already past."))
        if self.start == event.start and self.stop == event.stop:
            raise UserError(self.env._("The proposed time is the current time of the meeting."))

    def action_send(self):
        self.ensure_one()
        self._check()
        event = self.event_id
        user = self.env.user
        source = self._source_ics()
        if not source:
            raise UserError(self.env._(
                "The original invitation file is not kept on this "
                "meeting, so the organizer's calendar could not recognize "
                "the proposal. Nothing was sent."))
        note = (self.note or "").strip()
        try:
            candidates = set(self.env["bf.email"].sudo()._get_self_addresses(user) or [])
            adresse = adresse_invitee(source, event.x_imip_uid, candidates) \
                or (user.email_normalized or user.email or "").strip()
            if not adresse:
                raise UserError(self.env._("Your user has no email address."))
            texte = construire_counter(
                source, event.x_imip_uid, adresse, user.partner_id.name,
                self.partstat, self.start, self.stop, note, affiche=event.start)
        except UserError:
            raise
        except Exception as exc:  # noqa: BLE001 - dit à l'usager, rien ne part
            _logger.warning("bf_email iMIP: COUNTER non fabriqué pour %s : %s", event.id, exc)
            raise UserError(self.env._(
                "The original invitation could not be read. Nothing was sent.")) from exc

        # La plage d'abord (bf_calendar_hold) : le courriel brandé est rendu
        # sur elle, comme le refus. Sans ce module, le courriel nu d'avant.
        plage = None
        if hasattr(event, "_bf_hold_counter_sent"):
            plage = event._bf_hold_counter_sent(user.partner_id, self.start, self.stop, note)
        mail = self.env["mail.mail"]
        if plage and hasattr(plage, "_bf_proposal_send_counter"):
            lang = user.lang or self.env.lang
            mail = plage.with_context(lang=lang)._bf_proposal_send_counter(
                texte,
                tools.formataddr((user.partner_id.name or "", adresse)),
                event.x_imip_organizer,
                answer=self._reponse(lang),
                organizer_name=nom_organisateur(source, event.x_imip_uid),
            )
        if not mail:
            mail = self._envoyer(event, user, texte, note, adresse)
        # Ma propre réponse, comme elle part : l'organisateur la lira à côté de
        # la proposition. Écrite sans bruit (aucun avis du cœur).
        etat = PARTSTAT_STATE.get(self.partstat)
        mien = event.attendee_ids.filtered(lambda a: a.partner_id == user.partner_id)
        if etat and mien:
            mien.sudo().with_context(
                tracking_disable=True, mail_notrack=True,
                no_mail_to_attendees=True, dont_notify=True,
            ).write({"state": etat})
        if plage is None:
            event.sudo()._message_log(body=escape(self.env._(
                "You proposed another time to the organizer: %(start)s - "
                "%(stop)s (UTC).",
                start=self.start, stop=self.stop)))
        _logger.info("bf_email iMIP: COUNTER envoyé pour %s (mail.mail %s)", event.id, mail.id)
        return {"type": "ir.actions.act_window_close"}

    def _reponse(self, lang):
        """« Peut-être », « Non », « Oui », dans la langue du courriel."""
        env = self.with_context(lang=lang).env
        return dict(self._fields["partstat"]._description_selection(env)).get(self.partstat, "")

    def _quand(self, lang):
        """« mardi 15 décembre 2026, 8 h 00 - 9 h 00 (Pacific/Auckland) »."""
        tz = (self.env.user.tz or "America/Toronto")
        env = self.with_context(lang=lang).env
        jour = format_datetime(env, self.start, tz=tz, dt_format="EEEE d MMMM y")

        def heure(valeur):
            return format_time(env, valeur, tz=tz, time_format="short",
                               lang_code=lang).replace(" ", "\N{NO-BREAK SPACE}")

        return "%s, %s - %s (%s)" % (jour, heure(self.start), heure(self.stop), tz)

    def _envoyer(self, event, user, texte, note, adresse):
        """Le courriel au seul organisateur, l'iMIP en pièce ``text/calendar``.

        Le courriel NU, seulement quand ``bf_calendar_hold`` n'est pas là pour
        le rendre au gabarit de la marque (``_bf_proposal_send_counter``,
        depuis 1.1.3). Court et lisible pour un humain ; c'est le fichier qui
        parle à son agenda.
        """
        lang = user.lang or self.env.lang
        env = self.with_context(lang=lang).env
        reponse = self._reponse(lang)
        sujet = env._("New time proposed: %(name)s", name=event.name or "")
        lignes = [
            env._("%(name)s proposes another time for this meeting:", name=user.partner_id.name or ""),
            self._quand(lang),
            env._("Answer: %(answer)s", answer=reponse),
        ]
        corps = Markup("").join(Markup("<p>%s</p>") % ligne for ligne in lignes)
        if note:
            corps += Markup("<blockquote>%s</blockquote>") % note
        piece = self.env["ir.attachment"].sudo().create({
            "name": "invite.ics",
            "mimetype": "text/calendar",
            "datas": base64.b64encode(texte.encode("utf-8")),
            "res_model": "mail.message",
            "res_id": 0,
        })
        return self.env["mail.mail"].sudo().create({
            "subject": sujet,
            # L'adresse invitée, au nom de l'usager : c'est elle que
            # l'organisateur connaît (alias, seconde identité).
            "email_from": tools.formataddr((user.partner_id.name or "", adresse)),
            # Sans lui, la réponse écrite de l'organisateur part au catchall de
            # la société.
            "reply_to": tools.formataddr((user.partner_id.name or "", adresse)),
            "email_to": event.x_imip_organizer,
            "body_html": corps,
            "attachment_ids": [(4, piece.id)],
            "auto_delete": False,
        })
