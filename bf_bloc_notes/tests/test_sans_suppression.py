"""18.0.4.6.7 : une note s'ARCHIVE, elle ne se supprime plus.

Un usager ne supprime plus aucune note, pas
meme la sienne ; il l'archive. L'administration (`base.group_system`) garde la
suppression, pour une demande de retrait de renseignements personnels, et doit
pouvoir effacer la note de n'importe qui.

Chaque essai ROUGIT sur la 4.6.6 (mesure au banc) :
- l'usager supprimait sa propre note ;
- la carte et le menu Action lui offraient « Delete » ;
- l'administrateur ne tenait l'effacement d'autrui que par
  `bf_note_rule_admin`, une regle nee `noupdate` qu'aucune montee ne remet si
  on l'a changee en base. L'essai la neutralise, comme une base qui aurait
  derive.
"""
import base64

from lxml import etree
from odoo.exceptions import AccessError
from odoo.tests import new_test_user, tagged
from odoo.tests.common import TransactionCase

G = "base.group_user,project.group_project_user"


@tagged("post_install", "-at_install", "sans_suppression")
class TestSansSuppression(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.alice = new_test_user(cls.env, login="sansdel_alice", groups=G)
        cls.bruno = new_test_user(cls.env, login="sansdel_bruno", groups=G)
        cls.patron = new_test_user(cls.env, login="sansdel_patron",
                                   groups=G + ",base.group_system")

    def _note_d_alice(self, nom="NOTE-ALICE-SANSDEL"):
        return self.env["bf.note"].with_user(self.alice).create({
            "name": nom, "body": "<p>le corps d'Alice</p>"})

    def _existe(self, note):
        self.env.invalidate_all()
        return bool(self.env["bf.note"].sudo().with_context(
            active_test=False).search([("id", "=", note.id)]))

    def _racine(self, usager, xmlid):
        vue = self.env.ref(xmlid)
        self.env.invalidate_all()
        res = self.env["bf.note"].with_user(usager).get_views([(vue.id, vue.type)])
        return etree.fromstring(res["views"][vue.type]["arch"])

    # ------------------------------------------------------------------
    def test_l_usager_ne_supprime_pas_sa_propre_note(self):
        note = self._note_d_alice()
        with self.assertRaises(AccessError):
            with self.env.cr.savepoint():
                self.env.invalidate_all()
                self.env["bf.note"].with_user(self.alice).browse(note.id).unlink()
        self.assertTrue(self._existe(note), "la note d'Alice est toujours la")
        self.assertFalse(self.env["bf.note"].with_user(self.alice).has_access("unlink"))

    def test_l_usager_archive_au_lieu_de_supprimer(self):
        """L'archivage reste ouvert par les trois chemins (ORM de la carte et
        de la fiche, geste de l'API mobile, de la page /notes et du widget de
        bureau), et il est le SEUL retrait offert a l'ecran."""
        Note = self.env["bf.note"].with_user(self.alice)
        note = self._note_d_alice()
        # Carte et fiche : `toggle_active`.
        Note.browse(note.id).toggle_active()
        self.assertFalse(note.active)
        Note.browse(note.id).toggle_active()
        self.assertTrue(note.active)
        # API mobile, page /notes, widget de bureau : `{"action": "archive"}`.
        Note.browse(note.id)._mobile_action("archive")
        self.assertFalse(note.active)
        Note.browse(note.id)._mobile_action("unarchive")
        self.assertTrue(note.active)
        # A l'ecran : « Archive » s'offre, « Delete » non.
        carte = self._racine(self.alice, "bf_bloc_notes.bf_note_view_kanban")
        self.assertTrue(carte.xpath("//a[@name='toggle_active']"))
        self.assertEqual(carte.get("delete"), "False",
                         "la carte d'un usager n'offre pas « Delete »")

    def test_la_suppression_ne_s_offre_qu_a_l_administration(self):
        """Carte, fiche et liste : Odoo pose `delete="False"` sur la vue quand
        l'ACL refuse `unlink`, ce qui retire « Delete » de la carte
        (`widget.deletable`) et du menu Action."""
        for xmlid in ("bf_bloc_notes.bf_note_view_kanban",
                      "bf_bloc_notes.bf_note_view_form",
                      "bf_bloc_notes.bf_note_view_list"):
            with self.subTest(vue=xmlid):
                self.assertEqual(self._racine(self.alice, xmlid).get("delete"), "False")
                self.assertNotEqual(self._racine(self.patron, xmlid).get("delete"), "False")

    def test_l_administrateur_supprime_la_note_d_autrui(self):
        """Avec ce qui l'accompagne (partage, piece jointe), et meme si la
        regle `noupdate` `bf_note_rule_admin` a derive en base."""
        note = self._note_d_alice()
        self.env["bf.note.share"].with_user(self.alice).create({
            "note_id": note.id, "kind": "user", "user_id": self.bruno.id, "can_write": True})
        piece = self.env["ir.attachment"].with_user(self.alice).create({
            "name": "piece.txt", "datas": base64.b64encode(b"x"),
            "res_model": "bf.note", "res_id": note.id})
        # Une base ou la regle d'administration a ete desactivee a la main.
        self.env.ref("bf_bloc_notes.bf_note_rule_admin").sudo().active = False
        self.env.invalidate_all()
        self.env["bf.note"].with_user(self.patron).browse(note.id).unlink()
        self.assertFalse(self._existe(note))
        self.assertFalse(self.env["bf.note.share"].sudo().search([("note_id", "=", note.id)]))
        self.assertFalse(piece.sudo().exists(), "la piece jointe doit partir avec la note")
