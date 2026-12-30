"""Appariement approuvé par un appareil déjà apparié.

Le poste neuf (Thunderbird, et plus tard Symbifox Mobile) n'a ni session ni
mot de passe à donner. Il demande un CODE COURT (``user_code``) qu'il affiche,
et garde pour lui un secret long (``device_code``). La personne saisit le code
court sur un appareil qui a déjà accès à CETTE instance (un autre poste
apparié, ou une session web ouverte) et approuve. Le poste neuf, qui interroge
avec son secret, reçoit alors un jeton au nom de qui a approuvé.

C'est la forme de l'« autorisation d'appareil » (RFC 8628), retournée : ici
l'appareil qui approuve est déjà de confiance, le poste neuf ne l'est pas.

🔴 Les bornes, parce que la demande part SANS authentification :
  - réglage d'instance ``bf_email.pairing_approval``, éteint par défaut ;
  - dix minutes de vie, usage unique, secret long gardé haché ;
  - trois demandes vivantes au plus par adresse IP, trente pour l'instance ;
  - le code court ne s'essaie qu'avec un accès déjà ouvert, et cinq essais
    manqués par dix minutes au plus (par appareil, ou par session web) ;
  - l'approbation montre le nom de l'appareil, son adresse IP et l'heure :
    c'est le seul rempart contre « approuve ce code pour moi », qu'aucun
    mécanisme ne peut empêcher (même avertissement que la page de
    consentement en mode code) ;
  - la personne reçoit un avis quand l'appareil est apparié.

Modèle ordinaire, pas ``TransientModel`` : le nettoyeur des transitoires est
un cron, éteint chez certains locataires. Les demandes mortes sont effacées à
chaque nouvelle demande.
"""
import hashlib
import logging
import secrets
from datetime import timedelta

from markupsafe import Markup

from odoo import api, fields, models

_logger = logging.getLogger(__name__)

CLE_REGLAGE = "bf_email.pairing_approval"
DUREE_MINUTES = 10
# Une demande approuvée doit être réclamée vite : le poste neuf interroge toutes
# les cinq secondes. Au-delà, le jeton ne naît plus.
RECLAMATION_MINUTES = 2
INTERVALLE_SECONDES = 5
PAR_IP_MAX = 3
VIVANTES_MAX = 30
ESSAIS_MAX = 5
ESSAIS_FENETRE_MINUTES = 10
# Vingt consonnes sans ambiguïté (ni O/0, ni I/1, ni voyelle : pas de mot).
ALPHABET = "BCDFGHJKLMNPQRSTVWXZ"
LONGUEUR_CODE = 8
# Un approbateur, appareil ou
# personne en session web, n'approuve pas plus de deux appareils par jour. Un
# jeton volé qui s'approuve lui-même par script ne se multiplie donc pas.
APPROBATIONS_MAX = 2
APPROBATIONS_FENETRE_HEURES = 24


def _texte(valeur):
    """Un champ du corps JSON en chaîne : un nombre ou une liste n'y a pas sa
    place, et ne doit pas faire une erreur 500 sur une route publique."""
    return valeur if isinstance(valeur, str) else ""


def normaliser_code(texte):
    """« bcdf-ghjk », « BCDF GHJK » → « BCDFGHJK », ou "" si ce n'est pas un code."""
    brut = "".join(c for c in str(texte or "").upper() if c.isalnum())
    if len(brut) != LONGUEUR_CODE or any(c not in ALPHABET for c in brut):
        return ""
    return brut


def afficher_code(code):
    return f"{code[:4]}-{code[4:]}" if code else ""


class BfEmailPairingRequest(models.Model):
    _name = "bf.email.pairing.request"
    _description = "Pairing request approved from another device"
    _order = "id desc"

    user_code = fields.Char(required=True, index=True)
    device_code_hash = fields.Char(required=True, index=True)
    device_name = fields.Char()
    platform = fields.Char()
    requester_ip = fields.Char()
    expiry = fields.Datetime(required=True)
    last_poll = fields.Datetime()
    state = fields.Selection(
        [("pending", "Pending"), ("approved", "Approved"),
         ("refused", "Refused"), ("consumed", "Consumed")],
        default="pending", required=True)
    user_id = fields.Many2one("res.users", ondelete="cascade")
    approver_device_id = fields.Many2one("bf.email.mobile.device", ondelete="set null")
    approved_via = fields.Selection([("device", "Device"), ("web", "Web session")])
    issued_device_id = fields.Many2one("bf.email.mobile.device", ondelete="set null")

    _sql_constraints = [
        ("device_code_hash_unique", "unique(device_code_hash)",
         "Pairing secret already used."),
    ]

    # ------------------------------------------------------------------
    @api.model
    def _enabled(self):
        valeur = self.env["ir.config_parameter"].sudo().get_param(CLE_REGLAGE, "0")
        return str(valeur).strip().lower() in ("1", "true", "yes")

    @api.model
    def _verrouiller(self):
        """Compter puis créer (ou approuver) sans qu'une requête parallèle passe
        entre les deux : les plafonds ne cèdent pas aux rafales.

        🔴 Pas un verrou consultatif : Odoo est en lecture répétable, et
        l'instantané de la transaction est déjà pris (authentification, usager
        public) quand on arrive ici. Une requête qui aurait ATTENDU un verrou
        compterait encore sur l'état d'avant. On
        réécrit donc une même ligne : la seconde requête attend la première,
        puis échoue en conflit de sérialisation, et Odoo la rejoue sur un
        instantané neuf, qui voit la demande créée ou approuvée. La ligne est
        celle du réglage, qui existe dès qu'il est allumé ; sa valeur ne change pas."""
        self.env.cr.execute(
            "UPDATE ir_config_parameter SET value = value WHERE key = %s", (CLE_REGLAGE,))

    @api.model
    def _refus_approbateur(self, user, approver_device=None):
        """Pourquoi cet approbateur ne peut pas approuver, ou None.

        - « chain_refused » : un appareil né d'une approbation n'en approuve pas
          d'autre. Sans cette borne, un jeton volé s'approuvait des héritiers
          qui survivaient à sa révocation, et ainsi de suite.
        - « approval_limit » : deux approbations par approbateur et par jour.
        Le verrou est déjà pris par l'appelant."""
        if approver_device and approver_device.approved_via:
            return "chain_refused"
        depuis = fields.Datetime.now() - timedelta(hours=APPROBATIONS_FENETRE_HEURES)
        Device = self.env["bf.email.mobile.device"].sudo().with_context(active_test=False)
        if approver_device:
            nes = Device.search_count([("approved_by_device_id", "=", approver_device.id),
                                       ("create_date", ">=", depuis)])
            en_attente = self.sudo().search_count([
                ("state", "=", "approved"), ("approver_device_id", "=", approver_device.id),
                ("expiry", ">=", fields.Datetime.now())])
        else:
            nes = Device.search_count([("approved_via", "=", "web"),
                                       ("approved_by_device_id", "=", False),
                                       ("user_id", "=", user.id),
                                       ("create_date", ">=", depuis)])
            en_attente = self.sudo().search_count([
                ("state", "=", "approved"), ("approved_via", "=", "web"),
                ("user_id", "=", user.id), ("expiry", ">=", fields.Datetime.now())])
        if nes + en_attente >= APPROBATIONS_MAX:
            _logger.warning("Appariement approuvé : plafond de %s approbations par jour "
                            "atteint par %s (%s)", APPROBATIONS_MAX, user.login,
                            "appareil %s" % approver_device.id if approver_device
                            else "session web")
            return "approval_limit"
        return None

    @api.model
    def _annuler(self, secret):
        """Le poste neuf renonce : sa demande en attente disparaît tout de suite
        et ne compte plus contre le plafond de son adresse. Rien n'est dit de
        ce qui existait : la réponse est la même dans tous les cas."""
        secret = _texte(secret).strip()
        if not secret:
            return
        self.sudo().search([("device_code_hash", "=", self._hash(secret)),
                            ("state", "=", "pending")]).unlink()

    @staticmethod
    def _hash(secret):
        return hashlib.sha256((secret or "").encode("utf-8")).hexdigest()

    @api.model
    def _purger(self):
        """Effacer les demandes mortes : expirées, ou finies depuis un jour."""
        maintenant = fields.Datetime.now()
        self.sudo().search([
            "|", ("expiry", "<", maintenant - timedelta(days=1)),
            "&", ("state", "!=", "pending"), ("write_date", "<", maintenant - timedelta(days=1)),
        ]).unlink()

    @api.model
    def _vivantes(self):
        return self.sudo().search([("state", "=", "pending"),
                                   ("expiry", ">=", fields.Datetime.now())])

    # ------------------------------------------------------------------
    @api.model
    def _start(self, device_name, platform, ip):
        """Ouvrir une demande. Rend ``(erreur, None)`` ou ``(None, réponse)``."""
        if not self._enabled():
            return "disabled", None
        self._verrouiller()
        self._purger()
        vivantes = self._vivantes()
        if len(vivantes) >= VIVANTES_MAX or (
                ip and len(vivantes.filtered(lambda r: r.requester_ip == ip)) >= PAR_IP_MAX):
            _logger.warning("Appariement approuvé : demande refusée, trop de demandes "
                            "vivantes (%s au total)", len(vivantes))
            return "too_many_requests", None
        codes_vivants = set(vivantes.mapped("user_code"))
        for _essai in range(10):
            code = "".join(secrets.choice(ALPHABET) for _ in range(LONGUEUR_CODE))
            if code not in codes_vivants:
                break
        else:  # pragma: no cover — 20^8 codes pour trente demandes
            return "too_many_requests", None
        secret = secrets.token_urlsafe(32)
        self.sudo().create({
            "user_code": code,
            "device_code_hash": self._hash(secret),
            "device_name": _texte(device_name).strip()[:80],
            "platform": _texte(platform).strip()[:20],
            "requester_ip": _texte(ip)[:64],
            "expiry": fields.Datetime.now() + timedelta(minutes=DUREE_MINUTES),
        })
        return None, {
            "user_code": afficher_code(code),
            "device_code": secret,
            "expires_in": DUREE_MINUTES * 60,
            "interval": INTERVALLE_SECONDES,
        }

    @api.model
    def _eligible(self, user):
        """Qui peut recevoir un appareil : la même règle que la page de
        consentement (usager interne actif, boîte courriel active)."""
        if not user or not user.active or user.share or not user.has_group("base.group_user"):
            return False
        return bool(self.env["bf.email.account"].sudo().search_count(
            [("user_id", "=", user.id), ("active", "=", True)]))

    @api.model
    def _essais_epuises(self, device):
        """Cinq codes manqués en dix minutes et cet appareil n'essaie plus."""
        depuis = device.pairing_failures_since
        if not depuis or fields.Datetime.now() - depuis > timedelta(minutes=ESSAIS_FENETRE_MINUTES):
            return False
        return device.pairing_failures >= ESSAIS_MAX

    @api.model
    def _noter_echec(self, device):
        maintenant = fields.Datetime.now()
        depuis = device.pairing_failures_since
        if not depuis or maintenant - depuis > timedelta(minutes=ESSAIS_FENETRE_MINUTES):
            device.sudo().write({"pairing_failures": 1, "pairing_failures_since": maintenant})
        else:
            device.sudo().write({"pairing_failures": device.pairing_failures + 1})
        _logger.info("Appariement approuvé : code inconnu essayé par l'appareil %s (%s)",
                     device.id, device.pairing_failures)

    @api.model
    def _par_code(self, texte):
        code = normaliser_code(texte)
        if not code:
            return self.browse()
        return self._vivantes().filtered(lambda r: r.user_code == code)[:1]

    def _details(self):
        self.ensure_one()
        reste = max(0, int((self.expiry - fields.Datetime.now()).total_seconds()))
        return {
            "user_code": afficher_code(self.user_code),
            "device_name": self.device_name or "",
            "platform": self.platform or "",
            "ip": self.requester_ip or "",
            "requested_at": fields.Datetime.to_string(self.create_date),
            "expires_in": reste,
        }

    def _decider(self, user, approuver, approver_device=None):
        """Approuver ou refuser au nom de ``user`` (déjà authentifié). Rend
        True, False (demande déjà décidée ou expirée), ou le code d'un refus de
        l'approbateur (« chain_refused », « approval_limit »)."""
        self.ensure_one()
        self._verrouiller()
        self.invalidate_recordset()
        if self.state != "pending" or self.expiry < fields.Datetime.now():
            return False
        if approuver:
            refus = self._refus_approbateur(user, approver_device)
            if refus:
                return refus
        self.sudo().write({
            "state": "approved" if approuver else "refused",
            # 🔴 Approuvée, elle ne vit plus que le temps d'être réclamée : sans
            # cette borne, un secret dérobé plus tard donnait encore un jeton.
            "expiry": fields.Datetime.now() + timedelta(minutes=RECLAMATION_MINUTES),
            "user_id": user.id if approuver else False,
            "approver_device_id": approver_device.id if approver_device else False,
            "approved_via": "device" if approver_device else "web",
        })
        _logger.info("Appariement approuvé : demande %s %s par %s (%s)", self.id,
                     "APPROUVÉE" if approuver else "refusée", user.login,
                     "appareil %s" % approver_device.id if approver_device else "session web")
        return True

    @api.model
    def _poll(self, secret):
        """Ce que voit le poste neuf. Rend ``(statut, appareil)`` ; l'appareil
        n'existe que pour « approved », et une seule fois."""
        if not self._enabled():
            return "disabled", None
        secret = _texte(secret).strip()
        if not secret:
            return "invalid", None
        demande = self.sudo().search([("device_code_hash", "=", self._hash(secret))], limit=1)
        if not demande:
            return "invalid", None
        maintenant = fields.Datetime.now()
        if demande.state == "refused":
            demande.unlink()
            return "refused", None
        if demande.state == "consumed":
            return "invalid", None
        if demande.expiry < maintenant and demande.state in ("pending", "approved"):
            demande.unlink()
            return "expired", None
        if demande.state == "pending":
            trop_tot = demande.last_poll and (
                maintenant - demande.last_poll).total_seconds() < INTERVALLE_SECONDES - 1
            demande.write({"last_poll": maintenant})
            return ("slow_down" if trop_tot else "pending"), None
        # Approuvée : le jeton naît ici, une seule fois.
        user = demande.user_id
        if not user or not user.active or user.share:
            demande.unlink()
            return "refused", None
        # L'appareil qui a approuvé a été révoqué (ou supprimé) entre-temps :
        # son approbation tombe avec lui, sans quoi l'enfant naîtrait orphelin.
        if demande.approved_via == "device" and not demande.approver_device_id.active:
            demande.unlink()
            return "refused", None
        Device = self.env["bf.email.mobile.device"]
        appareil = Device._issue(user.id, name=demande.device_name or None,
                                 platform=demande.platform or "desktop")
        appareil.sudo().write({
            "approved_by_device_id": demande.approver_device_id.id or False,
            "approved_via": demande.approved_via,
            "approval_ip": demande.requester_ip or False,
        })
        demande.write({"state": "consumed", "issued_device_id": appareil.id})
        demande._aviser(appareil)
        return "approved", appareil

    def _aviser(self, appareil):
        """La personne apprend qu'un appareil vient d'entrer sur son compte.
        Au mieux : un avis qui échoue ne retire pas l'appareil."""
        self.ensure_one()
        user = self.user_id
        try:
            approbateur = (self.approver_device_id.name if self.approver_device_id
                           else self.env._("a signed-in web session"))
            corps = self.with_context(lang=user.lang).env._(
                "A new device, %(device)s, was paired to your account from the IP "
                "address %(ip)s, approved by %(approver)s. If it was not you, revoke "
                "it in \"My devices\" and change your password.",
                device=appareil.name, ip=self.requester_ip or "?", approver=approbateur)
            if self.approver_device_id:
                # La révocation descend : le dire, pour
                # qu'on ne retire pas l'ancien poste sans savoir.
                corps = "%s %s" % (corps, self.with_context(lang=user.lang).env._(
                    "Revoking %(approver)s will also revoke this new device.",
                    approver=approbateur))
            sujet = self.with_context(lang=user.lang).env._("New device paired")
            self.env["mail.thread"].sudo().message_notify(
                partner_ids=user.partner_id.ids,
                subject=sujet,
                body=corps,
            )
            # 🔴 Qui reçoit ses notifications « dans Odoo » n'aurait que la
            # cloche : or l'avis est le seul signe d'un appareil entré par
            # hameçonnage ou par un jeton volé. Il part aussi en courriel.
            if user.notification_type != "email" and user.email:
                self.env["mail.mail"].sudo().create({
                    "subject": sujet,
                    "body_html": Markup("<p>%s</p>") % corps,
                    "email_from": (self.env["ir.mail_server"]._get_default_from_address()
                                   or user.company_id.email_formatted),
                    "email_to": user.email_formatted,
                    "auto_delete": True,
                })
        except Exception:  # noqa: BLE001 — l'avis est un confort
            _logger.warning("Appariement approuvé : avis non remis à %s", user.login,
                            exc_info=True)
