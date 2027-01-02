"""Annuaire des collègues du softphone, avec leur présence.

Deux sources, parce qu'aucune ne suffit seule :

* le PBX (AMI) dit si le poste peut sonner MAINTENANT : un navigateur ou une
  app inscrits, un appel en cours, une sonnerie ;
* Odoo dit si la personne est devant son écran (``im_status``), et si une app
  mobile peut être réveillée par push quand rien n'est inscrit.

Le PBX est interrogé au plus une fois par ``PRESENCE_TTL`` secondes et par
travailleur : un panneau ouvert relit toutes les dix secondes, et dix
travailleurs ne doivent pas faire dix sessions AMI par relecture.
"""

import logging
import time

from odoo import api, models
from odoo.exceptions import AccessError, UserError

_logger = logging.getLogger(__name__)

PRESENCE_TTL = 5
_PRESENCE_CACHE = {"t": 0.0, "data": None}


class ResUsers(models.Model):
    _inherit = "res.users"

    @api.model
    def _softphone_presence(self):
        """Instantané du PBX, en cache court. ``None`` si le PBX ne répond pas."""
        now = time.monotonic()
        if _PRESENCE_CACHE["data"] is not None and now - _PRESENCE_CACHE["t"] < PRESENCE_TTL:
            return _PRESENCE_CACHE["data"]
        ami = self.env["bf.softphone.ami"].sudo()
        if not ami.is_configured():
            return None
        try:
            data = ami.presence_snapshot()
        except (UserError, OSError) as exc:
            _logger.info("bf_softphone: présence illisible au PBX (%s)", exc)
            return None
        _PRESENCE_CACHE.update(t=now, data=data)
        return data

    @api.model
    def softphone_colleagues(self):
        """Collègues joignables au poste, pour l'onglet « Collègues » du panneau.

        Rend ``{"pbx": bool, "colleagues": [{id, name, ext, im_status,
        presence}]}``. ``presence`` vaut :

        * ``busy`` — en communication ;
        * ``ringing`` — on le fait sonner ;
        * ``available`` — au moins un navigateur ou une app inscrits ;
        * ``mobile`` — rien d'inscrit, mais une app que le push réveille ;
        * ``offline`` — rien qui puisse sonner ;
        * ``unknown`` — le PBX ne répond pas (``pbx`` vaut alors False).

        Seuls les comptes internes actifs qui portent un poste, et qui partagent
        une société avec l'appelant. Le poste et le nom d'un collègue ne sont pas
        des secrets entre collègues ; rien d'autre ne sort (ni appareil, ni
        numéro personnel).
        """
        me = self.env.user
        if not me.has_group("bf_softphone.group_softphone_user"):
            raise AccessError(self.env._("Phone access not allowed."))
        Users = self.sudo().with_context(active_test=True)
        gens = Users.search([
            ("share", "=", False),
            ("sip_extension", "!=", False),
            ("id", "!=", me.id),
            ("company_ids", "in", me.company_ids.ids),
        ], order="name")
        presence = self._softphone_presence()
        mobiles = set()
        if gens and "sms.archive.mobile.device" in self.env:
            appareils = self.env["sms.archive.mobile.device"].sudo().search([
                ("user_id", "in", gens.ids), ("active", "=", True),
                ("push_endpoint", "!=", False),
            ])
            mobiles = set(appareils.mapped("user_id").ids)
        out = []
        for u in gens:
            ext = (u.sip_extension or "").strip()
            if not ext:
                continue
            if presence is None:
                etat = "unknown"
            else:
                p = presence.get(ext) or {}
                if p.get("state") in ("busy", "ringing"):
                    etat = p["state"]
                elif p.get("contacts"):
                    etat = "available"
                elif u.id in mobiles:
                    etat = "mobile"
                else:
                    etat = "offline"
            out.append({
                "id": u.id,
                "name": u.name,
                "ext": ext,
                "im_status": u.im_status or "offline",
                "presence": etat,
            })
        return {"pbx": presence is not None, "colleagues": out}
