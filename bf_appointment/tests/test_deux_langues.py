# -*- coding: utf-8 -*-
"""Le module se lit dans les deux langues (18.0.3.4.0, source anglaise).

🔴 Les autres essais ne prouvent que la SOURCE anglaise : un `fr_CA.po` vide ou
abîmé les laisserait tous passer. Ceux-ci effacent le fr_CA que la montée a posé
sur les libellés du module, rechargent le catalogue LIVRÉ, puis lisent chaque
texte en en_US et en fr_CA : libellés, choix, nom calculé, gabarit de courriel
(nom et corps), menu, tâche planifiée et message d'erreur écrit dans le code.
"""

from odoo.tests import TransactionCase, tagged

from ..models import _sms_text


@tagged("post_install", "-at_install")
class TestDeuxLangues(TransactionCase):
    MODULE = "bf_appointment"
    MODELES = ("resource.booking.guest", "appointment.email.schedule",
               "appointment.intake.field", "resource.booking.type")

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # ⚠️ Jamais de `lang` posé sur `cls.env` : chaque essai lit avec `with_context`.
        cls.env["res.lang"]._activate_lang("fr_CA")
        cls.env["res.lang"]._activate_lang("en_US")
        cr = cls.env.cr
        cr.execute("UPDATE ir_model_fields SET field_description = field_description - 'fr_CA',"
                   " help = help - 'fr_CA' WHERE model = ANY(%s)", [list(cls.MODELES)])
        cr.execute("UPDATE ir_model_fields_selection s SET name = s.name - 'fr_CA'"
                   " FROM ir_model_fields f WHERE f.id = s.field_id AND f.model = ANY(%s)",
                   [list(cls.MODELES)])
        # Le menu racine (identifiant de bf_booking), une tâche planifiée et un gabarit : leur
        # français vient aussi du catalogue livré, pas de ce que la montée a laissé en base.
        menu = cls.env.ref("bf_booking.resource_booking_main_menu")
        cron = cls.env.ref("bf_appointment.ir_cron_appointment_emails")
        gabarit = cls.env.ref("bf_appointment.mail_template_intake_acknowledgement")
        cr.execute("UPDATE ir_ui_menu SET name = name - 'fr_CA' WHERE id = %s", [menu.id])
        cr.execute("UPDATE ir_act_server SET name = name - 'fr_CA' WHERE id = %s",
                   [cron.ir_actions_server_id.id])
        cr.execute("UPDATE mail_template SET name = name - 'fr_CA', subject = subject - 'fr_CA',"
                   " body_html = body_html - 'fr_CA' WHERE id = %s", [gabarit.id])
        cls.env.invalidate_all()
        cls.env["ir.module.module"]._load_module_terms([cls.MODULE], ["fr_CA"], overwrite=True)
        cls.env.invalidate_all()
        cls.env.registry.clear_cache()

    def lire(self, modele, lang):
        return self.env[modele].with_context(lang=lang)

    def libelle(self, modele, champ, lang):
        m = self.lire(modele, lang)
        return m._fields[champ]._description_string(m.env)

    def choix(self, modele, champ, cle, lang):
        m = self.lire(modele, lang)
        return dict(m._fields[champ]._description_selection(m.env))[cle]

    def deux(self, fonction, *args, en, fr):
        self.assertEqual(fonction(*args, "en_US"), en)
        self.assertEqual(fonction(*args, "fr_CA"), fr)

    def test_libelle_d_un_champ(self):
        # « Courriel » n'a pas d'accent : le squelette l'avait pris pour de l'anglais.
        self.deux(self.libelle, "resource.booking.guest", "email", en="Email", fr="Courriel")
        self.deux(self.libelle, "resource.booking.type", "modification_lock_hours",
                  en="Deadline for changes/cancellation (hours)",
                  fr="Délai limite de modification/annulation (heures)")

    def test_choix(self):
        self.deux(self.choix, "appointment.email.schedule", "channel", "email",
                  en="Email", fr="Courriel")
        self.deux(self.choix, "appointment.intake.field", "field_type", "select",
                  en="Dropdown", fr="Liste déroulante")

    def test_nom_calcule_d_un_envoi_planifie(self):
        # Était une f-string française : le nom se calcule dans la langue de qui l'écrit.
        for lang, attendu in (("en_US", "2 day(s) before (email + SMS)"),
                              ("fr_CA", "2 jour(s) avant (courriel + SMS)")):
            envoi = self.lire("appointment.email.schedule", lang).new(
                {"trigger": "before", "hours": 48, "channel": "both"})
            self.assertEqual(envoi.name, attendu)

    def test_gabarit_de_courriel(self):
        gabarit = self.env.ref("bf_appointment.mail_template_intake_acknowledgement")
        en = gabarit.with_context(lang="en_US")
        fr = gabarit.with_context(lang="fr_CA")
        self.assertEqual(en.name, "Appointment: Acknowledgement")
        self.assertEqual(fr.name, "Rendez-vous : Accusé de réception")
        self.assertIn("We have received your appointment request", en.body_html)
        self.assertNotIn("Nous avons bien reçu", en.body_html)
        self.assertIn("Nous avons bien reçu votre demande de rendez-vous", fr.body_html)

    def test_menu_et_tache_planifiee(self):
        menu = self.env.ref("bf_booking.resource_booking_main_menu")
        self.assertEqual(menu.with_context(lang="en_US").name, "Appointment")
        self.assertEqual(menu.with_context(lang="fr_CA").name, "Rendez-vous")
        cron = self.env.ref("bf_appointment.ir_cron_appointment_emails")
        self.assertEqual(cron.with_context(lang="en_US").name, "Appointment: Send the scheduled emails")
        self.assertEqual(cron.with_context(lang="fr_CA").name,
                         "Rendez-vous : Envoi des courriels planifiés")

    def test_message_sms_dans_la_langue_de_l_appelant(self):
        # Une traduction paresseuse, sans environnement dans son cadre, restait anglaise.
        self.assertTrue(_sms_text.check("ça", self.env(context={"lang": "en_US"})).startswith(
            "These characters are not in the SMS alphabet"))
        self.assertTrue(_sms_text.check("ça", self.env(context={"lang": "fr_CA"})).startswith(
            "Ces caractères ne sont pas dans l'alphabet SMS"))
        self.assertTrue(_sms_text.check("ça").startswith("These characters"))

    def test_le_catalogue_ne_nomme_que_ses_propres_modeles(self):
        # Un nom de modèle HÉRITÉ (calendar.event, res.partner…) au catalogue désigne la même
        # ligne ir.model que son module ; la montée (overwrite) réécrirait son français dans toute la base.
        import re
        from odoo.tools.misc import file_path
        with open(file_path("bf_appointment/i18n/fr_CA.po"), encoding="utf-8") as f:
            refs = set(re.findall(r"model:ir\.model,name:bf_appointment\.(model_\w+)", f.read()))
        self.assertTrue(refs, "le témoin suppose des noms de modèles au catalogue")
        etrangers = sorted(
            m.model for m in (self.env.ref("bf_appointment." + r) for r in refs)
            if self.env[m.model]._original_module != "bf_appointment")
        self.assertFalse(etrangers, "noms de modèles d'autres modules au catalogue : %s" % etrangers)
