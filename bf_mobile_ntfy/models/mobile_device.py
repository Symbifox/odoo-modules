# -*- coding: utf-8 -*-
"""Un compte ntfy par appareil apparié.

Quand le téléphone n'a aucun distributeur UnifiedPush (l'appli ntfy), Symbifox
Mobile tient elle-même sa connexion à ntfy. Elle y lit SON sujet avec SON
compte, en lecture seule. Ce compte est créé par l'intermédiaire de comptes
(``push-ntfy-provisioner``), qui seul détient l'admin de ntfy ; Odoo n'a
qu'une clé de locataire.

Le mot de passe n'est jamais gardé ici : il part une fois vers l'appli, dans
la réponse de ``ntfy_account``. Un appareil qui le perd en redemande un, et
l'ancien compte est retiré.
"""
import logging
from datetime import timedelta

import requests

from odoo import api, fields, models
from odoo.exceptions import AccessError

_logger = logging.getLogger(__name__)

URL_PARAM = "bf_mobile_ntfy.provisioner_url"
KEY_PARAM = "bf_mobile_ntfy.provisioner_key"
TIMEOUT = 10
# Un appareil ne redemande pas un compte plus d'une fois par tranche : la
# cadence de l'intermédiaire vaut pour tout le locataire, et une appli qui
# boucle priverait les autres téléphones de leur inscription.
REDEMANDE_MIN = timedelta(seconds=30)
NTFY_FIELDS = ("ntfy_username", "ntfy_topic", "ntfy_provisioned_at")


class ProvisionerError(Exception):
    """L'intermédiaire n'a pas répondu, ou a refusé."""


def _appel(method, url, key, payload=None):
    """Un appel à l'intermédiaire. Seule porte de sortie du module : les essais
    la remplacent, et rien d'autre ne parle au réseau."""
    resp = requests.request(
        method, url, json=payload if payload is not None else {},
        headers={"Authorization": f"Bearer {key}"}, timeout=TIMEOUT,
        allow_redirects=False)
    try:
        data = resp.json()
    except ValueError:
        data = {}
    return resp.status_code, data


class SmsMobileDevice(models.Model):
    _inherit = "sms.archive.mobile.device"

    ntfy_username = fields.Char(
        string="ntfy account", copy=False, readonly=True,
        groups="bf_sms_archive.group_sms_manager")
    ntfy_topic = fields.Char(
        string="ntfy topic", copy=False, readonly=True,
        groups="bf_sms_archive.group_sms_manager")
    ntfy_provisioned_at = fields.Datetime(
        copy=False, readonly=True, groups="bf_sms_archive.group_sms_manager")

    # ── Garde ────────────────────────────────────────────────────────────

    def write(self, vals):
        # Même règle que les champs protégés de bf_sms_archive : seul le code
        # (en sudo) pose un compte. Un gestionnaire qui collerait l'usager ntfy
        # d'un autre appareil ferait retirer le compte de ce dernier.
        if not self.env.su and any(f in vals for f in NTFY_FIELDS):
            raise AccessError(self.env._(
                "A device's ntfy account cannot be changed by hand."))
        partants = []
        if "active" in vals and not vals["active"]:
            partants = [d.ntfy_username for d in self.sudo() if d.ntfy_username]
        # 🔴 Le geste demandé garde les droits de qui le fait : en sudo, un
        # usager SMS désactiverait l'appareil d'un autre malgré les règles.
        res = super().write(vals)
        if partants:
            # Seul l'effacement du compte, qui suit un geste permis, passe en sudo.
            super(SmsMobileDevice, self.sudo()).write({f: False for f in NTFY_FIELDS})
            self._bf_ntfy_release_after_commit(partants)
        return res

    def unlink(self):
        partants = [d.ntfy_username for d in self.sudo() if d.ntfy_username]
        res = super().unlink()
        self._bf_ntfy_release_after_commit(partants)
        return res

    def _bf_ntfy_release(self):
        """Efface le compte de ces appareils ici et le retire là-bas après la
        validation. L'appareil, lui, ne bouge pas (son jeton reste refusé
        tant que l'usager est archivé)."""
        devs = self.sudo().with_context(active_test=False).filtered("ntfy_username")
        partants = devs.mapped("ntfy_username")
        if partants:
            super(SmsMobileDevice, devs).write({f: False for f in NTFY_FIELDS})
            self._bf_ntfy_release_after_commit(partants)

    # ── Intermédiaire ────────────────────────────────────────────────────

    @api.model
    def _bf_ntfy_conf(self):
        icp = self.env["ir.config_parameter"].sudo()
        url = (icp.get_param(URL_PARAM) or "").strip().rstrip("/")
        key = (icp.get_param(KEY_PARAM) or "").strip()
        return (url, key) if url and key else (None, None)

    def _bf_ntfy_provision(self):
        """Crée le compte ntfy de cet appareil et le rend, mot de passe compris.

        Rend None si l'intermédiaire n'est pas configuré ; lève
        ProvisionerError s'il refuse ou ne répond pas. L'ancien compte de
        l'appareil, s'il y en a un, est retiré après la validation.
        """
        self.ensure_one()
        url, key = self._bf_ntfy_conf()
        if not url:
            return None
        dev = self.sudo()
        try:
            code, data = _appel("POST", f"{url}/v1/devices", key)
        except requests.RequestException as e:
            raise ProvisionerError(f"injoignable : {e.__class__.__name__}") from None
        if code != 201 or not all(data.get(k) for k in
                                  ("username", "password", "topic", "endpoint", "server")):
            raise ProvisionerError(f"refus {code} : {data.get('error', '?')}")
        ancien = dev.ntfy_username
        dev.write({
            "ntfy_username": data["username"],
            "ntfy_topic": data["topic"],
            "ntfy_provisioned_at": fields.Datetime.now(),
        })
        if ancien and ancien != data["username"]:
            self._bf_ntfy_release_after_commit([ancien])
        # 🔴 Si la transaction échoue après ce point, le compte neuf existe chez
        # l'intermédiaire sans appareil ici : la réconciliation quotidienne le
        # retire (il n'est dans aucun « keep »).
        return {k: data[k] for k in ("server", "topic", "username", "password", "endpoint")}

    def _bf_ntfy_trop_tot(self):
        self.ensure_one()
        quand = self.sudo().ntfy_provisioned_at
        return bool(quand) and fields.Datetime.now() - quand < REDEMANDE_MIN

    def _bf_ntfy_release_after_commit(self, usernames):
        """Retire ces comptes chez l'intermédiaire, une fois la transaction
        validée : une déconnexion annulée ne doit pas couper les avis."""
        usernames = [u for u in usernames if u]
        if not usernames:
            return
        url, key = self._bf_ntfy_conf()
        if not url:
            return

        def retirer():
            for username in usernames:
                try:
                    code, data = _appel("DELETE", f"{url}/v1/devices/{username}", key)
                    if code != 200:
                        _logger.warning("ntfy : retrait de %s refusé (%s, %s)",
                                        username, code, data.get("error"))
                except requests.RequestException as e:
                    # La réconciliation quotidienne le reprendra.
                    _logger.warning("ntfy : retrait de %s raté (%s)",
                                    username, e.__class__.__name__)

        self.env.cr.postcommit.add(retirer)

    @api.model
    def _bf_ntfy_cron_reconcile(self):
        """Retire chez l'intermédiaire les comptes qu'aucun appareil ne porte.

        ⚠️ Une liste vide n'est jamais envoyée : l'intermédiaire la refuserait,
        et c'est voulu. Sans aucun compte ici, les éventuels restes là-bas
        lisent des sujets où personne n'écrit plus.
        """
        url, key = self._bf_ntfy_conf()
        if not url:
            return
        portes = self.sudo().with_context(active_test=False).search(
            [("ntfy_username", "!=", False)])
        # 🔴 Seul un appareil actif d'un usager interne actif garde son compte :
        # l'employé archivé n'a plus de jeton valide, mais son appareil, lui,
        # reste actif et son compte ntfy vivrait indéfiniment.
        vivants = portes.filtered(
            lambda d: d.active and d.user_id.active and not d.user_id.share)
        (portes - vivants)._bf_ntfy_release()
        keep = vivants.mapped("ntfy_username")
        if not keep:
            _logger.info("ntfy : aucun compte d'appareil, réconciliation sautée")
            return
        try:
            code, data = _appel("POST", f"{url}/v1/devices/reconcile", key, {"keep": keep})
        except requests.RequestException as e:
            _logger.warning("ntfy : réconciliation ratée (%s)", e.__class__.__name__)
            return
        if code != 200:
            _logger.warning("ntfy : réconciliation refusée (%s, %s)", code, data.get("error"))
            return
        if data.get("removed"):
            _logger.info("ntfy : %d compte(s) orphelin(s) retiré(s)", len(data["removed"]))
