"""La garde d'envoi reconnaît aussi une invitation acceptée dans un client d'agenda (11.83.0).

`bf_dav_server` consigne l'organisateur externe d'une invitation
acceptée dans Thunderbird ou au téléphone dans `x_imip_organizer`, SANS
`x_imip_uid`. La garde de `calendar.attendee._send_mail_to_attendees` ne
lisait que `x_imip_uid` : le bouton « Envoyer un courriel aux participants »
et le rappel par courriel atteignaient les invités du client.

Mesuré par le bouton, comme l'essai de référence de la garde : c'est lui qui
écrit à TOUS les participants (un déplacement est déjà tu par
bf_calendar_invite et ne prouverait rien). ROUGE sur la 11.82.0.
"""

from odoo.tests import TransactionCase, tagged

CLIENT = "invite.du.client.essai@ailleurs.test"
PROPRIO = "proprietaire.essai@example.com"


@tagged("post_install", "-at_install")
class TestInvitationRecueDav(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.owner = cls.env["res.users"].create({
            "name": "Propriétaire essai", "login": PROPRIO, "email": PROPRIO,
        })
        cls.collegue = cls.env["res.users"].create({
            "name": "Collègue essai",
            "login": "collegue.essai@example.com",
            "email": "collegue.essai@example.com",
            "groups_id": [(6, 0, [cls.env.ref("base.group_user").id,
                                  cls.env.ref("base.group_system").id])],
        })
        cls.client = cls.env["res.partner"].create({"name": "Invité du client", "email": CLIENT})

    def _notifies(self, organisateur_externe):
        vals = {
            "name": "Rencontre du client",
            "start": "2030-09-20 14:00:00",
            "stop": "2030-09-20 15:00:00",
            "user_id": self.owner.id,
            "partner_ids": [(6, 0, [self.owner.partner_id.id, self.client.id])],
        }
        if organisateur_externe:
            vals["x_imip_organizer"] = organisateur_externe
        cree = self.env["calendar.event"].with_context(
            no_mail_to_attendees=True, mail_create_nolog=True).create(vals)
        # Relu SANS le contexte de création, qui voyage avec le recordset.
        event = self.env["calendar.event"].browse(cree.id)
        Message = self.env["mail.message"].sudo()
        avant = Message.search([]).ids
        event.with_user(self.collegue).action_sendmail()
        return Message.search([("id", "not in", avant)]).mapped("partner_ids.email")

    def test_invitation_acceptee_dans_un_client_d_agenda(self):
        notifies = self._notifies("organisatrice@ailleurs.test")
        self.assertNotIn(CLIENT, notifies,
                         "les invités d'une invitation reçue sont ceux de quelqu'un d'autre")
        self.assertIn(PROPRIO, notifies, "le propriétaire reste joignable")

    def test_contre_epreuve_notre_rencontre(self):
        self.assertIn(CLIENT, self._notifies(None))


@tagged("post_install", "-at_install")
class TestSerieRecueDav(TransactionCase):
    """`x_imip_organizer` est `copy=False` et le
    cœur crée les occurrences d'une série par `copy_data()`. Une série acceptée
    dans un client d'agenda ne portait le marqueur que sur sa PREMIÈRE
    occurrence : les suivantes passaient pour les nôtres. ROUGE sur 11.82.0."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.owner = cls.env["res.users"].create({
            "name": "Propriétaire série essai", "login": "serie." + PROPRIO, "email": "serie." + PROPRIO,
        })
        cls.client = cls.env["res.partner"].create({"name": "Invité série", "email": "serie." + CLIENT})

    def _serie(self, **extra):
        vals = {
            "name": "Hebdo du client",
            "start": "2030-09-02 14:00:00",
            "stop": "2030-09-02 15:00:00",
            "user_id": self.owner.id,
            "partner_ids": [(6, 0, [self.owner.partner_id.id, self.client.id])],
            "recurrency": True,
            "rrule_type": "weekly",
            "interval": 1,
            "count": 4,
            "mon": True,
            "x_imip_organizer": "organisatrice@ailleurs.test",
        }
        vals.update(extra)
        base = self.env["calendar.event"].with_context(
            no_mail_to_attendees=True, mail_create_nolog=True).create(vals)
        return base.recurrence_id

    def test_chaque_occurrence_porte_le_marqueur(self):
        recurrence = self._serie()
        occurrences = recurrence.calendar_event_ids
        self.assertEqual(len(occurrences), 4)
        self.assertEqual(set(occurrences.mapped("x_imip_organizer")), {"organisatrice@ailleurs.test"})

    def test_la_scission_de_la_serie_garde_le_marqueur(self):
        """« Celle-ci et les suivantes » : le cœur scinde la série et en crée
        une neuve, dont les occurrences naissent par `copy_data()` aussi."""
        recurrence = self._serie()
        troisieme = recurrence.calendar_event_ids.sorted("start")[2]
        troisieme.with_context(no_mail_to_attendees=True).write({
            "recurrence_update": "future_events",
            "start": "2030-09-16 16:00:00", "stop": "2030-09-16 17:00:00",
        })
        toutes = self.env["calendar.event"].search([("name", "=", "Hebdo du client"),
                                                    ("user_id", "=", self.owner.id)])
        self.assertGreaterEqual(len(toutes), 4)
        self.assertEqual(set(toutes.mapped("x_imip_organizer")), {"organisatrice@ailleurs.test"})

    def test_contre_epreuve_une_serie_a_nous_reste_sans_marqueur(self):
        recurrence = self._serie(x_imip_organizer=False)
        self.assertFalse(any(recurrence.calendar_event_ids.mapped("x_imip_organizer")))

    def test_une_duplication_a_la_main_ne_porte_pas_le_marqueur(self):
        """Dupliquer la rencontre d'un client pour en faire la nôtre : la copie
        n'est pas une invitation reçue (le champ reste `copy=False`)."""
        simple = self.env["calendar.event"].with_context(no_mail_to_attendees=True).create({
            "name": "Simple du client", "start": "2030-09-20 14:00:00", "stop": "2030-09-20 15:00:00",
            "user_id": self.owner.id, "x_imip_organizer": "organisatrice@ailleurs.test",
        })
        self.assertFalse(simple.with_context(no_mail_to_attendees=True).copy().x_imip_organizer)
