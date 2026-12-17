"""Page de signature : langue, copie de consultation filigranée, étapes réelles.

Le script de la page (bulle, saisie sur place, barre, flou) s'éprouve au
navigateur ; ces essais tiennent ce que le serveur promet à ce script.
"""
import base64
import io
from unittest.mock import patch

from odoo.tests import HttpCase, tagged

from ..controllers import i18n
from .common import BaseNeuve


def _png(trace=False):
    """Une image de pad : transparente, ou avec un trait visible."""
    from PIL import Image, ImageDraw
    img = Image.new("RGBA", (200, 80), (0, 0, 0, 0))
    if trace:
        ImageDraw.Draw(img).line((20, 60, 180, 20), fill=(17, 24, 31, 255), width=3)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode()


@tagged("post_install", "-at_install", "bf_sign")
class TestLibelles(BaseNeuve, HttpCase):
    """Le dictionnaire lui-même : deux langues, les mêmes clés."""

    def test_meme_cles_en_francais_et_en_anglais(self):
        fr, en = i18n.STRINGS["fr"], i18n.STRINGS["en"]
        self.assertEqual(set(fr), set(en))
        for sous in ("js", "vjs", "types"):
            self.assertEqual(set(fr[sous]), set(en[sous]), sous)

    def test_choix_de_la_langue(self):
        self.assertEqual(i18n.pick(), "fr")
        self.assertEqual(i18n.pick(requested="en"), "en")
        self.assertEqual(i18n.pick(requested="xx", partner_lang="en_US"), "en")
        self.assertEqual(i18n.pick(partner_lang="fr_CA", accept="en-CA,en"), "fr")
        self.assertEqual(i18n.pick(accept="de-DE,en;q=0.8,fr;q=0.9"), "fr")
        self.assertEqual(i18n.pick(accept="de-DE,en;q=0.9,fr;q=0.8"), "en")
        self.assertEqual(i18n.pick(accept="en;q=0,fr;q=0.1"), "fr")
        self.assertEqual(i18n.pick(accept="es"), "fr")


@tagged("post_install", "-at_install", "bf_sign")
class TestExperienceSignataire(BaseNeuve, HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        from reportlab.pdfgen import canvas
        buf = io.BytesIO()
        c = canvas.Canvas(buf)
        c.drawString(72, 720, "Document de test")
        c.showPage()
        c.drawString(72, 720, "Deuxième page")
        c.showPage()
        c.save()
        cls.pdf_b64 = base64.b64encode(buf.getvalue())

    def _request(self, signers=2, order="parallel", otp=False, partner_lang=None, fields=True):
        req = self.env["bf.sign.request"].create({
            "document_file": self.pdf_b64, "document_filename": "contrat.pdf",
            "signing_order": order, "require_signer_otp": otp,
        })
        for i in range(signers):
            vals = {"request_id": req.id, "name": "Signer %d" % i,
                    "email": "signer%d@example.com" % i, "sequence": 10 + i}
            if partner_lang:
                vals["partner_id"] = self.env["res.partner"].create({
                    "name": "Signer %d" % i, "email": "signer%d@example.com" % i,
                    "lang": partner_lang}).id
            signer = self.env["bf.sign.signer"].create(vals)
            self.env["bf.sign.field"].create({
                "request_id": req.id, "signer_id": signer.id, "field_type": "signature",
                "page": 2, "pos_x": 0.1, "pos_y": 0.8, "width": 0.3, "height": 0.08})
            if fields and i == 0:
                self.env["bf.sign.field"].create({
                    "request_id": req.id, "signer_id": signer.id, "field_type": "initials",
                    "page": 1, "pos_x": 0.8, "pos_y": 0.9, "width": 0.1, "height": 0.05})
                self.env["bf.sign.field"].create({
                    "request_id": req.id, "signer_id": signer.id, "field_type": "text",
                    "fill_mode": "signer", "required": True,
                    "page": 1, "pos_x": 0.1, "pos_y": 0.5, "width": 0.4, "height": 0.04})
        req.action_send()
        return req

    def _url(self, req, signer, suffix=""):
        return "/sign/%s/%s%s" % (req.id, signer.access_token, suffix)

    # ── Langue ─────────────────────────────────────────────────────────────────
    def test_page_en_francais_par_defaut(self):
        req = self._request()
        html = self.url_open(self._url(req, req.signer_ids[0])).text
        self.assertIn('<html lang="fr">', html)
        self.assertIn("Signer maintenant", html)
        self.assertIn("Télécharger pour lire", html)
        self.assertIn("/submit?lang=fr", html)

    def test_page_en_anglais_sur_demande_et_l_envoi_le_garde(self):
        req = self._request()
        html = self.url_open(self._url(req, req.signer_ids[0], "?lang=en")).text
        self.assertIn('<html lang="en">', html)
        self.assertIn("Sign now", html)
        self.assertIn("Download to read", html)
        # La langue choisie suit l'envoi et le refus, sinon la page suivante
        # revient en français.
        self.assertIn("/submit?lang=en", html)
        self.assertIn("/refuse?lang=en", html)
        # Les étiquettes par défaut des zones suivent la langue ; une légende
        # écrite par l'expéditeur, non.
        self.assertIn('data-label="Initials"', html)
        self.assertNotIn('data-label="Paraphe"', html)

    def test_page_en_anglais_selon_la_fiche_du_signataire(self):
        self.env["res.lang"].sudo()._activate_lang("en_US")
        req = self._request(partner_lang="en_US")
        html = self.url_open(self._url(req, req.signer_ids[0])).text
        self.assertIn('<html lang="en">', html)

    def test_la_fiche_du_signataire_passe_avant_le_navigateur(self):
        # L'envoi relie chaque signataire à une fiche (créée au besoin, dans la
        # langue de l'expéditeur) : la page suit la langue de l'invitation, et
        # le bouton de langue reste là pour qui lit l'autre.
        req = self._request()
        signer = req.signer_ids[0]
        self.assertEqual(signer.partner_id.lang, "fr_CA")
        url = self._url(req, signer)
        html = self.url_open(url, headers={"Accept-Language": "en-CA,en;q=0.9"}).text
        self.assertIn('<html lang="fr">', html)
        self.assertIn("?lang=en", html)
        signer.partner_id.lang = False
        html = self.url_open(url, headers={"Accept-Language": "en-CA,en;q=0.9"}).text
        self.assertIn('<html lang="en">', html)

    def test_attente_du_tour_en_anglais(self):
        req = self._request(order="sequential")
        second = req.signer_ids.sorted("sequence")[1]
        html = self.url_open(self._url(req, second, "?lang=en")).text
        self.assertIn("It is not your turn yet", html)

    def test_signature_puis_confirmation_dans_la_meme_langue(self):
        req = self._request(signers=2, fields=False)
        first = req.signer_ids.sorted("sequence")[0]
        res = self.url_open(self._url(req, first, "/submit?lang=en"), data={
            "signature": "data:image/png;base64," + _png(trace=True), "consent": "on", "lang": "en",
        }, allow_redirects=False)
        self.assertIn(res.status_code, (302, 303))
        self.assertTrue(res.headers["Location"].endswith("/done?lang=en"), res.headers["Location"])
        html = self.url_open(self._url(req, first, "/done?lang=en")).text
        self.assertIn("Signature recorded", html)
        # L'heure part en UTC dans un attribut : le navigateur l'affiche à
        # l'heure locale, le texte UTC reste en repli.
        self.assertIn('datetime="%s"' % first.signed_on.strftime("%Y-%m-%dT%H:%M:%SZ"), html)
        self.assertIn("UTC", html)

    def test_page_de_verification_en_anglais(self):
        req = self._request(signers=1, fields=False)
        Report = type(self.env["ir.actions.report"])
        with patch.object(Report, "_render_qweb_pdf",
                          return_value=(base64.b64decode(self.pdf_b64), "pdf")):
            req.register_signer_signature(req.signer_ids, _png(), None, True,
                                          ip="1.2.3.4", user_agent="essai")
        url = "/sign/verify/" + req._verify_url().split("/sign/verify/", 1)[1]
        self.assertIn("Ce que nous pouvons attester", self.url_open(url).text)
        html = self.url_open(url, headers={"Accept-Language": "en"}).text
        self.assertIn('<html lang="en">', html)
        self.assertIn("What we can attest", html)
        self.assertIn("Compare your copy", html)

    # ── Étapes montrées pendant l'envoi : celles que le serveur exécute ───────
    def _etapes(self, html):
        import re
        return re.findall(r'<li class="bf-step">.*?<span>(.*?)</span></li>', html)

    def test_etapes_d_un_signataire_qui_n_est_pas_le_dernier(self):
        req = self._request(signers=2)
        html = self.url_open(self._url(req, req.signer_ids.sorted("sequence")[0])).text
        etapes = self._etapes(html)
        self.assertEqual(len(etapes), 3, etapes)
        self.assertNotIn("Production du certificat de signature", html)

    def test_etapes_du_dernier_signataire_jusqu_au_scellement(self):
        req = self._request(signers=2, fields=False)
        first, last = req.signer_ids.sorted("sequence")
        Report = type(self.env["ir.actions.report"])
        with patch.object(Report, "_render_qweb_pdf",
                          return_value=(base64.b64decode(self.pdf_b64), "pdf")):
            req.register_signer_signature(first, _png(), None, True, ip="1.2.3.4", user_agent="essai")
        etapes = self._etapes(self.url_open(self._url(req, last)).text)
        self.assertIn("Apposition des signatures sur le document", etapes)
        self.assertIn("Production du certificat de signature", etapes)
        self.assertEqual(etapes[-1], "Envoi de la copie signée")
        # L'horodatage tiers n'est montré que s'il est actif.
        self.assertNotIn("Horodatage par une autorité tierce", etapes)
        self.env["ir.config_parameter"].sudo().set_param("bf_sign.rfc3161_enabled", "1")
        etapes = self._etapes(self.url_open(self._url(req, last)).text)
        self.assertIn("Horodatage par une autorité tierce", etapes)

    def test_etapes_en_sequentiel_annoncent_l_invitation_suivante(self):
        req = self._request(signers=2, order="sequential")
        etapes = self._etapes(self.url_open(self._url(req, req.signer_ids.sorted("sequence")[0])).text)
        self.assertEqual(etapes[-1], "Invitation au signataire suivant")

    # ── Copie de consultation filigranée ──────────────────────────────────────
    def _texte(self, pdf_bytes):
        from PyPDF2 import PdfReader
        return [p.extract_text() or "" for p in PdfReader(io.BytesIO(pdf_bytes)).pages]

    def test_copie_de_consultation_filigranee_sur_chaque_page(self):
        req = self._request()
        res = self.url_open(self._url(req, req.signer_ids[0], "/preview"))
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.headers["Content-Type"], "application/pdf")
        self.assertIn("attachment", res.headers["Content-Disposition"])
        self.assertIn("NON%20VALIDE%20POUR%20SIGNATURE", res.headers["Content-Disposition"])
        pages = self._texte(res.content)
        self.assertEqual(len(pages), 2)
        for texte in pages:
            self.assertIn("NON VALIDE POUR SIGNATURE", texte)
            self.assertIn("non valide pour signature", texte)

    def test_copie_de_consultation_en_anglais(self):
        req = self._request()
        res = self.url_open(self._url(req, req.signer_ids[0], "/preview?lang=en"))
        for texte in self._texte(res.content):
            self.assertIn("NOT VALID FOR SIGNATURE", texte)

    def test_copie_de_consultation_ne_touche_pas_au_document(self):
        req = self._request()
        avant = (req.document_file, req.hash_original)
        self.url_open(self._url(req, req.signer_ids[0], "/preview"))
        self.assertEqual((req.document_file, req.hash_original), avant)
        self.assertTrue(req._document_intact())

    def test_copie_de_consultation_memes_portes_que_le_document(self):
        req = self._request(otp=True)
        self.assertEqual(self.url_open(self._url(req, req.signer_ids[0], "/preview")).status_code, 404)
        req = self._request()
        req.sudo().state = "cancelled"
        self.assertEqual(self.url_open(self._url(req, req.signer_ids[0], "/preview")).status_code, 404)
        self.assertEqual(self.url_open("/sign/%s/mauvais-jeton/preview" % req.id).status_code, 404)

    # ── Repli sans script : les cartes d'origine sont toujours là ─────────────
    def test_les_cartes_d_origine_restent_dans_la_page(self):
        req = self._request()
        html = self.url_open(self._url(req, req.signer_ids[0])).text
        for id_ in ("bf_card_signature", "bf_card_initials", "bf_card_fill",
                    "bf_card_consent", "bf_submit_classic", "bf_refuse_form"):
            self.assertIn('id="%s"' % id_, html)
        # Sans script, rien ne cache les cartes : la règle qui les masque
        # n'agit que sous la classe posée par le script.
        self.assertIn(".bf-js #bf_classic", html)

    # ── Gardes de l'envoi public : ce que le navigateur exige, le serveur aussi ─
    def _post(self, req, signer, **data):
        data.setdefault("consent", "on")
        return self.url_open(self._url(req, signer, "/submit"), data=data, allow_redirects=False)

    def test_une_signature_transparente_est_refusee(self):
        req = self._request(signers=2, fields=False)
        first = req.signer_ids.sorted("sequence")[0]
        res = self._post(req, first, signature="data:image/png;base64," + _png())
        self.assertEqual(res.status_code, 200)
        self.assertIn("La signature reçue est vide", res.text)
        self.assertIn('id="bf_server_err"', res.text)
        self.assertNotEqual(first.state, "signed")
        self.assertFalse(first.signed_on)
        # Une image démesurée n'est pas une signature non plus, même tracée.
        from PIL import Image, ImageDraw
        img = Image.new("LA", (2500, 2000), (0, 0))
        ImageDraw.Draw(img).line((10, 10, 2400, 1900), fill=(0, 255), width=3)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        geante = base64.b64encode(buf.getvalue()).decode()
        res = self._post(req, first, signature="data:image/png;base64," + geante)
        self.assertIn("La signature reçue est vide", res.text)
        self.assertFalse(first.signed_on)

    def test_le_paraphe_est_exige_par_le_serveur(self):
        req = self._request(signers=2)  # le premier a un pavé de paraphe
        first = req.signer_ids.sorted("sequence")[0]
        sig = "data:image/png;base64," + _png(trace=True)
        champ = req.field_ids.filtered(lambda f: f.field_type == "text")
        valeurs = {"field_%s" % champ.id: "Atelier"}
        res = self._post(req, first, signature=sig, **valeurs)
        self.assertIn("Le paraphe est requis", res.text)
        res = self._post(req, first, signature=sig, initials="data:image/png;base64," + _png(), **valeurs)
        self.assertIn("Le paraphe est requis", res.text)
        self.assertFalse(first.signed_on)
        res = self._post(req, first, signature=sig, initials=sig, **valeurs)
        self.assertIn(res.status_code, (302, 303))
        self.assertTrue(first.signed_on)

    def test_pas_d_apposition_annoncee_sans_pave_ni_qr(self):
        from ..controllers.main import BfSignController
        req = self.env["bf.sign.request"].create({
            "document_file": self.pdf_b64, "document_filename": "c.pdf", "verify_qr": False})
        signer = self.env["bf.sign.signer"].create({
            "request_id": req.id, "name": "Seul", "email": "seul@example.com"})
        etapes = BfSignController()._submit_steps(req, signer, False, i18n.strings("fr"))
        self.assertNotIn("Apposition des signatures sur le document", etapes)
        self.assertIn("Production du certificat de signature", etapes)
        req.verify_qr = True
        etapes = BfSignController()._submit_steps(req, signer, False, i18n.strings("fr"))
        self.assertIn("Apposition des signatures sur le document", etapes)

    def test_filigrane_d_une_page_tournee_et_rognee(self):
        from PyPDF2 import PdfReader, PdfWriter
        r = PdfReader(io.BytesIO(base64.b64decode(self.pdf_b64)))
        w = PdfWriter()
        p1, p2 = r.pages
        p1.rotate(90)
        p2.cropbox.lower_left = (40, 120)
        p2.cropbox.upper_right = (500, 700)
        w.add_page(p1)
        w.add_page(p2)
        out = io.BytesIO()
        w.write(out)
        marque = self.env["bf.sign.request"]._watermark_pdf(out.getvalue(), "NON VALIDE", "bandeau")
        pages = PdfReader(io.BytesIO(marque)).pages
        self.assertEqual(len(pages), 2)
        # La rotation et le rognage d'origine sont gardés, la marque est ajoutée.
        self.assertEqual(int(pages[0].rotation) % 360, 90)
        self.assertEqual(float(pages[1].cropbox.width), 460)
        for page in pages:
            texte = page.extract_text() or ""
            self.assertIn("NON VALIDE", texte)
            self.assertIn("bandeau", texte)
