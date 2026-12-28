# -*- coding: utf-8 -*-
"""Ce que le journal attrape, et ce qu'il coûte quand il n'attrape rien."""
from odoo.tests import tagged

from .common import SocleAutomation


@tagged("post_install", "-at_install")
class TestCompteurs(SocleAutomation):
    """Les compteurs tournent même sans trace : c'est tout leur intérêt."""

    def setUp(self):
        super().setUp()
        self.regle = self.creer_regle(
            name="Sonde : cible", filter_domain="[('ref', '=', 'CIBLE')]"
        )

    def _compteur(self, regle=None):
        return self.env["bf.automation.counter"].search(
            [("automation_id", "=", (regle or self.regle).id)]
        )

    def test_compte_sans_trace(self):
        self.env["res.partner"].create({"name": "Sans trace", "ref": "CIBLE"})
        compteur = self._compteur()
        self.assertEqual(len(compteur), 1)
        self.assertGreaterEqual(compteur.considerees, 1)
        self.assertGreaterEqual(compteur.declenchees, 1)

    def test_ne_compte_pas_declenchee_quand_le_domaine_ecarte(self):
        self.env["res.partner"].create({"name": "Hors cible", "ref": "AUTRE"})
        compteur = self._compteur()
        self.assertGreaterEqual(compteur.considerees, 1, "la règle a bien été évaluée")
        self.assertEqual(compteur.declenchees, 0, "mais elle n'a rien fait")

    def test_aucun_journal_sans_trace(self):
        self.env["res.partner"].create({"name": "Sans trace", "ref": "CIBLE"})
        self.assertFalse(self.runs(self.regle), "hors trace, le détail ne s'écrit pas")


@tagged("post_install", "-at_install")
class TestReglesMortes(SocleAutomation):
    """Deux façons d'être sans effet, et les compteurs n'en voient qu'une."""

    def test_condition_qui_ne_se_realise_jamais(self):
        """⚠️ Il faut un ÉCHANTILLON, pas une évaluation.

        Ce test exigeait autrefois le verdict après une seule création de
        contact. C'était le détecteur qui était trop pressé, et la production
        l'a montré le 2026-08-29 : une règle saine dont la condition ne s'était
        pas encore présentée était signalée sans effet sur une observation.
        On pousse donc le compteur au-delà de `SEUIL_OBSERVATIONS`, ce qui est
        aussi ce que la vraie vie fait en quelques heures.
        """
        from ..models.automation import SEUIL_OBSERVATIONS

        regle = self.creer_regle(
            name="Sonde : condition impossible",
            filter_domain="[('ref', '=', 'JAMAIS-CE-CODE')]",
        )
        self.env["res.partner"].create({"name": "Quelconque", "ref": "AUTRE"})
        self.assertFalse(
            regle.bfa_morte,
            "une seule évaluation ne doit pas suffire à déclarer une règle morte",
        )
        self.env["bf.automation.counter"]._incrementer(
            regle.id, considerees=SEUIL_OBSERVATIONS)
        # ⚠️ `invalidate_recordset()` sur la RÈGLE ne suffit pas : le calcul lit
        # `bf.automation.counter`, un AUTRE modèle, dont la ligne reste en cache
        # avec son ancienne valeur. Le compteur semble alors ne pas avoir bougé
        # alors que le SQL a parfaitement écrit.
        self.env.invalidate_all()
        self.assertTrue(regle.bfa_morte)
        self.assertIn(regle, self.env["bf.automation.counter"].regles_mortes())

    def test_regle_sans_aucune_action(self):
        """Le cas trouvé en prod : elle filtre, puis n'exécute rien.

        Son compteur de déclenchements est parfaitement sain, parce qu'elle
        « déclenche » : c'est la boucle d'actions qui est vide. Un détecteur
        qui ne lit que les compteurs la manque entièrement.
        """
        regle = self.creer_regle(name="Sonde : sans action", avec_action=False)
        self.env["res.partner"].create({"name": "Quelconque"})
        compteur = self.env["bf.automation.counter"].search(
            [("automation_id", "=", regle.id)]
        )
        self.assertGreaterEqual(
            compteur.declenchees, 1,
            "le compteur la croit vivante : c'est précisément le piège",
        )
        self.assertTrue(regle.bfa_morte, "et pourtant elle ne fait rien")
        self.assertIn(regle, self.env["bf.automation.counter"].regles_mortes())

    def test_regle_saine_non_signalee(self):
        regle = self.creer_regle(
            name="Sonde : saine", filter_domain="[('ref', '=', 'CIBLE')]"
        )
        self.env["res.partner"].create({"name": "Cible", "ref": "CIBLE"})
        self.assertFalse(regle.bfa_morte)

    def test_regle_archivee_non_signalee(self):
        regle = self.creer_regle(name="Sonde : archivée", avec_action=False)
        regle.active = False
        self.assertFalse(regle.bfa_morte, "une règle archivée n'est pas un défaut")

    def test_recherche_par_sans_effet(self):
        morte = self.creer_regle(name="Sonde : morte", avec_action=False)
        trouvees = self.env["base.automation"].search([("bfa_morte", "=", True)])
        self.assertIn(morte, trouvees)
        self.assertNotIn(morte, self.env["base.automation"].search(
            [("bfa_morte", "=", False)]
        ))


@tagged("post_install", "-at_install")
class TestPortes(SocleAutomation):

    def test_porte_2_domaine_apres_ecriture(self):
        regle = self.creer_regle(filter_domain="[('ref', '=', 'CIBLE')]")
        self.tracer(regle)
        self.env["res.partner"].create({"name": "Hors cible", "ref": "AUTRE"})
        sorts = self.runs(regle).outcome_ids.filtered(lambda o: o.motif == "post_domain")
        self.assertTrue(sorts)
        self.assertEqual(sorts[0].verdict, "ecartee")
        self.assertEqual(sorts[0].champ, "ref", "la feuille fautive est nommée")
        self.assertEqual(sorts[0].attendu, "CIBLE")

    def test_porte_2_explication_lisible(self):
        regle = self.creer_regle(filter_domain="[('ref', '=', 'CIBLE')]")
        self.tracer(regle)
        self.env["res.partner"].create({"name": "Hors cible", "ref": "AUTRE"})
        sorts = self.runs(regle).outcome_ids.filtered(lambda o: o.motif == "post_domain")
        self.assertIn("ref", sorts[0].explication)
        self.assertIn("CIBLE", sorts[0].explication)

    def test_declenchement_journalise(self):
        regle = self.creer_regle(filter_domain="[('ref', '=', 'CIBLE')]")
        self.tracer(regle)
        partenaire = self.env["res.partner"].create({"name": "Cible", "ref": "CIBLE"})
        runs = self.runs(regle)
        sorts = runs.outcome_ids.filtered(lambda o: o.verdict == "declenchee")
        self.assertTrue(sorts)
        self.assertIn(partenaire.id, sorts.mapped("res_id"))
        self.assertEqual(set(runs.mapped("etat")), {"ok"})

    def test_porte_1_domaine_avant_ecriture(self):
        regle = self.creer_regle(
            name="Sonde : passage par une référence",
            filter_pre_domain="[('ref', '=', 'DEPART')]",
            filter_domain="[('ref', '=', 'ARRIVEE')]",
        )
        self.tracer(regle)
        partenaire = self.env["res.partner"].create({"name": "Mauvais départ", "ref": "X"})
        partenaire.write({"ref": "ARRIVEE"})
        sorts = self.runs(regle).outcome_ids.filtered(lambda o: o.motif == "pre_domain")
        self.assertTrue(sorts, "l'état AVANT écriture est une raison à part entière")
        self.assertEqual(sorts[0].champ, "ref")
        self.assertEqual(sorts[0].attendu, "DEPART")

    def test_porte_3_deja_faite_dans_la_transaction(self):
        """Le garde-fou anti-récursion d'Odoo, rendu visible.

        Une écriture qui provoque le recalcul d'un champ stocké fait repasser
        le moteur : la deuxième évaluation est écartée en silence par
        `__action_done`. C'est du fonctionnement normal, mais invisible, et
        c'est précisément ce que le journal doit montrer.
        """
        regle = self.creer_regle(
            name="Sonde : tout passe",
            code="record.write({'comment': 'touché'})",
        )
        partenaire = self.env["res.partner"].create({"name": "Un"})
        self.tracer(regle)
        partenaire.write({"name": "Deux"})
        motifs = self.runs(regle).outcome_ids.mapped("motif")
        self.assertIn(
            "deja_faite", motifs,
            "la deuxième passe dans la même transaction doit être expliquée",
        )

    def test_porte_4_aucun_champ_surveille_modifie(self):
        """Les deux domaines passent, et pourtant rien ne part."""
        champ_ref = self.env["ir.model.fields"]._get("res.partner", "ref")
        regle = self.creer_regle(
            name="Sonde : sur changement de référence",
            trigger_field_ids=[(6, 0, [champ_ref.id])],
        )
        partenaire = self.env["res.partner"].create({"name": "Base", "ref": "R"})
        self.tracer(regle)
        partenaire.write({"comment": "on touche autre chose"})
        sorts = self.runs(regle).outcome_ids.filtered(
            lambda o: o.motif == "champ_inchange"
        )
        self.assertTrue(
            sorts,
            "la porte 4 est la plus déroutante : tout correspond et rien ne part",
        )

    def test_porte_5_echec_ecrit_hors_de_la_transaction(self):
        """Quand une action lève, la trace part sur un curseur à part.

        ⚠️ Ce test vérifie le CONTRAT, pas la durabilité. Il ne peut pas
        vérifier la durabilité : `registry.cursor()` rend hors test un curseur
        réellement séparé, dont les lignes seraient commitées pour de bon et
        pollueraient la base ; et en mode test, `TestCursor.close()` fait un
        `ROLLBACK TO SAVEPOINT` qui les efface. Aucun des deux ne prouve quoi
        que ce soit d'utile.

        Ce qui se prouve ici : à l'échec, le module emprunte bien le chemin hors
        transaction, avec l'état et le message d'erreur justes. La durabilité
        réelle se prouve par une sonde en conditions réelles, hors suite de
        tests, et c'est la seule façon honnête de la prouver.
        """
        # ⚠️ L'espion ne rappelle PAS la vraie écriture, et c'est délibéré :
        # elle commite sur un curseur séparé, donc ses lignes survivraient au
        # test et s'accumuleraient dans la base à chaque exécution de la suite.
        # Constaté pour de vrai : deux lignes orphelines laissées sur le banc
        # avant que l'espion ne soit corrigé.
        appels = []
        self.patch(type(self.env["base.automation"]),
                   "_bfa_ecrire_hors_transaction",
                   lambda regle_self, valeurs: appels.append(valeurs))

        regle = self.creer_regle(
            name="Sonde : action qui casse",
            filter_domain="[('ref', '=', 'BOOM')]",
            code="raise UserError('sonde')",
        )
        self.tracer(regle)
        with self.assertRaises(Exception):
            self.env["res.partner"].create({"name": "Boum", "ref": "BOOM"})

        self.assertEqual(len(appels), 1, "la trace d'échec doit emprunter le curseur à part")
        valeurs = appels[0]
        self.assertEqual(valeurs["etat"], "echec")
        self.assertIn("sonde", valeurs["erreur"])
        self.assertEqual(valeurs["automation_nom"], "Sonde : action qui casse")
        sorts = [s for _c, _d, s in [(0, 0, o) for o in valeurs["outcome_ids"]]]
        self.assertTrue(
            any(o[2]["verdict"] == "echouee" for o in valeurs["outcome_ids"]),
            "l'enregistrement qui a fait lever doit être marqué comme échoué",
        )
        self.assertTrue(sorts)

    def test_succes_n_emprunte_pas_le_curseur_separe(self):
        """Le curseur à part est réservé à l'échec : il coûte une connexion."""
        appels = []
        self.patch(type(self.env["base.automation"]),
                   "_bfa_ecrire_hors_transaction",
                   lambda regle_self, valeurs: appels.append(valeurs))
        regle = self.creer_regle(filter_domain="[('ref', '=', 'CIBLE')]")
        self.tracer(regle)
        self.env["res.partner"].create({"name": "Cible", "ref": "CIBLE"})
        self.assertFalse(appels)
        self.assertTrue(self.runs(regle), "la ligne s'écrit dans la transaction normale")

    def test_une_ligne_par_passage_du_moteur(self):
        """Un passage du moteur, une ligne : jamais une par méthode traversée.

        Une écriture peut faire repasser le moteur (recalcul d'un champ stocké),
        et chaque passage a droit à sa ligne. Ce qui est interdit, c'est qu'un
        seul passage en produise trois parce qu'il traverse `_filter_pre`,
        `_filter_post_export_domain` puis `_process`.
        """
        regle = self.creer_regle(
            name="Sonde : une ligne",
            filter_pre_domain="[('ref', '!=', 'ZZZ')]",
            filter_domain="[('ref', '=', 'CIBLE')]",
        )
        partenaire = self.env["res.partner"].create({"name": "Un", "ref": "A"})
        self.tracer(regle)
        partenaire.write({"ref": "CIBLE"})
        runs = self.runs(regle)
        self.assertTrue(runs)
        premier = runs[0]
        self.assertGreaterEqual(premier.nb_candidats, 1)
        # chaque ligne porte au plus un sort par enregistrement candidat
        for run in runs:
            res_ids = run.outcome_ids.mapped("res_id")
            self.assertEqual(
                len(res_ids), len(set(res_ids)),
                "un enregistrement ne peut pas avoir deux sorts dans la même ligne",
            )


@tagged("post_install", "-at_install")
class TestConfidentialite(SocleAutomation):
    """Le journal ne doit rien stocker qu'il n'ait le droit de montrer."""

    def setUp(self):
        super().setUp()
        self.regle = self.creer_regle(filter_domain="[('ref', '=', 'CIBLE')]")
        self.tracer(self.regle)

    def test_le_nom_n_est_jamais_stocke(self):
        self.env["res.partner"].create({"name": "Nom confidentiel", "ref": "AUTRE"})
        sorts = self.runs(self.regle).outcome_ids
        self.assertTrue(sorts)
        stockees = [
            n for n, f in self.env["bf.automation.outcome"]._fields.items() if f.store
        ]
        self.assertNotIn("nom_enregistrement", stockees)
        self.env.flush_all()
        self.env.cr.execute(
            "SELECT * FROM bf_automation_outcome WHERE id IN %s", (tuple(sorts.ids),)
        )
        contenu = " ".join(
            str(v) for ligne in self.env.cr.dictfetchall() for v in ligne.values()
        )
        self.assertNotIn(
            "Nom confidentiel", contenu,
            "aucune donnée du dossier ne doit se retrouver en base",
        )

    def test_nom_resolu_a_la_lecture(self):
        partenaire = self.env["res.partner"].create({"name": "Visible", "ref": "AUTRE"})
        sorts = self.runs(self.regle).outcome_ids.filtered(
            lambda o: o.res_id == partenaire.id
        )
        self.assertTrue(sorts)
        self.assertIn("Visible", sorts[0].nom_enregistrement)

    def test_le_nom_reste_masque_hors_des_droits_du_lecteur(self):
        """La promesse centrale du journal, et elle n'était pas testée.

        Trou trouvé par mutation le 2026-08-29 : retirer `_filtered_access` de
        `_compute_nom_enregistrement` laissait la suite au vert. Le journal
        aurait nommé des dossiers que le lecteur n'a pas le droit de voir, ce
        qui est exactement ce que le module promet de ne jamais faire.

        ⚠️ Le cache ORM appartient à la transaction : on n'a JAMAIS lu ce nom
        avant, et on invalide juste avant la lecture par le rôle. Une lecture
        antérieure, même en sudo, rendrait la valeur sans revérifier un droit.
        """
        from odoo.tests import new_test_user

        cron = self.env["ir.cron"].search([], limit=1)
        self.assertTrue(cron, "il faut une action planifiée pour la sonde")
        run = self.env["bf.automation.run"].create({
            "automation_nom": "Sonde", "model_name": "ir.cron",
        })
        sort = self.env["bf.automation.outcome"].create({
            "run_id": run.id, "res_id": cron.id, "verdict": "ecartee",
            "motif": "post_domain",
        })
        lecteur = new_test_user(
            self.env, login="bfa_lecteur_masque",
            groups="base.group_user,bf_automation.group_lecteur",
        )
        self.env.flush_all()
        self.env.invalidate_all()

        nom = self.env["bf.automation.outcome"].with_user(lecteur).browse(
            sort.id).nom_enregistrement
        self.assertIn(
            "non accessible", nom,
            "le journal a nommé un dossier hors des droits du lecteur : %r" % nom,
        )
        self.assertNotIn(cron.display_name, nom)

    def test_un_dossier_interdit_ne_masque_pas_les_autres_noms(self):
        """Ce que `_filtered_access` achète vraiment, et rien d'autre.

        La mutation qui le retire a d'abord SURVÉCU, et c'était instructif :
        sans lui il n'y a pas de fuite, parce que le `except` du compute avale
        l'`AccessError` et tout le lot retombe sur « non accessible ». Il y a
        une PERTE. Un seul dossier interdit dans le lot fait disparaître le nom
        de tous les autres, y compris ceux que la personne a le droit de voir.

        C'est donc le tri enregistrement par enregistrement qu'il faut prouver,
        pas l'absence de fuite. Le premier test écrit visait la mauvaise
        propriété et passait dans les deux cas.
        """
        from odoo.tests import new_test_user

        # ⚠️ L'ordre des identifiants décide de ce qu'on mesure. Le compute
        # parcourt `browse(sorted(ids))` et remplit son dictionnaire au fur et
        # à mesure : sans le filtre, l'`AccessError` n'interrompt que la SUITE
        # du parcours. Le dossier interdit doit donc venir en PREMIER, sinon la
        # perte ne se produit pas et le test passe dans les deux cas. C'est
        # exactement l'erreur que la première version de ce test faisait.
        cache = self.env["res.partner"].create({"name": "Dossier caché"})
        visible = self.env["res.partner"].create({"name": "Dossier visible"})
        self.assertLess(cache.id, visible.id)
        self.env["ir.rule"].create({
            "name": "QA : masquer un dossier",
            "model_id": self.modele_partenaire.id,
            "groups": [(6, 0, [self.env.ref("base.group_user").id])],
            "domain_force": "[('id', '!=', %s)]" % cache.id,
            "perm_read": True,
        })
        run = self.env["bf.automation.run"].create({
            "automation_nom": "Sonde", "model_name": "res.partner",
        })
        sorts = self.env["bf.automation.outcome"].create([
            {"run_id": run.id, "res_id": visible.id, "verdict": "ecartee",
             "motif": "post_domain"},
            {"run_id": run.id, "res_id": cache.id, "verdict": "ecartee",
             "motif": "post_domain"},
        ])
        lecteur = new_test_user(
            self.env, login="bfa_lecteur_lot",
            groups="base.group_user,bf_automation.group_lecteur",
        )
        self.env.flush_all()
        self.env.invalidate_all()

        noms = {
            o.res_id: o.nom_enregistrement
            for o in self.env["bf.automation.outcome"].with_user(lecteur).browse(sorts.ids)
        }
        self.assertIn(
            "Dossier visible", noms[visible.id],
            "un dossier interdit dans le lot a masqué le nom d'un dossier autorisé",
        )
        self.assertIn("non accessible", noms[cache.id])
        self.assertNotIn("Dossier caché", noms[cache.id])

    def test_dossier_disparu_se_lit_proprement(self):
        partenaire = self.env["res.partner"].create({"name": "Éphémère", "ref": "AUTRE"})
        res_id = partenaire.id
        sorts = self.runs(self.regle).outcome_ids.filtered(lambda o: o.res_id == res_id)
        self.assertTrue(sorts)
        partenaire.unlink()
        sorts.invalidate_recordset(["nom_enregistrement"])
        self.assertIn(str(res_id), sorts[0].nom_enregistrement)
