# -*- coding: utf-8 -*-
"""Ce qu'une catégorie de livraison fait de l'exposition à notre pile."""
from collections import OrderedDict

from odoo import _, api, fields, models

from .exposition import RANG, version_tuple
from .flux_retenue import ETATS_EN_SERVICE

COULEURS = {
    "touche": ("#B91C1C", "#FFFFFF"),
    "possible": ("#F59E0B", "#2D3031"),
    "corrige": ("#D1FAE5", "#065F46"),
    "retire": ("#EEEEEE", "#555555"),
}
# Les lignes et les colonnes de la matrice, de la plus grave à la moins grave.
LIGNES = [("alerte", "Alerte"), ("a_lire", "Importante"), ("aucune", "À suivre")]
COLONNES = [("touche", "Touché"), ("possible", "Possible"), ("autre", "Hors pile ou corrigé")]


def lignes_et_colonnes(env):
    """Les libellés de la matrice dans la langue du destinataire (le rendu se
    fait sous son `lang`) : écrits en dur, une Threat Matrix partait à moitié
    française à un destinataire anglais."""
    lignes = {"alerte": env._("Alerte"), "a_lire": env._("Importante"), "aucune": env._("À suivre")}
    colonnes = {"touche": env._("Touché"), "possible": env._("Possible"), "autre": env._("Hors pile ou corrigé")}
    return [(k, lignes[k]) for k, _l in LIGNES], [(k, colonnes[k]) for k, _c in COLONNES]


def libelle(env, niveau):
    """Le niveau d'exposition dans la langue courante, comme sa sélection."""
    return dict(env["bf.flux.retenue"]._fields["exposition"]._description_selection(env)).get(niveau, "")
CELLULE = {
    ("alerte", "touche"): "#B91C1C", ("alerte", "possible"): "#EF4444", ("alerte", "autre"): "#FCA5A5",
    ("a_lire", "touche"): "#EF4444", ("a_lire", "possible"): "#F59E0B", ("a_lire", "autre"): "#FDE68A",
    ("aucune", "touche"): "#F59E0B", ("aucune", "possible"): "#FDE68A", ("aucune", "autre"): "#F3F4F6",
}
BLOCS_PILE = ("matrice", "pile", "retards")


class FluxCategorie(models.Model):
    _inherit = "bf.flux.categorie"

    exposition_min = fields.Selection(
        [("possible", "Touché ou possible"), ("touche", "Touché seulement")],
        string="Exposition minimale",
        help="Vide : pas de filtre. Sinon, seuls les éléments qui nomment un "
             "logiciel en service chez nous sont livrés.")
    tri = fields.Selection(
        selection_add=[("matrice", "Exposition, puis urgence")],
        ondelete={"matrice": "set default"})
    regroupement = fields.Selection(
        selection_add=[("client", "Par client exposé")],
        ondelete={"client": "set default"})

    def _flux_utilise_la_pile(self):
        self.ensure_one()
        return bool(self.exposition_min or self.tri == "matrice" or self.regroupement == "client"
                    or set(self.bloc_ids.mapped("bloc")) & set(BLOCS_PILE))

    # ------------------------------------------------------------------ tri

    def _flux_filtrer(self, retenues):
        if retenues and self._flux_utilise_la_pile():
            # La pile change : l'exposition se relit à l'envoi, pas à la retenue.
            retenues._flux_evaluer_exposition()
        retenues = super()._flux_filtrer(retenues)
        if self.exposition_min:
            permis = ("touche",) if self.exposition_min == "touche" else ("touche", "possible")
            retenues = retenues.filtered(lambda r: r.exposition in permis)
        if self.regroupement == "client":
            # La vue par client ne livre que ce qui nomme un client.
            retenues = retenues.filtered(lambda r: r.exposition_partner_ids or r.sujet_ids.partner_id)
        return retenues

    def _flux_cle_tri(self):
        if self.tri != "matrice":
            return super()._flux_cle_tri()
        niveaux = {"alerte": 2, "a_lire": 1, "aucune": 0}
        return lambda r: (-RANG.get(r.exposition or "hors_pile", 9), niveaux[r._flux_niveau()],
                          r.note or 0, r.date_publication or r.create_date, r.id)

    def _flux_groupes(self, retenues, base):
        if self.regroupement != "client":
            return super()._flux_groupes(retenues, base)
        groupes = OrderedDict()
        sans = retenues.browse()
        for ret in retenues:
            clients = ret.exposition_partner_ids | ret.sujet_ids.partner_id
            if not clients:
                sans |= ret
            for client in clients:
                groupes.setdefault(client, retenues.browse())
                groupes[client] |= ret
        sortie = [(("client", c.id), c.display_name, f"{base}/odoo/res.partner/{c.id}", lot)
                  for c, lot in sorted(groupes.items(), key=lambda kv: kv[0].display_name or "")]
        if sans:
            sortie.append((("client", 0), _("Sans client nommé"), False, sans))
        return sortie

    def _flux_sujet(self, valeurs):
        """L'objet dit ce qui compte avant qu'on ouvre : « 1 touché, 5 possibles »."""
        sujet = super()._flux_sujet(valeurs)
        if self.code == "resume_simple" or not self._flux_utilise_la_pile():
            return sujet
        retenues = valeurs["retenues"].sudo()
        touches = len(retenues.filtered(lambda r: r.exposition == "touche"))
        possibles = len(retenues.filtered(lambda r: r.exposition == "possible"))
        morceaux = []
        if touches:
            morceaux.append(_("%s touché", touches) if touches == 1 else _("%s touchés", touches))
        if possibles:
            morceaux.append(_("%s possible", possibles) if possibles == 1 else _("%s possibles", possibles))
        etat = ", ".join(morceaux) or _("rien ne nous touche")
        if valeurs["total"] == 1:
            return _("%(cat)s : %(etat)s (1 élément)", cat=self.name, etat=etat)
        return _("%(cat)s : %(etat)s (%(n)s éléments)", cat=self.name, etat=etat, n=valeurs["total"])

    def _flux_fusionner_cve(self, retenues):
        # La vue par client perdrait les clients d'un élément fondu : pas de fusion.
        if self.regroupement == "client":
            return retenues, {}
        return super()._flux_fusionner_cve(retenues)

    def _flux_dedoublonner(self):
        # Par client, chaque client garde sa carte : un élément y figure sous
        # chacun des clients que nomment les sujets de ses listes.
        return super()._flux_dedoublonner() and self.regroupement != "client"

    def _flux_priorite_fusion(self, retenue):
        # Le pire niveau d'exposition garde la carte (et son badge).
        return RANG.get(retenue.sudo().exposition or "hors_pile", 9)

    def _flux_badges(self, retenue):
        badges = super()._flux_badges(retenue)
        if self._flux_utilise_la_pile() and retenue.exposition in COULEURS:
            badges.insert(0, (libelle(self.env, retenue.exposition),) + COULEURS[retenue.exposition])
        return badges

    # ---------------------------------------------------------------- blocs

    @api.model
    def _flux_gabarits_blocs(self):
        gabarits = super()._flux_gabarits_blocs()
        gabarits.update({b: f"bf_flux_hebergement.bloc_{b}" for b in BLOCS_PILE})
        return gabarits

    def _flux_preparer_bloc(self, code, valeurs):
        res = super()._flux_preparer_bloc(code, valeurs)
        if res is False:
            return res
        if code == "matrice":
            valeurs["matrice"] = self._flux_matrice(valeurs["retenues"])
            lignes, colonnes = lignes_et_colonnes(self.env)
            valeurs.update(lignes=lignes, colonnes=colonnes, cellule=CELLULE)
            return bool(valeurs["retenues"])
        if code == "pile":
            valeurs["pile"] = self._flux_pile(valeurs["retenues"])
            return bool(valeurs["pile"])
        if code == "retards":
            valeurs["retards"] = self._flux_retards()
            return bool(valeurs["retards"])
        return res

    def _flux_matrice(self, retenues):
        """{(ligne, colonne): retenues}, dans l'ordre de la catégorie."""
        matrice = {(l, c): retenues.browse() for l, _a in LIGNES for c, _b in COLONNES}
        for ret in retenues:
            colonne = ret.exposition if ret.exposition in ("touche", "possible") else "autre"
            matrice[(ret._flux_niveau(), colonne)] |= ret
        return matrice

    def _flux_pile(self, retenues):
        """Une ligne par logiciel nommé dans le courriel."""
        lignes = []
        for logiciel in retenues.exposition_logiciel_ids.sorted("name"):
            siennes = retenues.filtered(lambda r, l=logiciel: l in r.exposition_logiciel_ids)
            services = self.env["hosting.service"].sudo().search([
                ("software_id", "=", logiciel.id), ("state", "in", ETATS_EN_SERVICE)])
            # Le niveau de l'élément vaut pour l'élément ; un logiciel sans service
            # est « retiré », même nommé à côté d'un autre qui nous touche.
            pire = "retire" if not services else min(
                siennes.mapped("exposition"), key=lambda n: RANG.get(n, 9))
            lignes.append({
                "logiciel": logiciel,
                "versions": ", ".join(sorted({s.installed_version_id.version for s in services
                                              if s.installed_version_id})) or "—",
                "services": len(services),
                "derniere": logiciel.latest_version or "—",
                "exposition": libelle(self.env, pire) if pire else "",
                "couleur": COULEURS.get(pire, ("#F3F4F6", "#2D3031")),
                "elements": len(siennes),
            })
        return lignes

    @api.model
    def _flux_retards(self):
        """Les logiciels en service dont une version plus récente est publiée."""
        lignes = []
        services = self.env["hosting.service"].sudo().search([
            ("state", "in", ETATS_EN_SERVICE), ("software_id.latest_version", "!=", False),
            ("installed_version_id", "!=", False), ("software_id.flux_ignorer", "=", False)])
        for logiciel in services.software_id.sorted("name"):
            derniere = version_tuple(logiciel.latest_version)
            siens = services.filtered(lambda s, l=logiciel: s.software_id == l)
            en_retard = siens.filtered(
                lambda s, d=derniere: d and (version_tuple(s.installed_version_id.version) or ()) < d)
            if en_retard:
                lignes.append({
                    "logiciel": logiciel,
                    "versions": ", ".join(sorted(set(en_retard.installed_version_id.mapped("version")))),
                    "derniere": logiciel.latest_version,
                    "services": len(en_retard),
                    "fin_de_vie": any(s.installed_version_id.support_status in ("eol", "deprecated")
                                      for s in en_retard),
                })
        return lignes


class FluxPreference(models.Model):
    _inherit = "bf.flux.preference"

    @api.model
    def _cron_resume(self):
        inventaire = self.env["bf.flux.retenue"].sudo()._flux_inventaire()
        return super(FluxPreference, self.with_context(flux_inventaire=inventaire))._cron_resume()


class FluxCategorieBloc(models.Model):
    _inherit = "bf.flux.categorie.bloc"

    bloc = fields.Selection(
        selection_add=[("matrice", "Matrice urgence × exposition"),
                       ("pile", "Tableau de la pile nommée"),
                       ("retards", "Versions en retard et fins de vie")],
        ondelete={"matrice": "cascade", "pile": "cascade", "retards": "cascade"})
