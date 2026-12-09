"""BF Policy models — the Blue Fox OS GPO.

bf.policy.org    : per-company defaults (install + login + policies + session)
                   plus the authorization rule for who may provision.
bf.policy.user   : per-user overrides, merged on top of the org defaults.
bf.policy.mount  : a Nextcloud/WebDAV mount, owned by an org (default) or a user.
bf.policy.pwa    : a pinned progressive web app, owned by an org or a user.
bf.policy.machine: an installed endpoint, enrolled at install time so it can
                   re-fetch its policy later without a human present.
bf.policy.seat.profile (seat.py): a shared seat (lab, loan) — a machine that
                   belongs to a profile instead of a person.

`bf.policy.org.get_policy_json(user)` produces the merged payload returned by
the /api/v1/policy/me controller (schema: static/schema/policy.v2.json).
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import logging
import re
import secrets
import unicodedata
from datetime import timedelta
from urllib.parse import urlsplit

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

from . import escrow
from .seat import _NAME_RE, split_names

_logger = logging.getLogger(__name__)

# Photo servie dans `user.avatar`. L'agent d'accueil n'accepte que ces
# deux formats : un avatar genere par Odoo (SVG) ecrirait un fichier que ni
# Plasma ni AccountsService ne savent afficher. On filtre donc ici plutot que
# d'envoyer quelque chose que le poste jettera.
_AVATAR_SIGNATURES = (b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff")

# Nom d'hote du poste : UNE etiquette DNS. `j.roe` donnait
# `bf-j.roe`, que systemd lit comme l'hote `bf-j` du domaine `roe`.
_HOSTNAME_MAX = 63
_HOSTNAME_DEFAUT = "blue-fox-os"

# Schema de la charge reduite servie a un poste qui porte un ordre de depart.
# ⚠️ VOLONTAIREMENT DIFFERENT DE « bf-policy/v2 ». L'agent du parc controle la
# forme de ce qu'il recoit par `schema == "bf-policy/v2"` ET `install` present :
# une charge reduite qui portait ces deux choses PASSAIT ce controle, et l'agent
# l'ecrivait dans son provisioning.json — le poste perdait sa configuration de
# session sans jamais executer l'ordre. Avec un schema a elle, l'agent d'avant
# tombe sur « reponse hors schema » et GARDE sa politique : c'est le bon echec,
# celui que le code pretendait deja produire. Voir static/schema/order.v1.json.
ORDER_SCHEMA = "bf-policy/order-v1"

# --- Forme de l'identifiant vise par un ordre de verrouillage -------
# CE QU'ON ATTEND : l'identifiant Odoo de la personne, c'est-a-dire son login
# — souvent son adresse de courriel. Le poste en garde la partie AVANT
# l'arobase, parce que sssd nomme en forme courte.
# CE QU'ON REFUSE, ET POURQUOI : le champ etait du texte libre, et une cible
# qui ne designe personne ne se voit nulle part. Cote poste, `sss_cache -u`
# rend 0 meme quand la cible ne correspond a aucun compte : l'ordre se serait
# dit « execute » sans rien avoir purge. Et un espace au milieu, ou une
# apostrophe, n'est pas un login — c'est une saisie qui a derape.
_CIBLE_MAX = 128
_CIBLE_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._+@-]{0,126}[A-Za-z0-9])?$")


def _une_ligne(valeur) -> str:
    """Aplatit une valeur qui vient d'un client avant de la journaliser.

    POURQUOI : le detail d'un compte rendu arrive du poste, et un `\\n` dedans
    fabrique une fausse ligne de journal (« forgerie de lignes »), avec son
    faux niveau et son faux module. Les sauts de ligne, retours chariot et
    tabulations deviennent donc des espaces AVANT que la valeur n'atteigne un
    journal ou un champ de la fiche.
    """
    texte = str(valeur or "")
    for blanc in ("\r\n", "\r", "\n", "\t", "\x0b", "\x0c"):
        texte = texte.replace(blanc, " ")
    return texte.strip()


def _etiquette_dns(valeur: str) -> str:
    """Minuscules sans accents, `[a-z0-9-]` seulement, 63 caracteres au plus."""
    s = unicodedata.normalize("NFKD", valeur or "")
    s = "".join(ch for ch in s if not unicodedata.combining(ch)).lower()
    s = re.sub(r"[^a-z0-9-]+", "-", s)
    s = re.sub(r"-{2,}", "-", s).strip("-")
    s = s[:_HOSTNAME_MAX].rstrip("-")
    return s or _HOSTNAME_DEFAUT

CLOCK_FORMATS = [("24h", "24 h"), ("12h", "12 h (AM/PM)")]

# Verrouillage automatique : 0 = non impose (le poste garde son
# reglage local), sinon 1 a 1440 minutes (un jour). Le poste applique la meme
# borne et ignore toute valeur hors de celle-ci.
AUTO_LOCK_MAX = 1440

_HOST_RE = re.compile(r"[A-Za-z0-9.-]+(:[0-9]{1,5})?")

# Reference d'image OCI : substituee telle quelle dans le %pre du
# kickstart (`export BFOS_IMAGE_REF="..."`, document en ligne, tenant.json),
# execute en root dans l'installateur. Un `"`, un `$(...)` ou un saut de ligne
# y executerait du code ; la forme est donc fermee : registre et depot en
# minuscules, tag facultatif, digest sha256 facultatif. Le module
# bf_zerotouch_install refait la meme verification au rendu, pour une base dont
# les fiches d'avant n'ont jamais ete revalidees.
_OCI_IMAGE_RE = re.compile(
    r"[a-z0-9][a-z0-9._/-]*(:[A-Za-z0-9_.-]+)?(@sha256:[0-9a-f]{64})?", re.ASCII)


def _hote_valide(netloc) -> bool:
    """`hote[:port]`, port de 1 a 65535 (le poste refuse le reste)."""
    m = _HOST_RE.fullmatch(netloc or "")
    if not m:
        return False
    return m.group(1) is None or 1 <= int(m.group(1)[1:]) <= 65535


def _https_url(value) -> str:
    """`value` si c'est une adresse https propre, sans barre finale et avec
    `https://` en minuscules ; "" sinon.

    Servi tel quel a un poste qui y enverra un mot de passe d'application ou
    un jeton : une adresse en http, sans hote, avec des identifiants
    (`https://u:p@hote`), des blancs ou des caracteres de controle, un port
    hors de 1-65535, une requete ou un fragment n'est jamais servie.
    Au moins aussi strict que `_url_https` du poste
    (l'agent d'accueil du poste) : ce qu'Odoo sert, le poste le
    garde tel quel ; ce qu'il refuserait, Odoo le sert vide.
    """
    url = (value or "").strip()
    if not url or any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F
                      for ch in url):
        return ""
    if "?" in url or "#" in url:
        return ""
    try:
        parts = urlsplit(url)
        parts.port  # noqa: B018 : leve ValueError sur un port invalide
    except ValueError:
        return ""
    if parts.scheme.lower() != "https" or "@" in parts.netloc:
        return ""
    if not parts.hostname or not _hote_valide(parts.netloc):
        return ""
    # Schema en minuscules : le poste ne lit que `https://`.
    return ("https://" + url[len("https://"):]).rstrip("/")


def _https_origin(value) -> str:
    """Origine (`https://hote[:port]`) d'une adresse https, "" sinon."""
    url = _https_url(value)
    return f"https://{urlsplit(url).netloc}" if url else ""


class EnrolConflict(Exception):
    """Le ré-enrolement vise une machine enrolee pour un autre usager ou une
    autre organisation. Le controleur le traduit en 409."""


class BfPolicyOrg(models.Model):
    _name = "bf.policy.org"
    _description = "Blue Fox Policy — Organization Defaults"
    _rec_name = "company_id"

    company_id = fields.Many2one(
        "res.company", required=True, ondelete="cascade",
        default=lambda self: self.env.company,
        help="Company this policy applies to. One record per company.")
    active = fields.Boolean(default=True)
    domain = fields.Char(
        index=True,
        help="Root domain the /api/v1/policy/me request arrives on (the domain "
             "the operator typed at the GRUB zero-touch entry, mirrored from "
             "bf.zerotouch.tenant). Matched case-insensitively against the "
             "request Host to route the policy in a multi-tenant deployment, "
             "e.g. 'example.com'. Optional: with a single org row, "
             "the controller serves it regardless of host.")

    # --- Authorization: who may provision a machine (menu-driven, not hardcoded) ---
    # Defaut a « group » pour les NOUVELLES fiches (18.0.2.11.0) : une
    # organisation qui n'a rien decide n'autorise personne. Les fiches
    # existantes gardent leur mode : changer un defaut ne reecrit pas la base.
    # Quel que soit le mode, is_user_authorized refuse d'abord les usagers
    # portail, archives, ou etrangers a la societe de l'organisation.
    provision_mode = fields.Selection(
        [("any", "Any internal user of the company"),
         ("group", "Members of selected groups"),
         ("allowlist", "Explicit users")],
        string="Who can provision", default="group", required=True,
        help="Portal users, archived users and users outside this policy's "
             "company are refused in every mode.")
    provision_group_ids = fields.Many2many(
        "res.groups", "bf_policy_org_group_rel", "org_id", "group_id",
        string="Authorized groups")
    provision_user_ids = fields.Many2many(
        "res.users", "bf_policy_org_user_rel", "org_id", "user_id",
        string="Authorized users")

    # --- Identity / IdP ---
    authentik_userinfo_url = fields.Char(
        string="Authentik userinfo endpoint",
        help="OIDC userinfo URL used to validate the bearer token presented to "
             "/api/v1/policy/me, e.g. "
             "https://auth.example.com/application/o/userinfo/")
    # Rattachement du porteur a un usager Odoo : UNE revendication, comparee
    # au login et a rien d'autre, pour qu'un jeton designe un seul usager.
    identity_claim = fields.Selection(
        [("email", "email"),
         ("preferred_username", "preferred_username"),
         ("sub", "sub")],
        string="Identity claim", default="email", required=True,
        help="Userinfo claim matched (exactly, case-insensitively) against the "
             "Odoo login. Several matching users, or none, means refusal.")
    # Verification du client emetteur du jeton (aud/azp). Le point userinfo
    # accepte le jeton de n'importe quel client du meme fournisseur d'identite,
    # et ne dit pas lequel l'a demande. La verification lit donc les
    # revendications du jeton d'acces lui-meme ; elle suppose un jeton JWT et
    # un client d'installation fixe. Un Client ID vide vaut refus.
    # Active par defaut pour les NOUVELLES fiches (18.0.2.11.1) : les
    # fiches existantes gardent leur valeur, aucune migration ne l'allume.
    token_audience_check = fields.Boolean(
        string="Require install client in token",
        default=True,
        help="Refuse a bearer whose access token was not issued to the OIDC "
             "Client ID above (checked on the token's aud/azp claims). Needs "
             "the identity provider to issue JWT access tokens.")

    # --- Install block (consumed by the kickstart %pre script) ---
    locale = fields.Char(default="fr_CA.UTF-8", required=True)
    keymap = fields.Char(
        default="ca", required=True,
        help="Console keymap written to /etc/vconsole.conf (`localectl "
             "list-keymaps`). This does NOT set the desktop layout — see the "
             "XKB fields below.")
    timezone = fields.Char(
        default="America/Montreal", required=True,
        help="Fallback timezone. A user whose Odoo preference (Preferences > "
             "Timezone) is set overrides this for their own machines.")
    # The graphical session reads XKB, not the console keymap; provisioning one
    # without the other is what left installed machines on a US desktop layout
    # while the TTY was Canadian.
    x_layout = fields.Char(
        "XKB layout", default="ca",
        help="Desktop keyboard layout, e.g. 'ca' or 'ca,us' (`localectl "
             "list-x11-keymap-layouts`). Blank falls back to the console keymap.")
    x_variant = fields.Char(
        "XKB variant",
        help="Layout variant, e.g. 'multix' for the CSA Canadian Multilingual "
             "layout (`localectl list-x11-keymap-variants ca`). Blank = the "
             "layout's default variant.")
    x_options = fields.Char(
        "XKB options", default="grp:alt_shift_toggle",
        help="Comma-separated XKB options, e.g. 'grp:alt_shift_toggle' to cycle "
             "layouts with Alt+Shift.")
    hostname_pattern = fields.Char(
        default="bf-{username}",
        help="{username} is replaced with the provisioning user's login (local part). "
             "The result is made a valid host name: lowercase letters, digits and "
             "hyphens, 63 characters at most.")
    root_mode = fields.Selection(
        [("locked", "Locked"), ("enabled", "Enabled")],
        default="locked", required=True)

    # --- Zero-touch install image + OIDC bootstrap (consumed by the public
    #     /blue-fox-install.ks kickstart served by bf_zerotouch_install, BEFORE
    #     the machine has any identity). These used to live in a separate
    #     bf.zerotouch.tenant model; they were folded in here so a tenant is one
    #     Policy row. The kickstart is fetched anonymously at GRUB time, so none
    #     of these are secret (image ref + public OIDC endpoints). ---
    slug = fields.Char(
        help="Short tenant id baked into the kickstart hostname seed + server "
             "logs, e.g. 'bf'. Falls back to the first label of the domain.")
    tenant_name = fields.Char(
        "Tenant Display Name",
        help="Human name baked into the kickstart comment + tenant.json (read by "
             "the firstboot welcome wizard). Falls back to the company name. Kept "
             "distinct because the OS label (e.g. 'Example Inc.') can differ from "
             "the Odoo company record name (e.g. 'Example').")
    oci_image_ref = fields.Char(
        "OCI Image",
        help="ghcr.io image the installer rebases to, e.g. "
             "ghcr.io/example/blue-fox-os:latest. Required to serve "
             "a zero-touch kickstart for this org; blank disables /blue-fox-install.ks.")
    addsupport = fields.Char(
        "Secondary Locale", default="en_CA.UTF-8",
        help="Secondary locale offered at install (kickstart lang --addsupport).")
    keyboard_x = fields.Char(
        "X Layouts", default="'ca','us'",
        help="X keyboard layouts for the installer (kickstart keyboard --xlayouts).")
    authentik_device_url = fields.Char(
        "Authentik Device URL",
        help="OIDC device-authorization endpoint the %pre device flow starts, e.g. "
             "https://auth.example.com/application/o/device/")
    authentik_token_url = fields.Char(
        "Authentik Token URL",
        help="OIDC token endpoint the %pre device flow polls, e.g. "
             "https://auth.example.com/application/o/token/")
    oidc_client_id = fields.Char(
        "OIDC Client ID", default="blue-fox-os",
        help="Public OIDC client id used by the install-time device flow.")

    # --- Nextcloud : identifiants obtenus en arriere-plan -----------------
    # Le %pre echange le jeton de l'operateur (RFC 8693) contre un jeton
    # destine au fournisseur Nextcloud, et s'en sert une fois pour frapper un
    # mot de passe d'application. Le premier demarrage n'a alors plus aucun
    # SSO a redemander a la personne qui vient d'autoriser l'installation.
    #
    # Les deux champs vides = degradation prevue, pas panne : l'agent
    # d'accueil reprend le parcours SSO par navigateur.
    nextcloud_url = fields.Char(
        "Nextcloud URL",
        help="Racine de l'instance Nextcloud du locataire, p. ex. "
             "https://nextcloud.example.com. Sert au %pre pour frapper le mot "
             "de passe d'application, et à l'agent pour le montage rclone.")
    nextcloud_oidc_client_id = fields.Char(
        "Nextcloud OIDC Client ID",
        help="client_id du fournisseur Nextcloud dans Authentik. Sert "
             "d'audience à l'échange de jetons RFC 8693. Ce n'est pas un "
             "secret. ⚠️ Le fournisseur CIBLE doit par ailleurs déclarer "
             "fédérer avec le client d'installation côté Authentik "
             "(jwt_federation_providers), sinon l'échange est refusé avec "
             "invalid_target.")
    # Coffre de l'organisation : servi au poste dans
    # services.vaultwarden.url, pour qu'une image ne pointe plus le coffre de
    # l'editeur de l'image chez une autre organisation. bf_policy_live le reprend
    # (live_vault_url en est un champ lie).
    vault_url = fields.Char(
        "Vault URL (Vaultwarden)",
        help="Root of the organisation's password vault, e.g. "
             "https://vault.example.com. Served to machines in "
             "services.vaultwarden.url (https only) to preconfigure "
             "Bitwarden.")

    # --- Seat login (sssd against the Authentik LDAP outpost) ---
    login_mode = fields.Selection(
        [("local", "Local accounts"),
         ("sssd", "Authentik LDAP (sssd)")],
        default="sssd", required=True,
        help="'sssd' syncs the Linux seat login with Authentik via the LDAP outpost.")
    # Compte de secours local (bfos-secours).
    # ⚠️ DEFAUT A VRAI, et c'est voulu : une organisation qui n'a rien decide ne
    # doit pas perdre en silence un chemin de recuperation. Le poste traite
    # d'ailleurs une cle ABSENTE comme « oui ». Le couper est un choix explicite.
    break_glass_account = fields.Boolean(
        "Compte de secours local", default=True,
        help="Crée bfos-secours, ouvert sur la phrase du disque séquestrée. "
             "Décoché : le compte est retiré à l'installation. ⚠️ Sans lui, "
             "root verrouillé et sssd seul, si l'annuaire est injoignable AVANT "
             "la première connexion, personne n'ouvre de session localement ; "
             "la récupération passe alors par un démarrage de secours et la "
             "phrase LUKS séquestrée. Ignoré en mode local : le poste garde le "
             "compte plutôt que de laisser une machine sans porte d'entrée.")
    ldap_uri = fields.Char(string="LDAP outpost URI",
                           help="e.g. ldaps://ldap.example.com:636")
    ldap_base_dn = fields.Char(string="LDAP base DN",
                               help="e.g. dc=ldap,dc=goauthentik,dc=io")
    # --- Identite de liaison de l'annuaire ---------------------------------
    # L'avant-poste LDAP d'Authentik NE SERT PAS les recherches anonymes :
    # sans compte de service, sssd ne resout aucun utilisateur et la session
    # est refusee avant meme qu'un mot de passe soit demande. Mesure
    # sur un avant-poste reel, pas une lecture de documentation.
    ldap_bind_dn = fields.Char(
        string="LDAP bind DN",
        help="Compte de service qui fait les recherches d'annuaire, p. ex. "
             "cn=svc-bfos-ldap,ou=users,DC=example,DC=com. Chez Authentik, un "
             "jeton d'intention app_password sert de mot de passe.")
    # Chiffre au repos avec la MEME cle Fernet que le sequestre de disque : un
    # dump vole ne rend pas le compte de service de l'annuaire. La colonne est
    # sous groups= pour la meme raison que la phrase de passe — administrer
    # Odoo ne doit pas valoir « lire l'annuaire de tout le monde ».
    ldap_bind_password_enc = fields.Char(
        "Mot de passe de liaison (chiffré)", copy=False, readonly=True,
        groups="bf_policy.group_disk_escrow_read")
    # Champ de SAISIE, jamais stocke : il ne rend jamais la valeur, il ne fait
    # que la prendre. Un fields.Char stocke aurait une vraie colonne en clair,
    # et un TransientModel aussi (voir BfPolicyMachineReveal).
    ldap_bind_password = fields.Char(
        string="Mot de passe de liaison", store=False,
        compute="_compute_ldap_bind_password",
        inverse="_inverse_ldap_bind_password",
        help="Saisir pour remplacer. Laisser vide ne change rien : le champ "
             "n'affiche jamais la valeur en place.")

    def _compute_ldap_bind_password(self):
        # Ne jamais rendre la valeur : ce champ est une porte d'entree.
        for rec in self:
            rec.ldap_bind_password = ""

    def _inverse_ldap_bind_password(self):
        for rec in self:
            valeur = (rec.ldap_bind_password or "").strip()
            if not valeur:
                # Un formulaire renvoie toujours "" puisque le compute rend "".
                # Traiter ca comme un effacement viderait le mot de passe a
                # chaque enregistrement de la fiche.
                continue
            rec.sudo().ldap_bind_password_enc = escrow.encrypt(valeur)

    def _read_ldap_bind_password(self):
        """Rend le mot de passe de liaison en clair, ou "" s'il n'y en a pas.

        Sert la politique : le poste en a besoin pour ecrire sssd.conf. Ne
        leve pas — une cle de chiffrement absente ou une valeur illisible
        doivent laisser le reste de la politique partir, l'installateur ayant
        sa propre garde qui refuse bruyamment un mode sssd incomplet.
        """
        self.ensure_one()
        chiffre = self.sudo().ldap_bind_password_enc or ""
        if not chiffre:
            return ""
        try:
            return escrow.decrypt(chiffre)
        except Exception as exc:  # noqa: BLE001
            _logger.warning(
                "bf_policy: mot de passe de liaison LDAP illisible pour "
                "l'organisation %s : %s", self.id, exc)
            return ""

    # --- Policies ---
    offline_login = fields.Boolean(
        string="Allow offline login", default=True,
        help="Log in with the last-used password when offline (sssd credential cache). "
             "First login must be online to populate the cache.")
    offline_max_days = fields.Integer(
        string="Offline validity (days)", default=7,
        help="Days the cached password stays valid offline. 0 = never expires.")
    mfa_required = fields.Boolean(
        string="MFA required to enrol a machine", default=True,
        help="The person who installs a machine must have signed in to the "
             "identity provider with a second factor (\"mfa\" in the "
             "token's amr claim). Otherwise the installer receives no policy "
             "and enrols nothing: the machine is installed standalone, "
             "unmanaged.\n"
             "Daily session logins on the machine (sssd/LDAP) remain "
             "password-only: this setting does not add a second factor at "
             "the login screen.")
    auto_lock_minutes = fields.Integer(
        string="Auto-lock (minutes)", default=15,
        help="Idle minutes before the session locks, from 1 to 1440. "
             "0 = not enforced: the machine keeps its local setting.")

    # --- TPM2 auto-unlock (LUKS) ---
    # Enrolled at first boot by the welcome agent, not at install time:
    # systemd-cryptenroll needs the existing passphrase, which Anaconda never
    # stores in cleartext.
    tpm_autounlock = fields.Boolean(
        string="TPM2 auto-unlock",
        default=False,
        help="Bind the LUKS volume to the machine's TPM2 so the disk unlocks "
             "without typing the passphrase at boot. The passphrase is KEPT as "
             "a recovery method — enrolling the TPM never removes it.\n"
             "Trade-off: with no PIN, anyone who powers on the machine reaches "
             "the login screen with the disk already unlocked. At-rest "
             "protection then rests on the session password alone.")
    tpm_pcrs = fields.Char(
        string="TPM2 PCRs", default="7",
        help="Platform Configuration Registers the enrolment is sealed to. "
             "7 = Secure Boot state: survives kernel and firmware updates, "
             "breaks (falls back to passphrase) if Secure Boot is turned off. "
             "Adding 0 also seals to the firmware itself — safer, but a BIOS "
             "update then forces the passphrase.")

    # --- Disk passphrase escrow ---
    # The counterpart to tpm_autounlock above. The TPM removes the daily typing;
    # this removes the day the passphrase is lost and the TPM refuses to hand
    # the key back (Secure Boot off, firmware swap, dead board).
    disk_escrow = fields.Boolean(
        string="Escrow disk passphrase",
        default=False,
        help="Have the installer generate the LUKS passphrase and deposit it "
             "here, instead of a human typing one nobody records.\n"
             "Only ever written at install time, while the operator's bearer is "
             "in hand. Stored encrypted with a key that lives OUTSIDE the "
             "database, so a stolen dump does not open a single disk.\n"
             "Off by default, and inert on existing machines: a fleet installed "
             "before this was enabled keeps its typed passphrases.")

    # --- Revocation ou depart de la personne ---
    # CE QUE CE REGLAGE CHANGE, ET CE QU'IL NE CHANGE PAS
    # Revoquer un poste (bouton de la fiche) lui coupe sa politique : il tombe
    # en 401 a la synchronisation suivante et garde sa derniere configuration
    # connue. Sortir la personne du groupe autorise fait la meme chose, en 403.
    # Dans les deux cas, AUCUNE donnee du disque n'est touchee, et le mot de
    # passe en cache reste valide hors ligne pendant `offline_max_days`.
    #
    # Ce reglage dit ce que le poste doit faire de lui-meme quand l'ordre lui
    # parvient : fermer la fenetre hors ligne (« lock ») ou detruire les
    # emplacements de cles LUKS, ce qui rend le volume definitivement illisible
    # (« wipe »).
    #
    # ⚠️ IL NE DECLENCHE RIEN TOUT SEUL. C'est le defaut propose quand on pose
    # un ordre sur une fiche de poste, et rien d'autre : un reglage
    # d'organisation qui effacerait des postes au moment ou on le change serait
    # une arme a feu avec une detente a la place du cran de surete.
    revoke_action = fields.Selection(
        [("lock", "Verrouiller le compte sur le poste"),
         ("wipe", "Effacer le poste")],
        string="Au depart de la personne", default="lock", required=True,
        help="Ce que l'on propose de faire du poste installe quand la personne "
             "quitte l'organisation ou que le poste est revoque.\n"
             "Verrouiller : le poste purge son cache d'identifiants, donc la "
             "session hors ligne cesse tout de suite au lieu de durer encore "
             "le nombre de jours de « Offline validity ». Le disque reste "
             "intact.\n"
             "Effacer : le poste detruit les emplacements de cles LUKS de ses "
             "volumes chiffres, puis redemarre. Le disque devient illisible, "
             "en une fraction de seconde et sans reecrire un seul secteur. "
             "Irreversible, y compris pour vous.\n"
             "Dans les deux cas, rien ne part d'ici : l'ordre se pose poste "
             "par poste, sur sa fiche, par une personne qui porte le droit "
             "dedie.")

    # --- Session defaults ---
    accent_color = fields.Char(default="#29ABE2")
    wallpaper_url = fields.Char()
    clock_format = fields.Selection(
        CLOCK_FORMATS, string="Clock format", default="24h", required=True,
        help="Panel clock format on the org's machines. A person can override "
             "it on their own policy row.")
    mount_ids = fields.One2many("bf.policy.mount", "org_id", string="Default mounts")
    pwa_ids = fields.One2many("bf.policy.pwa", "org_id", string="Default PWAs")

    # --- Applications Flatpak ---
    # Ces deux listes se traduisent en /etc/bluebuild/default-flatpaks/system/
    # {install,remove} sur la machine. Le service system-flatpak-setup (root,
    # premier demarrage + minuterie) combine ainsi :
    #     (liste bakee dans l'image  −  /etc remove)  +  /etc install
    # D'ou une semantique d'AJOUT et de RETRAIT par-dessus la base de l'image,
    # sans code privilegie de notre cote : on ecrit deux fichiers texte.
    app_ids = fields.Many2many(
        "bf.policy.app", "bf_policy_org_app_install_rel", "org_id", "app_id",
        string="Default apps",
        help="Installées en plus de la base bakée dans l'image.")
    app_remove_ids = fields.Many2many(
        "bf.policy.app", "bf_policy_org_app_remove_rel", "org_id", "app_id",
        string="Apps to remove",
        help="Retirées de la base bakée dans l'image (Brave, Thunderbird, "
             "Nextcloud, Bitwarden). Le retrait l'emporte sur l'ajout.")

    # --- Extensions du navigateur ---
    # Imposees a Brave par politique (ExtensionInstallForcelist). Remplacent
    # Floccus, autrefois ecrit en dur par l'agent d'accueil.
    extension_ids = fields.Many2many(
        "bf.policy.extension", "bf_policy_org_extension_rel", "org_id", "extension_id",
        string="Browser extensions",
        help="Installées d'office dans Brave sur les postes de l'organisation. "
             "La personne ne peut pas les retirer.")

    _sql_constraints = [
        ("company_uniq", "unique(company_id)",
         "A policy record already exists for this company."),
    ]

    @api.constrains("oci_image_ref")
    def _check_oci_image_ref(self):
        # Voir _OCI_IMAGE_RE : la valeur part telle quelle dans le shell root
        # de l'installateur. Vide = installation sans intervention coupee.
        for org in self:
            if org.oci_image_ref and not _OCI_IMAGE_RE.fullmatch(org.oci_image_ref):
                raise ValidationError(_(
                    "OCI image must look like "
                    "ghcr.io/organisation/repository:tag (lowercase registry "
                    "and repository, optional tag, optional @sha256 digest), "
                    "with no spaces, quotes or other characters."))

    @api.constrains("auto_lock_minutes")
    def _check_auto_lock_minutes(self):
        for org in self:
            if not 0 <= (org.auto_lock_minutes or 0) <= AUTO_LOCK_MAX:
                raise ValidationError(_(
                    "Auto-lock must be between 0 (not enforced) and %s "
                    "minutes.", AUTO_LOCK_MAX))

    # ------------------------------------------------------------------ helpers
    @api.model
    def _resolve_for_host(self, host):
        """Find the active org whose domain matches a request Host (port
        stripped, case-insensitive). Returns a recordset (empty if no match).

        Mirrors bf.zerotouch.tenant._resolve_for_host so the policy plane routes
        by the same domain the operator typed at GRUB."""
        if not host:
            return self.browse()
        # X-Forwarded-Host can be a comma chain; keep the first, drop any port.
        h = host.split(",")[0].split(":")[0].strip().lower()
        if not h:
            return self.browse()
        # =ilike with no wildcards = exact case-insensitive match.
        return self.search([("domain", "=ilike", h)], limit=1)

    @api.model
    def _select_for_host(self, host):
        """Pick the org to serve /api/v1/policy/me for a request host.

        Returns ``(org, status)``:
          - ``(org, None)``      — a tenant to serve.
          - ``(empty, 404)``     — host matched nothing and several orgs exist;
                                    refuse rather than leak another tenant.
          - ``(empty, 503)``     — no org configured at all.

        With a single active org, that row is served regardless of host
        (single-tenant back-compat, the common case)."""
        org = self._resolve_for_host(host)
        if org:
            return org, None
        count = self.search_count([])
        if count == 1:
            return self.search([], limit=1), None
        if count == 0:
            return self.browse(), 503
        return self.browse(), 404

    @api.private
    def is_user_authorized(self, user) -> bool:
        """Whether `user` may provision a machine under this org's policy.

        Rejoue a chaque synchronisation d'un poste, pas seulement a
        l'installation. Les trois premiers refus valent dans TOUS les modes :
        « any » veut dire « tout usager interne de la societe », jamais « toute
        session Odoo ».
        """
        self.ensure_one()
        user = user.sudo().with_context(active_test=False)
        if not user or not user.active or user.share:
            return False
        if "company_ids" in user._fields and self.company_id not in user.company_ids:
            return False
        if self.provision_mode == "any":
            return True
        if self.provision_mode == "group":
            return bool(user.groups_id & self.provision_group_ids)
        if self.provision_mode == "allowlist":
            return user in self.provision_user_ids
        return False

    def _install_prefs(self, user, override) -> dict:
        """Resolve the install-block locale/keyboard/timezone for one user.

        Precedence is uniform — explicit per-user override, then the org default
        — with one addition: the timezone also consults the user's own Odoo
        preference (res.users.tz) before falling back to the org. That is the
        value the person already maintains for their calendar and reports, so
        making them restate it in a policy row would just invite drift. An
        explicit override still wins over it, which is what lets you pin a
        shared machine to a timezone that isn't its operator's.
        """
        self.ensure_one()

        def pick(field, fallback):
            value = (override[field] or "").strip() if override else ""
            return value or fallback

        return {
            "locale": pick("locale", self.locale),
            "keymap": pick("keymap", self.keymap),
            "timezone": pick("timezone", (user.tz or "").strip() or self.timezone),
            "x_layout": pick("x_layout", self.x_layout or ""),
            "x_variant": pick("x_variant", self.x_variant or ""),
            "x_options": pick("x_options", self.x_options or ""),
        }

    def _clock_for(self, user, override, timezone) -> dict:
        """The `session.clock` block.

        The second clock is not a setting: it appears exactly when the person's
        effective timezone differs from the org's, showing the org's. That is
        the situation it exists for (someone in Auckland working for a Montreal
        company), and a toggle would only let the two drift apart.
        """
        self.ensure_one()
        fmt = self.clock_format or "24h"
        if override and override.clock_format and override.clock_format != "inherit":
            fmt = override.clock_format
        org_tz = (self.timezone or "").strip()
        second = org_tz if org_tz and timezone and org_tz != timezone else None
        return {"format": fmt, "second_timezone": second}

    def _avatar_for(self, user) -> str:
        """The person's photo as base64, or "".

        The employee record first, since that is where HR keeps the photo; the
        user's own avatar otherwise. 256 px is plenty for a login-screen face
        and keeps the policy small (it is fetched by the installer too).
        """
        self.ensure_one()
        image = False
        if "hr.employee" in self.env:
            employees = self.env["hr.employee"].sudo().with_context(
                active_test=False).search([("user_id", "=", user.id)])
            employee = (employees.filtered(
                lambda e: e.company_id == self.company_id) or employees)[:1]
            image = employee.image_256 if employee else False
        image = image or user.sudo().image_256
        if not image:
            return ""
        if isinstance(image, bytes):
            image = image.decode("ascii")
        try:
            raw = base64.b64decode(image, validate=True)
        except (binascii.Error, ValueError):
            return ""
        if not raw.startswith(_AVATAR_SIGNATURES):
            return ""
        return image

    def _hostname_for(self, user) -> str:
        username = (user.login or "user").split("@")[0]
        # Le motif entier, pas seulement le login : un motif saisi a la main
        # (`{username}.poste`, espaces, accents) produirait le meme defaut.
        return _etiquette_dns(
            (self.hostname_pattern or "bf-{username}").replace("{username}", username))

    @staticmethod
    def _domain_of(company) -> str:
        site = (company.website or "").strip()
        for prefix in ("https://", "http://"):
            if site.startswith(prefix):
                site = site[len(prefix):]
        return site.strip("/")

    def _effective_domain(self) -> str:
        """The bare host this org routes on: explicit `domain`, else the
        company website with any leading www. stripped."""
        self.ensure_one()
        domain = (self.domain or self._domain_of(self.company_id)).strip()
        if domain.startswith("www."):
            domain = domain[len("www."):]
        return domain

    def _policy_url(self) -> str:
        """The /api/v1/policy/me URL baked into the kickstart, derived from the
        routing domain so it can never drift from where the policy is served."""
        self.ensure_one()
        domain = self._effective_domain()
        return f"https://{domain}/api/v1/policy/me" if domain else ""

    def _kickstart_vars(self) -> dict:
        """Map this org to the {{PLACEHOLDER}} dict the zero-touch kickstart
        template expects. The single source of truth that used to live in
        bf.zerotouch.tenant.to_template_vars(). The controller adds the computed
        GENERATED_AT / PROVISION_SCRIPT / APPLY_SCRIPT placeholders on top."""
        self.ensure_one()
        domain = self._effective_domain()
        slug = (self.slug or domain.split(".")[0] or "bf").strip()
        return {
            "TENANT_SLUG": slug,
            "TENANT_NAME": self.tenant_name or self.company_id.name or "",
            "TENANT_DOMAIN": domain,
            "OCI_IMAGE_REF": self.oci_image_ref or "",
            "LANG": self.locale or "",
            "ADDSUPPORT": self.addsupport or "",
            "KEYBOARD_VC": self.keymap or "",
            "KEYBOARD_X": self.keyboard_x or "",
            "TIMEZONE": self.timezone or "",
            "AUTHENTIK_DEVICE_URL": self.authentik_device_url or "",
            "AUTHENTIK_TOKEN_URL": self.authentik_token_url or "",
            "OIDC_CLIENT_ID": self.oidc_client_id or "",
            "POLICY_URL": self._policy_url(),
        }

    def _extensions_for(self, override) -> list[dict]:
        """Extensions imposees a la personne : org + ajouts, moins ses retraits.

        Meme regle de conflit que les applications : le retrait l'emporte.
        Une extension archivee ne part pas : l'ORM l'ecarte deja des many2many
        (verifie par essai et par mutation, un filtre `active` ici ne mordait pas).
        """
        self.ensure_one()
        skip = set(override.extension_remove_ids.ids) if override else set()
        chosen = self.extension_ids | (override.extension_ids if override else
                                       self.env["bf.policy.extension"])
        domain = self._effective_domain()
        return [ext._policy_entry(domain)
                for ext in chosen.sorted(lambda e: (e.name or "", e.extension_id))
                if ext.id not in skip]

    @api.private
    def get_departure_only_json(self, machine) -> dict:
        """Charge minimale qui ne porte QUE l'ordre de depart.

        POURQUOI ELLE EXISTE
        Le geste de depart le plus courant n'est pas de revoquer un poste, c'est
        de sortir la personne du groupe autorise (ou d'archiver son compte).
        /machine rejoue cette autorisation a chaque synchronisation et repond
        alors 403 : le canal se referme avant que l'ordre ne passe, exactement
        le piege que l'on garde ailleurs. Un poste qui porte un ordre non
        confirme recoit donc ceci, en 200, meme quand son usager n'est plus
        autorise.

        ⚠️ C'EST LE SEUL CHEMIN D'UN ORDRE.
        Elle n'est plus reservee au cas « usager plus autorise » : des qu'un
        ordre attend, c'est ELLE qui est servie, autorise ou pas. La charge v2
        ne porte plus JAMAIS `departure.order`. Deux raisons, chacune suffisante.
        1. Sur le chemin v2, l'ordre atterrissait dans `policy-public.json`
           (0644) : la personne visee y lisait qu'un effacement etait en route,
           et le fichier etait reecrit a chaque passage tant que l'ordre
           echouait.
        2. Un poste dont l'usager etait ENCORE autorise recevait la politique
           v2 avec l'ordre en cle additive — et l'agent du parc, qui ne connait
           pas ce bloc, l'ignorait en sortant 0, unite VERTE. La fiche disait
           « Ordre remis au poste » pour toujours. Avec un schema a elle, cet
           agent tombe sur « reponse hors schema », n'ecrit rien, garde sa
           politique, et SA SYNCHRO LE DIT au lieu de sortir vert.
        Consequence assumee : un poste qui porte un ordre ne recoit plus de
        mise a jour de politique tant que l'ordre est en vol. C'est coherent
        avec ce qu'on lui demande — on ne configure pas un poste qu'on verrouille.

        ⚠️ ELLE NE PEUT PAS ETRE PRISE POUR UNE POLITIQUE, ET C'EST LE POINT.
        Ce qu'affirmait le commentaire d'avant (« un agent d'avant ignore le
        bloc, donc ne fait rien ») etait FAUX : l'agent du parc controle la
        forme par `schema == "bf-policy/v2"` et `install` present, et cette
        charge portait exactement ces deux choses — l'`install: {}` vide etait
        precisement ce qui la faisait passer. Elle devenait alors le
        provisioning.json du poste, qui perdait sa configuration de session
        sans executer l'ordre, et la recevait de nouveau chaque heure puisqu'il
        ne confirmait jamais.

        Elle porte donc SON PROPRE schema (`bf-policy/order-v1`), pas de cle
        `install`, et aucun bloc de politique. L'agent d'avant tombe sur
        « reponse hors schema » et garde sa politique : le bon echec. Le nouvel
        agent reconnait ce schema et n'en tire QUE l'ordre, sans jamais passer
        par l'ecriture de sa politique. `order_only` reste, en ceinture.

        ⚠️ Elle ne nomme plus l'usager non plus : la cible de la purge est
        PORTEE PAR L'ORDRE (`seat_only`, `target_login`), parce que sur un
        poste partage la personne qui part n'est pas forcement l'usager
        d'enrolement, et qu'un `login` vide deduit de la politique faisait
        purger le cache de tous les emprunteurs.
        """
        self.ensure_one()
        return {
            "schema": ORDER_SCHEMA,
            "order_only": True,
            "departure": {
                # ⚠️ SERVIES, ET PAS LUES PAR L'AGENT AUJOURD'HUI. On les
                # garde et on le dit, plutot que de les retirer : elles
                # decrivent la fenetre que le poste referme et ce que
                # l'organisation ferait, et l'agent les journalise. Elles ne
                # declenchent rien, ni ici ni la-bas.
                "on_revoke": self.revoke_action,
                "offline_max_days": self.offline_max_days,
                "order": machine._order_block(),
            },
            "generated_at": fields.Datetime.now().isoformat() + "Z",
        }

    @api.private
    def get_policy_json(self, user, bind_password=True, seat_profile=None,
                        machine=None) -> dict:
        """Merged org-defaults + per-user overrides payload for /api/v1/policy/me.

        ``bind_password=False`` retient le mot de passe de liaison LDAP : /me le
        passe a faux quand le jeton n'a pas ete emis au client d'installation.

        ⚠️ CETTE CHARGE NE PORTE JAMAIS D'ORDRE DE DEPART.
        Elle l'a porte, en cle additive du bloc `departure`, et c'etait un
        defaut a deux tetes : l'ordre finissait dans `policy-public.json`
        (0644), lisible par la personne visee, et un agent qui ne connait pas
        ce bloc l'ignorait en sortant 0 — unite verte, fiche « Ordre remis au
        poste » pour toujours. Un ordre voyage donc dans une charge a lui,
        `bf-policy/order-v1` (voir `get_departure_only_json`), que le
        controleur sert des qu'un ordre attend. ⚠️ `machine` est de retour
        (sieges partages, 18.0.2.12.0) mais UNIQUEMENT pour un poste partage,
        dont il ajoute les emprunteurs et le nom d'hote : rien ici ne depend
        d'un ordre.

        Shared seat (``seat_profile``, 18.0.2.12.0): nobody's personal settings.
        ``user`` is ignored and an EMPTY user is used, so no override, no photo
        and no personal timezone leak onto a machine thirty people use. ⚠️ Do
        not pass an empty user to the personal path instead: ``_avatar_for``
        would search employees with ``user_id = False`` and serve a stranger's
        face. ``machine`` (a seat machine) adds its borrowers and its hostname.
        """
        self.ensure_one()
        if seat_profile:
            user = self.env["res.users"]
        # Une politique en mode sssd sans annuaire ni compte de liaison produit
        # une machine qui n'ouvre AUCUNE session. On le dit dans le
        # journal plutot que par une contrainte : une contrainte casserait la
        # creation de toute organisation laissee au defaut, y compris dans les
        # tests. L'installateur, lui, a sa propre garde et echoue bruyamment.
        if self.login_mode == "sssd" and not (self.ldap_uri and self.ldap_bind_dn):
            _logger.warning(
                "bf_policy: organisation %s servie en login_mode=sssd sans %s — "
                "les machines installees avec cette politique n'ouvriront aucune "
                "session", self.id,
                "ldap_uri" if not self.ldap_uri else "ldap_bind_dn")
        override = self.env["bf.policy.user"].sudo().search(
            [("user_id", "=", user.id), ("company_id", "=", self.company_id.id)],
            limit=1) if user else self.env["bf.policy.user"]
        accent = (override.accent_color if override and override.accent_color
                  else self.accent_color)
        wallpaper = (override.wallpaper_url if override and override.wallpaper_url
                     else self.wallpaper_url)
        mounts = list(self.mount_ids) + (list(override.mount_ids) if override else [])
        pwas = list(self.pwa_ids) + (list(override.pwa_ids) if override else [])
        # Applications : org + usager, dedoublonnees en gardant l'ordre.
        # ⚠️ REGLE DE CONFLIT EXPLICITE : le RETRAIT L'EMPORTE. Une app a la fois
        # dans install et dans remove sort de la liste d'installation. Sans cette
        # regle, le resultat dependrait de l'ordre de lecture des deux fichiers
        # par system-flatpak-setup — c'est-a-dire d'un detail d'implementation
        # amont, ce qui est exactement le genre de comportement qu'on ne veut pas
        # avoir a deviner depuis Odoo.
        app_remove = list(dict.fromkeys(
            [a.flatpak_id for a in self.app_remove_ids]
            + ([a.flatpak_id for a in override.app_remove_ids] if override else [])))
        app_install = [
            fid for fid in dict.fromkeys(
                [a.flatpak_id for a in self.app_ids]
                + ([a.flatpak_id for a in override.app_ids] if override else []))
            if fid not in app_remove
        ]
        # TPM : la surcharge par personne est tri-etat, « inherit » retombe sur
        # la valeur de l'organisation.
        install_prefs = self._install_prefs(user, override)
        if seat_profile:
            # The schema requires user.login: an empty one says « nobody ».
            user_block = {"login": ""}
            seat_apps = seat_profile.app_ids.mapped("flatpak_id")
            seat_remove = seat_profile.app_remove_ids.mapped("flatpak_id")
            app_remove = list(dict.fromkeys(app_remove + seat_remove))
            app_install = [fid for fid in dict.fromkeys(app_install + seat_apps)
                           if fid not in app_remove]
        else:
            user_block = {
                "login": user.login,
                "email": user.email or user.login,
                "display_name": user.name,
            }
            avatar = self._avatar_for(user)
            if avatar:
                user_block["avatar"] = avatar
        tpm_override = override.tpm_autounlock_override if override else "inherit"
        if tpm_override == "on":
            tpm_enabled = True
        elif tpm_override == "off":
            tpm_enabled = False
        else:
            tpm_enabled = bool(self.tpm_autounlock)
        routing = self._effective_domain()
        payload = {
            "schema": "bf-policy/v2",
            "org": {
                "company": self.company_id.name,
                # Nom affiche, comme TENANT_NAME du kickstart.
                "name": self.tenant_name or self.company_id.name or "",
                # Prefer the explicit routing domain; fall back to the website.
                "domain": self.domain or self._domain_of(self.company_id),
            },
            "user": user_block,
            "install": {
                **install_prefs,
                "hostname": self._hostname_for(user),
                "root": self.root_mode,
                "login": {
                    "mode": self.login_mode,
                    "break_glass": bool(self.break_glass_account),
                    "ldap_uri": self.ldap_uri or "",
                    "ldap_base_dn": self.ldap_base_dn or "",
                    "bind_dn": self.ldap_bind_dn or "",
                    # ⚠️ En clair dans la reponse, et il n'y a pas d'autre
                    # facon : le poste doit l'ecrire dans son sssd.conf. La
                    # reponse part en HTTPS a un porteur de jeton deja
                    # authentifie, et chaque machine du parc detient de toute
                    # facon cette valeur dans un fichier 0600.
                    # Servi SEULEMENT en mode sssd (18.0.2.11.0) : un poste en
                    # comptes locaux n'ecrit pas de sssd.conf et n'a aucune
                    # raison de recevoir le compte de service de l'annuaire.
                    "bind_password": (self._read_ldap_bind_password()
                                      if self.login_mode == "sssd"
                                      and bind_password else ""),
                },
            },
            "policies": {
                "offline_login": {
                    "enabled": bool(self.offline_login),
                    "max_offline_days": self.offline_max_days,
                },
                "mfa_required": bool(self.mfa_required),
                "auto_lock_minutes": self.auto_lock_minutes,
                "tpm_autounlock": {
                    "enabled": tpm_enabled,
                    "pcrs": self.tpm_pcrs or "7",
                    # Toujours vrai : `systemd-cryptenroll --tpm2-device` AJOUTE
                    # un keyslot, il n'enleve jamais la phrase de passe. Le champ
                    # est expose pour que l'agent puisse le dire a l'utilisateur.
                    "fallback_passphrase": True,
                },
                # Lu par le %pre AVANT le partitionnement : c'est lui qui decide
                # si l'installateur tire la phrase de passe lui-meme ou la fait
                # taper. `available` dit si ce serveur-ci saurait la ranger —
                # sans cle configuree, le %pre ne doit meme pas essayer.
                "disk_escrow": {
                    "enabled": bool(self.disk_escrow),
                    "available": bool(self.disk_escrow) and escrow.available(),
                },
            },
            "session": {
                "accent_color": accent,
                "wallpaper_url": wallpaper or "",
                "mounts": [{"name": m.name, "remote_path": m.remote_path,
                            "mount_point": m.mount_point} for m in mounts],
                "pwas": [{"name": p.name, "url": p.url, "pinned": bool(p.pinned)}
                         for p in pwas],
                "clock": self._clock_for(user, override, install_prefs["timezone"]),
            },
            # Services du locataire. Lu par le %pre AVANT le premier
            # demarrage : c'est la que se decide si l'installation frappe
            # elle-meme le mot de passe d'application Nextcloud ou si
            # l'agent devra redemander un SSO. Bloc additif, comme "apps".
            # Depuis 18.0.2.15.1 : quatre services, chacun avec une
            # cle `url` toujours presente, chaine https sans barre finale, ""
            # si absente ou pas en https. L'agent superpose ces adresses a
            # celles de l'image ; "" = garder celle de l'image.
            "services": {
                "nextcloud": {
                    "url": _https_url(self.nextcloud_url),
                    "oidc_client_id": (self.nextcloud_oidc_client_id or "").strip(),
                },
                "vaultwarden": {"url": _https_url(self.vault_url)},
                # Origine du fournisseur d'identite, prise de l'adresse du
                # device flow que le kickstart sert deja.
                "authentik": {"url": _https_origin(self.authentik_device_url)},
                "odoo": {"url": (f"https://{routing}"
                                 if _hote_valide(routing) else "")},
            },
            # Bloc additif : le schema bf-policy/v2 n'interdit pas les cles
            # supplementaires, donc pas de bump de version — un agent d'avant
            # cette version l'ignore simplement et n'installe rien de plus.
            "apps": {
                "install": app_install,
                "remove": app_remove,
            },
            # Bloc additif, meme regle que "apps" : un agent d'avant l'ignore.
            "browser": {
                "extensions": self._extensions_for(override),
            },
            # Depart de la personne. Bloc additif, et
            # PUREMENT INFORMATIF : `on_revoke` dit ce que l'organisation
            # ferait, `offline_max_days` rappelle la fenetre hors ligne. Ni
            # l'un ni l'autre ne declenche quoi que ce soit, et l'agent ne les
            # lit pas aujourd'hui — ils sont servis, on le dit, et ils
            # coutent deux cles.
            # ⚠️ PLUS D'`order` ICI, PLUS JAMAIS. Voir
            # `get_policy_json` et `get_departure_only_json` pour les deux
            # raisons : le fichier public en 0644, et l'agent d'avant qui
            # sortait vert en ignorant l'ordre.
            "departure": {
                "on_revoke": self.revoke_action,
                "offline_max_days": self.offline_max_days,
            },
            "generated_at": fields.Datetime.now().isoformat() + "Z",
        }
        if seat_profile:
            self._apply_seat(payload, seat_profile, machine)
        return payload

    def _apply_seat(self, payload, profile, machine=None):
        """Turn an org payload into a shared seat's. Additive for old agents:
        the new ``seat`` block and ``login.allow_*`` keys are ignored by an agent
        that predates them, which is why a shared seat also needs a recent
        image (see the README)."""
        self.ensure_one()
        groups = split_names(profile.login_groups)
        borrowers = split_names(machine.seat_allowed_users) if machine else []
        install = payload["install"]
        install["hostname"] = (machine.hostname if machine
                               else profile._hostname_preview())
        # sssd: access_provider = simple, simple_allow_groups / simple_allow_users.
        # ⚠️ An EMPTY simple_allow_* list lets EVERYONE in. The agent must write
        # a deny-all rule when both lists are empty: a loan machine back on the
        # shelf opens to nobody but the break-glass account.
        install["login"]["allow_groups"] = groups
        install["login"]["allow_users"] = borrowers
        install["login"]["deny_if_empty"] = True
        policies = payload["policies"]
        policies["offline_login"] = {
            "enabled": bool(profile.offline_login),
            "max_offline_days": profile.offline_max_days,
        }
        policies["auto_lock_minutes"] = profile.auto_lock_minutes
        extensions = payload["browser"]["extensions"]
        known = {e.get("id") for e in extensions}
        domain = self._effective_domain()
        extensions.extend(
            ext._policy_entry(domain) for ext in profile.extension_ids
            if ext.extension_id not in known)
        payload["seat"] = {
            "profile": profile.code,
            "name": profile.name,
            "kind": profile.kind,
            "ephemeral_home": bool(profile.ephemeral_home),
            "borrowers": borrowers,
        }


class BfPolicyUser(models.Model):
    _name = "bf.policy.user"
    _description = "Blue Fox Policy — Per-User Overrides"
    _rec_name = "user_id"

    user_id = fields.Many2one("res.users", required=True, ondelete="cascade")
    company_id = fields.Many2one(
        "res.company", required=True, ondelete="cascade",
        default=lambda self: self.env.company)
    accent_color = fields.Char(help="Overrides the org default accent if set.")
    wallpaper_url = fields.Char(help="Overrides the org default wallpaper if set.")
    # Install-block overrides. All blank by default: a user with no override row
    # provisions exactly as before. Timezone is the exception that also has a
    # non-policy source — see BfPolicyOrg._install_prefs.
    locale = fields.Char(help="Overrides the org default locale if set.")
    keymap = fields.Char(help="Overrides the org default console keymap if set.")
    timezone = fields.Char(
        help="Overrides both the org default AND the user's Odoo timezone "
             "preference. Leave blank to let the Odoo preference win.")
    x_layout = fields.Char("XKB layout",
                           help="Overrides the org default desktop layout if set.")
    x_variant = fields.Char("XKB variant",
                            help="Overrides the org default layout variant if set.")
    x_options = fields.Char("XKB options",
                            help="Overrides the org default XKB options if set.")
    # Tri-state on purpose : a plain Boolean cannot distinguish "inherit the
    # org default" from "explicitly off", and TPM auto-unlock is exactly the
    # kind of setting one wants to disable for a single shared machine.
    tpm_autounlock_override = fields.Selection(
        [("inherit", "Inherit from org"), ("on", "Force on"), ("off", "Force off")],
        string="TPM2 auto-unlock", default="inherit", required=True)
    clock_format = fields.Selection(
        [("inherit", "Inherit from org")] + CLOCK_FORMATS,
        string="Clock format", default="inherit", required=True)
    mount_ids = fields.One2many("bf.policy.mount", "user_id", string="Extra mounts")
    pwa_ids = fields.One2many("bf.policy.pwa", "user_id", string="Extra PWAs")
    # Le retrait par personne a un sens ici : une machine BFOS est un poste
    # nominatif (hostname bf-{username}), pas un poste partage.
    app_ids = fields.Many2many(
        "bf.policy.app", "bf_policy_user_app_install_rel", "user_id", "app_id",
        string="Extra apps")
    app_remove_ids = fields.Many2many(
        "bf.policy.app", "bf_policy_user_app_remove_rel", "user_id", "app_id",
        string="Apps to remove")
    extension_ids = fields.Many2many(
        "bf.policy.extension", "bf_policy_user_extension_rel", "user_id", "extension_id",
        string="Extra browser extensions")
    extension_remove_ids = fields.Many2many(
        "bf.policy.extension", "bf_policy_user_extension_remove_rel", "user_id",
        "extension_id", string="Browser extensions to skip",
        help="Extensions de l'organisation qui ne s'imposent pas à cette personne.")

    _sql_constraints = [
        ("user_company_uniq", "unique(user_id, company_id)",
         "This user already has an override record for this company."),
    ]


class BfPolicyMount(models.Model):
    _name = "bf.policy.mount"
    _description = "Blue Fox Policy — Nextcloud/WebDAV Mount"

    name = fields.Char(required=True)
    remote_path = fields.Char(
        required=True, default="/remote.php/dav/files/",
        help="WebDAV path on the Nextcloud server.")
    mount_point = fields.Char(required=True, default="~/Nextcloud")
    org_id = fields.Many2one("bf.policy.org", ondelete="cascade")
    user_id = fields.Many2one("bf.policy.user", ondelete="cascade")

    @api.constrains("org_id", "user_id")
    def _check_owner(self):
        for rec in self:
            if bool(rec.org_id) == bool(rec.user_id):
                from odoo.exceptions import ValidationError
                raise ValidationError(
                    "A mount must belong to exactly one of an org or a user.")


class BfPolicyPwa(models.Model):
    _name = "bf.policy.pwa"
    _description = "Blue Fox Policy — Progressive Web App"

    name = fields.Char(required=True)
    url = fields.Char(required=True)
    pinned = fields.Boolean(default=False)
    org_id = fields.Many2one("bf.policy.org", ondelete="cascade")
    user_id = fields.Many2one("bf.policy.user", ondelete="cascade")

    @api.constrains("org_id", "user_id")
    def _check_owner(self):
        for rec in self:
            if bool(rec.org_id) == bool(rec.user_id):
                from odoo.exceptions import ValidationError
                raise ValidationError(
                    "A PWA must belong to exactly one of an org or a user.")


class BfPolicyApp(models.Model):
    """Catalogue d'applications Flatpak selectionnables dans la politique.

    Pourquoi un catalogue plutot qu'un champ texte : la politique est un ecran
    client. Choisir « Brave » dans une liste est verifiable ; taper
    « com.brave.Browser » a la main ne l'est pas, et une coquille ne se voit
    qu'au premier demarrage d'une machine, quand l'app n'apparait pas.

    Le catalogue couvre tout Flathub (~3 300 applications de bureau), mais la
    vue de selection filtre par defaut sur `recommended` — la courte liste
    approuvee par Blue Fox. Retirer le filtre donne acces au reste. Un ID absent
    du catalogue peut aussi etre cree a la volee : `flatpak_id` est le champ
    d'affichage, donc la creation rapide depuis le champ Many2many prend l'ID.
    """

    _name = "bf.policy.app"
    _description = "Blue Fox Policy — Flatpak Application (Flathub)"
    _order = "recommended desc, name, flatpak_id"
    _rec_name = "flatpak_id"

    flatpak_id = fields.Char(
        required=True, index=True, string="Flatpak ID",
        help="Identifiant Flathub, ex. com.brave.Browser.")
    name = fields.Char(help="Nom lisible, renseigné par la synchronisation Flathub.")
    summary = fields.Char()
    categories = fields.Char(
        help="Catégories AppStream, séparées par des virgules (Network, Office…).")
    recommended = fields.Boolean(
        index=True, default=False, string="Recommandée BF",
        help="Fait partie de la courte liste approuvée. C'est le filtre par "
             "défaut des vues de sélection ; il peut être retiré pour choisir "
             "n'importe quelle application de Flathub.")
    active = fields.Boolean(default=True)

    _sql_constraints = [
        ("flatpak_id_uniq", "unique(flatpak_id)",
         "Cette application est déjà au catalogue."),
    ]

    @api.depends("name", "flatpak_id")
    def _compute_display_name(self):
        for rec in self:
            rec.display_name = (
                f"{rec.name} ({rec.flatpak_id})" if rec.name else (rec.flatpak_id or ""))

    @api.constrains("flatpak_id")
    def _check_flatpak_id(self):
        # Un ID Flatpak est un nom inverse de domaine. On refuse tot ce qui n'en
        # a pas la forme : sinon l'erreur se manifeste sur la machine, au
        # premier demarrage, sous forme d'app silencieusement absente.
        #
        # ⚠️ Un label PEUT commencer par « _ » : Flatpak l'exige quand le segment
        # de domaine commence par un chiffre, ce qu'un nom de type D-Bus
        # interdit. 14 identifiants reels de Flathub en dependent
        # (ca._0ldsk00l.Nestopia, com.github._4lex4.ScanTailor-Advanced…). Motif
        # valide contre les 3 269 identifiants du catalogue : 0 rejet. Ne pas le
        # resserrer sans rejouer cette verification — c'est la 3e version, les
        # deux premieres ayant ete inventees plutot que derivees des donnees.
        import re as _re
        for rec in self:
            fid = (rec.flatpak_id or "").strip()
            if not _re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_-]*(\.[A-Za-z0-9_][A-Za-z0-9_-]*)+", fid):
                from odoo.exceptions import ValidationError
                raise ValidationError(
                    f"« {fid} » n'a pas la forme d'un ID Flatpak "
                    "(nom de domaine inverse, ex. com.brave.Browser).")

    # --- Synchronisation Flathub ------------------------------------------
    # Volontairement MANUELLE (bouton), pas un cron. Un cron hebdomadaire qui
    # echoue en silence laisserait un catalogue perime sans que personne ne le
    # sache ; ici, la personne qui rafraichit voit le resultat.
    FLATHUB_APPSTREAM_URL = "https://dl.flathub.org/repo/appstream/x86_64/appstream.xml.gz"

    @api.model
    def _fetch_flathub_appstream(self) -> bytes:
        """Le telechargement, isole pour que la lecture soit testable sans reseau."""
        import urllib.request

        req = urllib.request.Request(
            self.FLATHUB_APPSTREAM_URL, headers={"User-Agent": "bf_policy/1.0"})
        with urllib.request.urlopen(req, timeout=120) as resp:
            return resp.read()

    @api.model
    def _parse_appstream(self, raw_gz: bytes) -> list[dict]:
        """Lit le catalogue AppStream gzippe et rend une entree par application.

        Un seul telechargement (~10 Mo) couvre ~3 300 applications, au lieu d'un
        appel par application sur /api/v2/appstream/<id>.
        """
        import gzip
        import io
        import xml.etree.ElementTree as ET

        root = ET.parse(io.BytesIO(gzip.decompress(raw_gz))).getroot()
        entries, seen = [], set()
        for comp in root.findall("component"):
            if comp.get("type") not in ("desktop", "desktop-application"):
                continue
            # ⚠️ NE PAS retirer un suffixe « .desktop » : sur Flathub, l'id du
            # composant EST l'id Flatpak, et certaines applications le portent
            # legitimement — app.organicmaps.desktop en est une. Le retirer
            # fabriquait un id inexistant, que la contrainte de forme rejetait
            # ensuite.
            fid = (comp.findtext("id") or "").strip()
            if not fid or fid in seen:
                continue
            seen.add(fid)
            entries.append({
                "flatpak_id": fid,
                "name": (comp.findtext("name") or "").strip() or False,
                "summary": (comp.findtext("summary") or "").strip() or False,
                "categories": ",".join(
                    x.text for x in comp.findall("categories/category") if x.text) or False,
            })
        return entries

    @api.model
    def _upsert_catalogue(self, entries: list[dict]) -> tuple[int, int]:
        """Cree ou met a jour les entrees. Ne touche NI `recommended` NI `active` :
        ce sont des choix de Blue Fox, pas des donnees de Flathub — une
        synchronisation ne doit pas effacer la courte liste approuvee."""
        created = updated = 0
        for entry in entries:
            vals = {k: v for k, v in entry.items() if k != "flatpak_id"}
            existing = self.search([("flatpak_id", "=", entry["flatpak_id"])], limit=1)
            if existing:
                existing.write(vals)
                updated += 1
            else:
                self.create(entry)
                created += 1
        return created, updated

    @api.private
    @api.model
    def action_sync_flathub(self):
        """Rafraichit le catalogue depuis Flathub (bouton, pas de cron)."""
        entries = self._parse_appstream(self._fetch_flathub_appstream())
        created, updated = self._upsert_catalogue(entries)
        _logger.info(
            "bf.policy.app: synchronisation Flathub — %s creees, %s mises a jour, "
            "%s applications vues", created, updated, len(entries))
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "type": "success",
                "title": "Catalogue Flathub synchronise",
                "message": f"{created} ajoutee(s), {updated} mise(s) a jour "
                           f"({len(entries)} applications vues).",
                "sticky": False,
            },
        }


# Etats d'un ordre de depart encore en vol. Tant que l'ordre est dans
# l'un de ces etats, la fiche doit rester ACTIVE : une fiche archivee tombe en
# 401 et le poste ne vient plus rien chercher. « failed » en fait partie a
# dessein — un echec se retente a la synchronisation suivante — et « refused »
# aussi : le poste a dit qu'il n'executera pas cet ordre-la, l'ordre reste donc
# POSE et attend un geste humain, il ne se referme pas tout seul.
_WIPE_EN_COURS = ("ordered", "delivered", "failed", "refused")


def _etat_lisible(machine) -> str:
    """Libelle de `wipe_state` plutot que sa valeur technique.

    Un refus qui dit « delivered » a l'operateur le laisse chercher ; « Ordre
    remis au poste » lui dit ou il en est.
    """
    return dict(machine._fields["wipe_state"].selection).get(
        machine.wipe_state, machine.wipe_state or "")

# Vocabulaire du compte rendu que le poste renvoie sur /departure-done.
# « refused » n'est PAS « failed » : un echec se retente a la
# synchronisation suivante, un refus ne peut pas aboutir tant que sa cause
# n'est pas levee — la garde du poste compare l'UUID de l'ordre a celui de son
# propre /etc/bluefox/machine.json avant de toucher a quoi que ce soit.
#
# ⚠️ QUEL CAS PRODUIT VRAIMENT UN REFUS. Pas une
# reinstallation : elle tire un UUID NEUF, donc `_enrol` cree une fiche neuve
# et l'ancienne reste « remis » a jamais — c'est un autre defaut, pas celui-ci.
# Le seul cas qui produit un refus est un `/etc/bluefox/machine.json` QUI
# N'APPARTIENT PAS AU POSTE : une image restauree sur un autre materiel, un
# poste clone, un disque deplace. Le poste tient alors l'identite d'un autre,
# et sa garde refuse — a raison, c'est elle qui empeche qu'une politique
# recopiee efface le mauvais poste.
# Le geste qui existe : comparer l'UUID de la fiche a celui du poste. S'il
# differe, le poste est un clone — on l'enrole a neuf (il recoit sa propre
# fiche) et on annule cet ordre-ci. S'il concorde, c'est l'ordre qui vise une
# fiche dont le poste n'est plus le porteur : on l'annule.
#
# Sans ce mot, le serveur rendait 400, le poste prenait le 400 pour un refus
# definitif et la fiche restait « ordre remis » pour toujours, alors que le
# poste avait dit explicitement qu'il n'executerait pas.
RESULTATS_DE_COMPTE_RENDU = ("done", "failed", "refused")

# --- Un « done » qui n'a pas tout efface (couplage avec l'agent du poste) ---
# CE QUE LE POSTE FAIT : il pouvait rapporter « done, 1/1 volume(s) efface(s) »
# en ayant laisse INTACT un volume chiffre DU POSTE — le denominateur comptait
# les volumes retenus, pas les volumes chiffres vus, donc un volume ecarte
# disparaissait des deux cotes de la fraction. Depuis son correctif, quand un
# volume ecarte est une entree de /etc/crypttab — donc un volume de ce
# poste-ci —, il rapporte toujours `done` mais son detail COMMENCE par
# « INCOMPLET : n volume(s) non traite(s) (…) ».
#
# POURQUOI `done` ET NON `failed`, choix de l'agent du poste repris ici :
# rapporter `failed` ferait echouer tout poste portant un disque de sauvegarde
# externe declare dans crypttab, c'est-a-dire une fonction morte de plus.
#
# POURQUOI LE PREFIXE EST EN TETE : le detail est borne a 255 caracteres, ici
# comme sur la fiche. Un marqueur en fin de chaine ne survivrait pas a la
# troncature, et c'est precisement le cas ou il y a beaucoup a dire.
#
# ⚠️ CE QUE ÇA CHANGE COTE ODOO, ET C'EST LE BLOQUANT DEPLACE : sans
# traitement, `_close_order` voyait un `done` ordinaire, archivait la fiche,
# affichait « Disque condamne » et levait `disk_escrow_to_drop`. Un gardien
# retirait alors la phrase sequestree d'un disque dont un volume est
# parfaitement lisible — et cet emplacement de cle est celui de la personne
# qui part, qui en connait la phrase.
_PREFIXE_INCOMPLET = "incomplet"


def _dit_incomplet(detail) -> bool:
    """Vrai si le poste annonce un effacement PARTIEL.

    Insensible a la casse et aux espaces de tete : le detail traverse
    `_une_ligne` (qui deja aplatit et strippe) mais `_close_order` est aussi
    appele hors de la route, et la valeur vient d'un client dans les deux cas.
    """
    return str(detail or "").lstrip().lower().startswith(_PREFIXE_INCOMPLET)

# Cle de contexte posee par l'ecran de confirmation d'un ordre, et par lui seul.
_WIPE_CTX = "bf_policy_wipe_from_wizard"
# Cle de contexte des chemins de SERVICE qui ecrivent legitimement un champ
# `wipe_*` : la remise de l'ordre, le compte rendu du poste, l'annulation.
#
# ⚠️ CE QUE CES DEUX CLES FONT, ET CE QU'ELLES NE FONT PAS. Un contexte voyage
# par RPC : il n'arrete pas quelqu'un qui le fabrique expres. C'est pourquoi la
# surcharge de `write` exige AUSSI `self.env.su`, qu'aucun appel distant
# n'obtient. Ce qui arrete une ECRITURE, ce sont les `groups=` sur les champs
# `wipe_*` — un usager sans le droit de gardien ne les ecrit pas, meme
# administrateur d'Odoo. Les cles de contexte ferment autre chose : les
# affordances ordinaires d'Odoo (edition en liste, importation d'un classeur,
# module tiers, script de reprise) ne posent pas un ordre d'effacement par un
# `write` de passage, sans nom d'hote retape, sans auteur et sans trace. C'est
# une ceinture, pas une garantie.
#
# 🔴 ET VOICI CE QUE LES `groups=` NE FERMENT PAS, A DIRE SANS LE MAQUILLER
# (limites assumees, et non corrigees) :
# 1. Un `groups=` cache la LECTURE et l'ECRITURE d'une colonne. Il ne cache ni
#    `search` ni `read_group`. Un `base.group_system` SANS le droit de gardien
#    peut donc chercher quels postes portent un ordre
#    (`search([("wipe_state", "!=", "none")])`), les regrouper par etat, et
#    extraire `wipe_order_id` caractere par caractere avec un oracle de
#    prefixe en `=like`. Il ne le LIT pas ; il le DEVINE. Fermer ça
#    demanderait une `ir.rule` ou un modele separe, pas un `groups=`.
# 2. Le droit de gardien est un ROLE MORT sans `base.group_system` :
#    `ir.model.access.csv` ne donne `bf.policy.machine` qu'a l'administration
#    d'Odoo. La separation ne fonctionne donc que dans UN sens — un
#    administrateur n'est pas gardien, mais un gardien est forcement
#    administrateur. On ne peut pas confier le depart d'un poste a quelqu'un
#    qui n'administre pas Odoo.
_WIPE_SRV_CTX = "bf_policy_wipe_from_service"

# Champs qu'un `write` ordinaire ne touche PAS, en plus de tous les `wipe_*`.
# `disk_escrow_to_drop` est le seul marqueur qui dit qu'un geste humain attend
# sur un disque dont le poste pretend avoir detruit les cles : sans ce nom
# ici, il ne portait pas le prefixe `wipe_` et n'importe quel administrateur
# d'Odoo le faisait disparaitre par un `write` de passage, sans trace et sans
# que personne ne sache qu'il y avait quelque chose a constater.
_CHAMPS_HORS_WRITE = ("disk_escrow_to_drop",)

# Champs dont la reecriture NEUTRALISE un ordre en vol, en silence.
# Reecrire l'UUID d'une fiche qui porte un ordre fait refuser cet ordre par le
# poste POUR TOUJOURS (sa garde compare l'UUID a son propre machine.json) :
# l'effacement est annule sans que personne n'ait eu le droit de l'annuler, et
# sans la ligne de journal qu'« Annuler l'ordre » laisse. Reecrire `hostname`
# detruit la valeur de preuve du nom retape a l'ecran de confirmation.
_CHAMPS_D_IDENTITE = ("machine_uuid", "hostname")

# --- Ce que le poste ANNONCE savoir faire --------
# « Ordre remis au poste » ne voulait pas dire « remis a un agent qui sait le
# lire ». Un poste du parc dont l'image ne porte pas encore `bluefox-wipe`
# recevait l'ordre, l'ignorait en sortant 0 avec une unite VERTE, et la fiche
# affichait « Ordre remis » pour toujours : aucun des deux bouts ne pouvait le
# savoir, parce que le poste n'annoncait aucune version.
# Il l'annonce maintenant a chaque synchronisation, par un en-tete HTTP, et
# l'ecran de confirmation refuse de poser un ordre sur un poste qui ne l'a pas
# annonce — sauf a cocher « poser quand meme, j'assume ».
#
# ⚠️ CONTRAT AVEC L'AGENT DU POSTE : ce nom-la et ces mots-la. L'en-tete porte une
# liste de capacites separees par des virgules ; `departure` est celle qui dit
# que l'agent sait lire une charge `bf-policy/order-v1` et executer son ordre.
EN_TETE_CAPACITES = "X-BFOS-Capabilities"
CAPACITE_DEPART = "departure"
# Borne : la valeur arrive d'un client et finit dans une colonne indexee de
# rien, mais elle finit quand meme en base et dans les journaux.
_CAPACITES_MAX = 128


def capacites_annoncees(brut) -> list[str]:
    """Liste normalisee des capacites d'un en-tete `X-BFOS-Capabilities`.

    Minuscules, sans espaces, dedoublonnee en gardant l'ordre, bornee. Tout ce
    qui n'est pas une chaine vaut liste vide : un poste qui n'annonce rien est
    exactement le cas que l'annonce de capacites veut voir.
    """
    if not isinstance(brut, str):
        return []
    vues = []
    for morceau in brut[:_CAPACITES_MAX].split(","):
        mot = morceau.strip().lower()
        if mot and mot not in vues:
            vues.append(mot)
    return vues


class BfPolicyMachine(models.Model):
    """Un poste installe, enrole a l'installation pour pouvoir se
    re-synchroniser tout seul par la suite.

    POURQUOI CE MODELE EXISTE
    Jusqu'ici, une machine recevait sa politique UNE fois : pendant le %pre de
    l'installation, avec le porteur OIDC de la personne qui installait. Ce
    jeton n'etait pas conserve — a raison. Consequence : modifier la politique
    dans Odoo ne changeait rien sur les postes deja installes ; il fallait
    reinstaller. L'enrolement donne a la machine une identite a elle, distincte
    de celle de son operateur.

    CE QUE LE JETON PERMET, ET RIEN DE PLUS
    Lire la politique fusionnee de SON usager, sur SON organisation. Il n'ouvre
    aucune session Odoo, ne porte aucun droit d'ecriture, et n'est utilisable
    que sur /api/v1/policy/machine. C'est la difference avec un jeton de
    rafraichissement Authentik, qui aurait mis un credential d'USAGER sur
    chaque disque.

    CE QU'ON STOCKE
    Le sha256 du secret, jamais le secret. Personne — pas meme un
    administrateur Odoo — ne peut relire le jeton d'une machine deja enrolee :
    il n'est rendu qu'une fois, dans la reponse a l'enrolement. Un secret de
    256 bits n'a pas besoin de sel ni d'iterations : il n'y a pas de dictionnaire
    a lui opposer.

    REVOCATION
    Archiver la fiche (bouton Revoquer). La machine tombe alors en 401 a la
    synchronisation suivante et garde sa derniere politique connue — un poste
    revoque ne se retrouve pas sans configuration.
    """

    _name = "bf.policy.machine"
    # mail.thread pour UNE raison : un compte rendu de depart qui arrive hors
    # ordre (ordre annule pendant que le poste effacait) ne doit pas se perdre.
    # Le detail de la fiche ne garde que le DERNIER retour ; le fil, lui, garde
    # tous les autres, horodates, avec ce que le poste a dit. Un disque detruit
    # sans trace cote Odoo etait le defaut le plus couteux de l'ordre de depart.
    _inherit = ["mail.thread"]
    _description = "Blue Fox Policy — Machine enrôlée"
    _order = "last_seen desc, id desc"
    _rec_name = "hostname"

    hostname = fields.Char(
        required=True, index=True,
        help="Nom d'hôte appliqué par la politique au moment de l'installation.")
    machine_uuid = fields.Char(
        "UUID machine", required=True, index=True, copy=False, readonly=True,
        help="Identifiant tiré au sort par la machine à l'installation. Une "
             "réinstallation en tire un nouveau : les deux fiches coexistent, "
             "et c'est `Vue le` qui dit laquelle est encore vivante.")
    # ⚠️ `ondelete="cascade"` SUR LES DEUX, ET CELA DEFAIT `unlink`.
    # PostgreSQL supprime la ligne de la fiche AVANT que Python ne voie quoi
    # que ce soit : supprimer un `res.users` ou une `bf.policy.org` efface
    # donc la fiche, l'ordre qu'elle portait, son auteur, son motif et son
    # fil, sans passer par le refus d'`unlink`. Assume, et dit — surcharger
    # `res.users.unlink()` pour aller lire les postes de chaque usager
    # supprime coute plus que ça ne protege, sur un chemin qu'un
    # administrateur emprunte deliberement.
    # LE GESTE SUR : on ARCHIVE un usager, on ne le supprime pas. Odoo le
    # recommande de son cote pour toutes les autres raisons ; ici, c'est ce
    # qui garde la trace d'un ordre.
    org_id = fields.Many2one(
        "bf.policy.org", required=True, ondelete="cascade", index=True,
        help="⚠️ Supprimer cette organisation efface les fiches de ses postes "
             "en cascade, au niveau de la base, sans passer par le refus "
             "d'Odoo : archivez-la plutot.")
    user_id = fields.Many2one(
        "res.users", ondelete="cascade", index=True,
        help="Personne dont la politique fusionnée est servie à ce poste. Vide "
             "pour un poste partagé, qui reçoit celle de son profil.\n"
             "⚠️ Supprimer cet usager efface cette fiche en cascade, au "
             "niveau de la base : l'ordre de depart qu'elle portait, son "
             "auteur, son motif et son fil partent avec elle, sans le refus "
             "que l'on obtient en supprimant la fiche elle-meme. ARCHIVEZ "
             "l'usager qui part, ne le supprimez pas.")
    # --- Poste partage (18.0.2.12.0) ---------------------------------------
    # Un poste partage n'a pas de proprietaire : il appartient a un profil
    # (laboratoire, pret). Exactement l'un des deux est rempli.
    seat_profile_id = fields.Many2one(
        "bf.policy.seat.profile", string="Shared seat profile",
        ondelete="restrict", index=True)
    seat_kind = fields.Selection(related="seat_profile_id.kind")
    seat_allowed_users = fields.Char(
        "Borrowers allowed to log in",
        help="Directory user names that may open a session on this shared seat, "
             "on top of the profile's groups. Written by whoever records a loan; "
             "empty = only the profile's groups.")
    enrolled_by_id = fields.Many2one(
        "res.users", string="Enrolled by", readonly=True, ondelete="set null",
        help="Person who authenticated at install time.")
    # groups= : le hash n'a rien a faire dans une exportation ou un rapport.
    token_hash = fields.Char(
        "Empreinte du jeton", required=True, index=True, copy=False,
        readonly=True, groups="base.group_system")
    enrolled_on = fields.Datetime(
        "Enrôlée le", default=fields.Datetime.now, readonly=True)
    last_seen = fields.Datetime("Vue le", readonly=True)
    last_seen_ip = fields.Char("Dernière IP", readonly=True)
    os_version = fields.Char("Version de l'image", readonly=True)
    # ce que le fournisseur d'identite a vu a l'enrolement (amr du
    # jeton, p. ex. « pwd, mfa »). Pas un secret ; dit apres coup si un poste
    # a ete installe avec un second facteur.
    enrol_amr = fields.Char(
        "Methodes d'authentification a l'enrolement", readonly=True,
        copy=False,
        help="Revendication amr du jeton qui a enrole ce poste (p. ex. "
             "« pwd, mfa »). Vide pour un poste enrole avant 18.0.2.15.1 ou "
             "avec un jeton sans cette revendication.")
    sync_count = fields.Integer("Synchronisations", default=0, readonly=True)
    # --- Ce que l'agent du poste a ANNONCE savoir faire -------
    # PAS de groups= : savoir quelle version d'agent tourne sur un poste n'est
    # pas lire un ordre, et c'est l'exploitation courante qui en a besoin —
    # c'est meme la seule facon de repondre a « sur combien de postes du parc
    # un ordre de depart s'executerait-il vraiment ? ».
    last_seen_capabilities = fields.Char(
        "Capacites annoncees", readonly=True, copy=False,
        help="Ce que l'agent du poste a annonce a sa derniere synchronisation, "
             "par l'en-tete HTTP " + EN_TETE_CAPACITES + ". Vide pour un poste "
             "dont l'image est anterieure a cette version : il n'annonce rien, "
             "et il n'y a aucune facon de le deviner.")
    agent_departure_capable = fields.Boolean(
        "Sait executer un ordre de depart", readonly=True, copy=False,
        help="Vrai quand la derniere synchronisation a annonce la capacite "
             "« " + CAPACITE_DEPART + " ». ⚠️ Faux ne veut pas dire « ne sait "
             "pas » pour un poste qui ne s'est jamais synchronise depuis la "
             "montee : ça veut dire « on ne le sait pas ». C'est pour ça que "
             "l'ecran de confirmation refuse plutot que de parier.")
    capabilities_seen_on = fields.Datetime(
        "Capacites vues le", readonly=True, copy=False,
        help="Date de la synchronisation qui a annonce ces capacites.")
    active = fields.Boolean(default=True)

    # --- Sequestre de la phrase de passe du disque -------------------------
    # groups= : meme un administrateur Odoo ne lit pas cette colonne sans le
    # droit dedie. C'est la seule facon d'avoir un sequestre ET une separation
    # des roles ; sinon « qui peut administrer Odoo » devient « qui peut ouvrir
    # tous les disques du parc », ce que personne n'a jamais decide.
    disk_passphrase_enc = fields.Char(
        "Phrase de passe (chiffrée)", copy=False, readonly=True,
        groups="bf_policy.group_disk_escrow_read")
    # PAS de groups= ici, a dessein : savoir QU'UNE cle existe n'est pas la
    # lire, et l'exploitation courante a besoin de le voir pour reperer les
    # postes non couverts.
    disk_escrowed_on = fields.Datetime("Séquestrée le", readonly=True, copy=False)
    disk_escrowed = fields.Boolean(
        "Phrase séquestrée", compute="_compute_disk_escrowed", store=False,
        help="Une phrase de passe de disque est en dépôt pour cette machine.")
    disk_reveal_count = fields.Integer(
        "Révélations", default=0, readonly=True, copy=False)
    disk_last_revealed_on = fields.Datetime(
        "Dernière révélation", readonly=True, copy=False)
    disk_last_revealed_by = fields.Many2one(
        "res.users", string="Révélée par", readonly=True, copy=False)
    # ⚠️ PAS de groups= ici non plus, et surtout PAS d'effacement automatique :
    # un compte rendu « fait » arrive sur la seule parole du poste. Qui garde
    # le portable, connait sa phrase LUKS et lit son `order_id` dans
    # policy-public.json (0644) peut annoncer un effacement qui n'a pas eu
    # lieu. L'effacement qui ne se produit pas est une limite assumee ; perdre
    # la cle de recuperation d'un disque parfaitement lisible ne l'est pas. Le
    # compte rendu MARQUE donc le sequestre a retirer, et c'est un geste humain
    # (bouton « Retirer le sequestre ») qui l'efface.
    disk_escrow_to_drop = fields.Boolean(
        "Sequestre a retirer", readonly=True, copy=False,
        help="Le poste a dit avoir detruit ses emplacements de cles. C'est SA "
             "parole, pas une verification : la phrase de passe reste en depot "
             "jusqu'a ce que quelqu'un constate l'etat du disque et presse "
             "« Retirer le sequestre ».")

    # --- Ordre de depart : verrouiller ou effacer ------
    # L'ORDRE VOYAGE AVANT LA REVOCATION, JAMAIS APRES
    # Une machine revoquee ne parle plus au serveur : elle ne recevrait donc
    # jamais un ordre emis apres coup. L'ordre se pose sur une fiche ENCORE
    # ACTIVE, la machine le recupere a sa synchronisation suivante, et c'est sa
    # confirmation qui archive la fiche — pour un effacement seulement, un
    # poste verrouille devant continuer a recevoir sa politique.
    # `action_revoke` refuse donc de couper un poste qui porte un ordre non
    # remis.
    #
    # ⚠️ TOUS CES CHAMPS SONT SOUS `groups=`, COMME LA PHRASE DE PASSE
    # SEQUESTREE. Les droits passent par les DONNEES et non par un bouton :
    # sans ça, un `write` ordinaire — compte API, script de reprise, module
    # tiers, edition en liste — posait un vrai ordre d'effacement sans l'ecran,
    # sans nom d'hote retape et sans auteur, et l'action « Archiver » de la
    # liste contournait le refus de `action_revoke` par le meme chemin. Voir
    # aussi la surcharge de `write`.
    wipe_state = fields.Selection(
        [("none", "Aucun"),
         ("ordered", "Ordre pose, pas encore remis"),
         ("delivered", "Ordre remis au poste"),
         ("done", "Execute et confirme par le poste"),
         ("failed", "Le poste a signale un echec"),
         ("refused", "Le poste REFUSE d'executer cet ordre")],
        string="Ordre de depart", default="none", required=True,
        readonly=True, copy=False, index=True,
        groups="bf_policy.group_machine_wipe")
    wipe_mode = fields.Selection(
        [("lock", "Verrouiller le compte sur le poste"),
         ("wipe", "Effacer le poste")],
        string="Nature de l'ordre", readonly=True, copy=False,
        groups="bf_policy.group_machine_wipe",
        help="Ce qui a ete demande a ce poste-ci, fige au moment ou l'ordre a "
             "ete pose. Changer le reglage de l'organisation apres coup ne "
             "change pas un ordre deja en route.")
    # PAS un secret, et il ne faut pas le faire passer pour tel : le poste
    # s'authentifie avec son jeton de machine, deja secret. Cet identifiant
    # sert a UNE chose, nommer l'ordre, pour qu'un compte rendu en retard (un
    # ordre annule puis repose, un poste qui rejoue son enrolement sous le
    # meme UUID) ne ferme pas l'ordre du jour.
    # ⚠️ « Pas un secret » n'est pas « a publier » : voir plus haut, un
    # oracle de prefixe en `=like` le reconstitue sans le lire, et la note du
    # fil n'en garde que l'amorce pour cette raison.
    wipe_order_id = fields.Char(
        "Identifiant de l'ordre", readonly=True, copy=False, index=True,
        groups="bf_policy.group_machine_wipe",
        help="Tire au sort quand l'ordre est pose. Le poste le renvoie avec "
             "son compte rendu ; un identifiant qui ne correspond pas est "
             "refuse.")
    wipe_ordered_on = fields.Datetime(
        "Ordre pose le", readonly=True, copy=False,
        groups="bf_policy.group_machine_wipe")
    wipe_ordered_by = fields.Many2one(
        "res.users", string="Ordre pose par", readonly=True, copy=False,
        groups="bf_policy.group_machine_wipe")
    wipe_delivered_on = fields.Datetime(
        "Ordre remis le", readonly=True, copy=False,
        groups="bf_policy.group_machine_wipe",
        help="Premiere fois que le poste a recu cet ordre. Tant que la case "
             "est vide, le poste ne s'est pas synchronise depuis.")
    wipe_closed_on = fields.Datetime(
        "Confirme par le poste le", readonly=True, copy=False,
        groups="bf_policy.group_machine_wipe",
        help="Date du compte rendu du poste. C'est SA parole : une "
             "verification de l'etat reel du disque est un autre geste.")
    wipe_reason = fields.Char(
        "Motif", readonly=True, copy=False,
        groups="bf_policy.group_machine_wipe",
        help="Ce qui a ete inscrit au moment de poser l'ordre. Garde pour "
             "savoir, dans six mois, pourquoi ce poste a ete verrouille ou "
             "efface.\n"
             "⚠️ Reste sur la fiche et ne part PAS au poste : servi, il "
             "finissait dans policy-public.json (0644), ou la personne visee "
             "lisait la note des ressources humaines.")
    wipe_detail = fields.Char(
        "Dernier retour du poste", readonly=True, copy=False,
        groups="bf_policy.group_machine_wipe")
    wipe_failures = fields.Integer(
        "Echecs signales", default=0, readonly=True, copy=False,
        groups="bf_policy.group_machine_wipe",
        help="Un echec ne retire pas l'ordre : le poste le retentera a sa "
             "synchronisation suivante, et le compteur dit combien de fois il "
             "a bute. Un compteur qui grimpe demande un regard, pas une "
             "attente de plus.")
    # Un compteur A PART, et non `wipe_failures` : un refus ne se retentera
    # pas tout seul. Les melanger ferait lire « 4 echecs » la ou il faut lire
    # « le poste refuse, et il faudra regler quelque chose ».
    wipe_refusals = fields.Integer(
        "Refus signales", default=0, readonly=True, copy=False,
        groups="bf_policy.group_machine_wipe",
        help="Le poste a refuse d'executer cet ordre, et il a dit pourquoi "
             "dans « Dernier retour du poste ». Un refus ne se retente pas de "
             "lui-meme : l'ordre reste pose, et il attend un geste — corriger "
             "la fiche, ou annuler l'ordre.")
    # --- Qui est visee par l'ordre ----------
    # C'EST L'ORDRE QUI PORTE SA CIBLE, PAS LA POLITIQUE.
    # Le poste deduisait la personne a purger de `policy["user"]["login"]`. Sur
    # un poste PARTAGE, cette cle vaut "" — et un login vide faisait purger le
    # cache de TOUS les emprunteurs, qui n'avaient rien demande : avec un
    # annuaire injoignable, plus aucun compte n'ouvrait de session. La personne
    # qui part n'est pas forcement l'usager d'enrolement.
    # ⚠️ DEFAUT A FAUX, ET CE N'EST PAS UN DETAIL D'ERGONOMIE.
    # Coche, le poste s'en tient a `sss_cache -u <cible>` : ça INVALIDE le
    # cache, ça ne retire PAS le mot de passe hache. Une session hors ligne
    # reste donc ouvrable. Ce qui ferme vraiment la fenetre, c'est le chemin
    # complet — `sss_cache -E`, arret de sssd, retrait des bases de cache.
    # Le poste PERSONNEL est le cas courant et la raison d'etre du mode
    # « verrouiller » : son defaut doit fermer la fenetre, sinon la fiche
    # afficherait « execute et confirme » pendant que la personne qui part
    # garde une session ouvrable tout le reste de `offline_max_days`.
    # Le poste PARTAGE est le cas particulier, et c'est la qu'on coche.
    wipe_seat_only = fields.Boolean(
        "Poste partage : ne viser que cette personne", default=False,
        readonly=True, copy=False,
        groups="bf_policy.group_machine_wipe",
        help="A cocher pour un POSTE PARTAGE, ou purger tout le cache "
             "fermerait la porte aux autres emprunteurs : le poste s'en tient "
             "alors au cache de la personne visee.\n"
             "⚠️ Sur un poste PERSONNEL, laisser decoche : c'est la purge "
             "complete (invalidation, arret de sssd, retrait des bases) qui "
             "ferme reellement la fenetre hors ligne. La purge ciblee se "
             "contente d'invalider le cache, elle ne retire pas le mot de "
             "passe hache, et une session hors ligne reste ouvrable.")
    wipe_target_login = fields.Char(
        "Personne visee", readonly=True, copy=False,
        groups="bf_policy.group_machine_wipe",
        help="L'identifiant Odoo de la personne dont le cache est purge — souvent "
             "son adresse de courriel. Par defaut l'usager "
             "d'enrolement du poste ; a changer sur un poste partage, ou la "
             "personne qui part est quelqu'un d'autre.\n"
             "⚠️ Le poste n'en garde que la partie AVANT l'arobase, parce que "
             "sssd nomme en forme courte.\n"
             "⚠️ 128 caracteres au plus, espaces interdits : au-dela, ou mal "
             "forme, l'ordre est refuse plutot que tronque — une cible "
             "tronquee designe quelqu'un d'autre ou personne, et le poste "
             "rendrait « execute » sans avoir rien purge.")
    # Un « done » qui n'a PAS tout efface. Voir `_dit_incomplet` pour le
    # mecanisme et pour ce que ça aurait coute de ne pas le lire.
    wipe_incomplete = fields.Boolean(
        "Effacement incomplet", readonly=True, copy=False,
        groups="bf_policy.group_machine_wipe",
        help="Le poste a confirme l'ordre mais a laisse INTACT au moins un "
             "volume chiffre qui lui appartient (une entree de son "
             "/etc/crypttab ecartee par la ceinture des amovibles). Son detail "
             "commence alors par « INCOMPLET ».\n"
             "⚠️ La phrase de passe sequestree N'EST PAS marquee a retirer "
             "dans ce cas, et elle ne doit pas l'etre : le volume reste "
             "ouvrable, et l'emplacement de cle de la personne qui part est "
             "dedans. Il reste un geste PHYSIQUE a faire sur ce disque.\n"
             "Un nouvel ordre reste possible sur ce poste : precisement, tout "
             "n'a pas ete efface.")
    # --- Idempotence du compte rendu ---------------------
    # LE CAS : le poste condamne son disque, rend compte, et la coupure Wi-Fi
    # emporte l'accuse. Le poste ne redemarre pas (par contrat : un poste
    # redemarre ne reparle plus) et rejoue son compte rendu a la synchro
    # suivante. Sans memoire du dernier ordre ferme, ce rejeu recevait 409 : le
    # poste restait allume indefiniment, et avec lui la fenetre ou l'effacement
    # est encore reversible — la cle maitresse est dans le noyau tant que le
    # volume est ouvert.
    # On garde donc l'identifiant et le resultat du dernier ordre FERME, et un
    # rejeu exact repond 200 sans rien refermer une seconde fois.
    # Seul un `done` ferme un ordre : un `failed` et un `refused` le laissent
    # pose, donc `wipe_order_id` les couvre deja.
    wipe_last_closed_order_id = fields.Char(
        "Dernier ordre ferme", readonly=True, copy=False,
        groups="bf_policy.group_machine_wipe",
        help="Identifiant du dernier ordre que le poste a confirme. Un rejeu "
             "exact de ce compte rendu recoit 200 au lieu de 409, pour qu'un "
             "accuse perdu ne laisse pas le poste allume pour toujours.")
    wipe_last_closed_result = fields.Char(
        "Resultat du dernier ordre ferme", readonly=True, copy=False,
        groups="bf_policy.group_machine_wipe",
        help="Le mot que le poste avait envoye. Un rejeu doit porter le MEME, "
             "sinon ce n'est pas un rejeu et le compte rendu est refuse.")
    wipe_pending = fields.Boolean(
        "Ordre en attente", compute="_compute_wipe_pending", store=False,
        groups="bf_policy.group_machine_wipe",
        help="Un ordre est pose et le poste ne l'a pas encore confirme.")

    @api.depends("wipe_state")
    def _compute_wipe_pending(self):
        for rec in self:
            rec.wipe_pending = rec.wipe_state in _WIPE_EN_COURS

    # depend de disk_escrowed_on et NON du champ chiffre : un compute qui lit
    # un champ sous groups= leve AccessError pour tout le monde sauf les
    # porteurs du droit, y compris dans une simple liste.
    @api.depends("disk_escrowed_on")
    def _compute_disk_escrowed(self):
        for rec in self:
            rec.disk_escrowed = bool(rec.disk_escrowed_on)

    _sql_constraints = [
        ("machine_uuid_uniq", "unique(machine_uuid)",
         "Cette machine est déjà enrôlée."),
        # Un poste est a une personne OU a un profil, jamais aux deux ni a
        # personne : sans ca, /machine ne saurait pas quelle politique servir.
        ("owner_xor_seat",
         "CHECK((user_id IS NULL) != (seat_profile_id IS NULL))",
         "A machine belongs either to a person or to a shared seat profile."),
    ]

    def write(self, vals):
        """Trois refus que seul `write` peut porter.

        (a) UN CHAMP `wipe_*` NE S'ECRIT PAS DE PASSAGE. Le droit de gardien et
        le nom d'hote retape ne valent que si le seul chemin qui pose un ordre
        est l'ecran. Les `groups=` des champs ecartent deja qui n'a pas le
        droit ; ceci ecarte le `write` ordinaire de qui l'a — edition en liste,
        importation, script, module tiers — pour qu'un ordre d'effacement ne se
        pose jamais sans auteur, sans motif et sans trace.

        (b) ON N'ARCHIVE PAS UNE FICHE QUI PORTE UN ORDRE NON CONFIRME. C'est
        le piege central de l'ordre de depart, et l'action « Archiver » de la liste le
        defaisait : elle passe par `write({"active": False})` et contournait
        donc le refus de `action_revoke`. Une fiche archivee tombe en 401 et le
        poste ne vient plus chercher son ordre : l'archiver, c'est annuler
        l'ordre sans le dire.

        (c) L'UUID ET LE NOM D'HOTE NE SE REECRIVENT PAS SOUS UN ORDRE EN VOL.
        Ces deux champs n'ont pas de `groups=`, a dessein — l'exploitation
        courante les lit et les corrige. Mais sous un ordre en vol, reecrire
        l'UUID fait refuser cet ordre par le poste POUR TOUJOURS, puisque sa
        garde le compare a son propre machine.json : c'est annuler un
        effacement sans porter le droit qui permet de l'annuler, et sans la
        ligne de journal qu'« Annuler l'ordre » laisse. Reecrire le nom d'hote
        detruit, lui, la valeur de preuve du nom retape a l'ecran.

        ⚠️ `self.env.su` EST EXIGE EN PLUS DU CONTEXTE, DANS LES TROIS CAS.
        Un contexte voyage par RPC : `with_context(bf_policy_wipe_from_service=
        True)` se fabrique depuis un client, et la cle seule ne refusait donc
        rien a qui savait l'ecrire. Le mode superutilisateur, lui, ne s'obtient
        pas a distance. Le module connaissait deja ce motif
        (`BfPolicyMachineDeparture.create`, `BfPolicyMachineReveal.create`) ;
        il manquait ici. Tous les appelants legitimes passent par
        `self.sudo()`, donc rien ne casse.

        ⚠️ `self.sudo()` pour LIRE `wipe_state` : le champ est sous `groups=`,
        et un usager sans le droit de gardien — celui-la meme qui clique
        « Archiver » — leverait AccessError avant d'arriver au refus utile.
        """
        touches = sorted(k for k in vals
                         if k.startswith("wipe_") or k in _CHAMPS_HORS_WRITE)
        # Le contexte seul ne prouve rien (il voyage par RPC) : il faut AUSSI
        # le mode superutilisateur, qu'aucun appel distant n'obtient.
        service = self.env.su and self.env.context.get(_WIPE_SRV_CTX)
        autorise = self.env.su and (self.env.context.get(_WIPE_CTX) or service)
        if touches and not autorise:
            raise AccessError(_(
                "Un ordre de depart ne s'ecrit pas par un `write` ordinaire "
                "(%(champs)s). Il se pose par le bouton « Depart de la "
                "personne » de la fiche du poste, qui exige le droit de "
                "gardien et le nom d'hote retape, et il se retire par "
                "« Annuler l'ordre ».",
                champs=", ".join(touches)))
        if vals.get("active") is False and not service:
            portent = self.sudo().filtered(
                lambda m: m.wipe_state in _WIPE_EN_COURS)
            if portent:
                raise UserError(_(
                    "Ce poste porte un ordre de depart qui n'est pas confirme "
                    "(%(hotes)s). L'archiver maintenant lui couperait sa "
                    "politique, et l'ordre ne lui parviendrait jamais : un "
                    "poste archive ne redemande plus rien au serveur.\n\n"
                    "Attendez la confirmation du poste, ou annulez l'ordre "
                    "d'abord.",
                    hotes=", ".join(portent.sudo().mapped("hostname"))))
        identite = sorted(k for k in vals if k in _CHAMPS_D_IDENTITE)
        if identite and not service:
            portent = self.sudo().filtered(
                lambda m: m.wipe_state in _WIPE_EN_COURS)
            if portent:
                raise UserError(_(
                    "Ce poste porte un ordre de depart qui n'est pas confirme "
                    "(%(hotes)s) : son UUID et son nom d'hote ne se "
                    "reecrivent pas maintenant (%(champs)s).\n\n"
                    "Le poste compare l'UUID de l'ordre a celui de son propre "
                    "/etc/bluefox/machine.json avant de toucher a quoi que ce "
                    "soit : changer l'UUID ici ferait refuser l'ordre a chaque "
                    "synchronisation, sans que rien ne dise qu'il a ete "
                    "annule. Annulez l'ordre d'abord — ce geste-la s'inscrit.",
                    hotes=", ".join(portent.sudo().mapped("hostname")),
                    champs=", ".join(identite)))
        return super().write(vals)

    def unlink(self):
        """Une fiche qui porte un ordre non confirme NE SE SUPPRIME PAS — PAR
        CE CHEMIN-CI.

        ⚠️ ET SEULEMENT PAR CELUI-LA. `org_id` et `user_id`
        portent `ondelete="cascade"` : supprimer la `bf.policy.org` ou le
        `res.users` efface la ligne de la fiche au niveau de PostgreSQL, donc
        l'ordre, son auteur, son motif et son fil, SANS que ce refus ne soit
        jamais consulte. C'est assume et non repare : surcharger
        `res.users.unlink()` pour aller chercher les postes de chaque usager
        supprime coute plus que ça ne protege. Un essai DOCUMENTE ce
        comportement, pour que personne ne lise le contraire ici.
        Le geste sur, c'est d'ARCHIVER un usager qui part plutot que de le
        supprimer — ce que l'aide des deux champs dit aussi.

        Meme classe de trou qu'« Archiver », en pire : l'archivage coupait
        l'ordre en silence, la suppression detruit l'ordre ET sa trace d'un
        seul geste — qui l'a pose, quand, pourquoi, et ce que le poste a
        repondu. Il ne resterait que les lignes de journal du serveur, qui
        tournent.

        Pas d'exemption de contexte ici, a la difference de `write` : AUCUN
        chemin de ce module ne supprime une fiche de poste. Un poste qu'on ne
        veut plus voir se revoque — il garde sa derniere politique connue ;
        une fiche a jeter voit son ordre annule d'abord.

        ⚠️ `self.sudo()` pour lire `wipe_state`, comme dans `write` : le champ
        est sous `groups=` et un usager sans le droit de gardien leverait
        AccessError avant d'arriver au refus utile.
        """
        portent = self.sudo().filtered(lambda m: m.wipe_state in _WIPE_EN_COURS)
        if portent:
            raise UserError(_(
                "Ce poste porte un ordre de depart qui n'est pas confirme "
                "(%(hotes)s). Le supprimer effacerait l'ordre ET sa trace — "
                "qui l'a pose, quand, pourquoi, et ce que le poste a "
                "repondu.\n\n"
                "Annulez l'ordre d'abord, en assumant qu'un poste qui l'a "
                "deja recu peut tout de meme l'executer, puis revoquez la "
                "fiche plutot que de la supprimer.",
                hotes=", ".join(portent.sudo().mapped("hostname"))))
        return super().unlink()
    @api.constrains("seat_allowed_users", "seat_profile_id")
    def _check_seat_allowed_users(self):
        for rec in self:
            names = split_names(rec.seat_allowed_users)
            if names and not rec.seat_profile_id:
                raise ValidationError(_(
                    "Only a shared seat takes borrowers; a personal machine is "
                    "already its owner's."))
            for name in names:
                if not _NAME_RE.match(name):
                    raise ValidationError(_("%s is not a valid user name.", name))

    @api.constrains("seat_profile_id", "org_id")
    def _check_seat_profile_org(self):
        for rec in self.filtered("seat_profile_id"):
            if rec.seat_profile_id.org_id != rec.org_id:
                raise ValidationError(_(
                    "The shared seat profile belongs to another organisation."))

    # ------------------------------------------------------------------ jeton
    @staticmethod
    def _hash_token(token: str) -> str:
        return hashlib.sha256((token or "").encode()).hexdigest()

    @api.model
    def _enrol(self, org, user, machine_uuid, hostname, os_version="",
               amr="", seat_profile=None):
        """Enrole une machine et rend ``(machine, token)``.

        Le jeton en clair n'est rendu qu'ici. Un ré-enrolement avec le meme
        UUID (meme machine qui rejoue son installation) fait tourner le jeton
        sur la fiche existante plutot que d'en empiler une deuxieme.

        ⚠️ Un UUID dont la fiche a ete ARCHIVEE est refuse (``None, None``) :
        sans ca, revoquer une machine ne servirait a rien, puisqu'il lui
        suffirait de rejouer son enrolement pour se redonner un jeton.

        ⚠️ Un UUID deja enrole pour un AUTRE usager ou une AUTRE organisation
        leve EnrolConflict (18.0.2.11.0). L'UUID n'est pas un secret : il se
        lit sur la fiche et dans les journaux, donc le connaitre ne permet ni
        de faire tourner le jeton d'un poste d'autrui ni de se le faire
        reassigner. Seuls le meme usager et la meme organisation rejouent un
        enrolement.

        Poste partage (``seat_profile``, 18.0.2.12.0) : ``user`` est alors la
        personne qui installe, gardee dans ``enrolled_by_id``, pas le
        proprietaire. Le nom d'hote vient du profil (compteur), pas du
        client. Un rejeu doit viser le MEME profil ; le nom d'hote deja donne
        est garde.
        """
        uuid = (machine_uuid or "").strip()
        if not uuid:
            return None, None
        # active_test=False : une fiche archivee est invisible d'une recherche
        # ordinaire, ce qui ferait passer une machine revoquee pour inconnue.
        existing = self.with_context(active_test=False).search(
            [("machine_uuid", "=", uuid)], limit=1)
        if existing and not existing.active:
            _logger.warning(
                "[bf_policy] enrolement refuse : machine %s revoquee", uuid)
            return None, None
        if seat_profile and (seat_profile.org_id != org or not seat_profile.active):
            raise EnrolConflict(uuid)
        # Poste partage : pas de proprietaire, donc c'est la personne qui l'a
        # enrole (ou un administrateur) qui peut rejouer. Sans ca, n'importe quel
        # installateur autorise qui lit l'UUID sur une fiche faisait tourner le
        # jeton d'un labo : le vrai poste tombait en 401 et gardait l'ancien
        # emprunteur (found in QA, 2026-09-27).
        seat_replay_refused = bool(
            existing and seat_profile and existing.enrolled_by_id != user
            and not user.has_group("base.group_system"))
        if existing and (
                existing.org_id != org
                or existing.seat_profile_id != (seat_profile or self.env["bf.policy.seat.profile"])
                or (not seat_profile and existing.user_id != user)
                or seat_replay_refused):
            _logger.warning(
                "[bf_policy] enrolement refuse : machine %s deja enrolee pour "
                "un autre usager ou une autre organisation", uuid)
            raise EnrolConflict(uuid)

        token = secrets.token_urlsafe(32)
        vals = {
            "hostname": (hostname or "").strip() or "blue-fox-os",
            "org_id": org.id,
            "user_id": user.id,
            "token_hash": self._hash_token(token),
            "os_version": (os_version or "").strip(),
            "enrol_amr": (amr or "").strip()[:64],
            "enrolled_on": fields.Datetime.now(),
            "enrolled_by_id": user.id,
        }
        if seat_profile:
            vals.update(user_id=False, seat_profile_id=seat_profile.id)
            vals["hostname"] = (existing.hostname if existing
                                else seat_profile._take_hostname())
        if existing:
            # Contexte de SERVICE : `vals` porte `hostname`, que la surcharge
            # de `write` refuse maintenant sur une fiche qui porte un ordre en
            # vol. Ce chemin-ci est legitime — c'est la machine qui
            # rejoue SON installation, derriere le porteur d'une personne
            # autorisee a provisionner — et le refus vise l'autre cas :
            # quelqu'un qui reecrit l'identite d'une fiche par RPC pour
            # neutraliser un ordre sans porter le droit de l'annuler.
            existing.sudo().with_context(**{_WIPE_SRV_CTX: True}).write(vals)
            machine = existing
        else:
            # ⚠️ TROIS CLES, parce que ces fiches sont creees par une ROUTE
            # PUBLIQUE (/enroll) ou l'usager courant est le compte de service.
            # Le fil n'est la que pour garder les comptes rendus hors ordre
            # ; tout le reste de ce que `mail.thread.create` fait est
            # un effet de bord que personne n'a demande :
            # - `mail_create_nosubscribe` : sinon le compte de service devient
            #   abonne de CHAQUE fiche de poste du parc et en recoit ensuite
            #   les notifications ;
            # - `mail_notrack` : aucun champ de ce modele n'est suivi, et on ne
            #   veut pas qu'un ajout futur se mette a journaliser des
            #   changements sur un chemin public ;
            # - `mail_create_nolog` : pas de message « cree » par poste. Ce que
            #   l'enrolement a fait se lit sur `enrolled_on` et dans le journal
            #   du serveur ; une ligne de fil par poste du parc ne serait que
            #   du bruit devant la seule chose que ce fil doit porter.
            # Une fiche fraichement enrolee ne porte donc AUCUN abonne et
            # AUCUN message, et un essai le garde.
            machine = self.with_context(
                mail_create_nosubscribe=True,
                mail_notrack=True,
                mail_create_nolog=True,
            ).create(dict(vals, machine_uuid=uuid))
        _logger.info("[bf_policy] machine enrolee : %s (%s) pour %s",
                     machine.hostname, uuid,
                     f"profil {seat_profile.code}" if seat_profile else user.login)
        return machine, token

    @api.model
    def _authenticate(self, token: str, aussi_archivees=False):
        """Retrouve la machine active portant ce jeton (recordset vide sinon).

        ⚠️ `aussi_archivees` N'EST PASSE QUE PAR LE COMPTE RENDU DE DEPART, ET
        SEULEMENT POUR UN REJEU. Un effacement confirme archive la fiche,
        donc le poste qui rejoue son propre compte rendu — parce que l'accuse
        s'est perdu — ne se reconnaissait plus : 401. Il ne redemarrait donc
        jamais, et tant qu'il tourne la cle maitresse est dans le noyau et
        l'effacement reste reversible. La route verifie que c'est bien un rejeu
        EXACT avant d'accepter la fiche archivee ; sinon elle rend le 401 d'
        avant, mot pour mot, et aucune trace n'est ecrite.
        """
        if not token:
            return self.browse()
        base = self.with_context(active_test=False) if aussi_archivees else self
        return base.search(
            [("token_hash", "=", self._hash_token(token))], limit=1)

    def _est_un_rejeu(self, order_id, result) -> bool:
        """Vrai si ce compte rendu est le REJEU EXACT du dernier ordre ferme.

        Les deux doivent coller : un meme identifiant avec un autre mot n'est
        pas un rejeu, c'est un compte rendu qui ne colle plus, et il garde son
        409 et sa trace. En octets, comme partout ici : `compare_digest` sur
        deux chaines leve TypeError des qu'un caractere non ASCII apparait, et
        la valeur arrive d'un client.
        """
        self.ensure_one()
        ferme = self.sudo().wipe_last_closed_order_id or ""
        if not ferme or not order_id:
            return False
        return (secrets.compare_digest(str(order_id).encode(), ferme.encode())
                and result == (self.sudo().wipe_last_closed_result or ""))

    def _touch(self, client_ip="", capabilities=None):
        """Marque une synchronisation reussie. Best-effort : une machine ne doit
        pas se voir refuser sa politique parce que la statistique a echoue.

        ``capabilities`` est la liste normalisee de l'en-tete
        ``X-BFOS-Capabilities`` de cette requete-ci. On l'inscrit
        a CHAQUE synchronisation, y compris vide : un poste qui a ete remis a
        une image d'avant doit CESSER d'etre annonce comme capable, sinon
        l'ecran de confirmation se fierait a une annonce perimee.
        """
        self.ensure_one()
        capacites = capacites_annoncees(
            ", ".join(capabilities) if isinstance(capabilities, list) else None)
        try:
            self.sudo().write({
                "last_seen": fields.Datetime.now(),
                "last_seen_ip": (client_ip or "")[:64],
                "sync_count": self.sync_count + 1,
                "last_seen_capabilities": ", ".join(capacites)[:_CAPACITES_MAX],
                "agent_departure_capable": CAPACITE_DEPART in capacites,
                "capabilities_seen_on": fields.Datetime.now(),
            })
        except Exception:  # noqa: BLE001
            _logger.exception("[bf_policy] maj de last_seen impossible")

    # ------------------------------------------------------------------ vues
    def action_revoke(self):
        """Bouton « Revoquer » : la machine perd le droit de re-tirer sa
        politique des la prochaine minuterie, et ne peut pas se re-enroler.

        ⚠️ REFUSE quand un ordre de depart est encore en vol. Revoquer d'abord
        et effacer ensuite ne produit RIEN : la machine revoquee tombe en 401 a
        la synchronisation suivante et ne vient plus chercher l'ordre. L'ordre
        se remet donc avant, et c'est la confirmation du poste qui archive la
        fiche (voir `_close_order`). Pour couper un poste sans attendre son
        effacement, il faut d'abord annuler l'ordre, et l'assumer.

        ⚠️ `sudo()` POUR LIRE `wipe_state`, COMME DANS `write` ET `unlink`.
        Le champ est passe sous `groups=` et `group_machine_wipe`
        est VIDE a l'installation, par construction : sans ce `sudo()`, la
        lecture levait AccessError et le bouton « Revoquer » etait MORT pour
        tout le monde — y compris pour le geste qu'on presse quand un portable
        est vole, qui n'a rien a voir avec un ordre de depart. C'est le seul
        chemin utilisateur qui l'avait oublie, et aucun essai ne le voyait
        parce qu'ils tournaient tous en superutilisateur.

        ⚠️ ON CONTROLE TOUTE LA SELECTION AVANT D'ECRIRE LA PREMIERE LIGNE.
        Le refus etait dans la boucle : sur une selection de liste, les fiches
        d'avant la fautive etaient deja revoquees quand l'erreur remontait, et
        l'operateur lisait un echec sur un geste a moitie fait.
        """
        portent = self.sudo().filtered(lambda m: m.wipe_state in _WIPE_EN_COURS)
        if portent:
            raise UserError(_(
                "Ce poste porte un ordre de depart qui n'est pas confirme "
                "(%(hotes)s). Le revoquer maintenant lui couperait sa "
                "politique, et l'ordre ne lui parviendrait jamais : un "
                "poste revoque ne redemande plus rien au serveur.\n\n"
                "Attendez la confirmation du poste, qui archivera cette "
                "fiche toute seule, ou annulez l'ordre d'abord.",
                hotes=", ".join(f"{m.hostname} ({_etat_lisible(m)})"
                                for m in portent)))
        for rec in self:
            rec.active = False
            _logger.warning("[bf_policy] machine revoquee : %s (%s)",
                            rec.sudo().hostname, rec.sudo().machine_uuid)
        return True

    # ------------------------------------------------- ordre de depart
    def _check_wipe_right(self):
        """Le droit de gardien, comme pour le sequestre : il ne decoule pas de
        l'administration d'Odoo et s'attribue a la piece."""
        if not self.env.user.has_group("bf_policy.group_machine_wipe"):
            raise AccessError(_(
                "Il faut le droit « Peut ordonner le depart d'un poste » pour "
                "poser ou annuler un ordre de verrouillage ou d'effacement."))

    @api.model
    def _valider_cible(self, target_login, seat_only, fiche):
        """Rend la cible a inscrire, ou leve.

        DEUX REFUS, ET LE SECOND EST UN ORDRE QUI BOUCLE POUR TOUJOURS.
        (a) Un `seat_only` SANS cible : cote poste, la purge ciblee a
        besoin d'un nom. Sans nom, l'ordre echoue, le poste le retente a
        chaque synchronisation — toutes les heures — et rien ne l'arrete. Le
        compteur d'echecs grimpe et personne n'a mis cet ordre-la en etat de
        reussir un jour. On refuse donc avant de le poser.
        (b) Une cible qui n'a pas la FORME d'un identifiant : le champ etait du
        texte libre, et cote poste `sss_cache -u` rend 0 meme quand la cible ne
        designe personne. L'ordre se serait dit « execute et confirme » sans
        avoir purge quoi que ce soit.

        La troncature a 128 n'est pas silencieuse : au-dela, on refuse, parce
        qu'une cible tronquee designe quelqu'un d'autre ou personne.
        """
        cible = _une_ligne(target_login) or (fiche.user_id.login or "")
        if not cible:
            if seat_only:
                raise UserError(_(
                    "Cet ordre ne vise qu'une personne (« poste partage ») "
                    "mais ne nomme personne. Le poste n'a alors rien a purger : "
                    "l'ordre echouerait a chaque synchronisation, toutes les "
                    "heures, sans que rien ne l'arrete.\n\n"
                    "Nommez la personne qui part, ou decochez « poste partage » "
                    "pour purger tout le cache du poste."))
            # Purge complete : le poste n'a pas besoin d'un nom pour l'executer.
            return ""
        if len(cible) > _CIBLE_MAX or not _CIBLE_RE.match(cible):
            raise UserError(_(
                "« %(cible)s » n'a pas la forme d'un identifiant. On attend "
                "l'identifiant Odoo de la personne — souvent son "
                "adresse de courriel — sans espace, de 128 caracteres au "
                "plus.\n\n"
                "Le poste n'en garde que la partie avant l'arobase, parce que "
                "sssd nomme en forme courte : « %(court)s » ici. Une cible qui "
                "ne designe personne ne se verrait nulle part — le poste "
                "rendrait « execute » sans avoir rien purge.",
                cible=cible[:64], court=cible.split("@")[0][:64]))
        return cible

    def _order_departure(self, mode, reason="", seat_only=False, target_login=""):
        """Pose l'ordre sur la fiche. Rend True.

        Appele par l'ecran de confirmation, jamais directement par RPC : la
        methode exige le droit ET le contexte de cet ecran.

        ``seat_only`` et ``target_login`` disent QUI l'ordre vise. Ils sont
        portes par l'ordre et non par la politique : sur un poste partage, la
        personne qui part n'est pas forcement l'usager d'enrolement, et le
        poste qui deduisait la cible de sa politique purgeait le cache de tous
        les emprunteurs des que le login y etait vide.
        """
        self.ensure_one()
        self._check_wipe_right()
        if not self.env.context.get(_WIPE_CTX):
            raise AccessError(_(
                "Un ordre de depart ne se pose que par le bouton « Depart de "
                "la personne » de la fiche du poste."))
        if mode not in ("lock", "wipe"):
            raise UserError(_("Nature d'ordre inconnue : %s", mode))
        fiche = self.sudo()
        if not fiche.active:
            # La seule erreur qui rend tout le reste inutile.
            raise UserError(_(
                "Ce poste est deja revoque : il ne redemande plus sa politique "
                "et ne recevrait jamais l'ordre. Il faut le reactiver pour lui "
                "parler, ou considerer que son disque reste chiffre tel quel."))
        if fiche.wipe_state in _WIPE_EN_COURS:
            raise UserError(_(
                "Un ordre est deja en route pour ce poste. Annulez-le avant "
                "d'en poser un autre."))
        # ⚠️ NE VAUT QUE POUR UN EFFACEMENT, ET SEULEMENT CONSTATE.
        # Un poste simplement VERROUILLE a un disque intact et continue de
        # recevoir sa politique : rien n'empeche de lui reposer un ordre, et le
        # contraire etait un cul-de-sac dont seul un `write` direct sortait.
        # Et meme pour un effacement, « deja efface » ne vaut que CONSTATE :
        # un `done` arrive sur la seule parole du poste, et qui garde le
        # portable peut en POSTer un faux. Cette garde-la, posee sur la parole
        # seule, rendait donc le poste DEFINITIVEMENT inatteignable — on ne
        # pouvait plus lui poser le vrai ordre. Tant que le marqueur
        # « sequestre a retirer » est leve, personne n'a encore regarde le
        # disque : un nouvel ordre reste possible. Le bouton « Constater le
        # disque et retirer le sequestre » est le geste qui ferme la porte, et
        # il demande le droit de gardien.
        # ⚠️ ET PAS DAVANTAGE POUR UN « done » INCOMPLET : le poste a dit
        # lui-meme qu'il avait laisse un volume chiffre intact. Refuser un
        # nouvel ordre la-dessus serait refuser d'effacer ce qui reste.
        if (fiche.wipe_state == "done" and fiche.wipe_mode == "wipe"
                and not fiche.disk_escrow_to_drop
                and not fiche.wipe_incomplete):
            raise UserError(_(
                "Les emplacements de cles de ce poste ont ete detruits le "
                "%(quand)s, et quelqu'un l'a CONSTATE en pressant « %(geste)s "
                "». Il n'y a plus rien a atteindre.\n\n"
                "Si le disque s'ouvre encore, c'est que le compte rendu etait "
                "faux : il faut reenroler le poste, ce qui lui donne une "
                "fiche neuve.",
                quand=fiche.wipe_closed_on,
                geste=_("Constater le disque et retirer le sequestre")))
        cible = self._valider_cible(target_login, bool(seat_only), fiche)
        order_id = secrets.token_urlsafe(16)
        self.sudo().write({
            "wipe_state": "ordered",
            "wipe_mode": mode,
            "wipe_order_id": order_id,
            "wipe_ordered_on": fields.Datetime.now(),
            "wipe_ordered_by": self.env.user.id,
            "wipe_reason": _une_ligne(reason)[:255],
            "wipe_seat_only": bool(seat_only),
            "wipe_target_login": cible,
            "wipe_delivered_on": False,
            "wipe_closed_on": False,
            "wipe_detail": False,
            "wipe_failures": 0,
            "wipe_refusals": 0,
            # L'ardoise de l'ordre PRECEDENT ne doit pas se lire comme celle
            # de celui-ci : tant que le neuf est en vol, rien n'est incomplet.
            "wipe_incomplete": False,
        })
        # Trace durable : la fiche porte qui, quand et pourquoi ; le journal
        # porte la meme chose pour qui lit les logs du serveur.
        _logger.warning(
            "[bf_policy] ORDRE DE DEPART pose : machine=%s (%s) mode=%s "
            "cible=%s seat_only=%s par %s motif=%r",
            fiche.hostname, fiche.machine_uuid, mode, fiche.wipe_target_login,
            fiche.wipe_seat_only, self.env.user.login, fiche.wipe_reason or "-")
        return True

    def action_order_departure(self):
        """Bouton « Depart de la personne » : ouvre l'ecran de confirmation."""
        self.ensure_one()
        self._check_wipe_right()
        wizard = self.env["bf.policy.machine.departure"].sudo().with_context(
            **{_WIPE_CTX: True}).create({
                "machine_id": self.id,
                "mode": self.sudo().org_id.revoke_action or "lock",
                # Propose l'usager d'enrolement, sans l'imposer : sur un poste
                # partage, la personne qui part est souvent quelqu'un d'autre.
                "target_login": self.sudo().user_id.login or "",
            })
        return {
            "type": "ir.actions.act_window",
            "name": _("Depart de la personne"),
            "res_model": "bf.policy.machine.departure",
            "res_id": wizard.id,
            "view_mode": "form",
            "target": "new",
        }

    def action_cancel_departure(self):
        """Bouton « Annuler l'ordre ».

        ⚠️ N'annule que ce qui n'est pas encore fait. Un poste qui a deja recu
        l'ordre et l'a execute ne se « des-efface » pas ; un poste qui l'a recu
        et ne s'est pas encore reconnecte peut tres bien l'executer apres cette
        annulation. Ce bouton retire l'ordre du serveur, il ne rattrape pas un
        poste en vol.
        """
        self.ensure_one()
        self._check_wipe_right()
        fiche = self.sudo()
        if fiche.wipe_state not in _WIPE_EN_COURS:
            raise UserError(_("Aucun ordre en route pour ce poste."))
        etait = fiche.wipe_state
        self.sudo().with_context(**{_WIPE_SRV_CTX: True}).write({
            "wipe_state": "none",
            "wipe_order_id": False,
            "wipe_detail": _("Ordre annule par %s", self.env.user.login),
        })
        _logger.warning(
            "[bf_policy] ordre de depart ANNULE : machine=%s (%s) etat=%s par %s",
            fiche.hostname, fiche.machine_uuid, etait, self.env.user.login)
        return True

    def _order_block(self):
        """Bloc `departure` servi a CETTE machine, ou {} s'il n'y a rien.

        Le jeton d'ordre n'est pas rendu ici : Odoo n'en garde que l'empreinte,
        comme pour le jeton de la machine. Le poste s'authentifie aupres du
        point de confirmation avec son propre jeton de machine, et prouve qu'il
        parle de CET ordre-ci en renvoyant l'identifiant que voici.

        ⚠️ LE MOTIF NE PART PAS. Le poste n'en a aucun usage, et il finissait
        dans policy-public.json, lisible de tout le monde (0644) : la personne
        visee y lisait la note des ressources humaines et apprenait qu'un
        effacement etait en route. Le motif reste sur la fiche.

        ⚠️ `seat_only` et `target_login` sont ici et non dans la politique :
        c'est l'ordre qui nomme sa cible. Le poste n'a plus rien a deduire de
        `policy["user"]["login"]`, qui vaut "" sur un poste partage et faisait
        purger le cache de tous les emprunteurs.
        """
        self.ensure_one()
        if self.wipe_state not in _WIPE_EN_COURS:
            return {}
        return {
            "mode": self.wipe_mode or "lock",
            # Lu par le poste et compare a son propre machine.json : une
            # politique recopiee d'un autre poste n'efface pas celui-ci.
            "machine_uuid": self.machine_uuid,
            "order_id": self.wipe_order_id or "",
            "seat_only": bool(self.wipe_seat_only),
            "target_login": self.wipe_target_login or "",
            # ⚠️ SERVI, PAS LU PAR L'AGENT. Garde et assume : le poste le
            # journalise, ça aide a lire un etat de service sans ouvrir Odoo.
            # Le compteur qui compte vraiment est `wipe_failures` sur la fiche.
            "retries": self.wipe_failures,
        }

    def _mark_order_delivered(self):
        """Note la premiere remise de l'ordre.

        ⚠️ BEST-EFFORT, comme `_touch`, ET IL FAUT LE DIRE : l'ecriture est
        sous `try`, et un echec n'est que JOURNALISE. L'ordre peut donc etre
        parti vers le poste alors que « Ordre remis le » reste vide — une case
        vide ne prouve pas qu'il n'a rien recu. Le contraire (lever ici)
        refuserait sa politique a un poste parce que la statistique a echoue.

        ⚠️ `wipe_delivered_on` ne se REECRIT jamais : c'est la date de la
        PREMIERE remise. Un poste qui se synchronise toutes les heures sans
        confirmer la repousserait sinon indefiniment, et l'ecart entre « pose »
        et « remis » — le seul indice qu'un poste a bien recu l'ordre et ne
        rend pas compte — disparaitrait.
        """
        self.ensure_one()
        if self.wipe_state not in _WIPE_EN_COURS:
            return
        vals = {}
        if self.wipe_state == "ordered":
            vals["wipe_state"] = "delivered"
        if not self.wipe_delivered_on:
            vals["wipe_delivered_on"] = fields.Datetime.now()
        if not vals:
            return
        try:
            self.sudo().with_context(**{_WIPE_SRV_CTX: True}).write(vals)
        except Exception:  # noqa: BLE001
            _logger.exception("[bf_policy] remise de l'ordre non notee")

    def _tracer_compte_rendu_hors_ordre(self, order_id, result, detail, raison):
        """Inscrit sur la fiche un compte rendu qu'on REFUSE. Ne leve jamais.

        POURQUOI ON NE LE JETTE PLUS
        Le cas qui compte : l'operateur annule l'ordre pendant que le poste
        efface. Le disque est detruit, le poste rend compte, le serveur repond
        409 — et il ne restait AUCUNE trace cote Odoo. La fiche disait
        « annule », le sequestre etait conserve pour un volume qui ne
        s'ouvrirait plus jamais, et personne ne pouvait savoir pourquoi.

        Le 409 ne change pas : le poste doit toujours distinguer « on ne me
        reconnait pas » de « cet ordre n'est plus d'actualite ». Ce qui change,
        c'est qu'Odoo garde ce que le poste a dit : un detail horodate sur la
        fiche, une note interne au fil, et une ligne de journal.
        """
        self.ensure_one()
        quand = fields.Datetime.to_string(fields.Datetime.now())
        recu = _une_ligne(order_id)
        # ⚠️ DEUX TEXTES, ET C'EST LE POINT. Le fil n'est pas sous le
        # meme toit que les champs : `mail.message` suit l'ACL du DOCUMENT, et
        # tout `base.group_system` lit les fiches de poste. Un administrateur
        # sans le droit de gardien ne voit donc AUCUN champ `wipe_*` — et
        # lisait l'identifiant de l'ordre en clair dans la note. Le `groups=`
        # pose sur le fil dans la vue ferme l'ecran, pas le RPC : ce qui ferme
        # vraiment, c'est de ne pas l'y ecrire.
        # Le detail et le resultat restent en clair : ce sont les MOTS DU
        # POSTE, pas un identifiant, et c'est tout l'interet de la trace.
        extrait = (recu[:8] + "…") if len(recu) > 8 else (recu or "-")
        resume = _(
            "%(quand)s — compte rendu HORS ORDRE refuse (%(raison)s) : "
            "result=%(result)s ordre=%(ordre)s detail=%(detail)s",
            quand=quand, raison=raison, result=_une_ligne(result)[:32],
            ordre=recu[:48], detail=_une_ligne(detail) or "-")
        # Meme phrase, identifiant reduit a son amorce : c'est elle qui va au
        # fil, lisible de qui lit la fiche.
        resume_au_fil = _(
            "%(quand)s — compte rendu HORS ORDRE refuse (%(raison)s) : "
            "result=%(result)s ordre=%(ordre)s detail=%(detail)s",
            quand=quand, raison=raison, result=_une_ligne(result)[:32],
            ordre=extrait, detail=_une_ligne(detail) or "-")
        _logger.warning("[bf_policy] %s machine=%s (%s)", resume,
                        self.hostname, self.machine_uuid)
        try:
            self.sudo().with_context(**{_WIPE_SRV_CTX: True}).write({
                "wipe_detail": resume[:255],
            })
            # Sous-type 2 (`mail.mt_note`) : une NOTE INTERNE. Le sous-type 1
            # est public et notifierait les abonnes de la fiche.
            #
            # ⚠️ `mail_post_autofollow=False` ET aucun destinataire : la trace
            # s'INSCRIT, elle ne s'ENVOIE pas. Ces fiches n'ont pas d'abonne
            # (voir `_enrol`), et il ne faut pas que cet appel en fabrique un :
            # le compte de service de la route publique deviendrait abonne du
            # poste au premier compte rendu refuse.
            self.sudo().with_context(
                mail_post_autofollow=False,
            ).message_post(
                body=resume_au_fil, message_type="comment",
                subtype_xmlid="mail.mt_note")
        except Exception:  # noqa: BLE001
            # Le refus vaut quand meme : une trace qui echoue ne doit pas
            # transformer un 409 en 500.
            _logger.exception(
                "[bf_policy] trace du compte rendu hors ordre non ecrite")

    def _close_order(self, order_id, result, detail=""):
        """Le poste rend compte. Rend ``(ok, raison)``, ne leve jamais.

        ⚠️ L'identifiant d'ordre doit correspondre a l'ordre EN COURS. Sans ce
        controle, le compte rendu d'un ordre ancien (un ordre annule puis
        repose, un poste qui rejoue son enrolement sous le meme UUID) fermerait
        l'ordre du jour. Un compte rendu refuse laisse quand meme une TRACE :
        voir `_tracer_compte_rendu_hors_ordre`.

        ⚠️ UNE SEULE EXCEPTION, ET ELLE EST EN TETE : le rejeu EXACT du
        dernier ordre ferme repond 200. Un accuse perdu laissait sinon le
        poste allume pour toujours, et avec lui la fenetre ou l'effacement est
        encore reversible.

        ⚠️ CE QU'UN « done » NE FAIT PLUS : detruire le sequestre. C'est la
        PAROLE DU POSTE, et rien d'autre. Qui garde le portable, connait sa
        phrase LUKS et lit son `order_id` dans policy-public.json (0644) peut
        POSTer `{"result": "done"}` — et l'organisation perdait la cle de
        recuperation d'un disque parfaitement lisible. Le sequestre est donc
        MARQUE a retirer, et un geste humain l'efface.

        ⚠️ TROIS RESULTATS, ET « refused » N'EST PAS « failed » : un echec se
        retente a la synchronisation suivante, un refus de la garde du poste
        (l'ordre ne nomme pas SA machine, par exemple) ne peut pas aboutir tant
        que sa cause n'est pas levee. Il laisse donc l'ordre pose, sans
        incrementer le compteur d'echecs, et le rend visible comme demandant un
        geste humain.

        ⚠️ SEUL UN EFFACEMENT CONFIRME ARCHIVE LA FICHE. Un poste verrouille a
        un disque intact et doit continuer a recevoir sa politique : l'archiver
        le faisait tomber en 401, `_enrol` refusait son UUID, et plus aucun
        ordre ne pouvait lui etre pose.
        """
        self.ensure_one()
        # --- UN REJEU EXACT DU DERNIER ORDRE FERME REPOND 200 ---------
        # LE CAS, et il laisse un poste allume pour toujours : le poste
        # condamne son disque, rend compte, et la coupure Wi-Fi emporte
        # l'accuse. Par contrat, il ne redemarre pas sans avoir rendu compte
        # (un poste redemarre ne reparle plus), donc il rejoue a la synchro
        # suivante. Sans cette memoire, le rejeu recevait 409 — « cet ordre
        # n'est plus d'actualite » — et le poste restait allume indefiniment.
        # Or tant qu'il tourne, le volume est ouvert et la cle maitresse est
        # dans le noyau : la fenetre ou l'effacement est encore reversible
        # reste ouverte, elle aussi, pour toujours.
        # L'egalite doit porter sur les DEUX : un meme identifiant avec un
        # autre mot n'est pas un rejeu, c'est un compte rendu qui ne colle
        # plus, et il doit garder son 409 et sa trace.
        if self._est_un_rejeu(order_id, result):
            _logger.info(
                "[bf_policy] rejeu du dernier ordre ferme sur %s (%s) : %s — "
                "accepte sans rien refermer", self.hostname, self.machine_uuid,
                result)
            return True, "rejeu du dernier ordre ferme"
        attendu = self.wipe_order_id or ""
        if self.wipe_state not in _WIPE_EN_COURS:
            self._tracer_compte_rendu_hors_ordre(
                order_id, result, detail, _("aucun ordre en cours"))
            return False, "aucun ordre en cours"
        # En OCTETS : `compare_digest` sur deux chaines leve TypeError des qu'un
        # caractere non ASCII apparait, et la valeur arrive d'un client. Compare
        # des chaines, et un corps bricole rendait un 500 au lieu d'un refus.
        if not attendu or not order_id or not secrets.compare_digest(
                str(order_id).encode(), attendu.encode()):
            self._tracer_compte_rendu_hors_ordre(
                order_id, result, detail, _("identifiant d'ordre inconnu"))
            return False, "identifiant d'ordre inconnu"
        # Aplati AVANT la fiche et le journal : un saut de ligne dans le detail
        # fabrique une fausse ligne de journal, avec son faux niveau.
        detail = _une_ligne(detail)[:255]
        if result == "refused":
            # L'ordre reste POSE : il est encore servi au poste, la fiche ne
            # s'archive pas, le sequestre n'est pas touche. Mais il se LIT
            # comme demandant un geste, au lieu de se confondre avec un poste
            # hors ligne qui ne rend jamais compte.
            self.sudo().with_context(**{_WIPE_SRV_CTX: True}).write({
                "wipe_state": "refused",
                "wipe_refusals": self.wipe_refusals + 1,
                "wipe_detail": detail or _("refus sans motif"),
            })
            _logger.warning(
                "[bf_policy] depart REFUSE PAR LE POSTE sur %s (%s) mode=%s : "
                "%s", self.hostname, self.machine_uuid, self.wipe_mode,
                detail or "-")
            return True, "refus enregistre"
        if result != "done":
            self.sudo().with_context(**{_WIPE_SRV_CTX: True}).write({
                "wipe_state": "failed",
                "wipe_failures": self.wipe_failures + 1,
                "wipe_detail": detail or _("echec sans detail"),
            })
            _logger.warning(
                "[bf_policy] depart EN ECHEC sur %s (%s) : %s",
                self.hostname, self.machine_uuid, detail or "-")
            return True, "echec enregistre"
        # Un « done » dont le detail commence par « INCOMPLET » n'est PAS un
        # effacement : le poste a laisse intact au moins un volume chiffre qui
        # lui appartient. Voir `_dit_incomplet`.
        incomplet = _dit_incomplet(detail)
        vals = {
            "wipe_state": "done",
            "wipe_closed_on": fields.Datetime.now(),
            "wipe_order_id": False,
            "wipe_detail": detail,
            "wipe_incomplete": incomplet,
            # Memoire du dernier ordre FERME, pour qu'un rejeu reponde 200
            #. Seul un `done` ferme : `failed` et `refused` laissent
            # l'ordre pose, donc `wipe_order_id` les couvre deja.
            "wipe_last_closed_order_id": attendu,
            "wipe_last_closed_result": result,
        }
        if self.wipe_mode == "wipe":
            # La revocation est la CONSEQUENCE d'un effacement execute. Pour un
            # verrouillage, la fiche RESTE active : son disque est intact.
            # ⚠️ Un effacement INCOMPLET archive tout de meme : les volumes
            # retenus — la racine comprise, toujours retenue par l'agent
            # du poste — ont bien perdu leurs emplacements de cles, donc le
            # poste ne reviendra pas. Ce qui reste a faire est PHYSIQUE, sur
            # l'autre disque. Pour lui reposer un ordre, il faut donc le
            # reactiver d'abord, comme pour tout poste revoque ; la garde
            # « deja efface » ne s'y oppose plus (voir `_order_departure`).
            vals["active"] = False
            # ⚠️ ET SURTOUT PAS QUAND C'EST INCOMPLET. Lever le marqueur ferait
            # retirer, par un gardien qui a « constate », la phrase de passe
            # d'un volume PARFAITEMENT LISIBLE — celui qui n'a pas ete traite,
            # ou se trouve l'emplacement de cle de la personne qui part, qui
            # en connait la phrase. C'est le defaut cote poste, deplace sur
            # la fiche. La cle reste donc en depot, et l'ecran dit pourquoi.
            if not incomplet:
                # Le sequestre est MARQUE, pas detruit : voir
                # la docstring. Le bouton de constat l'efface.
                vals["disk_escrow_to_drop"] = True
        self.sudo().with_context(**{_WIPE_SRV_CTX: True}).write(vals)
        if incomplet:
            _logger.warning(
                "[bf_policy] depart CONFIRME MAIS INCOMPLET sur %s (%s) "
                "mode=%s — sequestre CONSERVE, un volume de ce poste n'a pas "
                "ete traite : %s",
                self.hostname, self.machine_uuid, self.wipe_mode, detail or "-")
        else:
            _logger.warning(
                "[bf_policy] depart CONFIRME sur %s (%s) mode=%s : %s",
                self.hostname, self.machine_uuid, self.wipe_mode, detail or "-")
        return True, "ok"

    # -------------------------------------------------------------- sequestre
    @api.model
    def _valid_passphrase(self, passphrase):
        """Une phrase de passe plausible pour LUKS, et rien d'autre.

        On refuse tout ce qui n'est pas de l'ASCII imprimable : cryptsetup lit
        des octets bruts, et une phrase contenant un saut de ligne ou un
        caractere non ASCII serait retapee differemment le jour ou elle sert —
        c'est-a-dire au pire moment.
        """
        if not isinstance(passphrase, str):
            return False
        if not 8 <= len(passphrase) <= 256:
            return False
        return all(0x20 <= ord(c) <= 0x7E for c in passphrase)

    def _escrow_disk_passphrase(self, passphrase):
        """Range la phrase de passe de ce poste. Rend ``(ok, raison)``.

        Appele en sudo depuis l'enrolement. Ne leve jamais : l'installateur doit
        pouvoir degrader vers la saisie manuelle, et un sequestre rate ne doit
        pas faire echouer un enrolement par ailleurs valide.

        ⚠️ Une phrase VIDE ne remet pas le champ a zero. Une re-synchronisation
        ou un ré-enrolement sans phrase ne doit pas effacer un depot existant :
        oublier une cle par omission serait un defaut silencieux, et le seul
        chemin qui efface est le bouton dedie.

        ⚠️ Un depot EXISTANT n'est jamais remplace (18.0.2.11.0), meme par le
        proprietaire du poste. On rend ``(False, raison)`` : l'installateur,
        qui ne se sert de la phrase tiree que si le depot est confirme,
        retombe alors sur la saisie manuelle. Une reinstallation normale tire
        un nouvel UUID, donc une nouvelle fiche, et n'est pas concernee ; seul
        un enrolement rejoue sous le meme UUID l'est. Remplacer volontairement
        un depot passe par « Retirer le sequestre », qui exige le droit dedie
        et laisse une trace.
        """
        self.ensure_one()
        if not passphrase:
            return False, "aucune phrase fournie"
        if self.sudo().disk_passphrase_enc:
            _logger.warning(
                "[bf_policy] depot refuse pour %s : une phrase est deja en "
                "sequestre", self.machine_uuid)
            return False, "une phrase est deja en depot pour ce poste"
        if not self._valid_passphrase(passphrase):
            return False, "phrase de passe refusee (longueur ou caracteres)"
        try:
            ciphertext = escrow.encrypt(passphrase)
        except escrow.EscrowUnavailable as exc:
            _logger.warning(
                "[bf_policy] sequestre impossible pour %s : %s",
                self.machine_uuid, exc)
            return False, str(exc)
        except Exception:  # noqa: BLE001
            _logger.exception("[bf_policy] chiffrement du sequestre en echec")
            return False, "echec du chiffrement"
        self.write({
            "disk_passphrase_enc": ciphertext,
            "disk_escrowed_on": fields.Datetime.now(),
        })
        _logger.info("[bf_policy] phrase de passe sequestree pour %s (%s)",
                     self.hostname, self.machine_uuid)
        return True, ""

    def _read_disk_passphrase(self):
        """Dechiffre, sans journaliser ni compter. Reserve a l'action ci-dessous."""
        self.ensure_one()
        return escrow.decrypt(self.sudo().disk_passphrase_enc or "")

    def action_reveal_passphrase(self):
        """Bouton « Reveler » : rend la phrase, et laisse une trace durable.

        POURQUOI UN BOUTON ET PAS UN CHAMP AFFICHE
        Journaliser la LECTURE d'un champ oblige a surcharger `_read_format`, le
        seul point ou toutes les lectures passent — et une surcharge qui ECRIT
        pendant une lecture se declenche aussi sur les listes, ou elle finit en
        AccessError. Un bouton explicite donne le meme audit sans toucher au
        chemin de lecture, et il dit a la personne qu'elle est en train de faire
        quelque chose de consequent.
        """
        self.ensure_one()
        if not self.env.user.has_group("bf_policy.group_disk_escrow_read"):
            raise AccessError(_(
                "Il faut le droit « Peut révéler les phrases de passe de "
                "disque » pour lire un séquestre."))
        if not self.disk_escrowed_on:
            raise UserError(_(
                "Aucune phrase de passe n'est en dépôt pour ce poste. Il a été "
                "installé avant l'activation du séquestre, ou le dépôt a "
                "échoué et la phrase a été tapée à la main."))
        try:
            passphrase = self._read_disk_passphrase()
        except escrow.EscrowUnavailable as exc:
            raise UserError(_(
                "Le séquestre n'est pas configuré sur ce serveur : %s", exc))
        except Exception as exc:  # noqa: BLE001 — cle changee, donnee abimee
            raise UserError(_(
                "Impossible de déchiffrer ce dépôt (%s). La clé de séquestre "
                "a-t-elle changé depuis l'installation de ce poste ?", exc))

        # Trace durable AVANT de rendre la valeur : si l'ecriture echoue, la
        # phrase ne sort pas. Un audit qu'on peut contourner en faisant planter
        # l'ecriture n'est pas un audit.
        self.sudo().write({
            "disk_reveal_count": self.disk_reveal_count + 1,
            "disk_last_revealed_on": fields.Datetime.now(),
            "disk_last_revealed_by": self.env.user.id,
        })
        _logger.warning(
            "[bf_policy] phrase de passe revelee : machine=%s (%s) par %s",
            self.hostname, self.machine_uuid, self.env.user.login)

        # ⚠️ On ne passe PAS la phrase au wizard : elle serait alors ecrite en
        # clair dans une colonne PostgreSQL. Voir BfPolicyMachineReveal.
        # `passphrase` a servi ici a prouver que le dechiffrement aboutit avant
        # de compter la revelation ; c'est tout ce qu'on lui demande.
        del passphrase
        # sudo + contexte : le groupe dedie n'a pas le droit de creer ces
        # ecrans lui-meme ; seul ce bouton en cree, donc toute lecture est
        # comptee.
        # create_uid reste l'usager courant : sudo() ne change pas env.uid.
        wizard = self.env["bf.policy.machine.reveal"].sudo().with_context(
            **{_REVEAL_CTX: True}).create({"machine_id": self.id})
        return {
            "type": "ir.actions.act_window",
            "name": _("Phrase de passe du disque"),
            "res_model": "bf.policy.machine.reveal",
            "res_id": wizard.id,
            "view_mode": "form",
            "target": "new",
        }

    def action_forget_passphrase(self):
        """Retire le depot, par le droit de sequestre.

        Sert quand un poste est detruit ou son disque reinitialise : garder la
        cle d'un disque qui n'existe plus n'a que des inconvenients.
        """
        self.ensure_one()
        if not self.env.user.has_group("bf_policy.group_disk_escrow_read"):
            raise AccessError(_(
                "Il faut le droit « Peut révéler les phrases de passe de "
                "disque » pour retirer un séquestre."))
        return self._retirer_le_sequestre()

    def action_drop_escrow(self):
        """Bouton « Retirer le sequestre », par le droit de gardien.

        POURQUOI CE BOUTON EXISTE
        Un `done` en mode effacement n'efface plus la phrase de passe : il la
        MARQUE a retirer. Un compte rendu arrive sur la seule parole du poste,
        et qui garde le portable peut l'envoyer sans rien avoir efface — on
        perdait alors la cle de recuperation d'un disque parfaitement lisible.

        Presser ce bouton est le geste qui dit « j'ai constate l'etat du
        disque ». Ce n'est pas la meme chose que « le poste a confirme », et la
        fiche affiche les deux separement.

        ⚠️ Reserve au droit de GARDIEN et non au droit de sequestre : detruire
        la derniere cle d'un disque est du cote de l'effacement, pas de la
        recuperation. Qui porte le droit de sequestre garde `action_forget_
        passphrase`, qui fait le meme geste pour un poste mis au rebut.

        ⚠️ LE CONTROLE PORTE SUR LE MARQUEUR, ET IL EST COTE SERVEUR.
        Avant, la methode ne regardait que le depot : le bouton n'etait cache
        que par la vue, et rien n'empechait un appel direct de faire
        disparaitre le marqueur. Or ce marqueur est la seule chose qui dit
        qu'un geste humain attend sur ce disque — et depuis cette garde, c'est lui qui
        decide si « deja efface » vaut constate ou simple parole du poste.
        Il se leve donc, et se baisse, par ce chemin-ci seulement.

        ⚠️ ET IL FONCTIONNE SANS DEPOT. Un poste sans phrase sequestree porte
        quand meme le marqueur apres un `done` : sans ça, son marqueur restait
        leve pour toujours et il restait reordonnable indefiniment, ce que la garde
        voulait pour un faux `done` mais pas pour un vrai.
        """
        self.ensure_one()
        self._check_wipe_right()
        if not self.sudo().disk_escrow_to_drop:
            raise UserError(_(
                "Rien a constater sur ce poste : aucun compte rendu "
                "d'effacement n'attend d'etre verifie.\n\n"
                "Pour retirer le depot d'un poste mis au rebut, c'est l'autre "
                "bouton — celui du droit de sequestre."))
        return self._retirer_le_sequestre()

    def _retirer_le_sequestre(self):
        """Efface le depot et le marqueur. Le seul chemin qui efface une
        phrase sequestree ; les deux boutons passent par ici.

        ⚠️ Le contexte de SERVICE est pose ici parce que `disk_escrow_to_drop`
        est protege par la surcharge de `write` : le marqueur
        qui dit « un geste humain attend sur ce disque » ne doit pas pouvoir
        disparaitre par un `write` de passage. Les deux boutons qui passent par
        ici l'ont deja gagne, chacun par son droit.
        """
        self.ensure_one()
        self.sudo().with_context(**{_WIPE_SRV_CTX: True}).write({
            "disk_passphrase_enc": False,
            "disk_escrowed_on": False,
            "disk_escrow_to_drop": False,
        })
        _logger.warning(
            "[bf_policy] sequestre retire : machine=%s (%s) par %s",
            self.hostname, self.machine_uuid, self.env.user.login)
        return True


# Cle de contexte posee par action_reveal_passphrase, et par lui seul. Le
# contexte se transmet par RPC ; c'est pourquoi create() exige AUSSI le mode
# superutilisateur, qu'aucun appel distant ne peut obtenir.
_REVEAL_CTX = "bf_policy_reveal_from_button"
# Duree pendant laquelle un ecran de revelation rend la phrase a la personne
# qui l'a ouvert. Au-dela, il faut reappuyer sur le bouton, donc etre recompte.
REVEAL_TTL_SECONDS = 300


class BfPolicyMachineReveal(models.TransientModel):
    """Ecran jetable qui affiche une phrase de passe sequestree.

    ⚠️ POURQUOI `passphrase` EST CALCULE ET NON STOCKE
    « Transitoire » ne veut pas dire « pas en base ». Un TransientModel a une
    VRAIE table PostgreSQL, et un `fields.Char` ordinaire y est une VRAIE
    colonne : la phrase de passe de chiffrement integral d'un poste y serait
    ecrite en clair. Le menage automatique ne rattrape pas ca : il est pilote
    par le cron `base.autovacuum_job`, qui passe une fois par jour, avec un age
    minimum d'une heure. Une revelation faite le soir survit donc jusqu'au
    lendemain — et la sauvegarde nocturne (`pg_dump` complet, pousse hors site)
    tombe
    dans cette fenetre. La phrase serait sortie du serveur, en clair, dans
    exactement le fichier que `models/escrow.py` s'emploie a rendre inutile.

    Calcule et non stocke : la table ne porte qu'un `machine_id`, et le clair
    ne vit que le temps de la reponse JSON-RPC qui peint l'ecran.

    ⚠️ SEUL LE BOUTON CREE CES ECRANS (18.0.2.11.0)
    Le droit d'acces du groupe dedie est en lecture seule, create() exige le
    superutilisateur et le contexte du bouton, et la phrase n'est rendue qu'a
    la personne qui a ouvert l'ecran (create_uid), pendant REVEAL_TTL_SECONDS.
    Toute lecture passe donc par le compteur et par « revelee par ».
    """

    _name = "bf.policy.machine.reveal"
    _description = "Blue Fox Policy — Révéler une phrase de passe"

    machine_id = fields.Many2one("bf.policy.machine", readonly=True)
    passphrase = fields.Char("Phrase de passe", readonly=True,
                             compute="_compute_passphrase", store=False)

    @api.model_create_multi
    def create(self, vals_list):
        if not (self.env.su and self.env.context.get(_REVEAL_CTX)):
            raise AccessError(_(
                "Une phrase de passe de disque ne se révèle que par le bouton "
                "« Révéler la phrase de passe » de la fiche du poste."))
        return super().create(vals_list)

    @api.depends("machine_id")
    @api.depends_context("uid")
    def _compute_passphrase(self):
        """Dechiffre a l'affichage, et re-controle le droit a chaque lecture.

        Le controle est refait ici plutot que d'etre suppose acquis au bouton :
        l'id d'un wizard transitoire est devinable, et rien n'empeche quelqu'un
        d'autre de lire l'enregistrement. Sans ce garde-fou, retirer le droit a
        quelqu'un ne lui retirerait pas les ecrans deja ouverts.
        """
        allowed = self.env.user.has_group("bf_policy.group_disk_escrow_read")
        limite = fields.Datetime.now() - timedelta(seconds=REVEAL_TTL_SECONDS)
        for wizard in self:
            ouvert = wizard.sudo()
            if (not allowed or not ouvert.machine_id
                    or ouvert.create_uid != self.env.user
                    or not ouvert.create_date or ouvert.create_date < limite):
                wizard.passphrase = False
                continue
            try:
                wizard.passphrase = ouvert.machine_id._read_disk_passphrase()
            except Exception:  # noqa: BLE001 — cle absente, changee, abimee
                # Le bouton a deja explique l'echec avec sa cause exacte. Ici,
                # on ne peut que rendre un champ vide : lever pendant un calcul
                # se declencherait aussi a l'ouverture de la liste.
                wizard.passphrase = False


class BfPolicyMachineDeparture(models.TransientModel):
    """Ecran de confirmation d'un ordre de depart.

    POURQUOI UN ECRAN ET PAS UN `confirm=` SUR LE BOUTON
    Un `confirm=` se franchit d'un clic distrait, et le chemin qui detruit un
    disque n'est pas de la meme classe de risque que le reste du module. Ici,
    il faut retaper le nom d'hote du poste : on ne le fait pas par accident, et
    on ne le fait pas sur la mauvaise ligne d'une liste.

    L'ecran ne porte aucune valeur sensible — l'ordre lui-meme n'est pas un
    secret — donc, contrairement a l'ecran de revelation, le champ peut etre
    stocke sans que ce soit un probleme.
    """

    _name = "bf.policy.machine.departure"
    _description = "Blue Fox Policy — Ordonner le depart d'un poste"

    machine_id = fields.Many2one("bf.policy.machine", required=True,
                                 readonly=True, ondelete="cascade")
    hostname = fields.Char(related="machine_id.hostname", readonly=True)
    # ⚠️ L'UUID ET L'ORGANISATION SONT AFFICHES, parce que le nom d'hote NE
    # DISCRIMINE PAS : la seule contrainte d'unicite du modele porte sur
    # `machine_uuid`, et `_enrol` nomme « blue-fox-os » tout poste installe
    # sans nom. Dans un parc a homonymes, la retape etait donc satisfaisable
    # sur la mauvaise fiche — le piege que l'ecran existe pour fermer.
    machine_uuid = fields.Char(related="machine_id.machine_uuid", readonly=True,
                               string="UUID machine")
    org_id = fields.Many2one(related="machine_id.org_id", readonly=True,
                             string="Organisation")
    user_id = fields.Many2one(related="machine_id.user_id", readonly=True)
    last_seen = fields.Datetime(related="machine_id.last_seen", readonly=True)
    disk_escrowed = fields.Boolean(related="machine_id.disk_escrowed",
                                   readonly=True)
    # --- Ce que la derniere synchro a ANNONCE ----------------
    agent_departure_capable = fields.Boolean(
        related="machine_id.agent_departure_capable", readonly=True,
        string="Le poste sait executer un ordre de depart")
    last_seen_capabilities = fields.Char(
        related="machine_id.last_seen_capabilities", readonly=True,
        string="Capacites annoncees")
    capabilities_seen_on = fields.Datetime(
        related="machine_id.capabilities_seen_on", readonly=True,
        string="Capacites vues le")
    # ⚠️ LA SORTIE EXPLICITE, ET ELLE DOIT RESTER EXPLICITE.
    # Sans elle, un parc entier serait bloque le jour ou l'image qui porte
    # l'assistant n'est pas encore partout — et c'est precisement ce jour-la
    # qu'on a besoin de verrouiller un poste. Avec elle cochee par defaut,
    # elle ne servirait a rien. Elle se coche, donc, et la case dit ce qu'on
    # assume : l'ordre sera marque « remis » et ne s'executera pas.
    force_sans_capacite = fields.Boolean(
        "Poser quand meme, j'assume",
        help="A cocher pour poser l'ordre sur un poste qui n'a pas annonce "
             "savoir l'executer. Ce qui se passe alors : l'ordre part, l'agent "
             "d'avant ne le reconnait pas et l'ecarte comme une reponse hors "
             "schema. Sa synchronisation sort quand meme en 0, unite verte, "
             "et rien ne le signale au serveur : la fiche affichera « Ordre "
             "remis au poste » sans que rien ne soit verrouille ni efface. A "
             "reserver au cas ou l'on sait pourquoi on le fait, p. ex. un poste "
             "qu'on va monter a la main dans l'heure.")
    mode = fields.Selection(
        [("lock", "Verrouiller le compte sur le poste"),
         ("wipe", "Effacer le poste (irreversible)")],
        required=True, string="Ce qu'on demande au poste")
    reason = fields.Char("Motif", help="Inscrit sur la fiche du poste, et nulle "
                                       "part ailleurs : il ne part pas au poste.")
    # La cible du verrouillage se CHOISIT ici : sur un poste partage, la
    # personne qui part n'est pas forcement l'usager d'enrolement.
    # ⚠️ DEFAUT A FAUX : le poste personnel est le cas courant, et c'est la
    # purge COMPLETE qui ferme la fenetre hors ligne. Voir le champ du meme nom
    # sur bf.policy.machine.
    seat_only = fields.Boolean(
        "Poste partage : ne viser que cette personne", default=False,
        help="A cocher pour un POSTE PARTAGE, ou purger tout le cache "
             "fermerait la porte aux autres emprunteurs.\n"
             "⚠️ Sur un poste PERSONNEL, laisser decoche : la purge ciblee se "
             "contente d'invalider le cache, elle ne retire pas le mot de "
             "passe hache, et la session hors ligne reste ouvrable. C'est la "
             "purge complete qui ferme la fenetre.")
    target_login = fields.Char(
        "Personne visee",
        help="L'identifiant Odoo de la personne qui part — souvent son "
             "adresse de courriel. Par defaut l'usager d'enrolement du poste ; "
             "a changer quand c'est quelqu'un d'autre.\n"
             "⚠️ Le poste n'en garde que la partie AVANT l'arobase (sssd nomme "
             "en forme courte), et refuse une saisie mal formee ou de plus de "
             "128 caracteres plutot que de la tronquer.")
    confirmation = fields.Char(
        "Retapez le nom d'hote",
        help="Le nom d'hote du poste, tel qu'affiche ci-dessus.")

    @api.model_create_multi
    def create(self, vals_list):
        if not (self.env.su and self.env.context.get(_WIPE_CTX)):
            raise AccessError(_(
                "Un ordre de depart ne se pose que par le bouton « Depart de "
                "la personne » de la fiche du poste."))
        return super().create(vals_list)

    def action_confirm(self):
        """Pose l'ordre decrit par cet ecran.

        ⚠️ ON LIT CET ECRAN AVANT TOUT ACCES `sudo()`. Le cache de l'ORM est
        partage entre `self` et `self.sudo()` pour un champ ordinaire : un
        prechargement sous `sudo` remplit le cache, et la lecture suivante rend
        la valeur sans redeclencher le controle de la regle d'acces. La regle
        « ecrans ouverts par soi » ne mordrait plus, et un porteur du droit
        confirmerait l'ecran d'un collegue — l'ordre partant sous son nom.
        """
        self.ensure_one()
        # Premiere lecture, hors sudo : c'est elle qui fait jouer la regle.
        frappe = self.confirmation or ""
        mode, motif = self.mode, self.reason or ""
        vise_un_seul, cible = self.seat_only, self.target_login or ""
        force = self.force_sans_capacite
        machine = self.sudo().machine_id
        # Comparaison stricte, sans tolerance de casse ni d'espaces en trop :
        # l'exigence est de RELIRE le nom, pas de le reconnaitre vaguement.
        if frappe != (machine.hostname or ""):
            raise UserError(_(
                "Le nom d'hote retape ne correspond pas a « %s ». Rien n'a "
                "ete fait.", machine.hostname))
        # --- « remis » n'est pas « remis a qui sait le lire » --
        # L'ECRAN est le seul chemin qui pose un ordre (`_order_departure`
        # exige son contexte, et une methode a souligne n'est pas appelable
        # par RPC), donc le refus est ici, a cote de la case qui le leve.
        if not machine.agent_departure_capable and not force:
            raise UserError(_(
                "Ce poste n'a pas annonce savoir executer un ordre de depart, "
                "et rien ne permet de le deviner.\n\n"
                "Derniere synchronisation : %(vue)s. Capacites annoncees : "
                "%(capacites)s. Un poste dont l'image ne porte pas encore "
                "l'assistant recevrait l'ordre, ne le reconnaitrait pas, et la "
                "fiche afficherait « Ordre remis au poste » pour toujours sans "
                "que rien ne soit verrouille ni efface.\n\n"
                "Montez l'image du poste, attendez sa prochaine "
                "synchronisation — dans l'heure s'il est en ligne — puis "
                "revenez. Ou cochez « %(case)s » si vous savez pourquoi vous "
                "le posez quand meme.",
                vue=machine.last_seen or _("jamais"),
                capacites=machine.last_seen_capabilities or _("aucune"),
                case=_("Poser quand meme, j'assume")))
        self.machine_id.with_context(**{_WIPE_CTX: True})._order_departure(
            mode, motif, seat_only=vise_un_seul, target_login=cible)
        if not machine.agent_departure_capable:
            # Assume, donc inscrit : six mois plus tard, « Ordre remis au
            # poste » sans effet doit s'expliquer sans deviner.
            _logger.warning(
                "[bf_policy] ordre de depart pose SANS capacite annoncee "
                "(forcee par %s) : machine=%s (%s) capacites=%r",
                self.env.user.login, machine.hostname, machine.machine_uuid,
                machine.last_seen_capabilities or "")
        return {"type": "ir.actions.act_window_close"}


# Adresse de mise a jour de la boutique Chrome : c'est elle que Brave interroge
# pour une extension de la boutique imposee par politique.
CHROME_STORE_UPDATE_URL = "https://clients2.google.com/service/update2/crx"
# Route servie par ce module pour les extensions Symbifox, hors boutique.
SYMBIFOX_UPDATE_PATH = "/bf_policy/extensions/update.xml"


class BfPolicyExtension(models.Model):
    """Catalogue d'extensions de navigateur imposables par la politique.

    Deux provenances :
    - « store » : la boutique Chrome (Bitwarden, uBlock…). Brave la tire de
      Google, comme une installation a la main ;
    - « symbifox » : nos extensions, hors boutique. Ce module sert lui-meme leur
      paquet signe (CRX3) et le fichier de mise a jour, sur le domaine de
      l'organisation. L'identifiant vient de la cle qui signe : il est stable.

    ⚠️ Hors boutique, Chromium n'accepte une extension imposee que sur Linux
    (et ChromeOS) — donc sur Blue Fox OS. Un poste Windows ou macOS non gere la
    refuserait : ce catalogue ne sert que les machines Blue Fox OS.
    """

    _name = "bf.policy.extension"
    _description = "Blue Fox Policy — Browser Extension"
    _order = "recommended desc, name, extension_id"

    name = fields.Char(required=True)
    extension_id = fields.Char(
        required=True, index=True, string="Extension ID",
        help="Identifiant Chromium : 32 lettres de a à p "
             "(la fin de l'adresse de la fiche dans la boutique Chrome).")
    source = fields.Selection(
        [("store", "Chrome Web Store"), ("symbifox", "Symbifox (served by this instance)")],
        required=True, default="store")
    managed_instance = fields.Boolean(
        string="Pass the instance address",
        help="Pose l'adresse de l'Odoo de l'organisation dans le stockage géré "
             "de l'extension (clé « instance »). L'extension doit la déclarer "
             "dans son schéma ; Symbifox Signets le fait. Elle ne fait que "
             "pré-remplir ses réglages : l'accès reste accordé par la personne.")
    recommended = fields.Boolean(index=True, default=False, string="Recommandée BF")
    note = fields.Char()
    active = fields.Boolean(default=True)

    _sql_constraints = [
        ("extension_id_uniq", "unique(extension_id)",
         "Cette extension est déjà au catalogue."),
    ]

    @api.depends("name", "extension_id")
    def _compute_display_name(self):
        for rec in self:
            rec.display_name = rec.name or rec.extension_id or ""

    @api.constrains("extension_id")
    def _check_extension_id(self):
        # Une coquille ne se verrait qu'au poste, en extension silencieusement
        # absente : on refuse ici tout ce qui n'a pas la forme d'un id Chromium.
        import re as _re
        for rec in self:
            if not _re.fullmatch(r"[a-p]{32}", rec.extension_id or ""):
                from odoo.exceptions import ValidationError
                raise ValidationError(_(
                    "« %s » n'est pas un identifiant d'extension Chromium "
                    "(32 lettres de a à p).", rec.extension_id))

    def _update_url(self, domain: str) -> str:
        self.ensure_one()
        if self.source == "symbifox":
            return f"https://{domain}{SYMBIFOX_UPDATE_PATH}" if domain else ""
        return CHROME_STORE_UPDATE_URL

    def _policy_entry(self, domain: str) -> dict:
        self.ensure_one()
        entry = {
            "id": self.extension_id,
            "name": self.name,
            "update_url": self._update_url(domain),
        }
        if self.managed_instance and domain:
            entry["managed"] = {"instance": f"https://{domain}"}
        return entry
