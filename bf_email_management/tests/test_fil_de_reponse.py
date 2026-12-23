"""Une réponse reste dans le fil du courriel qu'elle cite.

Le cœur d'Odoo 18 ne pose aucun ``In-Reply-To`` et fait son ``References`` des
derniers messages de la FICHE. Sur une base réelle, les réponses à un client
postées sur la fiche de son contact sont sorties de son fil Gmail.

🔴 Chaque essai lit le courriel BÂTI (``build_email``, capturé par ``MockEmail``),
pas une valeur intermédiaire : c'est l'en-tête qui part qui compte. Et la fiche
porte exprès un message « bruit », que le noyau citerait.
"""
import json

from odoo.addons.mail.tests.common import MockEmail
from odoo.tests import tagged

from ..models import fil_de_reponse
from .common import MobileApiCase

RACINE = "<racine-1@test.invalid>"
ANCETRE = "<ancetre-2@test.invalid>"
CITE = "<cite-essai@test.invalid>"
BRUIT = "<bruit-essai@test.invalid>"
CHAINE = f"{RACINE} {ANCETRE} {CITE}"


@tagged("post_install", "-at_install")
class TestFilDeReponse(MobileApiCase, MockEmail):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.owner.write({"groups_id": [
            (4, cls.env.ref("base.group_partner_manager").id)]})
        # Un échange antérieur sur la fiche : le References du noyau le citerait.
        cls.partner.message_post(
            body="Un autre échange", message_type="comment",
            subtype_xmlid="mail.mt_comment", message_id=BRUIT)
        # Le courriel cité, classé sur la fiche du client.
        vals = cls._vals(
            subject="Question essai", sender="client@acme.test",
            direction="in", status="new", root=RACINE,
            body="Pouvez-vous confirmer ?", uid="201")
        vals.update({
            "message_id_header": CITE,
            "in_reply_to": ANCETRE,
            "raw_headers": f"In-Reply-To: {ANCETRE}\nReferences: {RACINE}\n {ANCETRE}\n",
            "res_model": "res.partner",
            "res_id": cls.partner.id,
        })
        cls.cite = cls.env["bf.email"].with_user(cls.owner).create(vals)

    # ------------------------------------------------------------ outils
    def _poster_les_reports(self, messages):
        """Jouer les notifications différées (``mail_post_defer``) SANS contexte.

        C'est le geste du cron : si le fil voyageait dans le contexte de
        l'envoi, il serait perdu ici.
        """
        Schedule = self.env["mail.message.schedule"].sudo().with_context({})
        Schedule.search([("mail_message_id", "in", messages.ids)])._send_notifications()

    def _courriels_batis(self, messages):
        """Ce que ``build_email`` a reçu pour ``messages``, reports joués et envois faits.

        Un envoi forcé est déjà bâti ; un envoi différé ne l'est qu'ici.
        """
        self._poster_les_reports(messages)
        mails = self.env["mail.mail"].sudo().search(
            [("mail_message_id", "in", messages.ids)])
        self.assertTrue(mails, "aucun courriel : l'essai ne mesurerait rien")
        mails.filtered(lambda m: m.state == "outgoing").send(raise_exception=True)
        ids = set(messages.mapped("message_id"))
        batis = [m for m in self._mails if m.get("message_id") in ids]
        self.assertTrue(batis, "build_email n'a rien bâti pour ce message")
        return batis

    def _message_de(self, scheduled_or_record_id, model="res.partner"):
        return self.env["mail.message"].sudo().search([
            ("model", "=", model), ("res_id", "=", scheduled_or_record_id),
            ("message_type", "!=", "notification"), ("message_id", "!=", BRUIT),
        ], order="id desc", limit=1)

    def _verifier_le_fil(self, batis, message):
        for bati in batis:
            self.assertEqual(bati["headers"].get("In-Reply-To"), CITE)
            refs = bati["references"].split()
            self.assertEqual(refs[:3], [RACINE, ANCETRE, CITE])
            self.assertEqual(refs[-1], message.message_id,
                             "le repli du noyau (son propre Message-ID) a disparu")
            self.assertNotIn(BRUIT, refs, "le References cite encore la fiche")

    def _composer(self, action):
        return self.env["mail.compose.message"].with_user(self.owner).with_context(
            action["context"]).create({"body": "<p>Oui, c'est confirmé.</p>"})

    # ------------------------------------------------------------ le constat
    def test_le_noyau_seul_sort_du_fil(self):
        """Témoin : sans le fil retenu, le noyau cite la fiche et pose pas d'In-Reply-To.

        C'est le défaut d'origine. S'il ne se reproduit pas ici, les autres
        essais ne prouvent rien.
        """
        with self.mock_mail_gateway():
            message = self.partner.with_user(self.owner).message_post(
                body="Réponse nue", partner_ids=self.partner.ids,
                message_type="comment", subtype_xmlid="mail.mt_comment")
            batis = self._courriels_batis(message)
        for bati in batis:
            self.assertNotIn("In-Reply-To", bati["headers"])
            self.assertIn(BRUIT, bati["references"])

    # ------------------------------------------------------------ les chemins
    def test_repondre_depuis_la_boite(self):
        with self.mock_mail_gateway():
            composer = self._composer(self.cite.with_user(self.owner).action_reply())
            self.assertEqual(composer.bf_reponse_a_id, self.cite)
            composer._action_send_mail()
            message = self._message_de(self.partner.id)
            self.assertEqual(message.bf_references_reponse, CHAINE)
            self._verifier_le_fil(self._courriels_batis(message), message)

    def test_repondre_a_tous_depuis_la_boite(self):
        with self.mock_mail_gateway():
            composer = self._composer(self.cite.with_user(self.owner).action_reply_all())
            composer._action_send_mail()
            message = self._message_de(self.partner.id)
            self._verifier_le_fil(self._courriels_batis(message), message)

    def test_transferer_ouvre_une_conversation_neuve(self):
        composer = self._composer(self.cite.with_user(self.owner).action_forward())
        self.assertFalse(composer.bf_reponse_a_id)
        self.assertFalse(composer._bf_chaine_de_reponse())

    def test_brouillon_du_composeur(self):
        """Enregistré comme brouillon puis envoyé : le fil dort dans le JSON."""
        composer = self._composer(self.cite.with_user(self.owner).action_reply())
        composer.partner_ids = self.partner
        composer.action_bf_save_as_draft()
        brouillon = self.env["mail.scheduled.message"].search(
            [("model", "=", "res.partner"), ("res_id", "=", self.partner.id)],
            order="id desc", limit=1)
        self.assertTrue(brouillon.bf_is_draft)
        self.assertEqual(
            json.loads(brouillon.notification_parameters)["bf_references_reponse"], CHAINE)
        with self.mock_mail_gateway():
            brouillon.with_user(self.owner).action_send_now()
            message = self._message_de(self.partner.id)
            self._verifier_le_fil(self._courriels_batis(message), message)

    def _brouillon_mcp(self, reponse_a):
        """Un brouillon comme le pose l'intégration qui rédige : sans composeur."""
        return self.env["mail.scheduled.message"].with_user(self.owner).create({
            "subject": "Re: Question essai",
            "body": "<p>Oui.</p>",
            "model": "res.partner",
            "res_id": self.partner.id,
            "partner_ids": [(6, 0, self.partner.ids)],
            "scheduled_date": "2031-01-01 12:00:00",
            "author_id": self.owner.partner_id.id,
            "notification_parameters": '{"message_type": "email"}',
            "bf_is_draft": True,
            "bf_reponse_a_id": reponse_a.id,
        })

    def test_brouillon_du_serveur_mcp(self):
        """Brouillon créé à part (intégration qui rédige), envoyé par « Envoyer maintenant »."""
        brouillon = self._brouillon_mcp(self.cite)
        with self.mock_mail_gateway():
            brouillon.with_user(self.owner).action_send_now()
            message = self._message_de(self.partner.id)
            self.assertEqual(message.bf_references_reponse, CHAINE)
            self._verifier_le_fil(self._courriels_batis(message), message)

    def test_brouillon_qui_cite_le_courriel_d_un_autre(self):
        """Un identifiant forcé vers le courriel d'autrui ne recopie aucun de ses Message-ID."""
        brouillon = self._brouillon_mcp(self.foreign)
        with self.mock_mail_gateway():
            brouillon.with_user(self.owner).action_send_now()
            message = self._message_de(self.partner.id)
            self.assertFalse(message.bf_references_reponse)
            for bati in self._courriels_batis(message):
                self.assertNotIn("In-Reply-To", bati["headers"])
                self.assertNotIn("<etranger@test.invalid>", bati["references"])

    def test_brouillon_envoye_par_un_admin_qui_ne_lit_pas_le_courriel(self):
        """Qui ENVOIE doit lire le courriel cité aussi : sinon ses Message-ID
        atterriraient sur une fiche qu'il lit, en passant par le brouillon d'un autre."""
        admin = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Admin essai", "login": "admin.essai@test.invalid",
            "email": "adminessai@test.invalid",
            "groups_id": [(6, 0, [self.env.ref("base.group_system").id,
                                  self.env.ref("base.group_partner_manager").id])],
        })
        lisible = self.env["bf.email"].with_user(admin).search([("id", "=", self.cite.id)])
        self.assertFalse(lisible, "l'admin lit le courriel : l'essai ne mesurerait rien")
        brouillon = self._brouillon_mcp(self.cite)
        brouillon.with_user(admin).action_send_now()
        message = self._message_de(self.partner.id)
        self.assertFalse(message.bf_references_reponse)

    def test_reponse_du_telephone(self):
        with self.mock_mail_gateway():
            self.as_owner().browse(self.cite.id).mobile_reply(
                body="Oui, c'est confirmé.", client_token="t-essai-tel")
            message = self._message_de(self.partner.id)
            self.assertEqual(message.bf_references_reponse, CHAINE)
            self._verifier_le_fil(self._courriels_batis(message), message)

    # ------------------------------------------------------------ ce qui en découle
    def test_copie_d_envoyes_et_bf_email_sortant(self):
        composer = self._composer(self.cite.with_user(self.owner).action_reply())
        composer._action_send_mail()
        message = self._message_de(self.partner.id)
        eml = self.env["bf.email"].sudo()._build_eml_from_mail_message(message)
        self.assertIn(f"In-Reply-To: {CITE}".encode(), eml)
        vals = self.env["bf.email"].sudo()._prepare_email_vals(message)
        self.assertEqual(vals["in_reply_to"], CITE)
        self.assertEqual(vals["thread_root_id"], RACINE)

    def test_report_rejoue_sans_contexte(self):
        """🔴 Le fil vit sur le MESSAGE : un report rejoué sans contexte le garde.

        Indépendant de ``mail_post_defer`` : ``scheduled_date`` fait créer un
        ``mail.message.schedule`` par le noyau seul.
        """
        from datetime import timedelta
        from odoo import fields as f
        with self.mock_mail_gateway():
            message = self.partner.with_user(self.owner).message_post(
                body="Plus tard", partner_ids=self.partner.ids,
                message_type="comment", subtype_xmlid="mail.mt_comment",
                bf_references_reponse=CHAINE,
                scheduled_date=f.Datetime.now() + timedelta(hours=1))
            reports = self.env["mail.message.schedule"].sudo().search(
                [("mail_message_id", "=", message.id)])
            self.assertTrue(reports, "aucun report : l'essai ne mesurerait rien")
            self.assertFalse(self.env["mail.mail"].sudo().search(
                [("mail_message_id", "=", message.id)]), "déjà envoyé")
            self._verifier_le_fil(self._courriels_batis(message), message)

    def test_repondu_et_temps_de_reponse(self):
        """Le chemin du brouillon MCP n'ouvre pas le composeur : c'est l'envoi qui
        doit faire passer le courriel cité à « répondu », par le `bf.email` sortant."""
        self.assertEqual(self.cite.status, "new")
        brouillon = self._brouillon_mcp(self.cite)
        brouillon.with_user(self.owner).action_send_now()
        message = self._message_de(self.partner.id)
        self.env["bf.email"].sudo()._cron_sync_emails()
        sortant = self.env["bf.email"].sudo().search(
            [("mail_message_id", "=", message.id), ("user_id", "=", self.owner.id)])
        self.assertTrue(sortant, "le cron n'a pas fait le miroir : rien à mesurer")
        self.assertEqual(sortant.in_reply_to, CITE)
        self.assertEqual(sortant.thread_root_id, self.cite.thread_root_id)
        self.cite.invalidate_recordset(["status"])
        self.assertEqual(self.cite.status, "replied")

    def test_cite_venu_de_la_passerelle(self):
        """Une rangée née d'un ``mail.message`` porte le fil APLATI du chatter :
        ``in_reply_to`` et la racine valent le premier message de la fiche."""
        premier = "<premier-de-la-fiche@test.invalid>"
        self.cite.sudo().write({
            "source": "gateway", "in_reply_to": premier, "thread_root_id": premier,
        })
        chaine = self.cite.sudo()._bf_chaine_de_reponse()
        self.assertEqual(chaine, CHAINE, "le fil doit venir des en-têtes reçus")
        self.assertNotIn(premier, chaine)
        brouillon = self._brouillon_mcp(self.cite)
        brouillon.with_user(self.owner).action_send_now()
        vals = self.env["bf.email"].sudo()._prepare_email_vals(
            self._message_de(self.partner.id))
        self.assertEqual(vals["thread_root_id"], premier,
                         "la racine doit rester celle de la rangée citée")

    def test_composeur_pointe_vers_le_courriel_d_un_autre(self):
        composer = self.env["mail.compose.message"].with_user(self.owner).with_context(
            default_model="res.partner", default_res_ids=self.partner.ids,
            default_composition_mode="comment",
            default_bf_reponse_a_id=self.foreign.id).create({"body": "<p>x</p>"})
        self.assertFalse(composer._bf_chaine_de_reponse())

    def test_une_note_ne_repond_a_aucun_courriel(self):
        action = self.cite.with_user(self.owner).action_reply()
        composer = self._composer(action)
        composer.subtype_is_log = True
        self.assertFalse(composer._bf_chaine_de_reponse())

    def test_repondre_a_un_message_du_chatter(self):
        """Le composeur qui connaît le MESSAGE (« Répondre » du chatter, pont cc_bcc)."""
        recu = self.partner.message_post(
            body="Question du client", message_type="email",
            subtype_xmlid="mail.mt_comment", email_from="client@acme.test",
            message_id="<chatter-essai@test.invalid>")
        interne = self.partner.message_post(
            body="Note", message_type="comment", subtype_xmlid="mail.mt_note",
            message_id="<note-essai@test.invalid>")
        def composer(message):
            return self.env["mail.compose.message"].with_user(self.owner).with_context(
                default_model="res.partner", default_res_ids=self.partner.ids,
                default_composition_mode="comment",
                default_bf_reponse_a_message_id=message.id).create({"body": "<p>x</p>"})
        self.assertEqual(composer(recu)._bf_chaine_de_reponse(),
                         "<chatter-essai@test.invalid>")
        self.assertFalse(composer(interne)._bf_chaine_de_reponse(),
                         "une note interne ne se cite pas au dehors")

    def test_deux_brouillons_d_un_meme_lot(self):
        """Le fil se pose message par message : les deux partent dans le fil."""
        lot = self._brouillon_mcp(self.cite) | self._brouillon_mcp(self.cite)
        lot.with_user(self.owner)._post_message()
        messages = self.env["mail.message"].sudo().search([
            ("model", "=", "res.partner"), ("res_id", "=", self.partner.id),
            ("bf_references_reponse", "=", CHAINE)])
        self.assertEqual(len(messages), 2)

    def test_rangee_de_l_usager_d_abord(self):
        """Le sortant prend la racine de SA rangée citée, pas celle d'un collègue."""
        self.env["bf.email"].sudo().create({
            "subject": "Question essai", "email_from": "client@acme.test",
            "direction": "in", "status": "new", "source": "gateway",
            "user_id": self.stranger.id, "message_id_header": CITE,
            "thread_root_id": "<racine-du-collegue@test.invalid>",
            "date": "2026-12-30 12:00:00",
        })
        composer = self._composer(self.cite.with_user(self.owner).action_reply())
        composer._action_send_mail()
        message = self._message_de(self.partner.id)
        vals = self.env["bf.email"].with_user(self.owner).sudo()._prepare_email_vals(message)
        self.assertEqual(vals["thread_root_id"], RACINE)

    def test_courriel_recu_classe_en_note_reste_citable(self):
        recu = self.partner.message_post(
            body="Réponse du client sur la facture", message_type="email",
            subtype_xmlid="mail.mt_note", email_from="client@acme.test",
            message_id="<note-recue-essai@test.invalid>")
        composer = self.env["mail.compose.message"].with_user(self.owner).with_context(
            default_model="res.partner", default_res_ids=self.partner.ids,
            default_composition_mode="comment",
            default_bf_reponse_a_message_id=recu.id).create({"body": "<p>x</p>"})
        self.assertEqual(composer._bf_chaine_de_reponse(), "<note-recue-essai@test.invalid>")

    def test_identifiant_mort_n_empeche_pas_l_envoi(self):
        mort = self.env["bf.email"].sudo().create({
            "subject": "Éphémère", "direction": "in", "status": "new", "source": "imap",
            "user_id": self.owner.id, "message_id_header": "<mort@test.invalid>",
            "date": "2026-12-20 12:00:00"})
        ident = mort.id
        mort.unlink()
        composer = self.env["mail.compose.message"].with_user(self.owner).with_context(
            default_model="res.partner", default_res_ids=self.partner.ids,
            default_composition_mode="comment", default_partner_ids=self.partner.ids,
            default_bf_reponse_a_id=ident).create({"body": "<p>x</p>"})
        self.assertFalse(composer.bf_reponse_a_id)
        composer._action_send_mail()

    def test_superusager_ne_lie_rien(self):
        self.assertFalse(self.cite._bf_chaine_lisible_par(self.env.ref("base.user_root")))

    def test_message_id_non_ascii_ecarte(self):
        self.cite.sudo().write({
            "raw_headers": f"References: {RACINE} <é-hostile@test.invalid>\n",
            "in_reply_to": False,
        })
        self.assertEqual(self.cite.sudo()._bf_chaine_de_reponse(), f"{RACINE} {CITE}")

    # ------------------------------------------------------------ la chaîne
    def test_chaine_ecarte_les_message_id_hostiles(self):
        """Les en-têtes viennent de l'extérieur : rien qui coupe une ligne d'en-tête."""
        self.cite.sudo().write({
            "raw_headers": f"References: {RACINE} <mauvais\r\nBcc: pirate@x.test>\n",
            "in_reply_to": False,
        })
        chaine = self.cite.sudo()._bf_chaine_de_reponse()
        self.assertEqual(chaine, f"{RACINE} {CITE}")
        self.assertNotIn("pirate", chaine)

    def test_courriel_sans_message_id(self):
        self.cite.sudo().message_id_header = "pas un message-id"
        self.assertEqual(self.cite.sudo()._bf_chaine_de_reponse(), "")

    def test_chaine_bornee_garde_la_racine(self):
        ids = [f"<m{i}@test.invalid>" for i in range(30)]
        borne = fil_de_reponse.borner(ids)
        self.assertEqual(len(borne), fil_de_reponse.CHAINE_MAX)
        self.assertEqual(borne[0], ids[0])
        self.assertEqual(borne[-1], ids[-1])
        # Odoo ne replie pas References : la ligne doit tenir sous 998 caractères.
        longs = [f"<{'x' * 80}{i}@outlook.example>" for i in range(15)]
        borne = fil_de_reponse.borner(longs)
        # ⚠️ Contre la LIMITE de la RFC, pas contre la constante (essai circulaire) :
        # « References: », la chaîne, et le propre Message-ID d'Odoo en queue.
        ligne = "References: " + " ".join(borne) + " <" + "o" * 70 + "@odoo.example>"
        self.assertLessEqual(len(ligne), 998)
        self.assertEqual((borne[0], borne[-1]), (longs[0], longs[-1]))
