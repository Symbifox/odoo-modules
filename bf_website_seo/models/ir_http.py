# -*- coding: utf-8 -*-
"""La langue d'un visiteur anonyme : l'URL ou son choix, sinon celle du site.

Odoo résout la langue d'une requête de site dans cet ordre
(`http_routing/models/ir_http.py::_match`) : préfixe de l'URL, témoin
`frontend_lang`, langue du CONTEXTE, langue par défaut du site. Pour un
visiteur sans compte, la langue du contexte est celle que la session a reçue à
sa toute première requête : `Request.default_lang()`, c'est-à-dire l'en-tête
`Accept-Language` du navigateur, ou `en_US` quand il n'y en a pas
(`odoo/http.py`). Comme elle n'est pas la langue par défaut, Odoo redirige
alors vers `/en/…` et pose un témoin `en_CA` : un francophone dont le
navigateur est réglé en anglais, ou un navigateur qui ne dit rien, lit tout le
site en anglais, et la suite de sa visite aussi.

🔴 Vécu le 2026-11-29 : une réservation de démo faite entièrement sur `/en/`
par un prospect montréalais, après un `GET /appointment` nu renvoyé en 303 vers
`/en/appointment`. Son contact est né en `en_CA`.

La règle retenue : en cas de doute ou d'absence d'information, le site
s'affiche en français, c'est-à-dire dans la langue par défaut du site. Seuls
décident donc le préfixe de l'URL (un lien anglais suivi) et le témoin
`frontend_lang` (le sélecteur de langue, ou une page anglaise déjà visitée).
Le navigateur ne décide plus.

Pourquoi retirer `lang` du contexte plutôt que d'y mettre la langue du site :
`_match` la lit en troisième, derrière l'URL et le témoin. Absente, elle laisse
passer la quatrième, que `website` calcule lui-même (`default_lang_id` du site
servi). Rien à recalculer ici, donc rien qui puisse diverger d'Odoo.

Ce qui ne bouge pas :

* une personne connectée garde la langue de sa fiche d'usager : c'est un choix
  enregistré, pas un indice du navigateur ;
* un robot reçoit déjà la langue par défaut (`is_a_bot`) ;
* les routes hors site (`/web`, `/json`, …) gardent leur contexte : `_match`
  rend la main sans résoudre de langue pour elles, et l'environnement est remis
  tel quel au retour ;
* les pages sans sélecteur de langue ni adresse `/en/` (transfert sécurisé,
  demande de documents) lisent toujours le navigateur, dans leur propre
  contrôleur : décision de conception, un destinataire anglophone n'y
  aurait aucun moyen d'en sortir.
"""

from odoo import models
from odoo.http import request


class IrHttp(models.AbstractModel):
    _inherit = "ir.http"

    @classmethod
    def _match(cls, path):
        # Déjà résolue (réécriture d'URL après le retrait du préfixe), ou
        # personne connectée : Odoo décide comme avant.
        if hasattr(request, "is_frontend") or request.session.uid:
            return super()._match(path)
        env = request.env
        if "lang" not in env.context:
            return super()._match(path)
        request.env = env(context={k: v for k, v in env.context.items() if k != "lang"})
        try:
            return super()._match(path)
        finally:
            # Pour une page du site, `_frontend_pre_dispatch` reposera la langue
            # résolue ; pour une route hors site, le contexte reste intact.
            request.env = env
