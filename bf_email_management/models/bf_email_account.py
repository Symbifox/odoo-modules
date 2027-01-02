"""bf.email.account — per-user IMAP account.

Replaces the global ``ir.config_parameter`` IMAP credentials (one shared
mailbox for the whole company) with one row per (user, mailbox). Each
account stores its own host/login/password, folder watermarks, archive
template, and batch size, and is visible only to its owner via ir.rule.

The IMAP cron loops over active accounts, executing each sync in the
account owner's environment so that newly ingested ``bf.email`` rows
inherit ``user_id`` from the account.
"""

import json
import logging
import re
import socket
import ssl
import time
from datetime import timedelta

from odoo import _, api, exceptions, fields, models

from . import bf_email_imap
from .owner_guard import garder_proprietaire

_logger = logging.getLogger(__name__)


class BfEmailAccount(models.Model):
    _name = "bf.email.account"
    _description = "IMAP email account"
    _order = "user_id, name"
    _rec_name = "name"

    name = fields.Char(
        string="Name",
        required=True,
        help="Displayed label (e.g. \"Coordination\", \"Personal\").",
    )
    user_id = fields.Many2one(
        comodel_name="res.users",
        string="Owner",
        required=True,
        index=True,
        default=lambda self: self.env.user,
        ondelete="cascade",
        help="Only this person sees the emails ingested by this account. "
             "No admin bypass.",
    )
    active = fields.Boolean(string="Active", default=True)

    # ------------------------------------------------------------------
    # Société et boîte propre
    # ------------------------------------------------------------------
    company_id = fields.Many2one(
        comodel_name="res.company",
        string="Company",
        default=lambda self: self.env.company,
        help="Company this mail belongs to. It is stamped on ingested "
             "rows and gives the mailbox its colour in the left-hand "
             "column.\n\n⚠️ It does NOT restrict access: mailboxes sit "
             "side by side, they do not hide one another.",
    )
    own_inbox = fields.Boolean(
        string="Separate inbox",
        default=False,
        help="Gives this account its own entry under \"Inbox\", in its "
             "company's colour.\n\nThe parent inbox remains the union of "
             "everything: it carries the bar's counter, and it is where "
             "mail born in Odoo lands, which belongs to no account. "
             "Unticking therefore takes nothing away from anyone, it only "
             "removes an entry from the panel.",
    )


    # changer l'un de ces champs, c'est viser une autre boîte (ou plus
    # aucune) ; le registre des Message-ID du miroir ne vaut plus rien.
    _BF_CHAMPS_DE_BOITE = frozenset({"host", "port", "login", "auth_mode", "active"})

    def write(self, vals):
        # Garde propriétaire : voir owner_guard.py.
        garder_proprietaire(self, vals)
        # Purger AVANT d'écrire le compte : le cron verrouille le registre
        # puis la ligne du compte ; l'ordre inverse ici les ferait se croiser.
        if self._BF_CHAMPS_DE_BOITE & set(vals):
            self.env["bf.email.imap.index"].sudo()._bf_purger(self)
        return super().write(vals)

    def _brand_colour(self):
        """La couleur de la société du compte, ou ``False``.

        Même cascade que l'application mobile : la marque blanche d'abord, la
        couleur native d'Odoo ensuite. Validée en ``#RRGGBB`` avant de sortir,
        parce que la valeur descend telle quelle dans un attribut de style et
        que « bleu » tapé dans un écran de réglages ne doit pas casser la
        colonne de gauche.
        """
        self.ensure_one()
        return self._brand_colour_of(self.company_id)

    @api.model
    def _brand_colour_of(self, company):
        """La même cascade pour une société donnée (le filtre de
        société du tableau de bord et de la boîte prend ces couleurs-là)."""
        company = company.sudo()
        for name in ("report_brand_primary", "primary_color"):
            if name not in company._fields:
                continue
            value = (company[name] or "").strip()
            if re.fullmatch(r"#[0-9A-Fa-f]{6}", value):
                return value.upper()
        return False

    # ------------------------------------------------------------------
    # IMAP credentials
    # ------------------------------------------------------------------
    host = fields.Char(
        string="IMAP server",
        required=True,
        help="IMAP server hostname (e.g. imap.example.com).",
    )
    port = fields.Integer(
        string="IMAP port",
        default=993,
        required=True,
        help="993 for IMAP4_SSL (recommended). No STARTTLS support.",
    )
    login = fields.Char(
        string="IMAP user",
        required=True,
        help="Login address (e.g. user@example.com).",
    )
    email_aliases = fields.Char(
        string="Additional aliases",
        help="Additional addresses considered as \"me\" when computing "
             "is_to_me / is_cc_to_me (catchall, alias, old address). "
             "Separated by comma or semicolon. E.g.: hello@example.com, "
             "info@example.com",
    )
    password = fields.Char(
        string="IMAP password",
        help="App password. Stored in clear text in the table (visible "
             "only to the owner via ir.rule).\n\nEmpty when the account "
             "authenticates through OAuth 2.0: at Microsoft, no password "
             "is accepted.",
    )

    # ------------------------------------------------------------------
    # Authentification
    # ------------------------------------------------------------------
    auth_mode = fields.Selection(
        selection=[("password", "Password"), ("xoauth2", "OAuth 2.0")],
        string="Authentication",
        default="password",
        required=True,
        help="OAuth 2.0 is mandatory at Microsoft: outlook.office365.com "
             "advertises AUTH=PLAIN and yet answers \"Basic "
             "authentication is disabled\" to every attempt.",
    )
    oauth_provider = fields.Selection(
        selection=[("google", "Google"), ("microsoft", "Microsoft")],
        string="OAuth provider",
    )
    # ⚠️ Ces trois champs ne portent PAS de `groups=` : ils tombent sous la
    # même règle d'enregistrement que le mot de passe IMAP qu'ils remplacent,
    # donc visibles du seul propriétaire. Les mettre en `base.group_system`,
    # comme le fait Odoo dans `google_gmail`, rendrait le geste impossible à
    # la personne concernée, qui est justement celle qui doit le faire.
    oauth_refresh_token = fields.Char(string="Refresh token", copy=False)
    oauth_access_token = fields.Char(string="Access token", copy=False)
    oauth_expiration = fields.Integer(string="Token expiry", copy=False)
    oauth_lie = fields.Boolean(
        string="Linked account", compute="_compute_oauth_lie", store=False,
        help="True when consent has been given and the refresh token is "
             "in hand.",
    )

    @api.depends("oauth_refresh_token")
    def _compute_oauth_lie(self):
        for compte in self:
            compte.oauth_lie = bool(compte.oauth_refresh_token)

    @api.constrains("auth_mode", "password", "oauth_provider")
    def _check_moyen_d_authentification(self):
        """Un compte sans moyen d'entrer est un compte qui tombera en silence."""
        for compte in self:
            if compte.auth_mode == "password":
                if not compte.password:
                    raise exceptions.ValidationError(_(
                        "Account \"%s\" has no password. With Google, "
                        "Yahoo and Apple, an app password is required, "
                        "not the account password.",
                        compte.name or ""))
            elif not compte.oauth_provider:
                raise exceptions.ValidationError(_(
                    "Account \"%s\" uses OAuth 2.0 without a provider.",
                    compte.name or ""))

    def _jeton_acces(self):
        """Le jeton d'accès, renouvelé s'il est expiré ou sur le point de l'être.

        Écrit en sudo : le cron de synchronisation tourne dans l'environnement
        du propriétaire, mais le renouvellement doit aussi marcher depuis un
        chemin où l'écriture serait refusée.
        """
        self.ensure_one()
        if self.auth_mode != "xoauth2":
            return False
        if not self.oauth_refresh_token:
            raise exceptions.UserError(_(
                "Account \"%s\" has not been linked to its provider yet. "
                "Open it and run \"Link the account\".", self.name or ""))
        marge = self.env["bf.email.oauth"]
        if (self.oauth_access_token
                and self.oauth_expiration > int(time.time()) + 120):
            return self.oauth_access_token
        frais = marge.rafraichir(self.oauth_provider, self.oauth_refresh_token)
        valeurs = {
            "oauth_access_token": frais["access_token"],
            "oauth_expiration": frais["expiration"],
        }
        # Google ne redonne pas de refresh_token au renouvellement ; Microsoft
        # en fait tourner un neuf. Écraser avec un False perdrait le lien.
        if frais.get("refresh_token"):
            valeurs["oauth_refresh_token"] = frais["refresh_token"]
        self.sudo().write(valeurs)
        return frais["access_token"]

    def _semer_le_filigrane(self, jours=7):
        """Poser le filigrane à une fenêtre courte, sur un compte neuf.

        🔴 Sans ça, `last_uid_inbox = 0` fait rejouer TOUTE l'histoire de la
        boîte, du plus vieux au plus récent : 55 812 messages sur la boîte
        Gmail mesurée le 2026-09-20, environ 46 h à 100 par passe, et le
        courrier du jour en DERNIER. La personne qui vient de brancher sa
        boîte verrait arriver du courrier de 2019 et rien d'aujourd'hui.

        Ne lève jamais : un filigrane qu'on n'a pas pu poser laisse le compte
        utilisable, et l'import de l'historique reste un geste séparé.
        """
        self.ensure_one()
        depuis = fields.Date.context_today(self) - timedelta(days=jours)
        try:
            conn = self._ouvrir_imap(timeout=20)
        except Exception:
            _logger.info("compte %s : filigrane non semé (connexion)", self.id)
            return False
        try:
            if not bf_email_imap.select_folder(conn, "INBOX", readonly=True):
                return False
            self.last_uid_inbox = self._filigrane_du_dossier(conn, "INBOX", depuis)
            # ⚠️ Le dossier des envoyés ne s'appelle pas « Sent » partout :
            # chez Gmail c'est `[Gmail]/Sent Mail`, et le chercher par son nom
            # rendait le côté envoyé muet (défaut fermé depuis). On le
            # prend par son attribut d'usage spécial, et par la MÊME règle
            # que la relève : un filigrane semé dans l'espace de UID
            # d'un autre dossier ferait un trou ou un rejeu.
            self._get_imap_folders()
            self.last_uid_sent = self._filigrane_du_dossier(
                conn, self._sent_folder_live(), depuis) or 0
            return True
        except Exception:
            _logger.info("compte %s : filigrane non semé (lecture)", self.id,
                         exc_info=True)
            return False
        finally:
            try:
                conn.logout()
            except Exception:
                pass

    @staticmethod
    def _filigrane_du_dossier(conn, dossier, depuis):
        """Le UID juste avant la fenêtre, pour ``dossier``.

        Rend 0 quand le dossier est vide : il n'y a alors rien à sauter. Rend
        le plus grand UID quand le dossier n'a rien reçu dans la fenêtre,
        parce que tout ce qu'il contient est vieux.

        Rend ``None`` quand le serveur refuse une des deux recherches : un refus lu comme « dossier vide » posait le
        filigrane au plus haut (sept jours d'envois sautés) ou le laissait à
        0 (toute l'histoire rejouée).
        """
        if not bf_email_imap.select_folder(conn, dossier, readonly=True):
            return 0
        recents = bf_email_imap.search_uids_in_range(
            conn, date_from=depuis, strict=True)
        if recents is None:
            return None
        if recents:
            return max(min(recents) - 1, 0)
        tous = bf_email_imap.search_uids_in_range(conn, strict=True)
        if tous is None:
            return None
        return max(tous) if tous else 0

    def _ouvrir_imap(self, timeout=30):
        """L'unique porte d'entrée IMAP d'un compte.

        Centralisée pour que le mode d'authentification se décide à un seul
        endroit : douze appels directs à ``open_connection`` auraient voulu
        douze corrections le jour où Microsoft est arrivé.

        Un compte désactivé n'ouvre plus rien. Les tâches planifiées
        ne relevaient déjà que les comptes actifs, mais les gestes de l'usager
        (Traité, Remettre en boîte, le navigateur IMAP) prenaient le compte de
        la ligne sans regarder son état : traiter un vieux courriel d'une
        boîte qu'on venait de retirer allait encore le déplacer sur son
        serveur. Tous les appelants rattrapent déjà `ImapConnectionError`.
        """
        self.ensure_one()
        if not self.active:
            raise bf_email_imap.ImapConnectionError(_(
                "Account \"%s\" is disabled: Odoo no longer connects to it.",
                self.display_name,
            ))
        extra = {}
        if self.auth_mode == "xoauth2":
            # ⚠️ Le mot-clé n'est passé QUE dans ce cas : un compte par mot de
            # passe garde exactement la forme d'appel d'avant, ce qui évite
            # de faire mentir les montages d'essai qui l'imitent.
            extra["xoauth2"] = self.env["bf.email.oauth"].chaine_xoauth2(
                self.login, self._jeton_acces())
        # ⚠️ L'échappatoire existe pour le locataire dont le serveur de
        # courriel vit sur son propre réseau. Elle est fermée par défaut :
        # l'état sûr d'une garde est la garde.
        # ⚠️ Le mot-clé n'est passé que lorsqu'il vaut vrai, comme `xoauth2` :
        # la forme d'appel par défaut reste celle d'avant, donc les montages
        # d'essai qui imitent `open_connection` ne cassent pas à chaque
        # mot-clé ajouté. Le défaut sûr vit dans la signature de la fonction.
        if self.env["ir.config_parameter"].sudo().get_param(
                "bf_email.autoriser_hotes_internes") in ("1", "True", "true"):
            extra["autoriser_hote_interne"] = True
        # Un refus se range dans `last_error`, lu par le titulaire : sa langue,
        # même depuis la relève planifiée qui n'a pas de requête.
        if self.user_id.lang:
            extra["lang"] = self.user_id.lang
        return bf_email_imap.open_connection(
            self.host, self.port, self.login, self.password,
            timeout=timeout, **extra,
        )

    # ------------------------------------------------------------------
    # Sync configuration
    # ------------------------------------------------------------------
    # Où ranger les avis Odoo qu'on ne reçoit plus par
    # courriel. Un dossier à part, pas l'INBOX : le but est d'archiver sans
    # faire sonner. Vide, le dépôt vise « Odoo ».
    bf_depot_imap_folder = fields.Char(
        string="Odoo notices folder",
        default="Odoo",
        help="IMAP folder where Odoo notices are filed when you asked for "
             "them to be filed in your mailbox. Created if it does not "
             "exist.")

    archive_folder = fields.Char(
        string="IMAP archive folder",
        default="Archives/{YYYY}",
        help="Target IMAP folder template for bilateral archiving. {YYYY} "
             "is replaced by the email's year.",
    )
    batch_size = fields.Integer(
        string="IMAP batch size",
        default=100,
        help="Number of UIDs processed per run of the sync cron.",
    )
    writeback_archive = fields.Boolean(
        string="Bilateral archiving",
        default=True,
        help="If enabled, archiving a row in Odoo does a COPY+EXPUNGE of "
             "the email on the IMAP server to the configured folder.",
    )
    auto_link_threshold_days = fields.Integer(
        string="Auto-link: window (days)",
        default=14,
        help="The auto-link cron links an orphan IMAP row to the "
             "contact's only open task / ticket if it is posted within "
             "this window (days).",
    )

    # ------------------------------------------------------------------
    # Avis à l'arrivée
    # ------------------------------------------------------------------
    # Le compte appartient à une personne, donc régler ici, c'est régler pour
    # elle. Un second champ sur res.users dirait la même chose deux fois et
    # finirait par la dire différemment.
    popup_mode = fields.Selection(
        selection=[
            ("none", "No notice"),
            ("transient", "Transient notice"),
            ("sticky", "Sticky notice"),
        ],
        string="Arrival notice",
        default="transient",
        required=True,
        help="What Odoo does when an email comes into this account, in "
             "the open tab.\n\nTransient: the message appears and fades "
             "after 8 seconds.\nSticky: it stays the full 30 "
             "seconds.\nNone: nothing is shown, the counter in the bar is "
             "enough.\n\nNo notice lasts more than 30 seconds, across all "
             "windows: the countdown starts when the server sends it, not "
             "when it is displayed.\n\nThe notice does not leave the "
             "browser. The push to the phone is a separate transport, "
             "with its own switch.",
    )
    popup_sticky_folders = fields.Char(
        string="Folders with sticky notices",
        help="IMAP folders whose arrivals keep the full 30 seconds even "
             "when the account is set to transient, separated by commas. "
             "E.g.: INBOX, Clients/Urgent.\n\nNo effect when the notice "
             "is set to \"None\": this field narrows attention, it does "
             "not switch anything back on.",
    )

    popup_skip_bulk = fields.Boolean(
        string="Mute bulk mail",
        default=True,
        help="An email carrying `List-Unsubscribe`, or coming from a "
             "known sending domain, stays in the inbox but does not "
             "surface on screen.\n\nMeasured on a real mailbox on 2026-09-09: "
             "947 of the 4,230 incoming emails of the previous two weeks "
             "carried this signal, i.e. 22.4% of notices. A newsletter "
             "never needs to interrupt.\n\nThe criterion is the header, "
             "not the category: `Marketing` is corrected by hand and "
             "would be wrong about a real client.",
    )
    popup_color = fields.Selection(
        selection=[
            ("blue", "Blue"),
            ("slate", "Slate"),
            ("green", "Green"),
            ("violet", "Purple"),
            ("amber", "Amber"),
            ("rose", "Pink"),
        ],
        string="Notice colour",
        help="The colour of the bar on the left of the notice, to "
             "recognize the receiving mailbox at a glance without reading "
             "the account name.\n\nEmpty: Odoo's neutral tint. An expired "
             "snooze keeps the orange, it takes precedence over the "
             "account colour.",
    )

    popup_snooze_minutes = fields.Integer(
        string="Quick snooze (minutes)",
        default=60,
        help="What the notice's \"Snooze\" button does: the email leaves "
             "the inbox for this number of minutes, then comes back and "
             "announces itself again.\n\nA longer snooze is chosen in the "
             "inbox, which offers the full wizard (tonight, tomorrow, "
             "Monday). The notice only lives thirty seconds: it needs a "
             "single gesture.",
    )

    def _popup_sticky_folder_set(self):
        """Les dossiers persistants, normalisés pour la comparaison.

        Casse et espaces autour des virgules sont du bruit de saisie : c'est
        ici qu'on les enlève, une fois, plutôt qu'à chaque courriel comparé.
        """
        self.ensure_one()
        raw = self.popup_sticky_folders or ""
        return {
            part.strip().lower()
            for part in raw.split(",")
            if part.strip()
        }

    # ------------------------------------------------------------------
    # Watermarks (per-account, advanced by the cron after each batch)
    # ------------------------------------------------------------------
    last_uid_inbox = fields.Integer(string="Last INBOX UID", default=0)
    last_uid_sent = fields.Integer(string="Last Sent UID", default=0)
    last_sync_date = fields.Datetime(string="Last sync", readonly=True)

    # ------------------------------------------------------------------
    # Cache de l'arborescence IMAP
    # ------------------------------------------------------------------
    # L'arbre de gauche de la boîte de réception se recharge à chaque
    # ouverture et après chaque action. Un `LIST` par affichage ferait payer
    # un aller-retour IMAP à chaque clic — et rendrait l'écran tributaire de
    # la disponibilité du serveur de courriel. La liste des dossiers change
    # une fois par mois : on la garde ici.
    folder_cache = fields.Text(
        string="IMAP folders (cache)",
        readonly=True,
        help="Last LIST response from the server, as JSON. Refreshed on "
             "demand according to bf_email.folder_cache_minutes.",
    )
    folder_cache_date = fields.Datetime(
        string="Folders fetched on", readonly=True,
    )

    # ------------------------------------------------------------------
    # Diagnostic
    # ------------------------------------------------------------------
    state = fields.Selection(
        selection=[
            ("draft", "Draft"),
            ("connected", "Connected"),
            ("error", "Error"),
        ],
        string="Status",
        default="draft",
        readonly=True,
    )
    last_error = fields.Text(string="Last error", readonly=True)

    _sql_constraints = [
        (
            "user_login_uniq",
            "UNIQUE(user_id, login)",
            "This IMAP account already exists for this user.",
        ),
    ]

    # ------------------------------------------------------------------
    # ORM
    # ------------------------------------------------------------------
    @api.model_create_multi
    def create(self, vals_list):
        accounts = super().create(vals_list)
        # First account for a user → seed the stock categorization rules
        # (the XML defaults only belong to the module's installing user).
        for user in accounts.user_id:
            self.env["bf.email.rule"]._seed_defaults_for_user(user)
        return accounts

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------
    def action_test_connection(self):
        """Open an IMAP4_SSL session and report INBOX count + folder list."""
        self.ensure_one()
        try:
            conn = self._ouvrir_imap()
        except (socket.gaierror, OSError) as exc:
            self.write({"state": "error", "last_error": str(exc)})
            raise exceptions.UserError(_(
                "Could not reach %(host)s:%(port)s — %(err)s",
                host=self.host, port=self.port, err=exc,
            )) from exc
        except ssl.SSLError as exc:
            self.write({"state": "error", "last_error": str(exc)})
            raise exceptions.UserError(_(
                "TLS error: %(err)s", err=exc,
            )) from exc
        except Exception as exc:
            self.write({"state": "error", "last_error": str(exc)})
            raise exceptions.UserError(_(
                "IMAP authentication failed: %(err)s", err=exc,
            )) from exc

        try:
            status, count_data = conn.select("INBOX", readonly=True)
            inbox_count = int(count_data[0]) if status == "OK" and count_data else 0

            # Même analyseur que le reste du module ; l'ancien coupait le nom
            # au premier espace.
            folders = [f["name"] for f in bf_email_imap.list_folders(conn)]
        finally:
            try:
                conn.logout()
            except Exception:
                pass

        self.write({"state": "connected", "last_error": False})

        folder_list = ", ".join(folders[:25])
        if len(folders) > 25:
            folder_list += _(" (… +%(more)s more)", more=len(folders) - 25)

        message = _(
            "Connected to %(host)s:%(port)s as %(user)s.\n\nINBOX: "
            "%(count)s messages.\n\nFolders found (%(total)s): %(folders)s"
        ) % {
            "host": self.host, "port": self.port, "user": self.login,
            "count": inbox_count, "total": len(folders),
            "folders": folder_list or _("(none)"),
        }
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "type": "success",
                "title": _("IMAP connection OK"),
                "message": message,
                "sticky": True,
            },
        }

    def action_lier_oauth(self):
        """(Re)donner le consentement pour ce compte.

        Utile après coup : un jeton de rafraîchissement peut être révoqué par
        l'administrateur du locataire, ou expirer si l'application reste en
        mode « test » chez le fournisseur. Le compte tombe alors en erreur, et
        c'est ce bouton qui le remet debout, sans passer par un administrateur.
        """
        self.ensure_one()
        if self.auth_mode != "xoauth2":
            raise exceptions.UserError(_(
                "This account authenticates with a password."))
        return {
            "type": "ir.actions.act_url",
            "target": "self",
            "url": self.env["bf.email.oauth"].url_de_consentement(self),
        }

    def action_sync_now(self):
        """Run an immediate sync for this account only."""
        self.ensure_one()
        self.env["bf.email"]._sync_account(self)
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "type": "success",
                "title": _("Synchronization complete"),
                "message": _("Account %(name)s synchronized.", name=self.name),
                "sticky": False,
            },
        }

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def _get_imap_folders(self, force=False):
        """Arborescence IMAP du compte : ``[{name, delimiter, noselect}]``.

        ⚠️ Privée à dessein. Une méthode sans tiret bas est appelable par
        ``call_kw`` depuis la console du navigateur de n'importe quel usager
        interne, sur n'importe quel id : la lecture de champ ci-dessous
        déclencherait bien la règle d'enregistrement, mais aucun client
        n'appelle celle-ci — autant ne pas laisser la porte.

        Sert le cache tant qu'il est plus jeune que
        ``bf_email.folder_cache_minutes`` (60 par défaut, 0 = jamais de
        cache). ``force=True`` relit le serveur quoi qu'il arrive.

        Ne lève jamais : un serveur injoignable rend le dernier cache connu,
        ou une liste vide. L'arbre des dossiers est un confort de navigation ;
        il n'a pas à faire tomber la boîte de réception avec lui.
        """
        self.ensure_one()
        ICP = self.env["ir.config_parameter"].sudo()
        try:
            ttl = int(ICP.get_param("bf_email.folder_cache_minutes", 60))
        except (TypeError, ValueError):
            ttl = 60

        cached = []
        if self.folder_cache:
            try:
                cached = json.loads(self.folder_cache) or []
            except (TypeError, ValueError):
                cached = []

        fresh_enough = (
            cached and self.folder_cache_date and ttl > 0
            and (fields.Datetime.now() - self.folder_cache_date)
            < timedelta(minutes=ttl)
        )
        if fresh_enough and not force:
            return cached

        if not (self.host and self.login and self.password):
            return cached

        try:
            # Délai court : ce chemin est emprunté au rendu de la colonne de
            # gauche. Les 30 s par défaut y feraient un écran figé une demi-
            # minute le jour où le serveur de courriel tousse. En régime
            # normal le cron miroir tient le cache au chaud (voir
            # `_cron_imap_mirror`) et on ne passe jamais ici.
            conn = self._ouvrir_imap(timeout=8)
        except Exception:
            _logger.debug(
                "bf.email.account %s : LIST impossible, cache conservé",
                self.id, exc_info=True,
            )
            return cached
        try:
            folders = bf_email_imap.list_folders(conn)
        except Exception:
            _logger.debug(
                "bf.email.account %s : LIST illisible", self.id, exc_info=True,
            )
            return cached
        finally:
            try:
                conn.logout()
            except Exception:
                pass

        if not folders:
            # Un LIST vide est presque toujours un incident, pas une boîte
            # sans dossier : ne pas écraser un cache utile avec ça.
            return cached

        self._store_imap_folders(folders)
        return folders

    def _sent_folder_names(self):
        """Le dossier des envoyés de ce compte, en minuscules, lu au cache.

        « Sent », et le dossier marqué ``\\Sent`` quel que soit son nom
        (``[Gmail]/Sent Mail``, ``Sent Items``). Aucun appel au serveur : le
        cron miroir tient ``folder_cache`` au chaud, et un cache vide rend
        « Sent » seul (11.54.1).
        """
        self.ensure_one()
        noms = {bf_email_imap.SENT_FOLDER.lower()}
        try:
            entrees = json.loads(self.sudo().folder_cache or "[]") or []
        except (TypeError, ValueError):
            entrees = []
        for entree in entrees:
            if not isinstance(entree, dict) or not entree.get("name"):
                continue
            special = {s.lower() for s in entree.get("special") or ()}
            if bf_email_imap.SENT_SPECIAL_USE in special:
                noms.add(entree["name"].lower())
        return noms

    def _sent_folder_live(self):
        """Le dossier des envoyés que la relève vive lit, avec sa casse.

        Celui que le serveur marque ``\\Sent`` (RFC 6154), sinon « Sent ».
        🔴 Avant 18.0.11.98.0, la relève ne lisait que « Sent », que Gmail n'a
        pas. Chez un compte Gmail en français le dossier s'appelle
        ``[Gmail]/Messages envoy&AOk-s`` : le journal disait « folder
        'Sent' not selectable » à chaque passe, et les envois n'entraient
        que par la réconciliation, aux six heures. Lu au cache, sans appel
        au serveur, comme ``_sent_folder_names``.
        """
        self.ensure_one()
        try:
            entrees = json.loads(self.sudo().folder_cache or "[]") or []
        except (TypeError, ValueError):
            entrees = []
        marques = []
        for entree in entrees:
            if not isinstance(entree, dict) or not entree.get("name"):
                continue
            special = {s.lower() for s in entree.get("special") or ()}
            if bf_email_imap.SENT_SPECIAL_USE in special:
                marques.append(entree["name"])
        # Plusieurs boîtes peuvent porter \Sent (Dovecot le permet) : « Sent »
        # l'emporte quand il en est, pour que la relève ne quitte jamais le
        # dossier qu'elle lisait avant 18.0.11.98.0.
        for nom in marques:
            if nom.lower() == bf_email_imap.SENT_FOLDER.lower():
                return nom
        return marques[0] if marques else bf_email_imap.SENT_FOLDER

    def _remettre_filigranes_envoyes_jamais_avances(self):
        """Remet à 0 le filigrane des envoyés qu'aucune relève n'a pu avancer.

        🔴 Avant 18.0.11.98.0, la relève ne
        lisait que « Sent ». Sur un compte dont le dossier marqué \\Sent porte
        un autre nom (Gmail), ``last_uid_sent`` n'a donc été écrit qu'une
        fois, par ``_semer_le_filigrane`` au branchement : il retarde de tous
        les envois faits depuis. Laissé tel quel, la relève corrigée
        rejouerait cet historique cent messages entiers par passe, et la
        garde d'ingestion retiendrait tout ce qui a plus de 30 jours dans un
        lot « À décider ». À 0, l'amorce de ``_sync_imap_folder`` le repose à
        sept jours ; la réconciliation couvre le reste, comme avant.

        Rend les comptes remis à 0.
        """
        remis = self.browse()
        for compte in self.with_context(active_test=False).sudo():
            if not compte.last_uid_sent:
                continue
            if compte._sent_folder_live().lower() == \
                    bf_email_imap.SENT_FOLDER.lower():
                continue
            remis |= compte
        if remis:
            remis.write({"last_uid_sent": 0})
        return remis

    def _live_folders(self):
        """Les dossiers que la relève aux cinq minutes lit : INBOX, puis les envoyés."""
        self.ensure_one()
        return ("INBOX", self._sent_folder_live())

    def _is_sent_folder(self, folder):
        """Vrai quand ``folder`` est le dossier des envoyés de ce compte.

        Par l'attribut ``\\Sent`` ou par le nom « Sent ». Sans compte, le nom
        seul décide.
        """
        nom = (folder or "").strip().lower()
        if not nom:
            return False
        if not self:
            return nom == bf_email_imap.SENT_FOLDER.lower()
        return nom in self[:1]._sent_folder_names()

    def _store_imap_folders(self, folders):
        """Poser l'arborescence relevée ailleurs (le cron miroir, p. ex.).

        Un ``LIST`` vide est presque toujours un incident, pas une boîte sans
        dossier : il ne doit pas écraser un cache utile.

        🔴 Privée, et ce n'est pas cosmétique. Publique, elle offrait à tout
        usager interne un ``call_kw`` sur l'id du compte d'un collègue :
        ``ensure_one()`` ne vérifie aucun droit, aucun champ n'est lu avant,
        et le ``sudo().write()`` passe outre la règle d'enregistrement. On
        pouvait donc empoisonner l'arborescence affichée à quelqu'un d'autre.
        Éprouvé par un test qui échouait avant ce renommage.

        Le tiret bas ferme la porte RPC, pas la méthode : appelée depuis du
        code Python elle écrirait toujours n'importe où. D'où le contrôle de
        droit explicite ci-dessous — le ``sudo()`` qui suit ne sert qu'à
        écrire un champ en lecture seule, il n'a jamais eu à servir à écrire
        chez quelqu'un d'autre. Le cron miroir travaille déjà en sudo, le
        contrôle y passe sans effet.
        """
        self.ensure_one()
        if not folders:
            return
        self.check_access("write")
        self.sudo().write({
            "folder_cache": json.dumps(folders),
            "folder_cache_date": fields.Datetime.now(),
        })

    def action_refresh_folders(self):
        """Relire les dossiers du serveur maintenant, cache ignoré."""
        total = 0
        for account in self:
            total += len(account._get_imap_folders(force=True))
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "type": "success",
                "title": _("Folders fetched"),
                "message": _("%(n)s IMAP folder(s) in total.", n=total),
                "sticky": False,
            },
        }

    def _reconcile_folder_names(self, served=None):
        """Les dossiers que la réconciliation doit relire pour ce compte.

        🔴 Le défaut que cette méthode ferme (mesuré sur BF le 2026-09-20) :
        l'ingestion vive et la réconciliation ne lisaient toutes deux que
        ``DEFAULT_LIVE_FOLDERS``, soit INBOX et Sent. Un message sorti de
        l'INBOX avant qu'une passe le voie — archivé du téléphone, déplacé
        par une règle du serveur — n'était **jamais** capté, et le rattrapage
        aux six heures ne pouvait pas le retrouver puisqu'il ne regardait pas
        là où il était rendu. Le trou était permanent et silencieux.
        Comptage du jour sur une boîte réelle depuis le 1er juillet : INBOX 3/3,
        Sent 700/700, ``Archives/2026`` 4562/4564, mais **55 messages du
        dossier ``Archive`` sans aucune ligne ``bf.email``**.

        La règle retenue est celle qu'on peut prédire sans lire le code :
        **tout ce que le serveur liste**, moins les dossiers de bruit. Un
        arbre d'archive n'a donc pas à être déclaré quelque part pour être
        couvert, ce qui est le point : la boîte mesurée en portait deux
        (``Archives/{YYYY}`` et ``Archive``) et le second n'était nommé nulle
        part dans Odoo.

        ⚠️ INBOX et Sent passent en tête et ne sont jamais exclus : ce sont
        les dossiers vivants, la réconciliation les relit même si quelqu'un
        écrit une exclusion trop large.

        🔴 Deux dossiers ne se reconnaissent pas à leur nom, et s'y fier
        coûte cher. Gmail range tout le compte dans ``[Gmail]/All Mail`` et
        y remontre chaque message sous chacune de ses étiquettes : relire ce
        dossier aux six heures, c'est réingérer la boîte entière plusieurs
        fois (55 812 messages sur une boîte cliente mesurée le 2026-09-20).
        Et son dossier d'envoyés s'appelle ``[Gmail]/Sent Mail``, que
        ``DEFAULT_LIVE_FOLDERS`` n'a jamais su sélectionner. On lit donc les
        **attributs d'usage spécial** du ``LIST`` (RFC 6154) plutôt que les
        noms : ``\\All`` est écarté, ``\\Sent`` est ajouté quel qu'il soit.

        ``served`` est la sortie de ``bf_email_imap.list_folders`` et évite
        un second ``LIST`` quand l'appelant tient déjà la connexion. Sans
        lui, on prend le cache d'arborescence du compte ; si le serveur est
        injoignable, on retombe sur les seuls dossiers vivants plutôt que de
        ne rien relire du tout.
        """
        self.ensure_one()
        ICP = self.env["ir.config_parameter"].sudo()
        raw = ICP.get_param(
            "bf_email.reconcile_exclude",
            bf_email_imap.DEFAULT_RECONCILE_EXCLUDE,
        )
        excluded = [p for p in (raw or "").split(",") if p.strip()]
        if served is None:
            served = self._get_imap_folders()

        out = []
        seen = set()

        def add(name):
            key = (name or "").strip().lower()
            if not key or key in seen:
                return
            seen.add(key)
            out.append(name)

        for name in bf_email_imap.DEFAULT_LIVE_FOLDERS:
            add(name)
        # Le dossier des envoyés en premier, avant les exclusions : sur un
        # serveur qui le nomme autrement, c'est la seule façon de le voir.
        entries = [
            f if isinstance(f, dict) else {"name": f}
            for f in (served or [])
        ]
        for entry in entries:
            special = {s.lower() for s in entry.get("special") or ()}
            if bf_email_imap.SENT_SPECIAL_USE in special:
                add(entry.get("name"))
        for entry in sorted(entries, key=lambda f: f.get("name") or ""):
            if entry.get("noselect"):
                continue
            special = {s.lower() for s in entry.get("special") or ()}
            if special & bf_email_imap.EXCLUDED_SPECIAL_USE:
                continue
            if bf_email_imap.folder_is_excluded(entry.get("name"), excluded):
                continue
            add(entry.get("name"))
        return out

    def _watermark_field(self, folder):
        """Return the field name storing the UID watermark for a folder.

        🔴 Le dossier des envoyés, quel que soit son nom, tient son
        filigrane dans ``last_uid_sent``. Tiré du nom, celui de
        ``[Gmail]/Messages envoy&AOk-s`` donnait un champ qui n'existe pas :
        lu à 0 à chaque passe, jamais écrit.
        """
        if len(self) == 1 and self._is_sent_folder(folder):
            return "last_uid_sent"
        return f"last_uid_{folder.lower().replace('/', '_')}"

    # Privées. Publiques, `call_kw` les offrait au navigateur de
    # tout usager interne ; aucun client ne s'en sert.
    def _get_watermark(self, folder):
        self.ensure_one()
        return getattr(self, self._watermark_field(folder), 0) or 0

    def _set_watermark(self, folder, uid):
        self.ensure_one()
        field = self._watermark_field(folder)
        if hasattr(self, field):
            self.write({field: int(uid)})
