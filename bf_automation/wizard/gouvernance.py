# -*- coding: utf-8 -*-
"""« Quelles règles gouvernent ce dossier ? »

Des quatre angles morts du recadrage, le journal en a fermé deux (est-ce que la
règle a tourné, et pourquoi elle n'a pas tourné) et le suivi des modifications
un troisième (qui l'a changée). Reste celui-ci, qui se pose dans l'autre sens :
on ne part pas d'une règle pour chercher ses dossiers, on part d'un dossier et
on demande ce qui pèse dessus. C'est la question qu'on se pose vraiment devant
un devis qui a changé d'étape tout seul.

L'essai répond déjà pour UNE règle. Ici on l'appelle pour toutes celles qui
portent sur le modèle, archivées comprises, et on range les verdicts. Aucune
action n'est exécutée : l'essai s'arrête sur la décision, qui n'est faite que
de prédicats purs.

⚠️ Le dossier est lu **avec les droits de la personne**, et l'analyse ne
commence pas s'il ne lui est pas lisible. Les règles, elles, sont lues en
`sudo` : ce sont des réglages, pas des données, et le journal des évaluations expose
déjà leurs noms au même public.
"""
from markupsafe import Markup, escape

from odoo import _, api, fields, models

COULEURS = {
    "declencherait": "#276A4E",
    "ecartee": "#8F5D0E",
    "jamais": "#A33A32",
    "indetermine": "#7C8B91",
}


class BfAutomationGouvernance(models.TransientModel):
    """Toutes les règles qui portent sur un dossier, et ce qu'elles en font."""

    _name = "bf.automation.gouvernance"
    _description = "Règles qui gouvernent un dossier"

    model_id = fields.Many2one(
        "ir.model", string="Modèle", required=True,
        domain=[("transient", "=", False)],
        help="Le modèle du dossier : devis, tâche, contact...",
    )
    model_name = fields.Char(related="model_id.model", string="Nom technique", readonly=True)
    res_id = fields.Integer(
        string="Enregistrement", help="Identifiant numérique du dossier à examiner.",
    )
    nom_enregistrement = fields.Char(string="Dossier", compute="_compute_analyse")
    nb_regles = fields.Integer(string="Règles", compute="_compute_analyse")
    nb_actives = fields.Integer(string="Dont actives", compute="_compute_analyse")
    resume = fields.Char(string="Résumé", compute="_compute_analyse")
    tableau = fields.Html(string="Détail", compute="_compute_analyse", sanitize=False)

    # ------------------------------------------------------------------

    @api.depends("model_id", "res_id")
    def _compute_analyse(self):
        for fiche in self:
            regles = fiche._regles()
            fiche.nb_regles = len(regles)
            fiche.nb_actives = len(regles.filtered("active"))
            enr = fiche._enregistrement()
            fiche.nom_enregistrement = enr.display_name if enr else False
            fiche.resume, fiche.tableau = fiche._analyser(regles, enr)

    def _regles(self):
        """Les règles du modèle, actives d'abord, archivées ensuite."""
        self.ensure_one()
        if not self.model_id:
            return self.env["base.automation"].sudo().browse()
        return self.env["base.automation"].sudo().with_context(active_test=False).search(
            [("model_id", "=", self.model_id.id)], order="active desc, id asc",
        )

    def _enregistrement(self):
        """Le dossier visé, vide s'il n'existe pas ou n'est pas lisible.

        ⚠️ `_filtered_access` est la garde : sans elle, la colonne « Dossier »
        nommerait des enregistrements que la personne n'a pas le droit de voir.
        """
        self.ensure_one()
        if not self.res_id or not self.model_name or self.model_name not in self.env:
            return self.browse()
        enr = self.env[self.model_name].browse(self.res_id).exists()
        return enr._filtered_access("read") if enr else enr

    def _analyser(self, regles, enr):
        """Rend ``(resume, tableau)``."""
        self.ensure_one()
        if not self.model_id:
            return False, False
        if not regles:
            return (
                _("Aucune règle d'automatisation ne porte sur ce modèle."),
                self._rendre_note(_(
                    "Rien n'est automatisé sur %s. Ce qui bouge sur ces dossiers "
                    "vient d'ailleurs : du code d'un module, d'une action "
                    "planifiée, ou d'une personne.", self.model_id.name,
                )),
            )
        if not self.res_id:
            return (
                _("%s règle(s) portent sur ce modèle. Indiquez un dossier pour "
                  "connaître leur verdict.", len(regles)),
                self._rendre(self._lignes_sans_dossier(regles)),
            )
        if not enr:
            return (
                _("Dossier introuvable."),
                self._rendre_note(_(
                    "Aucun dossier %(id)s dans %(modele)s, ou vous n'y avez pas accès.",
                    id=self.res_id, modele=self.model_name,
                )),
            )
        lignes = self._lignes_avec_dossier(regles)
        partantes = sum(1 for ligne in lignes if ligne[3] == "declencherait")
        return (
            _("%(partantes)s règle(s) sur %(total)s déclencheraient sur ce dossier.",
              partantes=partantes, total=len(lignes)),
            self._rendre(lignes),
        )

    def _lignes_sans_dossier(self, regles):
        """Sans dossier, on ne promet rien : on liste, et on le dit."""
        return [
            (regle.name, regle._bfa_libelle_declenchement(), regle.active,
             "indetermine", _("Indiquez un dossier pour obtenir un verdict."))
            for regle in regles
        ]

    def _lignes_avec_dossier(self, regles):
        lignes = []
        for regle in regles:
            essai = self.env["bf.automation.essai"].sudo().new({
                "automation_id": regle.id,
                "res_id": self.res_id,
            })
            verdict, resume, _etapes = essai._analyser()
            lignes.append((
                regle.name, regle._bfa_libelle_declenchement(), regle.active,
                verdict, resume,
            ))
        return lignes

    # ------------------------------------------------------------------
    # Rendu
    # ------------------------------------------------------------------

    def _rendre_note(self, texte):
        return Markup('<p style="color:#55646A">%s</p>') % escape(texte)

    def _rendre(self, lignes):
        if not lignes:
            return False
        corps = Markup()
        for nom, declenchement, active, verdict, resume in lignes:
            corps += Markup(
                '<tr>'
                '<td style="padding:4px 10px 4px 0">%s</td>'
                '<td style="padding:4px 10px 4px 0;color:#55646A">%s</td>'
                '<td style="padding:4px 10px 4px 0;color:%s;font-weight:600">%s</td>'
                '<td style="padding:4px 0;color:#55646A">%s</td>'
                '</tr>'
            ) % (
                escape(nom if active else _("%s (archivée)", nom)),
                escape(declenchement),
                COULEURS.get(verdict, "#7C8B91"),
                escape(self._libelle_verdict(verdict)),
                escape(resume or ""),
            )
        return Markup(
            '<table style="width:100%%">'
            '<tr style="color:#7C8B91;text-align:left">'
            '<th style="padding-right:10px">%s</th>'
            '<th style="padding-right:10px">%s</th>'
            '<th style="padding-right:10px">%s</th>'
            '<th>%s</th></tr>%s</table>'
        ) % (
            escape(_("Règle")), escape(_("Déclenchement")),
            escape(_("Verdict")), escape(_("Pourquoi")), corps,
        )

    def _libelle_verdict(self, verdict):
        champ = self.env["bf.automation.essai"]._fields["verdict"]
        return dict(champ._description_selection(self.env)).get(verdict, verdict)
