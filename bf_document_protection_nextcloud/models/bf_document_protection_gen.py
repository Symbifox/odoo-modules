"""The deposits on Nextcloud that do not go through Odoo.

Gen's tools (the TentaClaude MCP server: ``nc_write_file``, the document and
meeting exports) write on the tenant's Nextcloud with their own WebDAV
client. Before writing, they ask here what they may deposit: the bytes as
they are, a copy locked with the mandate's password, or nothing. The
password never leaves Odoo: only the locked copy does.
"""

import base64
import binascii
import json
import posixpath
import time

from odoo import api, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import consteq
from odoo.tools.misc import hmac as odoo_hmac

# The text renderings of a protected mandate's document that are not
# deposited at all (
# 2026-12-10): the registry export's list.
GENERATED_TEXT = (".html", ".htm", ".xhtml", ".mhtml", ".mht", ".json")
# A file of a protected mandate larger than this is refused, not read.
MAX_DEPOSIT_BYTES = 32 * 1024 * 1024
# A note token is good for this long after the guard gave it.
NOTE_TOKEN_TTL = 3600
_NOTE_SCOPE = "bf_document_protection_nextcloud.gen_deposit_note"


class BfDocumentProtection(models.AbstractModel):
    _inherit = "bf.document.protection"

    def _bf_nc_gen_refusal(self, message):
        return {"action": "refuse", "message": message}

    def _bf_nc_gen_source(self, res_model, res_id):
        """The source record when the caller may read it, ``False`` when
        none was named, ``None`` when it is unknown, missing or unreadable:
        the three answer alike, nothing is said about a record one may not
        see."""
        if not res_model and not res_id:
            return False
        if (
            not isinstance(res_model, str)
            or res_model not in self.env
            or not isinstance(res_id, int)
            or isinstance(res_id, bool)
        ):
            return None
        source = self.env[res_model].browse(res_id).exists()
        if not source:
            return None
        try:
            source.check_access("read")
        except AccessError:
            return None
        return source

    @api.model
    def bf_nc_guard_deposit(
        self,
        path,
        content_b64=False,
        res_model=False,
        res_id=False,
        mimetype=False,
        generated=False,
    ):
        """What a tool outside Odoo may deposit on Nextcloud at ``path``.

        ``content_b64`` is the file (base64), ``False`` when the caller found
        it too large to send; ``res_model``/``res_id`` name the record the
        file was made from, if any (a meeting record, a knowledge matrix).
        ``generated``: the tool made the file itself (a meeting record or
        agenda in Markdown or ODT): any file but a PDF is then refused for a
        protected mandate, as HTML and JSON (
        2026-12-12).
        The record's mandate decides, else the protected mandate whose
        Nextcloud folder holds ``path`` (``_bf_nc_folder_mandate``), as for
        Odoo's own deposits. Returns a dict:

        - ``{"action": "deposit"}``: deposit the bytes as they are (no
          protected mandate, an encrypted PDF, a type that protects nothing);
        - the same with ``"note"``: deposit them as they are (not a PDF, a
          signed PDF), then hand the token to ``bf_nc_note_deposit``;
        - ``{"action": "protected", "content": <base64>}``: deposit these
          bytes instead, the PDF locked with the mandate's password;
        - ``{"action": "refuse", "message": ...}``: deposit nothing.

        Internal users only, and the caller must be able to read the record
        and the mandate: a protected mandate's password is never applied for
        someone who cannot see it. Nothing is written here."""
        if not self.env.user._is_internal():
            raise AccessError(
                self.env._("Only internal users can deposit files on Nextcloud.")
            )
        if not isinstance(path, str) or not path.strip() or path.rstrip().endswith("/"):
            return self._bf_nc_gen_refusal(
                self.env._("No file name to deposit on Nextcloud.")
            )
        try:
            source = self._bf_nc_gen_source(res_model, res_id)
            if source is None:
                return self._bf_nc_gen_refusal(
                    self.env._("Unknown source record: nothing was deposited.")
                )
            record = self._bf_nc_protected_record(source) if source else None
            folder = self._bf_nc_folder_mandate(path)
            if record and folder and not self._bf_nc_same_protection(record, folder):
                # A protected mandate's document in another protected
                # mandate's folder: nobody should receive a document under
                # another client's password or name.
                return self._bf_nc_gen_refusal(
                    self.env._(
                        "This file belongs to a protected mandate, but this Nextcloud "
                        "folder belongs to another one. Nothing was deposited."
                    )
                )
            target = record or folder
            if not target:
                return {"action": "deposit"}
            return self._bf_nc_gen_decide(
                target, path.strip(), content_b64, mimetype, generated is True
            )
        except AccessError:
            raise
        except UserError as error:
            return self._bf_nc_gen_refusal(str(error.args[0] if error.args else error))

    def _bf_nc_same_protection(self, record, folder):
        """Whether ``record`` (of a protected mandate) and the protected
        mandate ``folder`` deposit under the same mandate, or the same type
        and password (projects of one client sharing its folder)."""
        mandate = self._bf_nc_mandate(record)
        if mandate == folder:
            return True
        mine, theirs = self._bf_nc_plan(record), self._bf_nc_plan(folder)
        if not (mine and mine[2] and theirs and theirs[2]):
            # Without a password, a copy is readable by whoever holds the
            # folder: only the same mandate may deposit there.
            return False
        return (mine[1].id, mine[2]) == (theirs[1].id, theirs[2])

    def _bf_nc_gen_decide(self, target, path, content_b64, mimetype, generated=False):
        """The answer for a file of the protected ``target`` (a record or a
        project). Raises ``UserError`` to refuse, naming the file."""
        if target._name == "project.project":
            mandate = target
        else:
            mandate = self._bf_nc_mandate(target)
        try:
            self.env["project.project"].browse(mandate.ids).check_access("read")
        except AccessError:
            return self._bf_nc_gen_refusal(
                self.env._(
                    "This deposit was refused: nothing was deposited on Nextcloud."
                )
            )
        plan = self._bf_nc_plan(target)
        if not plan:
            # The type protects nothing: Odoo's own deposits leave these
            # files as they are, so does this one.
            return {"action": "deposit"}
        name = posixpath.basename(path)
        too_large = self.env._(
            "“%(file)s” is too large to be protected. "
            "It was not deposited on Nextcloud.",
            file=name,
        )
        if not isinstance(content_b64, str):
            # ``False``: the caller did not send it (too large).
            return self._bf_nc_gen_refusal(too_large)
        if len(content_b64) > (MAX_DEPOSIT_BYTES // 3 + 1) * 4:
            return self._bf_nc_gen_refusal(too_large)
        try:
            content = base64.b64decode(content_b64, validate=True)
        except (binascii.Error, ValueError):
            return self._bf_nc_gen_refusal(
                self.env._("The file could not be read: nothing was deposited.")
            )
        mimetype = mimetype if isinstance(mimetype, str) else ""
        state, out = self._bf_nc_protect_file(name, content, mimetype, plan)
        if state == "protected":
            # ``password``: whether the copy opens only with a password (the
            # type encrypts), never the password itself. The caller checks it.
            return {
                "action": "protected",
                "content": base64.b64encode(out).decode(),
                "password": bool(plan[2]),
            }
        # « a.html. » or « a.html  » is still an HTML page once downloaded.
        extension = posixpath.splitext(name.rstrip(". "))[1].lower()
        if state == "not_pdf" and (generated or extension in GENERATED_TEXT):
            return self._bf_nc_gen_refusal(
                self.env._(
                    "“%(file)s” is a text rendering of a protected mandate's document: "
                    "it is not deposited on Nextcloud. Deposit the PDF instead.",
                    file=name,
                )
            )
        if state in ("not_pdf", "signed"):
            noted = target if hasattr(target, "_message_log") else mandate
            token = self._bf_nc_gen_note_token(noted, name, state)
            return {"action": "deposit", "note": token}
        return {"action": "deposit"}

    def _bf_nc_gen_sign(self, data):
        secret = self.env["ir.config_parameter"].sudo().get_param("database.secret", "")
        if not secret:
            raise UserError(
                self.env._(
                    "The database has no secret: nothing is deposited on Nextcloud."
                )
            )
        return odoo_hmac(self.env(su=True), _NOTE_SCOPE, data)

    def _bf_nc_gen_note_token(self, record, name, state):
        payload = {
            "u": self.env.uid,
            "m": record._name,
            "i": record.id,
            "n": name,
            "s": state,
            "t": int(time.time()),
        }
        data = base64.urlsafe_b64encode(
            json.dumps(payload, sort_keys=True).encode()
        ).decode()
        return f"{data}.{self._bf_nc_gen_sign(data)}"

    @api.model
    def bf_nc_note_deposit(self, token):
        """The internal note that names a file a tool deposited as it is,
        written once the deposit is done. ``token`` comes from
        ``bf_nc_guard_deposit``, for the same user, within the hour: nobody
        writes another note through here."""
        if not self.env.user._is_internal():
            raise AccessError(
                self.env._("Only internal users can deposit files on Nextcloud.")
            )
        if not isinstance(token, str) or token.count(".") != 1:
            raise UserError(self.env._("Invalid deposit note."))
        data, signature = token.split(".")
        if not consteq(signature, self._bf_nc_gen_sign(data)):
            raise UserError(self.env._("Invalid deposit note."))
        payload = json.loads(base64.urlsafe_b64decode(data.encode()))
        if (
            payload.get("u") != self.env.uid
            or time.time() - payload.get("t", 0) > NOTE_TOKEN_TTL
        ):
            raise UserError(self.env._("Invalid deposit note."))
        record = self.env[payload["m"]].sudo().browse(payload["i"]).exists()
        if record:
            self._bf_nc_note(record, [(payload["n"], payload["s"])])
        return True
