"""Mobile-facing projection of ``bf.email`` — consumed by the Android app.

Kept out of bf_email.py (already ~3.6k lines) because none of it belongs to
the desktop flow: every method here returns plain JSON-able data instead of
``ir.actions`` dicts, and every write is headless.

Three ideas drive the shape:

* **Conversations, not rows.** ``bf.email`` stores one row per message. A
  phone shows threads, so rows are folded on ``thread_root_id`` (RFC 2822),
  falling back to ``id:<id>`` for messages that carry no References chain.
  The fold happens in SQL — grouping 30k rows through the ORM to render 25
  list items would be the whole latency budget.

* **The payload is scoped to the device's user, always.** These methods run
  after ``request.update_env(user=…)`` so the owner ir.rule applies, but the
  aggregate queries hit the table directly and therefore repeat
  ``user_id = %s`` themselves. ``group_email_admin`` grants read on every
  user's rows in the ORM; the mobile API deliberately ignores that — this is
  *your* mailbox on *your* phone, not an admin console.

* **Bodies are sanitized and remote content is blocked by default.** Inbound
  HTML is stored raw. The app renders it in a WebView, so it gets
  ``body_html_display`` (sanitized) with remote ``<img>`` sources parked in
  ``data-blocked-src`` until the reader asks for them — the usual defence
  against tracking pixels.
"""
import base64
import email as email_mod
import email.policy
import email.utils
import json
import logging
import mimetypes
import re
import threading
from datetime import datetime, time, timedelta

import pytz

from odoo import SUPERUSER_ID, _, api, fields, models, tools
from odoo.exceptions import AccessError, UserError, ValidationError

from . import bf_email_imap
from .bf_email import split_address_list
from .push_transport import safe_push_endpoint
from .subject_utils import dedup_subject_prefix

_logger = logging.getLogger(__name__)

# Thread-list page size ceiling. The app asks for 25; anything past this is a
# client bug or someone probing, and a 5k-row page would pin a worker.
MAX_PAGE = 100
# Messages returned in one conversation payload. Threads longer than this are
# truncated from the top (oldest dropped) — the recent end is what's read.
MAX_THREAD_MESSAGES = 60
# « Marquer lu » d'une ligne regroupée : au plus tant de messages du fil.
MAX_FIL_MARQUE = 200
# Et au plus tant de notifications effacées après coup pour les messages du fil.
MAX_AVIS_EFFACES = 10
# Les avis déjà effacés par un geste du téléphone dans la
# transaction, et les lignes lues ou rangées ailleurs, en attente de leur effacement.
AVIS_DEJA_EFFACES = "bf_email.avis_deja_effaces"
AVIS_LUS_AILLEURS = "bf_email.avis_lus_ailleurs"
PREVIEW_CHARS = 160

# Recipients allowed on one send (To + Cc). Well above any real business
# thread, well below a mailing list. Two things it stops: a client bug or a
# stolen token turning the tenant's SMTP into a broadcaster, and the accidental
# reply-all to a sixty-person thread — which on a phone is one tap away and
# cannot be recalled.
MAX_RECIPIENTS = 50
# Longueur d'une entrée de destinataire, nom compris. Une adresse tient en 254
# caractères ; la borne protège la lecture, pas la syntaxe.
MAX_ADDRESS_CHARS = 512


def _trop_de_destinataires(env):
    # `env._` et non `_` : hors d'une méthode, `_` ne trouve pas la langue.
    return env._("Too many recipients (maximum %d from the phone).") \
        % MAX_RECIPIENTS


def _json_court(valeur):
    """Une valeur reçue, citable dans un refus sans le faire lever."""
    return json.dumps(valeur, ensure_ascii=False, default=repr)[:200]

# Ce que le composeur du téléphone sait faire, annoncé dans `/config`.
# 2 : réponse préparée (destinataires visibles et modifiables), adresse
# d'envoi, Cci, objet d'une réponse, envoi programmé, liste des programmés.
# L'app lit ce nombre plutôt que de sonder chaque route : un 404 ne dit pas si
# l'instance est trop vieille ou si le réseau vient de tomber.
COMPOSE_API = 2
# Le signalement de pourriel servi au téléphone. 1 : les trois gestes
# de la fenêtre du bureau — ranger, bloquer l'expéditeur, porter plainte — et le
# choix Pourriel/Hameçonnage. Absent (0) d'une instance plus ancienne : l'appli
# n'offre alors pas le geste du tout, au lieu de l'offrir et d'échouer.
REPORT_API = 1

# La case « Fil cité attendu » servie au téléphone. 1 : lue dans la charge
# utile du brouillon, et basculable par `/draft/save`. Absent (0) d'une instance plus
# ancienne, ou d'un locataire sans la porte : l'app n'offre alors pas la case, au lieu
# de l'offrir et de jeter le geste en silence.
DRAFT_CITATION_API = 1

# « Supprimer » servi au téléphone. 1 : `/trash` (corbeille IMAP, comme le
# bouton « Corbeille » du bureau) et `can_trash` sur chaque ligne de `/threads`.
# Absent (0) d'une instance plus ancienne : l'app n'offre pas le geste du tout.
TRASH_API = 1

# L'étoile posée au téléphone (3.40.0). 1 : `/flag` pose ou retire le
# \Flagged d'un message, par le même chemin que le clic du bureau
# (`_bf_poser_suivi`, recopie au serveur IMAP comprise). Absent (0) d'une
# instance plus ancienne : l'app montre l'étoile sans offrir de la toucher.
FLAG_API = 1

# Bornes d'un envoi programmé. La minute d'avance absorbe l'horloge du
# téléphone et le temps de la requête : une heure « tout de suite » devient un
# envoi immédiat déguisé, que le cron ne rattraperait qu'à son passage suivant.
# L'année d'avance attrape la faute de frappe sur l'année, pas un usage réel.
SCHEDULE_MIN_LEAD = timedelta(minutes=1)
SCHEDULE_MAX_AHEAD = timedelta(days=366)
# Années de la date sentinelle d'un envoi programmé remis en brouillon : la
# même que celle du bouton « Enregistrer comme brouillon » du poste.
DRAFT_SENTINEL_YEARS = 5

# Rows one triage call may touch. Archiving moves each message on the IMAP
# server too, so an unbounded list is an unbounded number of mailbox
# operations from a single request.
MAX_BULK_IDS = 100

# Staged outbound uploads live under this fake res_model until a send claims
# them. It is what lets the send path distinguish "a file this user just
# uploaded" from "an arbitrary ir.attachment id".
# Odoo ships these on every fresh database. A company still wearing them has
# not chosen anything, so treating them as "the tenant's brand" would paint the
# app in stock Odoo purple — which is precisely the look this product exists to
# avoid. Treated as unbranded, so the product default applies instead.
ODOO_STOCK_COLOURS = {"#714B67", "#875A7B", "#212529", "#017E84"}

UPLOAD_MARKER_MODEL = "bf.email.mobile.upload"
UPLOAD_SINGLE_MAX = 25 * 1024 * 1024
UPLOAD_TOTAL_MAX = 25 * 1024 * 1024

# Returned by _mobile_attachment_bytes when the attachment is over the cap —
# distinct from None (not found) so the controller can answer 413, not 404.
TOO_LARGE = object()

# <img src="http…"> → data-blocked-src, so the WebView can't phone home until
# the reader taps "load images". Matches the src attribute only, leaving cid:
# and data: sources (inline, already local) untouched.
_REMOTE_IMG_RE = re.compile(
    r"""(<img\b[^>]*?\s)src\s*=\s*(["'])(\s*https?://[^"']*)\2""",
    re.IGNORECASE,
)

# Models the app may route an email into, or spawn a record on. An allowlist
# rather than "any model with a chatter": /route takes a model name from the
# device, and _import_into_chatter posts with the message author's rights.
ROUTABLE_MODELS = (
    "project.task",
    "res.partner",
    "crm.lead",
    "helpdesk.ticket",
    "account.move",
    "project.project",
    "sale.order",
    "purchase.order",
)

# kind → (model, bf.email method) for POST /create.
SPAWN_KINDS = {
    "task": ("project.task", "action_create_task"),
    "ticket": ("helpdesk.ticket", "action_create_helpdesk_ticket"),
    "lead": ("crm.lead", "action_create_crm_lead"),
    "expense": ("hr.expense", "action_create_expense"),
    "bill": ("account.move", "action_create_vendor_bill"),
    "invoice": ("account.move", "action_create_customer_invoice"),
}


# Les six teintes de `popup_color`, en hexadécimal, pour le téléphone.
# ⚠️ Recopiées de `$o-bf-email-popup-colors` (`static/src/scss/bf_email_popup.scss`) :
# si l'une change là-bas, elle change ici, sinon la même boîte porte deux
# couleurs selon l'écran.
ACCOUNT_COLOR_HEX = {
    "blue": "#29ABE2",
    "slate": "#64748B",
    "green": "#16A34A",
    "violet": "#7C3AED",
    "amber": "#D97706",
    "rose": "#E11D48",
}


class BfEmailMobile(models.Model):
    _inherit = "bf.email"

    # ------------------------------------------------------------------
    # Push on ingest
    # ------------------------------------------------------------------
    @api.model
    def _cron_sync_imap(self):
        """Sweep abandoned login attempts, then run the normal IMAP pull.

        ``/auth/start`` mints the device row (bearer token and all) before the
        app has collected anything. A user who closes the browser tab leaves
        that row behind, active, forever. The token was never disclosed — only
        the short-lived code was — so this is tidiness rather than exposure,
        but an unbounded table of live credentials is not something to keep.

        Hung off this cron rather than its own scheduled action: it already
        runs every few minutes and the sweep is a single indexed DELETE.
        """
        for sweep in (
            lambda: self.env["bf.email.mobile.device"]._gc_pending(),
            self._gc_uploads,
            lambda: self.env["bf.email.mobile.send"]._gc(),
        ):
            try:
                sweep()
            except Exception:
                # Never let housekeeping stop the mail from syncing.
                _logger.warning("bf.email: une purge mobile a échoué",
                                exc_info=True)
        return super()._cron_sync_imap()

    @api.model
    def _sync_account(self, account):
        """Annoncer ce que cette passe IMAP a ramené, aux deux transports.

        Wrapped around the whole account sync rather than hooked into
        ``_ingest_rfc822``: pushing per parsed message would fire one HTTP
        POST inside the fetch loop, so a 100-message catch-up would hold the
        IMAP connection open behind a hundred round-trips to ntfy.

        Un seul relevé des lignes fraîches alimente le téléphone
        (``bf.email.unifiedpush``) et la popup Odoo (``bf.email.popup``).
        C'est délibéré : deux relevés dériveraient, et c'est justement ce
        qu'on veut éviter entre deux transports de la même nouvelle.
        """
        Device = self.env["bf.email.mobile.device"].sudo()
        wants_push = bool(Device.search_count([
            ("user_id", "=", account.user_id.id),
            ("active", "=", True),
            ("push_endpoint", "!=", False),
        ]))
        # Second transport, le même relevé. ⚠️ Le test du push ne suffit plus
        # à décider : depuis la, une personne peut vouloir l'avis
        # dans Odoo sans avoir d'appareil inscrit — c'est même le cas normal
        # depuis que bf_email.push_enabled est à 0. Sortir sur le seul
        # `wants_push` sautait alors le relevé, donc l'avis, sans rien dire.
        wants_popup = self.env["bf.email.popup"]._watching(account.user_id)
        if not (wants_push or wants_popup):
            return super()._sync_account(account)

        last = self.sudo().search(
            [("account_id", "=", account.id)], order="id desc", limit=1)
        result = super()._sync_account(account)
        fresh = self.sudo().search([
            ("account_id", "=", account.id),
            ("id", ">", last.id or 0),
            ("direction", "=", "in"),
            ("is_handled", "=", False),
        ])
        if fresh:
            if wants_push:
                self.env["bf.email.unifiedpush"]._notify_new_emails(fresh)
            if wants_popup:
                self.env["bf.email.popup"]._notify_new_emails(fresh)
        return result

    # ------------------------------------------------------------------
    # Identity helpers
    # ------------------------------------------------------------------
    def _mobile_thread_key(self):
        """Stable conversation key for this row.

        ``thread_root_id`` when the message carries a References chain,
        otherwise a per-row key so a standalone message is its own thread.
        Mirrors ``action_open_conversation``'s primary branch; the subject
        fallback it uses on the desktop is deliberately NOT reproduced —
        matching on ``subject ilike`` would merge unrelated "Suivi" threads
        from the same partner into one phone conversation.
        """
        self.ensure_one()
        return self.thread_root_id or "id:%d" % self.id

    def _push_sender_label(self):
        """Human label for the push title: contact name, else bare address."""
        self.ensure_one()
        if self.partner_id:
            return self.partner_id.display_name
        _name, addr = email.utils.parseaddr(self.email_from or "")
        return addr or self.email_from or _("New email")

    @staticmethod
    def _ms(value):
        """Odoo Datetime → epoch milliseconds (UTC), or False."""
        if not value:
            return False
        return int(value.replace(tzinfo=pytz.UTC).timestamp() * 1000)

    def _mobile_user_tz(self):
        return pytz.timezone(self.env.user.tz or "America/Montreal")

    # ------------------------------------------------------------------
    # Body rendering
    # ------------------------------------------------------------------
    def _mobile_body_html(self, load_images=False):
        """Sanitized body for the WebView, remote images blocked by default.

        Returns ``(html, blocked_count)`` so the app can show the "this
        message tried to load N remote images" bar only when there is
        something to unblock.
        """
        # Depuis la défense vit dans `bf.email._body_html_blocked`, et
        # ce n'est pas un déménagement cosmétique : le poste ne l'avait pas, et
        # deux implémentations auraient divergé une deuxième fois. Le contrat
        # de l'app ne bouge pas.
        # La DÉCISION aussi passe par `_reading_body` (préférence du
        # lecteur, réglage d'instance, expéditeurs autorisés). Le contrat de
        # l'app ne bouge pas ; les clés `images_*` s'ajoutent.
        body, blocked, _info = self._reading_body(load_images=load_images)
        return body, blocked

    # ------------------------------------------------------------------
    # Attachments (listed without materializing ir.attachment rows)
    # ------------------------------------------------------------------
    def _mobile_attachments(self):
        """Attachment metadata for this row.

        Two storage shapes: chatter rows delegate to
        ``mail_message_id.attachment_ids``; orphan IMAP rows keep the bytes
        inside ``raw_rfc822`` and are enumerated by walking the MIME parts.
        Neither branch writes to the database — ``_extract_orphan_attachments``
        does create ir.attachment rows, but only Forward needs that, and
        opening a message must not litter the attachment table.
        """
        self.ensure_one()
        if self.mail_message_id and self.attachment_ids:
            return [{
                "idx": idx,
                "name": att.name or "piece-jointe",
                "mimetype": att.mimetype or "application/octet-stream",
                "size": att.file_size or 0,
                "attachment_id": att.id,
            } for idx, att in enumerate(self.attachment_ids)]

        items = self._raw_attachment_parts()
        return [{
            "idx": idx,
            "name": name,
            "mimetype": mimetype,
            "size": len(payload),
            "attachment_id": False,
        } for idx, (name, mimetype, payload) in enumerate(items)]

    def _raw_attachment_parts(self):
        """[(filename, mimetype, bytes)] parsed out of ``raw_rfc822``."""
        self.ensure_one()
        if not self.raw_rfc822:
            return []
        try:
            raw = base64.b64decode(self.raw_rfc822)
            parsed = email_mod.message_from_bytes(raw, policy=email.policy.default)
        except Exception:
            _logger.warning("bf.email #%s: raw_rfc822 unparseable for "
                            "attachment listing", self.id, exc_info=True)
            return []
        out = []
        for filename, payload in bf_email_imap.extract_attachments(parsed):
            guessed = mimetypes.guess_type(filename)[0]
            out.append((filename, guessed or "application/octet-stream", payload))
        return out

    def _mobile_attachment_bytes(self, idx, max_bytes=None):
        """(filename, mimetype, bytes) for one attachment, or None.

        ``idx`` indexes the list ``_mobile_attachments`` returned, so the app
        never has to know which of the two storage shapes it is looking at —
        and never gets to name an arbitrary ir.attachment id.

        Returns [[TOO_LARGE]] past ``max_bytes``. The ORM branch consults
        ``file_size`` *before* decoding: a cap that only fires after the bytes
        are already in memory protects nothing.
        """
        self.ensure_one()
        if self.mail_message_id and self.attachment_ids:
            if idx < 0 or idx >= len(self.attachment_ids):
                return None
            att = self.attachment_ids[idx]
            if max_bytes and (att.file_size or 0) > max_bytes:
                return TOO_LARGE
            if not att.datas:
                return None
            return (att.name or "piece-jointe",
                    att.mimetype or "application/octet-stream",
                    base64.b64decode(att.datas))
        parts = self._raw_attachment_parts()
        if idx < 0 or idx >= len(parts):
            return None
        # The raw branch has to parse the message to know any size at all, so
        # the check can only happen here.
        if max_bytes and len(parts[idx][2]) > max_bytes:
            return TOO_LARGE
        return parts[idx]

    # ------------------------------------------------------------------
    # Serialization
    # ------------------------------------------------------------------
    def _mobile_record_ref(self):
        """The Odoo record this email was routed into, if any."""
        self.ensure_one()
        if not (self.res_model and self.res_id):
            return False
        return {
            "model": self.res_model,
            "id": self.res_id,
            "name": self.record_name or "",
        }

    def _mobile_message_dict(self, full=False, load_images=False):
        """One message. ``full`` adds the body, headers and attachments."""
        self.ensure_one()
        data = {
            "id": self.id,
            "thread_key": self._mobile_thread_key(),
            "direction": self.direction,
            "subject": self.subject or "",
            "from": self.email_from or "",
            "from_label": self._push_sender_label(),
            "date_ms": self._ms(self.date),
            "preview": (self.body_preview or "")[:PREVIEW_CHARS],
            "status": self.status,
            "is_handled": self.is_handled,
            "snoozed_until_ms": self._ms(self.snoozed_until),
            "category": self.category or "",
            "priority": self.priority or "",
            "has_attachments": self.has_attachments,
            "attachment_count": self.attachment_count,
            "partner_id": self.partner_id.id or False,
            "partner_name": self.partner_id.display_name or "",
            "account_id": self.account_id.id or False,
            "record": self._mobile_record_ref(),
            "is_question": self.is_question,
            "is_action_request": self.is_action_request,
            # L'étoile (\Flagged) du message lui-même.
            "is_flagged": bool(self.is_flagged),
        }
        if not full:
            return data
        body, blocked, images = self._reading_body(load_images=load_images)
        data.update(images)
        attachments = self._mobile_attachments()
        data.update({
            "to": self.email_to or "",
            "cc": self.email_cc or "",
            "body_html": body,
            "blocked_images": blocked,
            "attachments": attachments,
            # The stored counter is what the ingest saw; this is what can
            # actually be downloaded right now. They diverge when the raw
            # message is gone from the filestore, and the app should draw the
            # paperclip from what it can open, not from a stale promise.
            "attachment_count": len(attachments),
            "message_id_header": self.message_id_header or "",
        })
        return data

    # ------------------------------------------------------------------
    # Thread list
    # ------------------------------------------------------------------
    @api.model
    def _mobile_filter_sql(self, name):
        """(sql_fragment, params) for a named mailbox filter.

        The inbox definition mirrors ``bf.email.dashboard.action_view_inbox_active``
        so phone and desktop agree on what "unhandled" means: an IMAP row must
        still be in the INBOX, and chatter/gateway rows always count.
        """
        now = fields.Datetime.now()
        # ⚠️ Transcription SQL de `bf.email._inbox_domain` : un test
        # compare les deux sur un jeu de lignes, pas sur leur texte.
        #
        # 🔴 : transcrire ce que l'ORM ÉCRIT en SQL, pas ce que le
        # domaine a l'air de dire. `('is_muted', '=', False)` devient
        # `is_muted IS NULL OR is_muted = false`, et un Char à False
        # devient `IS NULL OR = ''`. Or Odoo ne remplit pas un booléen neuf
        # dans les lignes existantes : `is_muted = false` écartait toutes
        # les lignes d'avant la sourdine, et le téléphone montrait une
        # boîte vide au-dessus des trois courriels du poste.
        # Transcription de `bf.email._inbox_live_account_domain`.
        # `not any` de l'ORM = « pas un compte désactivé, ou pas de compte ».
        live = ("(account_id IS NULL OR account_id NOT IN "
                "(SELECT id FROM bf_email_account WHERE active IS NOT TRUE))")
        inbox = ("is_handled IS NOT TRUE AND is_muted IS NOT TRUE "
                 "AND %s "
                 "AND (imap_in_inbox IS TRUE "
                 "OR source IN ('chatter','gateway') "
                 # Nos copies « Sent » (`=ilike` de l'ORM, sans joker).
                 "OR imap_folder ILIKE '%s' "
                 "OR imap_folder IS NULL OR imap_folder = '')"
                 % (live, bf_email_imap.SENT_FOLDER))
        # La pastille de l'onglet Courriel : les non-lus DE LA
        # BOÎTE. Même règle que l'app pour « non lu » : `status == "new"` et
        # pas sortant (`direction` est requis, « pas sortant » veut donc dire
        # « in »).
        inbox_unread = "(%s) AND status = 'new' AND direction = 'in'" % inbox
        clauses = {
            "inbox": (inbox, []),
            # « Non lus » = celui du web (la boîte, non lu, entrant). Il
            # comptait aussi la sourdine et ce qui est rangé hors de l'INBOX
            # du serveur : le dossier montrait bien plus de courriels que la
            # pastille n'en annonçait.
            "unread": (inbox_unread, []),
            "inbox_unread": (inbox_unread, []),
            "snoozed": ("is_handled = true AND snoozed_until IS NOT NULL "
                        "AND snoozed_until > %%s AND %s" % live, [now]),
            "handled": ("is_handled = true AND (snoozed_until IS NULL "
                        "OR snoozed_until <= %s)", [now]),
            "sent": ("direction = 'out'", []),
            "unrouted": ("source = 'imap' AND res_model IS NULL "
                         "AND is_handled IS NOT TRUE AND %s" % live, []),
            "all": ("true", []),
        }
        if name not in clauses:
            raise UserError(_("Unknown filter: %s") % name)
        return clauses[name]

    @api.model
    def get_mobile_threads(self, filter_name="inbox", search=None, account_id=None,
                           offset=0, limit=25, grouped=True):
        """One page of conversations, newest activity first.

        ``grouped=False`` turns conversation folding off: every message becomes
        its own row, the way a plain IMAP client shows a mailbox. Same query,
        different grouping key — so paging, counts and filters keep behaving
        identically instead of needing a second code path that could drift.

        Returns ``{"threads": [...], "has_more": bool}``. Aggregation runs in
        SQL; only the newest row of each thread is then browsed through the
        ORM, so access rules still gate what actually gets serialized.
        """
        # Same reason as _mobile_counts: the aggregate below is raw SQL, so
        # any pending write must reach the database first or the list renders
        # the state before the user's last action.
        self.env.flush_all()
        limit = max(1, min(int(limit or 25), MAX_PAGE))
        offset = max(0, int(offset or 0))
        where, params = self._mobile_filter_sql(filter_name)
        sql = ["user_id = %s", "active = true", where]
        args = [self.env.uid] + list(params)

        if account_id:
            sql.append("account_id = %s")
            args.append(int(account_id))
        if search:
            term = "%%%s%%" % search.strip()
            sql.append("(subject ILIKE %s OR email_from ILIKE %s "
                       "OR body_preview ILIKE %s)")
            args += [term, term, term]

        # One row per conversation: newest message id, counts, latest date.
        # COALESCE on date because gateway rows can land with date NULL and a
        # NULL sort key would float them to an arbitrary end of the page.
        # Folded on the RFC 2822 root, or on the row itself when the reader
        # has asked to see messages rather than conversations.
        key_sql = ("COALESCE(NULLIF(thread_root_id, ''), 'id:' || id::text)"
                   if grouped else "'id:' || id::text")
        query = """
            SELECT %s AS tkey,
                   MAX(COALESCE(date, create_date))                        AS last_date,
                   COUNT(*)                                                AS msg_count,
                   COUNT(*) FILTER (
                       WHERE status = 'new' AND direction = 'in')          AS unread_count,
                   (ARRAY_AGG(id ORDER BY COALESCE(date, create_date) DESC,
                                          id DESC))[1]                     AS last_id
              FROM bf_email
             WHERE %s
          GROUP BY tkey
          ORDER BY last_date DESC
             LIMIT %%s OFFSET %%s
        """ % (key_sql, " AND ".join(sql))
        self.env.cr.execute(query, args + [limit + 1, offset])
        rows = self.env.cr.dictfetchall()

        has_more = len(rows) > limit
        rows = rows[:limit]
        by_last_id = {r["last_id"]: r for r in rows}
        # browse() keeps SQL order only if we re-order ourselves afterwards.
        records = self.browse(list(by_last_id)).exists()
        serialized = {rec.id: rec for rec in records}

        # « Supprimer » est refusé pour le fil ENTIER dès qu'un seul de
        # ses messages est classé sur une fiche. Le dernier message ne le dit pas : on demande au fil.
        classees = records._mobile_racines_classees() if grouped else set()
        etoilees = records._mobile_racines_etoilees() if grouped else set()

        threads = []
        for row in rows:
            rec = serialized.get(row["last_id"])
            if not rec:
                continue  # filtered out by an access rule between the two queries
            data = rec._mobile_message_dict()
            data.update({
                "thread_key": row["tkey"],
                "last_id": rec.id,
                "message_count": row["msg_count"],
                "unread_count": row["unread_count"],
                # Le fil porte l'étoile dès qu'un de ses messages l'a,
                # filtre ou pas : un fil étoilé puis archivé revient en Boîte
                # par sa seule réponse, et doit garder l'étoile. En vue par
                # message, c'est l'étoile du message.
                "thread_flagged": bool(rec.is_flagged)
                or (grouped and rec.thread_root_id in etoilees),
                "last_date_ms": self._ms(row["last_date"]),
                "can_trash": not rec.is_handled
                and not (rec.res_model and rec.res_id)
                and not (grouped and rec.thread_root_id in classees),
            })
            threads.append(data)
        return {"threads": threads, "has_more": has_more}

    def _mobile_racines_etoilees(self):
        """Les racines de fil (parmi celles de ``self``) dont un message actif
        de l'usager porte l'étoile, en une requête bornée à la page."""
        racines = {r.thread_root_id for r in self if r.thread_root_id}
        if not racines:
            return set()
        etoilees = self.search([
            ("thread_root_id", "in", list(racines)),
            ("user_id", "=", self.env.uid),
            ("is_flagged", "=", True),
        ])
        return set(etoilees.mapped("thread_root_id"))

    @api.model
    def _thread_domain(self, thread_key):
        """Domain matching every row of a conversation."""
        if not thread_key:
            raise UserError(_("Missing thread key."))
        if thread_key.startswith("id:"):
            try:
                return [("id", "=", int(thread_key[3:]))]
            except ValueError:
                raise UserError(_("Invalid thread key."))
        return [("thread_root_id", "=", thread_key)]

    @api.model
    def get_mobile_conversation(self, thread_key, load_images=False):
        """Every message of a conversation, oldest → newest.

        The last message comes back with its body inline: opening a thread to
        read the message that arrived is the whole point, and making the app
        round-trip for it would put a spinner on the common case. The rest
        carry previews and are fetched on expand.
        """
        domain = self._thread_domain(thread_key) + [("user_id", "=", self.env.uid)]
        records = self.search(domain, order="date asc, id asc")
        if not records:
            raise UserError(_("Thread not found."))
        truncated = len(records) > MAX_THREAD_MESSAGES
        if truncated:
            records = records[-MAX_THREAD_MESSAGES:]

        # Reading the thread is what "read" means. Without this the newest
        # message arrives already expanded — the reader sees it — yet the row
        # stays `new`, so the unread badge never clears from normal use. Marks
        # the whole conversation, like every mail client: the list counts
        # unread per thread, so clearing only the last one would leave the
        # badge lit on a thread with nothing left to read.
        records.action_mark_read()

        messages = [rec._mobile_message_dict() for rec in records[:-1]]
        messages.append(records[-1]._mobile_message_dict(
            full=True, load_images=load_images))
        return {
            "thread_key": thread_key,
            "subject": records[-1].subject or "",
            "messages": messages,
            "truncated": truncated,
        }

    @api.model
    def mobile_allow_remote_images(self, email_id, kind):
        """« Toujours pour cet expéditeur / ce domaine », depuis le téléphone.

        Rend le message relu sous la nouvelle règle, sans le marquer lu une
        seconde fois : l'app remplace la carte qu'elle affiche.
        """
        rec = self._mobile_own_email(email_id)
        self.inbox_allow_remote_images(rec.id, kind)
        return rec._mobile_message_dict(full=True)

    @api.model
    def mobile_forget_remote_images(self, email_id):
        """« Ne plus afficher automatiquement », depuis le téléphone."""
        rec = self._mobile_own_email(email_id)
        self.inbox_forget_remote_images(rec.id)
        return rec._mobile_message_dict(full=True)

    @api.model
    def _mobile_own_email(self, email_id):
        """Un courriel DE l'appelant, comme `get_mobile_message` l'exige."""
        try:
            email_id = int(email_id)
        except (TypeError, ValueError):
            raise UserError(_("Email not found."))
        rec = self.browse(email_id).exists()
        if not rec or rec.user_id.id != self.env.uid:
            raise UserError(_("Email not found."))
        return rec

    @api.model
    def get_mobile_message(self, email_id, load_images=False):
        """Full payload for one message, and mark it read on the way out."""
        rec = self.browse(int(email_id)).exists()
        if not rec or rec.user_id.id != self.env.uid:
            raise UserError(_("Email not found."))
        # Mark first, serialize second: the other order hands the app a
        # payload still claiming status "new" for a row it just read, and the
        # list it refreshes from would disagree with the message it is showing.
        rec.action_mark_read()
        return rec._mobile_message_dict(full=True, load_images=load_images)

    # ------------------------------------------------------------------
    # Bootstrap payload
    # ------------------------------------------------------------------
    @api.model
    def get_mobile_config(self):
        """Everything the app needs once, at login and on resume."""
        accounts = self.env["bf.email.account"].search([
            ("user_id", "=", self.env.uid), ("active", "=", True),
        ])
        return {
            "user_name": self.env.user.name,
            "branding": self._mobile_branding(),
            "tz": self.env.user.tz or "America/Montreal",
            # Suit le réglage « Où vit la signature » : le bloc marqué en
            # mode brouillon, vide en mode envoi (le serveur la pose alors au
            # rendu, et un composeur qui la préremplirait la doublerait).
            "signature": (
                self.env["bf.email"]._compose_signature_block_for_user()
                if self.env["bf.email"]._signature_placement() == "brouillon"
                else ""
            ),
            # Only the addressing bits — never host/login/password, which live
            # on the same model and are readable by the owner.
            "accounts": [{
                "id": acc.id,
                "name": acc.name or acc.login or "",
                "login": acc.login or "",
                "aliases": acc.email_aliases or "",
                "state": acc.state,
                # La couleur de la boîte AU BUREAU : celle de la société du
                # compte, que la boîte de réception peint (`_brand_colour`).
                # La couleur de l'avis seulement à défaut. Vide : l'app en
                # choisit une elle-même.
                "color": acc._brand_colour() or ACCOUNT_COLOR_HEX.get(acc.popup_color or "", ""),
            } for acc in accounts],
            "counts": self._mobile_counts(),
            "snooze_presets": self._mobile_snooze_presets(),
            "routable_models": self._mobile_routable_models(),
            "spawn_kinds": sorted(
                k for k, (model, _m) in SPAWN_KINDS.items()
                if model in self.env
            ),
            # Le serveur sait-il servir les brouillons du poste ? Annoncé
            # plutôt que deviné : une app qui sonde /drafts et lit un 404 ne
            # sait pas distinguer « cette instance est trop vieille » d'une
            # panne de réseau, et masquerait la section aux deux.
            "server_drafts": True,
            # Voir COMPOSE_API. Absent d'une instance plus ancienne : l'app
            # garde alors le composeur de la 2.43, destinataires calculés
            # au serveur et adresse d'envoi par défaut.
            "compose_api": COMPOSE_API,
            "identities": self._mobile_identities(),
            "recipient_groups": self.env["bf.recipient.group"]._groups_enabled(),
            # Le Cc et le Cci viennent du pont bf_email_management_cc_bcc.
            # Sans lui, une copie envoyée est refusée : l'app cache
            # alors les deux champs. Absent d'une instance plus ancienne : vrai.
            "copies": "cc" in self.env[
                "mail.compose.message"]._bf_champs_destinataires(),
            # Voir REPORT_API. Ce que le geste offre pour DES courriels donnés
            # se demande à `/report/options` : le dossier Indésirables et les
            # autorités dépendent du compte et de la société du courriel, pas
            # de l'instance.
            "report_api": REPORT_API,
            # Voir DRAFT_CITATION_API. Absent : pas de case au téléphone.
            "draft_citation_api": DRAFT_CITATION_API,
            # Voir TRASH_API.
            "trash_api": TRASH_API,
            # Voir FLAG_API.
            "flag_api": FLAG_API,
        }

    # ------------------------------------------------------------------
    # Adresses d'envoi
    # ------------------------------------------------------------------
    @api.model
    def _mobile_identities(self):
        """Les adresses sous lesquelles cette personne peut écrire.

        Les mêmes que le sélecteur « De » du poste : vérifiées, actives, les
        siennes. ``signature_text`` est la signature que l'envoi posera, en
        texte, pour que le téléphone montre sous quelle signature le message
        part — la résolution est celle du rendu (``_signature_for_identity``),
        pas une copie.
        """
        Identity = self.env["bf.email.identity"]
        usable = Identity._usable_for(self.env.user)
        default = Identity._default_for(self.env.user)
        return [{
            "id": identity.id,
            "name": identity.name or "",
            "email": identity.email or "",
            "is_default": identity == default,
            "account_id": identity.account_id.id or False,
            "signature_text": self._mobile_signature_text(identity),
        } for identity in usable]

    @api.model
    def _mobile_signature_text(self, identity):
        """La signature d'une identité, en texte court et lisible."""
        html_sig = self._signature_for_identity(identity) or ""
        if not html_sig.strip():
            return ""
        text = tools.html2plaintext(html_sig)
        lines = [line.strip() for line in text.splitlines()]
        return "\n".join(line for line in lines if line)[:500]

    @api.model
    def _mobile_identity(self, identity_id):
        """L'identité choisie au téléphone, ou une erreur.

        Relue parmi les identités UTILISABLES de la personne, pas par
        ``browse`` : l'identifiant vient de l'appareil. La garde du composeur
        (``_bf_check_identity``) la revérifie à l'envoi ; celle-ci refuse plus
        tôt, avec un message que le téléphone peut afficher tel quel, et
        avant qu'un envoi programmé ne fige une adresse interdite.
        """
        try:
            wanted = int(identity_id)
        except (TypeError, ValueError):
            wanted = 0
        identity = self.env["bf.email.identity"]._usable_for(
            self.env.user).filtered(lambda i: i.id == wanted)
        if not identity:
            raise UserError(_(
                "This sending address is not one of yours, or is no "
                "longer verified."))
        return identity

    @api.model
    def _mobile_schedule_date(self, scheduled_ms):
        """L'heure d'un envoi programmé, en UTC naïve comme Odoo la stocke.

        ``None`` quand rien n'est programmé. Refuse une heure passée ou trop
        proche (voir ``SCHEDULE_MIN_LEAD``) et une heure absurde.
        """
        if scheduled_ms in (None, False, "", 0, "0"):
            return None
        try:
            when = datetime.utcfromtimestamp(int(scheduled_ms) / 1000.0)
        except (TypeError, ValueError, OverflowError, OSError):
            raise UserError(_("The scheduled send time is unreadable."))
        now = fields.Datetime.now()
        if when < now + SCHEDULE_MIN_LEAD:
            raise UserError(_(
                "The scheduled send time has already passed. Choose a "
                "later time, or send now."))
        if when > now + SCHEDULE_MAX_AHEAD:
            raise UserError(_(
                "A send cannot be scheduled more than a year ahead."))
        return when.replace(microsecond=0)

    # ------------------------------------------------------------------
    # Réponse préparée
    # ------------------------------------------------------------------
    def _mobile_reply_to_pairs(self):
        """Le « À » d'une réponse, en paires ``(nom, adresse)``.

        La même règle que ``_build_reply_recipients``, SANS créer de fiche
        contact : préparer n'est pas envoyer. Ouvrir un composeur pour voir à
        qui l'on répondrait ne doit pas semer un ``res.partner`` par
        expéditeur inconnu ; la fiche naît à l'envoi, comme avant.
        """
        self.ensure_one()
        if self.direction == "in" and self.email_from:
            return split_address_list(self.email_from)
        if self.direction == "out" and self.email_to:
            return split_address_list(self.email_to)
        if self.partner_id and self.partner_id.email:
            return [(self.partner_id.name or "", self.partner_id.email)]
        return []

    def mobile_reply_prepare(self, mode="reply"):
        """Ce qu'une réponse enverrait, pour le montrer AVANT d'écrire.

        Jusqu'ici le téléphone n'affichait rien : « destinataires repris du
        message d'origine », et le serveur les calculait à l'envoi. On ne
        pouvait ni voir qui recevrait la réponse, ni ajouter une copie, ni
        retirer quelqu'un d'un « répondre à tous ». Le calcul est le même ; il
        est simplement fait avant, et l'app renvoie la liste retouchée.

        L'adresse d'envoi proposée est celle de la boîte qui a reçu
        (``_compose_identity``), comme au poste.
        """
        self.ensure_one()
        if mode not in ("reply", "reply_all", "forward"):
            raise UserError(_("Unknown send mode: %s") % mode)
        to_pairs, cc_pairs = [], []
        if mode != "forward":
            to_pairs = self._mobile_reply_to_pairs()
        if mode == "reply_all":
            exclude = self._bf_reply_exclusion_set(
                owner=self.user_id or None, sender=self.email_from)
            taken = {addr.lower() for _name, addr in to_pairs}
            for name, addr in (split_address_list(self.email_to)
                               + split_address_list(self.email_cc)):
                low = addr.strip().lower()
                if not low or low in exclude or low in taken:
                    continue
                taken.add(low)
                cc_pairs.append((name, addr.strip()))
            # Sans le pont du Cc, la copie conforme passe dans le
            # « À », comme au poste : l'envoi d'un Cc serait refusé.
            if "cc" not in self.env[
                    "mail.compose.message"]._bf_champs_destinataires():
                to_pairs, cc_pairs = to_pairs + cc_pairs, []
        prefix = "Fwd:" if mode == "forward" else "Re:"
        identity = self._compose_identity()
        model, res_id = self._composer_target()
        record = False
        if model != "bf.email":
            target = self.env[model].browse(res_id).exists()
            try:
                name = target.display_name if target else ""
            except AccessError:
                name = ""
            if target:
                record = {"model": model, "id": res_id, "name": name or ""}
        return {
            "mode": mode,
            "to": [{"name": n or "", "email": a} for n, a in to_pairs],
            "cc": [{"name": n or "", "email": a} for n, a in cc_pairs],
            "subject": dedup_subject_prefix(self.subject, force=prefix),
            "identity_id": identity.id or False,
            "record": record,
        }

    @api.model
    def _mobile_branding(self):
        """Brand identity of the instance, so the app wears the tenant's colours.

        Read **defensively**. ``report_brand_*`` come from ``bluefox_branding``
        which may not be installed; ``primary_color`` / ``secondary_color`` are
        native ``res.company`` fields and are the fallback. Nothing here is
        required: an instance with no branding at all is a normal instance, not
        an error, and the app owns the default.

        Colours are validated as ``#RRGGBB`` before being sent. A malformed
        value in the database would otherwise reach a colour parser on the
        phone, and "the mailbox won't open" is a poor way to learn that someone
        typed "bleu" into a settings field.
        """
        company = self.env.company.sudo()

        def hex_colour(*field_names):
            for name in field_names:
                if name not in company._fields:
                    continue
                value = (company[name] or "").strip()
                if re.fullmatch(r"#[0-9A-Fa-f]{6}", value) \
                        and value.upper() not in ODOO_STOCK_COLOURS:
                    return value.upper()
            return None

        return {
            "name": company.name or "",
            # bluefox_branding first, native Odoo colours as the fallback.
            "primary": hex_colour("report_brand_primary", "primary_color"),
            "dark": hex_colour("report_brand_dark", "secondary_color"),
            # Odoo serves the company logo publicly on this route; no extra
            # endpoint and no base64 bloat in the JSON.
            "logo_url": "/web/binary/company_logo",
        }

    @api.model
    def _mobile_counts(self, grouped=True):
        """Badge counts per mailbox filter — returned after every mutation so
        the app never has to guess how a write moved the totals.

        ⚠️ **Compte ce que la liste AFFICHE, pas ce que la table contient.**
        ``get_mobile_threads`` replie une conversation en une seule ligne ;
        compter les messages donnait donc « Boîte de réception · 6 » au-dessus
        de cinq lignes, et un fil de cinq messages affichait 5 au-dessus d'UNE
        ligne. Même clé de repli que la liste (racine RFC 2822, à défaut la
        ligne elle-même), et ``grouped=False`` compte les messages, comme la
        vue à plat qu'elle sert alors.

        ``flush_all`` first: these counts are read with raw SQL, which does not
        see ORM writes still sitting in the environment's cache. Without it,
        archiving an email returns the totals from *before* the archive and the
        phone's badge trails one action behind, forever.
        """
        self.env.flush_all()
        what = ("COUNT(DISTINCT COALESCE(NULLIF(thread_root_id, ''), "
                "'id:' || id::text))" if grouped else "COUNT(*)")
        names = ("inbox", "unread", "inbox_unread", "snoozed", "unrouted")
        counts = {}
        by_account = {}
        for name in names:
            where, params = self._mobile_filter_sql(name)
            self.env.cr.execute(
                "SELECT %s FROM bf_email "
                "WHERE user_id = %%s AND active = true AND %s" % (what, where),
                [self.env.uid] + list(params),
            )
            counts[name] = self.env.cr.fetchone()[0]
            # Les mêmes totaux boîte par boîte, pour les sections d'une liste
            # filtrée sur un compte. ⚠️ Pas la somme des boîtes pour
            # le total : un fil qui a touché deux boîtes compte une fois dans
            # chacune, mais une seule fois en tout.
            self.env.cr.execute(
                "SELECT account_id, %s FROM bf_email "
                "WHERE user_id = %%s AND active = true AND account_id IS NOT NULL "
                "AND %s GROUP BY account_id" % (what, where),
                [self.env.uid] + list(params),
            )
            for account_id, total in self.env.cr.fetchall():
                by_account.setdefault(str(account_id), dict.fromkeys(names, 0))[name] = total
        counts["by_account"] = by_account
        return counts

    @api.model
    def _mobile_routable_models(self):
        """Allowlisted routing targets that exist and the user may read."""
        out = []
        for model in ROUTABLE_MODELS:
            if model not in self.env:
                continue
            if not self.env[model].check_access_rights("read", raise_exception=False):
                continue
            out.append({
                "model": model,
                "label": self.env["ir.model"]._get(model).name or model,
            })
        return out

    @api.model
    def _mobile_snooze_presets(self):
        """Snooze options resolved in the *user's* timezone.

        The desktop wizard builds "tonight (18h)" with a naive
        ``fields.Datetime.now().replace(hour=18)``, which is 18:00 UTC — early
        afternoon in Montreal. Computing in the user's tz and converting back
        is what makes the phone's "ce soir" actually mean this evening.
        """
        tz = self._mobile_user_tz()
        local_now = fields.Datetime.now().replace(tzinfo=pytz.UTC).astimezone(tz)

        def at(day_offset, hour):
            target = (local_now + timedelta(days=day_offset)).date()
            naive = datetime.combine(target, time(hour=hour))
            return tz.localize(naive).astimezone(pytz.UTC).replace(tzinfo=None)

        tonight = at(0, 18)
        if tonight <= fields.Datetime.now():
            tonight = at(1, 18)
        days_ahead = (7 - local_now.weekday()) % 7 or 7
        return [
            {"key": "1h", "label": _("In 1 hour"),
             "until_ms": self._ms(fields.Datetime.now() + timedelta(hours=1))},
            {"key": "3h", "label": _("In 3 hours"),
             "until_ms": self._ms(fields.Datetime.now() + timedelta(hours=3))},
            {"key": "tonight", "label": _("Tonight (6 PM)"),
             "until_ms": self._ms(tonight)},
            {"key": "tomorrow", "label": _("Tomorrow morning (8 am)"),
             "until_ms": self._ms(at(1, 8))},
            {"key": "nextweek", "label": _("Next Monday (8 AM)"),
             "until_ms": self._ms(at(days_ahead, 8))},
        ]

    # ------------------------------------------------------------------
    # Headless triage
    # ------------------------------------------------------------------
    @api.model
    def _mobile_browse(self, email_ids):
        """Browse ids owned by the calling user, or raise.

        The owner ir.rule would already refuse a foreign row, but
        ``group_email_admin`` members can read every user's mail: without this
        check an admin's phone could archive somebody else's inbox.
        """
        # Coerced defensively: a malformed email_ids from a buggy or hostile
        # client must come back as a 400, not blow up into a 500.
        # 🔴 Un booléen N'EST PAS un identifiant :
        # `isinstance(True, int)` vaut vrai en Python, donc `email_ids: true`
        # passait la garde du scalaire et devenait `[1]` — le courriel n° 1 de
        # la base. Préexistant, mais ce lot met une écriture IMAP, une règle de
        # boîte et une plainte à une autorité derrière cette coercition.
        # Refusé aux deux niveaux : le drapeau nu et le drapeau dans la liste.
        if isinstance(email_ids, bool):
            raise UserError(_("Invalid email list."))
        if isinstance(email_ids, (int, str)):
            email_ids = [email_ids]
        if not isinstance(email_ids, (list, tuple)):
            raise UserError(_("Invalid email list."))
        if any(isinstance(i, bool) for i in email_ids):
            raise UserError(_("Invalid email list."))
        try:
            ids = [int(i) for i in email_ids]
        except (TypeError, ValueError):
            raise UserError(_("Invalid email list."))
        if not ids:
            raise UserError(_("No email targeted."))
        if len(ids) > MAX_BULK_IDS:
            raise UserError(
                _("Too many emails at once (%(count)d, maximum %(max)d).")
                % {"count": len(ids), "max": MAX_BULK_IDS})
        records = self.browse(ids).exists()
        foreign = records.filtered(lambda r: r.user_id.id != self.env.uid)
        if foreign:
            raise AccessError(_("These emails belong to another user."))
        return records

    def _mobile_non_lus_du_fil(self):
        """Les entrants non lus des fils de ces lignes, chez le même propriétaire.

        🔴 En vue par conversation, une ligne de la liste EST un fil, mais
        l'appli n'envoie que l'identifiant de son dernier message. « Marquer lu »
        ne marquait que lui : un message plus ancien et non lu du même fil
        rallumait la ligne en gras au rafraîchissement suivant, alors que l'appli
        venait d'en effacer le compteur. On étend au fil, comme l'ouverture du
        fil le fait déjà (`get_mobile_conversation`). Même clé de fil que la
        liste : la racine RFC 2822, un message sans racine restant seul.

        ⚠️ Seulement les messages au plus aussi récents que la ligne envoyée :
        l'appli envoie le DERNIER message que la liste montrait. Un message
        arrivé après, que la personne n'a jamais vu, garde son gras et sa
        notification.
        """
        racines = {r.thread_root_id for r in self if r.thread_root_id}
        if not racines:
            return self.browse()
        return self.search([
            ("thread_root_id", "in", list(racines)),
            ("user_id", "=", self.env.uid),
            ("status", "=", "new"),
            ("direction", "=", "in"),
            ("id", "<=", max(self.ids)),
        ], limit=MAX_FIL_MARQUE)

    @api.model
    def mobile_mark_read(self, email_ids, grouped=True):
        records = self._mobile_browse(email_ids)
        etendus = records._mobile_non_lus_du_fil() - records if grouped else self.browse()
        (records | etendus).action_mark_read()
        push = self.env["bf.email.unifiedpush"]
        for rec in records:
            push._notify_clear(self.env.user, rec.id)
        # Seuls les messages RÉCENTS du fil ont pu garder leur propre notification
        # (au-delà de 5 à la fois, le téléphone reçoit un résumé sans identifiant,
        # que l'effacement par id n'atteint pas). Peu, donc : une rafale de 400
        # POST viderait le seau de l'ntfy pour les autres avis.
        limite = fields.Datetime.now() - timedelta(hours=48)
        a_effacer = etendus.filtered(lambda r: r.create_date and r.create_date >= limite)[:MAX_AVIS_EFFACES]
        if a_effacer:
            # APRÈS la validation et dans un fil : un POST de 8 s par message et
            # par appareil ne doit pas tenir la requête.
            a_effacer._mobile_effacer_avis_apres_commit()
        return self._mobile_counts(grouped=grouped)

    def _mobile_effacer_avis_apres_commit(self):
        base, uid, ids = self.env.cr.dbname, self.env.uid, list(self.ids)
        self.env.cr.postcommit.data.setdefault(AVIS_DEJA_EFFACES, set()).update(ids)

        def _effacer():
            from odoo.modules.registry import Registry
            try:
                # Les appareils lus une fois, dans un premier curseur refermé ; le
                # second n'écrit rien pendant les POST : les appareils morts ne sont
                # purgés qu'à la fin, pour ne tenir aucun verrou pendant le réseau.
                with Registry(base).cursor() as cr:
                    env = api.Environment(cr, SUPERUSER_ID, {})
                    appareils = env["bf.email.unifiedpush"]._devices(env["res.users"].browse(uid))
                    cibles = [(a.id, a.push_endpoint, a.push_p256dh, a.push_auth) for a in appareils]
                morts = set()
                with Registry(base).cursor() as cr:
                    push = api.Environment(cr, SUPERUSER_ID, {})["bf.email.unifiedpush"]
                    for email_id in ids:
                        for app_id, point, p256dh, auth in cibles:
                            if app_id in morts or not safe_push_endpoint(point):
                                continue
                            try:
                                reponse = push._post(point, {"type": "mail_clear", "email_id": int(email_id)},
                                                     p256dh, auth)
                                if reponse.status_code in (403, 404, 410):
                                    morts.add(app_id)
                            except Exception:  # noqa: BLE001
                                continue
                    if morts:
                        env = push.env
                        env["bf.email.mobile.device"].browse(list(morts)).write({"push_endpoint": False})
            except Exception:
                _logger.warning("Marquer lu : effacement des notifications du fil échoué.", exc_info=True)

        self.env.cr.postcommit.add(lambda: threading.Thread(target=_effacer, daemon=True).start())

    # ------------------------------------------------------------------
    # Lu ou rangé AILLEURS, effacé du téléphone aussi
    # ------------------------------------------------------------------
    # Avant, seul un geste fait AU téléphone effaçait son avis. Un courriel lu
    # ou rangé au bureau, par une règle, par la synchronisation IMAP (lu dans
    # un autre client) ou depuis un second téléphone gardait le sien dans la
    # cloche du téléphone. Sans effet là où la poussée de courriel est
    # éteinte (`bf_email.push_enabled = 0`) : rien n'y part tant qu'elle l'est.
    def write(self, vals):
        quittent = self.browse()
        devient_lu = "status" in vals and vals["status"] != "new"
        devient_range = bool(vals.get("is_handled"))
        if devient_lu or devient_range:
            quittent = self.filtered(
                lambda r: r.direction == "in" and r.user_id and (
                    (devient_lu and r.status == "new")
                    or (devient_range and not r.is_handled)))
        res = super().write(vals)
        if quittent:
            quittent._bf_avis_lus_ailleurs()
        return res

    def _bf_avis_lus_ailleurs(self):
        """Note les lignes à effacer ; UN envoi par transaction, après la validation.

        Par propriétaire : l'avis de chaque ligne récente (48 h, au plus
        `MAX_AVIS_EFFACES`), sauf celles qu'un geste du téléphone a déjà
        effacées. Et si le propriétaire n'a plus AUCUN non-lu en boîte,
        `mail_clear_all` à la place : il efface aussi le résumé « N nouveaux
        courriels » d'une synchronisation, qui ne porte pas d'identifiant.
        """
        # Personne à prévenir (poussée éteinte, aucun appareil) : ni fil, ni curseur.
        push = self.env["bf.email.unifiedpush"]
        joignables = {}
        for proprietaire in self.mapped("user_id"):
            joignables[proprietaire.id] = bool(push._devices(proprietaire))
        lignes = self.filtered(lambda r: joignables.get(r.user_id.id))
        if not lignes:
            return
        donnees = self.env.cr.postcommit.data
        en_attente = donnees.get(AVIS_LUS_AILLEURS)
        if en_attente is None:
            en_attente = donnees[AVIS_LUS_AILLEURS] = {}
            deja = donnees.setdefault(AVIS_DEJA_EFFACES, set())
            base = self.env.cr.dbname
            fil = type(self)._bf_effacer_avis_lus_ailleurs

            def _lancer():
                travail = {uid: set(ids) - deja for uid, ids in en_attente.items()}
                threading.Thread(target=fil, args=(base, travail), daemon=True).start()

            self.env.cr.postcommit.add(_lancer)
        limite = fields.Datetime.now() - timedelta(hours=48)
        for rec in lignes:
            ids = en_attente.setdefault(rec.user_id.id, set())
            if rec.create_date and rec.create_date >= limite:
                ids.add(rec.id)

    @api.model
    def _bf_plan_effacement(self, travail):
        """Ce qui part, par propriétaire : [(appareils, charges)]. Lu en base, rien d'envoyé."""
        cibles = []
        for uid, ids in travail.items():
            appareils = self.env["bf.email.unifiedpush"]._devices(self.env["res.users"].browse(uid))
            if not appareils:
                continue
            reste = self.search_count([
                ("user_id", "=", uid), ("direction", "=", "in"),
                ("status", "=", "new"), ("is_handled", "=", False),
            ])
            if reste:
                charges = [{"type": "mail_clear", "email_id": int(i)}
                           for i in sorted(ids, reverse=True)[:MAX_AVIS_EFFACES]]
            else:
                charges = [{"type": "mail_clear_all"}]
            if charges:
                cibles.append(([(a.id, a.push_endpoint, a.push_p256dh, a.push_auth)
                                for a in appareils], charges))
        return cibles

    @staticmethod
    def _bf_effacer_avis_lus_ailleurs(base, travail):
        """Le fil d'effacement, hors de toute requête (un POST peut durer 8 s).

        Le premier curseur, qui lit la base, est refermé avant le réseau ; le
        second ne sert qu'à retirer les points morts, comme dans
        `_mobile_effacer_avis_apres_commit`. ⚠️ Résidu connu : `mail_clear_all`
        part quand la boîte n'a plus de non-lu VALIDÉ ; l'avis d'un courriel
        ingéré dans une transaction pas encore validée peut être effacé avec.
        """
        from odoo.modules.registry import Registry
        try:
            with Registry(base).cursor() as cr:
                cibles = api.Environment(cr, SUPERUSER_ID, {})["bf.email"]._bf_plan_effacement(travail)
            if not cibles:
                return
            morts = set()
            with Registry(base).cursor() as cr:
                push = api.Environment(cr, SUPERUSER_ID, {})["bf.email.unifiedpush"]
                for appareils, charges in cibles:
                    for charge in charges:
                        for app_id, point, p256dh, auth in appareils:
                            if app_id in morts or not safe_push_endpoint(point):
                                continue
                            try:
                                reponse = push._post(point, charge, p256dh, auth)
                                if reponse.status_code in (403, 404, 410):
                                    morts.add(app_id)
                            except Exception:  # noqa: BLE001
                                continue
                if morts:
                    push.env["bf.email.mobile.device"].browse(list(morts)).write(
                        {"push_endpoint": False})
        except Exception:
            _logger.warning("Lu ailleurs : effacement des avis du téléphone échoué.", exc_info=True)

    # ------------------------------------------------------------------
    # Le fil d'une ligne regroupée
    # ------------------------------------------------------------------
    def _mobile_fil_a_ranger(self):
        """Ce qui, dans le fil de ces lignes, tient la ligne dans la boîte.

        🔴 En vue par conversation, l'appli n'envoie que le DERNIER message de la
        ligne. Archiver lui seul laissait les autres non traités : l'appli
        masquait le fil 60 s, puis il revenait avec le message précédent (un
        même fil archivé cinq fois de suite). Même défaut que « marquer lu »,
        corrigé avant ; même clé de fil que la liste.

        Les messages non traités du même propriétaire, hors sourdine (la
        sourdine les tient déjà hors de la boîte) et hors compte désactivé, au
        plus aussi récents que la ligne envoyée, bornés FIL PAR FIL (un lot de
        la sélection multiple mêle des fils d'âges différents).

        Plus récent = id plus haut, comme « marquer lu » : un message
        ingéré après la ligne n'a pas pu être vu. Une seule exception, par la
        date : une copie ancienne importée tard (id plus haut, date plus
        vieille) s'affichait SOUS la ligne et ramenait le fil. Elle part, sauf
        si c'est un entrant non lu : celui-là (un courriel retenu par le
        greylisting, Date d'avant la ligne, arrivé après l'affichage) n'a
        jamais été vu, il reste, garde sa notification et ramène le fil, et
        c'est voulu.
        """
        bornes = {}
        for r in self:
            if not r.thread_root_id:
                continue
            quand = r.date or r.create_date
            id_max, date_max = bornes.get(r.thread_root_id, (0, quand))
            bornes[r.thread_root_id] = (max(id_max, r.id), max(date_max, quand))
        if not bornes:
            return self.browse()
        # La définition de la boîte, la seule (`_inbox_domain`) : non traité, hors
        # sourdine, compte vivant, et DANS l'INBOX (ou sans contrepartie IMAP, ou
        # notre copie « Sent »). Un frère classé ailleurs au serveur par une règle
        # (`set_folder`, non traité) ne tient pas la ligne en boîte ; le ranger le
        # laissait dans son dossier, et « Annuler » le copiait ensuite dans une
        # INBOX où il n'avait jamais été.
        freres = self.search([
            ("thread_root_id", "in", list(bornes)),
            ("user_id", "=", self.env.uid),
            *self._inbox_domain(),
        ], limit=MAX_FIL_MARQUE, order="id desc")

        def _dans_la_ligne(r):
            id_max, date_max = bornes[r.thread_root_id]
            if r.id <= id_max:
                return True
            if r.direction == "in" and r.status == "new":
                return False
            return (r.date or r.create_date) <= date_max

        return freres.filtered(_dans_la_ligne)

    def _mobile_fil_a_restaurer(self):
        """Ce qu'« Annuler » doit ramener avec ces lignes.

        L'appli (même d'avant le correctif) annule en renvoyant le SEUL
        identifiant qu'elle avait envoyé. Le serveur retrouve donc ce que le
        geste a rangé avec lui : le même fil, la même seconde de rangement
        (`handled_at`, écrite d'un seul `write` pour tout le lot), le même
        report, et le même état : une ligne archivée ne ramène pas un message
        du fil jeté depuis au bureau (`action_trash` garde son `handled_at`),
        une ligne jetée ramène ce qui a été jeté avec elle. Ce qui avait été
        rangé avant, à un autre moment, ne revient pas ; un report posé
        ailleurs garde son horloge.
        """
        domaines = []
        for rec in self:
            if not (rec.thread_root_id and rec.is_handled and rec.handled_at):
                continue
            domaines.append([
                ("thread_root_id", "=", rec.thread_root_id),
                ("handled_at", "=", rec.handled_at),
                ("snoozed_until", "=", rec.snoozed_until or False),
                ("active", "=", rec.active),
            ])
        if not domaines:
            return self.browse()
        from odoo.osv import expression
        return self.with_context(active_test=False).search(
            expression.AND([
                expression.OR(domaines),
                [("user_id", "=", self.env.uid), ("is_handled", "=", True)],
            ]), limit=MAX_FIL_MARQUE).with_context(active_test=True)

    def _mobile_racines_classees(self):
        """Racines de fil dont au moins un message du propriétaire est classé."""
        racines = {r.thread_root_id for r in self if r.thread_root_id}
        if not racines:
            return set()
        classees = self.search([
            ("thread_root_id", "in", list(racines)),
            ("user_id", "=", self.env.uid),
            ("res_model", "!=", False),
            ("res_id", "!=", False),
        ])
        return set(classees.mapped("thread_root_id"))

    def _mobile_effacer_avis(self, etendus):
        """Avis du téléphone : ceux des lignes envoyées, et des récentes du fil."""
        push = self.env["bf.email.unifiedpush"]
        for rec in self:
            push._notify_clear(self.env.user, rec.id)
        limite = fields.Datetime.now() - timedelta(hours=48)
        a_effacer = etendus.filtered(
            lambda r: r.create_date and r.create_date >= limite)[:MAX_AVIS_EFFACES]
        if a_effacer:
            a_effacer._mobile_effacer_avis_apres_commit()

    @api.model
    def mobile_set_handled(self, email_ids, handled=True, grouped=True):
        """Archive (or restore) from the phone, IMAP write-back included.

        ``action_archive`` is reused verbatim rather than writing the fields
        directly: it is what moves the message to ``Archives/{YYYY}`` on the
        real mailbox and closes the row's reminder activities.

        ``grouped`` : la ligne est un fil, et le geste vaut pour le
        fil — ranger, comme ramener par « Annuler ».
        """
        records = self._mobile_browse(email_ids)
        if handled:
            etendus = (records._mobile_fil_a_ranger() - records
                       if grouped else self.browse())
            # Un seul `action_archive` pour tout le lot : une seule seconde de
            # rangement, que « Annuler » relit (`_mobile_fil_a_restaurer`).
            (records | etendus).with_context(
                with_undo_redirect=False).action_archive()
            records._mobile_effacer_avis(etendus)
        else:
            etendus = (records._mobile_fil_a_restaurer() - records
                       if grouped else self.browse())
            (records | etendus).action_unhandle()
        return self._mobile_counts(grouped=grouped)

    @api.model
    def mobile_set_flagged(self, email_ids, flagged):
        """L'étoile au téléphone : pose ou retire ``\\Flagged``.

        Le message visé, jamais son fil : l'app touche l'étoile d'un message
        dans la conversation ouverte. ``_bf_poser_suivi`` est le geste du
        bureau, recopie au serveur IMAP comprise, avec ses règles (une ligne
        confiée garde son étoile dans Odoo).

        🔴 ``flagged`` est exigé et doit être un booléen JSON : un client qui
        l'oublie ou l'envoie mal ne doit pas RETIRER l'étoile en silence.
        """
        if not isinstance(flagged, bool):
            raise UserError(_("Say whether the email is starred."))
        records = self._mobile_browse(email_ids)
        records._bf_poser_suivi(flagged)
        return {str(r.id): bool(r.is_flagged) for r in records}

    @api.model
    def mobile_trash(self, email_ids, grouped=True):
        """« Supprimer » au téléphone : la corbeille IMAP du bureau.

        Même geste que « Corbeille » dans la boîte web (`action_trash`) : le
        message va dans Trash au serveur, la ligne sort de toute liste, et
        « Annuler » (`/handle` à faux, mêmes identifiants) le ramène dans
        l'INBOX. Rien n'est effacé pour de bon.

        ⛔ Refusé dès qu'un message visé est classé sur une fiche ; en vue par
        conversation, dès qu'UN SEUL message du fil l'est : le message appartient au dossier, et un fil à moitié
        jeté reviendrait dans la boîte avec son message classé.
        """
        records = self._mobile_browse(email_ids)
        if records.filtered(lambda r: r.res_model and r.res_id):
            raise UserError(_(
                "An email filed on a record cannot be deleted from here: "
                "it belongs to its folder."))
        if grouped and records._mobile_racines_classees():
            raise UserError(_(
                "An email in this thread is filed on a record: the thread "
                "cannot be deleted from here."))
        # Ce qui est EN BOÎTE seulement. Un message déjà traité (archivé,
        # reporté) garde son état : le jeter ne jetterait pas ses frères rangés
        # avec lui, la ligne reviendrait dans « Traités » ou « Reportés » avec le
        # précédent, et « Annuler » le remettrait en boîte alors qu'il n'y était
        # pas. Mais un dernier message traité (un envoi né
        # traité, vu depuis l'écran du fil) emporte quand même ce qui reste du
        # fil en boîte.
        cibles = records.filtered(lambda r: not r.is_handled)
        if grouped:
            cibles |= records._mobile_fil_a_ranger()
        if not cibles:
            raise UserError(_(
                "Nothing is in the inbox here: an archived or snoozed "
                "email must first be moved back to the inbox to be "
                "deleted."))
        etendus = cibles - records
        cibles.action_trash()
        # `action_trash` n'écrit pas l'heure : c'est elle qui permet à
        # « Annuler » de retrouver tout le fil jeté par ce geste.
        cibles.with_context(active_test=False).write(
            {"handled_at": fields.Datetime.now(), "snoozed_until": False})
        records._mobile_effacer_avis(etendus)
        counts = self._mobile_counts(grouped=grouped)
        return {"counts": counts, "trashed_ids": cibles.ids}

    @api.model
    def mobile_snooze(self, email_ids, until_ms, grouped=True):
        """Defer out of the inbox until ``until_ms`` (epoch ms, UTC)."""
        records = self._mobile_browse(email_ids)
        # Reporter une ligne regroupée reporte son fil (même défaut que
        # l'archivage : le message précédent ramenait la ligne).
        etendus = (records._mobile_fil_a_ranger() - records
                   if grouped else self.browse())
        try:
            until = datetime.fromtimestamp(
                int(until_ms) / 1000.0, tz=pytz.UTC).replace(tzinfo=None)
        except (TypeError, ValueError, OSError, OverflowError):
            raise UserError(_("Invalid snooze date."))
        if until <= fields.Datetime.now():
            raise UserError(_("The snooze date must be in the future."))
        (records | etendus).write({
            "is_handled": True,
            "handled_at": fields.Datetime.now(),
            "snoozed_until": until,
        })
        records._mobile_effacer_avis(etendus)
        return self._mobile_counts(grouped=grouped)

    # ------------------------------------------------------------------
    # Outbound attachments
    # ------------------------------------------------------------------
    @api.model
    def mobile_stage_upload(self, device, filename, content, mimetype=None):
        """Park an uploaded file until a send claims it.

        Staged under a marker model of our own rather than left unattached:
        the send path must be able to tell "a file this user just uploaded
        from this device" apart from "any ir.attachment id in the database".
        See ``_mobile_claim_uploads`` for why that distinction is the whole
        point of this method existing.
        """
        name = (filename or "piece-jointe").strip() or "piece-jointe"
        attachment = self.env["ir.attachment"].sudo().create({
            "name": name[:180],
            "raw": content,
            "mimetype": mimetype or "application/octet-stream",
            "res_model": UPLOAD_MARKER_MODEL,
            "res_id": device.id,
            # create_uid is what _mobile_claim_uploads matches on; force it to
            # the device's user rather than whoever the sudo env belongs to.
            "create_uid": self.env.uid,
        })
        return {
            "ok": True,
            "attachment_id": attachment.id,
            "name": attachment.name,
            "size": attachment.file_size or len(content),
            "mimetype": attachment.mimetype or "",
        }

    @api.model
    def _mobile_claim_uploads(self, device, attachment_ids, target_model,
                              target_res_id):
        """Validate ids the client wants to attach, consume them, return them.

        **This is a security boundary, not a lookup.** Without it, ``/reply``
        would take any ``ir.attachment`` id and mail it out — a one-request
        exfiltration of every document in the database, from an account that
        may legitimately hold none of them. So an id is only accepted when it
        is all four of: staged under our marker model, staged by *this*
        device, created by *this* user, and still unclaimed.

        "Consume" is not bookkeeping. Leaving a sent attachment parked under
        the marker has two consequences, both bad: ``_gc_uploads`` would delete
        it 24 hours later — **stripping the file off mail already sent** — and
        the same id could be re-attached to further messages, which is what
        "single-use" was supposed to prevent. Re-parenting onto the record the
        message lands on is also simply where Odoo keeps chatter attachments,
        so the file ends up filed the way the desktop would have filed it.
        """
        ids = [int(i) for i in (attachment_ids or [])]
        if not ids:
            return []
        Attachment = self.env["ir.attachment"].sudo()
        staged = Attachment.search([
            ("id", "in", ids),
            ("res_model", "=", UPLOAD_MARKER_MODEL),
            ("res_id", "=", device.id),
            ("create_uid", "=", self.env.uid),
        ])
        if len(staged) != len(set(ids)):
            raise UserError(_("Unknown or already sent attachment."))
        total = sum(att.file_size or 0 for att in staged)
        if total > UPLOAD_TOTAL_MAX:
            raise UserError(
                _("Attachments exceed %d MB in total.")
                % (UPLOAD_TOTAL_MAX // (1024 * 1024)))
        staged.write({"res_model": target_model, "res_id": target_res_id})
        return staged.ids

    @api.model
    def _gc_uploads(self, hours=24):
        """Drop staged uploads no send ever claimed (composer abandoned)."""
        cutoff = fields.Datetime.now() - timedelta(hours=hours)
        stale = self.env["ir.attachment"].sudo().search([
            ("res_model", "=", UPLOAD_MARKER_MODEL),
            ("create_date", "<", cutoff),
        ])
        count = len(stale)
        if stale:
            stale.unlink()
        return count

    # ------------------------------------------------------------------
    # Sending
    # ------------------------------------------------------------------
    @api.model
    def _mobile_compose_body(self, body, is_html=False):
        """The user's typed body, as HTML fit to send.

        Two modes, and the distinction matters. Plain text is *escaped*: what
        someone types is text, and `<b>` in a sentence must survive as those
        four characters. Rich text is *sanitized*: the client sends real markup,
        so it is filtered rather than escaped — the phone is not a trusted
        source, and this body goes into the chatter and out by email.
        """
        if is_html:
            cleaned = tools.html_sanitize(body or "")
            # A sanitizer that ate everything means the payload was entirely
            # markup we refuse; sending an empty message is not what was meant.
            if not re.sub(r"<[^>]+>|&nbsp;|\s", "", cleaned):
                raise UserError(_("The message is empty."))
            return cleaned
        return self._mobile_body_to_html(body)

    @staticmethod
    def _mobile_body_to_html(body):
        """Phone composer text → HTML, newlines preserved, markup escaped."""
        escaped = (body or "").replace("&", "&amp;").replace(
            "<", "&lt;").replace(">", "&gt;")
        paragraphs = [p.replace("\n", "<br/>") for p in escaped.split("\n\n")]
        return "".join('<p style="margin:0 0 12px 0;">%s</p>' % p
                       for p in paragraphs if p.strip()) or "<p><br/></p>"

    @api.model
    def _guard_recipient_count(self, to_ids, cc_ids):
        """Refuse a send addressed to an implausible number of people.

        Applies to the recipients the *server* derived as well as to a list the
        client supplied. Reply-all is the reason: a thread that reached sixty
        people is exactly where one tap on a phone does damage that cannot be
        undone. Refusing with an explanation is a worse feature and a much
        better outcome than sending it.
        """
        total = len(set(to_ids) | set(cc_ids))
        if total > MAX_RECIPIENTS:
            raise UserError(
                _("This message would target %(count)d recipients "
                  "(maximum %(max)d from the phone). Send it from Odoo if "
                  "this is intended.")
                % {"count": total, "max": MAX_RECIPIENTS})

    @api.model
    def _mobile_address_pairs(self, addresses):
        """Les destinataires reçus de l'API, en paires ``(nom, adresse)`` validées.

        🔴 Une chaîne n'est PAS une liste. Parcourue telle quelle,
        ``"to": "a@b.c"`` donnait un destinataire par CARACTÈRE : une fiche
        contact « a », « @ », « b »…, un envoi vers des adresses qui n'existent
        pas, et ``{"ok": true}`` quand même. L'app envoie toujours une liste ;
        un client tiers de l'API envoie volontiers une chaîne, et un corps posté
        en formulaire (que ``_body`` accepte) n'a QUE des chaînes.

        - **Liste** : un élément, une adresse, comme avant.
        - **Chaîne** : lue comme un en-tête To:, découpée aux virgules par
          ``getaddresses``, qui respecte les guillemets de
          ``"Exemple, Noémie" <n@x.ca>``.

        Toute entrée qui n'est pas une adresse fait refuser le message ENTIER
        (400 au téléphone), avant qu'une seule fiche soit créée : un envoi
        amputé en silence d'un destinataire est pire qu'un refus.

        ⚠️ ``getaddresses`` et ``parseaddr`` PERDENT du texte sans le dire :
        ``"pas une adresse"`` rend ``pas``, et ``"a@b.c; d@e.f"`` ne rend
        qu'une paire vide. D'où les deux règles : une paire vide refuse la
        chaîne, et le refus cite l'entrée telle qu'elle a été REÇUE, pas ce
        que l'analyseur en a gardé.

        ⚠️ On rend des paires, pas des chaînes reformatées : voir
        ``split_address_list`` (un nom accentué repassé par ``formataddr``
        revient encodé en RFC 2047).
        """
        if addresses is None or addresses is False or addresses == "":
            return []
        if isinstance(addresses, str):
            pairs = self._mobile_address_read_header(addresses)
        elif isinstance(addresses, (list, tuple)):
            pairs = self._mobile_address_read_list(addresses)
        else:
            raise UserError(_(
                "Recipients must be a list of email addresses (received: %s).") % _json_court(addresses))
        for _nom, bare, recu in pairs:
            # 🔴 Non vide ne suffit pas : `email_normalize` RÉPARE ce qu'il lit.
            # « lise exemple@client.ca » lui donne « exemple@client.ca », une
            # autre personne, et c'est cette adresse-là que l'envoi aurait
            # visée. On exige donc que la forme normale soit l'adresse reçue,
            # à la casse près — des DEUX côtés : `email_normalize` ne baisse
            # que les parties locales ASCII, et « ÉRIC@x.ca » lui revient tel
            # quel. `isprintable` écarte en plus les caractères de
            # contrôle, invisibles (espace sans chasse) et les demi-paires.
            # 🔴 Et l'adresse lue doit figurer TELLE QUELLE dans ce qui a été
            # reçu : `getaddresses` et `parseaddr` recollent les espaces, et
            # « jean@client.c a » devient « jean@client.ca » — valide, autre.
            normale = tools.email_normalize(bare) if bare else False
            if (not normale or normale.lower() != bare.lower()
                    or len(bare) > MAX_ADDRESS_CHARS
                    or not bare.isprintable() or bare not in recu):
                raise UserError(
                    _("\"%s\" is not a valid email address.")
                    % recu.strip()[:200])
        # Une adresse, une fois : la garde compte les adresses distinctes, et
        # c'est sur ces seules adresses que porte ensuite la résolution.
        vues, uniques = set(), []
        for nom, bare, _recu in pairs:
            if bare.lower() not in vues:
                vues.add(bare.lower())
                uniques.append((nom, bare))
        return uniques

    @api.model
    def _mobile_address_read_header(self, header):
        """Une chaîne lue comme un en-tête To: → ``[(nom, adresse, reçu)]``.

        Rien n'est validé ici : voir ``_mobile_address_pairs``.
        """
        # Bornée AVANT toute lecture : rien de légitime n'approche cette
        # taille, et le coût de la lecture croît avec elle.
        if len(header) > MAX_RECIPIENTS * MAX_ADDRESS_CHARS:
            raise UserError(_trop_de_destinataires(self.env))
        # Une virgule en tête ou en queue (« a@b.c, ») est une saisie
        # banale, pas une adresse vide : on l'ôte avant de lire.
        # 🔴 `str.strip` et non une expression régulière : `^[\s,]+|[\s,]+$`
        # revient en arrière à chaque position d'une longue suite
        # d'espaces qui n'est pas en queue, et le temps croît comme le
        # CARRÉ de sa longueur (11 s pour 40 000 espaces, mesuré).
        entete = header.strip(" \t\r\n,")
        try:
            lues = email.utils.getaddresses([entete]) if entete else []
        except RecursionError:
            # 🔴 Groupes et commentaires se lisent par récursion : « :::… »
            # ou « ((( … ))) » de mille caractères épuisent la pile, et
            # l'erreur, qui n'est pas un refus, ferait un 500.
            lues = [("", "")]
        # Le nombre d'entrées LUES, doublons compris : chacune coûte une
        # recherche de fiche, et « a@b, » répété 6 400 fois tient dans la
        # borne de longueur.
        if len(lues) > MAX_RECIPIENTS * 4:
            raise UserError(_trop_de_destinataires(self.env))
        return [((name or "").strip(), (bare or "").strip(), header)
                for name, bare in lues]

    @api.model
    def _mobile_address_read_list(self, addresses):
        """Une liste, un élément par adresse → ``[(nom, adresse, reçu)]``.

        Rien n'est validé ici : voir ``_mobile_address_pairs``.
        """
        if len(addresses) > MAX_RECIPIENTS * 4:
            raise UserError(_trop_de_destinataires(self.env))
        pairs = []
        for raw in addresses:
            if raw is None or raw is False:
                continue
            if not isinstance(raw, str):
                raise UserError(_(
                    "Each recipient must be an email address (received: %s).") % _json_court(raw))
            if len(raw) > MAX_ADDRESS_CHARS:
                raise UserError(_("Address too long: %s…") % raw[:80])
            if not raw.strip():
                continue
            try:
                name, bare = email.utils.parseaddr(raw)
            except RecursionError:
                name, bare = "", ""
            pairs.append(((name or "").strip(), (bare or "").strip(), raw))
        return pairs

    @api.model
    def _mobile_partners_from_addresses(self, addresses):
        """['a@b.c', …] (ou « a@b.c, … ») → partner ids, creating contacts for
        unknowns.

        Same lookup order as ``_build_reply_recipients``: exact email, then
        normalized, then create. Reused rather than re-derived so a manually
        typed recipient resolves to the same contact the Reply button would
        have picked. The addresses are read and checked by
        ``_mobile_address_pairs`` first.
        """
        Partner = self.env["res.partner"].sudo()
        ids = []
        for display_name, bare in self._mobile_address_pairs(addresses):
            # 🔴 `=ilike` est un LIKE : `_` et `%` y sont des jokers.
            # « lise_exemple@… » trouvait « lise.exemple@… », et « %@% » la
            # première fiche venue qui porte un courriel. Échappés.
            partner = Partner.search(
                [("email", "=ilike", tools.escape_psql(bare))], limit=1)
            if not partner:
                partner = Partner.search(
                    [("email_normalized", "=", bare.lower())], limit=1)
            if not partner:
                partner = Partner.create({"name": display_name or bare,
                                          "email": bare})
            if partner.id not in ids:
                ids.append(partner.id)
        return ids

    def _mobile_post(self, target_model, target_res_id, subject, body_html,
                     partner_ids, cc_partner_ids, attachment_ids=None,
                     bcc_partner_ids=None, identity=None,
                     scheduled_date=None, reponse_a=None):
        """Create and fire the mail composer headlessly.

        Same wizard the desktop uses, so Cc/Bcc plumbing (from the
        bf_email_management_cc_bcc bridge), outgoing server selection and
        chatter logging all behave identically — only the UI step is skipped.

        🔴 One deliberate difference: the email goes to the recipients the
        person TYPED (To, Cc and Bcc), and to no one else. The desktop composer
        also notifies the record's followers, portal included, but it shows
        them before sending; the phone does not, so a customer following a
        task received replies nobody on the phone knew were going to them
        (audit 2026-09-08, S-M6). See ``mail.thread._notify_get_recipients``.

        ``identity`` fixe le « De » comme le sélecteur du poste
        (``bf_identity_id`` : garde ``_bf_check_identity``, puis
        ``_prepare_mail_values`` pose l'adresse et le serveur sortant).

        ``scheduled_date`` programme au lieu d'envoyer : c'est le même
        ``action_schedule_message`` que le bouton du poste. Rend alors le
        ``mail.scheduled.message`` créé. 🔴 La portée des destinataires, le Cc
        et le Cci ne survivent au report QUE parce que
        ``mail.scheduled.message._post_message`` les relit : le noyau
        les jetait, et le cron postait aux abonnés sans copie conforme.
        """
        Composer = self.env["mail.compose.message"]
        values = {
            "model": target_model,
            "res_ids": repr([target_res_id]),
            "composition_mode": "comment",
            "subject": subject,
            "body": body_html,
            "partner_ids": [(6, 0, partner_ids)],
            "attachment_ids": [(6, 0, attachment_ids or [])],
        }
        # Cc et Cci : champs du pont bf_email_management_cc_bcc. Ils
        # voyagent AUSSI dans le contexte : le module OCA recalcule ses listes
        # dès que model / res_ids sont posés, et le pont ne le fait taire que
        # pour des valeurs reçues en contexte. 🔴 Sans le pont, une copie
        # demandée est refusée : la laisser tomber enverrait à moins de gens
        # que ce que le téléphone a montré.
        champs = Composer._bf_champs_destinataires()
        copies = {}
        for cle, ids in (("cc", cc_partner_ids), ("bcc", bcc_partner_ids)):
            ids = list(ids or [])
            if cle not in champs:
                if ids:
                    Composer._bf_refuser_copie_sans_pont(cle)
                continue
            values[champs[cle]] = [(6, 0, ids)]
            copies["default_" + champs[cle]] = [(6, 0, ids)]
        if identity:
            values["bf_identity_id"] = identity.id
        # ``reponse_a`` (un ``bf.email``) met la réponse dans son fil.
        if reponse_a:
            values["bf_reponse_a_id"] = reponse_a.id
        composer = Composer.with_context(
            mail_create_nosubscribe=True,
            force_email=True,
            # Scoped to THIS record: any other post the send may trigger on
            # the way keeps its ordinary recipients.
            bf_notify_explicit_only=(target_model, target_res_id),
            **copies,
        ).create(values)
        if not scheduled_date:
            composer._action_send_mail()
            return composer
        Scheduled = self.env["mail.scheduled.message"]
        self.env.flush_all()
        self.env.cr.execute(
            "SELECT COALESCE(MAX(id), 0) FROM mail_scheduled_message")
        before = self.env.cr.fetchone()[0]
        # La même garde que l'envoi immédiat : une identité qu'on n'a pas le
        # droit de porter ne doit pas davantage se figer dans un envoi qui
        # partira dans trois jours, loin de tout écran pour l'expliquer.
        composer._bf_check_identity()
        composer.action_schedule_message(scheduled_date=scheduled_date)
        scheduled = Scheduled.search([
            ("id", ">", before),
            ("model", "=", target_model),
            ("res_id", "=", target_res_id),
            ("create_uid", "=", self.env.uid),
        ], order="id desc", limit=1)
        # Les pièces jointes attendent sur le programmé, comme au poste, et non
        # sur la fiche : elles n'y apparaissent qu'à l'envoi, et pas du tout si
        # l'envoi est retenu puis jeté. `_process_attachments_for_post` les
        # rattache à la fiche au moment de poster.
        if scheduled and attachment_ids:
            self.env["ir.attachment"].sudo().browse(attachment_ids).exists().write({
                "res_model": "mail.scheduled.message",
                "res_id": scheduled.id,
            })
        return scheduled

    def _mobile_sent_result(self, posted, scheduled_date):
        """Ce que l'envoi rend en plus quand il a été programmé."""
        if not scheduled_date or not posted \
                or posted._name != "mail.scheduled.message":
            return {}
        return {
            "scheduled": True,
            "scheduled_id": posted.id,
            "scheduled_ms": self._ms(posted.scheduled_date) or 0,
        }

    @api.model
    def _mobile_guard_raw_count(self, *lists):
        """Compter AVANT de résoudre les adresses.

        Résoudre crée un ``res.partner`` par adresse inconnue : une charge
        utile de 5 000 adresses remplirait la base même si l'envoi était
        refusé ensuite.
        """
        # Les adresses LUES, et non les éléments reçus : une chaîne en porte
        # plusieurs, et compter ses caractères n'aurait aucun sens. La lecture
        # refuse aussi, ici et avant toute création, une entrée invalide.
        raw = set()
        for addresses in lists:
            raw |= {bare.lower()
                    for _nom, bare in self._mobile_address_pairs(addresses)}
        if len(raw) > MAX_RECIPIENTS:
            raise UserError(
                _("Too many recipients (maximum %d from the phone).")
                % MAX_RECIPIENTS)

    def mobile_reply(self, mode="reply", body="", to=None, cc=None,
                     device=None, attachment_ids=None, client_token=None,
                     body_is_html=False, bcc=None, subject=None,
                     identity_id=None, scheduled_ms=None):
        """Send a reply / reply-all / forward without opening the composer.

        Recipients default to what the desktop buttons would compute; ``to``
        and ``cc`` (lists of addresses) override them, which is what makes
        Forward usable at all — it has no default recipient by design.

        Quatre clés facultatives : ``bcc`` ajoute un Cci, ``subject`` remplace l'objet
        « Re: … », ``identity_id`` choisit le « De » et ``scheduled_ms``
        programme l'envoi. Sans ``identity_id``, la réponse part de la boîte
        qui a reçu, comme au poste — un téléphone plus ancien répondait
        toujours depuis l'adresse principale, même à un courriel reçu ailleurs.
        """
        self.ensure_one()
        if mode not in ("reply", "reply_all", "forward"):
            raise UserError(_("Unknown send mode: %s") % mode)
        if not (body or "").strip():
            raise UserError(_("The message is empty."))
        # Claimed before anything is sent: a replay of a send that already went
        # out must stop here, not produce a second copy for the correspondent.
        # ⚠️ AVANT l'heure programmée et l'adresse : un programmé rejoué après
        # son heure, dont la première requête était passée mais la réponse
        # perdue, doit se lire « doublon » et non « heure passée » — sinon le
        # téléphone le remet en brouillon, on le renvoie, et il part deux fois.
        # Un refus plus bas annule la réservation (voir `_authed`).
        if not self.env["bf.email.mobile.send"]._claim(client_token):
            return {"ok": True, "duplicate": True, "email_id": self.id,
                    "thread_key": self._mobile_thread_key()}
        identity = (self._mobile_identity(identity_id) if identity_id
                    else self._compose_identity())
        scheduled_date = self._mobile_schedule_date(scheduled_ms)
        if device:
            device._check_send_quota()

        self._mobile_guard_raw_count(to, cc, bcc)
        if to:
            to_ids = self._mobile_partners_from_addresses(to)
            cc_ids = self._mobile_partners_from_addresses(cc)
        elif mode == "forward":
            raise UserError(_("A forward requires at least one recipient."))
        elif mode == "reply_all":
            to_ids, cc_ids = self._build_reply_all_recipients()
            # Sans le pont du Cc, comme au poste et dans
            # `/reply/prepare` : la copie conforme calculée passe dans le « À ».
            if cc_ids and "cc" not in self.env[
                    "mail.compose.message"]._bf_champs_destinataires():
                to_ids = to_ids + [p for p in cc_ids if p not in to_ids]
                cc_ids = []
        else:
            to_ids, cc_ids = self._build_reply_recipients(), []
        bcc_ids = [pid for pid in self._mobile_partners_from_addresses(bcc)
                   if pid not in to_ids and pid not in cc_ids]
        if not to_ids:
            raise UserError(_("No recipient resolved."))
        self._guard_recipient_count(to_ids, cc_ids + bcc_ids)

        prefix = "Fwd:" if mode == "forward" else "Re:"
        subject = ((subject or "").strip()
                   or dedup_subject_prefix(self.subject, force=prefix))
        # L'identité choisie, et pas celle de la boîte qui a reçu : en mode
        # « brouillon », la citation ouvre sur le bloc signature, et son
        # marqueur empêche le rendu d'en poser une autre.
        quote = (self._build_forward_body(identity=identity) if mode == "forward"
                 else self._build_reply_quote_body(identity=identity))
        full_body = self._mobile_compose_body(body, body_is_html) + quote

        target_model, target_res_id = self._composer_target()
        attachments = list(self._mobile_claim_uploads(
            device, attachment_ids, target_model, target_res_id)) if device else []
        if mode == "forward" and not self.mail_message_id and self.raw_rfc822:
            attachments += self._extract_orphan_attachments()
        posted = self._mobile_post(
            target_model, target_res_id, subject, full_body, to_ids, cc_ids,
            attachments, bcc_partner_ids=bcc_ids, identity=identity,
            scheduled_date=scheduled_date,
            reponse_a=self if mode != "forward" else None)

        # Same status transition the desktop composer applies, and for the
        # same reason: only a genuine answer to an inbound message counts.
        # ⚠️ Pas pour un envoi programmé : rien n'est encore parti, et la
        # ligne marquée « répondu » sortirait du suivi des courriels en
        # attente de réponse trois jours avant que la réponse existe.
        if not scheduled_date and mode != "forward" and self.direction == "in" \
                and self.status in ("new", "read"):
            self.write({"status": "replied"})
        return dict({"ok": True, "email_id": self.id,
                     "thread_key": self._mobile_thread_key()},
                    **self._mobile_sent_result(posted, scheduled_date))

    @api.model
    def mobile_compose(self, to, subject, body, cc=None, res_model=None,
                       res_id=None, device=None, attachment_ids=None,
                       client_token=None, body_is_html=False, bcc=None,
                       identity_id=None, scheduled_ms=None):
        """Send a brand-new email.

        With no source record, the message lands on the first recipient's
        contact card. That is not the fallback ``_composer_target`` retired —
        it dropped orphan threads on the *sender's own* card, where they told
        nobody anything. A message filed on the person it was sent to is where
        Odoo would have put it anyway.

        Trois clés facultatives : ``bcc``, ``identity_id`` (à défaut, l'identité par défaut de
        la personne, comme « Nouveau courriel » au poste) et ``scheduled_ms``.
        """
        if not (body or "").strip():
            raise UserError(_("The message is empty."))
        Identity = self.env["bf.email.identity"]
        if not self.env["bf.email.mobile.send"]._claim(client_token):
            return {"ok": True, "duplicate": True}
        identity = (self._mobile_identity(identity_id) if identity_id
                    else Identity._default_for(self.env.user))
        scheduled_date = self._mobile_schedule_date(scheduled_ms)
        if device:
            device._check_send_quota()
        # Counted BEFORE resolving: resolving creates a res.partner per unknown
        # address, so a 5 000-address payload would litter the database even if
        # the send were refused afterwards.
        self._mobile_guard_raw_count(to, cc, bcc)
        to_ids = self._mobile_partners_from_addresses(to)
        cc_ids = self._mobile_partners_from_addresses(cc)
        bcc_ids = [pid for pid in self._mobile_partners_from_addresses(bcc)
                   if pid not in to_ids and pid not in cc_ids]
        if not to_ids:
            raise UserError(_("No recipient resolved."))
        self._guard_recipient_count(to_ids, cc_ids + bcc_ids)

        if res_model and res_id:
            if res_model not in ROUTABLE_MODELS:
                raise UserError(_("Model not allowed: %s") % res_model)
            target = self.env[res_model].browse(int(res_id)).exists()
            if not target:
                raise UserError(_("Target record not found."))
            # BOTH checks, like bf_email_reroute and bf_email_guess_route: the
            # record rule alone says nothing about model-level rights, and the
            # posting path runs through sudo.
            self.env[res_model].check_access_rights("read")
            target.check_access_rule("read")
            target_model, target_res_id = res_model, int(res_id)
        else:
            target_model, target_res_id = self._compose_home(to_ids[0])

        attachments = self._mobile_claim_uploads(
            device, attachment_ids, target_model, target_res_id) if device else []
        posted = self._mobile_post(
            target_model, target_res_id, subject or _("(no subject)"),
            self._mobile_compose_body(body, body_is_html), to_ids, cc_ids,
            attachments, bcc_partner_ids=bcc_ids, identity=identity,
            scheduled_date=scheduled_date)
        return dict({"ok": True},
                    **self._mobile_sent_result(posted, scheduled_date))

    @api.model
    def _compose_home(self, recipient_partner_id):
        """Where a brand-new message lives when no record was named.

        The contact card is the right home — it is where Odoo files
        correspondence — but posting there needs **write** on ``res.partner``,
        which a plain internal user does not have. Defaulting to it therefore
        made "compose" work for partner managers and fail with a bare
        AccessError for everybody else; every bench probe ran as admin, so it
        never showed.

        So: the contact card when the user may post there, otherwise a
        ``bf.email`` row of their own. That row is owner-scoped, always
        writable by its owner, and is already the module's home for a
        conversation with nowhere else to go (see ``_composer_target``, which
        made the same choice for orphan replies). It also puts the message in
        the app's "Envoyés" filter straight away.
        """
        Partner = self.env["res.partner"]
        if Partner.check_access_rights("write", raise_exception=False):
            partner = Partner.browse(recipient_partner_id)
            try:
                partner.check_access_rule("write")
                return "res.partner", recipient_partner_id
            except AccessError:
                pass
        recipient = Partner.sudo().browse(recipient_partner_id)
        row = self.sudo().create({
            "subject": _("(new message)"),
            "email_from": self.env.user.email or self.env.user.login,
            "email_to": recipient.email or "",
            "direction": "out",
            "status": "replied",
            "source": "chatter",
            "user_id": self.env.uid,
            "partner_id": recipient_partner_id,
            "date": fields.Datetime.now(),
            "is_handled": True,
        })
        return "bf.email", row.id

    # ------------------------------------------------------------------
    # Odoo-side actions
    # ------------------------------------------------------------------
    @api.model
    def mobile_search_contacts(self, term, limit=20, include_groups=False):
        """Address-book lookup for the To/Cc fields.

        Separate from ``mobile_search_records`` because that one answers "which
        record do I file this against" and returns display names; a composer
        needs the address itself. Only contacts that HAVE an email are
        returned — offering a name you cannot send to is worse than offering
        nothing.

        Matches name or address, so both "Acme" and "compta@" find the same
        person. Access rules apply through the ORM: the search sees exactly
        what this user could see in Contacts.
        """
        term = (term or "").strip()
        if len(term) < 2:
            return {"contacts": []}
        # `name` and `email`, not `display_name`: the latter is computed and
        # unstored in Odoo 18, so it can be matched but never ordered by —
        # sorting on it raises inside _order_to_sql.
        partners = self.env["res.partner"].search(
            [
                ("email", "!=", False),
                # La fiche d'un groupe de destinataires n'a pas d'adresse et
                # tombe donc d'elle-même ; la condition est explicite pour que
                # personne ne la retire en croyant élargir la recherche.
                ("bf_recipient_group_id", "=", False),
                "|", ("name", "ilike", term), ("email", "ilike", term),
            ],
            limit=min(int(limit or 20), 30),
            order="name",
        )
        contacts = [{
            "id": partner.id,
            "name": partner.display_name or "",
            # La forme normale : certaines fiches portent « "Nom" <adresse> »
            # dans `email`, et l'app l'envelopperait encore dans « "Nom" <…> ».
            "email": partner.email_normalized or partner.email or "",
            # A company's people are worth telling apart from the company.
            "company": partner.parent_id.display_name or "",
        } for partner in partners]
        if include_groups:
            contacts = self._mobile_recipient_groups(term) + contacts
        return {"contacts": contacts}

    @api.model
    def _mobile_recipient_groups(self, term):
        """Les groupes de destinataires, sous forme de contacts dépliables.

        ⚠️ Derrière ``include_groups`` et pas dans la réponse par défaut : le
        client 2.37 attend une adresse par entrée et afficherait un contact
        vide. L'application les demandera quand elle saura les déplier
, appli 2.38).

        Un groupe trop gros n'est pas rendu tronqué, il n'est pas rendu du
        tout : une liste amputée en silence est pire qu'une liste absente.
        """
        Group = self.env["bf.recipient.group"]
        if not Group._groups_enabled():
            return []
        groups = Group.search(
            [("name", "ilike", term)], limit=10, order="name")
        out = []
        for group in groups:
            try:
                members = group._resolve_partners()
            except (UserError, ValidationError):
                continue
            if not members:
                continue
            out.append({
                "id": group.proxy_ids[:1].id or 0,
                "name": group.name,
                "email": "",
                "company": "",
                "is_group": True,
                "field": group.recipient_field,
                "members": [{
                    "id": partner.id,
                    "name": partner.display_name or "",
                    "email": partner.email_normalized or partner.email or "",
                } for partner in members],
            })
        return out

    @api.model
    def _mobile_route_allowed(self, res_model):
        """Peut-on classer dans ce modèle ?

        Les huit modèles d'avant (`ROUTABLE_MODELS`, que Symbifox
        Mobile offre depuis toujours) TOUJOURS, plus toute fiche à chatter
        que `bf_chatter_target` accepte. `bf_chatter_target.models` restreint
        donc les modèles AJOUTÉS, jamais les huit : une liste restreinte ne doit
        pas retirer à Mobile ce qu'il propose déjà. ⚠️ Élargir les MODÈLES n'élargit pas les DROITS :
        `mobile_route` exige encore l'écriture sur le modèle et sur la fiche,
        parce que `_import_into_chatter` poste en droits élevés.
        """
        if res_model in ROUTABLE_MODELS:
            return True
        if "bf.chatter.target" not in self.env or res_model not in self.env:
            return False
        return res_model in self.env["bf.chatter.target"]._thread_models()

    @api.model
    def mobile_search_records(self, model, term, limit=20):
        """Records the app can offer as a routing target."""
        if model not in ROUTABLE_MODELS:
            raise UserError(_("Model not allowed: %s") % model)
        if model not in self.env:
            raise UserError(_("Model not present on this instance: %s") % model)
        term = (term or "").strip()
        if len(term) < 2:
            return {"records": []}
        records = self.env[model].search([("display_name", "ilike", term)],
                                         limit=min(int(limit or 20), 50))
        return {"records": [{"id": r.id, "name": r.display_name} for r in records]}

    def mobile_route(self, res_model, res_id):
        """Import this email into a record's chatter (the /reroute verb)."""
        self.ensure_one()
        if not self._mobile_route_allowed(res_model):
            raise UserError(_("Model not allowed: %s") % res_model)
        target = self.env[res_model].browse(int(res_id)).exists()
        if not target:
            raise UserError(_("Target record not found."))
        # _import_into_chatter posts with elevated rights, so the caller's own
        # rights have to be asserted explicitly — and at BOTH levels, the way
        # the reroute wizards do it. check_access_rule covers the record;
        # check_access_rights covers the model, which a record rule never does.
        self.env[res_model].check_access_rights("write")
        target.check_access_rule("write")
        # 🔴 En NOTE, pas en Discussion (S-M6). Classer un courriel reçu dans un
        # dossier le range, il ne l'envoie à personne. En « Discussion », les
        # abonnés du dossier, portail compris, recevaient une copie du courriel
        # d'un tiers, et rien sur le téléphone ne le laissait voir.
        # ⚠️ Écart assumé avec le poste : l'assistant « Lier à un dossier » y
        # importe toujours en Discussion (voir le rapport de).
        self._import_into_chatter(target, subtype_xmlid="mail.mt_note")
        return {
            "ok": True,
            "record": {"model": res_model, "id": target.id,
                       "name": target.display_name},
        }

    def mobile_spawn(self, kind):
        """Create a task / ticket / lead / bill … from this email.

        Delegates to the existing ``action_create_*`` methods, which return an
        ``ir.actions`` dict pointing at the record they just made; the phone
        only needs the reference, so the action is unwrapped here.
        """
        self.ensure_one()
        if kind not in SPAWN_KINDS:
            raise UserError(_("Unknown creation type: %s") % kind)
        model, method = SPAWN_KINDS[kind]
        if model not in self.env:
            raise UserError(_("Application not installed on this instance: %s") % model)
        action = getattr(self, method)()
        res_id = (action or {}).get("res_id")
        if not res_id:
            # The desktop verbs open a pre-filled *form* for some kinds rather
            # than committing a record. Say so instead of reporting a success
            # the user will not find anywhere.
            raise UserError(
                _("This creation must be completed in Odoo — the action "
                  "opens a pre-filled form instead of saving."))
        record = self.env[action["res_model"]].browse(res_id)
        return {
            "ok": True,
            "record": {"model": action["res_model"], "id": res_id,
                       "name": record.display_name},
        }

    # ------------------------------------------------------------------
    # Brouillons du poste, vus du téléphone
    # ------------------------------------------------------------------
    # Deux piles de brouillons existaient sans se connaître : un fichier local
    # sur l'appareil (`MailDrafts.kt`), et ce que le bouton « Enregistrer comme
    # brouillon » pose au poste depuis le 2026-08-31, c'est-à-dire un
    # `mail.scheduled.message` marqué `bf_is_draft`. Ces méthodes exposent la
    # SECONDE au téléphone. Rien ne fusionne les deux : un brouillon appartient
    # au bord où il a été écrit, et l'app les affiche l'une sous l'autre dans
    # la même section « Brouillons ».
    #
    # ⚠️ Les envois DIFFÉRÉS (`bf_is_draft = False`) restent au poste. Ils
    # partent d'eux-mêmes à leur date ; les mêler à des brouillons sur un écran
    # où « Envoyer » est à un pouce invite à en expédier un avant l'heure. Les
    # notes internes (`is_note`) sont écartées pour une autre raison : elles ne
    # sortent jamais par courriel, elles n'ont rien à faire dans une
    # application de courriel.

    @api.model
    def _mobile_draft_domain(self):
        """Les brouillons que CE téléphone a le droit de voir.

        ``mail.scheduled.message._search`` borne déjà au périmètre des fiches
        sur lesquelles l'usager peut poster. Ce domaine ajoute les trois
        choses que ça ne dit pas : que le brouillon est le mien, que c'en est
        un, et que ce n'est pas une note interne.
        """
        return [
            ("author_id", "=", self.env.user.partner_id.id),
            ("bf_is_draft", "=", True),
            ("is_note", "=", False),
        ]

    @api.model
    def _mobile_draft_browse(self, draft_id):
        """Un de mes brouillons, ou une erreur.

        Relu par ``search`` et non par ``browse`` : c'est ``_search`` qui porte
        le contrôle d'accès du modèle, un ``browse`` direct le contourne. Même
        garde que ``inbox_get_draft_body`` au poste.
        """
        draft = self.env["mail.scheduled.message"].search(
            [("id", "=", int(draft_id))] + self._mobile_draft_domain())
        if not draft:
            raise UserError(_("Draft not found (#%s).") % draft_id)
        return draft

    @api.model
    def _mobile_draft_version(self, draft):
        """L'empreinte qu'on rend, et qu'on redemande avant d'écrire.

        ``write_date`` plutôt qu'un compteur maison : il bouge à chaque
        écriture, quelle qu'en soit l'origine, y compris celles du poste que
        le téléphone ne verra jamais passer, et il n'exige aucune colonne
        neuve — donc aucun schéma en retard sur le code au déploiement.

        ⚠️ Avec les microsecondes, et pas ``fields.Datetime.to_string`` qui
        tronque à la seconde. Postgres date l'écriture du début de la
        TRANSACTION : deux requêtes rapprochées portent des horodatages
        distincts d'une fraction de seconde, et un jeton arrondi les
        confondrait — le téléphone écraserait alors une modification du poste
        en croyant être à jour.
        """
        if not draft.write_date:
            return ""
        return draft.write_date.isoformat(sep=" ")

    @api.model
    def _mobile_draft_params(self, draft):
        """Le sac ``notification_parameters``, lisible ou vide."""
        if not draft.notification_parameters:
            return {}
        try:
            parsed = json.loads(draft.notification_parameters)
        except (ValueError, TypeError):
            return {}
        return parsed if isinstance(parsed, dict) else {}

    @api.model
    def _mobile_draft_addresses(self, partners):
        """Les adresses d'un jeu de partenaires, sans les muets.

        Un partenaire sans courriel ne peut rien recevoir par courriel ; le
        laisser passer mettrait une pastille vide dans le composeur. Il reste
        dans ``partner_ids`` tant que le téléphone n'envoie pas de nouvelle
        liste — voir ``mobile_draft_save``, qui ne réécrit que ce qu'on lui
        donne.
        """
        # La forme normale, comme les contacts : voir `mobile_search_contacts`.
        return [p.email_normalized or p.email for p in partners if p.email]

    @api.model
    def _mobile_draft_dict(self, draft, full=False):
        """Un brouillon du poste, tel que l'app l'attend.

        ``version`` voyage dans les deux sens : rendu ici, renvoyé à
        l'écriture, comparé avant d'écrire. ``cc`` est rendu **en lecture
        seule** : ``mail.scheduled.message`` n'a pas de champ de copie
        conforme, la sienne dort dans ``notification_parameters`` et le
        téléphone ne doit pas pouvoir l'effacer en sauvegardant une liste de
        destinataires.
        """
        params = self._mobile_draft_params(draft)
        cc_partners = self.env["res.partner"].browse(
            [int(i) for i in params.get("recipient_cc_ids") or []]).exists()
        body_text = tools.html2plaintext(draft.body or "") if draft.body else ""
        data = {
            "id": draft.id,
            "subject": draft.subject or "",
            "to": self._mobile_draft_addresses(draft.partner_ids),
            "to_display": ", ".join(
                p.display_name for p in draft.partner_ids) or "",
            "cc_display": ", ".join(
                p.display_name for p in cc_partners) or "",
            "preview": " ".join(body_text.split())[:PREVIEW_CHARS],
            "record": {
                "model": draft.model or "",
                "id": draft.res_id or 0,
                "name": draft.record_name or "",
            # La coquille `bf.email` d'un message neuf n'est pas un dossier :
            # son nom (« → adresse — (nouveau message) ») n'apprend rien.
            } if draft.model and draft.res_id and draft.model != "bf.email" else False,
            # ⚠️ `_ms` et non `.timestamp()` : une date Odoo est naïve et en
            # UTC, et `.timestamp()` d'une naïve l'interprète dans le fuseau
            # du SERVEUR. Le brouillon se serait affiché « il y a 4 heures »
            # au moment même où on le quittait.
            "saved_ms": self._ms(draft.write_date) or 0,
            "version": self._mobile_draft_version(draft),
            # Le fil cité attendu, en lecture ET en bascule. Sans lui, un
            # brouillon marqué dont une retouche effacerait la citation n'avait
            # AUCUNE issue depuis le téléphone : la sauvegarde était refusée, et la
            # case qui débloque n'existait qu'au formulaire du poste.
            "citation_attendue": draft.bf_citation_attendue,
            "attachments": [
                {"id": a.id, "name": a.name or _("(unnamed)"),
                 "size": a.file_size or 0, "mimetype": a.mimetype or ""}
                for a in draft.attachment_ids
            ],
        }
        if full:
            # Les DEUX corps, et ce n'est pas du gaspillage. Le composeur du
            # téléphone édite du texte ; le brouillon, lui, est du HTML écrit
            # au poste. Renvoyer le HTML tel quel permet à l'app de le
            # réenvoyer INTACT quand la personne n'a touché qu'à l'objet ou
            # aux destinataires : un aller-retour texte perdrait la mise en
            # forme de quelqu'un qui n'a rien demandé.
            data["body_html"] = draft.body or ""
            data["body_text"] = body_text
        return data

    @api.model
    def mobile_drafts(self, offset=0, limit=25, search=None):
        """Une page de mes brouillons du poste, du plus récent au plus ancien.

        Pas le tri en deux temps d'``inbox_get_drafts`` : celui-là devait
        ranger ensemble des brouillons et des envois différés, qui ne se
        classent pas sur la même clé. Ici il n'y a qu'une nature.
        """
        offset = max(0, int(offset or 0))
        limit = max(1, min(int(limit or 25), MAX_PAGE))
        domain = self._mobile_draft_domain()
        term = (search or "").strip()
        if term:
            domain += ["|", ("subject", "ilike", term),
                       ("record_name", "ilike", term)]
        Scheduled = self.env["mail.scheduled.message"]
        # Une ligne de plus que demandé : c'est ce qui dit « il y en a
        # d'autres » sans payer un COUNT sur la table entière.
        drafts = Scheduled.search(
            domain, offset=offset, limit=limit + 1,
            order="write_date desc, id desc")
        return {
            "drafts": [self._mobile_draft_dict(d) for d in drafts[:limit]],
            "has_more": len(drafts) > limit,
        }

    @api.model
    def mobile_draft(self, draft_id):
        """Un brouillon au complet, corps et pièces jointes."""
        return self._mobile_draft_dict(
            self._mobile_draft_browse(draft_id), full=True)

    @api.model
    def _mobile_draft_conflict(self, draft, base_version):
        """Le poste a-t-il bougé depuis que le téléphone a lu ce brouillon ?

        Rend le dictionnaire de refus, ou ``None``. On ne fusionne pas : deux
        versions d'un même texte ne se recollent pas toutes seules, et deviner
        laquelle garder ferait disparaître du travail sans un mot. Le refus
        rapporte la version du serveur pour que la personne tranche en voyant
        les deux.

        ``base_version`` absent veut dire « je n'ai rien lu, écris » : c'est ce
        que fait un client écrit avant cette garde, et c'est aussi le seul
        moyen de forcer après un conflit.
        """
        if not base_version:
            return None
        if str(base_version) == self._mobile_draft_version(draft):
            return None
        return {
            "ok": False,
            "conflict": True,
            "draft": self._mobile_draft_dict(draft, full=True),
        }

    @api.model
    def mobile_draft_save(self, draft_id, device=None, base_version=None,
                          subject=None, body=None, body_is_html=False,
                          to=None, attachment_ids=None, citation_attendue=None):
        """Réécrire un brouillon du poste depuis le téléphone.

        **Écriture partielle, et c'est délibéré.** Chaque champ absent de la
        charge utile n'est pas touché. Un client qui ne modifie que l'objet
        n'envoie que l'objet, et les destinataires, le corps HTML et les
        pièces jointes restent exactement ce que le poste avait posé. C'est ce
        qui permet au téléphone d'éditer un brouillon riche sans avoir à
        savoir le reconstruire.

        ``notification_parameters`` n'est JAMAIS réécrit : c'est là que dorment
        la copie conforme et l'identité d'envoi choisies au poste, et le
        téléphone n'a pas de quoi les reconstituer.
        """
        draft = self._mobile_draft_browse(draft_id)
        conflict = self._mobile_draft_conflict(draft, base_version)
        if conflict:
            return conflict

        # 🔴 `attendue` se calcule AVANT `vals`, et la garde plus bas la lit telle
        # quelle. C'est tout l'objet du lot : elle doit juger sur la valeur NOUVELLE,
        # sinon décocher la case et réécrire le corps dans le même appel — le geste
        # d'un téléphone qui décoche puis sauvegarde — serait encore refusé, et
        # décocher ne débloquerait RIEN.
        # ⚠️ Pas `vals.get(...)` quinze lignes plus bas : ça marchait, mais la
        # justesse tenait alors à l'ORDRE de deux clauses, qu'un rangement casse en
        # silence. Ici l'ordre est indifférent.
        # `None` veut dire « je n'y touche pas », comme pour tous les autres champs
        # de cette écriture partielle. La coercition, elle, est faite au bord par
        # `_flag` : ce modèle attend un vrai booléen, comme toute écriture ORM.
        attendue = (draft.bf_citation_attendue if citation_attendue is None
                    else bool(citation_attendue))
        vals = {}
        if citation_attendue is not None:
            vals["bf_citation_attendue"] = attendue
            if draft.bf_citation_attendue and not attendue:
                # 🔴 La seule transition qui LÈVE la porte laisse une trace. Elle
                # existe parce que quinze jours de réponses sont parties sans fil
                # cité ; la lever est maintenant un geste à distance, sur un
                # brouillon que l'intégration qui rédige a pu marquer sur un dossier CLIENT,
                # et par une inférence de sujet qui peut se tromper. Sans ceci, rien
                # ne dirait après coup laquelle a été levée.
                _logger.info(
                    "Fil cité attendu LEVÉ depuis le téléphone par %s sur le "
                    "brouillon %s (%s %s)", self.env.user.login, draft.id,
                    draft.model or "-", draft.res_id or 0)
        if subject is not None:
            vals["subject"] = (subject or "").strip()
        if body is not None:
            # Vide le corps plutôt que de refuser : un brouillon n'a pas à
            # être valide, c'est justement ce qui le distingue d'un envoi.
            vals["body"] = (self._mobile_compose_body(body, body_is_html)
                            if (body or "").strip() else "")
            # 🔴 Sauf si cela EFFACE un fil cité attendu. En texte
            # brut, `_mobile_compose_body` remplace tout le corps par des `<p>`
            # échappés : la citation disparaîtrait, l'envoi serait refusé
            # ensuite, et la case qui débloque n'existe pas au téléphone. Le
            # refus porte ici, où rien n'est encore perdu.
            # ⚠️ `attendue`, calculé plus haut, et non `draft.bf_citation_attendue` :
            # la bascule n'est pas encore écrite, et c'est elle qui décide.
            if (attendue
                    and draft._bf_lire_le_fil_cite(draft.body or "")[0]
                    and not draft._bf_lire_le_fil_cite(vals["body"])[0]):
                raise UserError(_(
                    "This draft replies to a received email and carries "
                    "the quoted message. Editing it would erase the "
                    "quote, and sending would then be refused. Untick "
                    "\"Quoted thread expected\" if the quote does not "
                    "belong there, then try again; otherwise, edit it on "
                    "the desktop."))
        if to is not None:
            # Même lecture que l'envoi : une chaîne est un en-tête To:, pas une
            # suite de caractères, et une adresse invalide refuse la sauvegarde.
            self._mobile_guard_raw_count(to)
            vals["partner_ids"] = [
                (6, 0, self._mobile_partners_from_addresses(to))]
        if attachment_ids is not None:
            vals["attachment_ids"] = [
                (6, 0, self._mobile_draft_attachments(
                    draft, device, attachment_ids))]
        if vals:
            draft.write(vals)
        return {"ok": True, "draft": self._mobile_draft_dict(draft, full=True)}

    @api.model
    def _mobile_draft_attachments(self, draft, device, attachment_ids):
        """Les pièces jointes que le brouillon doit porter après l'écriture.

        Deux natures dans la même liste, et elles ne se valident pas pareil :
        celles qui sont DÉJÀ sur le brouillon (gardées telles quelles) et
        celles que le téléphone vient de téléverser, qui doivent passer par
        ``_mobile_claim_uploads`` — sans quoi la route serait un export de
        n'importe quel document de la base par son identifiant.

        🔴 Les nouvelles sont réparentées sur le brouillon lui-même, pas
        laissées sous le marqueur de l'appareil. ``_gc_uploads`` balaie ce
        marqueur après vingt-quatre heures : une pièce restée dessous
        disparaîtrait sous un brouillon qui continue d'afficher son nom, et
        l'envoi échouerait le lendemain sur « Pièce jointe inconnue ».
        """
        existing = set(draft.attachment_ids.ids)
        kept, fresh = [], []
        for raw in attachment_ids or []:
            value = int(raw)
            (kept if value in existing else fresh).append(value)
        if not fresh:
            return kept
        if not device:
            raise UserError(_("Unknown or already sent attachment."))
        return kept + self._mobile_claim_uploads(
            device, fresh, "mail.scheduled.message", draft.id)

    @api.model
    def mobile_draft_send(self, draft_id, base_version=None):
        """Envoyer maintenant, depuis le téléphone.

        ``post_message`` est la méthode du noyau : elle vérifie que l'auteur a
        toujours le droit de poster sur la fiche, poste avec les pièces
        jointes, puis SUPPRIME le brouillon. Rien n'est réimplémenté ici, et
        c'est voulu — un second chemin d'envoi finirait par diverger du
        premier.

        ⚠️ La coquille ``bf.email`` d'un courriel neuf reste hors boîte après
        cet envoi, là où le poste l'y ramène en refermant le composeur
        (``inbox_close_compose``). Le message, lui, est bel et bien posté et
        parti ; il revient par la projection du dossier Sent comme n'importe
        quel envoi.
        """
        draft = self._mobile_draft_browse(draft_id)
        conflict = self._mobile_draft_conflict(draft, base_version)
        if conflict:
            return conflict
        if not draft.partner_ids:
            raise UserError(_("This draft has no recipient."))
        if not (draft.body or "").strip():
            raise UserError(_("The message is empty."))
        # 🔴 Même règle qu'une réponse ou un courriel neuf écrits au téléphone
        # (S-M6) : le brouillon part aux destinataires qu'il porte, pas aux
        # abonnés de la fiche. Sans ce contexte, le client portail qui suit
        # une tâche recevait le brouillon destiné à un fournisseur. Le
        # ``_post_message`` du noyau poste dans l'environnement du brouillon :
        # le contexte lui parvient.
        draft.with_context(
            bf_notify_explicit_only=(draft.model, draft.res_id)).post_message()
        return {"ok": True}

    @api.model
    def mobile_draft_delete(self, draft_id):
        """Jeter un brouillon du poste depuis le téléphone."""
        self._mobile_draft_browse(draft_id).unlink()
        return {"ok": True}

    # ------------------------------------------------------------------
    # Envois programmés
    # ------------------------------------------------------------------
    # La pile que le téléphone crée désormais lui-même. Montrée à part des
    # brouillons, et c'est la raison pour laquelle `_mobile_draft_domain`
    # l'écartait : un envoi programmé part de lui-même à sa date. Le seul geste
    # offert est de le RETENIR, qui le remet en brouillon du poste : l'effacer
    # d'un doigt ferait disparaître un texte écrit, et l'envoyer « maintenant »
    # devancerait une heure que quelqu'un a choisie.
    @api.model
    def _mobile_scheduled_domain(self):
        return [
            ("author_id", "=", self.env.user.partner_id.id),
            ("bf_is_draft", "=", False),
            ("is_note", "=", False),
        ]

    @api.model
    def _mobile_scheduled_dict(self, message):
        params = self._mobile_draft_params(message)
        cc_partners = self.env["res.partner"].browse(
            [int(i) for i in params.get("recipient_cc_ids") or []]).exists()
        body_text = tools.html2plaintext(message.body or "") if message.body else ""
        return {
            "id": message.id,
            "subject": message.subject or "",
            "to_display": ", ".join(
                p.display_name for p in message.partner_ids) or "",
            "cc_display": ", ".join(p.display_name for p in cc_partners) or "",
            "preview": " ".join(body_text.split())[:PREVIEW_CHARS],
            "scheduled_ms": self._ms(message.scheduled_date) or 0,
            "record": {
                "model": message.model or "",
                "id": message.res_id or 0,
                "name": message.record_name or "",
            } if message.model and message.res_id and message.model != "bf.email" else False,
        }

    @api.model
    def mobile_scheduled(self, offset=0, limit=25):
        """Mes envois programmés, du plus proche au plus lointain."""
        offset = max(0, int(offset or 0))
        limit = max(1, min(int(limit or 25), MAX_PAGE))
        rows = self.env["mail.scheduled.message"].search(
            self._mobile_scheduled_domain(), offset=offset, limit=limit + 1,
            order="scheduled_date asc, id asc")
        return {
            "scheduled": [self._mobile_scheduled_dict(m) for m in rows[:limit]],
            "has_more": len(rows) > limit,
        }

    @api.model
    def mobile_unschedule(self, scheduled_id):
        """Retenir un envoi programmé : il redevient un brouillon du poste.

        Relu par ``search`` sur le domaine de la personne, comme un brouillon :
        l'identifiant vient de l'appareil. Rien n'est effacé — le texte, les
        destinataires, la copie conforme et l'adresse d'envoi restent sur la
        ligne, qui réapparaît sous « Commencés au poste ».
        """
        try:
            wanted = int(scheduled_id)
        except (TypeError, ValueError):
            wanted = 0
        message = self.env["mail.scheduled.message"].search(
            [("id", "=", wanted)] + self._mobile_scheduled_domain())
        if not message:
            raise UserError(_("Scheduled send not found, or already sent."))
        message.write({
            "bf_is_draft": True,
            "scheduled_date": fields.Datetime.now() + timedelta(
                days=365 * DRAFT_SENTINEL_YEARS),
        })
        return {"ok": True, "draft_id": message.id}
