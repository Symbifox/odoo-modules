"""RENC-002 efface aussi les tours de parole.

Les tours (nom du locuteur, début, fin) viennent de l'enregistrement, comme
la transcription : le registre disait la matière première purgée alors
qu'ils survivaient.
"""
import json

from odoo.tests import TransactionCase, tagged

TOURS = json.dumps({"version": 1, "source": "diarization",
                    "segments": [["Alice Essai", 0.0, 12.5], ["Bruno Essai", 12.5, 30.0]]})


@tagged("post_install", "-at_install")
class TestPurgeDesTours(TransactionCase):

    def _cr(self, **vals):
        base = {"name": "Rencontre enregistrée (tours)", "date": "2025-01-10 15:00:00",
                "source_type": "audio", "report_state": "sent",
                "speaking_segments_json": TOURS}
        base.update(vals)
        return self.env["meeting.record"].create(base)

    def _entree(self, cr):
        return self.env["privacy.destruction.register"].sudo().search([
            ("res_model", "=", "meeting.record"), ("res_id", "=", cr.id)])

    def test_la_purge_vide_la_transcription_et_les_tours(self):
        cr = self._cr(verbatim="Alice : bonjour.\nBruno : bonjour.")
        self.assertTrue(cr._privacy_purge_raw_material(reason="essai"))
        self.assertFalse(cr.verbatim)
        self.assertFalse(cr.speaking_segments_json)
        self.assertFalse(cr.speaking_turns_sig)
        self.assertFalse(cr.speaking_stats_json)
        entree = self._entree(cr)
        self.assertEqual(len(entree), 1)
        self.assertIn("speaking_segments_json", entree.res_field)
        self.assertIn("tours de parole", entree.document_description)
        self.assertTrue(cr.privacy_raw_material_purged)

    def test_un_compte_rendu_qui_n_a_plus_que_ses_tours_est_purge(self):
        cr = self._cr()
        self.assertFalse(cr.privacy_raw_material_purged)
        self.assertTrue(cr._privacy_purge_raw_material())
        self.assertFalse(cr.speaking_segments_json)
        entree = self._entree(cr)
        self.assertEqual(entree.res_field,
                         "speaking_segments_json, speaking_turns_sig, speaking_stats_json")
        self.assertNotIn("environ 0 caractères", entree.document_description)

    def test_le_cron_prend_un_compte_rendu_qui_n_a_plus_que_ses_tours(self):
        cr = self._cr()
        self.env["meeting.record"]._cron_privacy_purge_raw_material()
        self.assertFalse(cr.speaking_segments_json)

    def test_sans_tours_ni_transcription_rien_n_est_certifie(self):
        cr = self._cr(speaking_segments_json=False)
        self.assertFalse(cr._privacy_purge_raw_material())
        self.assertFalse(self._entree(cr))
