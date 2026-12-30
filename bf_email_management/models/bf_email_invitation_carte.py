"""Carte d'invitation dans l'aperçu de la boîte.

Avant : une invitation reçue ne montrait qu'une petite icône d'agenda dans la
liste, et l'aperçu donnait le corps HTML du client d'agenda de l'expéditeur
(Google, Outlook, Zoom), écrit à l'heure de l'expéditeur. Pour savoir quand
c'était chez soi, s'il y avait un lien de visio et si la plage était libre, il
fallait ouvrir l'agenda à côté.

La carte dit, en tête de l'aperçu : ce que c'est (invitation, annulation,
réponse, nouvelle heure proposée), quand, À L'HEURE DU LECTEUR, où, le lien de
visio, qui organise, ce que j'ai répondu, ce qui se chevauche dans MON agenda,
et un bouton pour ouvrir la rencontre que la relève a déjà créée.

PAS de boutons de réponse : ce module n'envoie pas de réponse iMIP (REPLY) à
un organisateur externe, et un « Accepter » ici ne préviendrait personne.

🔴 La carte reprend les gardes de la relève.
Le fichier vient d'un inconnu : un co-invité connaît l'UID de la rencontre et
peut écrire un CANCEL à son nom, ou usurper le `From:` de l'organisateur. La
relève l'ignore ; une carte qui l'aurait rattaché à la VRAIE rencontre (badge
de ma réponse, bouton « Voir à l'agenda », fond d'annulation) aurait donné
l'air d'une confirmation du système à ce que le système a refusé. Un fichier
non vérifié garde son contenu, mais sans rattachement, sans style
d'annulation, et avec la mention « Non vérifié ».

Lecture seule. Une carte qui ne se calcule pas n'empêche jamais l'aperçu :
toute erreur rend ``False`` et l'aperçu s'affiche comme avant.
"""
import base64
import email as email_mod
import email.policy
import logging
from datetime import timedelta
from email.message import EmailMessage
from email.utils import parseaddr
from urllib.parse import urlsplit

import pytz

from odoo import _, api, fields, models
from odoo.exceptions import AccessError
from odoo.osv import expression
from odoo.tools import LazyTranslate
from odoo.tools.misc import format_date, format_datetime

from . import imip

_logger = logging.getLogger(__name__)
_lt = LazyTranslate(__name__)

# Libellés paresseux : rendus par `str()` dans la langue du lecteur.
_LIBELLES_METHODE = {
    "REQUEST": _lt("Invitation"),
    "PUBLISH": _lt("Event"),
    "ADD": _lt("Occurrence added"),
    "CANCEL": _lt("Cancellation"),
    "REPLY": _lt("Guest reply"),
    "COUNTER": _lt("New time proposed"),
    "DECLINECOUNTER": _lt("Counter-proposal declined"),
    "REFRESH": _lt("Update request"),
}

# Méthodes que seul l'organisateur envoie ; les autres viennent d'un invité.
_METHODES_D_ORGANISATEUR = ("REQUEST", "PUBLISH", "ADD", "CANCEL", "DECLINECOUNTER")

_LIBELLES_REPONSE = {
    "ACCEPTED": _lt("has accepted"),
    "TENTATIVE": _lt('answered "maybe"'),
    "DECLINED": _lt("has declined"),
    "DELEGATED": _lt("has delegated"),
    "NEEDS-ACTION": _lt("has not answered yet"),
}

# Au plus trois conflits : la carte signale, l'agenda détaille.
_CONFLITS_MAX = 3


class BfEmailInvitationCarte(models.Model):
    _inherit = "bf.email"

    @api.model
    def inbox_get_body(self, email_id, load_images=False):
        data = super().inbox_get_body(email_id, load_images=load_images)
        rec = self.browse(int(email_id))
        data["invitation"] = rec._bf_carte_invitation()
        return data

    # ------------------------------------------------------------------
    # La carte
    # ------------------------------------------------------------------
    def _bf_carte_invitation(self):
        """Le contenu de la carte, ou ``False`` (pas une invitation, illisible)."""
        self.ensure_one()
        if not (self.is_invitation or self.has_calendar_part):
            return False
        try:
            msg = self._bf_message_agenda()
            if msg is None:
                return False
            evenements = imip.parse_imip_events(msg)
            if not evenements:
                return False
            # La série plutôt qu'une de ses exceptions quand le courriel porte
            # les deux : c'est elle que l'objet du courriel annonce.
            ev = next((e for e in evenements if not e.get("recurrence_id")),
                      evenements[0])
            autres = sum(1 for e in evenements if e.get("uid") == ev.get("uid")) - 1
            return self._bf_carte_depuis(ev, msg, autres=autres)
        except Exception:  # noqa: BLE001 - la carte ne casse jamais l'aperçu
            _logger.warning("bf_email : carte d'invitation non calculée pour #%s",
                            self.id, exc_info=True)
            return False

    def _bf_message_agenda(self):
        """Le message qui porte l'agenda : la copie brute, sinon la pièce
        `text/calendar` du message de chatter (passerelle, chatter)."""
        if self.raw_rfc822:
            return email_mod.message_from_bytes(
                base64.b64decode(self.raw_rfc822), policy=email.policy.default)
        if self.mail_message_id:
            # Sans `sudo` : comme `get_preview_attachments`, ce que le lecteur
            # ne peut pas lire est simplement absent.
            try:
                pieces = self.mail_message_id.attachment_ids.filtered(
                    lambda a: (a.mimetype or "").lower().startswith("text/calendar"))
                brut = pieces[:1].raw if pieces else b""
            except AccessError:
                return None
            if brut:
                msg = EmailMessage()
                msg["From"] = self.email_from or ""
                # Le verdict DMARC de notre serveur, s'il a été gardé.
                entetes = email_mod.message_from_string(
                    (self.raw_headers or "") + "\n\n")
                for verdict in entetes.get_all("Authentication-Results") or []:
                    msg["Authentication-Results"] = str(verdict)
                msg.set_content(brut.decode("utf-8", errors="replace"),
                                subtype="calendar")
                return msg
        return None

    def _bf_expediteur_verifie(self, ev, methode, msg):
        """Les gardes de la relève : pas d'échec DMARC, et l'expéditeur EST
        l'organisateur (invitation, annulation) ou un invité (réponse)."""
        expediteur = parseaddr(str(msg.get("From", "")))[1].strip().lower()
        if not expediteur or imip.dmarc_failed(msg):
            return False
        if methode in _METHODES_D_ORGANISATEUR:
            return (ev.get("organizer") or "") == expediteur
        return expediteur in (ev.get("attendees") or [])

    def _bf_carte_depuis(self, ev, msg, autres=0):
        user = self.env.user
        tz = pytz.timezone(user.tz or "America/Montreal")
        methode = (ev.get("method") or "REQUEST").upper()
        debut, fin = self._bf_instants(ev)
        verifie = self._bf_expediteur_verifie(ev, methode, msg)
        organisateur = ev.get("organizer") or ""
        nom_orga = ev.get("organizer_cn") or ""
        carte = {
            "method": methode,
            "label": str(_LIBELLES_METHODE.get(methode) or methode.title()),
            "summary": ev.get("summary") or "",
            "when": self._bf_quand(ev, debut, fin, tz),
            "allday": bool(ev.get("allday")),
            "tz": user.tz or "America/Montreal",
            "location": "" if ev.get("location") == ev.get("conference") else (ev.get("location") or ""),
            "conference": self._bf_lien_sur(ev.get("conference")),
            # Le nom (CN) est un texte libre de l'expéditeur : l'adresse suit.
            "organizer": ("%s <%s>" % (nom_orga, organisateur)
                          if nom_orga and organisateur else nom_orga or organisateur),
            "verified": verifie,
            "unverified_reason": "" if verifie else (
                _("the sender is not the organizer")
                if methode in _METHODES_D_ORGANISATEUR
                else _("the sender is not a guest")),
            "cancelled": verifie and (methode == "CANCEL"
                                      or ev.get("status") == "CANCELLED"),
            "comment": (ev.get("comment") or "").strip(),
            "other_events": autres,
            "answer": "",
            "event_id": False,
            "my_state": "",
            "conflicts": [],
        }
        if methode == "REPLY":
            expediteur = parseaddr(str(msg.get("From", "")))[1].strip().lower()
            reponse = (ev.get("partstats") or {}).get(expediteur) or ""
            if reponse:
                carte["answer"] = "%s %s" % (
                    parseaddr(str(msg.get("From", "")))[0] or expediteur,
                    str(_LIBELLES_REPONSE.get(reponse) or reponse.lower()))
        rencontres = self._bf_rencontres_liees(ev)
        if ev.get("recurrence_id"):
            # Une occurrence précise : celle-là, ou rien (une exception
            # déplacée ne se retrouve pas à son heure d'origine).
            visee = fields.Datetime.to_datetime(ev["recurrence_id"])
            rencontre = rencontres.filtered(lambda r: r.start == visee)[:1]
        else:
            # Une série : la prochaine occurrence plutôt que la première,
            # souvent passée.
            maintenant = fields.Datetime.now()
            rencontre = (rencontres.filtered(lambda r: r.stop and r.stop >= maintenant)[:1]
                         or rencontres[:1])
        if rencontre and verifie:
            carte["event_id"] = rencontre.id
            moi = rencontre.attendee_ids.filtered(
                lambda a: a.partner_id == user.partner_id)[:1]
            if moi:
                etats = dict(moi._fields["state"]._description_selection(self.env))
                carte["my_state"] = etats.get(moi.state, moi.state)
        if debut and fin and not carte["allday"] and not carte["cancelled"]:
            carte["conflicts"] = self._bf_conflits(debut, fin, rencontres, tz)
        return carte

    # ------------------------------------------------------------------
    # Outils
    # ------------------------------------------------------------------
    @staticmethod
    def _bf_instants(ev):
        """Début et fin en UTC naïf, ou (None, None).

        Une fin qui ne vient pas APRÈS le début (DTEND fautif, ou
        égal) est oubliée. La carte affichait « 14:00 – 13:00 », et les
        chevauchements cherchaient dans un intervalle vide.
        """
        if ev.get("allday"):
            return None, None
        try:
            debut = fields.Datetime.to_datetime(ev.get("start"))
            fin = fields.Datetime.to_datetime(ev.get("stop"))
        except (TypeError, ValueError):
            return None, None
        if debut and fin and fin <= debut:
            fin = None
        return debut, fin

    def _bf_quand(self, ev, debut, fin, tz):
        """« lundi 12 janvier 2027, 14:00 – 14:30 », à l'heure du lecteur."""
        if ev.get("allday"):
            jour = fields.Date.to_date(ev.get("start"))
            dernier = fields.Date.to_date(ev.get("stop")) if ev.get("stop") else jour
            # DTEND d'un jour entier est EXCLUSIF (RFC 5545).
            if dernier and dernier > jour:
                dernier = dernier - timedelta(days=1)
            texte = format_date(self.env, jour, date_format="EEEE d MMMM y")
            if dernier and dernier != jour:
                texte += " – " + format_date(self.env, dernier, date_format="EEEE d MMMM y")
            return texte + _(" (all day)")
        if not debut:
            return ""
        local_debut = pytz.utc.localize(debut).astimezone(tz)
        texte = format_datetime(self.env, debut, tz=tz.zone,
                                dt_format="EEEE d MMMM y, HH:mm")
        if fin:
            local_fin = pytz.utc.localize(fin).astimezone(tz)
            if local_fin.date() == local_debut.date():
                texte += " – " + local_fin.strftime("%H:%M")
            else:
                texte += " – " + format_datetime(self.env, fin, tz=tz.zone,
                                                 dt_format="EEEE d MMMM y, HH:mm")
        return texte

    @staticmethod
    def _bf_lien_sur(url):
        """Le lien de visio s'il est en http(s), sinon "" : il finit dans un
        `href`, et un `javascript:` venu d'un courriel n'y a pas sa place."""
        url = (url or "").strip()
        try:
            return url if urlsplit(url).scheme in ("http", "https") else ""
        except ValueError:
            return ""

    def _bf_rencontres_liees(self, ev):
        """Les rencontres que porte cet UID (relève, Nextcloud, ICS), parmi
        celles du lecteur, de la plus ancienne à la plus récente. Toutes, pas
        une : deux copies du même UID ne sont pas un chevauchement."""
        Event = self.env["calendar.event"]
        champs = [f for f in ("x_imip_uid", "x_nc_uid", "bf_ics_uid") if f in Event._fields]
        uid = ev.get("uid")
        if not champs or not uid:
            return Event
        uids = [uid]
        original, _coupure = imip.google_source_uid(uid)
        if original:
            uids.append(original)
        domaine = expression.OR([[(f, "in", uids)] for f in champs])
        domaine = expression.AND([domaine, [
            "|", ("user_id", "=", self.env.user.id),
            ("partner_ids", "in", self.env.user.partner_id.id)]])
        return Event.search(domaine, order="start asc", limit=200)

    def _bf_conflits(self, debut, fin, rencontres, tz):
        """Mes rencontres qui chevauchent la plage, hors celle-ci et hors ce
        que j'ai refusé. Libellés à l'heure du lecteur."""
        moi = self.env.user.partner_id
        Event = self.env["calendar.event"]
        domaine = [
            ("partner_ids", "in", moi.id),
            ("start", "<", fields.Datetime.to_string(fin)),
            ("stop", ">", fields.Datetime.to_string(debut)),
            ("allday", "=", False),
        ]
        if "show_as" in Event._fields:
            domaine.append(("show_as", "=", "busy"))
        if rencontres:
            domaine.append(("id", "not in", rencontres.ids))
        conflits = []
        for e in Event.search(domaine, order="start asc", limit=_CONFLITS_MAX * 3):
            ligne = e.attendee_ids.filtered(lambda a: a.partner_id == moi)[:1]
            if ligne and ligne.state == "declined":
                continue
            d = pytz.utc.localize(e.start).astimezone(tz)
            f = pytz.utc.localize(e.stop).astimezone(tz)
            conflits.append({
                "id": e.id,
                "name": e.name or "",
                "when": "%s – %s" % (d.strftime("%H:%M"), f.strftime("%H:%M")),
            })
            if len(conflits) == _CONFLITS_MAX:
                break
        return conflits
