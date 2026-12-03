"""Chaque emploi d'un libellé garde son français, et une erreur parle la langue de qui agit.

La source anglaise avait fusionné des français distincts sous une seule chaîne (« Annulée » d'une
campagne, « Annulé » d'une demande sous `Cancelled` ; « Objet » et « Finalité » sous `Purpose`).
Le catalogue porte maintenant une entrée par sens (`msgctxt`) : ces essais lisent le français
rendu par la base, référence par référence, et échouent si une entrée à contexte manque.

Les erreurs : soixante-dix levées étaient écrites en français dur, hors de `_()`, et un anglophone
les lisait en français. Et celles que lève une méthode épinglée sur la langue du registre sortaient
dans la langue du registre, pas dans celle de la personne.
"""
import ast
import re
from datetime import timedelta
from pathlib import Path

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestLibellesEtErreurs(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # ⚠ Pas de `lang` sur `cls.env` : chaque essai lit avec `with_context`.
        cls.env["res.lang"]._activate_lang("fr_CA")
        cls.env["res.lang"]._activate_lang("en_US")
        cls.env["ir.module.module"]._load_module_terms(["privacy_consent"], ["fr_CA"], overwrite=True)

    def _selection(self, modele, champ, cle, langue):
        vue = self.env[modele].with_context(lang=langue)
        return dict(vue._fields[champ]._description_selection(vue.env))[cle]

    def _libelle(self, modele, champ, langue):
        f = self.env["ir.model.fields"].search([("model", "=", modele), ("name", "=", champ)], limit=1)
        self.assertTrue(f, f"{modele}.{champ} a disparu : l'essai ne mesure rien")
        return f.with_context(lang=langue).field_description

    def test_un_etat_garde_son_accord(self):
        cas = [
            ("privacy.destruction.campaign", "state", "cancelled", "Cancelled", "Annulée"),
            ("privacy.destruction.request", "state", "cancelled", "Cancelled", "Annulé"),
            ("privacy.destruction.campaign", "state", "approved", "Approved", "Approuvée"),
            ("privacy.destruction.request", "state", "approved", "Approved", "Approuvé"),
            ("privacy.destruction.campaign", "state", "completed", "Completed", "Terminée"),
            ("privacy.anonymization.assessment", "state", "completed", "Completed", "Complétée"),
            ("privacy.consent", "docuseal_status", "completed", "Completed", "Complété"),
            ("privacy.destruction.campaign.line", "state", "skipped", "Skipped", "Ignoré"),
        ]
        for modele, champ, cle, en, fr in cas:
            with self.subTest(modele=modele, cle=cle):
                self.assertEqual(self._selection(modele, champ, cle, "en_US"), en)
                self.assertEqual(self._selection(modele, champ, cle, "fr_CA"), fr)

    def test_un_libelle_de_champ_garde_son_sens(self):
        cas = [
            ("privacy.consent", "purpose_id", "Purpose", "Objet"),
            ("privacy.notice", "purpose_id", "Purpose", "Objet"),
            ("privacy.destruction.request", "purpose_id", "Purpose", "Finalité"),
            ("privacy.consent", "evidence_ids", "Evidence", "Preuves"),
            ("privacy.consent", "subject_partner_id", "Person concerned", "Sujet"),
            ("privacy.document.classification", "subject_partner_id", "Person concerned", "Sujet des données"),
            ("privacy.destruction.campaign", "executed_count", "Executed", "Exécutés"),
            ("privacy.destruction.campaign", "skipped_count", "Skipped", "Ignorés"),
            ("privacy.destruction.campaign", "approved_by_id", "Approved by", "Approuvée par"),
            ("privacy.destruction.register", "approved_by_id", "Approved by", "Approuvé par"),
            ("privacy.destruction.campaign", "created_by_id", "Created by", "Créée par"),
            ("privacy.notice.version", "created_by_id", "Created by", "Créé par"),
            ("privacy.retention.calendar", "final_disposition", "Final disposition", "Sort final"),
            ("res.partner", "privacy_officer_partner_id", "Privacy officer", "Responsable de la protection des RP"),
        ]
        for modele, champ, en, fr in cas:
            with self.subTest(modele=modele, champ=champ):
                self.assertEqual(self._libelle(modele, champ, "en_US"), en)
                self.assertEqual(self._libelle(modele, champ, "fr_CA"), fr)

    def test_le_groupe_et_les_vues_gardent_leur_francais(self):
        groupe = self.env.ref("privacy_consent.group_privacy_officer")
        self.assertEqual(groupe.with_context(lang="en_US").name, "Privacy officer")
        self.assertEqual(groupe.with_context(lang="fr_CA").name, "Responsable vie privée")
        cas = [
            ("privacy_consent.privacy_destruction_campaign_view_search", 'string="Annulée"', 'string="Annulé"'),
            ("privacy_consent.privacy_destruction_request_view_search", 'string="Annulé"', 'string="Annulée"'),
            ("privacy_consent.privacy_retention_calendar_view_form", 'string="Disposition finale"', None),
            ("privacy_consent.privacy_retention_calendar_view_search", 'string="Sort final"', None),
            ("privacy_consent.view_project_form_privacy", 'string="Consentements liés au projet"', None),
            ("privacy_consent.privacy_purpose_view_form_sequences", 'string="Rétention"', None),
            ("privacy_consent.privacy_contact_preference_search_view", 'string="Raison de désabonnement"', None),
        ]
        for xmlid, present, absent in cas:
            with self.subTest(vue=xmlid):
                arch = self.env.ref(xmlid).with_context(lang="fr_CA").arch_db
                self.assertIn(present, arch)
                if absent:
                    self.assertNotIn(absent, arch)

    def test_aucune_erreur_n_est_levee_en_francais_dur(self):
        """Une `UserError("Seules les…")` ne passe ni par la bascule ni par le catalogue."""
        francais = re.compile(r"[àâçéèêëîïôûùüÀÉÈ]|\b(Seul|Seules|Seuls|Impossible|Veuillez|doit|déjà)\b")
        racine = Path(__file__).resolve().parent.parent
        fautes = []
        for p in sorted(racine.rglob("*.py")):
            if "tests" in p.parts or "migrations" in p.parts:
                continue
            for n in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
                if isinstance(n, ast.Raise) and isinstance(n.exc, ast.Call) and n.exc.args:
                    a = n.exc.args[0]
                    if isinstance(a, (ast.Constant, ast.JoinedStr)) and francais.search(ast.unparse(a)):
                        fautes.append(f"{p.relative_to(racine)}:{n.lineno}")
        self.assertFalse(fautes, "erreurs levées en français dur : %s" % fautes)

    def test_une_erreur_traduite_suit_la_langue_de_qui_agit(self):
        finalite = self.env["privacy.purpose"].search([], limit=1)
        self.assertTrue(finalite, "aucune finalité : l'essai ne mesure rien")
        personne = self.env["res.partner"].create({"name": "Personne 28350b"})
        consentement = self.env["privacy.consent"].create(
            {"subject_partner_id": personne.id, "purpose_id": finalite.id, "status": "draft"})
        for langue, attendu in (("en_US", "Only granted consents can be withdrawn."),
                                ("fr_CA", "Seuls les consentements accordés peuvent être révoqués.")):
            with self.subTest(langue=langue), self.assertRaises(UserError) as e:
                consentement.with_context(lang=langue).action_withdraw()
            self.assertEqual(str(e.exception), attendu)

    def test_l_epinglage_sur_le_registre_ne_traduit_pas_l_erreur(self):
        """La campagne s'exécute dans la langue du registre (fr_CA ici) ; son refus, lui, sort
        dans la langue de la personne qui l'a lancée."""
        self.env.company.partner_id.lang = "fr_CA"
        self.assertEqual(self.env["privacy.destruction.register"]._langue_du_registre(), "fr_CA")
        calendrier = self.env["privacy.retention.calendar"].create({
            "name": "Calendrier 28350b", "code": "T28350B", "document_type": "contract",
            "legal_basis": "Essai", "active_retention_years": 0, "semi_active_retention_years": 0,
            "destruction_method": "delete",
        })
        campagne = self.env["privacy.destruction.campaign"].create({
            "name": "Campagne 28350b", "retention_calendar_id": calendrier.id,
            "cutoff_date": fields.Date.today() + timedelta(days=1),
        })
        for langue, attendu in (("en_US", "Only approved campaigns can be executed."),
                                ("fr_CA", "Seules les campagnes approuvées peuvent être exécutées.")):
            with self.subTest(langue=langue), self.assertRaises(UserError) as e:
                campagne.with_context(lang=langue).action_execute()
            self.assertEqual(str(e.exception), attendu)
