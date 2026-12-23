"""Mobile device (native Android app) bound to the email module.

One row per app installation. Authentication is a bearer ``device_token``
issued exclusively through the web-login capture flow:

  1. The app opens ``/mobile/v1/auth/start`` in a browser tab. ``auth="user"``
     means Odoo shows /web/login when needed, so password, Authentik SSO and
     TOTP all apply untouched.
  2. That route shows a consent page; its « Allow » POST (``/auth/consent``,
     CSRF-protected) issues a short-lived, single-use ``pending_code`` and
     redirects to the app's deep link. The bearer token itself never travels
     in a URL.
  3. The app exchanges the code over HTTPS for ``device_token``.

There is deliberately NO password route on this API. ``bf_sms_archive`` still
carries one for API completeness and had to grow per-IP and per-login rate
limits plus a uniform failure response to stop it being a credential oracle
(security review of 2026-08-11, finding 4). Not shipping the route at all is
the same protection with nothing to get wrong.

``push_endpoint`` is a UnifiedPush (ntfy) endpoint — see push_transport.py.
No FCM field: the app carries no Google dependency.
"""
import base64
import hashlib
import logging
import secrets
from datetime import timedelta

from psycopg2 import OperationalError

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

_logger = logging.getLogger(__name__)

CODE_TTL_MINUTES = 3  # single-use exchange code lifetime
# A device that made no call for this long loses its token: a lost or replaced
# phone does not keep a door open forever. Audit 2026-09-08 (S-M2).
TOKEN_IDLE_DAYS = 90
# Durée de vie du ticket qui ouvre une session web depuis le jeton.
# Le poste le demande et le suit aussitôt : une minute couvre un serveur lent.
WEB_TICKET_SECONDS = 60

# Sends allowed per device per hour. A person answering mail on a phone does
# not approach this; a stolen token trying to use the tenant's SMTP as a relay
# does. The point is to bound the damage window, not to police normal use —
# and to keep the sending domain off blocklists while somebody notices.
SEND_PER_HOUR = 100

# Fraîcheur en deçà de laquelle « vu la dernière fois » n'est pas réécrit.
# Voir ``_touch_last_seen`` : un battement par minute suffit à une liste
# d'appareils, et c'est ce qui laisse deux appels simultanés du même
# téléphone sans rien à se disputer.
HEARTBEAT_SECONDS = 60


class BfEmailMobileDevice(models.Model):
    _name = "bf.email.mobile.device"
    _description = "Appareil mobile — courriel"
    _rec_name = "name"
    _order = "last_seen desc, id desc"

    user_id = fields.Many2one(
        "res.users", string="Utilisateur", required=True, ondelete="cascade",
        index=True,
    )
    name = fields.Char(string="Appareil", default="Appareil Android")
    # ⚠️ Since 11.23.0 the token is no longer kept in clear. ``device_token``
    # only carries it until the app has received it (``_seal`` clears it right
    # after the response); ``token_hash`` is what recognises the device. A
    # database dump no longer hands out a usable token. Audit 2026-09-08 (S-M2).
    device_token = fields.Char(
        string="Jeton d'appareil", index=True, copy=False,
        groups="bf_email_management.group_email_admin",
    )
    token_hash = fields.Char(
        string="Empreinte du jeton", index=True, copy=False,
        groups="bf_email_management.group_email_admin",
    )
    push_endpoint = fields.Char(
        string="Endpoint UnifiedPush",
        help="URL d'endpoint UnifiedPush (ntfy) vers laquelle pousser les "
             "notifications de cet appareil.",
    )
    # WebPush subscription keys (RFC 8291), base64url: the device's
    # uncompressed P-256 point (65 bytes) and its auth secret (16 bytes).
    # Present, pushes leave encrypted; absent (app ≤ 2.41.0), in the clear.
    # They belong to the ENDPOINT: ``write`` clears them as soon as the
    # endpoint changes without them. Audit 2026-09-08 (C-M3).
    push_p256dh = fields.Char(
        string="Clé publique WebPush", copy=False,
        groups="bf_email_management.group_email_admin",
    )
    push_auth = fields.Char(
        string="Secret WebPush", copy=False,
        groups="bf_email_management.group_email_admin",
    )
    platform = fields.Char(default="android")
    # Sliding window for the send quota (see _check_send_quota).
    send_window_start = fields.Datetime(string="Début de fenêtre d'envoi")
    send_count = fields.Integer(string="Envois dans la fenêtre", default=0)
    app_version = fields.Char(string="Version de l'app")
    active = fields.Boolean(default=True)
    last_seen = fields.Datetime(string="Vu la dernière fois")
    # Single-use code for the web-login → token exchange.
    pending_code = fields.Char(
        index=True, copy=False,
        groups="bf_email_management.group_email_admin",
    )
    pending_code_expiry = fields.Datetime()
    # The PKCE challenge, and the whole reason this mechanism exists: a custom
    # app scheme is NOT exclusive on Android. Another app may declare the same
    # ``…://auth`` link and receive the pairing code instead of ours. Without
    # PKCE it would trade that code for a bearer token, hence for the person's
    # mailbox. With it, an intercepted code is worth nothing: the exchange
    # demands a verifier only the app that started the pairing holds, and that
    # never left it.
    #
    # The redirect-scheme allowlist does not cover this: it closes the open
    # redirect on the SERVER, not the local interception of the code on the
    # device.
    pkce_challenge = fields.Char(
        string="Défi PKCE", copy=False,
        groups="bf_email_management.group_email_admin",
    )

    # Le ticket qui ouvre une session web depuis le jeton du poste
    # (la boîte Symbifox dans l'onglet de Thunderbird, sans se reconnecter).
    # Haché comme le jeton, à usage unique, mort en WEB_TICKET_SECONDS.
    web_ticket_hash = fields.Char(
        string="Empreinte du ticket web", copy=False, index=True,
        groups="bf_email_management.group_email_admin",
    )
    web_ticket_expiry = fields.Datetime(
        copy=False, groups="bf_email_management.group_email_admin",
    )
    web_session_count = fields.Integer(
        string="Sessions web ouvertes", default=0, copy=False, readonly=True,
        help="Combien de fois ce poste a ouvert Symbifox sans mot de passe, "
             "avec son jeton.",
    )
    web_session_last = fields.Datetime(
        string="Dernière session web", copy=False, readonly=True,
    )

    _sql_constraints = [
        ("device_token_uniq", "unique(device_token)",
         "Ce jeton d'appareil existe déjà."),
    ]

    # Fields no non-sudo write may set: otherwise anyone with write access
    # could mint a token, or move a device to another user. Audit 2026-09-08.
    # The WebPush keys too: planting your own on someone else's device would
    # encrypt their notifications for you alone to read.
    _PROTECTED_FIELDS = ("device_token", "token_hash", "pending_code",
                         "pending_code_expiry", "pkce_challenge", "user_id",
                         "push_p256dh", "push_auth",
                         "web_ticket_hash", "web_ticket_expiry",
                         "web_session_count", "web_session_last")
    _PUSH_KEY_FIELDS = ("push_p256dh", "push_auth")

    def write(self, vals):
        if not self.env.su and any(f in vals for f in self._PROTECTED_FIELDS):
            raise AccessError(
                _("Le jeton et l'usager d'un appareil ne se modifient pas à la main."))
        res = super().write(vals)
        # The keys go with the endpoint. Cleared (logout, dead or non-public
        # endpoint, « Mes appareils ») or replaced without them, the endpoint
        # takes them along: orphan keys would encrypt for a subscription that
        # no longer exists. Sudo, because the clearing often comes from a
        # gesture that has no right on the keys themselves.
        if "push_endpoint" in vals and not any(f in vals for f in self._PUSH_KEY_FIELDS):
            self.sudo().write({"push_p256dh": False, "push_auth": False})
        return res

    @staticmethod
    def _hash_token(raw):
        """SHA-256 (hex) of a bearer token. Unsalted: the token is 256 bits of
        randomness, a rainbow table has nothing to bite on."""
        return hashlib.sha256((raw or "").encode("utf-8")).hexdigest()

    @api.model
    def _issue(self, user_id, name=None, platform="android"):
        """Create a device row carrying a fresh bearer token.

        The clear token stays in ``device_token`` until ``_seal``: the
        controller hands it to the app, then seals."""
        raw = secrets.token_urlsafe(32)
        return self.sudo().create({
            "user_id": user_id,
            "name": (name or "Appareil Android")[:80],
            "device_token": raw,
            "token_hash": self._hash_token(raw),
            "platform": platform,
        })

    def _seal(self):
        """Clear the token in the clear: the app has it, the hash suffices."""
        self.sudo().write({"device_token": False})

    @api.model
    def _issue_pending(self, user_id, name=None, platform="android",
                       challenge=None):
        """Create a device row and return its single-use exchange code.

        Only the code is handed to the browser; the bearer token is revealed
        at exchange time, over HTTPS, in a response body.
        """
        device = self._issue(user_id, name=name, platform=platform)
        code = secrets.token_urlsafe(24)
        device.write({
            "pending_code": code,
            "pending_code_expiry":
                fields.Datetime.now() + timedelta(minutes=CODE_TTL_MINUTES),
            "pkce_challenge": challenge or False,
        })
        return code

    @api.model
    def _verifie_pkce(self, attendu, verificateur):
        """True when the verifier matches the stored challenge.

        The challenge is the SHA-256 of the verifier, base64url without
        padding. The standard's ``plain`` method is not accepted here: it would
        let a challenge equal to its verifier through, and protect nothing.
        """
        if not verificateur:
            return False
        condense = hashlib.sha256(verificateur.encode("utf-8")).digest()
        calcule = base64.urlsafe_b64encode(condense).decode().rstrip("=")
        # Constant time: a challenge compares like a secret.
        return secrets.compare_digest(calcule, (attendu or "").strip())

    @api.model
    def _exchange(self, code, verificateur=None):
        """Consume a live exchange code, returning its device (or empty).

        The code alone is NOT enough: the PKCE verifier decides. A custom app
        scheme not being exclusive on Android, it is the only thing telling the
        app that started the pairing from the one that intercepted its answer.
        """
        if not code:
            return self.browse()
        device = self.sudo().search([("pending_code", "=", code)], limit=1)
        if not device:
            return self.browse()
        # The pending row is DROPPED, not left in place, on both refusals: its
        # bearer token was never revealed — only the exchange hands it out —
        # and a code replayed until the right app shows up would give the one
        # that intercepted it a second chance.
        if not device.pending_code_expiry \
                or device.pending_code_expiry < fields.Datetime.now():
            device.unlink()
            return self.browse()
        if not self._verifie_pkce(device.pkce_challenge, verificateur):
            _logger.warning(
                "Mobile mail API: exchange refused, PKCE verifier missing or "
                "wrong")
            device.unlink()
            return self.browse()
        device.write({
            "pending_code": False,
            "pending_code_expiry": False,
            "pkce_challenge": False,
        })
        return device

    @api.model
    def _resolve(self, token):
        """Return the active device carrying this bearer token (or empty).

        The device's *user* must still be active too. Tokens never expire, so
        without this an employee who leaves keeps a working mailbox on their
        phone: archiving the account in Odoo revokes the web session but says
        nothing about a bearer token issued months earlier. Deactivating the
        user is the one gesture everybody actually performs on departure, so it
        has to be the gesture that closes this door as well.
        """
        if not token:
            return self.browse()
        Device = self.sudo()
        # Recognised by its HASH. A row from before 11.23.0 still carries the
        # clear token and no hash: accept it once, hash it, clear the token —
        # the phone never has to pair again.
        device = Device.search(
            [("token_hash", "=", self._hash_token(token)), ("active", "=", True)],
            limit=1)
        if not device:
            legacy = Device.search(
                [("device_token", "=", token), ("token_hash", "=", False),
                 ("active", "=", True)], limit=1)
            if legacy:
                legacy.write({"token_hash": self._hash_token(token),
                              "device_token": False})
                device = legacy
        if not device:
            return self.browse()
        if not device.user_id.active or device.user_id.share:
            _logger.info(
                "bf.email mobile: jeton refusé — l'utilisateur %s n'est plus "
                "un interne actif.", device.user_id.login,
            )
            return self.browse()
        # And it expires: TOKEN_IDLE_DAYS without a single call, the device is
        # deactivated (still listed, revoked, in « Mes appareils »).
        vu = device.last_seen or device.create_date
        if vu and vu < fields.Datetime.now() - timedelta(days=TOKEN_IDLE_DAYS):
            _logger.info("bf.email mobile: jeton expiré après %s jours sans appel "
                         "(appareil %s), révoqué.", TOKEN_IDLE_DAYS, device.id)
            device.write({"active": False})
            return self.browse()
        return device

    # ------------------------------------------------------------------
    # Session web depuis le jeton
    # ------------------------------------------------------------------
    @api.model
    def _web_session_enabled(self):
        """Réglage d'INSTANCE, éteint par défaut : ouvrir une session Odoo
        complète avec le jeton d'un poste fait de ce jeton une clé de tout
        Odoo, sans second facteur. L'organisation le décide, pas le poste."""
        valeur = self.env["ir.config_parameter"].sudo().get_param(
            "bf_email.extension_web_session", "0")
        return str(valeur).strip().lower() in ("1", "true", "yes")

    def _issue_web_ticket(self):
        """Un ticket neuf pour ce poste ; il remplace le précédent.

        Rend le ticket en clair, qui ne passe qu'une fois dans une réponse :
        seule son empreinte reste en base, comme pour le jeton."""
        self.ensure_one()
        brut = secrets.token_urlsafe(32)
        self.sudo().write({
            "web_ticket_hash": self._hash_token(brut),
            "web_ticket_expiry": fields.Datetime.now()
                + timedelta(seconds=WEB_TICKET_SECONDS),
        })
        return brut

    @api.model
    def _redeem_web_ticket(self, ticket):
        """Le poste dont c'est le ticket, s'il est encore valable ; le ticket
        est brûlé dans tous les cas où il a été reconnu.

        Brûlé AVANT les contrôles qui suivent : un ticket refusé parce que
        l'usager a été archivé ne doit pas resservir s'il est réactivé dans
        la minute. Et les mêmes contrôles que ``_resolve`` : un poste révoqué,
        un usager inactif ou devenu portail n'ouvrent rien."""
        if not ticket or len(ticket) > 128:
            return self.browse()
        # 🔴 Brûlé en UNE instruction SQL, avant tout geste sur la session.
        # Par l'ORM, l'effacement restait en
        # cache jusqu'au vidage de fin de requête, APRÈS l'écriture de la
        # session sur disque : deux POST simultanés du même ticket ouvraient
        # chacun une session, le rejeu du second (40001) arrivant trop tard.
        # Ici le second attend le verrou de ligne du premier, puis échoue en
        # sérialisation AVANT d'avoir touché sa session, et son rejeu ne
        # trouve plus rien.
        # ⚠️ `RETURNING` rend la ligne APRÈS la mise à jour, donc une échéance
        # déjà effacée : l'ancienne valeur se lit dans la sous-requête, qui
        # prend le verrou de ligne (sans elle, tout ticket était refusé comme
        # périmé).
        self.env.cr.execute(
            """UPDATE bf_email_mobile_device d
                  SET web_ticket_hash = NULL, web_ticket_expiry = NULL
                 FROM (SELECT id, web_ticket_expiry
                         FROM bf_email_mobile_device
                        WHERE web_ticket_hash = %s
                          FOR UPDATE) avant
                WHERE d.id = avant.id
            RETURNING d.id, avant.web_ticket_expiry""",
            [self._hash_token(ticket)])
        ligne = self.env.cr.fetchone()
        if not ligne:
            return self.browse()
        device = self.sudo().browse(ligne[0])
        device.invalidate_recordset(["web_ticket_hash", "web_ticket_expiry"])
        vivant = bool(ligne[1]) and ligne[1] >= fields.Datetime.now()
        if not vivant or not device.active:
            return self.browse()
        if not device.user_id.active or device.user_id.share:
            return self.browse()
        vu = device.last_seen or device.create_date
        if vu and vu < fields.Datetime.now() - timedelta(days=TOKEN_IDLE_DAYS):
            return self.browse()
        return device

    @api.model
    def _web_session_device_alive(self, device_id):
        """Le poste qui a ouvert une session web l'est-il encore ? Lu en SQL :
        appelé à CHAQUE requête d'une telle session, il doit coûter une ligne.

        Les mêmes conditions que ``_resolve`` : poste actif, usager interne
        actif, et un appel dans les TOKEN_IDLE_DAYS derniers jours."""
        self.env.cr.execute(
            """SELECT d.active AND u.active AND NOT COALESCE(u.share, FALSE)
                      AND COALESCE(d.last_seen, d.create_date)
                          >= (now() at time zone 'UTC') - make_interval(days => %s)
                 FROM bf_email_mobile_device d
                 JOIN res_users u ON u.id = d.user_id
                WHERE d.id = %s""",
            [TOKEN_IDLE_DAYS, int(device_id)])
        ligne = self.env.cr.fetchone()
        return bool(ligne and ligne[0])

    def _note_web_session(self):
        self.ensure_one()
        self.sudo().write({
            "web_session_count": self.web_session_count + 1,
            "web_session_last": fields.Datetime.now(),
        })

    def _touch_last_seen(self):
        """Note que l'appareil vient de parler — hors de la transaction de la requête.

        🔴 Écrire ``last_seen`` par l'ORM à chaque appel authentifié posait un
        UPDATE de la ligne d'appareil dans la transaction de CHAQUE requête.
        Deux appels simultanés du même téléphone — un archivage et la relecture
        de la liste, deux archivages rapprochés, la liste et ses compteurs —
        écrivaient donc la même ligne en même temps, et sous REPEATABLE READ
        le second échoue : « could not serialize access due to concurrent
        update ». L'erreur sortait au ``flush`` des compteurs, c'est-à-dire
        APRÈS que ``action_archive`` eut déplacé le message côté IMAP ; la
        transaction Odoo était annulée, pas le déplacement. Le téléphone
        recevait un 500, remettait la ligne en boîte, et le miroir IMAP la
        marquait traitée cinq minutes plus tard. Tâche BF : « some
        come back for a time ».

        Deux règles règlent le conflit :

        - **Un battement par minute**, pas par requête. Une liste d'appareils
          n'a pas besoin de la seconde près.
        - **Dans son propre curseur, validé sur-le-champ.** Deux battements
          qui se croisent se règlent ici, en silence : celui de l'autre appel
          vaut le nôtre.

        🔴 **Et seulement APRÈS la route, une fois ses écritures vidées**
        (``_authed``). La transaction de la requête RÉÉCRIT la ligne
        d'appareil sur quatre chemins : le quota d'envoi
        (``_check_send_quota``), ``/logout``, ``/register_push``, et
        ``_resolve`` lui-même, qui scelle un jeton hérité (``token_hash``
        posé, ``device_token`` vidé). Un battement validé AVANT eux
        modifiait la ligne sous leur instantané,
        et leur écriture tombait en 40001 au vidage : rejeu de toute la
        requête, sur chaque premier envoi après une minute de silence (mesuré
        à l'essai, trois sur trois). Après le vidage, une route qui a
        écrit la ligne la tient verrouillée ; ``SKIP LOCKED`` fait alors
        passer le battement, qui reviendra au prochain appel.

        Retourne True si le battement a été écrit.
        """
        self.ensure_one()
        now = fields.Datetime.now()
        seen = self.sudo().last_seen
        if seen and (now - seen) < timedelta(seconds=HEARTBEAT_SECONDS):
            return False
        stale_before = now - timedelta(seconds=HEARTBEAT_SECONDS)
        try:
            with self.env.registry.cursor() as cr:
                # SKIP LOCKED : un battement déjà en cours dans un autre
                # appel n'est ni attendu ni disputé, on passe. Le curseur est
                # neuf, donc son instantané date de cette ligne : un battement
                # déjà validé se lit dans ``last_seen`` et le seuil le filtre.
                cr.execute(
                    "UPDATE bf_email_mobile_device SET last_seen = %s "
                    "WHERE id = (SELECT id FROM bf_email_mobile_device "
                    "            WHERE id = %s "
                    "              AND (last_seen IS NULL OR last_seen < %s) "
                    "            FOR UPDATE SKIP LOCKED)",
                    (now, self.id, stale_before),
                    log_exceptions=False,
                )
                written = cr.rowcount == 1
        except OperationalError:
            # Il reste la fenêtre entre l'instantané et le verrou : l'autre
            # battement vaut le nôtre, on se tait.
            return False
        # Le cache de la requête garde l'ancienne valeur ; personne ne la
        # relit dans la même requête, mais autant ne pas mentir.
        self.invalidate_recordset(["last_seen"])
        return written

    def _check_send_quota(self, limit=SEND_PER_HOUR):
        """Consume one send from this device's hourly allowance.

        A bearer token lives on a phone and never expires. Whoever holds it can
        send mail as its owner, from the tenant's own domain — the classic way
        a legitimate sending reputation gets destroyed by someone else. This
        does not prevent that; it bounds how much can go out before anyone
        notices, which is the realistic goal.

        Only enforced when a device is in play: the desktop and the ORM path
        never pass one, and neither is reachable from a stolen phone.
        """
        self.ensure_one()
        device = self.sudo()
        now = fields.Datetime.now()
        if not device.send_window_start or \
                (now - device.send_window_start) > timedelta(hours=1):
            device.write({"send_window_start": now, "send_count": 1})
        elif device.send_count >= limit:
            _logger.warning(
                "bf.email mobile: plafond d'envoi atteint (appareil %s, "
                "usager %s, %d/h).", device.id, device.user_id.login, limit)
            raise UserError(_(
                "Plafond d'envoi atteint pour cet appareil (%d par heure). "
                "Réessayez plus tard, ou envoyez depuis Odoo.") % limit)
        else:
            device.send_count += 1
        # Vidé sur-le-champ : un conflit d'écriture sur la ligne
        # d'appareil doit sortir ICI, avant que l'envoi soit composé, et non
        # au vidage de fin de requête, après tout le travail de l'envoi.
        device.flush_recordset(["send_window_start", "send_count"])

    @api.model
    def _gc_pending(self):
        """Drop devices whose exchange code expired unclaimed.

        An abandoned /auth/start (user closed the tab) leaves a row holding a
        live bearer token nobody will ever collect. Called from the sync cron
        rather than its own scheduled action.
        """
        stale = self.sudo().search([
            ("pending_code", "!=", False),
            ("pending_code_expiry", "<", fields.Datetime.now()),
        ])
        if stale:
            stale.unlink()
        return len(stale)
