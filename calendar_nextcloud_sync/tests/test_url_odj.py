# -*- coding: utf-8 -*-
"""Le lien vers l'ordre du jour dans la copie Nextcloud (2.30.0).

Trois choses se mesurent ici, et la troisième est celle qui compte.

1. ``build_ics`` écrit ``URL:`` (RFC 5545 §3.8.4.6) quand il y a un ordre du
   jour à montrer, et rien quand il n'y en a pas.
2. La porte est celle du **propriétaire** de l'agenda Nextcloud, pas celle du
   « tous les invités sont internes » qu'exige le ``.ics`` d'un courriel. Les
   deux surfaces sont différentes et un essai le fige, sinon la prochaine
   relecture « harmonisera » les deux et retirera le lien des rencontres avec
   client, c'est-à-dire la plupart.
3. 🔴 Le chemin de retouche et son point d'entrée. Lier un ordre du jour
   n'écrit **aucun** champ de ``calendar.event`` : sans
   ``_bf_nc_pousser_url``, la copie Nextcloud garderait pour toujours sa
   version sans lien, et les deux premiers essais passeraient au vert sur une
   fonction que rien n'appelle jamais.

Le lien vers ``bf_meeting`` est MOU des deux côtés : les essais qui en
dépendent se sautent là où le module est absent, et deux essais portent
précisément sur cette absence.
"""

from datetime import datetime
from unittest.mock import patch

from odoo import Command, fields
from odoo.tests import TransactionCase, tagged


@tagged("calendar_nextcloud_sync", "caldav_ics", "post_install", "-at_install")
class TestUrlOrdreDuJour(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(
            cls.env.context, tracking_disable=True, tz="UTC"))
        cls.backend = cls.env["calendar.caldav.backend"]
        Users = cls.env["res.users"].with_context(no_reset_password=True)
        cls.proprietaire = Users.create({
            "name": "Propriétaire de l'agenda essai",
            "login": "essai.nc.proprio@test.invalid",
            "email": "essai.nc.proprio@test.invalid",
        })
        cls.collegue = Users.create({
            "name": "Collègue essai",
            "login": "essai.nc.collegue@test.invalid",
            "email": "essai.nc.collegue@test.invalid",
        })
        cls.externe = cls.env["res.partner"].create({
            "name": "Client externe essai",
            "email": "client.essai@ailleurs.invalid",
        })
        cls.config = cls.env["nextcloud.calendar.sync.config"].create({
            "name": "Agenda du propriétaire essai",
            "nextcloud_user": "essai",
            "nextcloud_base_url": "https://nc.test.invalid",
            "caldav_path": "/remote.php/dav/calendars/essai/perso/",
            "calendar_owner_id": cls.proprietaire.id,
            "sync_direction": "both",
        })
        cls.env["ir.config_parameter"].sudo().set_param(
            "web.base.url", "https://odoo.test.invalid")

    # -- outillage ----------------------------------------------------------

    @property
    def _odj_present(self):
        return "meeting.agenda" in self.env

    def _event(self, invites=None, **vals):
        base = {
            "name": "Rencontre essai",
            "start": datetime(2026, 12, 1, 15, 0, 0),
            "stop": datetime(2026, 12, 1, 16, 0, 0),
            "user_id": self.proprietaire.id,
            "partner_ids": [Command.set(
                (invites if invites is not None
                 else self.proprietaire.partner_id + self.collegue.partner_id).ids)],
        }
        base.update(vals)
        event = self.env["calendar.event"].with_context(
            skip_nc_sync=True, no_mail_to_attendees=True).create(base)
        event.x_nc_uid = "essai-%d@test.invalid" % event.id
        # ⚠️ Un ensemble d'enregistrements TRAÎNE son contexte : rendu tel
        # quel, cet événement porterait `skip_nc_sync=True` et le point
        # d'entrée se couperait tout seul, pour une raison qui n'a rien à voir
        # avec ce qu'on mesure. La création se tait, la mesure parle.
        return event.with_context(skip_nc_sync=False)

    def _agenda(self, event, **vals):
        projet = self.env["project.project"].create(
            {"name": "Projet essai (essai NC)"})
        base = {
            "name": "Ordre du jour essai",
            "project_id": projet.id,
            "date": fields.Datetime.to_string(event.start),
            "calendar_event_id": event.id,
        }
        base.update(vals)
        return self.env["meeting.agenda"].with_context(
            skip_auto_refine=True, mail_create_nolog=True,
            tracking_disable=True, skip_nc_sync=True).create(base)

    @staticmethod
    def _lignes_url(ics):
        return [l for l in ics.splitlines() if l.startswith("URL")]

    # -- 1. la poussée complète --------------------------------------------

    def test_sans_ordre_du_jour_aucune_ligne_url(self):
        ics = self.backend.build_ics(self._event(), config=self.config)
        self.assertEqual(self._lignes_url(ics), [])

    def test_avec_ordre_du_jour_la_ligne_url_porte_le_lien(self):
        if not self._odj_present:
            self.skipTest("bf_meeting absent : rien à relier")
        event = self._event()
        agenda = self._agenda(event)
        ics = self.backend.build_ics(event, config=self.config)
        self.assertEqual(
            self._lignes_url(ics),
            ["URL:https://odoo.test.invalid/odoo/meeting.agenda/%d" % agenda.id])

    def test_le_lien_n_est_pas_echappe_comme_un_texte(self):
        """Une valeur de type URI ne s'échappe pas : `_escape_ics` casserait le lien."""
        if not self._odj_present:
            self.skipTest("bf_meeting absent : rien à relier")
        event = self._event()
        self._agenda(event)
        (ligne,) = self._lignes_url(self.backend.build_ics(event, config=self.config))
        self.assertNotIn("\\", ligne)
        self.assertIn("://", ligne)

    def test_un_lien_qui_apparait_ne_fait_pas_monter_sequence(self):
        """Un lien n'est pas un déplacement de la rencontre (RFC 5545 §3.8.7.4)."""
        if not self._odj_present:
            self.skipTest("bf_meeting absent : rien à relier")
        event = self._event()

        def sequences(ics):
            return [l for l in ics.splitlines() if l.startswith("SEQUENCE")]

        avant = sequences(self.backend.build_ics(event, config=self.config))
        self._agenda(event)
        apres_ics = self.backend.build_ics(event, config=self.config)
        self.assertEqual(sequences(apres_ics), avant)
        self.assertTrue(self._lignes_url(apres_ics))

    # -- 2. la porte : le propriétaire, pas « tous internes » ---------------

    def test_un_invite_externe_n_empeche_pas_le_lien_du_proprietaire(self):
        """🔴 L'essai qui fige la décision : la copie Nextcloud n'est pas un courriel.

        Elle atterrit dans l'agenda d'UNE personne et toute écriture d'ici
        porte `x-nc-scheduling: false`, donc Nextcloud ne la réémet à personne.
        Exiger « tous les invités internes » retirerait le lien de toutes les
        rencontres avec un client, c'est-à-dire de la plupart.
        """
        if not self._odj_present:
            self.skipTest("bf_meeting absent : rien à relier")
        event = self._event(
            invites=self.proprietaire.partner_id + self.externe)
        self._agenda(event)
        # La porte stricte, celle du .ics des courriels, se tait.
        self.assertFalse(event._bf_agenda_link())
        # Celle du propriétaire, non.
        self.assertTrue(self._lignes_url(
            self.backend.build_ics(event, config=self.config)))

    def test_sans_config_on_retombe_sur_la_porte_stricte(self):
        if not self._odj_present:
            self.skipTest("bf_meeting absent : rien à relier")
        event = self._event(
            invites=self.proprietaire.partner_id + self.externe)
        self._agenda(event)
        self.assertEqual(
            self._lignes_url(self.backend.build_ics(event)), [],
            "sans savoir pour qui, mieux vaut taire le lien")

    def test_un_proprietaire_externe_ne_recoit_pas_le_lien(self):
        if not self._odj_present:
            self.skipTest("bf_meeting absent : rien à relier")
        event = self._event()
        self._agenda(event)
        portail = self.env.ref("base.group_portal")
        externe = self.env["res.users"].with_context(
            no_reset_password=True).create({
                "name": "Propriétaire portail essai",
                "login": "essai.portail@test.invalid",
                "groups_id": [Command.set(portail.ids)],
            })
        config = self.env["nextcloud.calendar.sync.config"].create({
            "name": "Agenda d'un portail essai",
            "nextcloud_user": "essaiportail",
            "nextcloud_base_url": "https://nc.test.invalid",
            "caldav_path": "/remote.php/dav/calendars/essaiportail/perso/",
            "calendar_owner_id": externe.id,
            "sync_direction": "both",
        })
        self.assertEqual(self._lignes_url(
            self.backend.build_ics(event, config=config)), [])

    # -- 3. le lien mou ----------------------------------------------------

    def test_sans_bf_meeting_la_poussee_ne_tombe_pas(self):
        """Un modèle sans `_bf_agenda_link` : rien n'est écrit, rien ne lève."""
        self.assertFalse(
            self.backend._bf_agenda_url(self.proprietaire, self.config))

    def test_une_levee_dans_le_calcul_du_lien_est_avalee(self):
        if not self._odj_present:
            self.skipTest("bf_meeting absent : rien à relier")
        event = self._event()
        self._agenda(event)

        def boum(self, partner=None):
            raise ValueError("lien illisible")

        with patch.object(type(event), "_bf_agenda_link", boum):
            ics = self.backend.build_ics(event, config=self.config)
        self.assertEqual(self._lignes_url(ics), [],
                         "la poussée part sans URL plutôt que de tomber")
        self.assertIn("BEGIN:VEVENT", ics)

    # -- 4. la retouche ----------------------------------------------------

    def test_la_retouche_ecrit_url_quand_on_la_lui_demande(self):
        if not self._odj_present:
            self.skipTest("bf_meeting absent : rien à relier")
        event = self._event()
        agenda = self._agenda(event)
        lignes = self.backend._lignes_retouche(
            event, "", {}, 3, {"URL"}, config=self.config)
        self.assertIn(
            "URL:https://odoo.test.invalid/odoo/meeting.agenda/%d" % agenda.id,
            lignes)

    def test_la_retouche_ne_touche_pas_url_sans_y_etre_invitee(self):
        """Réécrire ce qu'on n'a pas touché ramènerait la vue d'Odoo, périmée."""
        if not self._odj_present:
            self.skipTest("bf_meeting absent : rien à relier")
        event = self._event()
        self._agenda(event)
        lignes = self.backend._lignes_retouche(
            event, "", {}, 3, {"SUMMARY"}, config=self.config)
        self.assertEqual([l for l in lignes if l.startswith("URL")], [])

    def test_un_ordre_du_jour_annule_retire_la_ligne_du_distant(self):
        """Sans le retrait, l'OdJ annulé resterait atteignable depuis Nextcloud."""
        if not self._odj_present:
            self.skipTest("bf_meeting absent : rien à relier")
        event = self._event()
        agenda = self._agenda(event)
        agenda.with_context(skip_nc_sync=True).state = "cancelled"
        lignes = self.backend._lignes_retouche(
            event, "", {}, 3, {"URL"}, config=self.config)
        self.assertEqual([l for l in lignes if l.startswith("URL")], [],
                         "plus de lien à dire")
        self.assertIn("URL", self.backend._a_retirer(lignes, {"URL"}),
                      "et l'ancienne ligne doit partir du VEVENT distant")

    def test_url_part_du_distant_meme_sans_ligne_neuve(self):
        self.assertIn("URL", self.backend._a_retirer([], {"URL"}))
        self.assertNotIn("URL", self.backend._a_retirer([], {"SUMMARY"}))

    # -- 5. le point d'entrée ----------------------------------------------

    def test_un_evenement_ne_d_odoo_se_repousse_en_entier(self):
        event = self._event()
        event.with_context(skip_nc_sync=True).write(
            {"x_nc_calendar_id": self.config.id, "x_sync_source": "odoo"})
        with patch.object(type(event), "_trigger_sync_webhook") as plein, \
                patch.object(type(event), "_bf_nc_pousser_retouches") as retouche:
            event._bf_nc_pousser_url()
        plein.assert_called_once_with("update")
        retouche.assert_not_called()

    def test_une_copie_venue_de_nextcloud_se_retouche(self):
        event = self._event()
        event.with_context(skip_nc_sync=True).write({
            "x_nc_calendar_id": self.config.id,
            "x_sync_source": "nextcloud",
            "x_caldav_href": "/remote.php/dav/calendars/essai/perso/x.ics",
        })
        # ⚠️ `_bf_nc_config_pousse` exige des identifiants : sans mot de passe
        # d'application, la retouche est écartée, et à raison. Rien n'est
        # envoyé ici, `_bf_nc_pousser_retouches` est espionné.
        self.config.sudo().nextcloud_app_password_encrypted = "essai-essai"

        with patch.object(type(event), "_trigger_sync_webhook") as plein, \
                patch.object(type(event), "_bf_nc_pousser_retouches") as retouche:
            event._bf_nc_pousser_url()
        plein.assert_not_called()
        retouche.assert_called_once()
        (retouches,) = retouche.call_args[0]
        self.assertEqual([(e, o, p) for e, o, p, _d in retouches],
                         [(event, None, {"URL"})])

    def test_sans_agenda_nextcloud_rien_ne_part(self):
        event = self._event()
        with patch.object(type(event), "_trigger_sync_webhook") as plein, \
                patch.object(type(event), "_bf_nc_pousser_retouches") as retouche:
            event._bf_nc_pousser_url()
        plein.assert_not_called()
        retouche.assert_not_called()

    def test_skip_nc_sync_coupe_le_point_d_entree(self):
        event = self._event()
        event.with_context(skip_nc_sync=True).write(
            {"x_nc_calendar_id": self.config.id, "x_sync_source": "odoo"})
        with patch.object(type(event), "_trigger_sync_webhook") as plein:
            event.with_context(skip_nc_sync=True)._bf_nc_pousser_url()
        plein.assert_not_called()
