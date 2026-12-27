"""Un nouvel épisode se publie au babillard, pour l'audience du balado."""

import base64

from odoo.tests import TransactionCase, new_test_user, tagged

SON = base64.b64encode(b"OggS" + b"\0" * 200)


@tagged("post_install", "-at_install")
class TestEpisodeAuBabillard(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.hote = new_test_user(cls.env, login="bab_balado_hote",
                                 groups="base.group_user,bf_babillard.group_babillard_redacteur")
        cls.groupe = cls.env["res.groups"].create({"name": "Équipe (essai balado babillard)"})
        cls.Balado = cls.env["bf.media.podcast"].with_user(cls.hote)
        cls.Post = cls.env["bf.babillard.post"].sudo()

    def _episode(self, balado, nom="Un"):
        return self.env["bf.media.podcast.episode"].with_user(self.hote).create(
            {"podcast_id": balado.id, "name": nom, "fichier": SON, "fichier_nom": f"{nom}.ogg"})

    def _carte(self, episode):
        return self.Post.search([("source_model", "=", "bf.media.podcast.episode"),
                                 ("source_res_id", "=", episode.id)])

    def test_un_episode_pour_toute_la_societe(self):
        ep = self._episode(self.Balado.create({"name": "Le balado", "partage_societe": True}))
        carte = self._carte(ep)
        self.assertEqual(len(carte), 1)
        self.assertEqual((carte.type_publication, carte.audience, carte.state), ("musique", "tous", "publie"))
        self.assertEqual(carte.piste_ref, {"source": "episode", "id": ep.id})
        self.assertEqual(carte.name, "Le balado : Un")
        self.assertEqual(carte.piste_titre, "Un")
        # Idempotent : la même source ne fait pas deux cartes.
        ep._annoncer_au_babillard()
        self.assertEqual(len(self._carte(ep)), 1)

    def test_un_episode_pour_des_groupes(self):
        ep = self._episode(self.Balado.create({"name": "Groupes", "partage_societe": False,
                                               "group_ids": [(6, 0, self.groupe.ids)]}))
        carte = self._carte(ep)
        self.assertEqual((carte.audience, carte.group_ids), ("groupes", self.groupe))

    def test_rien_pour_des_personnes_seules_ni_si_on_ne_publie_pas(self):
        autre = new_test_user(self.env, login="bab_balado_autre", groups="base.group_user")
        personnes = self.Balado.create({"name": "Personnes", "partage_societe": False,
                                        "user_ids": [(6, 0, autre.ids)]})
        self.assertFalse(self._carte(self._episode(personnes)))
        muet = self.Balado.create({"name": "Muet", "partage_societe": True, "publier_babillard": False})
        self.assertFalse(self._carte(self._episode(muet)))

    def test_l_hote_hors_redaction_reste_en_brouillon(self):
        """Publier au babillard est le droit de la rédaction : un employé qui
        anime un balado ne publie pas, en sudo, une carte à tout le personnel."""
        employe = new_test_user(self.env, login="bab_balado_employe", groups="base.group_user")
        balado = self.env["bf.media.podcast"].with_user(employe).create(
            {"name": "Annonce de la direction", "partage_societe": True})
        ep = self.env["bf.media.podcast.episode"].with_user(employe).create(
            {"podcast_id": balado.id, "name": "Lisez ceci", "fichier": SON, "fichier_nom": "a.ogg"})
        carte = self._carte(ep)
        self.assertEqual(len(carte), 1)
        self.assertEqual(carte.state, "brouillon")

    def test_restreindre_le_balado_recale_ses_cartes(self):
        """Restreint après coup, le balado ne laisse plus ses titres à tous."""
        balado = self.Balado.create({"name": "Recalé", "partage_societe": True})
        carte = self._carte(self._episode(balado))
        self.assertEqual((carte.audience, carte.state), ("tous", "publie"))
        balado.write({"partage_societe": False, "group_ids": [(6, 0, self.groupe.ids)]})
        self.assertEqual((carte.audience, carte.group_ids, carte.state), ("groupes", self.groupe, "publie"))
        autre = new_test_user(self.env, login="bab_balado_recale", groups="base.group_user")
        balado.write({"group_ids": [(5, 0, 0)], "user_ids": [(6, 0, autre.ids)]})
        self.assertEqual(carte.state, "brouillon")
