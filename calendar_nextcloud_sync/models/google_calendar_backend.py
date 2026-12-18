# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""Google Calendar backend: thin wrapper around googleapiclient calendar v3.

Responsibilities
----------------
- Build an authenticated `Resource` for a given Odoo user
- Pull events via events.list with syncToken incremental support
- Push create/update/delete operations to Google
- Convert between Google event JSON and Odoo calendar.event fields

Design notes
------------
- This is a `models.AbstractModel` so it's addressable via
  `self.env["calendar.google.backend"]` but has no DB table.
- No caching of discovery docs: `cache_discovery=False` avoids the
  well-known warning in non-writable filesystems.
- Recurring events: we request `singleEvents=True` initially, so Google
  expands recurrences server-side. Each instance becomes a standalone
  calendar.event in Odoo. This is the MVP shortcut — a V2 upgrade can
  parse RRULE and use Odoo's native calendar.recurrence.
"""

import logging
from datetime import datetime, timedelta, timezone

from dateutil import parser as dt_parser

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

try:
    from googleapiclient.discovery import build as google_build
    from googleapiclient.errors import HttpError
except ImportError:
    google_build = None
    HttpError = Exception


# Maximum page size for events.list. Google cap is 2500.
GOOGLE_LIST_PAGE_SIZE = 500

# Default time window for initial pull (Google requires timeMin if no syncToken)
GOOGLE_INITIAL_WINDOW_DAYS_BACK = 30
GOOGLE_INITIAL_WINDOW_DAYS_AHEAD = 365


class GoogleCalendarBackend(models.AbstractModel):
    _name = "calendar.google.backend"
    _description = "Google Calendar API Backend"

    # 2026-07-25 — nombre d'echecs consecutifs sur un meme
    # evenement Google avant de cesser de le reessayer a chaque passe.
    # 3 laisse la place a un echec transitoire (verrou, timeout) sans laisser
    # un evenement durablement invalide inonder les journaux pendant des jours.
    _QUARANTINE_THRESHOLD = 3

    # === Service builder ===

    @api.model
    def _build_service(self, user):
        """Return an authenticated `calendar` v3 service for the given user.

        Handles token refresh transparently via the Credentials object
        returned by user._get_google_credentials().
        """
        if google_build is None:
            raise UserError(_(
                "google-api-python-client is not installed in the Odoo "
                "container."
            ))
        creds = user._get_google_credentials()
        return google_build(
            "calendar", "v3", credentials=creds, cache_discovery=False
        )

    # === Pull (Google → Odoo) ===

    @api.model
    def pull_events(self, config):
        """Fetch events from Google and upsert into Odoo.

        Uses syncToken when available (stored in config.caldav_sync_token,
        reused field). On 410 Gone (expired token) does a full resync.
        Updates config.caldav_sync_token on success.
        """
        config.ensure_one()
        owner = config.calendar_owner_id
        if not owner:
            config.update_sync_status(
                "error",
                "Google sync needs a calendar_owner_id to authenticate.",
            )
            return {"error": "no_owner"}

        try:
            service = self._build_service(owner)
        except UserError as e:
            config.update_sync_status("error", str(e))
            return {"error": str(e)}

        sync_token = config.caldav_sync_token
        calendar_id = config.google_calendar_id or "primary"

        events_fetched = []
        page_token = None
        next_sync_token = None
        need_full_resync = False

        while True:
            params = {
                "calendarId": calendar_id,
                "maxResults": GOOGLE_LIST_PAGE_SIZE,
                "singleEvents": True,
                "showDeleted": True,
                "pageToken": page_token,
            }
            if sync_token:
                params["syncToken"] = sync_token
            else:
                now = datetime.now(timezone.utc)
                params["timeMin"] = (
                    now - timedelta(days=GOOGLE_INITIAL_WINDOW_DAYS_BACK)
                ).isoformat()
                params["timeMax"] = (
                    now + timedelta(days=GOOGLE_INITIAL_WINDOW_DAYS_AHEAD)
                ).isoformat()
                # orderBy is only valid without syncToken
                params["orderBy"] = "startTime"

            try:
                resp = service.events().list(**params).execute()
            except HttpError as e:
                status = getattr(e, "resp", None) and e.resp.status or None
                if status == 410:
                    _logger.info(
                        "Google syncToken expired for config %s — "
                        "falling back to full resync", config.name,
                    )
                    need_full_resync = True
                    break
                config.update_sync_status(
                    "error", f"Google events.list failed: {e}"
                )
                return {"error": str(e)}

            events_fetched.extend(resp.get("items", []))
            page_token = resp.get("nextPageToken")
            if not page_token:
                next_sync_token = resp.get("nextSyncToken")
                break

        if need_full_resync:
            config.caldav_sync_token = False
            return self.pull_events(config)

        created = 0
        updated = 0
        deleted = 0
        errors = 0
        quarantined = 0
        CalendarEvent = self.env["calendar.event"]
        # 2026-07-25 — mise en quarantaine.
        # Sans ce garde-fou, un evenement qui ne passe pas la validation Odoo
        # (contrainte resource_booking par exemple) est reessaye a CHAQUE passe,
        # toutes les 7 minutes, indefiniment. Constate en juillet : deux
        # rendez-vous ont produit ~12 erreurs/heure pendant 4 a 9 jours, noyant
        # les vraies erreurs de synchronisation dans le bruit.
        # On memorise les uid en echec dans le champ texte du config et on les
        # saute, en journalisant UN avertissement au lieu d'une erreur en boucle.
        quarantine = config._get_pull_quarantine()
        for item in events_fetched:
            gid = item.get("id")
            if gid and quarantine.get(gid, 0) >= self._QUARANTINE_THRESHOLD:
                quarantined += 1
                continue
            try:
                with self.env.cr.savepoint():
                    result = self._upsert_event(CalendarEvent, item, config)
                    self.env.flush_all()
                if result == "created":
                    created += 1
                elif result in ("updated", "updated-archived"):
                    updated += 1
                elif result == "deleted":
                    deleted += 1
                if gid:
                    quarantine.pop(gid, None)  # succes : on oublie les echecs passes
            except Exception as e:
                n = quarantine.get(gid, 0) + 1 if gid else 0
                if gid:
                    quarantine[gid] = n
                if n >= self._QUARANTINE_THRESHOLD:
                    _logger.warning(
                        "Google event %s mis en QUARANTAINE pour la config %s "
                        "apres %d echecs consecutifs. Dernier motif : %s. "
                        "Il ne sera plus reessaye tant qu'il n'aura pas change "
                        "cote Google ou que la quarantaine n'aura pas ete videe.",
                        gid, config.name, n, e,
                    )
                else:
                    _logger.exception(
                        "Failed to upsert Google event %s for config %s "
                        "(echec %d/%d avant quarantaine): %s",
                        gid, config.name, n, self._QUARANTINE_THRESHOLD, e,
                    )
                errors += 1
        config._set_pull_quarantine(quarantine)
        if quarantined:
            _logger.info(
                "Google pull %s : %d evenement(s) ignore(s) car en quarantaine.",
                config.name, quarantined,
            )

        if next_sync_token:
            config.caldav_sync_token = next_sync_token

        status = "success" if errors == 0 else ("partial" if created + updated + deleted else "error")
        msg = (
            f"Google pull: {created} created, {updated} updated, "
            f"{deleted} deleted, {errors} errors."
        )
        config.update_sync_status(status, msg)
        return {
            "created": created,
            "updated": updated,
            "deleted": deleted,
            "errors": errors,
        }

    # === Upsert helper ===

    def _upsert_event(self, CalendarEvent, gcal_event, config):
        """Create or update (or delete) a calendar.event from a Google item."""
        gid = gcal_event.get("id")
        if not gid:
            return "skipped"

        # Google marks deletions with status=='cancelled' in incremental pull
        if gcal_event.get("status") == "cancelled":
            existing = CalendarEvent.search(
                [
                    ("x_nc_uid", "=", gid),
                    ("x_nc_calendar_id", "=", config.id),
                ],
                limit=1,
            )
            if existing:
                existing.with_context(
                    skip_nc_sync=True,
                    skip_google_sync=True,
                    no_mail_to_attendees=True,
                    mail_create_nolog=True,
                    tracking_disable=True,
                    dont_notify=True,
                ).unlink()
                return "deleted"
            return "skipped"

        vals = self._google_to_odoo_vals(gcal_event, config)
        vals["x_nc_calendar_id"] = config.id
        vals["x_sync_source"] = "google"
        vals["x_nc_uid"] = gid
        vals["x_caldav_etag"] = gcal_event.get("etag")
        vals["x_last_sync"] = fields.Datetime.now()
        vals["color"] = config.odoo_color or 0

        # 2026-07-25 — rapprochement robuste.
        # Deux defauts corriges ici :
        #  1) la recherche ignorait les evenements ARCHIVES (active_test par
        #     defaut). Un doublon archive a la main etait donc recree au pull
        #     suivant, annulant le nettoyage.
        #  2) la recherche etait limitee a x_nc_calendar_id = config.id. Le meme
        #     uid rattache a une autre config produisait un second
        #     enregistrement. C'est l'origine des 338 x_nc_uid en double
        #     constates en production : deux enregistrements distincts portant
        #     le meme uid, crees a un mois d'intervalle par deux passes du puller.
        Ev = CalendarEvent.with_context(active_test=False)
        existing = Ev.search(
            [
                ("x_nc_uid", "=", gid),
                ("x_nc_calendar_id", "=", config.id),
            ],
            limit=1,
        )
        if not existing:
            # Repli : meme uid, toutes configs confondues. Mieux vaut mettre a
            # jour l'enregistrement existant que d'en creer un deuxieme.
            existing = Ev.search([("x_nc_uid", "=", gid)], limit=1)

        # 2026-09-29 — rencontre commune a deux comptes
        # synchronises. Google donne le meme id a la copie de l'organisateur et
        # a celle de chaque invite du domaine : sans cette garde, chaque
        # lecture rattachait la rencontre au dernier compte lu, et une
        # modification faite dans Odoo partait ensuite avec le jeton d'un
        # invite, que Google refuse. L'invite ne reprend donc jamais une
        # rencontre qu'un autre compte porte deja ; seul l'organisateur la
        # reprend. L'invite s'assure seulement d'y figurer.
        #
        # 🔴 Sa premisse est « DEUX COMPTES Google » : elle ne vaut que si
        # l'autre config est VIVANTE et appartient a quelqu'un d'autre. Cas
        # constate en production : deux configs Google, l'une archivee,
        # l'autre active, MEME detenteur et meme agenda `primary`, et des
        # evenements pendus a l'archivee. Sans ces deux
        # conditions, la garde les gelait pour toujours — la lecture de la
        # config vivante rendait « shared » avant d'ecrire, et la poussée est
        # coupee sur une config archivee : plus aucune mise a jour, et la passe
        # se disait quand meme « success ».
        organizer = bool((gcal_event.get("organizer") or {}).get("self"))
        autre_compte = (
            existing
            and existing.x_nc_calendar_id
            and existing.x_nc_calendar_id != config
            and existing.x_nc_calendar_id.sudo().active
            and existing.x_nc_calendar_id.sudo().calendar_owner_id
            != config.sudo().calendar_owner_id
        )
        if autre_compte and not organizer:
            guest = config.calendar_owner_id.partner_id
            if guest and guest not in existing.partner_ids:
                existing.with_context(
                    skip_nc_sync=True,
                    skip_google_sync=True,
                    no_mail_to_attendees=True,
                    tracking_disable=True,
                    dont_notify=True,
                ).write({"partner_ids": [(4, guest.id)]})
            return "shared"

        # Participants — le proprietaire de l'agenda, plus les invites apparies
        # par courriel. APRES le rapprochement : l'evenement trouve
        # dit si Odoo est la source des participants, et une fiche deja invitee
        # tranche un courriel porte par plusieurs fiches. Avant, un `limit=1`
        # choisissait seul et un `(6, 0, …)` remplacait toujours : sur un
        # rendez-vous, dont Odoo est la source, l'invite pouvait tomber.
        partner_ids = set()
        if config.calendar_owner_id and config.calendar_owner_id.partner_id:
            partner_ids.add(config.calendar_owner_id.partner_id.id)
        for att in gcal_event.get("attendees", []) or []:
            partner = CalendarEvent._bf_partenaire_par_courriel(
                att.get("email"), existing
            )
            if partner:
                partner_ids.add(partner.id)
        if partner_ids:
            commandes = CalendarEvent._bf_commandes_participants(
                existing, partner_ids
            )
            if commandes:
                vals["partner_ids"] = commandes

        # Organisateur. `organizer.self` dit que le detenteur de
        # l'agenda organise : c'est lui, sans chercher l'adresse (un compte
        # Google peut porter une autre adresse que la fiche Odoo). Sinon,
        # l'adresse se cherche comme a la lecture Nextcloud. Un evenement sans
        # `organizer` ne change rien.
        organisateur_google = gcal_event.get("organizer") or {}
        interne = None
        proprietaire = config.sudo().calendar_owner_id
        if organisateur_google.get("self") and proprietaire and not proprietaire.share:
            interne = proprietaire
        vals.update(CalendarEvent._bf_nc_vals_organisateur(
            organisateur_google.get("email"), config, existing or None, interne=interne))

        ctx = {
            "skip_nc_sync": True,
            "skip_google_sync": True,
            "no_mail_to_attendees": True,
            "mail_create_nolog": True,
            "tracking_disable": True,
            "dont_notify": True,
            # Meme raison que du cote Nextcloud : la poussee
            # Google part deja en `sendUpdates="none"`, donc Google ne dit rien
            # aux invites. Si Odoo se tait aussi en rapatriant, un deplacement
            # fait dans Google Agenda ne rejoint plus personne.
            "bf_remote_change": True,
        }
        if existing:
            # 🔴 L'ÉCHO de notre propre poussée. Google rend en texte brut la
            # description qu'Odoo lui a envoyée, et l'écrire dans le champ Html
            # d'Odoo aplatit la mise en forme : les paragraphes, le gras et les
            # liens deviennent du texte, les liens en notes numérotées. Même
            # chose pour le lieu, que la poussée remplit avec le lien de visio
            # quand `location` est vide, et que la lecture recopiait ensuite
            # dans `location`.
            #
            # La passe CalDAV, elle, saute une ressource dont l'etag est celui
            # qu'elle a stocké ; la passe Google n'a pas d'équivalent. On
            # compare donc la valeur entrante à ce qu'Odoo POUSSERAIT : égales,
            # c'est notre écho et on n'écrit pas. Différentes, Google a
            # vraiment changé et la lecture fait son travail. Avant la 2.29 ce
            # retour n'avait lieu qu'une fois (l'événement passait `google` et
            # ne repartait plus) ; maintenant il aurait lieu à chaque
            # modification.
            if vals.get("description", "") == existing._bf_description_sortante():
                vals.pop("description", None)
            if vals.get("location", "") == existing._bf_lieu_sortant():
                vals.pop("location", None)
            # Un enregistrement archive l'a ete deliberement (doublon retire a
            # la main). On le met a jour sans le reactiver, sinon on
            # ressusciterait le doublon que le menage venait d'eliminer.
            write_vals = dict(vals)
            write_vals.pop("active", None)
            # 🔴 Cette passe posait `x_sync_source = "google"` sur
            # TOUT evenement relu, y compris un evenement ne dans Odoo : une
            # poussee change l'evenement chez Google, donc la passe suivante le
            # relit et le marque. Or `calendar.event.write` ne repousse plus un
            # evenement marque `google` (anti-boucle) : a partir de la, un
            # deplacement, un renommage ou un changement de lieu fait dans Odoo
            # n'atteignait plus l'agenda Google de l'organisateur (constate en
            # production, rencontres comme rendez-vous).
            #
            # Un evenement ne dans Odoo garde donc sa source. Ce qui change chez
            # Google continue d'etre importe (les champs ci-dessus) : les deux
            # sens marchent, et c'est le dernier geste qui tient, a une passe
            # pres. La boucle, elle, est coupee par le contexte `ctx`
            # (`skip_google_sync`), pas par ce marquage.
            #
            # Seule la valeur explicite « odoo » est preservee : une source
            # vide (evenements d'avant le module)
            # devient `google` comme avant, pour qu'Odoo ne se mette pas a
            # pousser vers Google ce qui en vient.
            if existing.x_sync_source == "odoo":
                write_vals.pop("x_sync_source", None)
            existing.with_context(**ctx).write(write_vals)
            if existing.active:
                self._bf_soigner_ligne_odj(config, existing, gcal_event)
            return "updated" if existing.active else "updated-archived"
        cree = CalendarEvent.with_context(**ctx).create(vals)
        self._bf_soigner_ligne_odj(config, cree, gcal_event)
        return "created"

    # === Value converters ===

    def _google_to_odoo_vals(self, gcal_event, config):
        """Convert a Google event JSON payload to Odoo calendar.event vals.

        Handles timed events (dateTime) and all-day events (date).
        Timezones are resolved to UTC for Odoo's naive datetime fields.
        """
        vals = {
            "name": gcal_event.get("summary") or "(Sans titre)",
            # La ligne d'OdJ qu'Odoo a ajoutée ne revient pas dans la fiche :
            # retirée ICI, avant la comparaison à l'écho.
            "description": self.env["calendar.event"]._bf_sans_ligne_odj(
                gcal_event.get("description") or ""),
            "location": gcal_event.get("location") or "",
        }

        start = gcal_event.get("start") or {}
        end = gcal_event.get("end") or {}

        if start.get("date"):
            # All-day event — Google uses exclusive end, Odoo uses inclusive stop_date
            vals["allday"] = True
            start_d = dt_parser.isoparse(start["date"]).date()
            end_d = dt_parser.isoparse(end["date"]).date()
            vals["start"] = datetime.combine(start_d, datetime.min.time())
            vals["stop"] = datetime.combine(
                end_d - timedelta(days=1), datetime.min.time()
            )
            vals["start_date"] = start_d
            vals["stop_date"] = end_d - timedelta(days=1)
        else:
            vals["allday"] = False
            s = dt_parser.isoparse(start["dateTime"]).astimezone(timezone.utc)
            e = dt_parser.isoparse(end["dateTime"]).astimezone(timezone.utc)
            # Odoo stores naive UTC — strip tzinfo
            vals["start"] = s.replace(tzinfo=None)
            vals["stop"] = e.replace(tzinfo=None)

        privacy_map = {"default": "public", "public": "public", "private": "private", "confidential": "private"}
        if gcal_event.get("visibility"):
            vals["privacy"] = privacy_map.get(gcal_event["visibility"], "public")

        transparency = gcal_event.get("transparency")
        if transparency == "transparent":
            vals["show_as"] = "free"
        else:
            vals["show_as"] = "busy"

        return vals

    def _odoo_to_google_vals(self, odoo_event, owner=None):
        """Convert an Odoo calendar.event to a Google events.insert body.

        Assumes Odoo stores naive UTC in `start`/`stop`.

        ``owner`` is the ``res.users`` record that owns the target Google
        calendar (taken from ``config.calendar_owner_id`` at the call
        site). It is used to strip self-aliased attendees so Google does
        not bounce an iCal invitation back to the organizer.
        """
        body = {
            "summary": odoo_event.name or "(Sans titre)",
            # Mêmes aides que le payload CalDAV et que les retouches : un
            # seul endroit décide de la mise en texte brut et
            # du repli `videocall_location`.
            "description": odoo_event._bf_description_google(
                lang=owner.lang if owner else None),
            "location": odoo_event._bf_lieu_sortant(),
        }

        if odoo_event.allday:
            body["start"] = {
                "date": (odoo_event.start_date or odoo_event.start.date()).isoformat()
            }
            # Google expects exclusive end; Odoo stop_date is inclusive
            stop_d = odoo_event.stop_date or odoo_event.stop.date()
            body["end"] = {"date": (stop_d + timedelta(days=1)).isoformat()}
        else:
            s = odoo_event.start.replace(tzinfo=timezone.utc)
            e = odoo_event.stop.replace(tzinfo=timezone.utc)
            body["start"] = {"dateTime": s.isoformat()}
            body["end"] = {"dateTime": e.isoformat()}

        if odoo_event.privacy == "private":
            body["visibility"] = "private"
        elif odoo_event.privacy == "public":
            body["visibility"] = "public"

        if odoo_event.show_as == "free":
            body["transparency"] = "transparent"
        else:
            body["transparency"] = "opaque"

        # Attendees — email addresses of partners linked to the event.
        # Strip the calendar owner's own aliases so Google does not send a
        # courtesy iCal invite back to the organizer when they appear as
        # both organizer and attendee under different but equivalent
        # identities (e.g. login=info@example.com, Google primary
        # =alias@example.com). See res.users._get_google_self_addresses.
        self_addresses = (
            owner._get_google_self_addresses() if owner else set()
        )
        attendees = []
        for att in odoo_event.attendee_ids:
            if not att.email:
                continue
            if att.email.strip().lower() in self_addresses:
                continue
            attendees.append({"email": att.email})
        if attendees:
            body["attendees"] = attendees

        return body

    # Ce qu'un invité peut porter EN ÉCRITURE chez Google (events.patch).
    # Les autres clés de `attendees[]` sont en lecture seule — `id`, `self`,
    # `organizer`, `responseStatus` d'un autre… — et renvoyer une clé en
    # lecture seule expose à un 400 que la poussée avalerait.
    CLES_INVITE_INSCRIPTIBLES = (
        "email", "displayName", "optional", "resource", "responseStatus",
        "comment", "additionalGuests",
    )

    def _invite_inscriptible(self, att):
        """``att`` réduit à ses clés inscriptibles."""
        return {
            cle: valeur for cle, valeur in (att or {}).items()
            if cle in self.CLES_INVITE_INSCRIPTIBLES
        }

    def _bf_invites_fusionnes(self, service, calendar_id, odoo_event,
                              invites_odoo, adresses_du_detenteur):
        """Les invités à écrire chez Google : ceux d'Odoo, plus ceux que Google
        porte et qu'Odoo ne peut PAS représenter.

        🔴 `events.patch` remplace la liste entière. La liste d'Odoo peut être
        plus courte que celle de Google : la lecture n'y met que les adresses
        qui ont une fiche de contact, les autres n'y entrent jamais. Ajouter un
        invité dans Odoo retirait donc, de la vraie rencontre, les personnes
        qu'un organisateur avait invitées directement chez Google (chemin
        rendu atteignable par la 2.29, puisque l'événement repart
        maintenant).

        La règle : une adresse que Google porte et qu'aucune fiche de contact
        ne porte reste invitée (Odoo ne sait pas la dire, il ne peut pas
        vouloir la retirer). Une adresse qui A une fiche et qu'Odoo n'a plus
        dans ses participants est un retrait voulu, et il part. Les entrées du
        détenteur de l'agenda ne reviennent pas (la poussée les retire exprès,
        sinon Google lui renvoie une invitation de courtoisie).

        Rend ``None`` quand Google ne répond pas : on ne touche alors pas aux
        invités plutôt que d'écrire une liste qu'on n'a pas pu vérifier.
        """
        try:
            distant = service.events().get(
                calendarId=calendar_id,
                eventId=odoo_event.x_nc_uid,
                fields="attendees",
            ).execute()
        except HttpError as e:
            _logger.warning(
                "Invités de l'événement Google %s illisibles (%s) : la poussée "
                "les laisse tels quels.", odoo_event.x_nc_uid, e,
            )
            return None
        CalendarEvent = self.env["calendar.event"]
        # `organizer` est en lecture seule, donc absent des entrées réduites :
        # on le lit sur la charge brute.
        distant_brut = {
            (att.get("email") or "").strip().lower(): att
            for att in (distant.get("attendees", []) or [])
            if att.get("email")
        }
        par_courriel = {}
        for att in distant.get("attendees", []) or []:
            courriel = (att.get("email") or "").strip().lower()
            if courriel:
                par_courriel[courriel] = self._invite_inscriptible(att)
        fusion = []
        connus = set()
        for invite in invites_odoo:
            courriel = (invite.get("email") or "").strip().lower()
            connus.add(courriel)
            # L'entrée de Google porte l'état de réponse : la reprendre plutôt
            # que d'écrire une entrée nue, qui remettrait tout le monde à
            # « sans réponse ».
            fusion.append(par_courriel.get(courriel, invite))
        for courriel, att in par_courriel.items():
            if courriel in connus or courriel in adresses_du_detenteur:
                continue
            if distant_brut.get(courriel, {}).get("organizer"):
                fusion.append(att)
                continue
            if CalendarEvent._bf_partenaire_par_courriel(courriel, avertir=False):
                continue  # Odoo sait la dire et ne la veut plus : retrait voulu
            fusion.append(att)
        return fusion

    # === Push (Odoo → Google) ===

    @api.model
    def push_create(self, config, odoo_event):
        """Insert an event into Google. Returns (google_id, etag)."""
        service = self._build_service(config.calendar_owner_id)
        body = self._odoo_to_google_vals(
            odoo_event, owner=config.calendar_owner_id
        )
        # Un événement inséré d'ici a pour organisateur le détenteur, et pour
        # invités ceux d'Odoo : la porte se lit sur ce qu'on envoie.
        self._bf_porte_sur_le_corps(config, odoo_event, body, {
            "organizer": {"self": True},
            "attendees": body.get("attendees") or [],
        })
        calendar_id = config.google_calendar_id or "primary"
        try:
            resp = service.events().insert(
                calendarId=calendar_id, body=body, sendUpdates="none"
            ).execute()
        except HttpError as e:
            _logger.error(
                "Google insert failed for event %s: %s", odoo_event.id, e
            )
            raise
        return resp.get("id"), resp.get("etag")

    @api.model
    def push_update(self, config, odoo_event, champs=None):
        """Patch an existing event in Google. Returns (google_id, etag).

        ``champs`` : les champs qu'Odoo vient d'écrire. 🔴 Sans eux, chaque
        poussée réécrivait la liste d'invités de l'événement Google depuis
        celle d'Odoo — qui peut être PLUS COURTE : la passe entrante n'y met
        que les adresses qui ont une fiche de contact, les autres tombent. Un
        simple déplacement fait dans Odoo désinvitait donc, chez Google, une
        personne qu'Odoo ne connaît pas. `events.patch` ne touche qu'aux
        propriétés envoyées : les invités ne partent que si Odoo a écrit les
        siens. Sans `champs` (poussée de rattrapage, appel direct),
        le comportement d'avant tient.
        """
        service = self._build_service(config.calendar_owner_id)
        if not odoo_event.x_nc_uid:
            # Never pushed before — fall through to create
            return self.push_create(config, odoo_event)
        body = self._odoo_to_google_vals(
            odoo_event, owner=config.calendar_owner_id
        )
        calendar_id = config.google_calendar_id or "primary"
        if champs is not None and not ({"attendee_ids", "partner_ids"} & set(champs)):
            body.pop("attendees", None)
        else:
            # Odoo a écrit ses participants : la liste part, FUSIONNÉE avec les
            # invités que Google porte et qu'Odoo ne peut pas représenter.
            # Toujours posée, même vide : c'est ainsi qu'un retrait fait dans
            # Odoo arrive chez Google (`_odoo_to_google_vals` n'écrit la clé
            # que si la liste n'est pas vide, donc retirer le dernier invité ne
            # partait jamais).
            fusion = self._bf_invites_fusionnes(
                service, calendar_id, odoo_event, body.get("attendees") or [],
                config.calendar_owner_id._get_google_self_addresses(),
            )
            if fusion is None:
                body.pop("attendees", None)
            else:
                body["attendees"] = fusion
        if body.get("description") != odoo_event._bf_description_sortante():
            # La ligne d'OdJ est dans le corps : la porte d'Odoo ne voit pas
            # les invités que Google seul connaît, on relit la copie de Google.
            try:
                distant = service.events().get(
                    calendarId=calendar_id,
                    eventId=odoo_event.x_nc_uid,
                    fields="attendees,organizer",
                ).execute()
            except HttpError:
                distant = None  # illisible : la ligne ne part pas
            if distant is not None and body.get("attendees") is not None:
                distant = dict(distant, attendees=(
                    (distant.get("attendees") or []) + body["attendees"]))
            self._bf_porte_sur_le_corps(config, odoo_event, body, distant)
        try:
            resp = service.events().patch(
                calendarId=calendar_id,
                eventId=odoo_event.x_nc_uid,
                body=body,
                sendUpdates="none",
            ).execute()
        except HttpError as e:
            status = getattr(e, "resp", None) and e.resp.status or None
            if status == 404:
                # Event was deleted on Google side — recreate
                _logger.info(
                    "Google event %s not found, recreating",
                    odoo_event.x_nc_uid,
                )
                return self.push_create(config, odoo_event)
            raise
        return resp.get("id"), resp.get("etag")

    # --- La porte de la ligne d'OdJ, lue chez Google -----------------------

    def _bf_ligne_odj_permise(self, config, distant):
        """La copie Google ne parle-t-elle qu'à des internes ?

        🔴 La porte de `bf_meeting` (« tous les invités sont internes ») ne
        voit que les participants d'Odoo, et la passe entrante n'y met que les
        adresses qui ont une fiche de contact. Un client invité directement
        chez Google, sans fiche, était donc invisible : la rencontre paraissait
        interne et le lien partait dans SON agenda. Cette porte-ci se lit
        sur la copie de Google elle-même.

        Vrai seulement si :
        - l'agenda visé est l'agenda principal du détenteur (un agenda
          secondaire peut être partagé à des gens du dehors, quels que soient
          les invités) ;
        - le détenteur est l'organisateur (sinon le patch n'atteint pas la
          copie que voient les autres, et Google le refuse en général) ;
        - chaque invité est le détenteur, une salle, ou l'adresse d'un compte
          interne d'Odoo (archivés compris, comme dans `bf_meeting`).

        Dans le doute, faux : une ligne qui manque ne coûte qu'un clic.
        """
        if not distant:
            return False
        owner = config.calendar_owner_id
        soi = owner._get_google_self_addresses() if owner else set()
        agenda = (config.google_calendar_id or "primary").strip().lower()
        if agenda != "primary" and agenda not in soi:
            return False
        organisateur = distant.get("organizer") or {}
        if not organisateur.get("self") and (
                (organisateur.get("email") or "").strip().lower() not in soi):
            return False
        internes = None
        for att in distant.get("attendees") or []:
            if att.get("self") or att.get("resource"):
                continue
            courriel = (att.get("email") or "").strip().lower()
            if courriel and courriel in soi:
                continue
            if internes is None:
                internes = set()
                Users = self.env["res.users"].sudo().with_context(active_test=False)
                for user in Users.search([("share", "=", False)]):
                    internes |= user._get_google_self_addresses()
            if not courriel or courriel not in internes:
                return False
        return True

    def _bf_porte_sur_le_corps(self, config, odoo_event, body, distant):
        """Retire la ligne d'OdJ du corps d'une poussée complète si la copie
        Google parle à quelqu'un du dehors."""
        if body.get("description") == odoo_event._bf_description_sortante():
            return
        if not self._bf_ligne_odj_permise(config, distant):
            body["description"] = odoo_event._bf_description_sortante()

    @api.model
    def push_ligne_odj(self, config, odoo_event, distant=None):
        """Pose, change ou retire la ligne d'OdJ de la description Google.

        ``distant`` : la copie de Google quand l'appelant l'a déjà (passe
        entrante) ; sinon elle est lue ici.

        Rend True si un patch est parti, False s'il n'y avait rien à changer.
        Lève sur une erreur de Google (l'appelant journalise). Un événement
        disparu chez Google (404, 410) n'est pas une erreur : rien à faire.
        """
        service = self._build_service(config.calendar_owner_id)
        calendar_id = config.google_calendar_id or "primary"
        if distant is None:
            try:
                distant = service.events().get(
                    calendarId=calendar_id, eventId=odoo_event.x_nc_uid,
                ).execute()
            except HttpError as e:
                status = getattr(e, "resp", None) and e.resp.status or None
                if status in (404, 410):
                    return False
                raise
        if distant.get("status") == "cancelled":
            return False
        actuelle = distant.get("description") or ""
        Event = self.env["calendar.event"]
        corps = Event._bf_sans_ligne_odj(actuelle).rstrip()
        ligne = ""
        if self._bf_ligne_odj_permise(config, distant):
            ligne = odoo_event._bf_ligne_odj_google(
                lang=config.calendar_owner_id.lang)
        if ligne:
            # Google Agenda web stocke la description en HTML : un saut de
            # ligne nu y disparaîtrait.
            saut = "<br><br>" if Event._BF_HTML_RE.search(corps) else "\n\n"
            voulue = "%s%s%s" % (corps, saut, ligne) if corps else ligne
        else:
            voulue = corps if corps != actuelle.rstrip() else actuelle
        if voulue == actuelle:
            return False
        service.events().patch(
            calendarId=calendar_id,
            eventId=odoo_event.x_nc_uid,
            body={"description": voulue},
            sendUpdates="none",
        ).execute()
        return True

    def _bf_soigner_ligne_odj(self, config, event, gcal_event):
        """Passe entrante : recalcule une ligne d'OdJ que Google porte encore.

        🔴 La porte n'était jamais réévaluée : un invité du dehors ajouté chez
        Google APRÈS la pose de la ligne la voyait, car la passe entrante
        écrit sans repousser. Ne coûte rien sur les autres événements (aucun
        appel) : seulement quand la description lue porte la ligne. Rattrape
        aussi un patch parti dans une transaction annulée.
        """
        description = gcal_event.get("description") or ""
        if "meeting.agenda/" not in description:
            return
        if not config.active or config.sync_direction == "nc_to_odoo":
            return  # une config en lecture seule n'écrit pas chez Google
        if description == event._bf_sans_ligne_odj(description):
            return
        if not event.x_nc_uid or event.recurrence_id or event.recurrency:
            return
        try:
            with self.env.cr.savepoint():
                self.push_ligne_odj(config, event, distant=gcal_event)
        except Exception as e:  # noqa: BLE001 - la passe continue
            _logger.warning(
                "Ligne d'OdJ non recalculée chez Google pour l'événement %s : %s",
                event.id, e)

    @api.model
    def push_delete(self, config, google_event_id):
        """Delete an event from Google. Silent on 404 (already gone)."""
        if not google_event_id:
            return False
        service = self._build_service(config.calendar_owner_id)
        calendar_id = config.google_calendar_id or "primary"
        try:
            service.events().delete(
                calendarId=calendar_id,
                eventId=google_event_id,
                sendUpdates="none",
            ).execute()
        except HttpError as e:
            status = getattr(e, "resp", None) and e.resp.status or None
            if status in (404, 410):
                return True
            raise
        return True
