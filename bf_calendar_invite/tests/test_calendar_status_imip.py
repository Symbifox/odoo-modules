"""Une invitation reçue ne retient son créneau qu'une fois confirmée.

Le « [Tentatif] » que `bf_email_management` mettait dans le TITRE est remplacé
par le statut de rencontre. Un
statut qui ne changerait qu'un mot ne vaudrait rien : depuis `bf_appointment`
18.0.2.32.0, `show_as == "busy"` est le SEUL critère qui retire un créneau de la
prise de rendez-vous. Sans ce couplage, les événements nés d'une invitation
restaient tous « libres », même confirmés à la main — leur créneau restait en
vente.

🔴 Le couplage est borné aux événements qui portent `x_imip_uid`, et le dernier
essai de ce fichier est celui qui compte : depuis la 7.0.0, une rencontre dont
l'étiquette arme le rappel NAÎT provisoire. La rendre « libre » lui prendrait un
créneau que l'organisateur compte bien tenir.
"""

import unittest

from odoo import Command
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestStatutInvitationRecue(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if "x_imip_uid" not in cls.env["calendar.event"]._fields:
            raise unittest.SkipTest("bf_email_management requis")
        cls.organiser = cls.env["res.users"].create({
            "name": "Organisatrice",
            "login": "bf_imip_statut_organiser",
            "email": "organisatrice@example.com",
        })
        cls.guest = cls.env["res.partner"].create({
            "name": "Invité Un", "email": "invite.un@example.com"})
        cls._n = 0

    def _event(self, imip=True, **values):
        type(self)._n += 1
        vals = {
            "name": "Point trimestriel",
            "start": "2030-09-10 14:00:00",
            "stop": "2030-09-10 15:00:00",
            "user_id": self.organiser.id,
            "partner_ids": [Command.set([self.guest.id])],
        }
        if imip:
            vals["x_imip_uid"] = "imip-essai-%s@example.test" % self._n
            vals["x_imip_organizer"] = "organisateur@ailleurs.test"
            vals["bf_event_status"] = "tentative"
            vals["show_as"] = "free"
        vals.update(values)
        return self.env["calendar.event"].with_context(
            no_mail_to_attendees=True, mail_create_nolog=True).create(vals)

    # --- le geste demandé ---------------------------------------------
    def test_confirmer_prend_le_creneau(self):
        event = self._event()
        event.write({"bf_event_status": "confirmed"})
        self.assertEqual(event.show_as, "busy",
                         "confirmer d'un clic doit aussi retirer le créneau "
                         "de la prise de rendez-vous")
        self.assertEqual(event.name, "Point trimestriel",
                         "et ne rien faire au titre")

    def test_la_repasser_provisoire_rend_le_creneau(self):
        event = self._event()
        event.write({"bf_event_status": "confirmed"})
        event.write({"bf_event_status": "tentative"})
        self.assertEqual(event.show_as, "free")

    def test_un_show_as_ecrit_dans_la_meme_ecriture_gagne(self):
        event = self._event()
        event.write({"bf_event_status": "confirmed", "show_as": "free"})
        self.assertEqual(event.show_as, "free",
                         "le couplage est un défaut, pas un verrou")

    def test_annuler_rend_toujours_le_creneau(self):
        event = self._event()
        event.write({"bf_event_status": "confirmed"})
        event.write({"bf_event_status": "cancelled"})
        self.assertEqual(event.show_as, "free",
                         "le couplage d'origine n'a pas bougé")

    # --- la borne, et c'est elle qui compte ---------------------------
    def test_une_rencontre_a_nous_garde_son_creneau(self):
        """🔴 Sans la borne, toute provisoire perdrait son créneau.

        Une rencontre dont l'étiquette arme le rappel de confirmation naît
        provisoire (18.0.7.0.0) : l'invité n'a pas encore répondu, mais l'organisateur
        tient le créneau. La rendre « libre » l'effacerait des réservations.
        """
        event = self._event(imip=False, show_as="busy",
                            bf_event_status="confirmed")
        event.write({"bf_event_status": "tentative"})
        self.assertEqual(event.show_as, "busy",
                         "une rencontre qui n'est pas née d'une invitation "
                         "reçue n'est pas touchée par ce couplage")

    def test_un_lot_mele_ne_recoit_aucune_reponse_commune(self):
        """`vals` est écrit pour le lot entier : un lot mêlé n'en a pas."""
        recue = self._event()
        notre = self._event(imip=False, show_as="busy",
                            bf_event_status="confirmed")
        (recue | notre).write({"bf_event_status": "tentative"})
        self.assertEqual(notre.show_as, "busy",
                         "la mauvaise réponse rendrait libre une rencontre "
                         "qui n'est pas une invitation")
        self.assertEqual(recue.show_as, "free",
                         "l'invitation reçue, elle, était déjà libre")

    # --- le statut VIDE ---------------------------------------------
    def test_confirmer_un_statut_vide_prend_le_creneau(self):
        """🔴 Un statut VIDE qu'on confirme prend aussi le créneau.

        La passe de reprise laisse EXPRÈS sans statut les invitations dont
        personne n'a jamais tranché — le champ refuse de prétendre le
        contraire. Avec `== "tentative"` seul, confirmer l'une d'elles
        écrivait le mot « Confirmée » et laissait le créneau « libre », donc
        en vente : exactement le défaut que ce couplage existe pour fermer.
        """
        event = self._event(bf_event_status=False)
        self.assertFalse(event.bf_event_status, "elle part sans statut")
        event.write({"bf_event_status": "confirmed"})
        self.assertEqual(event.show_as, "busy",
                         "un statut vide est un « pas encore tranché », pas "
                         "un « déjà confirmé » : le confirmer reprend le "
                         "créneau comme depuis « provisoire »")

    def test_un_lot_de_vides_et_de_provisoires_prend_le_creneau(self):
        vide = self._event(bf_event_status=False)
        provisoire = self._event()
        (vide | provisoire).write({"bf_event_status": "confirmed"})
        self.assertEqual(vide.show_as, "busy")
        self.assertEqual(provisoire.show_as, "busy")

    # --- la TROISIÈME garde d'envoi ---------------------------------
    def test_le_rappel_de_confirmation_ne_part_pas_sur_une_invitation_recue(self):
        """🔴 La troisième garde, celle qui manquait.

        `_bf_send_confirm_reminder` vise `_bf_outside_guests()`, qui ne passe
        NI par `calendar.attendee._send_mail_to_attendees` NI par
        `_bf_notice_recipients` : il rend ses propres destinataires à
        `template.send_mail`. Un invité externe ajouté à la main sur une
        invitation reçue, plus une étiquette qui arme le rappel, et la veille
        de la rencontre un courriel signé de notre nom partait aux invités de
        quelqu'un d'autre.

        ⚠️ Le TÉMOIN d'abord, et il est la moitié de l'essai : sans lui, un
        essai qui compte zéro courriel passerait aussi le jour où ce chemin
        n'envoie plus rien du tout, pour n'importe quelle autre raison.
        """
        Mail = self.env["mail.mail"].sudo()
        notre = self._event(imip=False)
        avant = Mail.search([]).ids
        notre._bf_send_confirm_reminder()
        temoin = Mail.search([("id", "not in", avant)])
        self.assertEqual(len(temoin), 1,
                         "témoin : sur une rencontre à nous, ce chemin met "
                         "bien un courriel à la file")
        self.assertIn(self.guest, temoin.recipient_ids,
                      "et il va bien à l'invité externe")
        recue = self._event()
        avant = Mail.search([]).ids
        recue._bf_send_confirm_reminder()
        self.assertFalse(Mail.search([("id", "not in", avant)]),
                         "sur une invitation reçue, rien ne part : ses "
                         "invités sont ceux de son organisateur")
        self.assertFalse(recue.bf_confirm_reminder_sent,
                         "et rien n'est marqué « relancée » : une marque "
                         "posée sans rappel serait un mensonge")
