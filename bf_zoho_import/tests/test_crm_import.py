# -*- coding: utf-8 -*-
from datetime import date, datetime
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged

from odoo.addons.base.models.ir_mail_server import IrMailServer

from .common import COMPTES, ID, sauvegarde_crm


@tagged("post_install", "-at_install")
class TestCrmImport(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Run = cls.env["bf.zoho.import"]
        cls.P = cls.env["res.partner"].with_context(active_test=False)

    def _run(self, data=None, **vals):
        return self.Run.create(dict({"name": "essai", "app": "crm", "file": data or sauvegarde_crm(),
                                     "filename": "Data_001.zip"}, **vals))

    def _zoho(self, module, zid):
        lien = self.env["bf.zoho.link"].search([("app", "=", "crm"), ("zoho_module", "=", module),
                                                ("zoho_id", "=", zid)])
        self.assertEqual(len(lien), 1, "%s %s non lié" % (module, zid))
        return self.env[lien.res_model].browse(lien.res_id)

    def _compteurs(self, run):
        return {(l.phase, l.message) for l in run.line_ids}

    def _mails(self):
        self.env.cr.execute("SELECT count(*) FROM mail_mail")
        return self.env.cr.fetchone()[0]

    # ------------------------------------------------------------------
    def test_apercu_n_ecrit_rien(self):
        avant = self.P.search_count([])
        liens = self.env["bf.zoho.link"].search_count([])
        run = self._run()
        self.assertTrue(run._execute("preview"))
        self.assertEqual(run.state, "previewed")
        self.assertEqual(self.P.search_count([]), avant, "l'aperçu a écrit des contacts")
        self.assertEqual(self.env["bf.zoho.link"].search_count([]), liens)
        self.assertFalse(self.env["calendar.event"].search_count([("name", "in", ("Visite", "Salon"))]))
        self.assertIn("accounts", run.report_html)
        self.assertEqual(run.previewed_fingerprint, run.fingerprint)

    def test_importer_exige_l_apercu_du_meme_fichier(self):
        run = self._run()
        with self.assertRaises(UserError):
            run.action_apply()
        run._execute("preview")
        run.write({"file": sauvegarde_crm(Notes=[])})
        self.assertEqual(run.state, "draft")
        with self.assertRaises(UserError):
            run.action_apply()

    def test_import_complet(self):
        envois = []
        mails = self._mails()
        with patch.object(IrMailServer, "send_email", lambda *a, **k: envois.append(a)):
            run = self._run()
            self.assertTrue(run._execute("apply"), run.report_html)
        self.assertEqual(run.state, "done")
        self.assertFalse(envois, "un courriel est parti")
        self.assertEqual(self._mails(), mails, "un courriel a été mis en file")

        erab = self._zoho("Accounts", "zcrm_100")
        self.assertTrue(erab.is_company)
        self.assertEqual(erab.city, "Sherbrooke")
        self.assertEqual(erab.country_id.code, "CA")
        self.assertEqual(erab.state_id.code, "QC")
        self.assertEqual(erab.website, "https://erabliere.example")
        self.assertIn("&lt;b&gt;", erab.comment, "description non échappée")

        atelier = self._zoho("Accounts", "zcrm_101")
        self.assertEqual(atelier.parent_id, erab, "société mère non posée")
        self.assertFalse(atelier.street or atelier.city,
                         "la société sans adresse a reçu celle de son premier contact")

        alex = self._zoho("Contacts", "zcrm_300")
        self.assertEqual((alex.parent_id, alex.type), (erab, "contact"))
        sam = self._zoho("Contacts", "zcrm_301")
        self.assertEqual(sam.parent_id, erab)
        self.assertEqual((sam.type, sam.street, sam.city), ("other", "99 rue du Bureau", "Magog"),
                         "l'adresse propre d'un contact a été écrasée par celle de sa société")
        kim = self._zoho("Contacts", "zcrm_302")
        self.assertEqual((kim.type, kim.city), ("other", "Granby"))
        lou = self._zoho("Contacts", "zcrm_303")
        self.assertEqual(lou.parent_id, self._zoho("Vendors", "zcrm_200"))

        piste = self._zoho("Leads", "zcrm_400")
        self.assertEqual(piste.partner_name, "Ferme Inventée")
        self.assertFalse(self.env["bf.zoho.link"].search_count([("zoho_id", "=", "zcrm_401")]),
                         "une piste déjà convertie a été importée")
        opp = self._zoho("Potentials", "zcrm_500")
        self.assertEqual((opp.type, opp.expected_revenue, opp.partner_id), ("opportunity", 12500, erab))
        self.assertEqual(self._zoho("Products", "zcrm_600").default_code, "ACC-1")

        visite = self._zoho("Meetings", "zcrm_700")
        self.assertEqual(visite.start, datetime(2025, 1, 16, 0, 0), "fuseau de Zoho mal converti")
        self.assertIn(alex, visite.partner_ids)
        self.assertEqual(visite.user_id, self.env.ref("base.user_admin"))
        salon = self._zoho("Meetings", "zcrm_701")
        self.assertTrue(salon.allday)
        self.assertEqual((salon.start_date, salon.stop_date), (date(2025, 6, 10), date(2025, 6, 10)))
        suivi = self._zoho("Meetings", "zcrm_702")
        self.assertIn(sam, suivi.partner_ids)
        self.assertFalse(suivi.user_id, "la rencontre sans hôte connu est tombée dans l'agenda de l'importateur")

        note = self._zoho("Notes", "zcrm_850")
        self.assertEqual((note.model, note.res_id), ("res.partner", alex.id))
        self.assertNotIn("<script>", note.body)
        self.assertEqual(note.date, datetime(2023, 11, 20, 19, 0))
        self.assertEqual(note.subtype_id, self.env.ref("mail.mt_note"))
        note_appel = self._zoho("Notes", "zcrm_851")
        self.assertEqual((note_appel.model, note_appel.res_id), ("res.partner", alex.id),
                         "une note posée sur un appel doit aller sur la fiche de l'appel")
        self.assertEqual(self._zoho("Tasks", "zcrm_860").res_id, erab.id)
        self.assertEqual(self._zoho("Emails", "zcrm_870").res_id, sam.id)
        self.assertIn(("calls", "Call whose contact is not imported."), self._compteurs(run))

    def test_seconde_passe_ne_change_rien(self):
        run = self._run()
        run._execute("apply")
        hist = [("model", "!=", "bf.zoho.import")]
        n_messages = self.env["mail.message"].search_count(hist)
        n_partenaires = self.P.search_count([])
        run2 = self._run()
        self.assertTrue(run2._execute("apply"), run2.report_html)
        self.assertEqual(self.P.search_count([]), n_partenaires)
        self.assertEqual(self.env["mail.message"].search_count(hist), n_messages,
                         "l'historique a été réimporté en double")
        for ligne in ("Created", "Updated"):
            self.assertIn(ligne, run2.report_html)
        # Aucune phase ne crée ni ne met à jour.
        engine = run2._engine_class()(run2, run2._make_source(), apply=True)
        engine.run()
        for phase, c in engine.compteurs.items():
            self.assertFalse(c.get("created") or c.get("updated"), "%s : %s" % (phase, dict(c)))

    def test_adopte_l_import_de_septembre(self):
        # Le script de 2026-09 posait l'identifiant Zoho dans `ref`.
        # Corrigée dans Odoo depuis : le téléphone reste ; le site, vide, se remplit.
        ancien = self.P.create({"name": "Érablière Fictive inc.", "ref": "zcrm_100", "is_company": True,
                                "phone": "819 000-0000"})
        run = self._run()
        run._execute("apply")
        self.assertEqual(self._zoho("Accounts", "zcrm_100"), ancien)
        self.assertEqual(self.P.search_count([("name", "=", "Érablière Fictive inc.")]), 1)
        self.assertEqual(ancien.phone, "819 000-0000", "l'adoption a écrasé une correction")
        self.assertTrue(ancien.website, "l'adoption n'a pas rempli un champ vide")

    def test_entetes_anglais(self):
        comptes = [{"Record Id": "zcrm_1", "Account Name": "English Co", "Billing City": "Toronto",
                    "Billing Country": "Canada", "Billing State": "ON"}]
        data = sauvegarde_crm(Accounts=comptes, Contacts=[], Vendors=None, Leads=None,
                              Potentials=None, Meetings=None, Invitees=None, Calls=None,
                              Notes=None, Tasks=None, Emails=None)
        run = self._run(data)
        self.assertTrue(run._execute("apply"), run.report_html)
        rec = self._zoho("Accounts", "zcrm_1")
        self.assertEqual((rec.name, rec.state_id.code), ("English Co", "ON"))

    def test_colonne_requise_inconnue_arrete_la_passe(self):
        comptes = [{"Identifiant": "zcrm_1", "Nom": "Inconnu"}]
        run = self._run(sauvegarde_crm(Accounts=comptes))
        self.assertFalse(run._execute("apply"))
        self.assertEqual(run.state, "failed")
        self.assertIn("required column", run.report_html)
        self.assertFalse(self.P.search_count([("name", "=", "Inconnu")]))

    def test_pas_un_zip(self):
        import base64
        run = self._run(base64.b64encode(b"pas un zip"))
        self.assertFalse(run._execute("preview"))
        self.assertEqual(run.state, "failed")

    def test_un_envoi_tente_fait_echouer_la_passe(self):
        mail = self.env["mail.mail"].create({"subject": "x", "email_to": "a@example.com", "body_html": "x"})
        with self.assertRaises(UserError):
            mail.with_context(bf_zoho_import=1)._send()
        with self.assertRaises(UserError):
            self.env["ir.mail_server"].with_context(bf_zoho_import=1).send_email(None)

    def test_societe_qui_change_de_nom_est_mise_a_jour(self):
        run = self._run()
        run._execute("apply")
        comptes = [dict(COMPTES[0], **{"Nom du Compte": "Érablière Renommée"}), COMPTES[1]]
        run2 = self._run(sauvegarde_crm(Accounts=comptes))
        run2._execute("apply")
        self.assertEqual(self._zoho("Accounts", "zcrm_100").name, "Érablière Renommée")

    def test_regle_de_societe(self):
        autre = self.env["res.company"].create({"name": "Autre société"})
        run = self.Run.with_company(autre).with_context(allowed_company_ids=[autre.id]).create(
            {"name": "x", "app": "crm"})
        user = self.env["res.users"].create({
            "name": "Admin A", "login": "admin_a_zoho", "company_id": self.env.company.id,
            "company_ids": [(6, 0, [self.env.company.id])],
            "groups_id": [(6, 0, [self.env.ref("base.group_system").id])]})
        self.assertFalse(self.Run.with_user(user).search([("id", "=", run.id)]))

    def test_deux_notes_de_la_meme_minute(self):
        """Deux notes sur la même fiche à la même minute : deux messages."""
        from .common import NOTES
        jumelle = dict(NOTES[0], **{ID: "zcrm_852", "Contenu de la remarque": "Autre chose"})
        run = self._run(sauvegarde_crm(Notes=[NOTES[0], jumelle]))
        run._execute("apply")
        self.assertNotEqual(self._zoho("Notes", "zcrm_850"), self._zoho("Notes", "zcrm_852"))

    def test_edition_dans_odoo_survit_a_une_nouvelle_passe(self):
        """La même sauvegarde rejouée ne défait pas ce qu'on a corrigé dans Odoo."""
        self._run()._execute("apply")
        erabliere = self._zoho("Accounts", "zcrm_100")
        erabliere.write({"phone": "819 555-9999", "street": "2 rang des Érables"})
        sans = self._zoho("Accounts", "zcrm_101")
        sans.write({"city": "Magog"})
        self._run()._execute("apply")
        self.assertEqual((erabliere.phone, erabliere.street), ("819 555-9999", "2 rang des Érables"))
        self.assertEqual(sans.city, "Magog", "une adresse saisie dans Odoo a été effacée")

    def test_phase_en_echec_s_annule_en_entier(self):
        from odoo.addons.bf_zoho_import.services.crm import CrmEngine
        original = CrmEngine.phase_vendors

        def phase_qui_casse(engine):
            original(engine)
            raise ValueError("panne simulée")
        run = self._run()
        with patch.object(CrmEngine, "phase_vendors", phase_qui_casse):
            self.assertFalse(run._execute("apply"))
        self.assertEqual(run.state, "failed")
        self.assertTrue(self.env["bf.zoho.link"].search_count([("zoho_id", "=", "zcrm_100")]),
                        "la phase réussie avant la panne a disparu")
        self.assertFalse(self.P.search_count([("name", "=", "Fournitures Imaginaires")]),
                         "la phase en panne a laissé des fiches")
        self.assertIn("panne simulée", run.report_html)

    def test_cycle_de_societes_meres_ne_bloque_pas(self):
        comptes = [dict(COMPTES[0], **{"Société Mère du Compte.id": "zcrm_101"}), COMPTES[1]]
        run = self._run(sauvegarde_crm(Accounts=comptes))
        self.assertTrue(run._execute("apply"), run.report_html)
        self.assertIn("loop", " ".join(run.line_ids.mapped("message")))

    def test_importation_faite_garde_sa_trace(self):
        run = self._run()
        run._execute("apply")
        self.assertEqual(run.state, "done")
        for geste in (run.action_preview, run.action_reset,
                      lambda: run.write({"file": sauvegarde_crm(Notes=[])})):
            with self.assertRaises(UserError):
                geste()

    def test_passe_tuee_se_remet_en_brouillon(self):
        run = self._run()
        run.state = "running"   # travailleur tué : l'état reste, le verrou est tombé
        run.action_reset()
        self.assertEqual(run.state, "draft")

    def test_pistes_sans_vendeur(self):
        run = self._run()
        run._execute("apply")
        pistes = self.env["crm.lead"].browse([l.res_id for l in self.env["bf.zoho.link"].search(
            [("res_model", "=", "crm.lead"), ("run_id", "=", run.id)])])
        self.assertTrue(pistes)
        self.assertFalse(pistes.user_id, "les pistes reviennent à la personne qui importe")

    def test_droits_requis_pour_lancer(self):
        user = self.env["res.users"].create({
            "name": "Admin sans ventes", "login": "admin_sans_ventes_zoho",
            "groups_id": [(6, 0, [self.env.ref("base.group_system").id])]})
        run = self._run().with_user(user)
        with self.assertRaises(UserError):
            run.action_preview()
