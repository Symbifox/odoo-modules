# -*- coding: utf-8 -*-
"""« Quelles règles gouvernent ce dossier ? »

La question se pose dans l'autre sens que le journal : on part du dossier, pas
de la règle. Elle est celle qu'on se pose devant un enregistrement qui a bougé
tout seul, et c'est le dernier des quatre angles morts du recadrage.
"""
from odoo.tests import new_test_user

from .common import SocleAutomation


class TestGouvernance(SocleAutomation):

    def fiche(self, modele=None, res_id=0, utilisateur=None):
        valeurs = {
            "model_id": (modele or self.modele_partenaire).id,
            "res_id": res_id,
        }
        modele_fiche = self.env["bf.automation.gouvernance"]
        if utilisateur:
            modele_fiche = modele_fiche.with_user(utilisateur)
        return modele_fiche.create(valeurs)

    def test_deux_regles_deux_verdicts(self):
        partenaire = self.env["res.partner"].create({
            "name": "Sonde gouvernance", "city": "Montréal",
        })
        self.creer_regle(
            name="Porte ouverte", code="pass",
            filter_domain="[('city', '=', 'Montréal')]",
        )
        self.creer_regle(
            name="Porte fermée", code="pass",
            filter_domain="[('city', '=', 'Québec')]",
        )

        fiche = self.fiche(res_id=partenaire.id)

        self.assertEqual(fiche.nb_regles, 2)
        self.assertEqual(fiche.nb_actives, 2)
        self.assertEqual(fiche.nom_enregistrement, partenaire.display_name)
        self.assertTrue(fiche.resume.startswith("1 "), fiche.resume)
        self.assertIn("Porte ouverte", fiche.tableau)
        self.assertIn("Porte fermée", fiche.tableau)
        self.assertIn("Québec", fiche.tableau)

    def test_une_regle_sans_action_est_annoncee_comme_telle(self):
        """Le cas trouvé en production : la règle filtre, puis n'exécute rien.
        Vu du dossier, ça doit se lire aussi clairement que dans le détecteur."""
        partenaire = self.env["res.partner"].create({"name": "Sonde sans action"})
        self.creer_regle(name="Coquille vide", avec_action=False)

        fiche = self.fiche(res_id=partenaire.id)

        self.assertEqual(fiche.nb_regles, 1)
        self.assertTrue(fiche.resume.startswith("0 "), fiche.resume)
        self.assertIn("aucune action", fiche.tableau)

    def test_une_regle_archivee_est_montree_et_nommee_comme_telle(self):
        partenaire = self.env["res.partner"].create({"name": "Sonde archivée"})
        regle = self.creer_regle(name="Éteinte", code="pass")
        regle.active = False

        fiche = self.fiche(res_id=partenaire.id)

        self.assertEqual(fiche.nb_regles, 1)
        self.assertEqual(fiche.nb_actives, 0)
        self.assertIn("archivée", fiche.tableau)

    def test_un_modele_sans_regle_repond_quand_meme(self):
        """« Aucune règle » est une réponse, pas un écran vide : elle dit où
        chercher ensuite."""
        fiche = self.fiche(modele=self.env["ir.model"]._get("res.currency"))

        self.assertEqual(fiche.nb_regles, 0)
        self.assertIn("est automatis", fiche.tableau)

    def test_sans_dossier_on_liste_sans_rien_promettre(self):
        self.creer_regle(name="En attente", code="pass")

        fiche = self.fiche()

        self.assertEqual(fiche.nb_regles, 1)
        self.assertIn("En attente", fiche.tableau)
        self.assertIn("Indiquez un dossier", fiche.tableau)

    def test_un_dossier_absent_le_dit(self):
        self.creer_regle(code="pass")

        fiche = self.fiche(res_id=999999999)

        self.assertEqual(fiche.resume, "Dossier introuvable.")
        self.assertFalse(fiche.nom_enregistrement)

    def test_un_dossier_hors_droits_reste_anonyme(self):
        """⚠️ La lecture du dossier se fait avec les droits de la personne, et
        rien du dossier n'est rendu quand elle n'y a pas accès. Les règles, qui
        sont de la configuration, restent comptées."""
        modele_cron = self.env["ir.model"]._get("ir.cron")
        self.creer_regle(model_id=modele_cron.id, avec_action=False)
        cron = self.env["ir.cron"].search([], limit=1)
        employe = new_test_user(
            self.env, login="bfa_employe_gouvernance",
            groups="base.group_user,bf_automation.group_lecteur",
        )

        fiche = self.fiche(modele=modele_cron, res_id=cron.id, utilisateur=employe)

        self.assertEqual(fiche.nb_regles, 1)
        self.assertFalse(fiche.nom_enregistrement)
        self.assertEqual(fiche.resume, "Dossier introuvable.")
