# -*- coding: utf-8 -*-
"""Un modèle de liste : une veille prête à l'emploi, créée d'un bouton.

Les sources ont été vérifiées avant d'entrer au modèle (un flux qui répond, et
qui a des éléments). Le modèle dit aussi les termes, les sujets à surveiller
et la catégorie de livraison qui lui va. Les modules de liaison y ajoutent ce
qu'ils savent faire : la consigne de Gen (bf_flux_ia), les sources tirées de
notre pile (bf_flux_hebergement).

Recréer depuis un modèle déjà servi ne double rien : la liste existante reçoit
ce qui lui manque.
"""
from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

GROUPE_GESTION = "bf_flux.group_flux_gestion"


def lignes(texte):
    """Les lignes utiles d'un champ texte : sans vide ni commentaire."""
    return [l.strip() for l in (texte or "").splitlines() if l.strip() and not l.strip().startswith("#")]


class FluxModele(models.Model):
    _name = "bf.flux.modele"
    _description = "Modèle de liste de veille"
    _order = "sequence, id"

    name = fields.Char("Nom", required=True, translate=True)
    code = fields.Char("Code", required=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    description = fields.Text("Ce qu'elle surveille", translate=True)
    categorie_id = fields.Many2one(
        "bf.flux.categorie", string="Catégorie suggérée", ondelete="set null",
        help="La catégorie de livraison posée pour la personne qui crée la "
             "liste, si elle lui est permise.")
    sources = fields.Text(
        "Sources",
        help="Une par ligne : Nom | adresse du flux | entière. « entière » : "
             "tout ce que la source apporte est retenu (un avis de sécurité, "
             "une page d'état), sans passer par les termes.")
    termes = fields.Text("Termes du secteur", help="Un par ligne, comme sur une liste.")
    exclusions = fields.Text("Exclusions", help="Un par ligne, comme sur une liste.")
    sujets = fields.Text(
        "Sujets surveillés",
        help="Un par ligne : nom | nature (nous, client, concurrent, fournisseur, "
             "partenaire, secteur). Chaque sujet ouvre sa recherche Google News.")
    sujet_societe = fields.Boolean(
        "Surveiller le nom de la société",
        help="Ajoute la société courante comme sujet de nature « nous ».")
    generateur = fields.Selection(
        [("aucun", "Aucun")], string="Sources calculées", default="aucun", required=True,
        help="Des sources tirées des données du locataire, en plus des sources "
             "écrites.")
    liste_ids = fields.One2many("bf.flux.liste", "modele_id", string="Listes créées")
    liste_count = fields.Integer("Listes", compute="_compute_liste_count")

    _sql_constraints = [("code_unique", "unique(code)", "Le code d'un modèle est unique.")]

    @api.depends("liste_ids")
    def _compute_liste_count(self):
        for modele in self:
            modele.liste_count = len(modele.with_context(active_test=False).liste_ids)

    # ------------------------------------------------------------ lecture

    def _flux_sources(self):
        """[{"name", "url", "entiere"}] : les sources écrites, puis calculées."""
        self.ensure_one()
        sortie = []
        for ligne in lignes(self.sources):
            morceaux = [m.strip() for m in ligne.split("|")]
            if len(morceaux) < 2 or not morceaux[1].startswith(("http://", "https://")):
                continue
            sortie.append({"name": morceaux[0], "url": morceaux[1],
                           "entiere": len(morceaux) > 2 and morceaux[2].lower() == "entière"})
        return sortie + self._flux_sources_calculees()

    def _flux_sources_calculees(self):
        """Point d'accroche des générateurs : même forme que `_flux_sources`."""
        return []

    def _flux_sujets(self):
        """[(nom, nature)]."""
        self.ensure_one()
        natures = dict(self.env["bf.flux.sujet"]._fields["nature"].selection)
        sortie = []
        if self.sujet_societe and self.env.company.name:
            sortie.append((self.env.company.name, "nous"))
        for ligne in lignes(self.sujets):
            nom, _sep, nature = (m.strip() for m in ligne.partition("|"))
            if nom:
                sortie.append((nom, nature if nature in natures else "client"))
        return sortie

    def _flux_valeurs_liste(self):
        """Les valeurs d'une liste neuve. bf_flux_ia y ajoute la consigne de Gen."""
        self.ensure_one()
        return {
            "name": self.name,
            "description": self.description,
            "termes": self.termes,
            "exclusions": self.exclusions,
            "modele_id": self.id,
            "user_ids": [(4, self.env.user.id)],
        }

    # ------------------------------------------------------------- action

    def action_creer_liste(self):
        """Crée la liste, ou complète celle que ce modèle a déjà créée."""
        self.ensure_one()
        if not (self.env.su or self.env.user.has_group(GROUPE_GESTION)):
            raise AccessError(_("Créer une liste depuis un modèle est réservé à la gestion des flux."))
        Liste = self.env["bf.flux.liste"]
        liste = Liste.search([("modele_id", "=", self.id), ("company_id", "in", [self.env.company.id, False])],
                             limit=1)
        if not liste:
            liste = Liste.create(self._flux_valeurs_liste())
        self._flux_completer(liste)
        self._flux_abonner_createur(liste)
        return {
            "type": "ir.actions.act_window", "res_model": "bf.flux.liste",
            "res_id": liste.id, "view_mode": "form", "target": "current",
        }

    def _flux_completer(self, liste):
        """Ajoute à la liste les sources et les sujets qui lui manquent."""
        Source = self.env["bf.flux.source"]
        sources = self._flux_sources()
        if self.generateur != "aucun" and not sources:
            raise UserError(_("Ce modèle ne trouve aucune source à poser : rien dans "
                              "les données du locataire ne lui en donne."))
        for src in sources:
            # Une source active de la même société seulement : une archivée l'a
            # été pour une raison, celle d'une autre société ne se lie pas.
            source = Source.search([("url", "=", src["url"]), ("company_id", "in", [liste.company_id.id, False])],
                                   limit=1)
            if not source:
                source = Source.create({"name": src["name"], "url": src["url"],
                                        "company_id": liste.company_id.id})
            if source not in liste.source_ids:
                liste.source_ids = [(4, source.id)]
            if src["entiere"] and source not in liste.sources_entieres_ids:
                liste.sources_entieres_ids = [(4, source.id)]
        Sujet = self.env["bf.flux.sujet"]
        deja = {n.casefold() for n in liste.with_context(active_test=False).sujet_ids.mapped("name")}
        for nom, nature in self._flux_sujets():
            if nom.casefold() not in deja:
                Sujet.create({"name": nom, "nature": nature, "liste_id": liste.id})
                deja.add(nom.casefold())
        return liste

    def _flux_abonner_createur(self, liste):
        """La personne qui crée la liste la reçoit, dans la catégorie suggérée."""
        cat = self.categorie_id
        if not cat:
            return
        if cat.liste_ids and liste not in cat.liste_ids:
            # Une catégorie sans liste les permet toutes : n'en nommer qu'une
            # la fermerait aux autres.
            cat.sudo().liste_ids = [(4, liste.id)]
        user = self.env.user
        if not cat._flux_permise_a(user) or not cat.frequence_defaut:
            return
        pref = self.env["bf.flux.preference"]._flux_preference(liste, user)
        if not pref.categorie_id:
            pref.write({"categorie_id": cat.id, "frequence": cat.frequence_defaut})

    def action_voir_listes(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window", "name": self.name, "res_model": "bf.flux.liste",
            "view_mode": "list,form", "domain": [("modele_id", "=", self.id)],
            "context": {"active_test": False},
        }
