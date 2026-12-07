# -*- coding: utf-8 -*-
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import tagged

from .commun import CasPlan


@tagged("post_install", "-at_install")
class TestEdition(CasPlan):

    def test_deplacer_cale_sur_la_grille(self):
        d = self.plan.deplacer("element", self.poste.id, 212.0, 137.0)
        self.assertEqual((self.poste.x, self.poste.y), (200.0, 125.0))
        self.assertIn("elements", d)

    def test_deplacer_reste_dans_le_plan(self):
        self.plan.deplacer("element", self.poste.id, 5000.0, -300.0)
        self.assertEqual(self.poste.x, 1000.0 - 160.0)
        self.assertEqual(self.poste.y, 0.0)

    def test_deplacer_une_zone(self):
        self.plan.deplacer("zone", self.z_tech.id, 300.0, 300.0)
        self.assertEqual((self.z_tech.x, self.z_tech.y), (300.0, 300.0))
        # le local est parti : le commutateur n'est plus dans aucune zone
        self.assertFalse(self.commutateur.zone_id)

    def test_redimensionner(self):
        self.plan.redimensionner("zone", self.z_tech.id, 207.0, 5.0)
        self.assertEqual((self.z_tech.w, self.z_tech.h), (200.0, 25.0))
        # jamais au-delà du bord droit
        self.plan.redimensionner("zone", self.z_tech.id, 9000.0, 300.0)
        self.assertEqual(self.z_tech.w, 400.0)

    def test_tourner(self):
        self.plan.tourner(self.poste.id)
        self.assertEqual(self.poste.rotation, "90")
        with self.assertRaises(UserError):
            self.plan.tourner(self.z_tech.id)  # une zone n'est pas un élément

    def test_poser_un_element_centre(self):
        d = self.plan.poser("element", "imprimante", 500.0, 400.0)
        neuf = self.Element.browse(d["neuf"]["id"])
        self.assertEqual(d["neuf"]["sorte"], "element")
        self.assertEqual(neuf.genre, "imprimante")
        # 60 × 60 centré sur (500, 400) → coin (470, 370), calé → (475, 375)
        self.assertEqual((neuf.x, neuf.y), (475.0, 375.0))
        self.assertEqual(neuf.name, "Printer 1")
        self.assertEqual(neuf.zone_id, self.z_ouvert)

    def test_poser_une_zone(self):
        d = self.plan.poser("zone", "reunion", 800.0, 600.0)
        neuf = self.Zone.browse(d["neuf"]["id"])
        self.assertEqual(neuf.genre, "reunion")
        self.assertEqual(neuf.name, "Meeting room 1")
        # 400 × 300 centré sur (800, 600) : coin (600, 450), qui déborde à
        # droite et se trouve ramené au bord
        self.assertEqual((neuf.x, neuf.y), (600.0, 450.0))

    def test_poser_dit_pourquoi_il_a_rogne_la_taille_par_defaut(self):
        """L'éditeur bornait la taille par défaut d'une nature plus grande que
        le plan sans rien en dire : un mur de rayonnage de 300 cm devenait un
        mur de 200 cm, et le plan n'en gardait aucune trace."""
        etroit = self.Plan.create({"name": "Dépanneur", "largeur": 200.0,
                                   "profondeur": 200.0, "pas": 25.0})
        avant = len(etroit.message_ids)
        d = etroit.poser("element", "mur", 100.0, 100.0)
        neuf = self.Element.browse(d["neuf"]["id"])
        self.assertEqual((neuf.w, neuf.h), (200.0, 45.0))
        self.assertEqual(len(etroit.message_ids), avant + 1)
        note = etroit.message_ids[0].body
        # « 300 × 45 cm » et « ne tient pas » ne peuvent venir que de la note :
        # ni l'étiquette (« Mur de rayonnage 1 ») ni la taille posée ne les portent.
        self.assertIn("300 × 45 cm", note)
        self.assertIn("does not fit in this plan", note)
        # Une nature qui tient dans le plan ne consigne rien.
        avant = len(etroit.message_ids)
        etroit.poser("element", "imprimante", 100.0, 100.0)
        self.assertEqual(len(etroit.message_ids), avant)

    def test_poser_une_zone_dit_vrai_sur_la_taille_qu_il_a_rognee(self):
        """Le journal de pose criait aussi sur les ZONES, et attribuait à la
        nature posée un 400 × 300 qui n'est pas le sien — c'est celui de l'éditeur, le
        même pour les dix natures de zone, alors que la table des éléments porte bien la
        taille de chacun. Aucun essai ne couvrait cette branche : elle doit
        dire vrai."""
        etroit = self.Plan.create({"name": "Dépanneur", "largeur": 200.0,
                                   "profondeur": 200.0, "pas": 25.0})
        avant = len(etroit.message_ids)
        d = etroit.poser("zone", "bureau", 100.0, 100.0)
        neuve = self.Zone.browse(d["neuf"]["id"])
        self.assertEqual((neuve.w, neuve.h), (200.0, 200.0),
                         "la zone est bien rognée : il y a donc quelque chose à dire")
        self.assertEqual(len(etroit.message_ids), avant + 1)
        note = etroit.message_ids[0].body
        self.assertIn("400 × 300 cm", note)
        self.assertIn("does not fit in this plan", note)
        # 🔴 La phrase ne doit pas faire de ce 400 × 300 la taille de « Bureau fermé ».
        self.assertIn("the same one for all ten types", note)
        self.assertNotIn("the default size of", note)
        # Une zone qui tient dans le plan ne consigne rien (le message ne crie pas à faux).
        avant = len(self.plan.message_ids)
        self.plan.poser("zone", "reunion", 500.0, 400.0)
        self.assertEqual(len(self.plan.message_ids), avant)

    def test_poser_ne_crie_pas_rogne_sur_une_forme_qu_il_a_agrandie(self):
        """`_borner` fait DEUX choses : il rogne ce qui dépasse du plan, et il
        AGRANDIT au pas de la grille ce qui est plus petit qu'un carreau
        (`min(max(w, pas), largeur)`). Le journal ne parle que du premier cas :
        d'où le `<` STRICT de la condition, et non un `!=`. Quatre natures du
        catalogue passent sous le pas par défaut de 25 cm — « Prise réseau »
        (15 × 15), « Téléphone » et « Caméra » (20 × 20) par leurs deux côtés,
        « Écran mural » (120 × 15) par sa seule hauteur : les poser sur un plan
        ordinaire les AGRANDIT, et crier « ne tient pas dans ce plan » sur une
        forme qu'on vient de grossir serait faux pour qui lit ce
        journal. Témoin discriminant en 3 : sur le MÊME plan, une
        forme vraiment rognée consigne bien, sinon un journal muet par accident
        passerait pour un succès."""
        etroit = self.Plan.create({"name": "Dépanneur", "largeur": 200.0,
                                   "profondeur": 200.0, "pas": 25.0})
        # 1. Les deux côtés agrandis : 15 × 15 → 25 × 25, et le plan se taît.
        avant = len(etroit.message_ids)
        d = etroit.poser("element", "prise", 100.0, 100.0)
        prise = self.Element.browse(d["neuf"]["id"])
        self.assertEqual((prise.w, prise.h), (25.0, 25.0),
                         "la prise est bien AGRANDIE au pas de la grille")
        self.assertEqual(len(etroit.message_ids), avant,
                         "une forme agrandie n'est pas une forme rognée : rien à consigner")
        # 2. Un seul côté agrandi, l'autre intact : 120 × 15 → 120 × 25.
        avant = len(etroit.message_ids)
        d = etroit.poser("element", "ecran", 100.0, 100.0)
        ecran = self.Element.browse(d["neuf"]["id"])
        self.assertEqual((ecran.w, ecran.h), (120.0, 25.0),
                         "la hauteur est montée au pas, la largeur tient telle quelle")
        self.assertEqual(len(etroit.message_ids), avant,
                         "un seul côté agrandi ne fait pas une forme rognée")
        # 3. Témoin discriminant : rognée pour de vrai, sur ce même plan.
        avant = len(etroit.message_ids)
        d = etroit.poser("element", "chambre_froide", 100.0, 100.0)
        froide = self.Element.browse(d["neuf"]["id"])
        self.assertEqual((froide.w, froide.h), (200.0, 150.0),
                         "240 cm de large ne tiennent pas dans 200 : la voilà rognée")
        self.assertEqual(len(etroit.message_ids), avant + 1)
        self.assertIn("does not fit in this plan", etroit.message_ids[0].body)

    def test_poser_numerote(self):
        self.plan.poser("element", "poste", 500.0, 300.0)
        d = self.plan.poser("element", "poste", 500.0, 600.0)
        self.assertEqual(self.Element.browse(d["neuf"]["id"]).name, "Workstation 3")

    def test_poser_ne_fait_pas_renaitre_un_nom(self):
        a = self.Element.browse(self.plan.poser("element", "poste", 500.0, 300.0)["neuf"]["id"])
        b = self.Element.browse(self.plan.poser("element", "poste", 500.0, 600.0)["neuf"]["id"])
        self.assertEqual((a.name, b.name), ("Workstation 2", "Workstation 3"))
        a.unlink()
        c = self.Element.browse(self.plan.poser("element", "poste", 500.0, 300.0)["neuf"]["id"])
        self.assertEqual(c.name, "Workstation 4")

    def test_coordonnees_invalides_refusees_lisiblement(self):
        with self.assertRaises(UserError):
            self.plan.deplacer("element", self.poste.id, "abc", 0)
        with self.assertRaises(UserError):
            self.plan.redimensionner("zone", self.z_tech.id, None, 10)
        with self.assertRaises(UserError):
            self.plan.poser("element", "poste", "x", 1)

    def test_poser_refuse_l_inconnu(self):
        with self.assertRaises(UserError):
            self.plan.poser("element", "licorne", 1, 1)
        with self.assertRaises(UserError):
            self.plan.poser("zone", "poste", 1, 1)
        with self.assertRaises(UserError):
            self.plan.poser("truc", "poste", 1, 1)

    def test_retirer_emporte_les_liens_et_le_dit(self):
        avant = len(self.plan.message_ids)
        self.plan.retirer("element", self.borne.id)
        self.assertFalse(self.borne.exists())
        self.assertFalse(self.lien.exists())
        self.assertEqual(len(self.plan.message_ids), avant + 1)
        self.assertIn("AP-01", self.plan.message_ids[0].body)

    def test_lier_et_delier(self):
        d = self.plan.lier(self.poste.id, self.commutateur.id, "fibre")
        self.assertEqual(len(d["liens"]), 2)
        lien = self.Lien.search([("src_id", "=", self.poste.id)])
        self.assertEqual(lien.genre, "fibre")
        d = self.plan.delier(lien.id)
        self.assertEqual(len(d["liens"]), 1)

    def test_lier_refuse_le_doublon_dans_les_deux_sens(self):
        with self.assertRaises(ValidationError):
            self.plan.lier(self.borne.id, self.commutateur.id)

    def test_lier_refuse_une_nature_inconnue(self):
        with self.assertRaises(UserError):
            self.plan.lier(self.poste.id, self.commutateur.id, "telepathie")

    def test_identifiant_invalide_refuse_lisiblement(self):
        with self.assertRaises(UserError):
            self.plan.deplacer("element", "abc", 0, 0)
        with self.assertRaises(UserError):
            self.plan.delier("abc")

    def test_lier_refuse_sur_soi(self):
        with self.assertRaises(ValidationError):
            self.plan.lier(self.borne.id, self.borne.id)

    def test_forme_d_un_autre_plan_refusee(self):
        autre = self.Plan.create({"name": "Ailleurs"})
        with self.assertRaises(UserError):
            autre.deplacer("element", self.poste.id, 0, 0)
        with self.assertRaises(UserError):
            autre.lier(self.poste.id, self.borne.id)
        with self.assertRaises(UserError):
            autre.delier(self.lien.id)

    def test_plan_fige_refuse(self):
        self.plan.action_figer()
        self.assertTrue(self.plan.verrouille)
        self.assertFalse(self.plan._modifiable())
        with self.assertRaises(UserError):
            self.plan.deplacer("element", self.poste.id, 0, 0)
        self.plan.action_rouvrir()
        self.assertTrue(self.plan._modifiable())
        self.plan.deplacer("element", self.poste.id, 0, 0)

    def test_plan_archive_refuse(self):
        self.plan.active = False
        with self.assertRaises(UserError):
            self.plan.poser("element", "poste", 1, 1)

    def test_lecteur_ne_dessine_pas(self):
        plan = self.plan.with_user(self.lecteur)
        self.assertFalse(plan._modifiable())
        with self.assertRaises(AccessError):
            plan.deplacer("element", self.poste.id, 0, 0)
        with self.assertRaises(AccessError):
            plan.poser("element", "poste", 1, 1)
