"""Opacité du filigrane réglable par marque.

À 12 % (la valeur codée en dur jusqu'à la 18.0.1.30.1), le filigrane gênait la
lecture d'un diagramme dense. La marque porte
désormais `watermark_opacity`, en pour cent, défaut 12.

Ce qui est vérifié ici, en lisant le PDF RENDU et non l'appel :

* l'opacité de la marque atteint le filigrane diagonal du PDF servi ;
* la ligne de pied, qui nomme le destinataire, garde son opacité lisible ;
* le défaut ne change pas l'apparence d'une marque existante ;
* 0 et 101 sont refusés : un 0 % servirait un PDF « estampé » sans rien de
  visible, et la marque croirait identifier ses destinataires.
"""
import io
from unittest.mock import MagicMock, patch

from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, tagged
from odoo.tools import pdf as otools_pdf

from odoo.addons.bf_securetransfer.models import pdf_watermark

S3_MOD = "odoo.addons.bf_securetransfer.models.s3"

# Opacité de la ligne de pied, fixée dans pdf_watermark : elle ne suit pas la
# marque, et c'est voulu.
FOOTER_ALPHA = 0.55


def _minimal_pdf():
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    doc = canvas.Canvas(buf)
    doc.drawString(72, 720, "QA")
    doc.showPage()
    doc.save()
    return buf.getvalue()


def _fill_alphas(pdf_bytes):
    """Les opacités de remplissage (/ca) que le PDF déclare, page par page.

    Lues dans les ressources ExtGState de chaque page, là où un lecteur PDF
    les prend : c'est ce que voit le destinataire, pas ce que le code a
    demandé."""
    reader = otools_pdf.PdfReader(io.BytesIO(pdf_bytes))
    pages = []
    for page in reader.pages:
        found = set()
        resources = page.get("/Resources")
        resources = resources.get_object() if resources is not None else {}
        states = resources.get("/ExtGState")
        states = states.get_object() if states is not None else {}
        for state in states.values():
            state = state.get_object()
            if "/ca" in state:
                found.add(round(float(state["/ca"]), 4))
        pages.append(found)
    return pages


@tagged("post_install", "-at_install")
class TestFiligraneOpacite(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.brand = cls.env.ref("bf_securetransfer.brand_default")
        icp = cls.env["ir.config_parameter"].sudo()
        icp.set_param("bf_securetransfer.quota_daily_transfers_per_ip", "500")
        icp.set_param("bf_securetransfer.quota_daily_transfers_per_sender", "500")
        icp.set_param("bf_securetransfer.quota_daily_bytes_per_ip_mb", "1000000")

    # ------------------------------------------------------------ outils
    def _active(self, filename="contrat.pdf", size=4096, brand=None):
        t = self.env["secure.transfer"].api_create(
            brand or self.brand, {
                "sender_name": "Test Sender",
                "sender_email": "sender@example.com",
                "recipient_emails": "dest@example.com",
                "message": "Bonjour",
                "retention_days": 7,
            }, "203.0.113.10", "test-suite/1.0", "fr_CA",
        )
        f = t._register_file(filename, size)
        head = {"size": size, "etag": "etag-qa"}
        with patch(S3_MOD + ".head_object",
                   side_effect=lambda env, key: head if key == f.s3_key else None):
            t.action_finalize()
        return t

    def _served(self, transfer):
        client = MagicMock()
        client.get_object.return_value = {"Body": io.BytesIO(_minimal_pdf())}
        with patch(S3_MOD + ".client", return_value=client), \
                patch(S3_MOD + ".params", return_value={"bucket": "b"}):
            return transfer._stamped_download_bytes(
                transfer.file_ids, ip="203.0.113.7")

    # ------------------------------------------------------------ la marque
    def test_le_defaut_garde_l_ancienne_apparence(self):
        """Une marque créée sans rien dire garde les 12 % d'avant : la montée
        ne change pas l'apparence des PDF déjà servis par un locataire."""
        brand = self.env["secure.transfer.brand"].create({
            "name": "QA défaut essai", "slug": "qa-defaut-essai"})
        self.assertEqual(brand.watermark_opacity, 12)
        self.assertEqual(pdf_watermark.DEFAULT_OPACITY, 0.12)

    def test_zero_et_au_dela_de_cent_sont_refuses(self):
        for valeur in (0, -5, 101):
            with self.subTest(valeur=valeur), \
                    self.assertRaises(ValidationError), \
                    self.env.cr.savepoint():
                self.brand.watermark_opacity = valeur
                self.brand.flush_recordset(["watermark_opacity"])

    def test_les_bornes_sont_acceptees(self):
        for valeur in (1, 3, 100):
            self.brand.watermark_opacity = valeur
            self.brand.flush_recordset(["watermark_opacity"])
            self.assertEqual(self.brand.watermark_opacity, valeur)

    # ------------------------------------------------------------ le PDF servi
    def test_l_opacite_de_la_marque_atteint_le_pdf_servi(self):
        """Le chemin réel du téléchargement : la marque à 3 %, le PDF servi
        porte 0.03 pour la diagonale et garde la ligne de pied lisible."""
        t = self._active()
        self.brand.watermark_downloads = True
        self.brand.watermark_opacity = 3
        out = self._served(t)
        self.assertIsNotNone(out, "le PDF doit être estampé, pas servi nu")
        alphas = _fill_alphas(out)[0]
        self.assertIn(0.03, alphas)
        self.assertNotIn(0.12, alphas,
                         "l'ancienne opacité codée en dur ne doit plus sortir")
        self.assertIn(FOOTER_ALPHA, alphas,
                      "la ligne de pied qui nomme le destinataire reste lisible")

    def test_une_autre_marque_garde_ses_12_pour_cent(self):
        """Baisser l'opacité d'une marque ne touche pas les autres : deux
        marques, deux transferts servis, et les opacités ne se croisent pas.
        Un appelant qui lirait l'opacité ailleurs que sur la marque DU
        transfert (la marque par défaut, la première de la société, un
        paramètre global) rendrait la même valeur aux deux."""
        autre = self.brand.copy({
            "name": "QA autre marque essai", "slug": "qa-autre-essai",
            "domain": False, "is_default": False,
        })
        self.brand.write({"watermark_downloads": True, "watermark_opacity": 3})
        autre.write({"watermark_downloads": True, "watermark_opacity": 12})
        bas = _fill_alphas(self._served(self._active()))[0]
        haut = _fill_alphas(self._served(self._active(brand=autre)))[0]
        self.assertIn(0.03, bas)
        self.assertNotIn(0.12, bas)
        self.assertIn(0.12, haut)
        self.assertNotIn(0.03, haut)

    # ------------------------------------------------------------ la fonction
    def test_la_fonction_refuse_une_opacite_hors_bornes(self):
        """Dernier rempart si une valeur hors bornes passait la contrainte
        (écriture SQL directe) : l'estampage lève, et l'appelant sert le
        fichier nu en le journalisant, comme pour tout échec d'estampage."""
        for valeur in (0, 1.5):
            with self.subTest(valeur=valeur), self.assertRaises(ValueError):
                pdf_watermark.stamp_pdf_bytes(
                    _minimal_pdf(), ["QA"], opacity=valeur)

    def test_la_fonction_sans_opacite_garde_12_pour_cent(self):
        """Un appelant d'avant la 1.31 (sans l'argument) garde l'apparence
        d'avant."""
        out = pdf_watermark.stamp_pdf_bytes(_minimal_pdf(), ["QA"])
        self.assertIn(0.12, _fill_alphas(out)[0])
