# -*- coding: utf-8 -*-
"""Le portail des cartographies.

Le patron est celui des autres portails maison (`bf_meeting_portal`,
`bf_cx_portal`), et il n'y a aucune raison d'en inventer un autre : la liste
est en `auth='user'` et ne cherche que dans le périmètre du partenaire, le
détail est en `auth='public'` et passe par `_document_check_access`, qui
accepte le compte OU le jeton. Le jeton voyage depuis la liste, si bien
qu'un utilisateur portail n'a besoin d'aucun droit d'accès sur les modèles :
c'est le contrôleur qui est la porte, pas une règle d'enregistrement.

⚠️ Conséquence assumée, la même que pour les autres portails : qui
détient le lien détient l'accès. C'est ce qui permet d'envoyer une carte à
quelqu'un qui n'a pas de compte, et c'est aussi pourquoi une carte ne part
au portail que si `portail_publie` a été coché.
"""
import base64

from odoo import _, http
from odoo.exceptions import AccessError, MissingError
from odoo.http import content_disposition, request

from odoo.addons.bf_process.controllers.portail import CarteAtelier
from odoo.addons.portal.controllers.portal import CustomerPortal

from ..tools import trace_svg

GENRES = {
    "procedure": "Procédure",
    "fiche": "Fiche signalétique",
    "formation": "Formation",
    "video": "Vidéo",
    "gabarit": "Gabarit",
    "reference": "Référence",
}

ETATS = {"brouillon": "Projet, à valider", "valide": "Validée",
         "obsolete": "Obsolète"}

FICHIERS = {
    "pdf": ("exporter_pdf", "pdf", "application/pdf"),
    "bpmn": ("exporter_bpmn", "bpmn", "application/xml"),
    "drawio": ("exporter_mxgraph", "drawio", "application/xml"),
}


class PortailCartographie(CustomerPortal):

    # --------------------------------------------------------------- périmètre
    def _carto_domaine(self):
        """Les cartes du partenaire courant, et publiées.

        Lui-même ou sa société : une carte adressée à « Client inc. » reste
        visible de ses contacts, comme une politique l'est dans le portail
        des documents.
        """
        partenaire = request.env.user.partner_id
        pids = list({partenaire.id, partenaire.commercial_partner_id.id})
        return [("partner_id", "in", pids), ("portail_publie", "=", True)]

    def _prepare_home_portal_values(self, counters):
        valeurs = super()._prepare_home_portal_values(counters)
        if "carto_count" in counters:
            valeurs["carto_count"] = request.env["bf.process"].sudo().search_count(
                self._carto_domaine()
            ) if not request.env.user._is_public() else 0
        return valeurs

    # ------------------------------------------------------------------ accès
    def _carto_access(self, process_id, access_token):
        """La carte, si le compte ou le jeton le permet.

        La publication est vérifiée EN PLUS du jeton : un jeton existe dès
        qu'on a voulu un lien, et il ne doit pas suffire à sortir une carte
        que personne n'a décidé de publier. L'équipe, elle, peut toujours
        prévisualiser.
        """
        carte = self._document_check_access("bf.process", process_id, access_token)
        if not carte.portail_publie and not request.env.user.has_group(
                "bf_process.group_bf_process_user"):
            raise AccessError(_("Cette cartographie n'est pas publiée."))
        return carte

    @staticmethod
    def _q(jeton):
        return ("?access_token=%s" % jeton) if jeton else ""

    # ------------------------------------------------------------------ rendu
    def _carte_ctx(self, carte, jeton):
        return {
            "id": carte.id,
            "nom": carte.name,
            "version": carte.version,
            "etat": carte.state,
            "etat_libelle": ETATS.get(carte.state, carte.state),
            "pool": carte.pool_name,
            "niveaux": carte._portail_niveaux(),
            "jeton": jeton or "",
            "source": (carte.source or "").strip(),
        }

    def _niveau_ctx(self, carte, niveau, jeton):
        """Le tracé d'un niveau, plus les adresses de ce qui s'ouvre."""
        donnees = niveau.rendu()
        q = self._q(jeton)
        liens = {}
        for n in donnees["noeuds"]:
            if n["genre"] == "note":
                continue
            if n.get("enfant"):
                liens[n["id"]] = (
                    "/my/cartographies/%s/niveau/%s%s" % (carte.id, n["enfant"], q),
                    _("Ouvrir le sous-processus : %s") % (n["nom"] or ""))
            elif n.get("ressources") or n.get("traces"):
                liens[n["id"]] = (
                    "/my/cartographies/%s/etape/%s%s" % (carte.id, n["rid"], q),
                    _("Voir les documents et le pourquoi de : %s") % (n["nom"] or ""))
        return {
            "niveau_id": niveau.id,
            "titre": donnees["titre"],
            "largeur": donnees["largeur"],
            "hauteur": donnees["hauteur"],
            "elements": trace_svg.elements(donnees, liens),
        }

    def _etape_ctx(self, carte, noeud, jeton):
        q = self._q(jeton)
        ressources = noeud.resource_ids.sorted(
            key=lambda r: (not r.critique, r.sequence, r.id))
        return {
            "nom": noeud.name or noeud.code,
            "niveau": noeud.diagram_id.title or "",
            "niveau_id": noeud.diagram_id.id,
            "couloir": noeud.lane_id.name or "",
            "ressources": [{
                "id": r.id,
                "nom": r.name,
                "genre": GENRES.get(r.kind, r.kind),
                "critique": r.critique,
                "note": r.note or "",
                "url": "/my/cartographies/%s/etape/%s/ressource/%s%s" % (
                    carte.id, noeud.id, r.id, q),
            } for r in ressources],
            "pourquoi": noeud._portail_pourquoi(),
        }

    # ------------------------------------------------------------------ liste
    @http.route(["/my/cartographies"], type="http", auth="user", website=True)
    def portail_mes_cartographies(self, **kw):
        cartes = request.env["bf.process"].sudo().search(
            self._carto_domaine(), order="name")
        valeurs = self._prepare_portal_layout_values()
        valeurs.update({
            # le jeton est frappé ici : c'est la liste qui le distribue, et
            # c'est ce qui dispense l'utilisateur portail de tout droit
            # d'accès sur les modèles de cartographie
            "cartes": [{
                "id": c.id,
                "nom": c.name,
                "version": c.version,
                "etat_libelle": ETATS.get(c.state, c.state),
                "etat": c.state,
                "pool": c.pool_name,
                "niveaux": len(c.diagram_ids),
                "jeton": c._portal_ensure_token(),
            } for c in cartes],
            "page_name": "cartographies",
            "default_url": "/my/cartographies",
        })
        return request.render("bf_process_portal.portail_mes_cartographies",
                              valeurs)

    # ----------------------------------------------------------------- détail
    @http.route(["/my/cartographies/<int:process_id>"], type="http",
                auth="public", website=True, sitemap=False)
    def portail_carte(self, process_id, access_token=None, **kw):
        try:
            carte = self._carto_access(process_id, access_token)
        except (AccessError, MissingError):
            return request.redirect("/my")
        if not carte.diagram_ids:
            return request.redirect("/my/cartographies")
        return request.redirect("/my/cartographies/%s/niveau/%s%s" % (
            carte.id, carte.diagram_ids[0].id, self._q(access_token)))

    @http.route(["/my/cartographies/<int:process_id>/niveau/<int:diagram_id>"],
                type="http", auth="public", website=True, sitemap=False)
    def portail_niveau(self, process_id, diagram_id, access_token=None, **kw):
        try:
            carte = self._carto_access(process_id, access_token)
        except (AccessError, MissingError):
            return request.redirect("/my")
        niveau = request.env["bf.process.diagram"].sudo().browse(diagram_id).exists()
        # un identifiant de niveau qui n'appartient pas à la carte ne doit pas
        # servir de passe-partout vers la carte d'un autre client
        if not niveau or niveau.process_id != carte:
            return request.redirect("/my/cartographies/%s%s" % (
                carte.id, self._q(access_token)))
        valeurs = {
            "carte": self._carte_ctx(carte, access_token),
            "niveau": self._niveau_ctx(carte, niveau, access_token),
            "points": trace_svg.points,
            "page_name": "cartographie",
            "token_q": self._q(access_token),
        }
        return request.render("bf_process_portal.portail_niveau", valeurs)

    @http.route(["/my/cartographies/<int:process_id>/etape/<int:node_id>"],
                type="http", auth="public", website=True, sitemap=False)
    def portail_etape(self, process_id, node_id, access_token=None, **kw):
        try:
            carte = self._carto_access(process_id, access_token)
        except (AccessError, MissingError):
            return request.redirect("/my")
        noeud = request.env["bf.process.node"].sudo().browse(node_id).exists()
        if not noeud or noeud.process_id != carte:
            return request.redirect("/my/cartographies/%s%s" % (
                carte.id, self._q(access_token)))
        valeurs = {
            "carte": self._carte_ctx(carte, access_token),
            "etape": self._etape_ctx(carte, noeud, access_token),
            "page_name": "cartographie",
            "token_q": self._q(access_token),
        }
        return request.render("bf_process_portal.portail_etape", valeurs)

    # -------------------------------------------------------------- fichiers
    @http.route(["/my/cartographies/<int:process_id>/etape/<int:node_id>"
                 "/ressource/<int:res_id>"],
                type="http", auth="public", website=True, sitemap=False)
    def portail_ressource(self, process_id, node_id, res_id, access_token=None,
                          **kw):
        """Le fichier d'une ressource, ou son adresse.

        Le trio carte / étape / ressource est vérifié à chaque appel : sans
        ça, il suffirait de deviner un identifiant de pièce jointe pour se
        passer du jeton.
        """
        try:
            carte = self._carto_access(process_id, access_token)
        except (AccessError, MissingError):
            return request.redirect("/my")
        res = request.env["bf.process.node.resource"].sudo().browse(res_id).exists()
        if not res or res.node_id.id != node_id or res.process_id != carte:
            return request.not_found()
        if res.url:
            # ⚠️ `local=False` : sans lui, Odoo réécrit une adresse externe en
            # chemin relatif et la sert lui-même, en 404
            return request.redirect(res.url, local=False)
        # 🔴 Ce qui se sert, c'est ce que la route du code QR sert, et par la
        # même règle (`_piece_publique`, `_corps_a_rendre`, sur le modèle).
        # Jusqu'en 18.0.1.0.1, `res.attachment_id` partait tel quel en sudo :
        # une ressource héritée d'avant `bf_process` 18.0.5.0.5, dont la pièce
        # appartient à un autre dossier (la migration les a laissées en base),
        # servait au porteur du lien la pièce d'un autre client, là où la
        # route du code QR rendait 404. Et une procédure sans fichier
        # renvoyait vers la fiche d'étape elle-même : le bouton « Ouvrir »
        # tournait en rond.
        piece = res._piece_publique()
        if piece:
            donnees = piece.raw or b""
            return request.make_response(donnees, headers=[
                ("Content-Type", piece.mimetype or "application/octet-stream"),
                ("Content-Length", len(donnees)),
                ("Content-Disposition", content_disposition(piece.name)),
            ])
        document = res._corps_a_rendre()
        if document:
            return CarteAtelier._corps_en_pdf(self, document)
        return request.not_found()

    @http.route(["/my/cartographies/<int:process_id>/fichier/<string:genre>"],
                type="http", auth="public", website=True, sitemap=False)
    def portail_fichier(self, process_id, genre, access_token=None, **kw):
        try:
            carte = self._carto_access(process_id, access_token)
        except (AccessError, MissingError):
            return request.redirect("/my")
        if genre not in FICHIERS:
            return request.not_found()
        methode, extension, mimetype = FICHIERS[genre]
        contenu = getattr(carte, methode)()
        octets = base64.b64decode(contenu) if genre == "pdf" \
            else contenu.encode("utf-8")
        nom = "%s-v%s.%s" % ((carte.code or carte.name).strip(), carte.version,
                             extension)
        return request.make_response(octets, headers=[
            ("Content-Type", mimetype),
            ("Content-Disposition", content_disposition(nom)),
        ])
