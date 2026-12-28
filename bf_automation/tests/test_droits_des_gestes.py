# -*- coding: utf-8 -*-
"""Who may apply, suspend, resume, or reload: the gestures that run as superuser.

`action_suspendre` and `action_reprendre` flip `base.automation.active` under
`sudo()`, because an Author holds no right on the engine itself. That makes the
caller's own right the only gate, and it has to be checked BEFORE the switch to
superuser: a public method is callable over RPC by anyone who can read the
record, whatever the form's buttons show. The rule an instance acts on is set
by `_appliquer` alone: an Author cannot point an instance at another rule.
"""
from unittest.mock import patch

from odoo.exceptions import AccessError
from odoo.tests import new_test_user, tagged

from ..models import catalogue as module_catalogue
from .test_catalogue import ENTREE_ECRITURE
from .test_gabarit import SocleGabarit


@tagged("post_install", "-at_install")
class TestDroitsDesGestes(SocleGabarit):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.lecteur = new_test_user(
            cls.env, login="lecteur_gestes",
            groups="base.group_user,bf_automation.group_lecteur")
        cls.auteur = new_test_user(
            cls.env, login="auteur_gestes",
            groups="base.group_user,bf_automation.group_auteur")
        cls.employe = new_test_user(
            cls.env, login="employe_gestes", groups="base.group_user")

    def recharger(self, Gabarit):
        """Reload a one-entry catalogue every base can hold: on a minimal
        install the shipped entries are all refused for a missing model."""
        with patch.object(module_catalogue, "CATALOGUE", [ENTREE_ECRITURE]):
            return Gabarit.charger_le_catalogue()

    def test_le_lecteur_lit_l_instance(self):
        """Witness: the refusals below come from the missing WRITE right, not
        from a reader who cannot even see the record."""
        instance = self.instancier()
        self.assertEqual(instance.with_user(self.lecteur).etat, "active")

    def test_le_lecteur_ne_suspend_pas(self):
        instance = self.instancier()
        with self.assertRaises(AccessError):
            instance.with_user(self.lecteur).action_suspendre()
        self.assertTrue(instance.automation_id.active)

    def test_le_lecteur_ne_reprend_pas(self):
        instance = self.instancier()
        instance.action_suspendre()
        with self.assertRaises(AccessError):
            instance.with_user(self.lecteur).action_reprendre()
        self.assertFalse(
            instance.automation_id.with_context(active_test=False).active)

    def test_l_auteur_suspend_et_reprend(self):
        instance = self.instancier()
        instance.with_user(self.auteur).action_suspendre()
        self.assertFalse(
            instance.automation_id.with_context(active_test=False).active)
        instance.with_user(self.auteur).action_reprendre()
        self.assertTrue(instance.automation_id.active)

    def test_le_lecteur_n_applique_pas(self):
        """A draft would go live, or a rule an administrator deleted come back."""
        instance = self.instancier(appliquer=False)
        with self.assertRaises(AccessError):
            instance.with_user(self.lecteur).action_appliquer()
        self.assertFalse(instance.automation_id)
        self.assertFalse(instance.applique)

    def test_l_auteur_applique(self):
        instance = self.instancier(appliquer=False)
        instance.with_user(self.auteur).action_appliquer()
        self.assertTrue(instance.automation_id.active)

    def test_l_auteur_ne_vise_pas_une_regle_a_la_creation(self):
        """Pointed at a rule it did not produce, the instance would let its
        Author suspend, rewrite or delete that rule as superuser."""
        autre = self.creer_regle()
        Instance = self.env["bf.automation.instance"].with_user(self.auteur)
        with self.assertRaises(AccessError):
            Instance.create({"template_id": self.gabarit.id, "automation_id": autre.id})
        with self.assertRaises(AccessError):
            Instance.create({"template_id": self.gabarit.id, "applique": True})

    def test_l_auteur_ne_vise_pas_une_regle_apres_coup(self):
        autre = self.creer_regle()
        instance = self.instancier(appliquer=False).with_user(self.auteur)
        with self.assertRaises(AccessError):
            instance.write({"automation_id": autre.id})
        with self.assertRaises(AccessError):
            instance.write({"applique": True})
        self.assertFalse(instance.automation_id)
        self.assertTrue(autre.exists())

    def test_un_employe_ne_recharge_pas_le_catalogue(self):
        """A catalogue entry an administrator removed would come back."""
        Gabarit = self.env["bf.automation.template"].with_context(active_test=False)
        code = ENTREE_ECRITURE["code"]
        self.assertFalse(Gabarit.search_count([("code", "=", code)]))
        with self.assertRaises(AccessError):
            self.recharger(Gabarit.with_user(self.employe))
        self.assertFalse(Gabarit.search_count([("code", "=", code)]))

    def test_l_administrateur_recharge_le_catalogue(self):
        Gabarit = self.env["bf.automation.template"].with_context(active_test=False)
        code = ENTREE_ECRITURE["code"]
        admin = new_test_user(self.env, login="admin_gestes",
                              groups="base.group_user,base.group_system")
        self.recharger(Gabarit.with_user(admin))
        self.assertEqual(Gabarit.search_count([("code", "=", code)]), 1)
