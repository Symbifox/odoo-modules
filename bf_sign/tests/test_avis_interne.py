"""Personne à l'interne n'apprenait qu'un document avait été signé.

Le constat : une demande signée par le parcours public d'un formulaire n'avisait
personne. Le fil de la demande recevait une note interne, qui ne notifie aucun
abonné, et personne n'apprenait que le document était signé.

* un `message_post` sans sous-type sort en note interne, qui ne notifie aucun
  abonné (zéro ligne `mail.notification`) ;
* le gabarit « Document signé » ne met en copie que `create_uid` ;
* une demande née d'un parcours public est créée par l'usager public, qui n'a
  ni adresse ni boîte.

Ces essais mesurent l'avis lui-même : un `mail.mail` ADRESSÉ à la personne
interne qui répond du document. Pas une notification de fil, qui ne partirait
par courriel que si le destinataire a réglé ses notifications sur « courriel ».
"""
import base64
from unittest.mock import patch

from odoo.tests import TransactionCase, tagged

from odoo.addons.bf_sign.models.bf_sign_mixin import BfSignMixin

from .common import BaseNeuve
from .test_bf_sign import TestBfSign


@tagged("post_install", "-at_install", "bf_sign")
class TestAvisInterne(BaseNeuve, TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Request = cls.env["bf.sign.request"]
        cls.Signer = cls.env["bf.sign.signer"]
        cls.pdf_bytes = TestBfSign._make_pdf()
        cls.png_bytes = TestBfSign._make_png()
        cls.groupe_interne = cls.env.ref("base.group_user")
        # La personne qui répond du document à l'interne.
        cls.responsable = cls.env["res.users"].create({
            "name": "Responsable Interne", "login": "responsable.essai@example.test",
            "email": "responsable.essai@example.test",
            "groups_id": [(6, 0, [cls.groupe_interne.id])],
        })
        cls.public = cls.env.ref("base.public_user")
        # La source : un contact, muni du crochet par les essais qui en ont
        # besoin. res.partner ne le déclare pas, et c'est le point à mesurer.
        cls.source = cls.env["res.partner"].create({"name": "Dossier source essai"})

    # ── outils ───────────────────────────────────────────────────────────────
    def _png_b64(self):
        return base64.b64encode(self.png_bytes).decode()

    def _mock_cert(self):
        return patch.object(
            type(self.env["ir.actions.report"]), "_render_qweb_pdf",
            return_value=(TestBfSign._make_pdf(), "pdf"))

    def _avec_crochet(self, users):
        """Munit res.partner du crochet `_sign_notice_users`, le temps d'un essai.

        Aucun modèle du socle ne le déclare, et c'est voulu : `res_model` et
        `res_id` s'écrivent par RPC, donc seul un modèle qui se déclare peut
        désigner qui aviser.
        """
        def crochet(self, request):
            return users
        return patch.object(
            type(self.env["res.partner"]), "_sign_notice_users", crochet, create=True)

    def _demande(self, createur=None, source=None,
                 signataires=("signataire@example.com",), noms=None, envoyer=True):
        Request = self.Request
        if createur is not None:
            Request = Request.with_user(createur).sudo()
        vals = {
            "document_file": base64.b64encode(self.pdf_bytes),
            "document_filename": "entente.pdf",
            "title": "Entente de confidentialité",
        }
        if source is not None:
            vals.update({"res_model": source._name, "res_id": source.id})
        req = Request.create(vals)
        req = self.Request.browse(req.id)
        for i, adresse in enumerate(signataires):
            self.Signer.create({
                "request_id": req.id,
                "name": (noms or {}).get(adresse, adresse.split("@")[0]),
                "email": adresse, "sequence": 10 + i})
        if envoyer:
            # L'envoi fait partir les invitations : les essais prennent leur
            # instantané de `mail.mail` APRÈS, pour ne mesurer que l'avis.
            req.action_send()
        return req

    def _signer_tout(self, req):
        with self._mock_cert():
            for signer in req.signer_ids:
                req.register_signer_signature(
                    signer, self._png_b64(), False, True,
                    ip="203.0.113.5", user_agent="qa")
        return req

    def _courriels(self, avant):
        return self.env["mail.mail"].sudo().search([("id", "not in", avant)])

    def _ids_courriels(self):
        return self.env["mail.mail"].sudo().search([]).ids

    def _avis(self, courriels, adresse):
        """Les courriels de `courriels` adressés (`email_to`) à `adresse`."""
        return courriels.filtered(lambda m: adresse in (m.email_to or ""))

    def _hors_signataires(self, courriels, signataires=("signataire@example.com",)):
        """Les courriels adressés à quelqu'un d'autre que les signataires."""
        return courriels.filtered(
            lambda m: (m.email_to or "")
            and not any(s in m.email_to for s in signataires))

    # ── le cas d'origine ─────────────────────────────────────────────────────
    def test_une_signature_du_parcours_public_avise_le_responsable(self):
        req = self._demande(createur=self.public, source=self.source)
        avant = self._ids_courriels()
        with self._avec_crochet(self.responsable):
            self._signer_tout(req)
        self.assertEqual(req.state, "signed")
        avis = self._avis(self._courriels(avant), self.responsable.email)
        self.assertEqual(len(avis), 1, "un avis, et un seul, au responsable interne")
        self.assertEqual(avis.model, "bf.sign.request")
        self.assertEqual(avis.res_id, req.id)
        self.assertIn(req.name, avis.subject)
        corps = avis.body_html or ""
        self.assertIn("Entente de confidentialité", corps)
        self.assertIn("signataire@example.com", corps)
        self.assertIn(req.hash_signed, corps)
        self.assertIn("Dossier source essai", corps)
        pieces = set(avis.attachment_ids.ids)
        self.assertEqual(
            pieces, {req.signed_attachment_id.id, req.certificate_attachment_id.id},
            "le document scellé et son certificat voyagent avec l'avis")
        self.assertFalse(avis.auto_delete,
                         "un échec SMTP doit rester lisible, pas disparaître")

    def test_sans_avis_la_note_du_fil_ne_notifie_personne(self):
        """Le défaut d'origine, mesuré : la note de finalisation reste muette.

        Elle doit le rester (le fil d'une demande peut porter des abonnés
        externes) : c'est l'avis adressé qui porte l'information.
        """
        req = self._demande(createur=self.public, source=self.source)
        with self._avec_crochet(self.responsable):
            self._signer_tout(req)
        note = req.message_ids.filtered(
            lambda m: m.message_type == "notification"
            and "Document signé par tous les signataires" in (m.body or ""))
        self.assertEqual(len(note), 1)
        self.assertTrue(note.subtype_id.internal, "note interne")
        self.assertFalse(note.notification_ids,
                         "une note interne sans destinataire ne notifie personne")

    # ── pas de doublon ───────────────────────────────────────────────────────
    def test_un_createur_interne_n_est_pas_avise_deux_fois(self):
        """Le gabarit « Document signé » le met déjà en copie."""
        req = self._demande(createur=self.responsable)
        gabarit = self.env.ref("bf_sign.mail_template_sign_completed")
        self.assertEqual(
            gabarit.sudo()._render_field("email_cc", req.ids)[req.id],
            self.responsable.email,
            "l'hypothèse de cet essai : le créateur est en copie")
        self.assertEqual(req._internal_notice_users(), self.responsable,
                         "le candidat existe : c'est bien l'exclusion qui tranche")
        avant = self._ids_courriels()
        self._signer_tout(req)
        envois = self._courriels(avant)
        avis = envois.filtered(
            lambda m: (m.email_to or "").find(self.responsable.email) >= 0)
        self.assertFalse(avis, "aucun avis séparé : la copie du gabarit suffit")
        copie = envois.filtered(lambda m: self.responsable.email in (m.email_cc or ""))
        self.assertTrue(copie, "il reste en copie du courriel aux signataires")

    def test_un_responsable_qui_signe_lui_meme_n_est_pas_avise_deux_fois(self):
        req = self._demande(
            createur=self.public, source=self.source,
            signataires=(self.responsable.email,))
        avant = self._ids_courriels()
        with self._avec_crochet(self.responsable):
            self._signer_tout(req)
        avis = self._courriels(avant).filtered(
            lambda m: (m.email_to or "") == self.responsable.partner_id.email_formatted)
        self.assertFalse(avis, "il a déjà reçu le courriel « Document signé »")

    # ── ce que l'avis raconte ────────────────────────────────────────────────
    def test_un_signataire_nomme_par_son_courriel_n_est_pas_repete(self):
        """Le parcours public nomme souvent le signataire par son adresse."""
        req = self._demande(
            createur=self.public, source=self.source, envoyer=False,
            signataires=("visiteur@example.com",),
            noms={"visiteur@example.com": "visiteur@example.com"})
        self.assertEqual(req._notice_signers_label(), "visiteur@example.com")

    def test_un_signataire_nomme_porte_son_nom_et_son_adresse(self):
        req = self._demande(
            createur=self.public, source=self.source, envoyer=False,
            noms={"signataire@example.com": "Camille Exemple"})
        self.assertEqual(req._notice_signers_label(),
                         "Camille Exemple (signataire@example.com)")

    def test_un_modele_source_peut_se_nommer_autrement(self):
        """`_sign_notice_label` : la ligne d'audience d'un transfert nomme le
        transfert, pas le visiteur."""
        def etiquette(self, request):
            return "TRF-0000-00042"
        req = self._demande(createur=self.public, source=self.source)
        self.assertEqual(req._notice_source_label(), self.source.display_name)
        with patch.object(type(self.env["res.partner"]), "_sign_notice_label",
                          etiquette, create=True):
            self.assertEqual(req._notice_source_label(), "TRF-0000-00042")

    def test_une_etiquette_de_source_qui_leve_ne_retient_pas_l_avis(self):
        def etiquette(self, request):
            raise ValueError("étiquette fautive")
        req = self._demande(createur=self.public, source=self.source)
        with patch.object(type(self.env["res.partner"]), "_sign_notice_label",
                          etiquette, create=True):
            self.assertEqual(req._notice_source_label(), "")

    def test_les_destinataires_du_gabarit_sont_lus_pas_supposes(self):
        """`email_to` reste au locataire, et il est LU.

        Les gabarits sont `noupdate` : un locataire qui a redirigé le courriel
        « Document signé » ne verra jamais une montée le remettre. Qui est
        atteint par ce courriel-là ne doit pas recevoir un second avis, et
        c'est la valeur RENDUE du gabarit qui le dit, pas une règle écrite en
        dur.

        ⚠️ La copie, elle, n'est plus au gabarit : elle se calcule à l'envoi
        (`_notice_completion_cc`), parce qu'une valeur `noupdate` appelant une
        méthode du module casserait tout envoi après un retour arrière du code.
        """
        gabarit = self.env.ref("bf_sign.mail_template_sign_completed")
        gabarit.email_to = self.responsable.email
        req = self._demande(createur=self.public, source=self.source)
        with self._avec_crochet(self.responsable):
            self.assertEqual(req._internal_notice_users(), self.responsable,
                             "le candidat existe : c'est la lecture qui tranche")
            avant = self._ids_courriels()
            self._signer_tout(req)
        envois = self._courriels(avant)
        self.assertTrue(
            self._avis(envois, self.responsable.email),
            "le courriel « Document signé » lui est bien adressé")
        self.assertFalse(
            envois.filtered(lambda m: m.subject and "(" in m.subject),
            "et aucun avis interne séparé ne part en plus")

    def test_une_adresse_habillee_compte_comme_la_meme(self):
        """Sur une base réelle, le contact de `__system__` porte `"Nom" <adresse>`."""
        self.responsable.partner_id.email = (
            '"Responsable Interne" <responsable.essai@example.test>')
        req = self._demande(createur=self.responsable)
        self.assertEqual(req._internal_notice_users(), self.responsable,
                         "le candidat existe : c'est bien l'exclusion qui tranche")
        avant = self._ids_courriels()
        self._signer_tout(req)
        avis = self._courriels(avant).filtered(
            lambda m: "responsable.essai@example.test" in (m.email_to or ""))
        self.assertFalse(avis, "la copie du gabarit porte la même personne")

    def test_l_expediteur_de_l_avis_est_rendu_et_non_litteral(self):
        req = self._demande(createur=self.public, source=self.source)
        avant = self._ids_courriels()
        with self._avec_crochet(self.responsable):
            self._signer_tout(req)
        avis = self._avis(self._courriels(avant), self.responsable.email)
        self.assertEqual(len(avis), 1)
        self.assertNotIn("{{", avis.email_from or "")
        self.assertIn("@", avis.email_from or "")

    # ── la copie du gabarit « Document signé » ───────────────────────────────
    def test_la_copie_du_gabarit_ne_nomme_pas_le_compte_systeme(self):
        """`__system__` porte souvent l'adresse des soumissions de formulaire.

        Une demande créée par un cron, par un assistant ou par un script copiait donc
        une boîte collective, et cette copie passait pour « le demandeur est
        averti » : l'avis interne ne partait pas.
        """
        systeme = self.env.ref("base.user_root")
        systeme.partner_id.email = "bonjour@example.test"
        req = self._demande(createur=systeme, source=self.source)
        self.assertEqual(req._notice_completion_cc(), "")
        avant = self._ids_courriels()
        with self._avec_crochet(self.responsable):
            self._signer_tout(req)
        envois = self._courriels(avant)
        self.assertFalse(
            envois.filtered(lambda m: "bonjour@example.test" in (m.email_cc or "")),
            "la boîte collective n'est plus en copie")
        self.assertEqual(len(self._avis(envois, self.responsable.email)), 1,
                         "et l'avis part au responsable que la source désigne")

    def test_la_copie_du_gabarit_nomme_un_createur_interne(self):
        req = self._demande(createur=self.responsable)
        self.assertEqual(req._notice_completion_cc(), self.responsable.email)

    def test_l_avis_porte_un_corps_au_fil(self):
        """`mail.mail` hérite de `mail.message` : sans `body`, l'entrée au fil
        est blanche là où le courriel, lui, est complet."""
        req = self._demande(createur=self.public, source=self.source)
        avant = self._ids_courriels()
        with self._avec_crochet(self.responsable):
            self._signer_tout(req)
        avis = self._avis(self._courriels(avant), self.responsable.email)
        self.assertEqual(len(avis), 1)
        self.assertTrue(avis.body, "le fil doit montrer autre chose qu'un blanc")
        self.assertIn(req.name, avis.body)

    def test_le_gabarit_livre_n_appelle_aucune_methode_du_module(self):
        """🔴 Un `email_cc` `noupdate` qui appellerait une méthode du module
        survivrait à un retour arrière du code et ferait échouer le rendu, donc
        `send_mail`, donc `_finalize` : plus un seul courriel de signature, et
        une erreur au signataire sur un document pourtant scellé. La copie se
        calcule au point d'appel, le gabarit reste tel qu'il était livré."""
        gabarit = self.env.ref("bf_sign.mail_template_sign_completed")
        self.assertEqual(gabarit.email_cc, "{{ object.create_uid.email or '' }}")
        self.assertNotIn("_notice", gabarit.email_cc or "")

    def test_un_gabarit_absent_ne_sert_personne(self):
        """Un gabarit qui n'existe pas n'atteint PERSONNE.

        `_finalize` n'envoie le courriel « Document signé » que si le gabarit
        existe. Compter la copie calculée parmi les « déjà servis » quand il
        n'existe pas écartait le créateur d'un avis que rien ne lui avait
        envoyé : zéro courriel, personne d'avisé, c'est-à-dire le défaut
        d'origine rejoué par son propre correctif.
        """
        req = self._demande(createur=self.responsable)
        self.assertEqual(
            req._notice_already_served(self.env["mail.template"],
                                       email_cc=self.responsable.email),
            [])
        gabarit = self.env.ref("bf_sign.mail_template_sign_completed")
        self.env["ir.model.data"].search([
            ("module", "=", "bf_sign"),
            ("name", "=", "mail_template_sign_completed")]).unlink()
        gabarit.unlink()
        avant = self._ids_courriels()
        self._signer_tout(req)
        self.assertEqual(req.state, "signed")
        avis = self._avis(self._courriels(avant), self.responsable.email)
        self.assertEqual(len(avis), 1,
                         "plus rien ne l'atteignait : l'avis doit partir")

    def test_le_crochet_de_source_sous_point_de_sauvegarde(self):
        """Le TROISIÈME point de sauvegarde du lot, celui de la résolution.

        Un crochet de source qui lève une erreur de BASE empoisonnerait le
        curseur AVANT le scellement, comme les deux autres. Un `ValueError` ne
        le mesure pas : le `except` nu l'absorbe déjà.
        """
        def crochet_fautif(self, request):
            self.env.cr.execute("SELECT 1 / 0")
        req = self._demande(createur=self.public, source=self.source)
        with patch.object(type(self.env["res.partner"]), "_sign_notice_users",
                          crochet_fautif, create=True):
            self.assertFalse(req._internal_notice_users())
            # Le curseur est SAIN : une lecture SQL passe encore.
            self.env.cr.execute("SELECT id FROM bf_sign_request WHERE id = %s",
                                (req.id,))
            self.assertEqual(self.env.cr.fetchone()[0], req.id)
            self._signer_tout(req)
        self.assertEqual(req.state, "signed")
        self.env.cr.execute(
            "SELECT state FROM bf_sign_request WHERE id = %s", (req.id,))
        self.assertEqual(self.env.cr.fetchone()[0], "signed")

    def test_l_avis_part_du_meme_expediteur_que_le_courriel_aux_signataires(self):
        """L'avis interne et la lettre aux signataires ont un seul expéditeur.

        ⚠️ Ce qui n'est PAS mesuré ici : `email_from` n'est posé sur le
        `mail.mail` que si le gabarit en rend un, par parité avec
        `send_mail_batch`, qui RETIRE la clé plutôt que d'écrire une valeur
        vide. La différence est réelle au niveau de `mail.mail` (clé absente :
        Odoo résout l'adresse ; clé à `False` : elle reste `False`), mais elle
        est **inobservable ici** : `res.company.email_formatted` n'est jamais
        vide dès que la société a un domaine d'alias, et toutes en ont depuis
        Odoo 17. Un mutant qui réécrirait la valeur en dur passerait donc cet
        essai, et c'est dit ici plutôt que caché derrière un vert.
        """
        req = self._demande(createur=self.public, source=self.source)
        avant = self._ids_courriels()
        with self._avec_crochet(self.responsable):
            self._signer_tout(req)
        envois = self._courriels(avant)
        avis = self._avis(envois, self.responsable.email)
        lettre = envois.filtered(
            lambda m: "signataire@example.com" in (m.email_to or ""))
        self.assertEqual(len(avis), 1)
        self.assertTrue(lettre)
        self.assertIn("@", avis.email_from or "")
        self.assertEqual(avis.email_from, lettre[0].email_from)

    def test_le_defaut_du_mixin_rend_le_createur_pas_un_user_id(self):
        """`user_id` est un nom de champ, pas une sémantique.

        Sur `project.document.distribution`, c'est « l'employé devant accuser
        réception du document », donc le destinataire. Le défaut rend le
        créateur, et un modèle dont le responsable est ailleurs déclare son
        propre crochet.
        """
        self.source.user_id = self.responsable.id
        self.assertEqual(self.source.user_id, self.responsable,
                         "l'hypothèse : la source PORTE un user_id, et il diffère")
        req = self._demande(createur=self.public, source=self.source)
        self.assertEqual(
            BfSignMixin._sign_notice_users(self.source, req),
            self.source.create_uid)

    # ── fail-closed ──────────────────────────────────────────────────────────
    def test_un_modele_source_muet_ne_designe_personne(self):
        """`res_model`/`res_id` s'écrivent par RPC : sans crochet déclaré, rien."""
        req = self._demande(createur=self.public, source=self.source)
        avant = self._ids_courriels()
        self._signer_tout(req)
        self.assertEqual(req.state, "signed")
        self.assertFalse(self._hors_signataires(self._courriels(avant)))
        self.assertFalse(req._internal_notice_users())

    def test_une_demande_sans_source_ne_designe_personne(self):
        req = self._demande(createur=self.public)
        self.assertFalse(req._internal_notice_users())

    def test_un_crochet_qui_leve_ne_fait_pas_tomber_la_signature(self):
        def crochet(self, request):
            raise ValueError("crochet fautif")
        patcheur = patch.object(
            type(self.env["res.partner"]), "_sign_notice_users", crochet, create=True)
        req = self._demande(createur=self.public, source=self.source)
        with patcheur:
            self._signer_tout(req)
        self.assertEqual(req.state, "signed")
        self.assertTrue(req.signed_attachment_id)
        self.assertTrue(req.log_ids.filtered(lambda l: l.event == "finalized"))

    def test_le_point_de_sauvegarde_tient_sur_une_erreur_de_base(self):
        """🔴 Ce que le point de sauvegarde achète, et qu'un `except` nu n'achète pas.

        `_finalize` tient un `SELECT … FOR UPDATE` et le document est scellé
        AVANT l'avis. Une erreur de BASE dans l'avis (ce que lève un
        `psycopg2.Error` relevé par `mail.mail._send`, qui ré-lève au lieu de
        marquer l'échec) empoisonne le curseur : sans point de sauvegarde, la
        validation échoue et la signature est PERDUE. Un essai qui lève un
        `ValueError` ne mesure que le `except`, pas le point de sauvegarde.
        """
        def avis_fautif(self, *args, **kwargs):
            self.env.cr.execute("SELECT 1 / 0")
        req = self._demande(createur=self.public, source=self.source)
        with self._avec_crochet(self.responsable), patch.object(
                type(self.Request), "_notify_internal", avis_fautif):
            self._signer_tout(req)
        self.assertEqual(req.state, "signed")
        self.assertTrue(req.signed_attachment_id)
        # Le curseur est SAIN : une lecture SQL passe encore, donc la
        # transaction du contrôleur se validerait.
        self.env.cr.execute(
            "SELECT state FROM bf_sign_request WHERE id = %s", (req.id,))
        self.assertEqual(self.env.cr.fetchone()[0], "signed")

    def test_le_point_de_sauvegarde_tient_aussi_au_refus(self):
        def avis_fautif(self, *args, **kwargs):
            self.env.cr.execute("SELECT 1 / 0")
        req = self._demande(createur=self.public, source=self.source)
        with self._avec_crochet(self.responsable), patch.object(
                type(self.Request), "_notify_internal", avis_fautif):
            req.register_signer_refusal(req.signer_ids[0], reason="Pas d'accord")
        self.assertEqual(req.state, "refused")
        self.env.cr.execute(
            "SELECT state FROM bf_sign_request WHERE id = %s", (req.id,))
        self.assertEqual(self.env.cr.fetchone()[0], "refused")

    def test_un_modele_source_abstrait_ne_casse_rien(self):
        """`res_model` est du texte libre écrit par RPC. Un modèle ABSTRAIT
        passe le test d'existence, puis la première lecture lève
        `UndefinedTable` : une erreur de BASE, qui emporterait le scellement."""
        req = self._demande(createur=self.public)
        req.sudo().write({"res_model": "mail.thread", "res_id": 1})
        self.assertIsNone(req._sign_source_model())
        self.assertIsNone(req._sign_source_record_for_notice())
        self.assertIsNone(req._sign_source_record())
        self.assertEqual(req._notice_source_label(), "")
        self.assertFalse(req._internal_notice_users())
        self._signer_tout(req)
        self.assertEqual(req.state, "signed")
        self.env.cr.execute(
            "SELECT state FROM bf_sign_request WHERE id = %s", (req.id,))
        self.assertEqual(self.env.cr.fetchone()[0], "signed")

    def test_un_modele_source_inconnu_ne_casse_rien(self):
        req = self._demande(createur=self.public)
        req.sudo().write({"res_model": "modele.qui.n.existe.pas", "res_id": 1})
        self.assertIsNone(req._sign_source_model())
        self.assertFalse(req._internal_notice_users())

    def test_un_avis_qui_leve_ne_fait_pas_tomber_la_signature(self):
        """Le point de sauvegarde autour de l'avis, mesuré sur son échec.

        `_finalize` tient un verrou de ligne : une erreur de base posée là
        emporterait le document scellé lui-même.
        """
        def avis_fautif(self, *args, **kwargs):
            raise ValueError("avis fautif")
        req = self._demande(createur=self.public, source=self.source)
        with self._avec_crochet(self.responsable), patch.object(
                type(self.Request), "_notify_internal", avis_fautif):
            self._signer_tout(req)
        self.assertEqual(req.state, "signed")
        self.assertTrue(req.hash_signed)
        self.assertTrue(req.signed_attachment_id)

    def test_une_personne_de_partage_n_est_jamais_avisee(self):
        portail = self.env["res.users"].create({
            "name": "Portail essai", "login": "portail.essai@example.test",
            "email": "portail.essai@example.test",
            "groups_id": [(6, 0, [self.env.ref("base.group_portal").id])],
        })
        req = self._demande(createur=self.public, source=self.source)
        with self._avec_crochet(portail):
            self.assertFalse(req._internal_notice_users())

    def test_une_personne_sans_adresse_n_est_jamais_avisee(self):
        muet = self.env["res.users"].create({
            "name": "Sans adresse essai", "login": "sans.adresse.essai",
            "groups_id": [(6, 0, [self.groupe_interne.id])],
        })
        muet.partner_id.email = False
        req = self._demande(createur=self.public, source=self.source)
        with self._avec_crochet(muet):
            self.assertFalse(req._internal_notice_users())

    def test_le_compte_systeme_n_est_jamais_avise(self):
        """`__system__` n'est pas quelqu'un, et son contact porte souvent
        l'adresse générique des soumissions de formulaire."""
        systeme = self.env.ref("base.user_root")
        systeme.partner_id.email = "bonjour@example.test"
        req = self._demande(createur=systeme, source=self.source)
        self.assertFalse(req._notice_user_reachable(systeme))
        with self._avec_crochet(self.responsable):
            # Le créateur ne compte pas : c'est la source qui désigne.
            self.assertEqual(req._internal_notice_users(), self.responsable)

    # ── le refus ─────────────────────────────────────────────────────────────
    def test_un_refus_du_parcours_public_avise_le_responsable(self):
        req = self._demande(createur=self.public, source=self.source)
        avant = self._ids_courriels()
        with self._avec_crochet(self.responsable):
            req.register_signer_refusal(req.signer_ids[0], reason="Pas d'accord")
        self.assertEqual(req.state, "refused")
        avis = self._avis(self._courriels(avant), self.responsable.email)
        self.assertEqual(len(avis), 1)
        self.assertIn("refus", (avis.subject or "").lower())

    def test_un_refus_avise_encore_le_createur_interne(self):
        req = self._demande(createur=self.responsable)
        avant = self._ids_courriels()
        req.register_signer_refusal(req.signer_ids[0])
        avis = self._avis(self._courriels(avant), self.responsable.email)
        self.assertEqual(len(avis), 1, "le comportement d'avant est conservé")

    # ── langue ───────────────────────────────────────────────────────────────
    def test_un_destinataire_dans_une_autre_langue_recoit_l_avis_rendu(self):
        """`set_lang` rend le gabarit dans la langue du destinataire.

        ⚠️ `bf_sign` n'a AUCUN fichier `.po` (sa traduction anglaise n'est pas
        livrée) : une personne réglée en anglais reçoit donc le texte FRANÇAIS,
        et c'est ce que cet essai fige. Ce qu'il mesure vraiment, c'est que le
        rendu dans une langue qui n'est pas celle de la session produit bien le
        corps complet, et non un blanc.
        """
        self.responsable.lang = "en_CA"
        req = self._demande(createur=self.public, source=self.source)
        avant = self._ids_courriels()
        with self._avec_crochet(self.responsable):
            self._signer_tout(req)
        avis = self._avis(self._courriels(avant), self.responsable.email)
        self.assertEqual(len(avis), 1)
        self.assertIn(req.name, avis.body_html)
        self.assertIn(req.hash_signed, avis.body_html)
        self.assertIn("Document signé", avis.body_html)
