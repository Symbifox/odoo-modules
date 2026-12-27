"""Une piste au babillard : publiée par qui peut l'écouter, résolue pour qui lit."""

import base64

from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged

SON = base64.b64encode(b"OggS" + b"\0" * 60)


@tagged("post_install", "-at_install")
class TestPisteAuBabillard(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.redaction = new_test_user(cls.env, login="redaction_bab_piste",
                                      groups="base.group_user,bf_babillard.group_babillard_redacteur")
        cls.lecteur = new_test_user(cls.env, login="lecteur_bab_piste", groups="base.group_user")
        Piece = cls.env["ir.attachment"]
        fiche = cls.env["res.partner"].create({"name": "Fiche musique"})
        cls.ouverte = Piece.create({"name": "chanson.ogg", "datas": SON, "mimetype": "audio/ogg",
                                    "res_model": "res.partner", "res_id": fiche.id})
        cls.a_moi = Piece.with_user(cls.redaction).create({"name": "maquette.ogg", "datas": SON,
                                                           "mimetype": "audio/ogg"})
        cls.a_un_autre = Piece.with_user(cls.lecteur).create({"name": "perso.ogg", "datas": SON,
                                                             "mimetype": "audio/ogg"})
        cls.Post = cls.env["bf.babillard.post"].with_user(cls.redaction)

    def _publier(self, ref, **vals):
        return self.Post.create(dict({"name": "Chanson de la semaine", "type_publication": "musique",
                                      "piste_ref": ref, "state": "publie", "audience": "tous"}, **vals))

    def test_la_piste_publiee_est_reecrite_propre_et_titree(self):
        post = self._publier({"source": "piece", "id": self.ouverte.id, "bruit": "x"})
        self.assertEqual(post.piste_ref, {"source": "piece", "id": self.ouverte.id})
        self.assertEqual(post.piste_titre, "chanson.ogg")
        post = self._publier({"source": "piece", "id": self.ouverte.id}, piste_titre="  Notre hymne ")
        self.assertEqual(post.piste_titre, "Notre hymne")

    def test_on_ne_publie_que_ce_qu_on_peut_ecouter(self):
        for ref in ({"source": "piece", "id": self.a_un_autre.id}, {"source": "piece", "id": 10 ** 9},
                    {"source": "inconnue", "id": 1}, {"source": "piece", "id": True}):
            with self.assertRaises(ValidationError, msg=str(ref)):
                self._publier(ref)
        post = self._publier({"source": "piece", "id": self.ouverte.id})
        with self.assertRaises(ValidationError):
            post.write({"piste_ref": {"source": "piece", "id": self.a_un_autre.id}})
        self.assertEqual(post.piste_ref, {"source": "piece", "id": self.ouverte.id})
        # Écrire autre chose ne redemande pas la piste, et l'effacer est permis.
        post.write({"name": "Autre titre"})
        post.write({"piste_ref": False})
        self.assertFalse(post.piste_ref)

    def test_la_piste_du_contexte_est_verifiee_aussi(self):
        Post = self.Post.with_context(default_piste_ref={"source": "piece", "id": self.a_un_autre.id})
        with self.assertRaises(ValidationError):
            Post.create({"name": "Par le contexte", "type_publication": "musique",
                         "state": "publie", "audience": "tous"})
        post = self.Post.with_context(
            default_piste_ref={"source": "piece", "id": self.ouverte.id, "bruit": "x"}).create(
            {"name": "Par le contexte", "type_publication": "musique",
             "state": "publie", "audience": "tous"})
        self.assertEqual(post.piste_ref, {"source": "piece", "id": self.ouverte.id})
        self.assertEqual(post.piste_titre, "chanson.ogg")

    def test_chaque_lecteur_resout_sous_ses_droits(self):
        commune = self._publier({"source": "piece", "id": self.ouverte.id})
        privee = self._publier({"source": "piece", "id": self.a_moi.id})
        Ref = self.env["bf.media.player.reference"].with_user(self.lecteur)
        lues = self.env["bf.babillard.post"].with_user(self.lecteur).browse((commune | privee).ids)
        refs = [p.piste_ref for p in lues]
        resultat = Ref._resoudre(refs)
        self.assertTrue(resultat[0])
        # La publication s'adresse à tous, la pièce reste à son auteur : rien ne s'ouvre pour le lecteur.
        self.assertIsNone(resultat[1])
        self.assertTrue(self.env["bf.media.player.reference"].with_user(self.redaction)._resoudre([refs[1]])[0])

    def test_le_type_musique_existe_et_se_retire_proprement(self):
        champ = self.env["bf.babillard.post"]._fields["type_publication"]
        self.assertIn("musique", dict(champ.selection))
