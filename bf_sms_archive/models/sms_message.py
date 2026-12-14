import base64
import binascii
import hashlib
import logging
import re
import threading
import time
import unicodedata
import uuid
from datetime import datetime, timezone

import markupsafe

from odoo import SUPERUSER_ID, _, api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.modules.registry import Registry
from odoo.tools.sql import create_index

from .push_transport import SUIVI_CTX, Suivi
from .sms_societe import refuser_la_societe

_logger = logging.getLogger(__name__)

# Ce que le message dit, et d'où il vient. Seul le superutilisateur
# (ingestion, envoi, accusés de livraison) les écrit.
_CONTENU_FIGE = frozenset({
    "body", "direction", "date_sent", "date_sent_ms", "message_hash", "owner_id",
    "line_id", "sent_by_id", "voipms_id", "is_mms", "import_batch_id",
    "delivery_state", "error", "mms_part_ids",
})


def _ms_to_naive_utc(date_ms):
    """Convert millisecond epoch (int/str) to naive UTC datetime (Odoo convention)."""
    ms = int(date_ms)
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).replace(tzinfo=None)

# SMS Backup & Restore type mapping
_SMS_TYPE_MAP = {
    "1": "in",     # Received
    "2": "out",    # Sent
    "3": "draft",  # Draft
}

_DIRECTION_LABELS = {
    "in": "←",
    "out": "→",
    "draft": "~",
}

# Couleurs de la note postée au chatter d'une tâche (cf. _render_task_post_body) ; les
# libellés viennent de la sélection `direction`, traduits dans la langue de la note.
_POST_DIRECTION_COLORS = {"in": "#0a7d3a", "out": "#0f4960", "draft": "#999"}


#: Verrou consultatif Postgres du SUIVI des abonnements : un seul
#: fil écrit ce suivi à la fois pour une base, tous processus confondus. Il ne
#: couvre aucun envoi réseau, seulement une transaction de quelques écritures.
_PUSH_LOCK = "bf_sms_archive.push"
#: Attente du verrou au plus, en secondes. Il ne se tient que le temps
#: d'écrire le suivi d'un message (quelques millisecondes pour des
#: dizaines d'abonnements) : 30 s, c'est des milliers de tours d'avance. Au-delà, le suivi
#: de ce message n'est pas écrit (les avis, eux, sont partis), et le dit.
_PUSH_LOCK_TIMEOUT = 30.0
#: Pause entre deux essais du verrou, en secondes.
_PUSH_LOCK_PAUSE = 0.05


def _prendre_le_verrou(cr):
    """Vrai quand ``cr`` tient le verrou du suivi ; faux au bout de
    ``_PUSH_LOCK_TIMEOUT`` secondes.

    Un essai sans attente, en boucle bornée : un verrou jamais obtenu ne laisse
    pas d'erreur SQL au journal, et la transaction est défaite entre deux
    essais, pour ne pas rester « idle in transaction » pendant l'attente."""
    fin = time.monotonic() + _PUSH_LOCK_TIMEOUT
    while True:
        cr.execute("SELECT pg_try_advisory_xact_lock(hashtext(%s))", (_PUSH_LOCK,))
        if cr.fetchone()[0]:
            return True
        cr.rollback()
        if time.monotonic() >= fin:
            return False
        time.sleep(_PUSH_LOCK_PAUSE)


def _ecrire_le_suivi(registre, suivi):
    """Écrit, verrou tenu, le suivi noté pendant l'envoi d'un message :
    ``(modèle, id, résultat, valeur)``, voir ``push_transport.suivre``. Rend
    faux si le verrou n'a pas été obtenu à temps.

    Le verrou se prend sur un curseur à part, AVANT d'ouvrir celui des
    écritures : en REPEATABLE READ, la photo de la base se prend à la première
    requête, et elle doit voir ce que le fil précédent vient d'écrire. Le
    curseur des écritures valide avant que celui du verrou ne le lâche. Verrou
    de transaction : il tombe avec son curseur (fin, exception, processus
    tué), jamais il ne reste dans le pool de connexions."""
    with registre.cursor() as verrou:
        if not _prendre_le_verrou(verrou):
            return False
        with registre.cursor() as cr:
            env = api.Environment(cr, SUPERUSER_ID, {})
            for modele, rid, resultat, valeur in suivi:
                env[modele].browse(rid).exists()._ecrire_suivi(resultat, valeur)
    return True


def _push_in_thread(dbname, ids):
    """Corps du fil de poussée : SES curseurs, jamais celui de la
    requête, qui est déjà rendu. Ne lève jamais.

    Pour chaque message, les envois d'abord, sans verrou : le téléphone
    (UnifiedPush) puis les navigateurs (Web Push). Les transports y NOTENT leur
    suivi (``last_push``, ``fail_count``, ``active``, ``push_endpoint``) au lieu
    de l'écrire. Ce suivi s'écrit ensuite sous un verrou consultatif, dans une
    transaction courte (``_ecrire_le_suivi``). Deux textos reçus à quelques
    secondes d'écart partent dans deux fils (deux workers) : ils envoient en
    même temps, et seules leurs écritures sur les mêmes abonnements passent
    l'une après l'autre. Sans verrou, la seconde tombait en conflit de
    sérialisation et perdait la désactivation des abonnements morts ; avec un
    verrou tenu pendant les envois, le téléphone du second texto attendait tous
    les Web Push du premier.

    Un commit par message, et un message qui échoue est défait seul : les
    suivants partent quand même."""
    threading.current_thread().dbname = dbname
    try:
        registre = Registry(dbname)
        with registre.cursor() as cr:
            env = api.Environment(cr, SUPERUSER_ID, {})
            for msg in env["sms.archive.message"].browse(ids).exists():
                suivi = Suivi()
                try:
                    msg.with_context(**{SUIVI_CTX: suivi})._push_now()
                    cr.commit()
                except Exception:
                    cr.rollback()
                    _logger.warning("Poussée du message %s échouée.", msg.id,
                                    exc_info=True)
                if not suivi.notes:
                    continue
                try:
                    ecrit = _ecrire_le_suivi(registre, suivi.notes)
                except Exception:
                    _logger.warning("Suivi de la poussée du message %s non écrit.",
                                    msg.id, exc_info=True)
                    continue
                if not ecrit:
                    _logger.warning(
                        "Suivi de la poussée du message %s non écrit : verrou %s "
                        "non obtenu en %s s (les avis sont partis).",
                        msg.id, _PUSH_LOCK, _PUSH_LOCK_TIMEOUT)
    except Exception:
        _logger.warning("Poussée différée de %s message(s) abandonnée.", len(ids),
                        exc_info=True)


def _start_push_thread(dbname, ids):
    """Lance la poussée de ``ids`` dans un fil, sans l'attendre.

    Pas un fil démon : un worker recyclé (mémoire, nombre de requêtes) sort
    par ``sys.exit``, qui attend les fils non démons. Un fil démon y était tué
    en plein envoi, sans une ligne au journal."""
    fil = threading.Thread(
        target=_push_in_thread, args=(dbname, list(ids)),
        name="bf_sms_archive.push", daemon=False)
    fil.start()
    return fil


class SmsArchiveMessage(models.Model):
    _name = "sms.archive.message"
    _description = "Archived SMS message"
    _order = "date_sent asc, id asc"

    thread_id = fields.Many2one(
        comodel_name="sms.archive.thread",
        string="Conversation",
        required=True,
        ondelete="cascade",
        index=True,
    )
    message_hash = fields.Char(
        string="Deduplication hash",
        size=64,
        required=True,
        index=True,
    )
    direction = fields.Selection(
        selection=[
            ("in", "Received"),
            ("out", "Sent"),
            ("draft", "Draft"),
        ],
        string="Direction",
        required=True,
    )
    body = fields.Text(
        string="Content",
    )
    date_sent = fields.Datetime(
        string="Date",
        required=True,
        index=True,
    )
    date_sent_ms = fields.Char(
        string="Timestamp (ms)",
        help="Raw timestamp in milliseconds kept from the XML",
    )
    is_mms = fields.Boolean(
        string="MMS",
        default=False,
    )
    is_read = fields.Boolean(
        string="Read",
        default=True,
        help="False for a live incoming message not yet viewed (systray "
             "counter).",
    )
    delivery_state = fields.Selection(
        selection=[
            ("queued", "Queued"),
            ("sent", "Sent"),
            ("failed", "Failed"),
            ("received", "Received"),
        ],
        string="Delivery status",
        help="For live outgoing messages. \"sent\" = accepted by the "
             "VOIP.ms API (VOIP.ms does not provide a reliable delivery "
             "receipt).",
    )
    voipms_id = fields.Char(
        string="VOIP.ms ID",
        index=True,
        copy=False,
        help="Message identifier on the VOIP.ms side (live deduplication).",
    )
    line_id = fields.Many2one(
        comodel_name="sms.archive.line",
        string="Line",
        ondelete="set null",
        help="VOIP.ms line (DID) used for this live message.",
    )
    # La société de la ligne sur laquelle le message a voyagé (une
    # livraison locale porte celle de la ligne VISÉE), et elle seule. Un
    # message sans ligne (archive Android
    # importée, même dans un fil ouvert sur une ligne) reste SANS société, visible
    # quelle que soit la société cochée, sous les règles de propriétaire ; il ne
    # prend jamais celle de son fil, ni quand ce fil reçoit une ligne au premier
    # texto. Suit la ligne quand sa société change. Ne s'écrit pas à la main
    # (hors mode sudo) : voir sms_societe.py.
    company_id = fields.Many2one(
        comodel_name="res.company",
        string="Company",
        compute="_compute_company_id",
        store=True,
        index=True,
        help="Company of the line this message travelled on. Empty for a "
             "message without a line (imported archive): it shows whatever "
             "company is selected, to the people who may read it.",
    )
    error = fields.Text(
        string="Sending error",
    )
    contact_name = fields.Char(
        string="Contact name",
    )
    owner_id = fields.Many2one(
        related="thread_id.owner_id",
        store=True,
        index=True,
        string="Owner",
    )
    sent_by_id = fields.Many2one(
        comodel_name="res.users",
        string="Sent by",
        ondelete="set null",
        help="User who actually wrote this outgoing message. Differs from "
             "the owner when the line is shared between several people.",
    )
    import_batch_id = fields.Char(
        string="Import batch",
        help="backup_set identifier from the XML file",
    )
    mms_part_ids = fields.One2many(
        comodel_name="sms.archive.mms.part",
        inverse_name="message_id",
        string="MMS attachments",
    )
    link_ids = fields.One2many(
        comodel_name="sms.archive.link",
        inverse_name="message_id",
        string="Links",
        help="The records on whose chatter this message was posted. A "
             "single message can target several of them.",
    )
    link_count = fields.Integer(
        string="Records",
        compute="_compute_link_count",
        store=True,
    )

    display_name = fields.Char(
        compute="_compute_display_name",
    )

    # L'empreinte vaut par fil, plus pour toute la base. Elle ne
    # porte pas le propriétaire (numéro, date, corps) : le même SMS reçu par
    # deux personnes était avalé chez la deuxième, qui recevait en retour le
    # message de la première, et l'import plantait (UniqueViolation).
    _sql_constraints = [
        (
            "hash_uniq",
            "UNIQUE(thread_id, message_hash)",
            "This message already exists (duplicate hash).",
        ),
    ]

    def init(self):
        # La règle multi-sociétés du FIL cherche les fils qui
        # portent un message d'une société cochée (sous-requête sur cette table).
        # Celui-ci la sert en parcours d'index seul, nettement plus vite que
        # l'index de company_id seul sur une table où une société porte
        # l'essentiel des messages.
        create_index(self.env.cr, "sms_archive_message_company_thread_idx", self._table,
                     ["company_id", "thread_id"], where="company_id IS NOT NULL")

    @api.depends("line_id.company_id")
    def _compute_company_id(self):
        for msg in self:
            msg.company_id = msg.line_id.company_id

    @api.depends("link_ids")
    def _compute_link_count(self):
        for msg in self:
            msg.link_count = len(msg.link_ids)

    @api.depends("direction", "thread_id.contact_name", "date_sent", "body")
    def _compute_display_name(self):
        for msg in self:
            arrow = _DIRECTION_LABELS.get(msg.direction, "?")
            contact = msg.thread_id.contact_name or msg.thread_id.phone_normalized or "?"
            dt = str(msg.date_sent)[:16] if msg.date_sent else ""
            preview = (msg.body or "")[:40]
            if len(msg.body or "") > 40:
                preview += "…"
            msg.display_name = f"{arrow} {contact} — {dt} — {preview}"

    def action_post_to_task(self):
        """Ouvrir le sorcier pour poser ces SMS sur le chatter d'une fiche.

        Le nom de la méthode date de l'époque « tâche seulement » ; il est
        référencé par deux vues et deux actions serveur, d'où le statu quo."""
        if not self:
            return False
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Post to a record"),
            "res_model": "sms.archive.post.to.task.wizard",
            "view_mode": "form",
            "target": "new",
            "context": {
                "default_message_ids": [(6, 0, self.ids)],
            },
        }

    # ── Rendu pour le chatter d'une tâche ──────────────────────────

    def _render_task_post_body(self):
        """HTML consolidé de ces messages, destiné au chatter d'une tâche.

        Vit sur le modèle et non dans le sorcier : le bouton « → Tâche » de la Messagerie,
        le suivi automatique d'un fil et le sorcier doivent tous produire exactement la
        même note, sinon le chatter d'une tâche devient un patchwork selon le chemin pris.
        """
        messages = self.sorted("date_sent")
        if not messages:
            return ""

        # Langue de la note : celle du contexte (l'usager qui agit, ou le lecteur choisi
        # par `_auto_post_to_task` pour un relais sans session).
        threads = messages.thread_id
        if len(threads) == 1:
            contact = threads.contact_name or threads.phone_normalized or ""
            header = markupsafe.Markup("<p><strong>%s</strong> — %s</p>") % (
                self.env._("%(count)s SMS", count=len(messages)), contact)
        else:
            header = markupsafe.Markup(self.env._(
                "<p><strong>%(count)s SMS</strong> across %(threads)s conversations</p>",
            )) % {"count": len(messages), "threads": len(threads)}
        direction_labels = dict(
            self._fields["direction"]._description_selection(self.env))

        rows = []
        prev_thread_id = None
        for msg in messages:
            if len(threads) > 1 and msg.thread_id.id != prev_thread_id:
                contact = markupsafe.escape(
                    msg.thread_id.contact_name or msg.thread_id.phone_normalized or "")
                rows.append(
                    f"<p style='margin:8px 0 2px 0'><strong>— {contact}</strong></p>"
                )
                prev_thread_id = msg.thread_id.id
            direction = markupsafe.escape(
                direction_labels.get(msg.direction) or direction_labels["draft"])
            arrow_color = _POST_DIRECTION_COLORS.get(msg.direction, "#999")
            date_str = markupsafe.escape(str(msg.date_sent or ""))
            body_escaped = markupsafe.escape(msg.body or "")
            rows.append(
                f"<p style='margin:2px 0'>"
                f"<span style='color:{arrow_color};font-weight:600'>{direction}</span> "
                f"<span style='color:#666;font-size:0.9em'>{date_str}</span><br/>"
                f"{body_escaped}"
                f"</p>"
            )
        # Markup plutôt que body_is_html=True (déprécié en 18.0) : tout ce qui vient des
        # données est déjà passé par markupsafe.escape juste au-dessus.
        return header + markupsafe.Markup("".join(rows))

    def _post_to_record(self, record, link_threads=True, is_auto=False):
        """Pose ces messages sur le chatter de `record`, en une note, et enregistre
        le rattachement de chacun. Renvoie la fiche.

        Le rattachement est ce qui distingue ce geste d'une simple copie : le
        même message peut ensuite partir vers une deuxième fiche sans que la
        première perde sa trace, et la Messagerie sait dire où il est déjà passé.
        """
        if not self or not record:
            return record
        note = record.message_post(
            body=self._render_task_post_body(),
            message_type="comment",
            subtype_xmlid="mail.mt_note",
        )
        self.env["sms.archive.link"]._register_links(self, record, note=note, is_auto=is_auto)
        # Le lien fil ↔ tâche répond à une autre question que le registre (« de
        # quoi parle cette conversation » plutôt que « où est parti ce message »),
        # et il ne connaît que `project.task`.
        if link_threads and record._name == "project.task":
            for thread in self.thread_id:
                if record.id not in thread.task_ids.ids:
                    thread.write({"task_ids": [(4, record.id, 0)]})
        return record

    def _post_to_task(self, task, link_threads=True):
        """Compatibilité : le nom d'avant la 5.13.0, quand la cible ne pouvait
        être qu'une tâche. Conservé parce que d'autres modules l'appellent."""
        return self._post_to_record(task, link_threads=link_threads)

    def _auto_post_to_task(self):
        """Relaie un message live vers chaque tâche que le fil suit.

        Appelé depuis les chemins live seulement (webhook, sondeur, envoi
        sortant) et jamais depuis ``create`` : un import de sauvegarde Android
        rejoue des milliers de vieux messages, et un crochet sur ``create`` les
        déverserait tous dans un chatter.

        Une tâche archivée est sautée sans bruit : on ne réveille pas une fiche
        fermée, et la retirer du suivi à la place ferait perdre le réglage si
        elle est rouverte."""
        for msg in self:
            tasks = msg.thread_id.auto_post_task_ids.filtered(
                lambda t: t.exists() and t.active
            )
            for task in tasks:
                # Pas de session ici (webhook, sondeur) : la note part dans la langue
                # de qui la lira (propriétaire de la ligne, sinon du fil), à défaut
                # celle de la société de la tâche.
                lang = (msg.line_id.owner_id.lang or msg.thread_id.owner_id.lang
                        or task.company_id.partner_id.lang or self.env.lang)
                try:
                    msg.with_context(lang=lang)._post_to_record(
                        task.with_context(lang=lang), link_threads=False, is_auto=True)
                except Exception:  # noqa: BLE001 — un relais ne casse jamais la réception
                    _logger.exception(
                        "Suivi automatique vers la tâche %s échoué (message %s)",
                        task.id, msg.id,
                    )

    def action_export_csv(self):
        """Export the selected messages as a single CSV file."""
        if not self:
            return False
        filename = f"sms_selection_{fields.Date.today()}.csv"
        res_id = self.thread_id.id if len(self.thread_id) == 1 else False
        return self.env["sms.archive.thread"]._build_csv_download(
            self, filename=filename, res_id=res_id,
        )

    def action_export_xml(self):
        """Export the selected messages as a single SMS Backup & Restore XML file."""
        if not self:
            return False
        filename = f"sms_selection_{fields.Date.today()}.xml"
        res_id = self.thread_id.id if len(self.thread_id) == 1 else False
        return self.env["sms.archive.thread"]._build_xml_download(
            self, filename=filename, res_id=res_id,
        )

    def action_export_pdf(self):
        """Print the selected messages as a branded PDF."""
        if not self:
            return False
        return self.env.ref(
            "bf_sms_archive.action_report_sms_messages"
        ).report_action(self)

    def _get_messages_report_data(self):
        """Prepare data for the per-message PDF report (binding_model: sms.archive.message)."""
        Thread = self.env["sms.archive.thread"]
        data = Thread._build_shared_report_data()

        threads = self.thread_id.sorted(
            lambda t: (t.last_message_date or fields.Datetime.from_string("1970-01-01")),
            reverse=True,
        )
        groups = []
        for thread in threads:
            thread_msgs = self.filtered(lambda m, t=thread: m.thread_id.id == t.id)
            if thread_msgs:
                groups.append(Thread._build_thread_group(thread, thread_msgs))

        data["groups"] = groups
        data["total_count"] = sum(g["count"] for g in groups)
        data["thread_count"] = len(groups)
        return data

    @api.model
    def _ingest_one(self, *, phone_raw, owner_id, direction, body, date_ms,
                    contact_name=None, is_mms=False, parts=None, batch_id=None,
                    voipms_id=None, delivery_state=None, line_id=None, is_read=None,
                    hash_salt=None):
        """Single-message ingestion with dedup. Returns (record, created: bool).

        ``parts`` is an optional list of {content_type, filename, data_b64, text}
        forwarded to ``sms.archive.mms.part._ingest_parts`` after the message is created.

        Live-specific optional kwargs (webhook / poller): ``voipms_id`` (preferred
        dedup key when present), ``delivery_state``, ``line_id`` and ``is_read``.

        ``hash_salt`` (livraison locale) entre dans l'empreinte : deux
        textos identiques partis à la même seconde restent deux messages. Le
        webhook et le sondeur ne le passent pas, leur empreinte est inchangée.
        """
        Thread = self.env["sms.archive.thread"].sudo()
        phone_norm = Thread.normalize_phone(phone_raw)
        body_text = body or ""

        # Préférer l'id VOIP.ms (stable) pour la déduplication quand disponible.
        if voipms_id:
            existing = self.sudo().search([("voipms_id", "=", str(voipms_id))], limit=1)
            if existing:
                return existing, False

        a_hacher = f"{phone_norm}|{date_ms}|{body_text}"
        if hash_salt:
            a_hacher += f"|{hash_salt}"
        msg_hash = hashlib.sha256(a_hacher.encode("utf-8")).hexdigest()

        # Le fil de CE propriétaire, lu sans le créer ni le désarchiver : un
        # doublon rejoué ne doit rien changer.
        thread = Thread.with_context(active_test=False).search([
            ("phone_normalized", "=", phone_norm), ("owner_id", "=", owner_id),
        ], limit=1)
        existing = thread and self.sudo().search([
            ("thread_id", "=", thread.id), ("message_hash", "=", msg_hash),
        ], limit=1)
        if existing:
            if voipms_id and not existing.voipms_id:
                existing.sudo().write({"voipms_id": str(voipms_id)})
            return existing, False

        thread = Thread._get_or_create(
            phone_norm, owner_id, phone_raw, contact_name, line_id=line_id,
        )
        vals = {
            "thread_id": thread.id,
            "message_hash": msg_hash,
            "direction": direction,
            "body": body_text,
            "date_sent": _ms_to_naive_utc(date_ms),
            "date_sent_ms": str(date_ms),
            "is_mms": bool(is_mms),
            "contact_name": contact_name or "",
            "import_batch_id": batch_id or "android-live",
        }
        if voipms_id:
            vals["voipms_id"] = str(voipms_id)
        if delivery_state:
            vals["delivery_state"] = delivery_state
        if line_id:
            vals["line_id"] = line_id
        if is_read is not None:
            vals["is_read"] = is_read
        rec = self.sudo().create(vals)
        if parts:
            self.env["sms.archive.mms.part"].sudo()._ingest_parts(rec.id, parts)
        return rec, True

    # ── Envoi live (SMS/MMS via VOIP.ms) ───────────────────────────

    # Enveloppe d'un SMS unique côté VOIP.ms : 160 « unités » en GSM-7,
    # 70 caractères dès qu'on bascule en UCS-2 (au-delà → « sms_toolong »).
    # ⚠️ Le contrôle de longueur de VOIP.ms compte les OCTETS UTF-8, pas les
    # septets GSM-7 : é/è/à/ù (2 octets) comptent double même s'ils tiennent
    # dans un septet. Empirique (2026-07-23) : segment de 160 octets accepté,
    # 161 octets refusé (« sms_toolong »).
    _SMS_GSM7_LEN = 160
    _SMS_UCS2_LEN = 70

    # Alphabet GSM 7 bits (3GPP TS 23.038) : caractères tenant dans un SMS
    # « standard ». Tout caractère absent des deux tables force l'UCS-2.
    _GSM7_BASIC = frozenset(
        "@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞ\x1bÆæßÉ !\"#¤%&'()*+,-./"
        "0123456789:;<=>?¡"
        "ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿"
        "abcdefghijklmnopqrstuvwxyzäöñüà"
    )
    # Table d'extension : chacun coûte 2 septets (ESC + caractère).
    _GSM7_EXT = frozenset("^{}\\[~]|€")

    # Translittération des caractères typographiques courants vers leur
    # équivalent GSM-7. Objectif : ne PAS basculer tout le message en UCS-2
    # (budget 70 car./SMS au lieu de 160) juste à cause d'une apostrophe
    # courbe, d'un guillemet « », de points de suspension ou d'un tiret long.
    # N.B. : € n'est PAS ici (il est en table d'extension GSM-7).
    _GSM7_TRANSLIT = {
        "‘": "'", "’": "'", "‚": "'", "′": "'",   # ‘ ’ ‚ ′
        "‛": "'", "´": "'", "`": "'",                   # ‛ ´ `
        "“": '"', "”": '"', "„": '"', "″": '"',   # “ ” „ ″
        "«": '"', "»": '"', "‹": "<", "›": ">",   # « » ‹ ›
        "–": "-", "—": "-", "―": "-", "−": "-",   # – — ― −
        "…": "...",                                               # …
        " ": " ", " ": " ", " ": " ", " ": " ",   # nbsp, nnbsp, thin, figure
        "​": "", "‌": "", "‍": "", "﻿": "",       # zwsp, zwnj, zwj, bom
        "Œ": "OE", "œ": "oe",                                # Œ œ
        "•": "-", "·": ".", "‧": ".", "∙": ".",   # • · ‧ ∙
        "⁄": "/", "≤": "<=", "≥": ">=", "≠": "!=", # ⁄ ≤ ≥ ≠
        "½": "1/2", "¼": "1/4", "¾": "3/4",             # ½ ¼ ¾
        "™": "(TM)", "®": "(R)", "©": "(C)",            # ™ ® ©
    }

    @classmethod
    def _is_gsm7(cls, text):
        """True si ``text`` s'encode intégralement en GSM 7 bits."""
        return all(
            (c in cls._GSM7_BASIC or c in cls._GSM7_EXT) for c in (text or "")
        )

    @classmethod
    def _split_segments(cls, text):
        """Segmente ``text`` selon l'encodage réel du message.

        - GSM-7 (ASCII + accents de base) : 160 unités/segment, chaque
          caractère coûtant ``max(septets GSM-7, octets UTF-8)`` — les
          caractères d'extension ``^{}\\[~]|€`` comptent double (septets),
          et les lettres accentuées GSM-7 (é è à ù ì ò ä ö ñ ü…) comptent
          double aussi car le contrôle de longueur de VOIP.ms est en octets
          UTF-8 (161 octets → « sms_toolong », vécu 2026-07-23).
        - UCS-2 (dès qu'un caractère hors GSM-7 apparaît : ``œ``, ``’``,
          ``…``, ``À``/``È``, emoji…) : 70 caractères/segment.

        Chaque segment tient donc dans un SMS unique → plus de
        ``sms_toolong`` sur les messages accentués.
        """
        text = text or ""
        if not text:
            return [""]
        if not cls._is_gsm7(text):
            size = cls._SMS_UCS2_LEN
            return [text[i:i + size] for i in range(0, len(text), size)]
        # GSM-7 : empaquetage caractère par caractère (un caractère n'est
        # jamais scindé, donc une paire d'extension reste dans le même
        # segment).
        segments, current, cost = [], [], 0
        for ch in text:
            septets = 2 if ch in cls._GSM7_EXT else 1
            ch_cost = max(septets, len(ch.encode("utf-8")))
            if cost + ch_cost > cls._SMS_GSM7_LEN:
                segments.append("".join(current))
                current, cost = [], 0
            current.append(ch)
            cost += ch_cost
        if current:
            segments.append("".join(current))
        return segments

    @classmethod
    def _gsm7_fallback_char(cls, ch, flatten_accents=True):
        """Meilleur équivalent GSM-7 d'un caractère hors table, sinon ``''``.

        Ordre :
          1. Ponctuation typographique mappée (``_GSM7_TRANSLIT``) → toujours.
          2. Lettre accentuée hors GSM-7 (ê â î ô û ë ï ÿ…) → lettre de base
             par décomposition Unicode NFKD, MAIS seulement si
             ``flatten_accents`` (sinon on conserve la lettre telle quelle,
             au prix de l'UCS-2).
          3. Reste (emoji, symbole exotique) → ``''`` (retiré).
        """
        if ch in cls._GSM7_TRANSLIT:
            return cls._GSM7_TRANSLIT[ch]
        if unicodedata.category(ch).startswith("L"):
            if not flatten_accents:
                return ch  # lettre conservée exacte → force UCS-2, assumé
            base = "".join(
                c for c in unicodedata.normalize("NFKD", ch)
                if not unicodedata.combining(c)
            )
            base = "".join(
                c for c in base if c in cls._GSM7_BASIC or c in cls._GSM7_EXT
            )
            return base  # '' si la décomposition ne donne rien d'exploitable
        return ""

    @classmethod
    def _normalize_gsm7(cls, text, flatten_accents=True):
        """Ramène ``text`` dans l'alphabet GSM-7 quand c'est possible.

        Un SMS tient dans 160 caractères en GSM-7, mais le budget tombe à 70
        dès qu'UN SEUL caractère hors GSM-7 apparaît (bascule UCS-2). Un simple
        emoji (⚡ 😊) ou une apostrophe courbe suffit alors à fragmenter un
        message court en plusieurs SMS distincts (VOIP.ms n'assemble pas les
        segments → le destinataire reçoit plusieurs messages).

        Cette normalisation :
          - translittère la ponctuation typographique (’ « » … —, nbsp, œ…) ;
          - avec ``flatten_accents`` (défaut) : aplatit les lettres accentuées
            hors GSM-7 (ê→e, â→a…) — les accents GSM-7 (é è à ç ä ö ñ ü…) sont
            TOUJOURS préservés ;
          - retire les caractères sans équivalent 7 bits (emoji, symboles).

        Le texte déjà GSM-7 est renvoyé tel quel (chemin nominal, aucun coût).
        """
        text = text or ""
        if cls._is_gsm7(text):
            return text
        out = []
        for ch in text:
            if ch in cls._GSM7_BASIC or ch in cls._GSM7_EXT:
                out.append(ch)
            else:
                out.append(cls._gsm7_fallback_char(ch, flatten_accents))
        normalized = "".join(out)
        # Filet : garantir GSM-7 quand flatten_accents force l'aplatissement
        # (si un caractère restait hors table, on le retire).
        if flatten_accents and not cls._is_gsm7(normalized):
            normalized = "".join(
                c for c in normalized
                if c in cls._GSM7_BASIC or c in cls._GSM7_EXT
            )
        # Les caractères retirés laissent parfois une double espace : on tasse
        # les suites d'espaces horizontales, puis on enlève celles en fin de
        # ligne (avant un \n) et aux extrémités — sans toucher aux sauts de
        # ligne eux-mêmes.
        normalized = re.sub(r"[^\S\n]{2,}", " ", normalized)
        normalized = re.sub(r"[^\S\n]+(?=\n)", "", normalized)
        return normalized.strip()

    @api.model
    def _gsm7_normalize_enabled(self):
        """Interrupteur (ICP ``bf_sms_archive.gsm7_normalize``, défaut ON).

        Mettre à ``0`` réactive l'envoi UCS-2 tel quel (emoji conservés, au
        prix de la fragmentation).
        """
        val = self.env["ir.config_parameter"].sudo().get_param(
            "bf_sms_archive.gsm7_normalize", "1")
        return (val or "").strip().lower() in ("1", "true", "yes", "on", "t")

    @api.model
    def _gsm7_flatten_accents_enabled(self):
        """Aplatir les lettres à accent circonflexe/tréma hors GSM-7 (ê→e…) ?

        ICP ``bf_sms_archive.gsm7_flatten_accents``, **défaut OFF** (choix par
        défaut : garder les accents exacts). À ``1``, ces lettres
        sont aplaties pour éviter la bascule UCS-2 (donc la fragmentation) des
        messages qui en contiennent. Les accents déjà GSM-7 (é è à ç ä ö ñ ü…)
        sont préservés dans tous les cas, quel que soit ce réglage.
        """
        val = self.env["ir.config_parameter"].sudo().get_param(
            "bf_sms_archive.gsm7_flatten_accents", "0")
        return (val or "").strip().lower() in ("1", "true", "yes", "on", "t")

    @api.model
    def _mms_escalation_min_segments(self):
        """Seuil (nombre de segments SMS) à partir duquel on bascule en MMS.

        Réglable via l'ICP ``bf_sms_archive.mms_escalation_min_segments``
        (défaut 2 → tout message qui ne tient pas dans un seul SMS part en
        MMS). Une valeur < 2 désactive l'escalade (envoi SMS segmenté).
        """
        raw = self.env["ir.config_parameter"].sudo().get_param(
            "bf_sms_archive.mms_escalation_min_segments", "2")
        try:
            threshold = int(raw)
        except (TypeError, ValueError):
            threshold = 2
        return threshold if threshold >= 2 else 10 ** 9

    @staticmethod
    def _to_voipms_dst(e164):
        """Numéro destinataire au format VOIP.ms (chiffres, NANP → 10)."""
        digits = re.sub(r"\D", "", e164 or "")
        if len(digits) == 11 and digits.startswith("1"):
            return digits[1:]
        return digits

    @staticmethod
    def _media_to_datauri(media):
        """{content_type, data_b64} → data URI base64 pour sendMMS."""
        ct = media.get("content_type") or "application/octet-stream"
        return f"data:{ct};base64,{media.get('data_b64') or ''}"

    @api.model
    def action_send(self, line_id, dst, body, media=None):
        """Envoie un SMS/MMS depuis ``line_id`` vers ``dst``.

        ``media`` : liste optionnelle de {filename, content_type, data_b64} → MMS.
        Crée un message sortant (avec son état de livraison) et retourne son id.
        """
        Line = self.env["sms.archive.line"].sudo()
        line = Line.browse(int(line_id))
        if not line.exists():
            raise UserError(self.env._("Sending line not found."))
        if not line._is_usable_by():
            raise UserError(self.env._("This line is not accessible to you."))

        Thread = self.env["sms.archive.thread"].sudo()
        Voipms = self.env["sms.archive.voipms"]
        dst_norm = Thread.normalize_phone(dst)
        if not dst_norm:
            raise UserError(self.env._("Invalid recipient number."))
        # Le destinataire est une ligne de l'instance → livraison
        # locale, VOIP.ms n'est pas appelé (il avale ces textos en silence).
        cible = self._local_line_for(dst_norm)
        # Avant tout archivage : un MMS refusé ici ne laisse rien derrière lui.
        self._check_local_media(media if cible else None)
        if line.owner_id.id != self.env.uid and not self.env.su:
            # Même règle que `start_conversation` : un collègue
            # n'atteint, ne désarchive ni ne rattache jamais le fil d'autrui.
            thread = self.env["sms.archive.thread"]._fil_sur_la_ligne_d_autrui(
                line, line.owner_id.id, dst_norm, dst).sudo()
        else:
            thread = Thread._get_or_create(
                dst_norm, line.owner_id.id, dst, None, line_id=line.id,
            )

        now = fields.Datetime.now()
        date_ms = int(now.replace(tzinfo=timezone.utc).timestamp() * 1000)
        did = Line._voipms_did_value(line.did)
        dst_api = self._to_voipms_dst(dst_norm)
        is_mms = bool(media)
        # Corps réellement transmis. Sur le chemin SMS (aucun média), on
        # normalise vers GSM-7 pour qu'un message court reste UN seul segment
        # plutôt que de se fragmenter en plusieurs SMS distincts (un simple
        # emoji ou une apostrophe courbe suffirait à basculer en UCS-2, budget
        # 70 car.). Le vrai MMS (avec média) conserve l'Unicode tel quel.
        send_body = body or ""
        if not is_mms and self._gsm7_normalize_enabled():
            send_body = self._normalize_gsm7(
                send_body,
                flatten_accents=self._gsm7_flatten_accents_enabled(),
            )
        segments = self._split_segments(send_body)

        # Escalade « intelligente » : un texte qui ne tient pas dans un seul
        # SMS (long, ou riche en Unicode → enveloppe UCS-2 de 70 caractères)
        # part en un unique MMS plutôt qu'en plusieurs SMS fragmentés. Repli
        # automatique sur le découpage SMS si l'escalade échoue.
        want_mms_escalation = (
            not is_mms
            and line.mms_enabled
            and len(segments) >= self._mms_escalation_min_segments()
        )

        delivery_state = "sent"
        error = False
        voipms_id = ""
        try:
            if cible:
                # L'identifiant d'abord : un refus local le porte aussi, sinon
                # deux refus identiques à la même seconde auraient la même
                # empreinte (UNIQUE(thread_id, message_hash)).
                voipms_id = self._LOCAL_ID_PREFIX + uuid.uuid4().hex
                self._check_local_delivery(line, cible, is_mms)
            elif is_mms:
                if not line.mms_enabled:
                    raise UserError(self.env._("Line not enabled for MMS."))
                medias = [self._media_to_datauri(m) for m in media][:3]
                voipms_id = Voipms._voipms_send_mms(did, dst_api, body or "", medias)
            else:
                if not line.sms_enabled:
                    raise UserError(self.env._("Line not enabled for SMS."))
                sent_via_mms = False
                if want_mms_escalation:
                    try:
                        voipms_id = Voipms._voipms_send_mms(
                            did, dst_api, send_body, [])
                        is_mms = True
                        sent_via_mms = True
                    except Exception as e:  # noqa: BLE001 — repli SMS segmenté
                        _logger.info(
                            "Escalade MMS refusée (ligne=%s) → repli SMS "
                            "segmenté : %s",
                            line.id, Voipms._voipms_redact(str(e)),
                        )
                if not sent_via_mms:
                    ids = []
                    for seg in segments:
                        ids.append(Voipms._voipms_send_sms(did, dst_api, seg))
                    voipms_id = ",".join(x for x in ids if x)
        except Exception as e:  # noqa: BLE001 — on journalise l'état, on ne casse pas l'UI
            delivery_state = "failed"
            error = Voipms._voipms_redact(str(e))
            _logger.warning(
                "Envoi SMS/MMS échoué (ligne=%s dst=%s) : %s", line.id, dst_norm, error,
            )

        # On archive/hash le corps réellement transmis (normalisé le cas
        # échéant), pour que le fil « Messagerie » reflète ce que le
        # destinataire a reçu.
        msg_hash = hashlib.sha256(
            f"{dst_norm}|{date_ms}|{send_body}|out|{voipms_id}".encode("utf-8")
        ).hexdigest()
        rec = self.sudo().create({
            "thread_id": thread.id,
            "message_hash": msg_hash,
            "direction": "out",
            "body": send_body,
            "date_sent": now,
            "date_sent_ms": str(date_ms),
            "is_mms": is_mms,
            "is_read": True,
            "line_id": line.id,
            "sent_by_id": self.env.uid,
            "voipms_id": voipms_id or False,
            "delivery_state": delivery_state,
            "error": error or False,
            "import_batch_id": "local-delivery" if cible else "voipms-live",
        })
        if is_mms and media:
            parts = [{
                "content_type": m.get("content_type"),
                "filename": m.get("filename"),
                "data_b64": m.get("data_b64"),
            } for m in media]
            self.env["sms.archive.mms.part"].sudo()._ingest_parts(rec.id, parts)
        rec._deliver_locally(line, cible, media)
        rec._notify_bus(kind="out")
        rec._auto_post_to_task()
        return rec.id

    # ── Livraison locale entre deux lignes de l'instance ──

    #: Préfixe de l'identifiant d'un message livré en local, rangé dans
    #: ``voipms_id``. Un id VOIP.ms n'est fait que de chiffres (et de virgules
    #: quand un envoi segmenté en réunit plusieurs) : aucune collision possible,
    #: et le sondeur (getSMS), qui dédoublonne sur l'id exact, ne les voit pas.
    _LOCAL_ID_PREFIX = "local-"

    @api.model
    def _local_line_for(self, dst_norm):
        """La ligne ACTIVE de l'instance dont le DID est ``dst_norm``, ou rien.

        VOIP.ms répond « success », avec un id, à un texto entre deux DID du
        même compte, et ne le livre jamais (SMS comme MMS : aucun webhook,
        getSMS vide côté destinataire).
        Toutes les lignes d'une instance sont du même compte (un seul jeu de
        clés d'API) : un tel texto se livre donc ici. Comparaison sur le numéro
        normalisé (``did_normalized``), jamais sur la saisie. « Active » est
        écrit dans le domaine : un appel RPC peut porter active_test=False."""
        Line = self.env["sms.archive.line"].sudo()
        if not dst_norm:
            return Line.browse()
        return Line.search(
            [("did_normalized", "=", dst_norm), ("active", "=", True)],
            order="id", limit=1)

    #: Plafonds d'un MMS livré en local : ceux de l'appli (``_parse_media`` de
    #: ``controllers/mobile_api.py``), que la Messagerie web n'applique pas.
    #: Sans eux, une pièce de 50 Mo s'archivait deux fois (sortant et entrant)
    #: et une pièce vide donnait un MMS vide des deux côtés.
    _LOCAL_MMS_MAX_PARTS = 3
    _LOCAL_MMS_MAX_PART_BYTES = 1_000_000
    _LOCAL_MMS_MAX_TOTAL_BYTES = 2_000_000

    @api.model
    def _check_local_media(self, media):
        """Refuse, par une erreur montrée à l'expéditeur, les pièces qu'un MMS
        livré en local ne doit pas porter : plus de trois, une vide ou illisible,
        plus de 1 Mo pour une pièce, plus de 2 Mo en tout. Mêmes messages que
        l'appli, déjà traduits. Le chemin VOIP.ms n'est pas touché : c'est
        VOIP.ms qui y fixe la limite. Sans pièce (un SMS), rien à contrôler."""
        if not media:
            return
        if not isinstance(media, (list, tuple)):
            raise UserError(self.env._("Invalid attachments."))
        if len(media) > self._LOCAL_MMS_MAX_PARTS:
            raise UserError(self.env._(
                "Maximum %s attachments.", self._LOCAL_MMS_MAX_PARTS))
        total = 0
        for item in media:
            if not isinstance(item, dict):
                raise UserError(self.env._("Invalid attachment."))
            data_b64 = item.get("data_b64") or ""
            if not isinstance(data_b64, str):
                raise UserError(self.env._("Invalid attachment."))
            data_b64 = data_b64.strip()
            try:
                size = len(base64.b64decode(data_b64, validate=True))
            except (ValueError, binascii.Error):
                raise UserError(self.env._("Unreadable attachment.")) from None
            if not size:
                raise UserError(self.env._("Empty attachment."))
            if size > self._LOCAL_MMS_MAX_PART_BYTES:
                raise UserError(self.env._("Attachment too large (max 1 MB)."))
            total += size
            if total > self._LOCAL_MMS_MAX_TOTAL_BYTES:
                raise UserError(self.env._(
                    "Attachments too large (max 2 MB in total)."))

    @api.model
    def _check_local_delivery(self, line, cible, is_mms):
        """Refuse ce qu'un vrai envoi aurait refusé ou perdu : la ligne de départ
        puis la ligne visée doivent être activées pour ce type de message."""
        if is_mms:
            if not line.mms_enabled:
                raise UserError(self.env._("Line not enabled for MMS."))
            if not cible.mms_enabled:
                raise UserError(self.env._(
                    "The recipient's line is not enabled for MMS."))
        else:
            if not line.sms_enabled:
                raise UserError(self.env._("Line not enabled for SMS."))
            if not cible.sms_enabled:
                raise UserError(self.env._(
                    "The recipient's line is not enabled for SMS."))

    def _deliver_locally(self, line, cible, media=None):
        """Livre CE message sortant, en entrant, sur la ligne ``cible``.

        Même chemin que le webhook VOIP.ms (``_ingest_one``, sous l'identité du
        propriétaire de la ligne visée) : fil, non-lu, rattachement du contact
        se font comme pour un texto reçu. Le corps livré est le corps archivé
        côté sortant, en UN message. Rend le message entrant (vide s'il n'y a
        rien à livrer : destinataire hors de l'instance, envoi déjà refusé).

        Sous un point de reprise : si la livraison casse, rien d'entrant ne
        reste et le sortant passe à « failed ». Jamais un « sent » sans entrant.
        L'erreur montrée à l'expéditeur est générique : elle ne dit rien du fil
        du destinataire."""
        self.ensure_one()
        if not cible or self.delivery_state == "failed":
            return self.browse()
        parts = None
        if media and self.is_mms:
            parts = [{
                "content_type": m.get("content_type"),
                "filename": m.get("filename"),
                "data_b64": m.get("data_b64"),
            } for m in media]
        try:
            with self.env.cr.savepoint():
                entrant, created = self.sudo()._ingest_one(
                    phone_raw=line.did_normalized or line.did,
                    owner_id=cible.owner_id.id,
                    direction="in",
                    body=self.body,
                    date_ms=int(self.date_sent_ms),
                    is_mms=bool(parts),
                    parts=parts,
                    batch_id="local-delivery",
                    voipms_id=f"{self.voipms_id}:in",
                    line_id=cible.id,
                    is_read=False,
                    hash_salt=self.voipms_id,
                )
                if not created:
                    raise RuntimeError("livraison locale dédoublonnée")
        except Exception as e:
            # État honnête plutôt qu'une interface cassée.
            # Ni numéro ni corps au journal : renseignements personnels (Loi 25).
            # Le texte d'une erreur SQL peut citer la rangée : le type seulement.
            _logger.warning(
                "Livraison locale échouée (ligne %s vers ligne %s) : %s",
                line.id, cible.id, type(e).__name__)
            _logger.debug("détail", exc_info=True)
            self.sudo().write({
                "delivery_state": "failed",
                "error": self.env._("Local delivery failed."),
            })
            return self.browse()
        # Comme le webhook après une ingestion réussie, et seulement une fois
        # le point de reprise relâché : pas de poussée pour un message défait.
        entrant._notify_bus(kind="new")
        entrant._auto_post_to_task()
        return entrant

    def _messenger_dict(self, link_map=None):
        """Sérialisation d'un message pour la SPA « Messagerie ».

        `link_map` est le résultat de ``sms.archive.link._targets_for`` pour tout
        le lot : le calculer ici, message par message, ferait autant de requêtes
        que de bulles à l'ouverture d'une conversation."""
        self.ensure_one()
        media = []
        if self.is_mms:
            for part in self.mms_part_ids:
                if part.attachment_id:
                    att = part.attachment_id
                    media.append({
                        "filename": part.filename or "fichier",
                        "content_type": part.content_type or "",
                        "is_image": part.is_image,
                        "url": (
                            "/web/image/%d" % att.id if part.is_image
                            else "/web/content/%d?download=true" % att.id
                        ),
                    })
                elif part.text_content:
                    media.append({
                        "filename": part.filename or "texte",
                        "content_type": part.content_type or "text/plain",
                        "is_image": False,
                        "text": part.text_content,
                    })
        line = self.line_id.sudo()
        # Origine du message : c'est ce qui empêche de répondre depuis le mauvais
        # numéro quand l'instance en compte plusieurs. Le nom de l'expéditeur ne
        # sort que s'il diffère du propriétaire du fil (ligne partagée).
        sent_by = ""
        if self.direction == "out" and self.sent_by_id \
                and self.sent_by_id != self.thread_id.owner_id:
            sent_by = self.sent_by_id.name or ""
        return {
            "id": self.id,
            "direction": self.direction,
            "body": self.body or "",
            "line_id": line.id or False,
            "line_label": line.label or "",
            "line_did": (line.did_normalized or line.did or ""),
            "sent_by": sent_by,
            "date_ms": int(self.date_sent_ms) if (self.date_sent_ms or "").isdigit()
            else self.thread_id._dt_to_ms(self.date_sent),
            "is_mms": self.is_mms,
            "delivery_state": self.delivery_state or "",
            "error": self.error or "",
            "media": media,
            "links": (link_map or {}).get(self.id, []),
        }

    @api.model_create_multi
    def create(self, vals_list):
        """Un message ne naît que dans un fil où l'on peut ÉCRIRE,
        et sur une ligne qu'on peut LIRE. La règle de création ne regarde que
        la ligne du message, pas son fil. Superutilisateur (ingestion, envoi) :
        inchangé."""
        refuser_la_societe(self, vals_list)
        if not self.env.su:
            for vals in vals_list:
                if vals.get("thread_id"):
                    fil = self.env["sms.archive.thread"].browse(vals["thread_id"])
                    fil.check_access("write")
                    # La règle d'écriture du fil s'ouvre aux co-usagers de la
                    # ligne partagée : B y créait un SMS « reçu » entier,
                    # antidaté, que A lisait dans sa conversation. Hors
                    # superutilisateur (envoi, ingestion), on ne crée que dans
                    # SES fils : l'import de sa propre sauvegarde.
                    if fil.sudo().owner_id != self.env.user:
                        raise AccessError(_("An SMS can only be created "
                                            "in your own conversations."))
                if vals.get("line_id"):
                    self.env["sms.archive.line"].browse(vals["line_id"]).check_access("read")
        return super().create(vals_list)

    def write(self, vals):
        """Le contenu d'un SMS archivé ne se réécrit pas hors superutilisateur.
        La règle d'écriture ouvre le message aux co-usagers de la ligne
        partagée (pour le marquer lu) : B réécrivait le corps d'un SMS de A.
        Restent permis : ``is_read`` et le nom du contact.

        Un message ne change JAMAIS de fil hors superutilisateur.

        Contrôler le fil d'arrivée ne suffit pas : une commande `(4, id)`
        passée depuis son propre fil y rattacherait le message d'un autre fil.
        Aucun chemin du module ne déplace un message."""
        refuser_la_societe(self, [vals])
        if not self.env.su and _CONTENU_FIGE.intersection(vals):
            raise AccessError(_("The content of an archived SMS cannot be "
                                "changed."))
        if not self.env.su and "thread_id" in vals:
            cible = vals["thread_id"]
            cible = cible.id if hasattr(cible, "id") else cible
            if any(message.thread_id.id != cible for message in self):
                raise AccessError(_("An SMS cannot move to another "
                                    "conversation."))
        return super().write(vals)

    def _push_texts(self, lang, body_limit):
        """Titre et corps d'une notification poussée pour ce message, dans la
        langue `lang` du destinataire (l'envoi part d'un webhook ou du sondeur :
        aucune session ne dit qui lira)."""
        self.ensure_one()
        env = self.with_context(lang=lang or self.env.lang).env
        thread = self.thread_id
        title = thread.contact_name or thread.phone_normalized or env._("New SMS")
        body = (self.body or "")[:body_limit] or env._("📎 Attachment")
        return title, body

    def _notify_users(self):
        """Destinataires des notifications pour ce message : le propriétaire du
        fil et, si la ligne OÙ CE MESSAGE A VOYAGÉ est partagée, ses
        utilisateurs.

        🔴 c'était la ligne du FIL. Un fil est unique par (numéro,
        propriétaire) : le même contact qui écrit sur la ligne privée et sur la
        ligne partagée remplit un seul fil, rattaché à la ligne partagée, et le
        message de la ligne privée partait en clair (bus, WebPush, UnifiedPush,
        FCM) chez ceux qui partagent l'autre. On suit maintenant la même
        frontière que la règle de lecture du message (`sms_message_rule_user`)."""
        self.ensure_one()
        thread = self.thread_id
        users = (thread.owner_id if thread else self.env["res.users"]) or self.owner_id
        line = self.sudo().line_id
        if line and thread and not thread.is_hidden:
            users |= line.user_ids
        return users.filtered(lambda u: u.active)

    def _notify_bus(self, kind="new"):
        """Pousse une notification temps réel aux ayants droit (systray + SPA).

        Cible le canal du *partenaire* de chaque destinataire (ACL par utilisateur
        côté bus), jamais un canal-chaîne devinable : aucune fuite inter-utilisateurs.
        Sur une ligne partagée, chaque collègue reçoit la même poussée.
        """
        for msg in self:
            recipients = msg._notify_users()
            if not recipients:
                continue
            thread = msg.thread_id
            payload = {
                "kind": kind,  # "new" (entrant) | "out" (sortant)
                "thread_id": thread.id,
                "message_id": msg.id,
                "direction": msg.direction,
                "delivery_state": msg.delivery_state or "",
                "contact": thread.contact_name or thread.phone_normalized or "",
                "preview": (msg.body or "")[:120],
                "date_ms": msg.date_sent_ms or "",
                # La Messagerie ne sonne ni n'annonce un message
                # d'une société que l'onglet n'a pas cochée.
                "company_id": msg.company_id.id or False,
            }
            for user in recipients:
                if user.partner_id:
                    self.env["bus.bus"]._sendone(
                        user.partner_id, "sms.archive/new", payload,
                    )
            # Poussée hors bus (réveille le téléphone, navigateur fermé), pour un
            # entrant seulement. Elle ne retient plus la réponse.
            if kind == "new" and msg.direction == "in":
                msg._push_later()

    # ── Poussée hors de la requête ─────────────────────────────────
    #
    # Un propriétaire de ligne peut avoir des dizaines d'abonnements Web Push
    # actifs, servis l'un après l'autre (une fraction de seconde chacun). Le
    # webhook répondait alors en plusieurs secondes ; VOIP.ms coupe à 5 s, tient
    # l'appel pour un échec et le rejoue le soir. La poussée part donc APRÈS le
    # commit, dans un fil à elle, avec SON curseur. Le bus, lui, reste immédiat.

    #: Clé des messages à pousser, dans ``cr.postcommit.data``.
    _PUSH_KEY = "bf_sms_archive.push_ids"

    def _push_now(self):
        """Pousse ces messages entrants vers les appareils. Ne lève jamais.

        L'appli mobile d'abord (quelques appareils), les navigateurs ensuite
        (des dizaines d'abonnements) : le téléphone n'attend plus les autres."""
        for msg in self:
            fil = msg.thread_id.id
            try:
                self.env["sms.archive.unifiedpush"]._notify_new_message(msg)
            except Exception:
                _logger.warning(
                    "Push UnifiedPush non envoyé (fil %s).", fil, exc_info=True)
            try:
                self.env["sms.archive.push.subscription"]._notify_new_message(msg)
            except Exception:
                _logger.warning("Web Push non envoyé (fil %s).", fil, exc_info=True)

    @api.model
    def _push_deferred(self):
        """Vrai hors essais. Sous essai, le curseur d'essai ignore les crochets
        d'après commit et un second fil ne verrait pas ses données : la poussée
        y reste dans la requête, comme avant."""
        en_essai = getattr(threading.current_thread(), "testing", False)
        return not (en_essai or self.env.registry.in_test_mode())

    def _push_later(self):
        """Inscrit la poussée de ce message pour après le commit.

        Une seule inscription par message et un seul fil par transaction : pas
        d'avis en double. Une transaction défaite vide ses crochets : pas d'avis
        pour un message qui n'existe pas. Un worker qui se recycle attend le
        fil avant de sortir ; seul un processus tué net (SIGKILL, plafond dur
        de mémoire) perd l'avis en vol. Sans fil (sous essai), la poussée et
        son suivi s'écrivent dans la requête, comme avant."""
        self.ensure_one()
        if not self._push_deferred():
            self._push_now()
            return
        crochets = self.env.cr.postcommit
        ids = crochets.data.setdefault(self._PUSH_KEY, [])
        if not ids:
            dbname = self.env.cr.dbname
            crochets.add(lambda: _start_push_thread(dbname, ids))
        if self.id not in ids:
            ids.append(self.id)

    # ── Réparation : « {MEDIA} » pris pour un média ────

    @api.model
    def _repair_unfilled_media_token(self):
        """Rend SMS les textos que le rejeu de VOIP.ms a fait passer pour des MMS.

        Motif exact, rien d'autre : message du webhook, marqué MMS, avec UNE
        seule pièce, en texte, sans fichier, dont le texte est « {MEDIA} ». La
        pièce est supprimée et ``is_mms`` remis à faux, en SQL pour ne rien
        toucher d'autre (ni date d'écriture ni calcul). Sans effet au second
        passage. Rend le nombre de messages réparés."""
        self.env["sms.archive.mms.part"].flush_model()
        self.flush_model()
        cr = self.env.cr
        cr.execute("""
            SELECT m.id
              FROM sms_archive_message m
              JOIN sms_archive_mms_part p ON p.message_id = m.id
             WHERE m.is_mms
               AND m.import_batch_id = 'voipms-webhook'
          GROUP BY m.id
            HAVING count(*) = 1
               AND bool_and(p.content_type = 'text/plain'
                            AND p.attachment_id IS NULL
                            AND p.text_content = '{MEDIA}')
        """)
        ids = [r[0] for r in cr.fetchall()]
        if ids:
            cr.execute(
                "DELETE FROM sms_archive_mms_part WHERE message_id = ANY(%s)", (ids,))
            cr.execute(
                "UPDATE sms_archive_message SET is_mms = FALSE WHERE id = ANY(%s)",
                (ids,))
            self.env.invalidate_all()
        return len(ids)
