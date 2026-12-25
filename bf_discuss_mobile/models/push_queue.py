"""File d'attente des poussées vers Mobile.

🔴 Première version : la poussée partait dans le ``postcommit`` de la requête,
donc AVANT la réponse HTTP. Un message écrit au client web attendait jusqu'à
8 s par téléphone de chaque destinataire si ntfy était lent, et tenait un
worker. Le relais de ``bf_email_management`` n'était jusque-là appelé que par
des tâches planifiées, jamais par une requête interactive.

Désormais :

- dans la transaction du message, on ne fait que CALCULER les téléphones
  visés, et on n'écrit une ligne que s'il y en a (personne sans téléphone :
  zéro écriture) ;
- la ligne naît dans la même transaction que le message : un message annulé
  n'a jamais eu de poussée ;
- la tâche planifiée est réveillée (``_trigger``) et envoie hors requête.

Seuls les téléphones qui ont remis leurs CLÉS sont visés : un téléphone sans
clé recevrait le nom de l'auteur et l'aperçu EN CLAIR à travers ntfy, puis
l'app le rejetterait (``discuss`` est un type chiffré), donc fuite ET rien
d'affiché.
"""

import json
import logging
import threading
import time
from datetime import timedelta

from odoo import api, fields, models

from odoo.addons.bf_email_management.models.push_transport import _truthy

_logger = logging.getLogger(__name__)

#: Première version de Mobile qui sait lire ``discuss`` et ``discuss_clear``.
VERSION_MOBILE_DISCUSS = (3, 11, 0)

#: Première version de Mobile qui sait ouvrir un CANAL. Une plus ancienne
#: recevrait l'avis d'un canal qu'elle ne montre pas dans sa liste.
VERSION_MOBILE_CANAUX = (3, 38, 0)


def version_requise(payload):
    """La version de Mobile qu'il faut pour cette poussée."""
    if (payload or {}).get("channel_type") == "channel":
        return VERSION_MOBILE_CANAUX
    return VERSION_MOBILE_DISCUSS

#: Une poussée de plus de dix minutes ne sert plus à rien : le message est lu
#: au prochain rafraîchissement.
PEREMPTION_MINUTES = 10

#: Petits lots bornés en temps : la tâche partage l'UNIQUE fil des tâches
#: planifiées (souvent `max_cron_threads = 1`), et ntfy peut tenir 8 s par
#: appareil : 200 lignes × 8 s dépassaient
#: `limit_time_real`, tout était annulé et la file ne se vidait jamais.
#: Interrupteur PROPRE aux discussions, allumé par défaut. Celui du courriel
#: (`bf_email.push_enabled`) coupe le bruit des courriels entrants chez un
#: locataire ; un message d'un collègue n'est pas ce bruit-là, et suivre cet
#: interrupteur rendait les discussions muettes sans que personne l'ait voulu.
PARAM_POUSSEE = "bf_discuss_mobile.push_enabled"

LOT = 20
BUDGET_SECONDES = 60


def version_tuple(texte):
    """« 3.11 » vaut (3, 11, 0) : un tuple court perdait contre (3, 11, 0)."""
    try:
        parties = [int(x) for x in (texte or "").split("-")[0].split(".")[:3]]
    except ValueError:
        return ()
    if not parties:
        return ()
    return tuple(parties + [0] * (3 - len(parties)))


class BfDiscussMobileSent(models.Model):
    """Les messages déjà mis en file : une seule poussée par message.

    🔴 Avec un module qui diffère les notifications (``mail_post_defer``),
    ``_notify_thread`` passe DEUX fois pour le même message :
    à l'envoi (il ne fait que programmer), puis quand la programmation tombe,
    30 s plus tard. Sans ce registre, le téléphone sonnait deux fois. Le bus de
    Discuss part au premier passage : la poussée aussi.

    L'insertion passe par ``ON CONFLICT DO NOTHING`` : deux passages concurrents
    ne peuvent pas gagner tous les deux.
    """

    _name = "bf.discuss.mobile.sent"
    _description = "Mobile push already queued for this message (discuss)"

    message_id = fields.Integer(required=True, index=True)

    _sql_constraints = [
        ("message_unique", "unique(message_id)", "Already queued for this message."),
    ]

    @api.model
    def _premiere_fois(self, message_id):
        """Vrai la PREMIÈRE fois qu'on le demande pour ce message, faux ensuite."""
        self.env.cr.execute(
            'INSERT INTO "%s" (message_id, create_uid, write_uid, create_date, write_date) '
            "VALUES (%%s, %%s, %%s, now() at time zone 'utc', now() at time zone 'utc') "
            "ON CONFLICT (message_id) DO NOTHING RETURNING id" % self._table,
            (message_id, self.env.uid, self.env.uid))
        return bool(self.env.cr.fetchone())

    @api.autovacuum
    def _gc_registre(self):
        limite = fields.Datetime.now() - timedelta(days=1)
        self.env.cr.execute(
            'DELETE FROM "%s" WHERE create_date < %%s' % self._table, (limite,))


class BfDiscussMobilePush(models.Model):
    _name = "bf.discuss.mobile.push"
    _description = "Mobile push queue (discuss)"
    _order = "id"

    user_id = fields.Many2one("res.users", required=True, ondelete="cascade", index=True)
    device_ids = fields.Char(required=True, help="Target device ids, JSON list.")
    payload = fields.Text(required=True)

    @api.model
    def _appareils(self, user, version_min=VERSION_MOBILE_DISCUSS):
        """Les téléphones de ``user`` qui savent lire ET déchiffrer ces types."""
        Device = self.env["bf.email.mobile.device"].sudo()
        if not user or not _truthy(
                self.env["ir.config_parameter"].sudo().get_param(PARAM_POUSSEE), defaut=True):
            return Device
        # La même recherche que `bf.email.unifiedpush._devices`, SANS son
        # interrupteur de courriel (voir PARAM_POUSSEE).
        return Device.search([
            ("user_id", "=", user.id),
            ("active", "=", True),
            ("push_endpoint", "!=", False),
        ]).filtered(
            lambda a: a.push_p256dh and a.push_auth
            and version_tuple(getattr(a, "app_version", "")) >= version_min)

    @api.model
    def _enfiler(self, plan):
        """Met le plan en file pour les seuls usagers qui ont un téléphone apte.

        Rend le nombre de lignes écrites.
        """
        vals = []
        for user_id, payload in plan:
            usager = self.env["res.users"].sudo().browse(user_id).exists()
            if not usager:
                continue
            appareils = self._appareils(usager, version_requise(payload))
            if not appareils:
                continue
            vals.append({
                "user_id": usager.id,
                "device_ids": json.dumps(appareils.ids),
                "payload": json.dumps(payload),
            })
        if not vals:
            return 0
        self.sudo().create(vals)
        self._reveiller()
        return len(vals)

    @api.model
    def _reveiller(self):
        cron = self.env.ref("bf_discuss_mobile.ir_cron_bf_discuss_mobile_push",
                            raise_if_not_found=False)
        if cron:
            cron.sudo()._trigger()

    @api.model
    def _cron_envoyer(self):
        push = self.env["bf.email.unifiedpush"].sudo()
        self._retirer_perimees()
        debut = time.monotonic()
        lignes = self.sudo().search([], limit=LOT)
        for ligne in lignes:
            if time.monotonic() - debut > BUDGET_SECONDES:
                break
            try:
                # 🔴 Revérifiés À L'ENVOI : entre la mise en file et maintenant,
                # un téléphone a pu se réinscrire SANS clés (app rétrogradée) ;
                # le filtre de la mise en file ne protège plus rien alors.
                prevus = set(json.loads(ligne.device_ids))
                payload = json.loads(ligne.payload)
                appareils = self._appareils(ligne.user_id, version_requise(payload)).filtered(
                    lambda a: a.id in prevus)
                if appareils:
                    push._envoyer_a(appareils, payload)
            except Exception:  # noqa: BLE001
                _logger.warning("Discussions mobiles : poussée %s en échec.", ligne.id, exc_info=True)
            # Retirée même en échec : une poussée ne se rejoue pas, le fil se
            # relira au prochain rafraîchissement. Validée ligne par ligne : un
            # arrêt en plein lot ne renvoie pas ce qui est déjà parti.
            ligne.unlink()
            # Pas de validation dans un essai (TransactionCase comme HttpCase).
            if not getattr(threading.current_thread(), "testing", False):
                self.env.cr.commit()
        if self.sudo().search_count([], limit=1):
            self._reveiller()

    @api.model
    def _retirer_perimees(self):
        limite = fields.Datetime.now() - timedelta(minutes=PEREMPTION_MINUTES)
        perimees = self.sudo().search([("create_date", "<", limite)])
        if perimees:
            _logger.info("Discussions mobiles : %d poussée(s) périmée(s) retirée(s).", len(perimees))
            perimees.unlink()

    @api.autovacuum
    def _gc_file(self):
        """Filet indépendant de la tâche : sur une copie neutralisée, ou si la
        tâche est désactivée, la file ne doit pas garder les aperçus (nom de
        l'auteur, début du message) indéfiniment."""
        self._retirer_perimees()
