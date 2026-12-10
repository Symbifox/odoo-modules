import hashlib
import hmac
import html
import re
from urllib.parse import parse_qs, unquote, urlsplit

from markupsafe import Markup

from odoo import fields, models, tools
from odoo.exceptions import UserError
from odoo.tools import consteq

from .bf_document_protection_type import MANDATE_MODELS
from .pdf_tools import pdf_state, rendering_is_open, rewritten

# A link to a file served by Odoo, in an e-mail body: every form the core
# recognises (/web/content/<id>, /web/content/<id>/<name>,
# /web/content/ir.attachment/<id>/datas, /web/content?id=<id>…, /web/image…).
# One character class per part, nothing nested: linear on any body.
_LINK = re.compile(r"/web/(?:content|image)(?:/[^\"'\s<>?#]*)?(?:\?[^\"'\s<>#]*)?")
_ID = re.compile(r"(\d+)(?:-[0-9a-f]+)?")


# At most this many links of a body are looked at: a body is written by
# whoever writes to the record, an outsider included.
_MAX_LINKS = 50
_HOST = re.compile(r"(?:https?:)?//([^/\"'\s<>]+)$", re.IGNORECASE)


def _parse_link(link):
    """``(attachment id, access token)`` of a link, or ``(None, None)``."""
    parts = urlsplit(html.unescape(link))
    segments = [unquote(s) for s in parts.path.split("/")[3:] if s]
    query = parse_qs(parts.query)
    token = query.get("access_token", [None])[0]
    if segments and segments[0] == "ir.attachment":
        candidate = segments[1] if len(segments) > 1 else ""
    elif segments:
        candidate = segments[0]
    elif query.get("model", ["ir.attachment"])[0] == "ir.attachment":
        candidate = query.get("id", [""])[0]
    else:
        return None, None
    match = _ID.fullmatch(candidate)
    return (int(match.group(1)) if match else None), token


def _left_in_clear(env):
    """Files left in clear by the e-mails prepared in this transaction, by
    e-mail id, for the note written once they have left."""
    cache = getattr(env.cr, "cache", None)
    if cache is None:
        return {}
    return cache.setdefault("bf_document_protection.left_in_clear", {})


class MailMessage(models.Model):
    _inherit = "mail.message"

    bf_doc_unprotected_noted = fields.Boolean(string="Unprotected files noted", copy=False)


class MailMail(models.Model):
    _inherit = "mail.mail"

    def _bf_doc_mandate_record(self):
        """The project or task this e-mail leaves from, when its mandate is
        protected; else ``None``.

        Only e-mails of a project or a task: purchase orders and products
        carry a project too, and a supplier must never receive a client's
        password (same list as the reports)."""
        self.ensure_one()
        if self.model not in MANDATE_MODELS or not self.res_id or rendering_is_open():
            return None
        record = self.env[self.model].sudo().browse(self.res_id).exists()
        if not record:
            return None
        mandate = self.env["bf.document.protection"]._mandate_of(record)
        return record if mandate.bf_doc_protected else None

    def _bf_doc_linked_attachments(self, body):
        """The files the links of ``body`` serve, which this e-mail may hand
        out, by id: its own attachments, and files whose link already carries
        their valid token (it would serve them in clear without the hook).
        Any other link is left as it is: it serves nothing to whoever has no
        right to the file, and swapping it would hand out a file the author
        cannot read. Links to another server are left as well, and public
        files are not touched."""
        body = body or ""
        own = {a.id: a for a in self.attachment_ids.sudo()}
        wanted = {}
        for count, (match, _hosted) in enumerate(self._bf_doc_own_links(body)):
            if count >= _MAX_LINKS:
                break
            attachment_id, token = _parse_link(match.group(0))
            if attachment_id is not None:
                wanted.setdefault(attachment_id, set()).add(token)
        found = {}
        others = self.env["ir.attachment"].sudo().browse(
            [i for i in wanted if i not in own]
        ).exists()
        for attachment in list(own.values()) + list(others):
            if attachment.id not in wanted or attachment.public or attachment.type != "binary":
                continue
            if attachment.id in own or any(
                token and attachment.access_token and consteq(token, attachment.access_token)
                for token in wanted[attachment.id]
            ):
                found[attachment.id] = attachment
        return found

    def _bf_doc_own_hosts(self):
        """The addresses this database answers at: its base URL and the
        domains of its websites (Odoo writes the links of an e-mail with
        either), with or without « www. »."""
        urls = [self.get_base_url()]
        if "website" in self.env:
            urls += [d for d in self.env["website"].sudo().search([]).mapped("domain") if d]
        hosts = set()
        for url in urls:
            host = urlsplit(url if "//" in url else f"//{url}").netloc.lower()
            if host:
                hosts.add(host.removeprefix("www."))
        return hosts

    def _bf_doc_own_links(self, body):
        """The links of ``body`` to this database (relative, or to one of its
        own addresses), with whether they carry their host."""
        hosts = None
        for match in _LINK.finditer(body):
            host = _HOST.search(body, max(0, match.start() - 255), match.start())
            if host:
                if hosts is None:
                    hosts = self._bf_doc_own_hosts()
                if host.group(1).lower().removeprefix("www.") not in hosts:
                    continue
            yield match, bool(host)

    def _bf_doc_error(self, name):
        return UserError(
            self.env._(
                "The PDF “%(file)s” could not be protected. The e-mail was not sent.",
                file=name,
            )
        )

    def _prepare_outgoing_list(self, mail_server=False, recipients_follower_status=None):
        """Protect the PDFs an e-mail of a protected mandate carries, attached
        or reached through a link of its body (the download links Odoo writes
        for heavy attachments, or a link pasted by hand to a file the e-mail
        may hand out): the link serves a protected copy, never the original.

        Left as they are: reports already protected at printing, PDFs that
        need a password or a key to open, files that are not PDFs and PDFs
        whose signature covers the whole file and verifies (a note names the
        last two, once the e-mail is sent). When a PDF cannot be protected,
        the e-mail fails (``_send`` records the error on it) instead of
        leaving in clear."""
        results = super()._prepare_outgoing_list(
            mail_server=mail_server, recipients_follower_status=recipients_follower_status
        )
        if not results:
            return results
        body = str(results[0]["body"] or "")
        if not results[0]["attachments"] and "/web/" not in body:
            return results
        record = self._bf_doc_mandate_record()
        if not record:
            return results

        plan = []  # computed once, when a PDF needs it
        states = {}  # one reading per distinct file

        def state_of(name, content, mimetype):
            key = (hashlib.sha256(content or b"").digest(), name, mimetype)
            if key not in states:
                states[key] = pdf_state(content, name, mimetype)
            return states[key]

        def protect(name, content, mimetype=""):
            """The bytes that leave for this file, or ``None`` to send the
            original."""
            state, clear = state_of(name, content, mimetype)
            if state == "unreadable":
                raise self._bf_doc_error(name)
            if state != "pdf":
                return None
            if not plan:
                doc_type = self.env["bf.document.protection.type"].sudo()._for_mail_attachments()
                plan.append(self.env["bf.document.protection"]._plan(record, doc_type, required=True))
            if not plan[0]:
                return None
            # The watermark, if the type puts one, names the author, not the
            # user the mail queue runs as.
            protection = self.env["bf.document.protection"]
            author = self.author_id.user_ids[:1]
            if author:
                protection = protection.with_user(author).sudo()
            try:
                return protection._protect(clear, plan[0])
            except UserError as error:
                # A PDF pyHanko reads but cannot rewrite (a shifted object
                # offset): a lenient rewrite first, then give up.
                second = rewritten(clear)
                if second is None:
                    raise self._bf_doc_error(name) from error
                try:
                    return protection._protect(second, plan[0])
                except UserError as again:
                    raise self._bf_doc_error(name) from again

        files = []
        for name, content, mimetype in results[0]["attachments"]:
            files.append((name, protect(name, content, mimetype) or content, mimetype))

        swaps = {}
        for attachment in self._bf_doc_linked_attachments(body).values():
            protected = protect(attachment.name, attachment.raw, attachment.mimetype)
            if protected:
                swaps[attachment.id] = self._bf_doc_protected_copy(attachment, protected, plan[0])

        def relink(text):
            # A relative link becomes absolute: a mail client cannot open
            # « /web/content/… ».
            base = self.get_base_url().rstrip("/")
            pieces, last = [], 0
            for match, hosted in self._bf_doc_own_links(text):
                copy = swaps.get(_parse_link(match.group(0))[0])
                if copy:
                    link = f"/web/content/{copy.id}?download=1&amp;access_token={copy.access_token}"
                    pieces += [text[last : match.start()], link if hosted else base + link]
                    last = match.end()
            return "".join(pieces) + text[last:]

        for values in results:
            values["attachments"] = files
            if swaps and values["body"]:
                new_body = relink(str(values["body"]))
                values["body"] = Markup(new_body) if isinstance(values["body"], Markup) else new_body
                values["body_alternative"] = tools.html2plaintext(new_body)

        # What the note will name once the e-mail has left: the files this
        # e-mail carries (not the images of its body), read once, here.
        left = []
        for attachment in self.attachment_ids.sudo().filtered(lambda a: a.type == "binary"):
            state = state_of(attachment.name, attachment.raw, attachment.mimetype)[0]
            if state in ("not_pdf", "signed"):
                left.append((attachment.name, state))
        _left_in_clear(self.env)[self.id] = left
        return results

    def _bf_doc_protected_copy(self, attachment, protected, plan):
        """The protected copy a link serves, owned by the message (not shown
        among the record's attachments). Reused by the other e-mails of the
        message and by retries, while the file and the password stay the
        same."""
        projects, doc_type, password = plan
        # A change of the type's settings makes a new copy.
        settings = ",".join(
            str(doc_type[field])
            for field in ("encrypt", "watermark", "allow_print", "allow_copy", "allow_modify")
        )
        secret = self.env["ir.config_parameter"].sudo().get_param("database.secret", "")
        seal = hmac.new(
            secret.encode(),
            f"{attachment.checksum}:{doc_type.id}:{settings}:{password}".encode(),
            hashlib.sha256,
        ).hexdigest()[:24]
        key = f"bf_document_protection:{attachment.id}:{seal}"
        Attachment = self.env["ir.attachment"].sudo()
        copy = Attachment.search(
            [
                ("res_model", "=", "mail.message"),
                ("res_id", "=", self.mail_message_id.id),
                ("description", "=", key),
            ],
            limit=1,
        )
        if not copy:
            copy = Attachment.create(
                {
                    "name": attachment.name,
                    "raw": protected,
                    "mimetype": "application/pdf",
                    "res_model": "mail.message",
                    "res_id": self.mail_message_id.id,
                    "description": key,
                }
            )
        if not copy.access_token:
            copy.generate_access_token()
        return copy

    def _postprocess_sent_message(self, success_pids, failure_reason=False, failure_type=None):
        """Once an e-mail of a protected mandate has left, a note on the
        record names the files that left unprotected, as read when the e-mail
        was prepared: one note per message, whatever the number of e-mails
        and retries, in the author's language. Before the parent, which may
        delete the e-mail."""
        prepared = _left_in_clear(self.env)
        for mail in self.filtered(lambda m: m.state == "sent"):
            left = prepared.pop(mail.id, None)
            message = mail.mail_message_id.sudo()
            if not left or not message or message.bf_doc_unprotected_noted:
                continue
            record = mail._bf_doc_mandate_record()
            if not record:
                continue
            env = mail.with_context(lang=mail.author_id.lang or self.env.lang).env
            names = [
                env._("%(file)s (not a PDF)", file=name)
                if state == "not_pdf"
                else env._("%(file)s (signed PDF)", file=name)
                for name, state in left
            ]
            message.bf_doc_unprotected_noted = True
            # A log, not a post: notifies nobody, needs no sender address.
            record.with_context(lang=env.lang)._message_log(
                body=env._(
                    "Sent without protection with the e-mail “%(subject)s”: %(files)s.",
                    subject=mail.subject or "",
                    files=", ".join(names),
                ),
            )
        return super()._postprocess_sent_message(
            success_pids=success_pids, failure_reason=failure_reason, failure_type=failure_type
        )
