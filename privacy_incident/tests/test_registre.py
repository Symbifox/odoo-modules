"""Le registre des incidents se conserve, se clôt complet et produit ses documents.

Trois familles d'essais, une classe chacune :

* la conservation (règlement, art. 8) : ni suppression, ni archivage tant que les cinq ans
  ne sont pas échus, superutilisateur compris, et corriger une date ne libère pas l'entrée ;
* la clôture (règlement, art. 7) : une entrée incomplète ne se clôt pas, et le refus nomme ce
  qui manque ;
* les documents (règlement, art. 3, 5 et 7) : chaque avis porte le contenu prescrit, ou ne
  se produit pas.

Les essais créent leurs propres fiches (préfixe `zz-`, adresses en `@example.invalid`) et ne
supposent rien de la base : langues activées et catalogue rechargé ici.
"""
import html
from datetime import timedelta

from dateutil.relativedelta import relativedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, tagged
from odoo.tools import format_date


class RegistreCase(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env["res.lang"]._activate_lang("fr_CA")
        cls.env["res.lang"]._activate_lang("en_US")
        cls.env["ir.module.module"]._load_module_terms(["privacy_incident"], ["fr_CA"], overwrite=True)
        cls.officer = cls.env["res.users"].with_context(no_reset_password=True).create({
            "name": "zz-RPRP essai", "login": "zz-rprp-essai@example.invalid",
            "email": "zz-rprp-essai@example.invalid", "lang": "fr_CA",
            "groups_id": [(6, 0, [cls.env.ref("base.group_user").id,
                                  cls.env.ref("privacy_consent.group_privacy_officer").id])]})
        # Comme le client web : la langue de la personne voyage dans le contexte. Sans elle,
        # `self.env._()` rend la source anglaise (il ne devine pas la langue du compte).
        cls.Incident = cls.env["privacy.incident"].with_user(cls.officer).with_context(lang="fr_CA")
        cls.today = fields.Date.context_today(cls.Incident)
        cls.echue = cls.today - relativedelta(years=5) - timedelta(days=1)

    def _entree(self, **vals):
        base = {"title": "zz-incident essai", "awareness_date": self.today}
        base.update(vals)
        return self.Incident.create(base)

    def _inscrite_le(self, incident, jour):
        """Recule la date d'INSCRIPTION d'une fiche d'essai. Par SQL : l'ORM ne l'écrit pas."""
        incident.flush_recordset()
        self.env.cr.execute("UPDATE privacy_incident SET create_date = %s WHERE id IN %s",
                            (fields.Datetime.to_datetime(jour), tuple(incident.ids)))
        incident.invalidate_recordset(["create_date"])
        return incident

    def _entree_echue(self, **vals):
        """Prise de connaissance ET inscription vieilles de plus de cinq ans."""
        return self._inscrite_le(self._entree(awareness_date=self.echue, **vals), self.echue)

    def _valeurs_completes(self, **extra):
        vals = {
            "title": "zz-incident complet",
            "incident_type": "unauthorized_access",
            "circumstances": "zz-circonstances de l'essai",
            "cause": "zz-cause connue",
            "occurrence_date": self.today - timedelta(days=10),
            "awareness_date": self.today - timedelta(days=5),
            "pi_description": "zz-renseignements visés",
            "subject_count": 12,
            "subject_count_quebec": 9,
            "subject_count_quebec_confirmed": True,
            "serious_harm_risk": "yes",
            "risk_rationale": "zz-motifs de la conclusion",
            "cai_notification_date": self.today - timedelta(days=3),
            "subjects_notification_date": self.today - timedelta(days=2),
            "subjects_notification_measures": "zz-lettre aux personnes",
            "suggested_measures_to_subjects": "zz-changer son mot de passe",
            "contact_person_id": self.officer.id,
            "contact_details": "zz-renseignements@example.invalid",
            "organization_neq": "1199999991",
            "measure_ids": [
                (0, 0, {"name": "zz-mesure de confinement", "measure_type": "containment",
                        "description": "zz-détail de la mesure",
                        "date_done": self.today - timedelta(days=4), "state": "done"}),
                (0, 0, {"name": "zz-mesure de prévention", "measure_type": "prevention",
                        "date_planned": self.today + timedelta(days=30)}),
            ],
        }
        vals.update(extra)
        # Les champs que ce train ajoute ne sont posés que s'ils existent : les essais de
        # clôture et de conservation se lisent alors aussi sur le code d'AVANT (la preuve
        # rouge), où ils échouent sur leur assertion et non sur un champ inconnu.
        return {k: v for k, v in vals.items() if k in self.Incident._fields}

    def _complet(self, **extra):
        return self.Incident.create(self._valeurs_completes(**extra))

    def _refus(self, cm, *fragments):
        """Le refus vient de la garde, pas des droits, et dit ce qu'on attend de lui."""
        # 🔴 AccessError hérite de UserError : un refus de droits rendrait l'essai vert pour
        # la mauvaise raison.
        self.assertNotIsInstance(cm.exception, AccessError)
        message = str(cm.exception.args[0])
        for fragment in fragments:
            self.assertIn(fragment, message)
        return message

    def _compteurs_d_envoi(self):
        """Ce qui partirait : courriels, notifications ET envois différés (mail_post_defer)."""
        return tuple(self.env[m].sudo().with_context(active_test=False).search_count([])
                     for m in ("mail.mail", "mail.notification", "mail.message.schedule"))


@tagged("post_install", "-at_install", "registre_incidents")
class TestRegistreConservation(RegistreCase):
    """Règlement, art. 8 : conservation minimale de cinq ans après la prise de connaissance."""

    def test_une_entree_ne_se_supprime_pas_avant_cinq_ans(self):
        incident = self._entree()
        with self.assertRaises(UserError) as cm:
            incident.unlink()
        self._refus(cm, "cinq ans", "supprimée", "art. 8")
        self.assertTrue(incident.exists(), "l'entrée est toujours au registre")

    def test_la_garde_tient_contre_le_superutilisateur(self):
        incident = self._entree()
        with self.assertRaises(UserError) as cm:
            incident.sudo().unlink()
        self._refus(cm, "cinq ans")
        with self.assertRaises(UserError) as cm:
            self.env["privacy.incident"].with_context(lang="fr_CA").browse(incident.id).unlink()
        self._refus(cm, "cinq ans")
        self.assertTrue(incident.exists())

    def test_le_dernier_jour_de_conservation_compte_encore(self):
        cinq_ans = self.today - relativedelta(years=5)
        # Le dernier jour compté de la prise de connaissance (l'inscription est échue)…
        dernier_jour = self._inscrite_le(self._entree(awareness_date=cinq_ans), self.echue)
        self.assertEqual(dernier_jour.register_retention_until, self.today)
        with self.assertRaises(UserError) as cm:
            dernier_jour.unlink()
        self._refus(cm, "cinq ans")
        # …et le dernier jour compté de l'inscription (la prise de connaissance est échue).
        inscrite = self._inscrite_le(self._entree(awareness_date=self.echue), cinq_ans)
        with self.assertRaises(UserError) as cm:
            inscrite.unlink()
        self._refus(cm, "cinq ans")
        self.assertEqual(len((dernier_jour | inscrite).exists()), 2)

    def test_une_entree_echue_se_supprime(self):
        echue = self._entree_echue()
        self.assertLess(echue.register_retention_until, self.today)
        echue.unlink()
        self.assertFalse(echue.exists(), "passé cinq ans, la suppression redevient possible")

    def test_archiver_n_est_pas_une_sortie(self):
        incident = self._entree()
        with self.assertRaises(UserError) as cm:
            incident.write({"active": False})
        self._refus(cm, "archivée")
        with self.assertRaises(UserError) as cm:
            incident.action_archive()
        self._refus(cm, "archivée")
        with self.assertRaises(UserError) as cm:
            incident.sudo().write({"active": False})
        self._refus(cm, "archivée")
        self.assertTrue(incident.active)

    def test_une_entree_echue_s_archive(self):
        echue = self._entree_echue()
        echue.write({"active": False})
        self.assertFalse(echue.active)

    def test_une_entree_ne_nait_pas_archivee(self):
        with self.assertRaises(UserError) as cm:
            self._entree(active=False)
        self._refus(cm, "archivée")
        with self.assertRaises(UserError) as cm:
            self.Incident.with_context(default_active=False).create(
                {"title": "zz-né archivé", "awareness_date": self.today})
        self._refus(cm, "archivée")
        self.assertFalse(self.env["privacy.incident"].with_context(active_test=False).search_count(
            [("title", "=", "zz-né archivé")]))

    def test_reculer_la_prise_de_connaissance_ne_libere_pas_l_entree(self):
        incident = self._entree()
        # La date se corrige, même loin en arrière : c'est un fait qu'on peut avoir mal saisi.
        incident.write({"awareness_date": self.echue})
        self.assertEqual(incident.awareness_date, self.echue)
        self.assertLess(incident.register_retention_until, self.today, "la date du règlement est passée")
        # Mais l'entrée, inscrite aujourd'hui, n'est libérée ni pour la suppression…
        with self.assertRaises(UserError) as cm:
            incident.unlink()
        message = self._refus(cm, "cinq ans", "inscription")
        self.assertIn(format_date(self.Incident.env, self.today + relativedelta(years=5)), message,
                      "le refus donne la date jusqu'à laquelle le registre la retient")
        # …ni pour l'archivage, ni pour le superutilisateur.
        with self.assertRaises(UserError) as cm:
            incident.write({"active": False})
        self._refus(cm, "archivée", "inscription")
        with self.assertRaises(UserError) as cm:
            incident.sudo().unlink()
        self._refus(cm, "inscription")
        self.assertTrue(incident.exists())
        self.assertTrue(incident.active)

    def test_une_entree_ancienne_inscrite_aujourd_hui_est_retenue(self):
        """Un incident connu il y a plus de cinq ans, inscrit aujourd'hui : cinq ans d'ici."""
        ancienne = self._entree(awareness_date=self.echue)
        self.assertLess(ancienne.register_retention_until, self.today)
        with self.assertRaises(UserError) as cm:
            ancienne.unlink()
        self._refus(cm, "inscription")
        self.assertTrue(ancienne.exists())

    def test_la_date_d_inscription_ne_se_recrit_pas(self):
        """Le plancher tient à `create_date` : l'ORM ne l'écrit pour personne."""
        incident = self._entree(awareness_date=self.echue)
        inscrite = incident.create_date
        incident.sudo().write({"create_date": fields.Datetime.to_datetime(self.echue)})
        incident.invalidate_recordset(["create_date"])
        self.assertEqual(incident.create_date, inscrite, "l'ORM n'écrit pas la date d'inscription")
        with self.assertRaises(UserError) as cm:
            incident.sudo().unlink()
        self._refus(cm, "cinq ans")
        self.assertTrue(incident.exists())

    def test_la_periode_se_compte_de_sa_fin(self):
        fin = self.today - relativedelta(years=1)
        # Inscription échue : seule la date du règlement retient encore l'entrée.
        incident = self._inscrite_le(
            self._entree(awareness_date=self.echue, awareness_date_end=fin), self.echue)
        self.assertEqual(incident.register_retention_until, fin + relativedelta(years=5),
                         "cinq ans après la FIN de la période de prise de connaissance")
        with self.assertRaises(UserError) as cm:
            incident.unlink()
        message = self._refus(cm, "cinq ans")
        self.assertIn(format_date(self.Incident.env, fin + relativedelta(years=5)), message)
        with self.assertRaises(UserError) as cm:
            incident.write({"active": False})
        self._refus(cm, "archivée")
        self.assertTrue(incident.exists())

    def test_un_lot_mixte_est_refuse_en_entier(self):
        echue = self._entree_echue(title="zz-échue")
        gardee = self._entree(title="zz-gardée")
        with self.assertRaises(UserError) as cm:
            (echue | gardee).unlink()
        self._refus(cm, "cinq ans")
        self.assertEqual(len((echue | gardee).exists()), 2)

    def test_un_refus_ne_fait_rien_partir(self):
        incident = self._entree()
        incident.flush_recordset()
        avant = self._compteurs_d_envoi()
        for geste in (incident.unlink, incident.action_archive):
            with self.assertRaises(UserError):
                geste()
        self.env.flush_all()
        self.assertEqual(self._compteurs_d_envoi(), avant)


@tagged("post_install", "-at_install", "registre_incidents")
class TestRegistreCloture(RegistreCase):
    """Règlement, art. 7 : la teneur du registre. Une entrée se clôt complète."""

    def test_la_cloture_refuse_une_entree_incomplete_et_dit_ce_qui_manque(self):
        incident = self._entree()
        with self.assertRaises(UserError) as cm:
            incident.action_close()
        self._refus(cm, "article 7", "renseignements visés (1°)", "circonstances (2°)", "survenance (3°)",
                    "personnes concernées (5°)", "conclusion sur le préjudice sérieux (6°)",
                    "motifs de la conclusion (6°)", "mesures prises (8°)")
        self.assertEqual(incident.state, "draft")

    def test_ecrire_l_etat_clos_est_refuse_aussi(self):
        incident = self._entree()
        with self.assertRaises(UserError) as cm:
            incident.write({"state": "closed"})
        self._refus(cm, "article 7")
        with self.assertRaises(UserError) as cm:
            incident.sudo().write({"state": "closed"})
        self._refus(cm, "article 7")
        self.assertEqual(incident.state, "draft")

    def test_une_entree_ne_nait_pas_close_incomplete(self):
        with self.assertRaises(UserError) as cm:
            self._entree(state="closed")
        self._refus(cm, "article 7")
        with self.assertRaises(UserError) as cm:
            self.Incident.with_context(default_state="closed").create(
                {"title": "zz-né clos", "awareness_date": self.today})
        self._refus(cm, "article 7")
        self.assertFalse(self.env["privacy.incident"].search_count([("title", "=", "zz-né clos")]))

    def test_une_entree_complete_sans_risque_serieux_se_clot(self):
        incident = self._complet(serious_harm_risk="no", cai_notification_date=False,
                                 subjects_notification_date=False)
        self.assertTrue(incident.register_complete, incident.register_gaps)
        incident.action_close()
        self.assertEqual(incident.state, "closed")

    def test_le_risque_serieux_exige_les_dates_des_avis(self):
        incident = self._complet(cai_notification_date=False, subjects_notification_date=False)
        with self.assertRaises(UserError) as cm:
            incident.action_close()
        self._refus(cm, "avis à la Commission (7°)", "avis aux personnes concernées (7°)")
        self.assertNotEqual(incident.state, "closed")
        incident.write({"cai_notification_date": self.today, "subjects_notification_date": self.today})
        incident.action_close()
        self.assertEqual(incident.state, "closed")

    def test_la_meme_ecriture_peut_completer_et_clore(self):
        incident = self._complet(risk_rationale=False)
        with self.assertRaises(UserError) as cm:
            incident.action_close()
        self._refus(cm, "motifs de la conclusion (6°)")
        incident.write({"state": "closed", "risk_rationale": "zz-motifs"})
        self.assertEqual(incident.state, "closed")

    def test_le_refus_est_un_passage_pas_un_etat(self):
        """Une entrée close avant le contrôle (incomplète dans la base) : y écrire ne le rejoue pas."""
        incident = self._complet()
        incident.action_close()
        # Par SQL : l'ORM refuse de retirer un élément à une entrée close
        # (voir test_relecture). C'est l'état d'une entrée close AVANT ce contrôle.
        incident.flush_recordset()
        self.env.cr.execute("UPDATE privacy_incident SET risk_rationale = NULL WHERE id = %s", (incident.id,))
        incident.invalidate_recordset()
        for champ in ("register_gaps", "register_complete"):
            self.env.add_to_compute(incident._fields[champ], incident)
        self.assertEqual(incident.state, "closed")
        self.assertFalse(incident.register_complete, "le témoin du registre dit qu'il manque un élément")
        # Réécrire « clos » sur une entrée déjà close n'est pas un passage.
        try:
            incident.write({"state": "closed"})
        except UserError:
            self.fail("réécrire le même état a rejoué le contrôle de clôture")
        # La rouvrir puis la reclore repasse par le contrôle.
        incident.action_reopen()
        with self.assertRaises(UserError) as cm:
            incident.action_close()
        self._refus(cm, "motifs de la conclusion (6°)")

    def test_le_refus_se_lit_dans_la_langue_de_la_personne(self):
        incident = self._entree()
        with self.assertRaises(UserError) as cm:
            incident.with_context(lang="en_US").action_close()
        message = self._refus(cm, "section 7", "circumstances (2°)")
        self.assertNotIn("circonstances", message)
        # Sans langue au contexte (un script, une tâche planifiée) : la source, anglaise.
        with self.assertRaises(UserError) as cm:
            incident.with_context(lang=None).action_close()
        self._refus(cm, "section 7", "circumstances (2°)")

    def test_le_temoin_stocke_s_ecrit_dans_la_langue_de_la_maison(self):
        self.env.company.partner_id.lang = "fr_CA"
        en_francais = self.Incident.with_context(lang="en_US").create(
            {"title": "zz-témoin fr", "awareness_date": self.today})
        self.assertIn("circonstances (2°)", en_francais.register_gaps)
        self.env.company.partner_id.lang = "en_US"
        en_anglais = self.Incident.with_context(lang="fr_CA").create(
            {"title": "zz-témoin en", "awareness_date": self.today})
        self.assertIn("circumstances (2°)", en_anglais.register_gaps)

    def test_un_refus_de_cloture_ne_fait_rien_partir(self):
        incident = self._entree()
        incident.flush_recordset()
        avant = self._compteurs_d_envoi()
        with self.assertRaises(UserError):
            incident.action_close()
        self.env.flush_all()
        self.assertEqual(self._compteurs_d_envoi(), avant)


@tagged("post_install", "-at_install", "registre_incidents")
class TestDocumentsRegistre(RegistreCase):
    """Les trois documents : avis à la Commission, avis aux personnes, copie du registre."""

    CAI = "privacy_incident.report_incident_cai_notice"
    PERSONNES = "privacy_incident.report_incident_subject_notice"
    REGISTRE = "privacy_incident.report_incident_register"

    def _html(self, ref, incidents, lang="fr_CA"):
        Report = self.env["ir.actions.report"].with_user(self.officer).with_context(lang=lang)
        contenu, _type = Report._render_qweb_html(ref, incidents.ids)
        return html.unescape(contenu.decode())

    def _date(self, jour, lang="fr_CA"):
        from odoo.tools import format_date
        return format_date(self.env(context={"lang": lang}), jour)

    # --- champs neufs -------------------------------------------------
    def test_le_neq_est_propose_depuis_la_fiche_puis_corrigeable(self):
        org = self.env["res.partner"].create(
            {"name": "zz-organisation essai", "is_company": True, "company_registry": "1177777771"})
        incident = self._entree(partner_id=org.id)
        self.assertEqual(incident.organization_neq, "1177777771")
        incident.organization_neq = "1188888881"
        incident.invalidate_recordset()
        self.assertEqual(incident.organization_neq, "1188888881", "corrigé à la main, il tient")
        self.env.company.partner_id.company_registry = "1166666661"
        de_la_societe = self._entree()
        self.assertEqual(de_la_societe.organization_neq, "1166666661",
                         "sans organisation, c'est le registre de la société elle-même")

    def test_les_champs_neufs_se_lisent_dans_les_deux_langues(self):
        for champ, anglais, francais in (
                ("organization_neq", "Québec enterprise number (NEQ)", "Numéro d'entreprise du Québec (NEQ)"),
                ("subjects_notification_measures", "Measures to notify the persons concerned",
                 "Mesures pour aviser les personnes concernées"),
                ("subjects_notification_timeframe", "Planned time frame to notify the persons",
                 "Délai envisagé pour aviser les personnes")):
            fiche = self.env["ir.model.fields"].search(
                [("model", "=", "privacy.incident"), ("name", "=", champ)], limit=1)
            self.assertTrue(fiche, "le champ %s a disparu : l'essai ne mesure rien" % champ)
            self.assertEqual(fiche.with_context(lang="en_US").field_description, anglais)
            self.assertEqual(fiche.with_context(lang="fr_CA").field_description, francais)

    # --- avis à la Commission (art. 3) ---------------------------------
    def test_l_avis_a_la_commission_refuse_sans_le_contenu_prescrit(self):
        incident = self._complet(subjects_notification_measures=False, subjects_notification_date=False)
        with self.assertRaises(UserError) as cm:
            self._html(self.CAI, incident)
        self._refus(cm, "article 3", "les mesures prises ou envisagées pour aviser les personnes concernées (9°)",
                    "la date où les personnes ont été avisées, ou le délai envisagé (9°)")

    def test_l_avis_a_la_commission_ne_se_produit_que_s_il_y_a_risque_serieux(self):
        incident = self._complet(serious_harm_risk="no")
        with self.assertRaises(UserError) as cm:
            self._html(self.CAI, incident)
        self._refus(cm, "risque de préjudice sérieux")

    def test_l_avis_a_la_commission_exige_une_date_ou_un_delai_par_mesure(self):
        incident = self._complet()
        incident.measure_ids[0].write({"date_done": False, "date_planned": False})
        with self.assertRaises(UserError) as cm:
            self._html(self.CAI, incident)
        self._refus(cm, "(10°)")

    def test_l_avis_a_la_commission_porte_les_elements_de_l_article_3(self):
        incident = self._complet(
            subjects_notification_date=False, subjects_notification_timeframe="zz-d'ici dix jours",
            foreign_authority_notified=True, foreign_authority_note="zz-autorité hors Québec")
        page = self._html(self.CAI, incident)
        organisation = self.env.company.partner_id.name
        for attendu in (
                organisation, "1199999991",                               # 1°
                self.officer.name, "zz-rprp-essai@example.invalid",       # 2°
                "zz-renseignements visés",                                # 3°
                "zz-circonstances de l'essai", "zz-cause connue",         # 4°
                self._date(self.today - timedelta(days=10)),              # 5°
                self._date(self.today - timedelta(days=5)),               # 6°
                "12", "9",                                                # 7°
                "zz-motifs de la conclusion",                             # 8°
                "zz-lettre aux personnes", "zz-d'ici dix jours",          # 9°
                "zz-mesure de confinement", "zz-mesure de prévention",    # 10°
                self._date(self.today - timedelta(days=4)), self._date(self.today + timedelta(days=30)),
                "zz-autorité hors Québec",                                # 11°
                incident.name):
            self.assertIn(attendu, page)
        self.assertIn("avec diligence", page, "le mot de l'article 3.5")
        self.assertNotIn("dès que possible", page)
        self.assertNotIn("Not recorded", page, "le gabarit se lit en français")

    def test_l_avis_a_la_commission_se_lit_en_anglais(self):
        page = self._html(self.CAI, self._complet(), lang="en_US")
        self.assertIn("Notice to the Commission d'accès à l'information", page)
        self.assertIn("promptly", page)
        self.assertNotIn("avec diligence", page)

    # --- avis aux personnes (art. 5) -----------------------------------
    def test_l_avis_aux_personnes_porte_les_elements_de_l_article_5(self):
        incident = self._complet(internal_notes="zz-note interne")
        page = self._html(self.PERSONNES, incident)
        for attendu in (
                "zz-renseignements visés",                       # 1°
                "zz-circonstances de l'essai",                   # 2°
                self._date(self.today - timedelta(days=10)),     # 3°
                "zz-mesure de confinement",                      # 4°
                "zz-changer son mot de passe",                   # 5°
                "zz-renseignements@example.invalid"):            # 6°
            self.assertIn(attendu, page)
        for interdit in ("zz-mesure de prévention",          # art. 3, 10° : pas à la personne
                         "zz-motifs de la conclusion",       # l'évaluation reste interne
                         "zz-note interne", "zz-cause connue",
                         "zz-rprp-essai@example.invalid"):   # jamais l'adresse d'un compte
            self.assertNotIn(interdit, page)

    def test_l_avis_aux_personnes_refuse_sans_le_contenu_prescrit(self):
        incident = self._complet(contact_details=False, suggested_measures_to_subjects=False)
        with self.assertRaises(UserError) as cm:
            self._html(self.PERSONNES, incident)
        self._refus(cm, "article 5", "(5°)", "(6°)")
        sans_mesure = self._complet()
        sans_mesure.measure_ids.filtered(lambda m: m.measure_type != "prevention").unlink()
        with self.assertRaises(UserError) as cm:
            self._html(self.PERSONNES, sans_mesure)
        self._refus(cm, "(4°)")

    # --- copie du registre (art. 7) ------------------------------------
    def test_la_copie_du_registre_porte_les_elements_de_l_article_7(self):
        incident = self._complet(public_notice_given=True, public_notice_date=self.today,
                                 public_notice_reason="zz-raison de l'avis public")
        page = self._html(self.REGISTRE, incident)
        for attendu in (
                incident.name, self.env.company.partner_id.name,
                "zz-renseignements visés",                                # 1°
                "zz-circonstances de l'essai",                            # 2°
                self._date(self.today - timedelta(days=10)),              # 3°
                self._date(self.today - timedelta(days=5)),               # 4°
                "12",                                                     # 5°
                "zz-motifs de la conclusion",                             # 6°
                self._date(self.today - timedelta(days=3)),               # 7° Commission
                self._date(self.today - timedelta(days=2)),               # 7° personnes
                "zz-raison de l'avis public",                             # 7° avis publics
                "zz-mesure de confinement", "zz-détail de la mesure",     # 8°
                # La date que la garde applique : inscrite aujourd'hui, cinq ans d'ici.
                self._date(self.today + relativedelta(years=5))):
            self.assertIn(attendu, page)

    def test_la_copie_du_registre_garde_les_archivees_et_dit_ce_qui_manque(self):
        org = self.env["res.partner"].create({"name": "zz-organisation cliente essai", "is_company": True})
        archivee = self._entree_echue(title="zz-entrée archivée", partner_id=org.id)
        archivee.write({"active": False})
        incomplete = self._entree(title="zz-entrée incomplète", partner_id=org.id)
        page = self._html(self.REGISTRE, archivee | incomplete)
        self.assertIn("zz-entrée archivée", page)
        self.assertIn("zz-entrée incomplète", page)
        self.assertIn("zz-organisation cliente essai", page)
        self.assertIn("Non consigné", page)
        self.assertNotIn("Extrait partiel", page, "les deux entrées de cette organisation y sont")
        # Une seule des deux : le document dit qu'il est partiel.
        partiel = self._html(self.REGISTRE, incomplete)
        self.assertIn("Extrait partiel", partiel)
        self.assertNotIn("zz-entrée archivée", partiel)

    def test_la_copie_entiere_du_menu_prend_les_archivees(self):
        archivee = self._entree_echue(title="zz-entrée archivée")
        archivee.write({"active": False})
        courante = self._entree(title="zz-entrée courante")
        action = self.Incident.action_print_register_copy()
        self.assertEqual(action["report_name"], self.REGISTRE)
        ids = action["context"]["active_ids"]
        self.assertIn(archivee.id, ids)
        self.assertIn(courante.id, ids)

    def test_les_trois_documents_sortent_en_pdf(self):
        # ⚠️ Même parade que privacy_breach_notice : wkhtmltopdf irait chercher ses feuilles de
        # style au serveur d'essai, dont la requête attend le verrou que la passe tient.
        self.env["ir.config_parameter"].sudo().set_param("report.url", "http://127.0.0.1:9")
        incident = self._complet()
        Report = self.env["ir.actions.report"].with_user(self.officer).with_context(
            lang="fr_CA", force_report_rendering=True)
        for ref in (self.CAI, self.PERSONNES, self.REGISTRE):
            pdf, _type = Report._render_qweb_pdf(ref, incident.ids)
            self.assertTrue(pdf.startswith(b"%PDF"), ref)

    def test_produire_un_document_n_envoie_rien(self):
        incident = self._complet()
        self.env.flush_all()
        avant = self._compteurs_d_envoi()
        for ref in (self.CAI, self.PERSONNES, self.REGISTRE):
            self._html(ref, incident)
        self.env.flush_all()
        self.assertEqual(self._compteurs_d_envoi(), avant)
        self.assertFalse(incident.cai_notification_date != self.today - timedelta(days=3),
                         "produire un avis ne date rien à la place de la personne")


@tagged("post_install", "-at_install", "registre_incidents")
class TestMigrationConservation(RegistreCase):
    """18.0.1.3.0 : la colonne stockée rattrape la fin de la période de prise de connaissance."""

    def _migration(self):
        import importlib.util
        from odoo.modules.module import get_module_path
        chemin = get_module_path("privacy_incident") + "/migrations/18.0.1.3.0/post-migrate.py"
        spec = importlib.util.spec_from_file_location("zz_migration_essai", chemin)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module.migrate

    def test_la_migration_recale_une_entree_qui_porte_une_periode(self):
        fin = self.today - relativedelta(years=1)
        debut = self.today - relativedelta(years=2)
        periode = self._entree(title="zz-période", awareness_date=debut, awareness_date_end=fin)
        simple = self._entree(title="zz-date simple", awareness_date=debut)
        self.env.flush_all()
        # L'état d'avant 18.0.1.3.0 : cinq ans après le DÉBUT, sur toutes les lignes.
        ancienne = debut + relativedelta(years=5)
        self.env.cr.execute("UPDATE privacy_incident SET register_retention_until = %s WHERE id IN %s",
                            (ancienne, tuple((periode | simple).ids)))
        (periode | simple).invalidate_recordset()
        self.assertEqual(periode.register_retention_until, ancienne)
        migrate = self._migration()
        migrate(self.env.cr, None)  # installation neuve : rien à faire
        periode.invalidate_recordset()
        self.assertEqual(periode.register_retention_until, ancienne)
        migrate(self.env.cr, "18.0.1.2.0")
        (periode | simple).invalidate_recordset()
        self.assertEqual(periode.register_retention_until, fin + relativedelta(years=5))
        self.assertEqual(simple.register_retention_until, ancienne, "sans période, rien ne bouge")
        migrate(self.env.cr, "18.0.1.2.0")  # se rejoue sans effet
        periode.invalidate_recordset()
        self.assertEqual(periode.register_retention_until, fin + relativedelta(years=5))
