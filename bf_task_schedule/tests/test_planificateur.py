# -*- coding: utf-8 -*-
"""Essais du moteur, sans base de données.

Chaque essai éprouve un piège relevé pendant la conception du module, pas
une idée : l'heure qui dérive au changement d'heure, le fuseau du lecteur qui
change la date, le calendrier vide qui fait boucler la marche, le cycle que
personne ne garde quand la hiérarchie se mêle aux dépendances.
"""
from datetime import datetime, timedelta

import pytz

from odoo.tests import TransactionCase, tagged

from ..models.planificateur import (JOURS_GARDE, PlanificationImpossible,
                                    chemin_critique, chemin_le_plus_tendu,
                                    decaler, marge, ordonner)

TORONTO = pytz.timezone("America/Toronto")
AUCKLAND = pytz.timezone("Pacific/Auckland")


@tagged("post_install", "-at_install")
class TestPlanificateur(TransactionCase):

    def _utc(self, *args):
        return datetime(*args)

    # ------------------------------------------------------------ décalages
    def test_jours_civils(self):
        base = self._utc(2026, 9, 21, 20, 0)          # lundi 16 h à Toronto
        self.assertEqual(decaler(base, 3, "days", TORONTO),
                         self._utc(2026, 9, 24, 20, 0))

    def test_semaines_et_mois(self):
        base = self._utc(2026, 9, 21, 20, 0)
        self.assertEqual(decaler(base, 2, "weeks", TORONTO),
                         self._utc(2026, 10, 5, 20, 0))
        self.assertEqual(decaler(base, 1, "months", TORONTO),
                         self._utc(2026, 10, 21, 20, 0))

    def test_decalage_negatif(self):
        base = self._utc(2026, 9, 21, 20, 0)
        self.assertEqual(decaler(base, -1, "days", TORONTO),
                         self._utc(2026, 9, 20, 20, 0))

    def test_zero_ne_bouge_pas(self):
        base = self._utc(2026, 9, 21, 20, 0)
        self.assertEqual(decaler(base, 0, "work_days", TORONTO), base)

    def test_jours_ouvrables_sautent_la_fin_de_semaine(self):
        """Vendredi 16 h à Toronto, plus un jour ouvrable, tombe lundi."""
        vendredi = self._utc(2026, 9, 18, 20, 0)
        self.assertEqual(decaler(vendredi, 1, "work_days", TORONTO),
                         self._utc(2026, 9, 21, 20, 0))

    def test_jours_ouvrables_a_rebours(self):
        lundi = self._utc(2026, 9, 21, 20, 0)
        self.assertEqual(decaler(lundi, -1, "work_days", TORONTO),
                         self._utc(2026, 9, 18, 20, 0))

    # ------------------------------------------------------- l'heure locale
    def test_l_heure_locale_survit_au_changement_d_heure(self):
        """🔴 Ajouter 72 heures ferait glisser l'échéance d'une heure.

        Le 2026-03-08, Toronto passe à l'heure avancée. Une échéance de 16 h le
        2026-03-05 décalée de 7 jours doit rester à 16 h locale, donc changer
        d'une heure en UTC.
        """
        base = TORONTO.localize(datetime(2026, 3, 5, 16, 0)).astimezone(pytz.utc) \
            .replace(tzinfo=None)
        obtenu = decaler(base, 7, "days", TORONTO)
        local = pytz.utc.localize(obtenu).astimezone(TORONTO)
        self.assertEqual(local.hour, 16)
        self.assertEqual(local.date(), datetime(2026, 3, 12).date())
        self.assertNotEqual(obtenu - base, timedelta(days=7),
                            "l'écart en UTC doit être de 7 jours moins une heure")

    def test_le_fuseau_change_le_resultat(self):
        """🔴 Le fuseau du LECTEUR ne doit pas décider : ici on prouve pourquoi.

        2026-03-14 02:00 UTC, c'est vendredi 22 h à Toronto et samedi 15 h à
        Auckland. Un jour ouvrable plus tard, ce n'est pas le même instant.
        """
        base = self._utc(2026, 3, 14, 2, 0)
        toronto = decaler(base, 1, "work_days", TORONTO)
        auckland = decaler(base, 1, "work_days", AUCKLAND)
        self.assertNotEqual(toronto, auckland)
        self.assertEqual(pytz.utc.localize(toronto).astimezone(TORONTO).date(),
                         datetime(2026, 3, 16).date())
        self.assertEqual(pytz.utc.localize(auckland).astimezone(AUCKLAND).date(),
                         datetime(2026, 3, 16).date())

    # ------------------------------------------------------------- refus nets
    def test_sans_date_de_depart(self):
        with self.assertRaises(PlanificationImpossible):
            decaler(None, 1, "days", TORONTO)

    def test_unite_inconnue(self):
        with self.assertRaises(PlanificationImpossible):
            decaler(self._utc(2026, 9, 21, 20, 0), 1, "lunes", TORONTO)

    def test_calendrier_sans_jour_ouvrable_ne_boucle_pas(self):
        """🔴 Sans cette garde, la marche rendait une date dix ans plus loin."""

        class CalendrierMort:
            def _works_on_date(self, jour):
                return False

        with self.assertRaises(PlanificationImpossible):
            decaler(self._utc(2026, 9, 21, 20, 0), 1, "work_days", TORONTO,
                    CalendrierMort())

    def test_la_garde_est_bornee(self):
        self.assertEqual(JOURS_GARDE, 3650)

    # ------------------------------------------------------------ topologie
    def test_ordre_topologique(self):
        ordre, bloques = ordonner({1, 2, 3}, [(1, 2), (2, 3)])
        self.assertEqual(ordre, [1, 2, 3])
        self.assertFalse(bloques)

    def test_un_cycle_sort_en_bloque(self):
        ordre, bloques = ordonner({1, 2}, [(1, 2), (2, 1)])
        self.assertFalse(ordre)
        self.assertEqual(set(bloques), {1, 2})

    def test_une_arete_hors_ensemble_est_ignoree(self):
        ordre, bloques = ordonner({1, 2}, [(9, 1), (1, 2)])
        self.assertEqual(ordre, [1, 2])
        self.assertFalse(bloques)

    # --------------------------------------------------------------- marges
    def test_marge(self):
        self.assertEqual(marge(self._utc(2026, 9, 21), self._utc(2026, 9, 24)), 3)
        self.assertEqual(marge(self._utc(2026, 9, 24), self._utc(2026, 9, 21)), -3)
        self.assertIsNone(marge(None, self._utc(2026, 9, 21)))

    def test_chemin_le_plus_tendu(self):
        """Deux chaînes : celle qui a la plus petite marge doit sortir."""
        echeances = {
            1: self._utc(2026, 9, 1), 2: self._utc(2026, 9, 2),   # marge 1
            3: self._utc(2026, 9, 1), 4: self._utc(2026, 9, 20),  # marge 19
        }
        chaine, tension = chemin_le_plus_tendu({1, 2, 3, 4}, [(1, 2), (3, 4)], echeances)
        self.assertEqual(chaine, [1, 2])
        self.assertEqual(tension, 1)

    def test_le_chemin_le_plus_tendu_prefere_la_plus_longue_a_tension_egale(self):
        echeances = {n: self._utc(2026, 9, n) for n in range(1, 6)}
        chaine, tension = chemin_le_plus_tendu(
            {1, 2, 3, 4, 5}, [(1, 2), (2, 3), (4, 5)], echeances)
        self.assertEqual(tension, 1)
        self.assertEqual(chaine, [1, 2, 3])

    def test_sans_echeance_le_chemin_tendu_ne_dit_rien(self):
        chaine, tension = chemin_le_plus_tendu({1, 2}, [(1, 2)], {1: None, 2: None})
        self.assertEqual(chaine, [])
        self.assertIsNone(tension)

    # ------------------------------------------------------ chemin critique
    def test_le_chemin_critique_refuse_sans_debut(self):
        chaine, motif = chemin_critique({1, 2}, [(1, 2)],
                                        {1: None, 2: None},
                                        {1: self._utc(2026, 9, 2), 2: self._utc(2026, 9, 3)})
        self.assertEqual(chaine, [])
        self.assertIn("début planifié", motif)

    def test_le_chemin_critique_d_un_reseau_vide(self):
        """1.0.1 : ValueError sur `max()`, donc relevé en erreur sur tout projet
        sans dépendance quand le début planifié existe (BF, avec bf_gantt)."""
        chaine, motif = chemin_critique(set(), [], {}, {})
        self.assertEqual(chaine, [])
        self.assertIn("réseau", motif)

    def test_le_chemin_critique_avec_des_durees(self):
        """Deux branches, une seule est critique : celle qui commande la fin."""
        debuts = {1: self._utc(2026, 9, 1), 2: self._utc(2026, 9, 3),
                  3: self._utc(2026, 9, 3)}
        fins = {1: self._utc(2026, 9, 3), 2: self._utc(2026, 9, 10),
                3: self._utc(2026, 9, 4)}
        critiques, motif = chemin_critique({1, 2, 3}, [(1, 2), (1, 3)], debuts, fins)
        self.assertIsNone(motif)
        self.assertIn(1, critiques)
        self.assertIn(2, critiques)
        self.assertNotIn(3, critiques)

    def test_le_chemin_critique_refuse_un_cycle(self):
        debuts = {1: self._utc(2026, 9, 1), 2: self._utc(2026, 9, 2)}
        fins = {1: self._utc(2026, 9, 2), 2: self._utc(2026, 9, 3)}
        chaine, motif = chemin_critique({1, 2}, [(1, 2), (2, 1)], debuts, fins)
        self.assertEqual(chaine, [])
        self.assertIn("cycle", motif)
