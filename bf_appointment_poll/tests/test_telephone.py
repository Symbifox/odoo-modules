"""Le lien Talk de l'annonce « C'est fixé » se coupe sur un téléphone."""
import importlib.util
import os
from datetime import timedelta

from odoo import Command, fields
from odoo.tests import TransactionCase, tagged

XMLID = "bf_appointment_poll.mail_template_poll_scheduled"
TALK = "https://nextcloud.exemple.invalid/index.php/call/abcd1234efgh5678"


def _migration():
    chemin = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                          "migrations", "18.0.1.20.1", "end-migrate.py")
    spec = importlib.util.spec_from_file_location("_mig_bf_appointment_poll_18_0_1_20_1", chemin)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@tagged("post_install", "-at_install", "bf_appointment_poll")
class TestTelephone(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True, tz="UTC"))
        calendrier = cls.env["resource.calendar"].create({
            "name": "24/7 essai",
            "tz": "UTC",
            "attendance_ids": [Command.create({
                "name": "Jour %s" % d, "dayofweek": str(d), "hour_from": 0.0,
                "hour_to": 24.0, "day_period": "morning"}) for d in range(7)],
        })
        ressource = cls.env["resource.resource"].create({
            "name": "Salle essai", "calendar_id": calendrier.id,
            "resource_type": "material", "tz": "UTC"})
        combinaison = cls.env["resource.booking.combination"].create({
            "resource_ids": [Command.set([ressource.id])]})
        genre = cls.env["resource.booking.type"].create({
            "name": "Type essai", "duration": 1.0, "slot_duration": 1.0,
            "modifications_deadline": 0.0, "combination_assignment": "sorted",
            "resource_calendar_id": calendrier.id,
            "combination_rel_ids": [Command.create({
                "sequence": 0, "combination_id": combinaison.id})],
        })
        cls.poll = cls.env["appointment.poll"].create({
            "name": "Rencontre essai", "type_id": genre.id, "max_slots": 2})
        cls.participant = cls.env["appointment.poll.participant"].create({
            "poll_id": cls.poll.id, "email": "participant@exemple.invalid", "required": True})

    def test_le_lien_rendu_se_coupe(self):
        """Le courriel réellement rendu porte le style sur le lien Talk, et sur lui seul."""
        debut = (fields.Datetime.now() + timedelta(days=3)).replace(minute=0, second=0,
                                                                   microsecond=0)
        plage = self.env["appointment.poll.slot"].create({
            "poll_id": self.poll.id, "start": debut, "stop": debut + timedelta(hours=1)})
        self.poll.state = "closed"
        booking = self.poll.action_schedule(plage)
        booking.videocall_location = TALK
        template = self.env.ref(XMLID)
        for lang in ("en_US", "fr_CA"):
            if not self.env["res.lang"]._lang_get(lang):
                continue
            with self.subTest(lang=lang):
                corps = str(template.with_context(lang=lang)._render_field(
                    "body_html", self.participant.ids)[self.participant.id])
                self.assertIn(TALK, corps)
                self.assertEqual(corps.count("overflow-wrap:anywhere"), 1, corps)
                debut_lien = corps.index('href="%s"' % TALK)
                balise = corps[debut_lien:corps.index(">", debut_lien)]
                self.assertIn("overflow-wrap:anywhere", balise)
                # La colonne des libellés se réduit à son contenu : au bureau, l'adresse
                # garde sa ligne au lieu de se couper en plein mot sous les 38 %.
                self.assertIn("font-size:14px; width:1%;", corps)
                self.assertNotIn("width:38%", corps)

    def test_sans_lien_la_colonne_garde_ses_38(self):
        debut = (fields.Datetime.now() + timedelta(days=4)).replace(minute=0, second=0,
                                                                   microsecond=0)
        plage = self.env["appointment.poll.slot"].create({
            "poll_id": self.poll.id, "start": debut, "stop": debut + timedelta(hours=1)})
        self.poll.state = "closed"
        booking = self.poll.action_schedule(plage)
        booking.videocall_location = False
        corps = str(self.env.ref(XMLID)._render_field(
            "body_html", self.participant.ids)[self.participant.id])
        self.assertIn("font-size:14px; width:38%;", corps)
        self.assertNotIn("overflow-wrap:anywhere", corps)

    def test_chaque_langue_stockee_coupe_le_lien(self):
        template = self.env.ref(XMLID)
        self.env.cr.execute("SELECT body_html FROM mail_template WHERE id = %s", [template.id])
        for lang, corps in self.env.cr.fetchone()[0].items():
            with self.subTest(lang=lang):
                mig = _migration()
                self.assertEqual(corps.count(mig.NOUVEAU), 1)
                self.assertEqual(corps.count(mig.COLONNE_NEUVE), 1)
                self.assertNotIn(mig.COLONNE, corps)

    def test_migration_recrit_une_fois(self):
        mig = _migration()
        avant = (mig.COLONNE + 'Quand</td>'
                 '<td>Où</td><td><a t-attf-href="{{ booking.videocall_location }}" '
                 + mig.ANCIEN + '</td>')
        apres = mig.recrire(avant)
        self.assertEqual(apres.count("overflow-wrap:anywhere"), 1)
        self.assertIn(mig.COLONNE_NEUVE, apres)
        self.assertIsNone(mig.recrire(apres), "rejouée, elle ne change rien")

    def test_migration_laisse_un_gabarit_retouche(self):
        mig = _migration()
        # Lien retouché (style du locataire), retiré, ou en double : rien n'est récrit.
        self.assertIsNone(mig.recrire(
            't-attf-style="color:red;"><t t-out="booking.videocall_location"/></a>'))
        self.assertIsNone(mig.recrire("<p>Pas de lien</p>"))
        self.assertIsNone(mig.recrire(mig.COLONNE + mig.ANCIEN + mig.ANCIEN))
        # Tout ou rien : la colonne retouchée, le lien n'est pas récrit seul.
        self.assertIsNone(mig.recrire('<td style="width:30%;">' + mig.ANCIEN))
