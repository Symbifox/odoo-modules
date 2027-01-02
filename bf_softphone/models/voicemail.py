"""Messagerie vocale dans Odoo.

Sans ce module, la boîte vocale vit sur le PBX seul : on l'écoute au *97,
ou dans le courriel que le PBX envoie à chaque message. Rien ne dit dans
Odoo qu'un message attend, et un message peut rester des mois sans être
écouté.

Le chemin d'un message, dans l'ordre :

1. Asterisk enregistre le message dans sa boîte (``INBOX``), comme avant ;
2. un script de l'hôte du PBX (hors de ce module, lancé par cron
   à la minute) le convertit en WAV lisible par un navigateur et le pousse
   à ``POST /bf_softphone/pbx/v1/voicemail`` ;
3. Odoo le range ici, sous l'usager qui porte ce poste, et prévient son
   navigateur par le bus : la bulle du téléphone affiche le compte ;
4. écouté dans Odoo, le message passe dans ``Old`` sur le PBX (AMI
   ``VoicemailMove``). Ainsi le *97 et Odoo disent la même chose, et la
   boîte du PBX ne se remplit pas (``maxmsg=100``).

⚠️ Le PBX ne peut pas pousser lui-même : son conteneur n'a ni curl ni python,
et ce que lance Asterisk perd toutes ses capacités Linux. D'où le script de
l'hôte, qui lit le dossier de spool monté.

L'annonce d'accueil vit aussi ici (champ ``softphone_greeting`` de
``res.users``) : le plan de numérotation demande son adresse à Odoo, puis la
joue par ``Playback(https://…)`` (cache média d'Asterisk). Voir
``controllers/pbx_api.py``.
"""

import base64
import binascii
import io
import logging
import re
import wave
from datetime import datetime, timedelta, timezone

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

_logger = logging.getLogger(__name__)

# Canal du bus : le navigateur de l'usager y reçoit le nombre de messages non
# écoutés à chaque arrivée, écoute ou retrait.
VOICEMAIL_CHANNEL = "bf_softphone/voicemail"

# Contexte de boîte d'Asterisk (voicemail.conf, section [default]).
VM_CONTEXT = "default"

# Annonce : ce que le PBX sait jouer sans transcodage, et une borne de durée.
# Le navigateur la produit déjà dans ce format (8 kHz, mono, 16 bits).
GREETING_RATE = 8000
GREETING_MIN_S = 1
GREETING_MAX_S = 60

# Un message vocal : borne large (maxsecs=180 sur le PBX, en WAV 16 bits
# 8 kHz ça fait ~2,9 Mo) ; au-delà, ce n'est pas un message de notre PBX.
VOICEMAIL_MAX_BYTES = 8 * 1024 * 1024

# « "Nom" <5145550101> » ou « 5145550101 » : forme de callerid d'Asterisk.
_CALLERID = re.compile(r'^\s*(?:"?(?P<name>[^"<]*?)"?\s*)?<(?P<num>[^>]*)>\s*$')


def parse_callerid(raw):
    """Rend (nom, numéro) d'un callerid d'Asterisk. Jamais d'exception."""
    raw = (raw or "").strip()
    match = _CALLERID.match(raw)
    if match:
        name = (match.group("name") or "").strip()
        num = (match.group("num") or "").strip()
    else:
        name, num = "", raw
    # Un numéro ne garde que ce qui se compose ; « Unknown » n'en est pas un.
    if not re.fullmatch(r"\+?[0-9]{2,20}", num or ""):
        if not name and num:
            name = num
        num = ""
    if name == num:
        name = ""
    return name[:64], num[:32]


def normalize_greeting_wav(env, data):
    """Vérifie l'annonce, puis la RÉÉCRIT à partir de ses seules trames.

    ``wave`` s'arrête au bloc ``data`` : sans réécriture, ce qui suit (une page
    HTML de 3 Mo, mesuré) serait gardé et servi en public.
    Rend ``(secondes, octets)``."""
    seconds = check_greeting_wav(env, data)
    with wave.open(io.BytesIO(data), "rb") as src:
        frames = src.readframes(src.getnframes())
    out = io.BytesIO()
    with wave.open(out, "wb") as dst:
        dst.setnchannels(1)
        dst.setsampwidth(2)
        dst.setframerate(GREETING_RATE)
        dst.writeframes(frames)
    return seconds, out.getvalue()


def check_greeting_wav(env, data):
    """Vérifie qu'une annonce est un WAV que le PBX joue tel quel.

    Rend la durée en secondes, ou lève ``UserError`` avec un message lisible.
    ⚠️ On ne transcode pas ici : l'image Odoo n'a pas de ffmpeg, et le
    navigateur produit déjà ce format (voir ``softphone_greeting.js``).
    Asterisk lit un ``.wav`` comme du PCM 16 bits à 8 kHz mono : un autre
    débit se jouerait accéléré ou ralenti, sans erreur.
    """
    try:
        with wave.open(io.BytesIO(data or b""), "rb") as wav:
            channels = wav.getnchannels()
            width = wav.getsampwidth()
            rate = wav.getframerate()
            frames = wav.getnframes()
            compression = wav.getcomptype()
    except (wave.Error, EOFError):
        raise UserError(env._("The greeting must be a WAV file.")) from None
    if (channels, width, rate, compression) != (1, 2, GREETING_RATE, "NONE"):
        raise UserError(env._(
            "The greeting must be a mono WAV at 8 kHz, 16 bits "
            "(got %(channels)s channel(s), %(bits)s bits, %(rate)s Hz).",
            channels=channels, bits=width * 8, rate=rate))
    seconds = frames / float(GREETING_RATE)
    if seconds < GREETING_MIN_S:
        raise UserError(env._("The greeting is too short."))
    if seconds > GREETING_MAX_S:
        raise UserError(env._(
            "The greeting is too long (%(max)s seconds at most).", max=GREETING_MAX_S))
    return seconds


class SoftphoneVoicemail(models.Model):
    _name = "bf.softphone.voicemail"
    _description = "Voicemail message"
    _order = "date desc, id desc"

    user_id = fields.Many2one(
        "res.users", string="User", index=True, readonly=True,
        ondelete="set null",
        help="Owner of the extension whose mailbox received the message.")
    mailbox = fields.Char(string="Mailbox", required=True, readonly=True, index=True)
    msg_id = fields.Char(
        string="PBX message ID", required=True, readonly=True,
        help="Identifier given by Asterisk (msg_id). It survives the moves "
             "between folders, unlike the file number.")
    date = fields.Datetime(string="Received on", required=True, readonly=True)
    duration = fields.Integer(string="Duration (s)", readonly=True)
    caller_number = fields.Char(string="Caller number", readonly=True)
    caller_name = fields.Char(string="Caller name", readonly=True)
    partner_id = fields.Many2one("res.partner", string="Contact", readonly=True)
    call_id = fields.Many2one(
        "call.archive.call", string="Call", readonly=True, ondelete="set null",
        help="The call of the call log that ended in this voicemail, when "
             "the softphone logged it.")
    audio = fields.Binary(string="Audio", attachment=True, readonly=True)
    audio_filename = fields.Char(readonly=True)
    heard = fields.Boolean(string="Heard", default=False, readonly=True, index=True)
    heard_date = fields.Datetime(string="Heard on", readonly=True)
    active = fields.Boolean(default=True)
    pbx_folder = fields.Char(
        string="PBX folder", readonly=True, default="INBOX",
        help="Folder of the PBX copy: INBOX (new), Old (heard), or empty "
             "once removed from the PBX.")
    pbx_sync_error = fields.Char(
        string="PBX sync error", readonly=True,
        help="Last refusal of the PBX when Odoo asked it to move or remove "
             "its copy. Empty when everything is in step.")
    # Le texte du message. Rempli par un moteur de transcription (le
    # pont bf_softphone_speech) ; sans lui, l'état reste « none » et le
    # panneau n'affiche rien de plus qu'avant.
    transcript = fields.Text(string="Transcript", readonly=True)
    transcript_state = fields.Selection(
        [("none", "Not transcribed"), ("pending", "Transcribing"),
         ("done", "Transcribed"), ("failed", "Transcription failed")],
        string="Transcription", default="none", readonly=True, index=True)

    _sql_constraints = [
        ("mailbox_msg_uniq", "unique(mailbox, msg_id)",
         "This voicemail message is already in Odoo."),
    ]

    @api.depends("caller_name", "caller_number", "partner_id", "date")
    def _compute_display_name(self):
        for rec in self:
            who = (rec.partner_id.name or rec.caller_name or rec.caller_number
                   or self.env._("Unknown caller"))
            rec.display_name = who

    # ------------------------------------------------------------------
    # Arrivée depuis le PBX
    # ------------------------------------------------------------------
    @api.private
    @api.model
    def _pbx_ingest(self, *, mailbox, msg_id, origtime, callerid="", duration=0,
                    folder="INBOX", audio=None):
        """Range un message poussé par le PBX. Rend ``(message, créé)``.

        Idempotent sur ``(mailbox, msg_id)`` : le script de l'hôte peut
        repousser sans crainte. Un message déjà connu et vu dans ``Old`` sur
        le PBX (écouté au *97) passe à « écouté » ici aussi.
        """
        mailbox = str(mailbox or "").strip()
        msg_id = str(msg_id or "").strip()
        # ASCII seulement : ``isalnum()`` laissait passer des chiffres arabes.
        if not (re.fullmatch(r"[A-Za-z0-9]{1,16}", mailbox)
                and re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", msg_id)):
            raise UserError(self.env._("Invalid voicemail identifier."))
        folder = "Old" if str(folder or "").strip().lower() == "old" else "INBOX"
        Voicemail = self.sudo().with_context(active_test=False)
        existing = Voicemail.search(
            [("mailbox", "=", mailbox), ("msg_id", "=", msg_id)], limit=1)
        if existing:
            vals = {}
            if existing.pbx_folder != folder and existing.pbx_folder:
                vals["pbx_folder"] = folder
            if folder == "Old" and not existing.heard:
                vals.update(heard=True, heard_date=fields.Datetime.now())
            if vals:
                existing.write(vals)
                existing._notify_unheard()
            return existing, False

        # ``audio`` arrive en base64 (valeur d'un champ Binary).
        if not audio:
            raise UserError(self.env._("The voicemail audio is missing."))
        if len(audio) * 3 // 4 > VOICEMAIL_MAX_BYTES:
            raise UserError(self.env._("The voicemail audio is too large."))
        try:
            entete = base64.b64decode(audio[:16])
        except (binascii.Error, ValueError):
            entete = b""
        if entete[:4] != b"RIFF" or entete[8:12] != b"WAVE":
            raise UserError(self.env._("The voicemail audio must be a WAV file."))
        # origtime : secondes UTC depuis l'époque (fichier .txt d'Asterisk).
        # Une valeur absente ou absurde prend l'heure d'arrivée.
        try:
            when = datetime.fromtimestamp(int(origtime), tz=timezone.utc).replace(tzinfo=None)
            if when.year < 2020:
                raise ValueError(origtime)
        except (TypeError, ValueError, OverflowError, OSError):
            when = fields.Datetime.now()
        name, number = parse_callerid(callerid)
        user = self.env["res.users"].sudo().search(
            [("sip_extension", "=", mailbox), ("active", "=", True)], limit=1)
        if not user:
            # Sans usager, le message ne serait compté ni annoncé à personne et
            # resterait lisible des seuls gestionnaires. Le script de l'hôte
            # compte ce refus et prévient par ntfy ; le message reste au PBX.
            raise UserError(self.env._("No active user carries this extension."))
        try:
            seconds = max(0, min(int(float(duration or 0)), 86400))
        except (TypeError, ValueError, OverflowError):
            seconds = 0
        partner = self._match_partner(number)
        vals = {
            "user_id": user.id or False,
            "mailbox": mailbox,
            "msg_id": msg_id,
            "date": when,
            "duration": seconds,
            "caller_number": number,
            "caller_name": name,
            "partner_id": partner.id or False,
            "audio": audio,
            "audio_filename": "voicemail-%s-%s.wav" % (
                mailbox, when.strftime("%Y%m%d-%H%M%S")),
            "pbx_folder": folder,
            "heard": folder == "Old",
            "heard_date": fields.Datetime.now() if folder == "Old" else False,
        }
        vals["call_id"] = self._match_call(user, number, when).id or False
        record = Voicemail.create(vals)
        record._softphone_after_ingest()
        record._notify_unheard()
        return record, True

    def _softphone_after_ingest(self):
        """Crochet : un message neuf vient d'arriver du PBX. Le pont de
        transcription s'y branche ; ici, rien. ⚠️ Rien de lent : c'est la
        requête du script de l'hôte qui attend."""
        return True

    @api.model
    def _match_partner(self, number):
        """Le contact qui porte ce numéro (10 derniers chiffres), ou rien."""
        if not number:
            return self.env["res.partner"]
        digits = re.sub(r"\D", "", number)
        if len(digits) < 10:
            return self.env["res.partner"]
        tail = digits[-10:]
        # ⚠️ Les numéros de contact sont saisis avec espaces et tirets : on
        # compare d'abord la forme normalisée du fil SMS, puis le numéro
        # assaini d'Odoo quand le module qui le calcule est là, puis le brut.
        Thread = self.env["sms.archive.thread"].sudo().with_context(active_test=False)
        thread = Thread.search([("phone_normalized", "like", "%" + tail)], limit=1)
        if thread.partner_id:
            return thread.partner_id
        Partner = self.env["res.partner"].sudo()
        if "phone_sanitized" in Partner._fields:
            found = Partner.search([("phone_sanitized", "like", "%" + tail)], limit=1)
            if found:
                return found
        return Partner.search(
            ["|", ("phone", "ilike", tail), ("mobile", "ilike", tail)], limit=1)

    @api.model
    def _match_call(self, user, number, when):
        """L'appel du journal qui a fini dans la boîte, si le softphone l'a
        journalisé : même usager, même numéro, quelques minutes avant."""
        if not (user and number and when):
            return self.env["call.archive.call"]
        tail = re.sub(r"\D", "", number)[-10:]
        if len(tail) < 10:
            return self.env["call.archive.call"]
        return self.env["call.archive.call"].sudo().search([
            ("owner_id", "=", user.id),
            ("call_type", "in", ("missed", "incoming")),
            ("thread_id.phone_normalized", "like", "%" + tail),
            ("date", ">=", when - timedelta(minutes=5)),
            ("date", "<=", when + timedelta(minutes=1)),
        ], order="date desc", limit=1)

    # ------------------------------------------------------------------
    # Compteur et bus
    # ------------------------------------------------------------------
    @api.model
    def _unheard_count(self, user):
        return self.sudo().search_count(
            [("user_id", "=", user.id), ("heard", "=", False)])

    def _notify_unheard(self):
        for user in self.mapped("user_id"):
            try:
                self.env["bus.bus"].sudo()._sendone(
                    user.partner_id, VOICEMAIL_CHANNEL,
                    {"unheard": self._unheard_count(user)})
            except Exception:
                _logger.warning("Messagerie : avis bus en échec pour %s",
                                user.login, exc_info=True)

    # ------------------------------------------------------------------
    # Gestes de l'usager
    # ------------------------------------------------------------------
    def _check_owner(self):
        """Un usager n'agit que sur ses propres messages (règle de lecture
        appliquée, puis propriétaire vérifié) ; le gestionnaire sur tous."""
        self.check_access("read")
        if self.env.user.has_group("bf_softphone.group_softphone_manager"):
            return
        if any(rec.user_id != self.env.user for rec in self):
            raise AccessError(self.env._("This voicemail is not yours."))

    def action_mark_heard(self):
        """Écouté : marqué ici, et la copie du PBX passe dans ``Old``."""
        self._check_owner()
        todo = self.sudo().filtered(lambda r: not r.heard)
        if not todo:
            return True
        todo.write({"heard": True, "heard_date": fields.Datetime.now()})
        for rec in todo.filtered(lambda r: r.pbx_folder == "INBOX"):
            rec._pbx_move("INBOX", "Old")
        todo._notify_unheard()
        return True

    def action_mark_unheard(self):
        self._check_owner()
        todo = self.sudo().filtered("heard")
        if not todo:
            return True
        todo.write({"heard": False, "heard_date": False})
        for rec in todo.filtered(lambda r: r.pbx_folder == "Old"):
            rec._pbx_move("Old", "INBOX")
        todo._notify_unheard()
        return True

    def action_discard(self):
        """Retiré : archivé ici (l'audio reste), effacé sur le PBX."""
        self._check_owner()
        todo = self.sudo()
        for rec in todo.filtered("pbx_folder"):
            rec._pbx_remove()
        todo.write({"active": False, "heard": True,
                    "heard_date": fields.Datetime.now()})
        todo._notify_unheard()
        return True

    # ------------------------------------------------------------------
    # PBX (AMI)
    # ------------------------------------------------------------------
    def _pbx_move(self, folder, to_folder):
        self.ensure_one()
        ok, message = self.env["bf.softphone.ami"].sudo().voicemail_move(
            context=VM_CONTEXT, mailbox=self.mailbox, folder=folder,
            msg_id=self.msg_id, to_folder=to_folder)
        self.sudo().write({
            "pbx_folder": to_folder if ok else self.pbx_folder,
            "pbx_sync_error": False if ok else (message or "refused")[:200],
        })
        return ok

    def _pbx_remove(self):
        self.ensure_one()
        ok, message = self.env["bf.softphone.ami"].sudo().voicemail_remove(
            context=VM_CONTEXT, mailbox=self.mailbox, folder=self.pbx_folder,
            msg_id=self.msg_id)
        self.sudo().write({
            "pbx_folder": False if ok else self.pbx_folder,
            "pbx_sync_error": False if ok else (message or "refused")[:200],
        })
        return ok
