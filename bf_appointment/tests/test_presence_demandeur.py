"""La présence du demandeur (2.69.0) : un bouton qui ne mente jamais.

Quatre propriétés, et la première est la seule qui compte vraiment :

1. **Un GET ne décide rien.** Le lien part dans un rappel. Les antivirus de
   messagerie et les aperçus de lien suivent les URL : le 2026-08-24, le HEAD
   de l'un d'eux a annulé un vrai rendez-vous confirmé cinq minutes plus tôt,
   reproduit avec un seul `curl -I`. Ici la faute serait pire — « présence
   confirmée » sans qu'un humain ait cliqué envoie le conseiller sur la route
   en s'y fiant. Une confirmation fausse vaut moins que pas de réponse.

2. **Le bouton se rend pour de vrai depuis un gabarit de courriel.** Le QWeb
   d'un `mail.template` refuse d'appeler une méthode préfixée d'un underscore
   et rend « 'NoneType' object is not callable » : un rappel qui ne part pour
   PERSONNE, qu'aucun test de modèle ne verrait. On rend donc le gabarit.

3. **La garde « seulement sans confirmation » ne réclame pas la
   planification.** La réclamer au premier tick éteindrait l'avis pour
   toujours, confirmation ou non.

4. **Le bouton se tait** quand la question est fermée (passé, annulé) ou déjà
   répondue : pas de relance de ce qui est réglé.
"""

import re
from datetime import timedelta

from odoo import Command, fields
from odoo.tests import HttpCase, tagged


@tagged("post_install", "-at_install", "bf_appointment", "bf_appointment_presence")
class TestPresenceDemandeur(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True, tz="UTC"))
        presences = [
            Command.create({
                "name": f"All day {d}", "dayofweek": str(d),
                "hour_from": 0.0, "hour_to": 24.0, "day_period": "morning",
            })
            for d in range(7)
        ]
        cls.calendrier = cls.env["resource.calendar"].create({
            "name": "24/7 Présence", "attendance_ids": presences, "tz": "UTC",
        })
        ressource = cls.env["resource.resource"].create({
            "name": "Présence material", "calendar_id": cls.calendrier.id,
            "resource_type": "material", "tz": "UTC",
        })
        cls.combinaison = cls.env["resource.booking.combination"].create({
            "resource_ids": [Command.set([ressource.id])],
        })
        cls.partenaire = cls.env["res.partner"].create({
            "name": "Présence Booker", "email": "presence@test.invalid",
        })
        cls.type_rdv = cls.env["resource.booking.type"].create({
            "name": "Présence Type", "duration": 1.0, "slot_duration": 1.0,
            "modifications_deadline": 0.0, "combination_assignment": "sorted",
            "resource_calendar_id": cls.calendrier.id,
            "combination_rel_ids": [
                Command.create({"sequence": 0, "combination_id": cls.combinaison.id}),
            ],
        })
        cls.gabarit = cls.env["mail.template"].create({
            "name": "Avis test", "subject": "Avis",
            "model_id": cls.env["ir.model"]._get_id("resource.booking"),
            "body_html": "<p>Avis</p>",
        })

    def _reservation(self, dans=timedelta(days=3)):
        resa = self.env["resource.booking"].create({
            "partner_ids": [(6, 0, [self.partenaire.id])],
            "type_id": self.type_rdv.id,
            "combination_id": self.combinaison.id,
            "combination_auto_assign": False,
            "start": fields.Datetime.now() + dans,
            "duration": 1.0,
        })
        resa.state = "confirmed"
        resa._portal_ensure_token()
        self.env.cr.flush()
        return resa

    def _base(self, resa):
        return "/appointment/b/%d/%s/attendance" % (resa.id, resa.access_token)

    # -- 1. un GET ne décide rien -------------------------------------------

    def test_un_get_ne_confirme_pas(self):
        """La propriété centrale. Un aperçu de lien ne doit rien écrire."""
        resa = self._reservation()
        page = self.url_open(self._base(resa))
        self.assertEqual(page.status_code, 200)
        resa.invalidate_recordset()
        self.assertEqual(
            resa.bf_attendance_state, "pending",
            "un GET a écrit la présence : un antivirus de messagerie "
            "confirmerait tout seul")
        self.assertFalse(resa.bf_attendance_confirmed_at)

    def test_un_head_ne_confirme_pas(self):
        """Werkzeug ajoute HEAD d'office : la garde doit viser POST, pas GET."""
        resa = self._reservation()
        self.opener.request("HEAD", self.base_url() + self._base(resa))
        resa.invalidate_recordset()
        self.assertEqual(resa.bf_attendance_state, "pending")

    def test_un_get_ne_decline_pas(self):
        resa = self._reservation()
        self.url_open(self._base(resa) + "/decline")
        resa.invalidate_recordset()
        self.assertEqual(resa.bf_attendance_state, "pending")
        self.assertFalse(resa.bf_attendance_declined_at)

    # -- 2. le POST écrit ----------------------------------------------------

    def _poster(self, resa, chemin=""):
        page = self.url_open(self._base(resa))
        self.assertEqual(page.status_code, 200)
        jeton = re.search(r'name="csrf_token"[^>]*value="([^"]+)"', page.text)
        self.assertTrue(jeton, "la page de présence porte son jeton CSRF")
        reponse = self.url_open(
            self._base(resa) + chemin, data={"csrf_token": jeton.group(1)})
        resa.invalidate_recordset()
        return reponse

    def test_un_post_confirme(self):
        resa = self._reservation()
        self.assertEqual(self._poster(resa).status_code, 200)
        self.assertEqual(resa.bf_attendance_state, "confirmed")
        self.assertTrue(resa.bf_attendance_confirmed_at)

    def test_un_post_decline_et_previent_l_organisateur(self):
        resa = self._reservation()
        resa.user_id = self.env.ref("base.user_admin")
        avant = self.env["mail.mail"].search([], order="id desc", limit=1).id or 0
        self._poster(resa, "/decline")
        self.assertEqual(resa.bf_attendance_state, "declined")
        self.assertTrue(resa.bf_attendance_declined_at)
        courriels = self.env["mail.mail"].sudo().search([("id", ">", avant)])
        messages = self.env["mail.message"].search(
            [("model", "=", "resource.booking"), ("res_id", "=", resa.id)])
        self.assertTrue(
            courriels or messages,
            "un désistement doit laisser une trace pour l'organisateur")

    # -- 3. le bouton se rend depuis un gabarit de courriel ------------------

    def test_le_bouton_se_rend_depuis_le_gabarit_de_rappel(self):
        """Attrape le piège de l'underscore, qu'aucun test de modèle ne voit."""
        resa = self._reservation()
        gabarit = self.env.ref("bf_appointment.mail_template_reminder_1d")
        rendu = gabarit._render_field("body_html", [resa.id])[resa.id]
        self.assertIn(
            "/attendance", rendu,
            "le rappel ne porte pas le lien de présence : soit le gabarit ne "
            "l'appelle pas, soit l'appel a échoué en silence")
        # Le libellé suit la langue du RENDU, qui en essai est celle de
        # l'environnement et non celle du demandeur : on exige le libellé, pas
        # une langue. Vouloir le français ici éprouverait la base d'essai, pas le code.
        self.assertTrue(
            "Confirmer ma présence" in rendu or "Confirm my attendance" in rendu,
            "le rappel ne porte le libellé dans aucune des deux langues")

    def test_le_bouton_se_tait_une_fois_repondu(self):
        resa = self._reservation()
        self.assertIn("/attendance", resa.bf_attendance_cta_html())
        resa._bf_attendance_set(True)
        self.assertEqual(
            resa.bf_attendance_cta_html(), "",
            "le bouton relance quelqu'un qui a déjà répondu")

    def test_le_bouton_parait_sur_une_reservation_d_avant_la_montee(self):
        """Un `default=` ne remplit pas les lignes existantes : elles sont NULL.

        Écrit `!= "pending"`, le test du bouton l'aurait retiré de TOUTES les
        réservations d'avant la montée, c'est-à-dire de celles de la personne
        qui a demandé la fonction. On force le NULL pour l'éprouver.
        """
        resa = self._reservation()
        self.env.cr.execute(
            "UPDATE resource_booking SET bf_attendance_state = NULL WHERE id = %s",
            [resa.id])
        resa.invalidate_recordset(["bf_attendance_state"])
        self.assertFalse(resa.bf_attendance_state, "le NULL n'a pas été posé")
        self.assertIn(
            "/attendance", resa.bf_attendance_cta_html(),
            "le bouton disparaît sur une réservation d'avant la montée")

    def test_le_bouton_se_tait_sur_un_rendez_vous_passe(self):
        resa = self._reservation(dans=timedelta(hours=-5))
        self.assertFalse(resa.bf_attendance_open())
        self.assertEqual(resa.bf_attendance_cta_html(), "")

    def test_rien_ne_s_ecrit_sur_un_rendez_vous_passe(self):
        resa = self._reservation(dans=timedelta(hours=-5))
        self.assertFalse(resa._bf_attendance_set(True))
        self.assertEqual(resa.bf_attendance_state, "pending")

    # -- 3b. la page de gestion ---------------------------------------------

    def test_la_page_de_gestion_porte_le_lien_de_presence(self):
        """Attrape l'underscore sur une méthode appelée par un gabarit PUBLIC.

        Écrite `_bf_attendance_open`, elle faisait échouer le rendu de toute la
        page « Gérer mon rendez-vous », pas seulement du lien neuf. Aucun essai
        du module ne rendait cette page : celui-ci la rend.
        """
        resa = self._reservation()
        page = self.url_open("/appointment/b/%d/%s" % (resa.id, resa.access_token))
        self.assertEqual(
            page.status_code, 200,
            "la page de gestion ne se rend plus : une méthode appelée depuis "
            "le gabarit est probablement préfixée d'un underscore")
        self.assertIn("/attendance", page.text)

    def test_la_page_ne_promet_rien_sur_un_rendez_vous_passe(self):
        resa = self._reservation(dans=timedelta(hours=-5))
        page = self.url_open(self._base(resa))
        self.assertEqual(page.status_code, 200)
        self.assertTrue(
            "Rien à confirmer" in page.text or "Nothing to confirm" in page.text,
            "la page propose de confirmer une rencontre déjà passée")
        self.assertNotIn("Oui, je serai là", page.text)

    # -- 4. la garde du cron -------------------------------------------------

    def _planification(self, heures, seulement_sans_confirmation=False):
        return self.env["appointment.email.schedule"].create({
            "type_id": self.type_rdv.id, "trigger": "before",
            "hours": heures, "template_id": self.gabarit.id,
            "bf_only_if_unconfirmed": seulement_sans_confirmation,
        })

    def test_la_garde_saute_sans_reclamer_la_planification(self):
        """Réclamer au premier tick éteindrait l'avis pour toujours."""
        resa = self._reservation(dans=timedelta(hours=24))
        planif = self._planification(24, seulement_sans_confirmation=True)
        resa._bf_attendance_set(True)
        self.env["resource.booking"]._cron_send_appointment_emails()
        resa.invalidate_recordset()
        self.assertNotIn(
            planif, resa.sent_schedule_ids,
            "la planification a été réclamée alors que l'envoi était sauté")

    def test_l_avis_part_quand_personne_n_a_confirme(self):
        resa = self._reservation(dans=timedelta(hours=24))
        planif = self._planification(24, seulement_sans_confirmation=True)
        self.env["resource.booking"]._cron_send_appointment_emails()
        resa.invalidate_recordset()
        self.assertIn(
            planif, resa.sent_schedule_ids,
            "l'avis « personne n'a confirmé » n'est pas parti")
