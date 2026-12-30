"""L'étoile (\\Flagged) dans l'API de Symbifox Mobile."""
from odoo.tests import tagged

from .common import MobileApiCase

RACINE = "<racine-1@test.invalid>"


@tagged("post_install", "-at_install")
class TestMobileEtoile(MobileApiCase):

    def _fil(self, **kw):
        result = self.as_owner().get_mobile_threads(filter_name="all", limit=50, **kw)
        return {t["thread_key"]: t for t in result["threads"]}

    def test_sans_etoile_rien(self):
        fil = self._fil()[RACINE]
        self.assertIs(fil["thread_flagged"], False)
        self.assertIs(fil["is_flagged"], False)

    def test_etoile_sur_un_message_plus_ancien_que_le_dernier(self):
        # Le fil se montre par son DERNIER message (le sortant) ; l'étoile est
        # sur l'entrant d'avant. Le fil doit la porter quand même.
        self.inbound.is_flagged = True
        fil = self._fil()[RACINE]
        self.assertEqual(fil["last_id"], self.outbound.id)
        self.assertIs(fil["thread_flagged"], True)
        self.assertIs(fil["is_flagged"], False, "le dernier message n'a pas l'étoile")

    def test_vue_par_message_chacun_son_etoile(self):
        self.inbound.is_flagged = True
        lignes = self._fil(grouped=False)
        self.assertIs(lignes["id:%d" % self.inbound.id]["thread_flagged"], True)
        self.assertIs(lignes["id:%d" % self.outbound.id]["thread_flagged"], False)

    def test_la_conversation_dit_quel_message_a_l_etoile(self):
        self.inbound.is_flagged = True
        data = self.as_owner().get_mobile_conversation(RACINE)
        par_id = {m["id"]: m["is_flagged"] for m in data["messages"]}
        self.assertEqual(par_id, {self.inbound.id: True, self.outbound.id: False})

    def test_l_etoile_d_un_message_hors_filtre_compte_quand_meme(self):
        # Le sortant a l'étoile ; le filtre « Non lus » ne garde que l'entrant
        # neuf. Le fil reste étoilé : c'est le fil qu'on étoile, pas la vue.
        self.outbound.is_flagged = True
        result = self.as_owner().get_mobile_threads(filter_name="unread", limit=50)
        fil = next(t for t in result["threads"] if t["thread_key"] == RACINE)
        self.assertIs(fil["thread_flagged"], True)

    def test_fil_etoile_archive_puis_revenu_par_une_reponse(self):
        # L'étoile est sur l'entrant ; on archive tout le fil ; une réponse
        # arrive. Seule la réponse est en Boîte, et le fil garde l'étoile.
        self.inbound.is_flagged = True
        self.as_owner().mobile_set_handled([self.inbound.id, self.outbound.id], handled=True)
        reponse = self.env["bf.email"].with_user(self.owner).create(self._vals(
            subject="Re: Re: Question sur la facture", sender="client@acme.test",
            direction="in", status="new", root=RACINE, body="Merci.", uid="104"))
        result = self.as_owner().get_mobile_threads(filter_name="inbox", limit=50)
        fil = next(t for t in result["threads"] if t["thread_key"] == RACINE)
        self.assertEqual(fil["last_id"], reponse.id)
        self.assertEqual(fil["message_count"], 1)
        self.assertIs(fil["thread_flagged"], True)

    def test_l_etoile_d_un_autre_usager_ne_compte_pas(self):
        # En administrateur des courriels, qui VOIT les lignes des autres
        # (bf_email_rule_admin_all) : c'est le filtre de la requête qui tient.
        self.owner.groups_id = [(4, self.env.ref("bf_email_management.group_email_admin").id)]
        self.env["bf.email"].sudo().create({
            "subject": "Le même fil, chez un autre", "direction": "in",
            "status": "new", "source": "imap", "user_id": self.stranger.id,
            "imap_in_inbox": True, "thread_root_id": RACINE, "is_flagged": True,
            "message_id_header": "<etranger-essai@test.invalid>",
            "date": "2026-08-15 12:00:00",
        })
        self.assertIs(self._fil()[RACINE]["thread_flagged"], False)
