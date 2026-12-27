"""La forme du consentement (exprès ou implicite) est consignée, et lue.

Audit du 2026-12-25, B4 : `requires_express_opt_in` était un drapeau que personne ne lisait,
et rien ne disait si un accord était exprès ou déduit d'un avis. Le dernier mot d'une
personne (un refus tient tant qu'elle n'a pas dit oui) sert au consentement implicite et,
dans les ponts, au blocage d'un enregistrement.
"""
from datetime import timedelta

from odoo import fields
from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, tagged

from .test_refusal_closes_link import RefusalFixture


@tagged("post_install", "-at_install", "privacy_consent")
class TestFormeDuConsentement(TransactionCase, RefusalFixture):

    def setUp(self):
        super().setUp()
        self._build_fixture()
        self.purpose.requires_express_opt_in = False
        self.expres = self.env["privacy.purpose"].create({
            "code": "EXPRES_loi25",
            "name": "Finalité d'essai à consentement exprès",
            "default_validity_days": 0,
            "requires_express_opt_in": True,
            "plain_language_summary": "Sensible.",
        })
        self.maintenant = fields.Datetime.now().replace(microsecond=0)

    def _vals(self, **extra):
        vals = {
            "subject_partner_id": self.partner.id,
            "purpose_id": self.purpose.id,
            "notice_id": self.notice.id,
        }
        vals.update(extra)
        return vals

    def _implicite(self, **extra):
        args = {
            "informed_at": self.maintenant - timedelta(days=3),
            "notice_version": self.notice.current_version_id,
        }
        args.update(extra)
        return self.Consent._privacy_grant_implied(self.partner, self.purpose, **args)

    # --- la forme à l'octroi -----------------------------------------------------------

    def test_ne_accorde_est_expres_par_defaut(self):
        consent = self.Consent.create(self._vals(status="granted"))
        self.assertEqual(consent.consent_form, "express")

    def test_un_brouillon_n_a_pas_de_forme(self):
        consent = self.Consent.create(self._vals())
        self.assertFalse(consent.consent_form, "rien n'est accordé : aucune forme à dire")

    def test_un_import_reste_sans_forme(self):
        consent = self.Consent.create(self._vals(status="granted", collection_method="import"))
        self.assertFalse(consent.consent_form, "personne ne sait comment un accord importé a été donné")

    def test_une_forme_nommee_est_gardee(self):
        consent = self.Consent.create(self._vals(
            status="granted", consent_form="implied", collection_method="notice",
            informed_at=self.maintenant - timedelta(days=1)))
        self.assertEqual(consent.consent_form, "implied")

    def test_devenir_accorde_pose_la_forme_expresse(self):
        consent = self.Consent.create(self._vals())
        consent.action_grant()
        self.assertEqual(consent.consent_form, "express")

    def test_devenir_accorde_par_import_reste_sans_forme(self):
        consent = self.Consent.create(self._vals(collection_method="import"))
        consent.write({"status": "granted", "granted_at": self.maintenant})
        self.assertFalse(consent.consent_form)

    def test_une_forme_deja_consignee_n_est_pas_reecrite_a_l_octroi(self):
        """Dire « exprès » d'un accord implicite serait l'erreur grave : la forme consignée
        reste, et qui réaccorde nomme la forme du nouveau geste."""
        consent = self._implicite()
        self.assertEqual(consent.consent_form, "implied")
        consent.write({"status": "expired"})
        consent.write({"status": "granted", "granted_at": self.maintenant})
        self.assertEqual(consent.consent_form, "implied")
        consent.write({"status": "expired"})
        consent.write({"status": "granted", "granted_at": self.maintenant,
                       "consent_form": "express"})
        self.assertEqual(consent.consent_form, "express")

    def test_une_demande_preparee_implicite_le_reste_a_l_octroi(self):
        consent = self.Consent.create(self._vals(
            status="pending", consent_form="implied", collection_method="notice",
            informed_at=self.maintenant - timedelta(days=1)))
        consent.write({"status": "granted", "granted_at": self.maintenant})
        self.assertEqual(consent.consent_form, "implied")

    def test_reecrire_accorde_ne_change_pas_la_forme(self):
        consent = self._implicite()
        consent.write({"status": "granted"})
        self.assertEqual(consent.consent_form, "implied",
                         "écrire le même statut ne décide rien")

    # --- la finalité à consentement exprès ---------------------------------------------

    def test_finalite_expresse_refuse_un_implicite_a_la_creation(self):
        with self.assertRaises(ValidationError):
            self.Consent.create({
                "subject_partner_id": self.partner.id,
                "purpose_id": self.expres.id,
                "status": "granted",
                "consent_form": "implied",
            })

    def test_finalite_expresse_refuse_un_implicite_a_l_ecriture(self):
        consent = self.Consent.create({
            "subject_partner_id": self.partner.id,
            "purpose_id": self.expres.id,
            "status": "granted",
        })
        self.assertEqual(consent.consent_form, "express")
        with self.assertRaises(ValidationError):
            consent.write({"consent_form": "implied"})
            consent.flush_recordset()

    def test_finalite_expresse_refuse_le_consentement_deduit_d_un_avis(self):
        with self.assertRaises(ValidationError):
            self.Consent._privacy_grant_implied(
                self.partner, self.expres, informed_at=self.maintenant)

    def test_rendre_expresse_une_finalite_ne_casse_pas_un_refus_implicite(self):
        """La contrainte ne vise que les ACCORDS : un implicite retiré depuis reste lisible."""
        consent = self._implicite()
        consent.write({"status": "withdrawn", "withdrawn_at": self.maintenant})
        self.purpose.requires_express_opt_in = True
        consent.write({"notes": "relu"})
        self.assertEqual(consent.consent_form, "implied")

    # --- le consentement déduit d'un avis ----------------------------------------------

    def test_implicite_cree_un_accord_date_et_prouve(self):
        informe = self.maintenant - timedelta(days=3)
        accord = self.maintenant - timedelta(hours=1)
        consent = self._implicite(informed_at=informe, granted_at=accord)
        self.assertEqual(consent.status, "granted")
        self.assertEqual(consent.consent_form, "implied")
        self.assertEqual(consent.collection_method, "notice")
        self.assertEqual(consent.granted_at, accord)
        self.assertEqual(consent.informed_at, informe)
        self.assertEqual(consent.notice_version_id, self.notice.current_version_id)
        self.assertEqual(consent.expires_at, accord + timedelta(days=180),
                         "l'échéance du lot 2 vaut aussi pour un implicite")
        preuve = consent.evidence_ids
        self.assertEqual(len(preuve), 1)
        self.assertEqual(preuve.evidence_type, "notice_sent")
        self.assertEqual(preuve.consent_action, "inform")
        self.assertEqual(preuve.collected_at, informe, "la preuve porte la date de l'information")
        self.assertIn(self.notice.current_version_id.display_name, preuve.note,
                      "la preuve nomme la version réellement montrée")
        self.assertTrue(preuve.evidence_hash)
        self.assertGreaterEqual(preuve.create_date, consent.create_date,
                                "la preuve naît après le consentement")

    def test_implicite_ne_passe_pas_par_dessus_un_refus(self):
        refus = self.Consent.create(self._vals(
            status="refused", refused_at=self.maintenant - timedelta(days=10)))
        avant = self.Consent.search_count([("subject_partner_id", "=", self.partner.id)])
        rendu = self._implicite()
        self.assertFalse(rendu, "le silence ne renverse pas un non")
        self.assertEqual(
            self.Consent.search_count([("subject_partner_id", "=", self.partner.id)]), avant)
        self.assertEqual(refus.status, "refused")

    def test_implicite_ne_passe_pas_par_dessus_un_retrait(self):
        self.Consent.create(self._vals(
            status="withdrawn", granted_at=self.maintenant - timedelta(days=30),
            withdrawn_at=self.maintenant - timedelta(days=5)))
        self.assertFalse(self._implicite())

    def test_implicite_apres_un_oui_posterieur_au_refus(self):
        """Refus, puis oui exprès, puis ce oui échoit : le dernier mot est un oui passé."""
        self.Consent.create(self._vals(
            status="refused", refused_at=self.maintenant - timedelta(days=400)))
        self.Consent.create(self._vals(
            status="expired", granted_at=self.maintenant - timedelta(days=300),
            expires_at=self.maintenant - timedelta(days=100)))
        consent = self._implicite()
        self.assertTrue(consent, "un accord échu est un oui passé, pas un refus")
        self.assertEqual(consent.consent_form, "implied")

    def test_implicite_rend_l_accord_en_vigueur_sans_doublon(self):
        premier = self._implicite()
        second = self._implicite()
        self.assertEqual(premier, second)
        expres = self.Consent.create({
            "subject_partner_id": self.partner.copy({"email": "autre-loi25@example.invalid"}).id,
            "purpose_id": self.purpose.id, "status": "granted",
        })
        rendu = self.Consent._privacy_grant_implied(
            expres.subject_partner_id, self.purpose, informed_at=self.maintenant)
        self.assertEqual(rendu, expres, "un accord exprès en vigueur n'est pas doublé d'un implicite")
        self.assertEqual(rendu.consent_form, "express")

    def test_implicite_remplace_un_accord_echu_a_sa_date(self):
        """Statut encore « accordé » mais échéance passée (le cron n'a pas tourné) : pas en vigueur."""
        vieux = self.Consent.create(self._vals(
            status="granted", granted_at=self.maintenant - timedelta(days=400),
            expires_at=self.maintenant - timedelta(days=1)))
        neuf = self._implicite()
        self.assertTrue(neuf)
        self.assertNotEqual(neuf, vieux)

    # --- le dernier mot ----------------------------------------------------------------

    def test_refus_en_vigueur_est_le_dernier_mot(self):
        refus = self.Consent.create(self._vals(
            status="refused", refused_at=self.maintenant - timedelta(days=2)))
        self.Consent.create(self._vals(
            status="granted", granted_at=self.maintenant - timedelta(days=20)))
        debout = self.Consent._privacy_standing_refusals(self.partner, self.purpose)
        self.assertEqual(debout, refus, "un refus plus récent que l'accord tient")

    def test_refus_renverse_par_un_oui_plus_recent(self):
        self.Consent.create(self._vals(
            status="refused", refused_at=self.maintenant - timedelta(days=20)))
        self.Consent.create(self._vals(
            status="granted", granted_at=self.maintenant - timedelta(days=2)))
        self.assertFalse(self.Consent._privacy_standing_refusals(self.partner, self.purpose))

    def test_demande_en_attente_ne_dit_rien(self):
        refus = self.Consent.create(self._vals(
            status="refused", refused_at=self.maintenant - timedelta(days=20)))
        self.Consent.create(self._vals(status="pending", requested_at=self.maintenant))
        self.assertEqual(
            self.Consent._privacy_standing_refusals(self.partner, self.purpose), refus,
            "une nouvelle demande sans réponse ne lève pas le refus")

    def test_refus_archive_reste_le_dernier_mot(self):
        """Archiver un refus ne le lève pas : il se lit encore."""
        refus = self.Consent.create(self._vals(
            status="refused", refused_at=self.maintenant - timedelta(days=2)))
        refus.active = False
        self.assertEqual(
            self.Consent._privacy_standing_refusals(self.partner, self.purpose), refus)
        self.assertFalse(self._implicite(), "et le silence ne passe pas par-dessus")

    def test_refus_d_une_autre_finalite_ne_compte_pas(self):
        self.Consent.create({
            "subject_partner_id": self.partner.id, "purpose_id": self.expres.id,
            "status": "refused", "refused_at": self.maintenant,
        })
        self.assertFalse(self.Consent._privacy_standing_refusals(self.partner, self.purpose))
        self.assertTrue(self.Consent._privacy_standing_refusals(
            self.partner, self.purpose | self.expres))

    def test_dernier_mot_sans_personne_ni_finalite(self):
        vide = self.env["res.partner"]
        self.assertEqual(self.Consent._privacy_latest_decisions(vide, self.purpose), {})
        self.assertFalse(self.Consent._privacy_standing_refusals(self.partner, self.env["privacy.purpose"]))
