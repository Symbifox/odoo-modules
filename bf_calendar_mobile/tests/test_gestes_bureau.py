"""Les gestes du bureau sur une rencontre, au téléphone.

Annuler (avec la portée d'une série), prévenir les invités, POKE, dupliquer,
corbeille. Chaque essai passe par le vrai geste du bureau, jamais par une
écriture de champ : ce qui compte, c'est ce que reçoivent les invités, et seul
le vrai geste le dit.

Les courriels sont comptés de deux façons, parce qu'ils partent de deux façons :

* les avis du bureau (annulation, changement, POKE) passent par la FILE : un
  `mail.mail` en `outgoing`, lu en base ;
* l'invitation du cœur, au double d'une rencontre, part en `force_send` : elle
  est lue par la passerelle simulée (`mock_mail_gateway`).

Les essais qui demandent `bf_calendar_invite` ou `bf_calendar_trash` se
retirent là où le module manque, et ceux du lien mou ne tournent que là.
"""

import json
import uuid
from datetime import datetime, timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import HttpCase, TransactionCase, tagged

from odoo.addons.bf_calendar_mobile.models.gestes_bureau import instant_iso
from odoo.addons.mail.tests.common import MockEmail

BASE = "/bf_calendar/mobile/v1"


def _a_invite(env):
    return "bf.calendar.event.cancel" in env


def _a_corbeille(env):
    return hasattr(env["calendar.event"], "_bf_trash")


def _langues(env):
    for code in ("fr_CA", "en_CA"):
        env["res.lang"]._activate_lang(code)
    modules = [
        m
        for m in ("calendar", "bf_calendar_invite", "bf_calendar_mobile")
        if env["ir.module.module"].search_count(
            [("name", "=", m), ("state", "=", "installed")]
        )
    ]
    env["ir.module.module"]._load_module_terms(modules, ["fr_CA"], overwrite=True)


class _Socle(MockEmail):
    """Un organisateur, un invité externe francophone, une rencontre à venir."""

    @classmethod
    def _socle(cls):
        _langues(cls.env)
        groupes = [
            cls.env.ref("base.group_user").id,
            cls.env.ref("project.group_project_user").id,
        ]
        cls.org = cls.env["res.users"].create(
            {
                "name": "Organisatrice Banc",
                "login": "banc.gestes.org",
                "email": "org.gestes@example.com",
                "lang": "en_CA",
                "tz": "America/Toronto",
                "groups_id": [(6, 0, groupes)],
            }
        )
        cls.invite = cls.env["res.partner"].create(
            {
                "name": "Invitée Externe",
                "email": "invitee.gestes@example.com",
                "lang": "fr_CA",
                "tz": "America/Toronto",
            }
        )
        cls.Event = cls.env["calendar.event"].with_context(
            mail_create_nosubscribe=True, no_mail_to_attendees=True
        )
        cls.debut = fields.Datetime.now().replace(microsecond=0) + timedelta(days=3)
        cls.rencontre = cls._rencontre("Statutaire du banc", cls.debut)

    @classmethod
    def _rencontre(cls, nom, debut, **extra):
        return cls.Event.with_user(cls.org).create(
            dict(
                {
                    "name": nom,
                    "start": debut,
                    "stop": debut + timedelta(hours=1),
                    "user_id": cls.org.id,
                    "partner_ids": [(6, 0, (cls.org.partner_id | cls.invite).ids)],
                    "videocall_location": "https://meet.example.com/banc-gestes",
                },
                **extra,
            )
        )

    def _file(self, sujet_contient=None):
        """Les courriels mis en FILE vers l'invitée depuis le début de l'essai."""
        mails = (
            self.env["mail.mail"]
            .sudo()
            .search(
                [
                    ("id", ">", self.plancher_mail),
                    ("recipient_ids", "in", self.invite.ids),
                ]
            )
        )
        if sujet_contient:
            mails = mails.filtered(lambda m: sujet_contient in (m.subject or ""))
        return mails

    def setUp(self):
        super().setUp()
        self.plancher_mail = (
            self.env["mail.mail"].sudo().search([], order="id desc", limit=1).id or 0
        )


@tagged("post_install", "-at_install", "bf_calendar_mobile")
class TestGestesBureau(_Socle, TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._socle()

    def _ev(self, event=None):
        """La rencontre comme la requête la lit : sans le contexte de sa
        création (`no_mail_to_attendees`), avec les droits de l'organisatrice."""
        return (
            self.env["calendar.event"]
            .with_user(self.org)
            .browse((event or self.rencontre).id)
        )

    # ------------------------------------------------------------------
    # Capacité et boutons
    # ------------------------------------------------------------------

    def test_features_suivent_les_modules(self):
        offerts = self.env["calendar.event"]._mobile_gestes_offerts()
        self.assertEqual(
            set(offerts), {"cancel", "notice", "poke", "duplicate", "trash"}
        )
        self.assertEqual(offerts["cancel"], _a_invite(self.env))
        self.assertEqual(
            offerts["notice"], "bf.calendar.event.change.notice" in self.env
        )
        self.assertEqual(
            offerts["poke"], hasattr(self.env["calendar.event"], "action_bf_poke")
        )
        self.assertTrue(offerts["duplicate"])
        self.assertEqual(offerts["trash"], _a_corbeille(self.env))

    def test_fiche_porte_les_boutons_du_bureau(self):
        fiche = self._ev().mobile_detail()
        self.assertIn("recurring", fiche)
        self.assertFalse(fiche["recurring"])
        actions = fiche["actions"]
        self.assertEqual(
            set(actions),
            {"cancel", "notice", "poke", "duplicate", "trash", "duplicate_guests"},
        )
        self.assertTrue(actions["duplicate"])
        self.assertTrue(actions["duplicate_guests"], "pas une invitation reçue")
        if not _a_invite(self.env):
            self.assertFalse(actions["cancel"] or actions["notice"] or actions["poke"])
            return
        self.assertTrue(actions["cancel"])
        self.assertTrue(actions["poke"])
        self.assertFalse(actions["notice"], "rien n'a changé : aucun avis dû")
        self.assertFalse(actions["trash"], "corbeille seulement après l'annulation")

    def test_sans_droit_d_ecriture_aucun_bouton_et_refus(self):
        """Un invité qui lit la rencontre sans pouvoir l'écrire (règle d'accès)."""
        if not _a_invite(self.env):
            self.skipTest("bf_calendar_invite absent")
        lecteur = self.env["res.users"].create(
            {
                "name": "Lecteur Banc",
                "login": "banc.gestes.lecteur",
                "email": "lecteur.gestes@example.com",
                "groups_id": [(6, 0, [self.env.ref("base.group_user").id])],
            }
        )
        # Globale, parce que les règles de GROUPE s'additionnent : celle du
        # cœur (« All Calendar Event for employees », 1 = 1) rouvrirait
        # l'écriture. Ne retire l'écriture qu'à ce lecteur.
        self.env["ir.rule"].create(
            {
                "name": "Banc : pas d'écriture pour le lecteur",
                "model_id": self.env.ref("calendar.model_calendar_event").id,
                "domain_force": f"[(0, '=', 1)] if user.id == {lecteur.id} "
                "else [(1, '=', 1)]",
                "perm_read": False,
                "perm_create": False,
                "perm_write": True,
                "perm_unlink": False,
            }
        )
        self.rencontre.with_context(no_mail_to_attendees=True).write(
            {"partner_ids": [(4, lecteur.partner_id.id)]}
        )
        ev = self.rencontre.with_user(lecteur)
        self.assertTrue(ev.user_can_edit, "invité : éditeur aux yeux du cœur")
        actions = ev.mobile_detail()["actions"]
        self.assertFalse(actions["cancel"])
        self.assertFalse(actions["notice"])
        self.assertFalse(actions["poke"])
        with self.assertRaises(AccessError):
            ev.mobile_cancel("self_only", notify=True)
        with self.assertRaises(AccessError):
            ev.mobile_cancel_preview("self_only")
        with self.assertRaises(AccessError):
            ev.mobile_poke()
        self.assertNotEqual(self.rencontre.bf_event_status, "cancelled")
        self.assertFalse(self._file())

    def test_plage_retenue_ne_s_annule_pas(self):
        if (
            not _a_invite(self.env)
            or "bf_hold_for_id" not in self.env["calendar.event"]._fields
        ):
            self.skipTest("bf_calendar_hold absent")
        plage = self._rencontre(
            "Plage retenue",
            self.debut + timedelta(days=1),
            bf_hold_for_id=self.rencontre.id,
        )
        self.assertFalse(self._ev(plage).mobile_detail()["actions"]["cancel"])
        with self.assertRaises(UserError):
            self._ev(plage).mobile_cancel()

    # ------------------------------------------------------------------
    # Annuler
    # ------------------------------------------------------------------

    def test_apercu_d_annulation_ne_laisse_rien(self):
        if not _a_invite(self.env):
            self.skipTest("bf_calendar_invite absent")
        Assistant = self.env["bf.calendar.event.cancel"].sudo()
        avant = Assistant.search_count([])
        apercu = self._ev().mobile_cancel_preview("self_only")
        self.assertEqual(
            Assistant.search_count([]), avant, "l'aperçu n'enregistre rien"
        )
        self.assertEqual(apercu["count"], 1)
        self.assertFalse(apercu["has_series"])
        self.assertEqual(apercu["scope"], "self_only")
        self.assertEqual(
            apercu["recipients"],
            [{"name": "Invitée Externe", "email": "invitee.gestes@example.com"}],
        )
        self.assertEqual(apercu["warning"], "")
        self.assertEqual(apercu["first"], apercu["last"])
        self.assertNotEqual(self.rencontre.bf_event_status, "cancelled")

    def test_annuler_sans_avis_n_ecrit_a_personne(self):
        if not _a_invite(self.env):
            self.skipTest("bf_calendar_invite absent")
        rep = self._ev().mobile_cancel("self_only", notify=False, reason="Grippe")
        self.assertEqual(rep["cancelled"], 1)
        self.assertEqual(self.rencontre.bf_event_status, "cancelled")
        self.assertEqual(self.rencontre.show_as, "free")
        self.assertEqual(self.rencontre.bf_cancellation_reason, "Grippe")
        self.assertFalse(self._file(), "notify faux : aucun avis")
        self.assertFalse(rep["event"]["actions"]["cancel"])

    def test_annuler_avec_avis_le_met_en_file(self):
        if not _a_invite(self.env):
            self.skipTest("bf_calendar_invite absent")
        self._ev().mobile_cancel("self_only", notify=True, reason="Grippe")
        avis = self._file()
        self.assertEqual(len(avis), 1, "un avis, à l'invitée")
        self.assertEqual(avis.state, "outgoing", "mis en file, pas envoyé de force")
        self.assertNotIn(
            self.org.partner_id, avis.recipient_ids, "pas à l'organisatrice"
        )
        self.assertTrue(
            avis.attachment_ids.filtered(lambda a: a.name.endswith(".ics")),
            "l'avis porte le .ics qui retire l'entrée",
        )

    def test_serie_trois_portees_et_passe_intact(self):
        if not _a_invite(self.env):
            self.skipTest("bf_calendar_invite absent")
        maintenant = fields.Datetime.now().replace(microsecond=0)
        base = self._rencontre(
            "Série du banc",
            maintenant - timedelta(days=14),
            recurrency=True,
            rrule_type="weekly",
            interval=1,
            end_type="count",
            count=6,
            **{fields.Datetime.now().strftime("%a").lower()[:3]: True},
        )
        serie = base.recurrence_id.calendar_event_ids.sorted("start")
        self.assertEqual(len(serie), 6)
        passees = serie.filtered(lambda e: e.stop < maintenant)
        self.assertEqual(len(passees), 2)
        avenir = serie - passees
        visee = avenir[1]  # la deuxième à venir
        ev = self._ev(visee)
        self.assertTrue(ev.mobile_detail()["recurring"])
        compte = {
            p: ev.mobile_cancel_preview(p)["count"]
            for p in ("self_only", "future_events", "all_events")
        }
        self.assertEqual(compte, {"self_only": 1, "future_events": 3, "all_events": 4})
        apercu = ev.mobile_cancel_preview("all_events")
        self.assertTrue(apercu["has_series"])
        self.assertEqual(
            apercu["first"], avenir[0].start.strftime("%Y-%m-%dT%H:%M:%SZ")
        )
        self.assertTrue(apercu["summary"], "le bureau écrit les dates touchées")
        rep = ev.mobile_cancel("all_events", notify=True)
        self.assertEqual(rep["cancelled"], 4)
        self.assertEqual(set(avenir.mapped("bf_event_status")), {"cancelled"})
        self.assertNotIn(
            "cancelled", passees.mapped("bf_event_status"), "le passé n'est pas touché"
        )
        self.assertEqual(len(self._file()), 1, "un seul avis pour la série")

    def test_portee_inconnue_refusee(self):
        if not _a_invite(self.env):
            self.skipTest("bf_calendar_invite absent")
        with self.assertRaises(UserError):
            self._ev().mobile_cancel_preview("toutes")

    # ------------------------------------------------------------------
    # Prévenir
    # ------------------------------------------------------------------

    def test_prevenir_apres_un_deplacement(self):
        if not _a_invite(self.env):
            self.skipTest("bf_calendar_invite absent")
        ev = self._ev()
        apercu = ev.mobile_notice_preview()
        self.assertTrue(apercu["blocker"], "rien n'a changé : le bureau le dit")
        with self.assertRaises(UserError):
            ev.mobile_notice()
        ev.mobile_write(
            {
                "start": fields.Datetime.to_string(self.debut + timedelta(hours=2)),
                "stop": fields.Datetime.to_string(self.debut + timedelta(hours=3)),
            }
        )
        self.assertTrue(ev.mobile_detail()["actions"]["notice"], "le bandeau du bureau")
        apercu = ev.mobile_notice_preview()
        self.assertEqual(apercu["blocker"], "")
        self.assertTrue(apercu["lines"])
        self.assertEqual(set(apercu["lines"][0]), {"label", "before", "after"})
        self.assertEqual(
            [r["email"] for r in apercu["recipients"]], ["invitee.gestes@example.com"]
        )
        self.assertFalse(self._file(), "l'aperçu n'envoie rien")
        rep = ev.mobile_notice("Désolée du changement")
        avis = self._file()
        self.assertEqual(len(avis), 1)
        self.assertEqual(avis.state, "outgoing")
        self.assertIn("Désolée du changement", avis.body_html)
        self.assertFalse(rep["event"]["actions"]["notice"], "l'avis n'est plus dû")
        self.assertTrue(rep["sent"])
        self.assertFalse(self.rencontre.bf_change_note, "la note vaut pour un avis")

    def _deplacer(self):
        self._ev().mobile_write(
            {
                "start": fields.Datetime.to_string(self.debut + timedelta(hours=2)),
                "stop": fields.Datetime.to_string(self.debut + timedelta(hours=3)),
            }
        )

    def test_prevenir_un_envoi_rate_dit_non_envoye(self):
        """L'envoi du bureau rattrape son propre échec : `sent` se relit."""
        if not _a_invite(self.env):
            self.skipTest("bf_calendar_invite absent")
        self._deplacer()
        classe = type(self.env["calendar.event"])
        with patch.object(
            classe, "_bf_send_change_notice", lambda s: s.env["mail.mail"]
        ):
            rep = self._ev().mobile_notice()
        self.assertFalse(rep["sent"])
        self.assertTrue(rep["event"]["actions"]["notice"], "toujours dû")

    def test_prevenir_refuse_a_la_corbeille(self):
        if not _a_invite(self.env):
            self.skipTest("bf_calendar_invite absent")
        self._deplacer()
        self.rencontre.with_context(bf_trash_bypass=True).write({"active": False})
        with self.assertRaises(UserError):
            self._ev().mobile_notice_preview()
        with self.assertRaises(UserError):
            self._ev().mobile_notice()

    # ------------------------------------------------------------------
    # POKE
    # ------------------------------------------------------------------

    def test_poke_dans_la_langue_de_l_invitee(self):
        if not _a_invite(self.env):
            self.skipTest("bf_calendar_invite absent")
        ev = self._ev()
        Compositeur = self.env["mail.compose.message"].sudo()
        avant = Compositeur.search_count([])
        apercu = ev.mobile_poke_preview()
        self.assertEqual(
            Compositeur.search_count([]), avant, "l'aperçu n'enregistre rien"
        )
        self.assertEqual(apercu["lang"], "fr_CA")
        self.assertTrue(
            apercu["subject"].startswith("On se voit toujours"), apercu["subject"]
        )
        self.assertIn("Statutaire du banc", apercu["subject"])
        self.assertNotIn("<", apercu["body"], "texte brut")
        self.assertEqual(apercu["join_url"], "https://meet.example.com/banc-gestes")
        self.assertEqual(
            [r["email"] for r in apercu["recipients"]], ["invitee.gestes@example.com"]
        )
        self.assertFalse(self._file())
        rep = ev.mobile_poke()
        self.assertEqual(rep["sent"], 1)
        mail = self._file()
        self.assertEqual(len(mail), 1)
        self.assertEqual(mail.state, "outgoing", "mis en file")
        self.assertEqual(mail.subject, apercu["subject"], "envoyé = montré")
        trace = self.rencontre.message_ids.filtered(
            lambda m: m.subject == apercu["subject"]
        )
        self.assertEqual(len(trace), 1, "la même trace au fil que le compositeur")
        self.assertEqual(trace.subtype_id, self.env.ref("mail.mt_comment"))

    def test_poke_sans_invite_ne_part_pas(self):
        if not _a_invite(self.env):
            self.skipTest("bf_calendar_invite absent")
        seule = self.Event.with_user(self.org).create(
            {
                "name": "Seule",
                "start": self.debut,
                "stop": self.debut + timedelta(hours=1),
                "user_id": self.org.id,
                "partner_ids": [(6, 0, self.org.partner_id.ids)],
            }
        )
        apercu = self._ev(seule).mobile_poke_preview()
        self.assertEqual(apercu["recipients"], [])
        self.assertTrue(apercu["warning"])
        with self.assertRaises(UserError):
            self._ev(seule).mobile_poke()

    def test_poke_en_anglais_pour_un_invite_anglophone(self):
        if not _a_invite(self.env):
            self.skipTest("bf_calendar_invite absent")
        self.invite.lang = "en_CA"
        apercu = self._ev().mobile_poke_preview()
        self.assertEqual(apercu["lang"], "en_CA")
        self.assertTrue(apercu["subject"].startswith("Still on for"), apercu["subject"])

    # ------------------------------------------------------------------
    # Dupliquer
    # ------------------------------------------------------------------

    def _vers_l_invitee(self):
        return [
            m
            for m in self._mails
            if "invitee.gestes@example.com" in " ".join(m["email_to"])
        ]

    def test_dupliquer_sans_notify_n_invite_personne(self):
        """Le défaut : aucun courriel sans qu'on le demande."""
        nouveau = self.debut + timedelta(days=7)
        with self.mock_mail_gateway():
            rep = self._ev().mobile_duplicate(
                fields.Datetime.to_string(nouveau),
                fields.Datetime.to_string(nouveau + timedelta(hours=1)),
            )
        self.assertEqual(rep["invited"], 0)
        self.assertFalse(self._vers_l_invitee(), "notify absent : aucune invitation")
        self.assertFalse(self._new_mails, "aucun mail.mail")
        double = self.env["calendar.event"].browse(rep["event"]["id"])
        self.assertEqual(
            double.partner_ids, self.org.partner_id, "sans notify, à moi seule"
        )
        self.assertEqual(rep["event"]["attendees"], 1)

    def test_dupliquer_sans_notify_rien_ne_leur_ecrit_plus_tard(self):
        """Un double qui garderait les invités sans les
        inviter recevrait quand même le rappel courriel et le rappel de
        confirmation, recopiés de l'original. Témoin : le même double AVEC
        notify est bien pris par le rappel de confirmation."""
        if not _a_invite(self.env):
            self.skipTest("bf_calendar_invite absent")
        Ev = self.env["calendar.event"]
        alarme = self.env["calendar.alarm"].create(
            {
                "name": "Banc courriel gestes",
                "alarm_type": "email",
                "duration": 1,
                "interval": "hours",
            }
        )
        etiquette = self.env["calendar.event.type"].create(
            {"name": "Banc confirmer gestes", "bf_confirm_reminder": True}
        )
        self.rencontre.write(
            {"alarm_ids": [(6, 0, alarme.ids)], "categ_ids": [(6, 0, etiquette.ids)]}
        )
        # Dans la fenêtre du rappel de confirmation, dès maintenant.
        debut = (
            fields.Datetime.now().replace(microsecond=0)
            + timedelta(hours=Ev._bf_confirm_reminder_hours())
            - timedelta(minutes=10)
        )
        fin = debut + timedelta(hours=1)
        with self.mock_mail_gateway():
            rep = self._ev().mobile_duplicate(
                fields.Datetime.to_string(debut), fields.Datetime.to_string(fin)
            )
            seul = Ev.browse(rep["event"]["id"])
            self.assertEqual(seul.alarm_ids, alarme, "l'alarme se recopie")
            self.assertTrue(seul.bf_confirm_reminder_armed, "l'étiquette aussi")
            self.assertEqual(seul.attendee_ids.partner_id, self.org.partner_id)
            temoin = Ev.browse(
                self._ev().mobile_duplicate(
                    fields.Datetime.to_string(debut),
                    fields.Datetime.to_string(fin),
                    notify=True,
                )["event"]["id"]
            )
            plancher = (
                self.env["mail.mail"].sudo().search([], order="id desc", limit=1).id
            )
            envoyes = Ev._cron_bf_confirm_reminders()
            seul.attendee_ids._send_mail_to_attendees(
                self.env.ref("calendar.calendar_template_meeting_reminder"),
                force_send=False,
            )
        self.assertIn(temoin.id, envoyes.mapped("res_id"), "témoin : le cron mord")
        self.assertNotIn(seul.id, envoyes.mapped("res_id"))
        apres = self.env["mail.mail"].sudo().search([("id", ">", plancher)])
        self.assertFalse(
            apres.filtered(
                lambda m: m.res_id == seul.id and self.invite in m.recipient_ids
            ),
            "rien vers l'invitée, ni rappel ni confirmation",
        )

    def test_dupliquer_sans_notify_une_seule_poussee_nextcloud(self):
        """La réduction se fait AVANT toute poussée, et le
        double part une fois vers Nextcloud, avec moi seule en ATTENDEE."""
        if "nextcloud.calendar.sync.config" not in self.env or not hasattr(
            self.env["calendar.event"], "_trigger_sync_webhook"
        ):
            self.skipTest("calendar_nextcloud_sync absent")
        config = (
            self.env["nextcloud.calendar.sync.config"]
            .sudo()
            .create(
                {
                    "name": "Banc gestes",
                    "nextcloud_user": "banc",
                    "nextcloud_base_url": "https://nc.banc.invalid",
                    "caldav_path": "/remote.php/dav/calendars/banc/perso/",
                    "calendar_owner_id": self.org.id,
                    "sync_direction": "both",
                }
            )
        )
        self.rencontre.sudo().with_context(skip_nc_sync=True).write(
            {"x_nc_calendar_id": config.id}
        )
        poussees = []

        def espion(enregistrements, action):
            for ev in enregistrements:
                poussees.append((ev.id, action, ev.attendee_ids.partner_id))

        classe = type(self.env["calendar.event"])
        nouveau = self.debut + timedelta(days=12)
        with (
            patch.object(classe, "_trigger_sync_webhook", espion),
            self.mock_mail_gateway(),
        ):
            rep = self._ev().mobile_duplicate(
                fields.Datetime.to_string(nouveau),
                fields.Datetime.to_string(nouveau + timedelta(hours=1)),
            )
        double = self.env["calendar.event"].browse(rep["event"]["id"])
        self.assertEqual(double.x_nc_calendar_id, config)
        self.assertEqual(poussees, [(double.id, "create", self.org.partner_id)])

    def test_invited_compte_les_courriels_seulement(self):
        """Un collègue qui lit dans Odoo n'a pas de courriel."""
        collegue = self.env["res.users"].create(
            {
                "name": "Collègue Banc",
                "login": "banc.gestes.collegue",
                "email": "collegue.gestes@example.com",
                "notification_type": "inbox",
                "groups_id": [(6, 0, [self.env.ref("base.group_user").id])],
            }
        )
        avec = self._rencontre(
            "Avec un collègue",
            self.debut + timedelta(days=5),
            partner_ids=[
                (6, 0, (self.org.partner_id | self.invite | collegue.partner_id).ids)
            ],
        )
        nouveau = self.debut + timedelta(days=13)
        with self.mock_mail_gateway():
            rep = self._ev(avec).mobile_duplicate(
                fields.Datetime.to_string(nouveau),
                fields.Datetime.to_string(nouveau + timedelta(hours=1)),
                notify=True,
            )
        double = self.env["calendar.event"].browse(rep["event"]["id"])
        self.assertIn(collegue.partner_id, double.partner_ids)
        self.assertEqual(rep["invited"], 1, "l'invitée, pas le collègue")

    def test_dupliquer_invite_a_la_nouvelle_heure(self):
        nouveau = self.debut + timedelta(days=7)
        with self.mock_mail_gateway():
            rep = self._ev().mobile_duplicate(
                nouveau.strftime("%Y-%m-%dT%H:%M:%SZ"),
                (nouveau + timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                notify=True,
            )
        self.assertEqual(rep["invited"], 1)
        double = self.env["calendar.event"].browse(rep["event"]["id"])
        self.assertNotEqual(double, self.rencontre)
        self.assertEqual(double.start, nouveau)
        self.assertEqual(double.stop, nouveau + timedelta(minutes=30))
        self.assertEqual(double.duration, 0.5, "la durée suit la nouvelle heure")
        self.assertEqual(rep["event"]["duration"], 0.5)
        self.assertEqual(double.name, self.rencontre.name)
        self.assertEqual(double.partner_ids, self.rencontre.partner_ids)
        self.assertEqual(double.user_id, self.org)
        self.assertFalse(double.recurrency)
        invitations = [
            m
            for m in self._mails
            if "invitee.gestes@example.com" in " ".join(m["email_to"])
        ]
        self.assertEqual(len(invitations), 1, "l'invitation du cœur, comme au bureau")
        self.assertFalse(
            [
                m
                for m in self._mails
                if "org.gestes@example.com" in " ".join(m["email_to"])
            ],
            "pas à l'organisatrice",
        )
        self.assertTrue(
            double.message_ids.filtered(
                lambda m: "duplicated" in (m.body or "") or "dupliqué" in (m.body or "")
            )
        )

    def test_dupliquer_fait_de_moi_l_organisatrice(self):
        """Une rencontre tirée d'un agenda distant est souvent à OdooBot : son
        double est à la personne qui duplique, pas à OdooBot."""
        robot = self.env.ref("base.user_root")
        tiree = self._rencontre(
            "Tirée de Nextcloud", self.debut + timedelta(days=2), user_id=robot.id
        )
        with self.mock_mail_gateway():
            rep = self._ev(tiree).mobile_duplicate(
                fields.Datetime.to_string(self.debut + timedelta(days=9)),
                fields.Datetime.to_string(self.debut + timedelta(days=9, hours=1)),
            )
        self.assertEqual(
            self.env["calendar.event"].browse(rep["event"]["id"]).user_id, self.org
        )

    def test_dupliquer_ne_herite_pas_d_un_contexte_muet(self):
        """La rencontre lue avec le contexte de sa création (`no_mail_to_attendees`)
        invite quand même : le geste du bureau ne dépend pas de qui l'a lue."""
        muette = self.rencontre.with_user(self.org)
        self.assertTrue(muette.env.context.get("no_mail_to_attendees"))
        nouveau = self.debut + timedelta(days=8)
        with self.mock_mail_gateway():
            muette.mobile_duplicate(
                fields.Datetime.to_string(nouveau),
                fields.Datetime.to_string(nouveau + timedelta(hours=1)),
                notify=True,
            )
        self.assertEqual(
            len(
                [
                    m
                    for m in self._mails
                    if "invitee.gestes@example.com" in " ".join(m["email_to"])
                ]
            ),
            1,
        )

    def test_dupliquer_une_invitation_recue_ne_garde_que_moi(self):
        """Les invités d'une invitation reçue sont ceux d'un autre
        organisateur. Même avec `notify`, le double ne les garde ni ne les
        invite."""
        if "x_imip_organizer" not in self.env["calendar.event"]._fields:
            self.skipTest("bf_email_management sans x_imip_organizer")
        recue = self._rencontre(
            "Invitation du client",
            self.debut + timedelta(days=4),
            x_imip_organizer="client@exemple.invalid",
        )
        ev = self._ev(recue)
        actions = ev.mobile_detail()["actions"]
        self.assertTrue(actions["duplicate"])
        self.assertFalse(actions["duplicate_guests"])
        self.assertTrue(self._ev().mobile_detail()["actions"]["duplicate_guests"])
        nouveau = self.debut + timedelta(days=10)
        with self.mock_mail_gateway():
            rep = ev.mobile_duplicate(
                fields.Datetime.to_string(nouveau),
                fields.Datetime.to_string(nouveau + timedelta(hours=1)),
                notify=True,
            )
        double = self.env["calendar.event"].browse(rep["event"]["id"])
        self.assertEqual(double.partner_ids, self.org.partner_id)
        self.assertEqual(rep["invited"], 0)
        self.assertFalse(self._vers_l_invitee(), "rien vers les invités du client")
        self.assertFalse(
            self._new_mails.filtered(lambda m: self.invite in m.recipient_ids)
        )

    def test_instant_du_telephone_en_utc(self):
        Ev = self.env["calendar.event"]
        attendu = datetime(2026, 12, 25, 8, 0)  # noqa: DTZ001 (UTC naïf d'Odoo)
        self.assertEqual(Ev._mobile_instant("2026-12-25T10:00:00+02:00"), attendu)
        self.assertEqual(Ev._mobile_instant("2026-12-25T03:00:00-05:00"), attendu)
        self.assertEqual(Ev._mobile_instant("2026-12-25T08:00:00.123Z"), attendu)
        self.assertEqual(Ev._mobile_instant("2026-12-25 08:00:00"), attendu)
        # Ce que Python 3.10 refuserait tel quel.
        self.assertEqual(Ev._mobile_instant("2026-12-25T10:00:00.1+0200"), attendu)
        self.assertEqual(Ev._mobile_instant("2026-12-25T08:00:00.123456789Z"), attendu)
        self.assertEqual(Ev._mobile_instant("2026-12-25T08:00Z"), attendu)
        self.assertEqual(
            instant_iso("2026-12-25T10:00:00.1+0200"),
            "2026-12-25T10:00:00.100000+02:00",
        )
        self.assertEqual(
            instant_iso("2026-12-25T08:00:00.123456789Z"),
            "2026-12-25T08:00:00.123456+00:00",
        )
        self.assertEqual(instant_iso("2026-12-25"), "2026-12-25T00:00:00")
        self.assertIsNone(instant_iso("2026-12-25Z"))
        for illisible in (
            "demain",
            "2026-12-25T25:00:00Z",
            "2026-12-25T08:00:00+2",
            12,
        ):
            with self.assertRaises(UserError):
                Ev._mobile_instant(illisible)

    def test_dupliquer_une_occurrence_la_sort_de_la_serie(self):
        base = self._rencontre(
            "Série à dupliquer",
            self.debut,
            recurrency=True,
            rrule_type="weekly",
            interval=1,
            end_type="count",
            count=3,
            **{self.debut.strftime("%a").lower()[:3]: True},
        )
        occurrence = base.recurrence_id.calendar_event_ids.sorted("start")[1]
        nouveau = self.debut + timedelta(days=30)
        with self.mock_mail_gateway():
            rep = self._ev(occurrence).mobile_duplicate(
                fields.Datetime.to_string(nouveau),
                fields.Datetime.to_string(nouveau + timedelta(hours=1)),
            )
        double = self.env["calendar.event"].browse(rep["event"]["id"])
        self.assertFalse(double.recurrency)
        self.assertFalse(double.recurrence_id)
        self.assertEqual(
            len(base.recurrence_id.calendar_event_ids), 3, "la série est intacte"
        )

    def test_dupliquer_refuse_une_fin_avant_le_debut(self):
        with self.assertRaises(UserError):
            self._ev().mobile_duplicate("2027-01-10 15:00:00", "2027-01-10 14:00:00")
        with self.assertRaises(UserError):
            self._ev().mobile_duplicate("demain", "2027-01-10 14:00:00")

    def test_dupliquer_une_annulee_refuse(self):
        if not _a_invite(self.env):
            self.skipTest("bf_calendar_invite absent")
        self._ev().mobile_cancel("self_only")
        self.assertFalse(self._ev().mobile_detail()["actions"]["duplicate"])
        with self.assertRaises(UserError):
            self._ev().mobile_duplicate("2027-01-10 14:00:00", "2027-01-10 15:00:00")

    # ------------------------------------------------------------------
    # Corbeille
    # ------------------------------------------------------------------

    def test_corbeille_seulement_apres_l_annulation(self):
        if not _a_corbeille(self.env):
            self.skipTest("bf_calendar_trash absent")
        ev = self._ev()
        with self.assertRaises(UserError):
            ev.mobile_trash()
        self.assertTrue(self.rencontre.active)
        ev.mobile_cancel("self_only")
        self.assertTrue(ev.mobile_detail()["actions"]["trash"])
        rep = ev.mobile_trash()
        self.assertEqual(rep["trashed"], 1)
        self.assertFalse(self.rencontre.active)
        self.assertTrue(self.rencontre.bf_trashed_at)
        self.assertEqual(self.rencontre.bf_trashed_by, self.org)
        # Retrouvée par son identifiant, elle n'offre plus aucun geste.
        self.assertEqual(set(self._ev().mobile_detail()["actions"].values()), {False})
        with self.assertRaises(UserError):
            self._ev().mobile_poke()
        self.assertFalse(self._file(), "la corbeille n'écrit à personne")

    def test_annuler_et_jeter_d_un_geste(self):
        if not _a_corbeille(self.env):
            self.skipTest("bf_calendar_trash absent")
        rep = self._ev().mobile_cancel("self_only", trash=True)
        self.assertEqual((rep["cancelled"], rep["trashed"]), (1, True))
        self.assertFalse(self.rencontre.active)
        self.assertEqual(self.rencontre.bf_event_status, "cancelled")

    # ------------------------------------------------------------------
    # Lien mou
    # ------------------------------------------------------------------

    def test_module_absent_le_geste_se_tait(self):
        if _a_invite(self.env):
            self.skipTest("bf_calendar_invite présent : vu sur la base sans lui")
        offerts = self.env["calendar.event"]._mobile_gestes_offerts()
        self.assertEqual(
            offerts,
            {
                "cancel": False,
                "notice": False,
                "poke": False,
                "duplicate": True,
                "trash": False,
            },
        )
        for geste in (
            lambda e: e.mobile_cancel_preview(),
            lambda e: e.mobile_cancel(),
            lambda e: e.mobile_notice_preview(),
            lambda e: e.mobile_notice(),
            lambda e: e.mobile_poke_preview(),
            lambda e: e.mobile_poke(),
            lambda e: e.mobile_trash(),
        ):
            with self.assertRaises(UserError):
                geste(self._ev())


@tagged("post_install", "-at_install", "bf_calendar_mobile")
class TestGestesBureauRoutes(_Socle, HttpCase):
    """Les routes : jeton, forme des réponses, idempotence, refus en JSON."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._socle()
        cls.jeton = (
            cls.env["bf.email.mobile.device"]
            ._issue(cls.org.id, name="Banc gestes")
            .device_token
        )

    def _get(self, route, **params):
        return self.url_open(
            BASE + route + "?" + "&".join(f"{k}={v}" for k, v in params.items()),
            headers={"Authorization": f"Bearer {self.jeton}"},
            timeout=60,
        )

    def _post(self, route, charge):
        return self.url_open(
            BASE + route,
            data=json.dumps(charge),
            timeout=60,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.jeton}",
            },
        )

    def test_config_annonce_les_gestes(self):
        r = self._get("/config")
        self.assertEqual(r.status_code, 200, r.text)
        features = r.json()["features"]
        self.assertEqual(features["cancel"], _a_invite(self.env))
        self.assertEqual(features["trash"], _a_corbeille(self.env))
        self.assertTrue(features["duplicate"])

    def test_fiche_par_la_route(self):
        r = self._get("/event", id=self.rencontre.id)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIn("actions", r.json()["event"])

    def test_deux_post_meme_uuid_un_seul_avis(self):
        if not _a_invite(self.env):
            self.skipTest("bf_calendar_invite absent")
        cle = str(uuid.uuid4())
        charge = {
            "event_id": self.rencontre.id,
            "scope": "self_only",
            "notify": True,
            "reason": "Rejeu",
            "client_uuid": cle,
        }
        a = self._post("/event/cancel", charge)
        b = self._post("/event/cancel", charge)
        self.assertEqual((a.status_code, b.status_code), (200, 200), a.text + b.text)
        self.assertEqual(a.json()["cancelled"], 1)
        self.assertTrue(b.json().get("replay"))
        self.assertEqual(len(self._file()), 1, "un seul avis malgré deux envois")

    def test_notify_en_chaine_false_n_ecrit_pas(self):
        if not _a_invite(self.env):
            self.skipTest("bf_calendar_invite absent")
        r = self._post(
            "/event/cancel",
            {
                "event_id": self.rencontre.id,
                "notify": "false",
                "client_uuid": str(uuid.uuid4()),
            },
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertFalse(self._file())

    def test_apercu_par_la_route(self):
        if not _a_invite(self.env):
            self.skipTest("bf_calendar_invite absent")
        r = self._get(
            "/event/cancel/preview", event_id=self.rencontre.id, scope="all_events"
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(
            set(r.json()),
            {
                "ok",
                "has_series",
                "scope",
                "count",
                "first",
                "last",
                "summary",
                "recipients",
                "warning",
            },
        )
        r = self._get("/event/poke/preview", key=f"odoo:{self.rencontre.id}")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["subject"])

    def test_corbeille_avant_annulation_refus_lisible(self):
        if not _a_corbeille(self.env):
            self.skipTest("bf_calendar_trash absent")
        r = self._post(
            "/event/trash",
            {"event_id": self.rencontre.id, "client_uuid": str(uuid.uuid4())},
        )
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["error"], "bad_request")
        self.assertTrue(r.json()["detail"])
        self.assertTrue(self.rencontre.active)

    def test_identifiant_illisible_400(self):
        for charge in (
            {"event_id": "abc"},
            {"event_id": [1]},
            {"event_id": True},
            {"event_id": 12.9},
            {"key": "odoo:x"},
            {"event_id": "²"},
            {"key": "odoo:²"},
            {"key": 5},
        ):
            r = self._post(
                "/event/duplicate",
                dict(charge, start="2027-01-10 14:00:00", stop="2027-01-10 15:00:00"),
            )
            self.assertEqual(r.status_code, 400, (charge, r.text))
            self.assertEqual(r.json()["error"], "bad_request")
        r = self._get("/event/poke/preview", event_id="abc")
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["detail"], "Unreadable meeting identifier.")
        # Témoins : une chaîne de chiffres et une clé `odoo:N` restent lisibles.
        for charge in (
            {"event_id": str(self.rencontre.id)},
            {"key": f"odoo:{self.rencontre.id}"},
        ):
            r = self._post(
                "/event/duplicate",
                dict(charge, start="2027-01-10 14:00:00", stop="2027-01-10 15:00:00"),
            )
            self.assertEqual(r.status_code, 200, (charge, r.text))

    def test_rencontre_d_autrui_introuvable(self):
        autre = (
            self.env["calendar.event"]
            .with_context(no_mail_to_attendees=True)
            .create(
                {
                    "name": "Pas la mienne",
                    "start": self.debut,
                    "stop": self.debut + timedelta(hours=1),
                    "partner_ids": [(6, 0, self.invite.ids)],
                }
            )
        )
        r = self._post(
            "/event/duplicate",
            {
                "event_id": autre.id,
                "start": "2027-01-10 14:00:00",
                "stop": "2027-01-10 15:00:00",
            },
        )
        self.assertEqual(r.status_code, 404, r.text)

    def test_sans_jeton(self):
        r = self.url_open(
            BASE + "/event/poke",
            data="{}",
            timeout=30,
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(r.status_code, 401)
