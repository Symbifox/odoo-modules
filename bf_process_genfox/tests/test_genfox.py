# -*- coding: utf-8 -*-
"""Le raffinage GenFox : la dépendance souple, et les gardes.

Ce module ne peut pas éprouver la passe elle-même — elle demande un pont qui
répond, donc un service. Ce qu'il éprouve est tout le reste, et c'est le
reste qui protège : à qui le bouton s'offre, quand il se retire, ce que le
lancement refuse, et le fait que le tracé ne bouge pas.
"""
import os
import tempfile

from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged

NIVEAU = {
    "title": "Vue d’ensemble", "level": "Niveau 1", "code": "d1",
    "bpmn_id": "d1", "pool": "Essai inc.",
    "col_w": 176.0, "row_h": 100.0, "lane_pad": 52.0,
    "lanes": [], "ext": [],
    "nodes": [
        {"id": "s", "kind": "start", "name": "Demande reçue", "col": 0, "row": 0},
        {"id": "t", "kind": "task", "name": "Traiter la demande", "col": 1, "row": 0},
        {"id": "e", "kind": "end", "name": "Demande classée", "col": 2, "row": 0},
    ],
    "flows": [{"src": "s", "tgt": "t"}, {"src": "t", "tgt": "e"}],
    "msgs": [],
}


@tagged("post_install", "-at_install")
class TestGenfoxCartographie(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.user.groups_id |= cls.env.ref(
            "bf_process.group_bf_process_manager")
        cls.carte = cls.env["bf.process"].create({
            "name": "Traiter une demande", "version": "1.0",
            "pool_name": NIVEAU["pool"]})
        cls.carte._charger_niveaux([dict(NIVEAU)])
        # une socket bidon, pointée par le paramètre système : c'est lui qui
        # fait foi, en test comme en production
        cls.socket = os.path.join(tempfile.mkdtemp(), "bridge.sock")
        cls.env["ir.config_parameter"].sudo().set_param(
            "bf_ai_bridge.socket", cls.socket)

    def _poser_socket(self):
        open(self.socket, "w").close()

    def _retirer_socket(self):
        if os.path.exists(self.socket):
            os.remove(self.socket)

    def _dispo(self):
        self.carte.invalidate_recordset(["genfox_available"])
        return self.carte.genfox_available

    # ------------------------------------------------- la dépendance souple
    def test_sans_socket_le_bouton_se_retire(self):
        """Mieux vaut pas de bouton qu'un bouton dont on sait qu'il échouera."""
        self._retirer_socket()
        self.assertFalse(self._dispo())

    def test_avec_socket_le_bouton_revient(self):
        """Le contrôle doit basculer dans les DEUX sens.

        Un indicateur qui répond toujours « non » passerait le test
        précédent sans rien prouver.
        """
        self._poser_socket()
        self.assertTrue(self._dispo())
        self._retirer_socket()
        self.assertFalse(self._dispo())

    def test_le_module_parent_ignore_genfox(self):
        """`bf_process` ne doit rien savoir de ce module.

        C'est ce qui rend la dépendance souple : sans GenFox sur
        l'instance, on n'installe pas ce module, et rien ne manque.
        """
        parent = self.env["ir.module.module"].search(
            [("name", "=", "bf_process")], limit=1)
        self.assertNotIn("bf_process_genfox", parent.dependencies_id.mapped("name"))
        self.assertNotIn("bf_ai_bridge", parent.dependencies_id.mapped("name"))

    def test_le_module_ne_s_installe_pas_tout_seul(self):
        """⚠️ `auto_install` embarquerait le module dans le `-u` d'un autre.

        Il se retrouverait installé sans que personne l'ait décidé, sans
        repli pris, et sans que son auteur soit là pour lire le journal.
        """
        moi = self.env["ir.module.module"].search(
            [("name", "=", "bf_process_genfox")], limit=1)
        self.assertFalse(moi.auto_install)

    # ------------------------------------------------------------- gardes
    def test_une_version_gelee_refuse(self):
        """Et elle refuse PAR LA BONNE GARDE.

        ⚠️ La première version de ce test n'attendait qu'un `UserError`.
        Elle passait au vert même en supprimant la garde, parce que le mixin
        de gel refusait l'écriture d'état plus loin dans la méthode : le
        test prouvait qu'il se passait quelque chose, pas que la garde
        marchait. Trouvé en la supprimant exprès. Le message est donc
        vérifié, et il dit au lecteur quoi faire.
        """
        self._poser_socket()
        self.carte.state = "valide"
        try:
            with self.assertRaises(UserError) as pris:
                self.carte.action_raffiner_genfox()
            self.assertIn("version validée", str(pris.exception))
            self.assertIn("Rouvrez-la", str(pris.exception))
        finally:
            self.carte.state = "brouillon"
            self._retirer_socket()

    def test_une_carte_sans_niveau_refuse(self):
        self._poser_socket()
        vide = self.env["bf.process"].create({
            "name": "Sans niveau", "version": "1.0", "pool_name": "X"})
        try:
            with self.assertRaises(UserError):
                vide.action_raffiner_genfox()
        finally:
            self._retirer_socket()

    def test_sans_socket_le_lancement_refuse_lisiblement(self):
        """Le bouton caché ne suffit pas : l'appel RPC reste joignable."""
        self._retirer_socket()
        with self.assertRaises(UserError):
            self.carte.action_raffiner_genfox()

    def test_un_non_gestionnaire_est_refuse(self):
        """Le pont lance `claude -p --dangerously-skip-permissions`.

        Cette garde est donc la seule : il n'y en a pas d'autre côté Claude.
        """
        self.env.user.groups_id -= self.env.ref(
            "bf_process.group_bf_process_manager")
        try:
            with self.assertRaises(UserError):
                self.carte.action_ouvrir_assistant_genfox()
        finally:
            self.env.user.groups_id |= self.env.ref(
                "bf_process.group_bf_process_manager")

    # ---------------------------------------------------------- l'empreinte
    def test_l_empreinte_ignore_la_prose(self):
        """La passe a le droit d'écrire la prose : elle ne doit pas la sceller."""
        avant = self.carte._genfox_empreinte_trace()
        self.env["bf.process.section"].create({
            "process_id": self.carte.id, "kind": "hypothese",
            "name": "Un seul couloir", "body": "<p>Une seule personne.</p>"})
        self.assertEqual(self.carte._genfox_empreinte_trace(), avant)

    def test_l_empreinte_voit_bouger_le_trace(self):
        """Et elle doit voir ce qu'elle est censée sceller.

        Une empreinte qui ne change jamais scelle un feu vert, pas un tracé.
        """
        avant = self.carte._genfox_empreinte_trace()
        noeud = self.carte.mapped("diagram_ids.node_ids").filtered(
            lambda n: n.code == "t")
        noeud.name = "Traiter la demande autrement"
        self.assertNotEqual(self.carte._genfox_empreinte_trace(), avant)
        noeud.name = "Traiter la demande"
        self.assertEqual(self.carte._genfox_empreinte_trace(), avant)

    def test_l_empreinte_voit_un_noeud_deplace(self):
        avant = self.carte._genfox_empreinte_trace()
        noeud = self.carte.mapped("diagram_ids.node_ids").filtered(
            lambda n: n.code == "t")
        noeud.col = noeud.col + 1
        self.assertNotEqual(self.carte._genfox_empreinte_trace(), avant)

    # ------------------------------------------------------------- l'état
    def test_l_etat_en_cours_se_perime(self):
        """Un pont tombé ne doit pas cacher le bouton pour toujours."""
        from datetime import timedelta
        from odoo import fields as of
        self.carte.set_genfox_state("queued", "Lancement")
        self.assertTrue(self.carte.genfox_pending)
        self.carte.genfox_date = of.Datetime.now() - timedelta(hours=3)
        self.carte.invalidate_recordset(["genfox_pending"])
        self.assertFalse(self.carte.genfox_pending)

    def test_un_etat_inconnu_est_refuse_sans_planter(self):
        """Le pont écrit cet état : il ne doit pas pouvoir écrire n'importe quoi."""
        self.assertFalse(self.carte.set_genfox_state("n_importe_quoi"))
        self.assertNotEqual(self.carte.genfox_state, "n_importe_quoi")

    def test_le_detail_d_etat_est_plafonne(self):
        """Il vient du pont, donc d'ailleurs."""
        self.carte.set_genfox_state("error", "x" * 5000)
        self.assertLessEqual(len(self.carte.genfox_message or ""), 500)
