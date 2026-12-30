"""Réglages d'organisation de la gestion des courriels.

Avant 18.0.4.0.0 ce fichier portait l'unique compte IMAP global de la base.
Le pivot vers des comptes par usager (``bf.email.account``) l'a vidé, et il
n'a longtemps servi qu'à garder l'xmlid historique
``bf_email_management.action_bf_email_settings`` résolvable.

Il reprend du service en 18.0.11.1.0 pour ce qui n'appartient à personne en
particulier : l'affichage des dossiers IMAP dans la boîte de réception est
une décision d'organisation, pas une préférence d'affichage.
"""

from odoo import _, api, fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    bf_email_show_imap_folders = fields.Boolean(
        string="IMAP folders in the inbox",
        default=True,
        help="Adds the mail server's real folders under the inbox. What "
             "is shown is still rows from this database: each message "
             "keeps its Handled, Route and Add actions, and its link to "
             "the record it is filed on.\nUnticking removes the group for "
             "everyone — useful if the organization considers that "
             "browsing by server folder distracts from filing mail on "
             "records.",
    )
    bf_email_folder_cache_minutes = fields.Integer(
        string="Folder tree freshness (minutes)",
        default=60,
        help="How long the folder list fetched from the server is reused "
             "without calling it again. 0 = re-read on every display (not "
             "recommended: one IMAP round-trip per opening).",
    )

    bf_email_signature_placement = fields.Selection(
        [("brouillon", "In the draft, visible while writing"),
         ("envoi", "On send only")],
        string="Where the signature lives",
        default="brouillon",
        help="**In the draft**: the signature is written into the body as "
             "soon as the composer opens. You see it while writing, you "
             "can cut it for a short note, and the copy kept in the "
             "chatter shows the email as it was sent.\n\n**On send "
             "only**: the body stays bare and the signature is added when "
             "the email is rendered, just before the quote. Only one "
             "place adds it, so no duplicate is possible even if a "
             "sending path forgets it; in exchange, on screen and in the "
             "chatter the message looks unsigned.\n\nEither way, the "
             "recipient receives only one.",
    )

    bf_email_popup_enabled = fields.Boolean(
        string="Email arrival notice",
        default=False,
        help="Allows the notice Odoo shows when an email comes in, for "
             "the whole database. Each person then sets their own on "
             "their own IMAP accounts: transient, sticky, or "
             "none.\n\nUnticked by default, including on a database that "
             "has just received the update: nobody discovers a notice "
             "they did not ask for. The notice stays in the browser; the "
             "push to the phone is a separate transport.",
    )

    bf_email_block_remote_images = fields.Boolean(
        string="Block remote images when reading",
        default=True,
        help="An image loaded from the sender's server tells them the "
             "message was read, when, and from which IP address. The "
             "phone has always parked them; this box does the same on the "
             "desktop, with a \"Show images\" button on each "
             "message.\n\nThis is the company default: each person can "
             "choose otherwise in their Preferences, and allow senders or "
             "domains one by one.\n\n⚠️ Unlike the module's other "
             "settings, a missing key means YES: the default of a "
             "protection is the protection.",
    )

    bf_email_gen_enabled = fields.Boolean(
        string="Gen assistance in the inbox",
        default=False,
        help="Adds \"Summarize thread\" and \"Suggest a reply\" to the "
             "inbox. The text is rendered on screen and is NEVER written "
             "to the row: it goes neither into search, nor into backups, "
             "nor into the retention schedule.\n\n⚠️ Unticked by default, "
             "including after the update. Mail contains clients' personal "
             "information, and sending it to a model is a communication "
             "to a third party: it is a decision, not a display setting.",
    )

    # Plaintes de pourriel, par société.
    bf_email_complaints_enabled = fields.Boolean(
        related="company_id.bf_email_complaints_enabled", readonly=False)
    bf_email_complaint_project_id = fields.Many2one(
        related="company_id.bf_email_complaint_project_id", readonly=False)

    bf_email_dnd_enabled = fields.Boolean(
        string="Do not disturb mode",
        default=False,
        help="Allows the mode that holds notices during meetings, for the "
             "whole database. Each person then chooses what triggers it: "
             "their meetings, a manual switch with a duration, quiet "
             "hours.\n\nThe mode discards nothing and pushes nothing to "
             "the phone: whatever did not surface is delivered as a "
             "single summary on exit.\n\nUnticked by default, including "
             "on a database that has just received the update: nobody "
             "discovers a silence they did not ask for.",
    )

    # ------------------------------------------------------------------
    # ⚠️ Lecture et écriture explicites plutôt que `config_parameter`.
    #
    # `res.config.settings.set_values` appelle `set_param(clé, False)` quand
    # une case est décochée, et `ir.config_parameter.set_param` SUPPRIME la
    # rangée sur une valeur fausse. Le paramètre absent retomberait alors sur
    # le défaut du code — « 1 » — et la case ne pourrait jamais rester
    # décochée : on la décoche, on enregistre, elle revient cochée. Écrire
    # « 0 » explicitement est la seule façon de rendre le « non » persistant.
    # ------------------------------------------------------------------
    # Apparier un poste neuf en tapant son code sur un
    # appareil déjà apparié. Même mécanique que la case ci-dessous : « 0 »
    # écrit explicitement.
    bf_email_pairing_approval = fields.Boolean(
        string="Pair a new device from an already paired one",
        default=False,
        help="A new Thunderbird or phone shows a short code; typing it on an "
             "already paired device, or on the web page for a signed-in "
             "session, gives the new device its token without a password. "
             "Opens a public route that creates short-lived requests, capped "
             "per IP address.",
    )
    bf_email_extension_web_session = fields.Boolean(
        string="Open Symbifox from Thunderbird without signing in again",
        default=False,
        help="The Symbifox button in the Thunderbird toolbar opens the "
             "mailbox with the paired device's token, without a password "
             "or second factor. Any device token (Thunderbird, phone) "
             "then becomes a key to all of Symbifox: whoever copies the "
             "person's profile opens their account. Off by default. "
             "Revoking the device in \"My devices\" also closes the "
             "sessions it opened.",
    )

    @api.model
    def get_values(self):
        res = super().get_values()
        ICP = self.env["ir.config_parameter"].sudo()
        res["bf_email_show_imap_folders"] = (
            self.env["bf.email"]._inbox_imap_folders_enabled()
        )
        try:
            minutes = int(ICP.get_param("bf_email.folder_cache_minutes", 60))
        except (TypeError, ValueError):
            minutes = 60
        res["bf_email_folder_cache_minutes"] = minutes
        res["bf_email_signature_placement"] = (
            self.env["bf.email"]._signature_placement()
        )
        res["bf_email_popup_enabled"] = (
            self.env["bf.email.popup"]._instance_enabled()
        )
        res["bf_email_dnd_enabled"] = self.env["bf.dnd"]._instance_enabled()
        res["bf_email_gen_enabled"] = self.env["bf.email"]._gen_enabled()
        res["bf_email_block_remote_images"] = (
            self.env["bf.email"]._block_remote_images_enabled()
        )
        res["bf_email_extension_web_session"] = (
            self.env["bf.email.mobile.device"]._web_session_enabled()
        )
        res["bf_email_pairing_approval"] = (
            self.env["bf.email.pairing.request"]._enabled()
        )
        return res

    def set_values(self):
        super().set_values()
        ICP = self.env["ir.config_parameter"].sudo()
        ICP.set_param(
            "bf_email.show_imap_folders",
            "1" if self.bf_email_show_imap_folders else "0",
        )
        ICP.set_param(
            "bf_email.folder_cache_minutes",
            str(max(0, self.bf_email_folder_cache_minutes or 0)),
        )
        # Une Selection n'est jamais vide ici : ``set_param`` ne supprimera
        # donc pas la rangée, contrairement au piège des cases à cocher
        # documenté plus haut.
        ICP.set_param(
            "bf_email.signature_placement",
            self.bf_email_signature_placement or "brouillon",
        )
        ICP.set_param(
            "bf_email.popup_enabled",
            "1" if self.bf_email_popup_enabled else "0",
        )
        ICP.set_param(
            "bf_email.gen_enabled",
            "1" if self.bf_email_gen_enabled else "0",
        )
        ICP.set_param(
            "bf_email.block_remote_images",
            "1" if self.bf_email_block_remote_images else "0",
        )
        ICP.set_param(
            "bf_email.dnd_enabled",
            "1" if self.bf_email_dnd_enabled else "0",
        )
        ICP.set_param(
            "bf_email.extension_web_session",
            "1" if self.bf_email_extension_web_session else "0",
        )
        ICP.set_param(
            "bf_email.pairing_approval",
            "1" if self.bf_email_pairing_approval else "0",
        )

    # ------------------------------------------------------------------
    # Inscriptions d'application OAuth
    # ------------------------------------------------------------------
    # ⚠️ Un seul jeu d'identifiants par instance, comme chez Odoo : c'est
    # notre inscription qui apparaîtra dans l'écran de consentement de
    # chaque personne. La décision « la nôtre, multi-locataire, ou une par
    # client » n'est pas technique, elle se prend avant de remplir ceci.
    bf_email_oauth_microsoft_client_id = fields.Char(
        string="Microsoft: application ID",
        config_parameter="bf_email.oauth_microsoft_client_id",
        help="Entra registration with the delegated permissions "
             "IMAP.AccessAsUser.All, SMTP.Send and offline_access. "
             "Without it, no Microsoft mailbox can be connected: their "
             "server refuses any password.",
    )
    bf_email_oauth_microsoft_client_secret = fields.Char(
        string="Microsoft: application secret",
        config_parameter="bf_email.oauth_microsoft_client_secret",
    )
    bf_email_oauth_google_client_id = fields.Char(
        string="Google: app ID",
        config_parameter="bf_email.oauth_google_client_id",
        help="Optional: with Google, the app password still works. OAuth "
             "additionally requires an annual CASA security assessment, "
             "because the mail.google.com scope is restricted.",
    )
    bf_email_oauth_google_client_secret = fields.Char(
        string="Google: app secret",
        config_parameter="bf_email.oauth_google_client_secret",
    )
    # 🔴 Un `compute` non stocké reste VIDE dans cet écran. Le formulaire des
    # réglages travaille sur un enregistrement jamais créé : le client lit
    # `default_get`, qui ne déclenche aucun calcul. La valeur se lisait
    # parfaitement en `web_read` et ne s'affichait nulle part. Un `default`,
    # lui, passe par `default_get`.
    bf_email_oauth_redirect_uri = fields.Char(
        string="Redirect URL to register",
        readonly=True,
        default=lambda self: self.env["bf.email.oauth"]._uri_de_retour(),
        help="Paste as is into the app registration. A redirect URL that "
             "does not match character for character makes consent fail "
             "before the sign-in screen even appears.",
    )

    def action_bf_email_refresh_imap_folders(self):
        """Relever tout de suite les dossiers de mes comptes IMAP.

        Un dossier créé dans le webmail n'apparaît ici qu'au prochain
        rafraîchissement du cache. Ce bouton n'attend pas.
        """
        self.ensure_one()
        accounts = self.env["bf.email"]._inbox_imap_accounts()
        total = sum(len(a._get_imap_folders(force=True)) for a in accounts)
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "type": "success",
                "title": _("Folders fetched"),
                "message": _(
                    "%(f)s folder(s) across %(a)s IMAP account(s).",
                    f=total, a=len(accounts),
                ),
                "sticky": False,
            },
        }
