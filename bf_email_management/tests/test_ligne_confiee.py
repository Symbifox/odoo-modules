"""Une ligne confiée se traite dans Odoo, jusqu'au bout.

« Confier à » passe la ligne de B à A et lui laisse le compte de B. Trois
chemins agissaient encore comme si la ligne était à B ; désormais :

* le désabonnement par courriel part de l'adresse de B, le TITULAIRE : le
  courriel lui était adressé. Avant : AccessError (A ne lit pas le compte de B) ;
* l'étoile que B pose dans sa boîte ne décide plus de la ligne confiée ;
* le rattrapage iMIP (rangement des avis, rejeu des réponses) n'agit plus au
  nom de B sur une ligne qui est à A : essais dans ``test_imip_reply.py``
  (``*_essai``), pour ne pas rejouer ceux d'``ImipReplyCase`` par héritage.

Et aussi :

* le miroir de l'INBOX : ni la sortie (« Traité ») ni l'étoile du titulaire
  ne décident d'une ligne confiée ;
* la réconciliation et l'ingestion ne recaptent plus en double, chez le
  titulaire, le courriel qu'il a confié ;
* le désabonnement exige le droit d'écrire la ligne (l'administrateur courriel
  lit tout) ; les en-têtes et la copie brute ne s'écrivent plus que par la
  relève (le collègue y posait un ``mailto:`` de son choix) ;
* le signalement, les fenêtres surgissantes et l'avis de réponse d'agenda ne
  lisent plus le compte du titulaire au nom du collègue, ni ne rangent la
  ligne confiée.

Chaque refus a son témoin : la même ligne rendue à B reprend le comportement
d'avant.

Données inventées ; aucune connexion IMAP (faux serveur du module).
"""
import base64
import email
import email.policy
from unittest.mock import patch

from odoo.exceptions import AccessError
from odoo.tests import new_test_user, tagged

from ..models.chemin_interne import chemin_interne
from .common import build_rfc822
from .test_compte_proprietaire import IMAP, CompteCase
from .test_suivi_etoile import FakeImapEtoiles

MID = "<confiee-ligne@exterieur.invalid>"


class ConfieeCase(CompteCase):
    """``ligne_b`` : reçue par B (``compte_b``), confiée à A (``owner``)."""

    def setUp(self):
        super().setUp()
        self.ligne_b.sudo().write({"user_id": self.owner.id,
                                   "message_id_header": MID})

    def rendre_a_b(self):
        self.ligne_b.sudo().write({"user_id": self.stranger.id})


@tagged("post_install", "-at_install", "confiee_essai")
class TestDesabonnementConfie(ConfieeCase):

    def _desabonner(self, user):
        self.ligne_b.sudo().write({
            "raw_headers": "List-Unsubscribe: <mailto:stop@infolettre.test>",
            "is_handled": False})
        self.env.invalidate_all()
        envois = []
        vrai_create = type(self.env["mail.mail"]).create

        def espion(self_model, vals_list):
            mails = vrai_create(self_model, vals_list)
            envois.extend(mails.mapped(lambda m: (m.email_from, m.email_to)))
            return mails

        with patch.object(type(self.env["mail.mail"]), "create", espion), \
             patch.object(type(self.env["mail.mail"]), "send",
                          lambda self_mail, *a, **k: True):
            self.env["bf.email"].with_user(user).browse(
                self.ligne_b.id).action_unsubscribe()
        return envois

    def test_la_ligne_confiee_se_desabonne_a_l_adresse_du_titulaire(self):
        # Avant : AccessError sur ``account_id.login``.
        envois = self._desabonner(self.owner)
        self.assertEqual(envois, [("stranger@test.invalid", "stop@infolettre.test")])
        self.assertTrue(self.ligne_b.sudo().is_handled, "la ligne sort de la boîte")

    def test_temoin_la_ligne_de_b_se_desabonne_a_son_adresse(self):
        self.rendre_a_b()
        envois = self._desabonner(self.stranger)
        self.assertEqual(envois, [("stranger@test.invalid", "stop@infolettre.test")])


@tagged("post_install", "-at_install", "confiee_essai")
class TestEtoileDuTitulaire(ConfieeCase):
    """La passe par dossier de la réconciliation (``_bf_suivi_dossier``)."""

    def _passe(self, fake, folder="Archives/2026"):
        fake.select(folder)
        self.env["bf.email"]._bf_suivi_dossier(fake, self.compte_b, folder)
        self.ligne_b.invalidate_recordset()

    def _dans_archives(self, **vals):
        self.ligne_b.sudo().write(dict(
            imap_folder="Archives/2026", imap_in_inbox=False, **vals))

    def test_l_etoile_du_titulaire_ne_decide_pas_la_ligne_confiee(self):
        self._dans_archives()
        self._passe(FakeImapEtoiles(
            mailboxes={"Archives/2026": {"907": MID}},
            flagged={("Archives/2026", "907")}))
        self.assertFalse(self.ligne_b.sudo().is_flagged)

    def test_ni_son_retrait(self):
        self._dans_archives(is_flagged=True)
        self._passe(FakeImapEtoiles(mailboxes={"Archives/2026": {"907": MID}}))
        self.assertTrue(self.ligne_b.sudo().is_flagged,
                        "l'étoile posée dans Odoo par A reste")

    def test_ni_dans_l_inbox(self):
        self.ligne_b.sudo().write({"is_flagged": True})
        self._passe(FakeImapEtoiles(inbox={"501": MID}), folder="INBOX")
        self.assertTrue(self.ligne_b.sudo().is_flagged)

    def test_temoin_la_ligne_de_b_suit_son_etoile(self):
        self.rendre_a_b()
        self._dans_archives()
        self._passe(FakeImapEtoiles(
            mailboxes={"Archives/2026": {"907": MID}},
            flagged={("Archives/2026", "907")}))
        self.assertTrue(self.ligne_b.sudo().is_flagged)

    def test_temoin_la_ligne_de_b_perd_son_etoile(self):
        self.rendre_a_b()
        self._dans_archives(is_flagged=True)
        self._passe(FakeImapEtoiles(mailboxes={"Archives/2026": {"907": MID}}))
        self.assertFalse(self.ligne_b.sudo().is_flagged)


@tagged("post_install", "-at_install", "confiee_essai")
class TestDesabonnementGarde(ConfieeCase):
    """Le désabonnement et la copie brute."""

    def test_l_admin_courriel_ne_desabonne_pas_la_ligne_d_autrui(self):
        admin = new_test_user(
            self.env, login="admin-courriel-essai",
            groups="base.group_user,bf_email_management.group_email_admin")
        self.rendre_a_b()
        self.ligne_b.sudo().write({
            "raw_headers": "List-Unsubscribe: <mailto:stop@infolettre.test>"})
        self.env.invalidate_all()
        crees = []
        vrai_create = type(self.env["mail.mail"]).create

        def espion(self_model, vals_list):
            crees.append(vals_list)
            return vrai_create(self_model, vals_list)

        with patch.object(type(self.env["mail.mail"]), "create", espion), \
             patch.object(type(self.env["mail.mail"]), "send",
                          lambda self_mail, *a, **k: True), \
             self.assertRaises(AccessError):
            self.env["bf.email"].with_user(admin).inbox_unsubscribe_sender(
                self.ligne_b.id)
        self.assertEqual(crees, [], "rien n'est parti au nom de B")

    def test_temoin_l_admin_courriel_lit_la_ligne(self):
        admin = new_test_user(
            self.env, login="admin-courriel-essai-t",
            groups="base.group_user,bf_email_management.group_email_admin")
        self.rendre_a_b()
        self.assertTrue(self.env["bf.email"].with_user(admin).browse(
            self.ligne_b.id).subject)

    def test_le_collegue_n_ecrit_pas_les_en_tetes(self):
        a = self.env["bf.email"].with_user(self.owner).browse(self.ligne_b.id)
        for champ in ("raw_headers", "raw_rfc822"):
            with self.subTest(champ=champ), self.assertRaises(AccessError), \
                 self.env.cr.savepoint():
                a.write({champ: "List-Unsubscribe: <mailto:cible@ailleurs.test>"})

    def test_le_titulaire_non_plus_sur_sa_ligne(self):
        self.rendre_a_b()
        with self.assertRaises(AccessError), self.env.cr.savepoint():
            self.ligne_b.with_user(self.stranger).write({"raw_headers": "X: 1"})

    def test_temoin_la_releve_les_ecrit(self):
        a = self.env["bf.email"].with_user(self.owner).browse(self.ligne_b.id)
        with chemin_interne():
            a.write({"raw_headers": "X: 2"})
        self.assertEqual(self.ligne_b.sudo().raw_headers, "X: 2")

    def test_temoin_la_creation_les_porte(self):
        ligne = self.env["bf.email"].with_user(self.stranger).create({
            "subject": "Neuve", "email_from": "client@acme.test",
            "direction": "in", "status": "new", "source": "imap",
            "account_id": self.compte_b.id, "raw_headers": "X: 3",
            "date": "2026-12-31 15:00:00"})
        self.assertEqual(ligne.sudo().raw_headers, "X: 3")


@tagged("post_install", "-at_install", "confiee_essai")
class TestPasDeDoublonChezLeTitulaire(ConfieeCase):
    """La réconciliation et l'ingestion ne recaptent pas une ligne
    confiée comme un courriel neuf de B."""

    def _raw(self):
        brut = base64.b64decode(build_rfc822(
            "Copie de B", "client@acme.test", "stranger@test.invalid", "Bonjour"))
        msg = email.message_from_bytes(brut, policy=email.policy.default)
        del msg["Message-ID"]
        msg["Message-ID"] = MID
        return msg.as_bytes()

    def _lignes(self):
        return self.env["bf.email"].sudo().with_context(
            active_test=False).search([("message_id_header", "=", MID)])

    def test_l_ingestion_ne_recree_pas_la_ligne_confiee(self):
        b = self.env["bf.email"].with_user(self.stranger)
        self.assertFalse(b._ingest_rfc822(self._raw(), "777", "INBOX", self.compte_b))
        self.assertEqual(self._lignes(), self.ligne_b)

    def test_la_reconciliation_ne_la_telecharge_meme_pas(self):
        # Une base réelle porte les vraies boîtes : le faux serveur ne sert
        # que celle de B.
        self.env["bf.email.account"].sudo().search(
            [("id", "!=", self.compte_b.id)]).write({"active": False})
        fake = FakeImapEtoiles(inbox={"777": MID})
        with patch(f"{IMAP}.open_connection", return_value=fake), chemin_interne():
            self.env["bf.email"]._cron_imap_reconcile(folders=["INBOX"])
        self.assertEqual(self._lignes(), self.ligne_b)
        self.assertNotIn(("FETCH", "777", "(RFC822)"), fake.calls)

    def test_le_complement_de_la_relevee_manuelle_ecrit_la_copie_brute(self):
        # Hors des crons (« Synchroniser maintenant », navigateur IMAP) : la
        # relève complète la ligne de B malgré la garde des champs bruts.
        self.rendre_a_b()
        self.ligne_b.sudo().write({"raw_rfc822": False, "raw_headers": False,
                                   "mail_message_id": False})
        b = self.env["bf.email"].with_user(self.stranger)
        self.assertFalse(b._ingest_rfc822(self._raw(), "777", "INBOX", self.compte_b))
        self.assertTrue(self.ligne_b.sudo().raw_rfc822)

    def test_temoin_un_courriel_neuf_de_b_entre(self):
        self.ligne_b.sudo().write({"message_id_header": "<autre-essai@x.invalid>"})
        b = self.env["bf.email"].with_user(self.stranger)
        self.assertTrue(b._ingest_rfc822(self._raw(), "777", "INBOX", self.compte_b))
        self.assertEqual(len(self._lignes()), 1)
        self.assertEqual(self._lignes().user_id, self.stranger)


@tagged("post_install", "-at_install", "confiee_essai")
class TestMiroirConfie(ConfieeCase):
    """Le miroir de l'INBOX de B (passe 2 et étoile) sur la ligne confiée."""

    def setUp(self):
        super().setUp()
        self.ligne_b.sudo().write({"imap_in_inbox": True, "is_handled": False,
                                   "imap_folder": "INBOX", "imap_uid": "501"})

    def _miroir(self, fake):
        with patch(f"{IMAP}.open_connection", return_value=fake), chemin_interne():
            self.env["bf.email"]._imap_mirror_account(self.compte_b)
        self.ligne_b.invalidate_recordset()

    def test_archivee_par_le_titulaire_elle_reste_chez_le_collegue(self):
        self._miroir(FakeImapEtoiles(inbox={}))
        self.assertTrue(self.ligne_b.sudo().imap_in_inbox)
        self.assertFalse(self.ligne_b.sudo().is_handled)

    def test_l_etoile_du_titulaire_ne_la_marque_pas(self):
        self._miroir(FakeImapEtoiles(inbox={"501": MID}, flagged={("INBOX", "501")}))
        self.assertFalse(self.ligne_b.sudo().is_flagged)

    def test_temoin_la_ligne_de_b_sort_et_devient_traitee(self):
        self.rendre_a_b()
        self._miroir(FakeImapEtoiles(inbox={}))
        self.assertFalse(self.ligne_b.sudo().imap_in_inbox)
        self.assertTrue(self.ligne_b.sudo().is_handled)

    def test_temoin_la_ligne_de_b_prend_l_etoile(self):
        self.rendre_a_b()
        self._miroir(FakeImapEtoiles(inbox={"501": MID}, flagged={("INBOX", "501")}))
        self.assertTrue(self.ligne_b.sudo().is_flagged)


@tagged("post_install", "-at_install", "confiee_essai")
class TestGestesDuCollegue(ConfieeCase):
    """Ce que le collègue fait de la ligne confiée."""

    def setUp(self):
        super().setUp()
        self.ouvertes = []

        def ouvrir(host, *args, **kwargs):
            self.ouvertes.append(host)
            return FakeImapEtoiles(inbox={"501": MID})
        motif = patch(f"{IMAP}.open_connection", side_effect=ouvrir)
        motif.start()
        self.addCleanup(motif.stop)
        self.en_a = self.env["bf.email"].with_user(self.owner).browse(self.ligne_b.id)

    def test_la_fenetre_surgissante_lit_le_mode_sans_erreur(self):
        self.env.invalidate_all()
        self.assertIn(self.env["bf.email.popup"].with_user(self.owner)._mode_for(self.en_a),
                      ("none", "transient", "sticky"))

    def test_l_avis_du_navigateur_lit_le_compte_sans_erreur(self):
        self.env.invalidate_all()
        ligne = self.env["bf.email"].with_user(self.owner)._navigateur_ligne(
            self.en_a, "transient")
        self.assertEqual(ligne["account_label"],
                         (self.compte_b.sudo().display_name or "")[:80])

    def test_le_signalement_reste_dans_odoo(self):
        self.env.invalidate_all()
        self.en_a._report_mark("spam")
        self.assertFalse(self.ligne_b.sudo().active)
        self.assertEqual(self.ouvertes, [])

    def test_l_avis_de_reponse_confie_n_est_pas_range(self):
        self.ligne_b.sudo().write({"direction": "in", "is_handled": False})
        self.ligne_b.sudo()._bf_reponse_agenda_traitee()
        self.assertFalse(self.ligne_b.sudo().is_handled)

    def test_temoin_l_avis_de_reponse_de_b_est_range(self):
        self.rendre_a_b()
        self.ligne_b.sudo().write({"direction": "in", "is_handled": False})
        self.ligne_b.sudo()._bf_reponse_agenda_traitee()
        self.assertTrue(self.ligne_b.sudo().is_handled)
