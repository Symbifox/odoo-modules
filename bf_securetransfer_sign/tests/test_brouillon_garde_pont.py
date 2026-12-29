"""Les refus du pont protègent aussi le chemin du brouillon.

Le socle fait repasser « Garder comme brouillon » (`action_save_draft`) par
`action_send()`, avec un drapeau de contexte, pour que toute surcharge d'un
module pont le protège par construction. L'invariant est tenu de façon
générique dans le socle ; ces essais le prouvent sur les deux refus RÉELS de
ce pont, là où ils vivent :

* une entente exigée alors que la marque n'a aucun document à signer ;
* une entente exigée avec des visiteurs identifiés par mobile seulement.

Avant ce routage, le brouillon partait droit dans `_compose()` : il gardait un
envoi que l'envoi direct aurait refusé, et le refus ne tombait jamais, puisque
l'envoi d'un brouillon passe ensuite par `action_finalize()`.

`_compose` est espionné : le refus doit tomber AVANT toute composition, donc
avant le moindre octet téléversé. Un `assertRaises` seul ne le prouverait pas,
puisque son point de sauvegarde annule aussi ce que le bloc a écrit.
"""
import base64
import io
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged


def _pdf_bytes():
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    doc = canvas.Canvas(buf)
    doc.drawString(72, 720, "ENTENTE DE CONFIDENTIALITE")
    doc.showPage()
    doc.save()
    return buf.getvalue()


@tagged("post_install", "-at_install")
class TestBrouillonGardePont(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.brand = cls.env.ref("bf_securetransfer.brand_default")
        cls.brand.write({
            "allow_open_audience": True,
            "allow_audience_sms": True,
            "audience_max_default": 50,
            "audience_domains": False,
            "nda_required": False,
            "nda_document": base64.b64encode(_pdf_bytes()),
            "nda_filename": "entente.pdf",
        })

    def _wizard(self, **vals):
        # Avec une pièce : bf_securetransfer refuse un message seul en clair
        # dès la création (18.0.1.32.0), avant les refus mesurés ici.
        piece = self.env["ir.attachment"].create({
            "name": "piece.pdf", "raw": b"%PDF-1.4 essai",
            "res_model": "secure.transfer.send.wizard", "res_id": 0})
        base = {
            "brand_id": self.brand.id,
            "sender_email": "expediteur@example.com",
            "message": "x",
            "attachment_ids": [(6, 0, piece.ids)],
            "audience_mode": "open",
            "audience_max": 5,
            "audience_allow_sms": False,
            "nda_required": True,
        }
        base.update(vals)
        return self.env["secure.transfer.send.wizard"].create(base)

    def _garder(self, wizard):
        """Garder comme brouillon, `_compose` espionné. Rend (refus, espion)."""
        Wizard = type(wizard)
        with patch.object(Wizard, "_compose", autospec=True,
                          return_value={"type": "ir.actions.act_window_close"}) as espion:
            try:
                wizard.action_save_draft()
            except UserError as refus:
                return refus, espion
        return None, espion

    def test_garder_refuse_une_entente_avec_des_visiteurs_mobiles(self):
        refus, espion = self._garder(self._wizard(audience_allow_sms=True))
        self.assertTrue(refus, "le brouillon a été gardé malgré le refus du pont")
        espion.assert_not_called()

    def test_garder_refuse_une_entente_sans_document(self):
        wizard = self._wizard()
        # Le document disparaît APRÈS l'ouverture de l'assistant : c'est le
        # cas que le refus du pont attrape (la marque a perdu son entente).
        self.brand.nda_document = False
        wizard.invalidate_recordset()
        if wizard.nda_available:
            self.skipTest("l'assistant porte encore une entente disponible")
        refus, espion = self._garder(wizard)
        self.assertTrue(refus, "le brouillon a été gardé sans entente à signer")
        espion.assert_not_called()

    def test_temoin_un_brouillon_valide_atteint_la_composition(self):
        """Témoin : sans motif de refus, le brouillon arrive bien à
        `_compose`, en mode brouillon. Sans lui, les deux essais ci-dessus
        passeraient aussi si `action_save_draft` ne composait jamais rien."""
        refus, espion = self._garder(self._wizard())
        self.assertIsNone(refus, refus)
        espion.assert_called_once()
        self.assertEqual(espion.call_args.kwargs.get("keep_draft"), True)
