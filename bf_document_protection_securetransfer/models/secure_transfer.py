import json

from markupsafe import Markup

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import email_normalize, hmac as odoo_hmac

from odoo.addons.bf_document_protection.models.pdf_tools import pdf_state, rewritten
from odoo.addons.bf_securetransfer.models import sms, zk

MANAGER = "project.group_project_manager"
ST_USER = "bf_securetransfer.group_securetransfer_user"


class SecureTransfer(models.Model):
    _inherit = "secure.transfer"

    bf_doc_project_id = fields.Many2one(
        "project.project",
        string="Mandate",
        readonly=True,
        index="btree_not_null",
        ondelete="set null",
        help="The project this transfer is sent for. When its documents are "
        "protected, the PDFs of the transfer leave encrypted with its password.",
    )
    bf_doc_protected = fields.Boolean(
        string="Protected mandate", compute="_compute_bf_doc_protected"
    )
    bf_doc_password_delivery = fields.Boolean(
        string="Password delivery",
        readonly=True,
        copy=False,
        help="Prepared by Odoo when the mandate was protected or its password "
        "renewed: carries the password to the client, in a message that opens "
        "once. It leaves only when someone sends it.",
    )

    @api.depends("bf_doc_project_id")
    def _compute_bf_doc_protected(self):
        # Lu en sudo : le champ du projet est réservé aux gestionnaires de
        # projet, et l'opérateur d'un transfert doit savoir ce qui s'applique.
        for rec in self:
            rec.bf_doc_protected = bool(rec.sudo().bf_doc_project_id.bf_doc_protected)

    # ------------------------------------------------------------------ files
    def _bf_doc_mandate(self):
        """Le mandat protégé de ce transfert (en sudo), ou un projet vide."""
        self.ensure_one()
        project = self.sudo().bf_doc_project_id
        return project if project.bf_doc_protected else project.browse()

    def _bf_doc_plan(self, project):
        """``(projects, type, password)`` pour ce mandat, ou ``None`` quand le
        type ne demande rien. Lève quand aucun type ne reste pour dire comment
        protéger un mandat protégé (refuser plutôt que livrer en clair)."""
        doc_type = self.env["bf.document.protection.type"].sudo()._for_secure_transfers()
        return self.env["bf.document.protection"]._plan(project, doc_type, required=True)

    def _bf_doc_digest(self, plan):
        projects, doc_type, password = plan
        return odoo_hmac(
            self.env(su=True),
            "bf_document_protection_securetransfer",
            "%s:%s:%s" % (projects.id, doc_type.id, password or ""),
        )

    def _bf_doc_refused(self, filename):
        return UserError(
            self.env._(
                "The PDF “%(file)s” could not be protected with the mandate's "
                "password. It was not added to the transfer.",
                file=filename,
            )
        )

    def _backend_add_file(self, filename, data):
        """Sous un mandat protégé, un PDF entre dans le transfert chiffré au
        mot de passe du mandat, selon le type « Transfert sécurisé ». Mêmes
        règles que les pièces jointes des courriels : un PDF déjà
        chiffré, un PDF signé et un fichier qui n'est pas un PDF passent tels
        quels ; un PDF illisible est refusé."""
        self.ensure_one()
        project = self._bf_doc_mandate()
        if not project:
            return super()._backend_add_file(filename, data)
        state, clear = pdf_state(data, filename)
        vals = {"bf_doc_project_id": project.id}
        if state == "unreadable":
            raise self._bf_doc_refused(filename)
        # Dans le doute, refuser : un PDF sous un autre nom (« contrat.txt »)
        # passerait en clair, la règle des pièces jointes suivant le nom. Les archives
        # restent hors du doute (leurs octets ne sont jamais remplacés).
        if state == "not_pdf" and b"%PDF-" in (data or b"")[:1024] \
                and data[:4] != b"PK\x03\x04" and data[257:262] != b"ustar":
            raise UserError(
                self.env._(
                    "The file “%s” is a PDF under another name: under a protected "
                    "mandate, it would leave in clear. Rename it with a .pdf "
                    "extension, so that it leaves protected.",
                    filename,
                )
            )
        if state == "pdf":
            plan = self._bf_doc_plan(project)
            if plan:
                protection = self.env["bf.document.protection"]
                try:
                    data = protection._protect(clear, plan)
                except UserError as error:
                    # Un PDF que pyHanko lit sans pouvoir le réécrire : une
                    # réécriture tolérante d'abord, puis on renonce.
                    second = rewritten(clear)
                    if second is None:
                        raise self._bf_doc_refused(filename) from error
                    try:
                        data = protection._protect(second, plan)
                    except UserError as again:
                        raise self._bf_doc_refused(filename) from again
                vals.update(
                    bf_doc_state="protected",
                    bf_doc_type_id=plan[1].id,
                    bf_doc_password_digest=self._bf_doc_digest(plan),
                )
            else:
                vals["bf_doc_state"] = "not_required"
        else:
            vals["bf_doc_state"] = state
        rec_file = super()._backend_add_file(filename, data)
        rec_file.sudo().write(vals)
        return rec_file

    def _bf_doc_check_files(self):
        """Avant que le lien parte : sous un mandat protégé, chaque fichier a
        été vu par le pont, pour CE mandat, au mot de passe et au type
        courants. Un mot de passe renouvelé, un type changé ou un fichier
        entré par un autre chemin depuis : on refuse plutôt que livrer un
        fichier en clair, ou sous un mot de passe que le client n'a plus."""
        self.ensure_one()
        project = self._bf_doc_mandate()
        if not project:
            return
        files = self.sudo().file_ids
        if not files:
            return
        plan = self._bf_doc_plan(project)
        digest = plan and self._bf_doc_digest(plan)
        for f in files:
            state = f.bf_doc_state
            ok = f.bf_doc_project_id == project and (
                state in ("encrypted", "signed", "not_pdf")
                or (state == "not_required" and not plan)
                or (
                    state == "protected"
                    and plan
                    and f.bf_doc_type_id == plan[1]
                    and f.bf_doc_password_digest == digest
                )
            )
            if not ok:
                raise UserError(
                    self.env._(
                        "The file “%(file)s” was not protected with the current "
                        "password of the mandate “%(mandate)s” (the password or "
                        "the document type changed since, or the file came in "
                        "another way). Remove it and attach it again.",
                        file=f.filename,
                        mandate=project.display_name,
                    )
                )

    def _activate(self):
        self.ensure_one()
        self._bf_doc_check_files()
        return super()._activate()

    def _stamped_download_bytes(self, file, ip=None, actor=None):
        """Le filigrane de la marque ne touche ni un PDF chiffré (il ne
        l'ouvrirait pas) ni un PDF signé (il briserait la signature)."""
        if file.bf_doc_state in ("protected", "encrypted", "signed"):
            return None
        return super()._stamped_download_bytes(file, ip=ip, actor=actor)

    # ------------------------------------------------------------------ password delivery
    # ⚠ Les deux surcharges ci-dessous lisent le drapeau en sudo : le socle
    # fait passer son contrôle de groupe AVANT toute lecture de la fiche, pour
    # qu'un compte sans droit reçoive un refus lisible et pas une erreur de
    # droits (essai `test_un_compte_sans_le_groupe_ne_touche_a_rien`).
    def action_add_file(self):
        for rec in self:
            if rec.sudo().bf_doc_password_delivery:
                raise UserError(
                    self.env._("A password delivery carries a message only, never a file.")
                )
        return super().action_add_file()

    def action_send_now(self):
        self.ensure_one()
        if self.sudo().bf_doc_password_delivery:
            self._bf_doc_send_password_delivery()
            return {
                "type": "ir.actions.act_window",
                "name": self.env._("Secure transfer"),
                "res_model": self._name,
                "res_id": self.id,
                "view_mode": "form",
                "target": "current",
            }
        return super().action_send_now()

    def action_bf_doc_cancel_password_delivery(self):
        self._bf_doc_check_delivery_rights()
        for rec in self:
            rec._bf_doc_cancel_delivery(
                self.env._("Canceled by %(login)s", login=self.env.user.login)
            )
        return True

    def _bf_doc_check_delivery_rights(self):
        user = self.env.user
        if not (user.has_group(MANAGER) and user.has_group(ST_USER)):
            raise AccessError(
                self.env._(
                    "Only project managers who use secure transfers can send or "
                    "cancel a mandate's password delivery."
                )
            )

    def _bf_doc_cancel_delivery(self, reason):
        self.ensure_one()
        rec = self.sudo()
        if rec.state != "draft" or not rec.bf_doc_password_delivery:
            return
        rec.state = "cancelled"
        # Une note au fil, pas une entrée du journal chaîné : ce brouillon n'a
        # jamais eu de lien, et le journal n'accepte pas de valeur neuve venue
        # d'un pont (règle du socle).
        rec._message_log(body=reason)

    @api.model
    def _bf_doc_brand(self, company=None):
        """La marque d'une remise : la marque par défaut de l'envoi, comme
        l'assistant, jamais une page de dépôt. En multi-société, celle de la
        société du mandat d'abord : le client d'une société ne reçoit pas un
        courriel à l'identité d'une autre."""
        Brand = self.env["secure.transfer.brand"].sudo()
        base = [("active", "=", True), ("fixed_recipient", "=", False)]
        domains = []
        if company:
            mine = base + [("company_id", "=", company.id)]
            domains += [mine + [("is_default", "=", True)], mine]
        domains += [base + [("is_default", "=", True)], base]
        for domain in domains:
            brand = Brand.search(domain, limit=1)
            if brand:
                return brand
        return Brand

    @api.model
    def _bf_doc_locale(self, partner):
        return "en_CA" if (partner.lang or "").startswith("en") else "fr_CA"

    @api.model
    def _bf_doc_otp_vals(self, partner, email):
        """Le code du destinataire part par SMS quand c'est possible : le
        courriel porte la clé du message, le code arrive alors par un autre
        canal."""
        phone = sms.normalize_na(partner.mobile or partner.phone or "")
        if phone and sms.configured(self.env):
            return {
                "recipient_otp_channel": "sms",
                "recipient_sms_map": json.dumps({email: phone}),
            }
        return {"recipient_otp_channel": "email", "recipient_sms_map": False}

    def _bf_doc_send_password_delivery(self):
        """Envoyer la remise d'un clic : le texte (mot de passe courant du
        mandat) est composé ICI, dans la langue du destinataire, chiffré par
        le serveur, et seul le chiffré est écrit. La clé ne vit que le temps
        de l'envoi, dans le contexte (voir le README : ce que la connaissance
        nulle protège, et ce qu'elle ne protège pas, pour ce message-là)."""
        self.ensure_one()
        self._bf_doc_check_delivery_rights()
        rec = self.sudo()
        rec._lock_row()
        if rec.state != "draft" or not rec.bf_doc_password_delivery:
            raise UserError(self.env._("This password delivery was already sent or canceled."))
        project = rec.bf_doc_project_id
        if not project:
            raise UserError(self.env._("This password delivery has lost its mandate."))
        # Les droits de la personne qui envoie, pas ceux du superusager.
        self.env["project.project"].browse(project.id).check_access("read")
        if not project.bf_doc_protected:
            raise UserError(
                self.env._("The mandate “%s” is no longer protected.", project.display_name)
            )
        partner = project.partner_id
        email = email_normalize(partner.email or "")
        if not email:
            raise UserError(
                self.env._(
                    "The client contact of “%s” has no valid email address.",
                    project.display_name,
                )
            )
        # L'adresse que le gestionnaire a vue sur la remise préparée, et pas
        # une autre : si le contact client a changé d'adresse depuis, refuser.
        prepared = email_normalize(rec.recipient_emails or "")
        if prepared != email:
            raise UserError(
                self.env._(
                    "The client contact of “%(mandate)s” changed address since "
                    "this delivery was prepared (%(old)s, now %(new)s): cancel "
                    "it and prepare a new one.",
                    mandate=project.display_name,
                    old=rec.recipient_emails or "-",
                    new=email,
                )
            )
        user = self.env.user
        sender = email_normalize(user.email or "")
        if not sender:
            raise UserError(
                self.env._(
                    "Your account has no email address, so a secure transfer "
                    "cannot be sent in your name."
                )
            )
        brand = rec.brand_id
        if not brand.active or brand.fixed_recipient:
            brand = self._bf_doc_brand(project.company_id)
        if not brand:
            raise UserError(self.env._("No brand of secure transfer can send this message."))
        if not brand._sender_allowed(sender):
            raise UserError(
                self.env._(
                    "“%(brand)s” does not allow sends from %(email)s.",
                    brand=brand.display_name,
                    email=sender,
                )
            )
        if not brand._recipient_allowed(email):
            raise UserError(
                self.env._(
                    "“%(brand)s” does not allow sending to %(email)s.",
                    brand=brand.display_name,
                    email=email,
                )
            )
        rec._check_sender_quota(sender, exclude_id=rec.id)
        lang = partner.lang or self.env.lang
        ciphertext, key = zk.seal(project._bf_doc_password_text(lang))
        vals = {
            "brand_id": brand.id,
            "sender_name": user.name or "",
            "sender_email": sender,
            "operator_id": user.id,
            "recipient_emails": email,
            "subject": project.with_context(lang=lang).env._("Information for your file"),
            "message": "",
            "message_zk": True,
            "message_ciphertext": ciphertext,
            "zk_delivery": "email",
            "read_once": True,
            "force_recipient_otp": True,
            "audience_mode": "declared",
            "locale": self._bf_doc_locale(partner),
        }
        vals.update(self._bf_doc_otp_vals(partner, email))
        rec.write(vals)
        rec.with_context(st_zk_key=key)._activate()
        del key
        channel = (
            self.env._("by SMS") if vals["recipient_otp_channel"] == "sms" else self.env._("by email")
        )
        project._message_log(
            body=Markup(
                self.env._(
                    "Password of the mandate sent securely to %(email)s by "
                    "%(user)s (%(transfer)s): the message opens once, after a "
                    "code sent %(channel)s."
                )
            )
            % {
                "email": email,
                "user": user.name,
                "transfer": rec.name,
                "channel": channel,
            },
        )
        return True
