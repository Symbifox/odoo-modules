"""Lu ou rangé AILLEURS : l'avis du téléphone part aussi.

Avant, seul un geste fait au téléphone effaçait son avis : un courriel lu au
bureau, par une règle ou dans un autre client gardait le sien dans la cloche.

Un `TransactionCase` ne valide jamais : l'envoi d'après la validation ne tourne
pas. Les essais lisent ce que la transaction a noté, puis jouent le rappel
d'après validation avec un fil factice, et la décision (`_bf_plan_effacement`)
sans réseau.
"""
from types import SimpleNamespace
from unittest.mock import patch

from odoo.tests import tagged

from odoo.addons.bf_email_management.models import bf_email_mobile as module
from odoo.addons.bf_email_management.models import push_transport

from .common import MobileApiCase


class _FilFactice:
    lances = []

    def __init__(self, target=None, args=(), daemon=None, **_kw):
        self.target, self.args = target, args

    def start(self):
        _FilFactice.lances.append(self)


@tagged("post_install", "-at_install")
class TestAvisLusAilleurs(MobileApiCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.account.writeback_archive = False
        # Fixé ici : une réplique neutralisée porte `0`, et l'essai ne suppose rien de la base.
        cls.env["ir.config_parameter"].sudo().set_param("bf_email.push_enabled", "1")
        cls.device.sudo().write({"push_endpoint": "https://ntfy.example.test/upEssai"})

    def setUp(self):
        super().setUp()
        self.env.cr.postcommit.clear()
        _FilFactice.lances = []
        reponse = SimpleNamespace(status_code=200)
        poster = patch.object(type(self.env["bf.email.unifiedpush"]), "_post",
                              return_value=reponse)
        self.postes = poster.start()
        self.addCleanup(poster.stop)
        # L'adresse de l'essai ne se résout pas : la garde anti-SSRF, éprouvée
        # ailleurs (test_webpush), est neutralisée pour ne pas dépendre du DNS.
        for mod in (push_transport, module):
            garde = patch.object(mod, "safe_push_endpoint", return_value=True)
            garde.start()
            self.addCleanup(garde.stop)

    def _notes(self):
        return self.env.cr.postcommit.data.get(module.AVIS_LUS_AILLEURS, {})

    def _travail(self):
        """Ce que le fil d'après validation recevrait."""
        with patch.object(module, "threading", SimpleNamespace(Thread=_FilFactice)):
            self.env.cr.postcommit.run()
        nos = [f for f in _FilFactice.lances
               if f.target == type(self.env["bf.email"])._bf_effacer_avis_lus_ailleurs]
        self.assertLessEqual(len(nos), 1, "un seul envoi par transaction")
        return nos[0].args[1] if nos else None

    def _plan(self, ids):
        return self.env["bf.email"]._bf_plan_effacement({self.owner.id: set(ids)})

    # ── Ce qui est noté ───────────────────────────────────────────────

    def test_lu_au_bureau_l_avis_part(self):
        self.inbound.with_user(self.owner).action_mark_read()
        self.assertEqual(self._notes(), {self.owner.id: {self.inbound.id}})
        self.assertEqual(self._travail(), {self.owner.id: {self.inbound.id}})

    def test_range_par_une_regle_ou_la_synchronisation(self):
        """Écrit en superutilisateur : le propriétaire reste celui de la ligne."""
        self.env["bf.email"].sudo().browse(self.with_attachment.id).write({"is_handled": True})
        self.assertEqual(self._notes(), {self.owner.id: {self.with_attachment.id}})

    def test_deux_lignes_un_seul_envoi(self):
        self.inbound.with_user(self.owner).action_mark_read()
        self.with_attachment.with_user(self.owner).action_archive()
        self.assertEqual(self._travail(),
                         {self.owner.id: {self.inbound.id, self.with_attachment.id}})

    def test_un_sortant_n_a_pas_d_avis(self):
        self.outbound.with_user(self.owner).write({"is_handled": True})
        self.assertEqual(self._notes(), {})

    def test_une_ligne_deja_lue_ne_repart_pas_a_la_reponse(self):
        self.inbound.with_user(self.owner).action_mark_read()
        self.env.cr.postcommit.clear()
        self.inbound.with_user(self.owner).action_mark_replied()
        self.assertEqual(self._notes(), {})

    def test_une_ligne_lue_puis_rangee_repart(self):
        """Lue sur un autre client, rangée ensuite au bureau : son avis part au rangement."""
        self.inbound.with_user(self.owner).action_mark_read()
        self.env.cr.postcommit.clear()
        self.inbound.with_user(self.owner).action_archive()
        self.assertEqual(self._notes(), {self.owner.id: {self.inbound.id}})

    def test_au_dela_de_48_heures_seul_le_vidage_compte(self):
        self.env.cr.execute("UPDATE bf_email SET create_date = now() - interval '3 days' WHERE id = %s",
                            [self.inbound.id])
        self.inbound.invalidate_recordset(["create_date"])
        self.inbound.with_user(self.owner).action_mark_read()
        self.assertEqual(self._notes(), {self.owner.id: set()})

    def test_poussee_eteinte_rien_n_est_lance(self):
        """Poussée éteinte : ni note, ni envoi d'après la validation."""
        self.env["ir.config_parameter"].sudo().set_param("bf_email.push_enabled", "0")
        self.inbound.with_user(self.owner).action_mark_read()
        self.assertEqual(self._notes(), {})
        self.assertIsNone(self._travail())

    # ── Le geste du téléphone n'est pas refait ────────────────────────

    def test_le_geste_du_telephone_n_est_pas_envoye_deux_fois(self):
        self.as_owner().mobile_mark_read([self.inbound.id], grouped=False)
        envoyes_par_le_geste = self.postes.call_count
        self.assertGreaterEqual(envoyes_par_le_geste, 1)
        self.assertEqual(self._travail(), {self.owner.id: set()})

    # ── La décision ───────────────────────────────────────────────────

    def test_boite_videe_tout_est_efface(self):
        """Plus aucun non-lu : `mail_clear_all`, qui prend aussi le résumé de synchronisation."""
        (self.inbound | self.with_attachment).with_user(self.owner).action_mark_read()
        plan = self._plan([self.inbound.id, self.with_attachment.id])
        self.assertEqual(len(plan), 1)
        self.assertEqual(plan[0][1], [{"type": "mail_clear_all"}])
        self.assertEqual([a[0] for a in plan[0][0]], [self.device.id])

    def test_reste_des_non_lus_un_avis_par_ligne(self):
        self.inbound.with_user(self.owner).action_mark_read()
        plan = self._plan([self.inbound.id])
        self.assertEqual(plan[0][1], [{"type": "mail_clear", "email_id": self.inbound.id}])

    def test_reste_des_non_lus_et_rien_de_recent_rien_ne_part(self):
        self.assertEqual(self._plan([]), [])

    def test_au_plus_dix_avis(self):
        ids = list(range(1000, 1025))
        plan = self._plan(ids)
        self.assertEqual(len(plan[0][1]), module.MAX_AVIS_EFFACES)
        self.assertEqual(plan[0][1][0]["email_id"], 1024)

    def test_sans_appareil_rien_ne_part(self):
        self.assertEqual(
            self.env["bf.email"]._bf_plan_effacement({self.stranger.id: {self.foreign.id}}), [])
