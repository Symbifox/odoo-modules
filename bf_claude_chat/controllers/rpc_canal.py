"""Marque le canal API pour le verrou de Gen, et n'y laisse que la
lecture des modèles sensibles.

🔴 Odoo 18 RETIRE la requête HTTP de la pile pendant un appel XML-RPC ou
JSON-RPC (``dispatch_rpc`` : ``with borrow_request()``). Dans la méthode
appelée, ``odoo.http.request`` est donc vide, comme dans un cron : sans cette
marque, le verrou prenait un appel de Gen pour du code serveur et le laissait
tout lire (mesuré par les essais XML-RPC).

🔴 Une méthode publique qui
écrit en ``sudo`` passe à côté des règles d'accès, donc du verrou (le lien de
la gardienne publiait la carte d'urgence, ``action_effacer`` effaçait une
personne suivie). Avant de céder la main à Odoo, on refuse donc, sur un modèle
sensible, toute méthode qui n'est pas une lecture
(``gen_sensitive.garder_appel_externe``).

On hérite du contrôleur d'Odoo, comme le prévoit le routage des contrôleurs,
et on pose une marque de fil le temps de l'appel.
"""
import xmlrpc.client

from odoo.http import request, route
from odoo.addons.base.controllers.rpc import RPC

from ..models import gen_sensitive


class RpcCanalGen(RPC):

    def _xmlrpc(self, service):
        # Commun à /xmlrpc/<service> et /xmlrpc/2/<service>. Le corps est relu
        # par Odoo ensuite (werkzeug le garde en mémoire).
        if service == "object":
            params, methode = xmlrpc.client.loads(
                request.httprequest.get_data(), use_datetime=True)
            gen_sensitive.garder_appel_externe(service, methode, params)
        with gen_sensitive.appel_api():
            return super()._xmlrpc(service)

    @route()
    def jsonrpc(self, service, method, args):
        gen_sensitive.garder_appel_externe(service, method, args)
        with gen_sensitive.appel_api():
            return super().jsonrpc(service, method, args)
