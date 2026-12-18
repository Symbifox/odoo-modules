"""Une invitation acceptée dans un client d'agenda est une invitation reçue (7.7.0).

`bf_dav_server` consigne l'organisateur externe d'une invitation
acceptée dans Thunderbird ou au téléphone dans `x_imip_organizer`, SANS poser
`x_imip_uid`, et met le détenteur de l'agenda en `user_id`.
`calendar_nextcloud_sync` 18.0.2.33.0 fait de même pour un ORGANIZER externe
lu à l'import. Lue par le seul `x_imip_uid`, une telle rencontre passait pour
la nôtre : l'avis de changement et le rappel de confirmation écrivaient aux
invités du client.

Chaque cas a sa contre-épreuve : la même rencontre sans le champ écrit bien.
Les essais `_recue_` sont ROUGES sur la 7.6.2.
"""

import unittest
from datetime import timedelta

from odoo import fields
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestInvitationRecueParOrganisateur(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if "x_imip_organizer" not in cls.env["calendar.event"]._fields:
            raise unittest.SkipTest("bf_email_management requis (x_imip_organizer)")
        cls.etiquette_armee = cls.env["calendar.event.type"].create({
            "name": "Visite armée (essai orga)",
            "bf_confirm_reminder": True,
        })
        cls.invite = cls.env["res.partner"].create({
            "name": "Invité du client orga",
            "email": "invite.client.orga@example.org",
        })
        cls.detenteur = cls.env["res.users"].create({
            "name": "Détenteur orga",
            "login": "detenteur.orga@example.org",
            "email": "detenteur.orga@example.org",
            "groups_id": [(6, 0, [cls.env.ref("base.group_user").id])],
        })

    def _rencontre(self, organisateur_externe=None, dans_heures=23):
        debut = fields.Datetime.now() + timedelta(hours=dans_heures)
        vals = {
            "name": "Rencontre du client",
            "start": debut,
            "stop": debut + timedelta(hours=1),
            "user_id": self.detenteur.id,
            "partner_ids": [(6, 0, (self.detenteur.partner_id | self.invite).ids)],
            "categ_ids": [(6, 0, self.etiquette_armee.ids)],
        }
        if organisateur_externe:
            vals["x_imip_organizer"] = organisateur_externe
        return self.env["calendar.event"].with_context(
            no_mail_to_attendees=True, mail_create_nolog=True).create(vals)

    def _passe(self):
        avant = self.env["mail.mail"].sudo().search_count([])
        self.env["calendar.event"]._cron_bf_confirm_reminders()
        return self.env["mail.mail"].sudo().search_count([]) - avant

    def test_organisateur_seul_suffit_a_dire_recue(self):
        self.assertTrue(self._rencontre("cliente@ailleurs.example")._bf_est_une_invitation_recue())
        self.assertFalse(self._rencontre()._bf_est_une_invitation_recue())

    def test_avis_de_changement_recue_personne(self):
        self.assertFalse(self._rencontre("cliente@ailleurs.example")._bf_notice_recipients())
        self.assertIn(self.invite, self._rencontre()._bf_notice_recipients(),
                      "contre-épreuve : notre rencontre prévient son invité")

    def test_rappel_de_confirmation_recue_ne_part_pas(self):
        self._rencontre("cliente@ailleurs.example")
        self.assertEqual(self._passe(), 0)

    def test_rappel_de_confirmation_contre_epreuve(self):
        self._rencontre()
        self.assertEqual(self._passe(), 1)
