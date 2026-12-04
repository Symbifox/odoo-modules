"""Un seul UID par réservation, une annulation qui retire, un invité servi dans
sa langue.

Ce qu'une QA a lu dans de vrais courriels, sur une copie de données réelles :

1. le déplacement partait avec l'avis de `bf_calendar_invite`, sous l'UID de
   l'événement d'agenda et non celui de la réservation : l'ancienne entrée
   restait à l'ancienne heure, une deuxième s'ajoutait ;
2. les deux courriels d'annulation ne portaient aucun `.ics` : la rencontre
   restait dans les deux agendas ;
3. l'invité d'une réservation faite en anglais recevait son invitation en
   français, saluée par la partie locale de son adresse, et sans `.ics`.

Les courriels sont lus là où ils partent (`ir.mail_server.build_email`) : les
gabarits de la personne qui réserve sont `auto_delete`, la ligne `mail.mail`
n'existe plus une fois remise.
"""

import base64
import re
from datetime import timedelta
from unittest.mock import patch

import vobject

from odoo import Command, fields
from odoo.tests.common import HttpCase, TransactionCase, new_test_user, tagged


def _vevent(contenu):
    """(METHOD, UID, SEQUENCE, STATUS, adresses ATTENDEE) d'un `.ics`."""
    if isinstance(contenu, bytes):
        contenu = contenu.decode("utf-8")
    calendrier = vobject.readOne(contenu)
    vevent = calendrier.vevent
    adresses = [
        a.value.lower().replace("mailto:", "")
        for a in vevent.contents.get("attendee", [])
    ]
    return {
        "method": calendrier.method.value if hasattr(calendrier, "method") else None,
        "uid": vevent.uid.value,
        "sequence": int(vevent.sequence.value) if hasattr(vevent, "sequence") else 0,
        "status": vevent.status.value if hasattr(vevent, "status") else None,
        "attendees": adresses,
    }


class _Montage:
    """Un type ouvert 24 h sur 24, une ressource matérielle, une organisatrice."""

    @classmethod
    def _monter(cls, suffixe):
        attendances = [
            Command.create({
                "name": f"J{d}", "dayofweek": str(d),
                "hour_from": 0.0, "hour_to": 24.0, "day_period": "morning",
            })
            for d in range(7)
        ]
        cls.calendar = cls.env["resource.calendar"].create({
            "name": f"24/7 {suffixe}", "attendance_ids": attendances, "tz": "UTC",
        })
        cls.resource = cls.env["resource.resource"].create({
            "name": f"Salle {suffixe}", "calendar_id": cls.calendar.id,
            "resource_type": "material", "tz": "UTC",
        })
        cls.combination = cls.env["resource.booking.combination"].create({
            "resource_ids": [Command.set([cls.resource.id])],
        })
        cls.booking_type = cls.env["resource.booking.type"].create({
            "name": f"Type {suffixe}", "duration": 1.0, "slot_duration": 1.0,
            "modifications_deadline": 0.0, "combination_assignment": "sorted",
            "resource_calendar_id": cls.calendar.id,
            "combination_rel_ids": [
                Command.create({"sequence": 0, "combination_id": cls.combination.id}),
            ],
        })
        cls.organisatrice = new_test_user(
            cls.env, login=f"organisatrice-{suffixe}",
            email=f"organisatrice-{suffixe}@essai.invalid",
            groups="base.group_user",
        )
        cls.cliente = cls.env["res.partner"].create({
            "name": f"Cliente {suffixe}", "email": f"cliente-{suffixe}@essai.invalid",
            "lang": "fr_CA",
        })

    def _reservation(self, partenaire=None, dans=3):
        start = (fields.Datetime.now() + timedelta(days=dans)).replace(
            minute=0, second=0, microsecond=0)
        return self.env["resource.booking"].create({
            "type_id": self.booking_type.id,
            "partner_ids": [Command.set([(partenaire or self.cliente).id])],
            "combination_id": self.combination.id,
            "combination_auto_assign": False,
            "user_id": self.organisatrice.id,
            "start": start, "duration": 1.0,
        })

    def _espion(self):
        """Ce qui part, au niveau de `build_email` : adresse, objet, pièces, MIME."""
        envois = []
        Serveur = type(self.env["ir.mail_server"])
        origine = Serveur.build_email

        def build_email(serveur, *args, **kwargs):
            message = origine(serveur, *args, **kwargs)
            envois.append({
                "to": " ".join(kwargs.get("email_to") or []),
                "subject": kwargs.get("subject") or "",
                "attachments": kwargs.get("attachments") or [],
                "message": message,
            })
            return message

        return envois, patch.object(Serveur, "build_email", build_email)

    @staticmethod
    def _ics_de(envoi):
        pieces = [p for p in envoi["attachments"] if p[0].endswith(".ics")]
        return pieces

    def _vider_la_file(self, avant):
        self.env["mail.mail"].sudo().search([
            ("id", ">", avant), ("state", "=", "outgoing"),
        ]).send()

    def _dernier_courriel(self):
        return self.env["mail.mail"].sudo().search([], order="id desc", limit=1).id or 0


@tagged("post_install", "-at_install")
class TestIcsReservation(_Montage, TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._monter("essai")
        cls.confirmation = cls.env.ref(
            "bf_appointment.mail_template_appointment_confirmation")

    def _sans_bf_calendar_invite(self):
        # Le lien mou n'est lu qu'à partir de bf_calendar_invite 18.0.7.5.0 : avant,
        # ses avis de changement gardent l'UID de l'événement, et ces essais n'ont rien à mesurer.
        if not hasattr(self.env["calendar.event"], "_bf_ics_identite_imposee_lue"):
            self.skipTest("bf_calendar_invite absent, ou antérieur à 18.0.7.5.0")

    def _confirmer(self, reservation, envois):
        reservation._send_appointment_email(self.confirmation, recipient="booker")
        pieces = self._ics_de(envois[-1])
        self.assertEqual(len(pieces), 1, "la confirmation porte son .ics")
        return _vevent(pieces[0][1])

    # -- 1. Un UID du début à la fin -----------------------------------------

    def test_un_seul_uid_de_la_confirmation_a_l_annulation(self):
        """Confirmation, changement, annulation : même UID, SEQUENCE qui monte."""
        self._sans_bf_calendar_invite()
        resa = self._reservation()
        uid = resa._bf_ics_uid()
        self.assertTrue(uid.startswith(f"bf-appointment-{resa.id}@"))
        envois, espion = self._espion()
        with espion:
            confirmation = self._confirmer(resa, envois)
            self.assertEqual(confirmation["uid"], uid)
            self.assertEqual(confirmation["method"], "REQUEST")

            # Le déplacement : l'avis de changement de bf_calendar_invite.
            evenement = resa.meeting_id
            avant = self._dernier_courriel()
            resa.write({"start": resa.start + timedelta(hours=2)})
            evenement.invalidate_recordset()
            self.assertTrue(evenement._bf_change_notice_due())
            deja = len(envois)
            evenement.sudo()._bf_send_change_notice()
            self._vider_la_file(avant)
            avis = [e for e in envois[deja:] if "cliente-essai" in e["to"]]
            self.assertEqual(len(avis), 1, "l'avis de changement part à la cliente")
            pieces = self._ics_de(avis[0])
            self.assertEqual(len(pieces), 1)
            changement = _vevent(pieces[0][1])
            self.assertEqual(changement["uid"], uid,
                             "l'avis de changement porte l'UID de la réservation")
            self.assertEqual(changement["method"], "REQUEST")
            self.assertGreater(changement["sequence"], confirmation["sequence"])

            # Un rappel après le déplacement ne recule pas.
            rappel = self._confirmer(resa, envois)
            self.assertEqual(rappel["uid"], uid)
            self.assertGreaterEqual(rappel["sequence"], changement["sequence"])

            # L'annulation, depuis l'assistant interne, aux deux.
            deja = len(envois)
            self.env["bf.appointment.cancel"].create({
                "booking_ids": [Command.set([resa.id])],
                "notify": True, "notify_organizer": True,
            }).action_apply()
        annulations = envois[deja:]
        self.assertEqual(resa.state, "canceled")
        for qui in ("cliente-essai", "organisatrice-essai"):
            courriels = [e for e in annulations if qui in e["to"]]
            self.assertEqual(len(courriels), 1, f"un avis d'annulation à {qui}")
            pieces = self._ics_de(courriels[0])
            self.assertEqual(len(pieces), 1, f"l'avis à {qui} porte un .ics")
            annulation = _vevent(pieces[0][1])
            self.assertEqual(annulation["method"], "CANCEL")
            self.assertEqual(annulation["status"], "CANCELLED")
            self.assertEqual(annulation["uid"], uid)
            self.assertGreater(annulation["sequence"], rappel["sequence"])
            parties = [p for p in courriels[0]["message"].walk()
                       if p.get_content_type() == "text/calendar"]
            self.assertTrue(parties)
            self.assertEqual(parties[0].get_param("method"), "CANCEL")

    def test_annuler_depuis_l_agenda_porte_l_uid_de_la_reservation(self):
        """L'avis d'annulation de `bf_calendar_invite` (bouton « Annuler » de
        l'événement) retire la même entrée que la confirmation a posée."""
        self._sans_bf_calendar_invite()
        resa = self._reservation()
        envois, espion = self._espion()
        with espion:
            confirmation = self._confirmer(resa, envois)
            avant = self._dernier_courriel()
            deja = len(envois)
            resa.meeting_id._bf_cancel(notify=True)
            self._vider_la_file(avant)
        self.assertEqual(resa.state, "canceled")
        avis = [e for e in envois[deja:] if "cliente-essai" in e["to"]]
        self.assertEqual(len(avis), 1)
        ics = _vevent(self._ics_de(avis[0])[0][1])
        self.assertEqual(ics["uid"], resa._bf_ics_uid())
        self.assertEqual(ics["method"], "CANCEL")
        self.assertGreater(ics["sequence"], confirmation["sequence"])

    def test_le_nom_de_la_piece_d_annulation_suit_la_langue(self):
        """`rendez-vous.ics` en français, comme les autres pièces."""
        resa = self._reservation()
        envois, espion = self._espion()
        with espion:
            resa.with_context(no_mail_to_attendees=True).action_cancel()
            resa._bf_send_cancellation_notices(to_booker=True, to_organizer=False)
        pieces = self._ics_de(envois[-1])
        self.assertEqual([p[0] for p in pieces], ["rendez-vous.ics"])
        self.assertEqual(_vevent(pieces[0][1])["method"], "CANCEL")

    def test_un_deplacement_monte_le_plancher_de_la_reservation(self):
        """Le plancher monte au déplacement : il tient la révision là où aucun
        événement ne la compte (locataire sans `bf_calendar_invite`)."""
        resa = self._reservation()
        avant = resa._bf_ics_sequence()
        resa.write({"start": resa.start + timedelta(hours=1)})
        self.assertGreater(resa.bf_ics_sequence, avant)
        plancher = resa.bf_ics_sequence
        resa.write({"start": resa.start, "duration": resa.duration})
        self.assertEqual(resa.bf_ics_sequence, plancher, "rien n'a bougé")

    def test_un_evenement_sans_reservation_garde_son_uid(self):
        """L'avis de changement d'une rencontre ordinaire ne change pas."""
        self._sans_bf_calendar_invite()
        invitee = self.env["res.partner"].create({
            "name": "Invitée ordinaire", "email": "ordinaire-essai@essai.invalid"})
        debut = fields.Datetime.now().replace(microsecond=0) + timedelta(days=5)
        evenement = self.env["calendar.event"].with_context(
            no_mail_to_attendees=True,
        ).create({
            "name": "Rencontre sans réservation",
            "start": debut, "stop": debut + timedelta(hours=1),
            "user_id": self.organisatrice.id,
            "partner_ids": [
                Command.set([invitee.id, self.organisatrice.partner_id.id]),
            ],
        })
        self.assertIsNone(evenement._bf_ics_identite_imposee())
        envois, espion = self._espion()
        with espion:
            avant = self._dernier_courriel()
            evenement.write({"start": debut + timedelta(hours=2),
                             "stop": debut + timedelta(hours=3)})
            evenement._bf_send_change_notice()
            self._vider_la_file(avant)
        avis = [e for e in envois if "ordinaire-essai" in e["to"]]
        self.assertEqual(len(avis), 1)
        ics = _vevent(self._ics_de(avis[0])[0][1])
        self.assertEqual(ics["uid"], evenement._bf_ics_uid_get())
        self.assertFalse(ics["uid"].startswith("bf-appointment-"))
        self.assertEqual(ics["sequence"], evenement.bf_ics_sequence)


@tagged("post_install", "-at_install")
class TestIcsInvite(_Montage, TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._monter("essai-i")
        cls.env["res.lang"]._activate_lang("en_CA")
        cls.env["res.lang"]._activate_lang("fr_CA")
        cls.env["ir.module.module"]._load_module_terms(["bf_appointment"], ["en_CA"])
        cls.anglophone = cls.env["res.partner"].create({
            "name": "English Booker", "email": "booker-essai@essai.invalid",
            "lang": "en_CA",
        })

    def _inviter(self, reservation, adresse):
        invite = self.env["resource.booking.guest"].create({
            "booking_id": reservation.id, "email": adresse,
        })
        invite._bf_confirm()
        return invite

    def _courriel(self, invite, objet):
        """Le dernier courriel parti à cet invité dont l'objet contient `objet`."""
        return self.env["mail.mail"].sudo().search([
            ("model", "=", "resource.booking.guest"), ("res_id", "=", invite.id),
        ], order="id desc").filtered(lambda m: objet in (m.subject or ""))[:1]

    def test_l_invite_d_une_reservation_anglaise_est_servi_en_anglais(self):
        resa = self._reservation(self.anglophone)
        invite = self._inviter(resa, "jdupont-essai@essai.invalid")
        self.assertEqual(invite.partner_id.lang, "en_CA",
                         "le contact créé prend la langue de la personne qui réserve")
        courriel = self._courriel(invite, "Invitation")
        self.assertTrue(courriel, "l'invitation est partie")
        self.assertTrue(courriel.subject.startswith("Invitation:"), courriel.subject)
        corps = courriel.body_html
        self.assertIn("Hello,", corps)
        self.assertNotIn("Bonjour", corps)
        sans_adresses = re.sub(r"mailto:[^\"']+|[\w.-]+@[\w.-]+", "", corps)
        self.assertNotIn("jdupont", sans_adresses,
                         "la partie locale de l'adresse n'est pas un nom")
        pieces = courriel.attachment_ids.filtered(lambda a: a.name.endswith(".ics"))
        self.assertEqual(pieces.mapped("name"), ["appointment.ics"])
        ics = _vevent(base64.b64decode(pieces.datas))
        self.assertEqual(ics["method"], "REQUEST")
        self.assertEqual(ics["uid"], resa._bf_ics_uid())
        self.assertIn("jdupont-essai@essai.invalid", ics["attendees"])

    def test_un_contact_existant_garde_sa_langue_et_son_nom(self):
        connue = self.env["res.partner"].create({
            "name": "Jeanne Exemple", "email": "jeanne-essai@essai.invalid",
            "lang": "fr_CA",
        })
        resa = self._reservation(self.anglophone)
        invite = self._inviter(resa, "jeanne-essai@essai.invalid")
        self.assertEqual(invite.partner_id, connue)
        self.assertEqual(connue.lang, "fr_CA")
        courriel = self._courriel(invite, "Invitation")
        self.assertIn("Bonjour Jeanne Exemple,", courriel.body_html)
        pieces = courriel.attachment_ids.filtered(lambda a: a.name.endswith(".ics"))
        self.assertEqual(pieces.mapped("name"), ["rendez-vous.ics"])

    def test_les_invites_confirmes_recoivent_l_annulation(self):
        resa = self._reservation(self.anglophone)
        invite = self._inviter(resa, "guest-essai@essai.invalid")
        invitation = self._courriel(invite, "Invitation")
        avant = _vevent(base64.b64decode(invitation.attachment_ids.filtered(
            lambda a: a.name.endswith(".ics")).datas))
        self.env["bf.appointment.cancel"].create({
            "booking_ids": [Command.set([resa.id])], "notify": True,
        }).action_apply()
        courriel = self._courriel(invite, "Cancel")
        self.assertTrue(courriel, "l'invité confirmé est prévenu, dans sa langue")
        self.assertIn("Hello,", courriel.body_html)
        pieces = courriel.attachment_ids.filtered(lambda a: a.name.endswith(".ics"))
        self.assertEqual(pieces.mapped("name"), ["appointment.ics"])
        ics = _vevent(base64.b64decode(pieces.datas))
        self.assertEqual(ics["method"], "CANCEL")
        self.assertEqual(ics["status"], "CANCELLED")
        self.assertEqual(ics["uid"], resa._bf_ics_uid())
        self.assertGreater(ics["sequence"], avant["sequence"])

    def test_un_invite_en_attente_ne_recoit_pas_l_annulation(self):
        resa = self._reservation(self.anglophone)
        en_attente = self.env["resource.booking.guest"].create({
            "booking_id": resa.id, "email": "attente-essai@essai.invalid",
        })
        self.env["bf.appointment.cancel"].create({
            "booking_ids": [Command.set([resa.id])], "notify": True,
        }).action_apply()
        self.assertFalse(self.env["mail.mail"].sudo().search([
            ("model", "=", "resource.booking.guest"), ("res_id", "=", en_attente.id),
        ]))


@tagged("post_install", "-at_install")
class TestAnnulationPubliqueIcs(_Montage, HttpCase):
    """Le vrai chemin de la personne : la page de gestion, puis POST `/cancel`."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._monter("essai-p")

    def test_le_post_cancel_porte_le_cancel_aux_deux(self):
        if not self.env["ir.module.module"].sudo().search_count(
                [("name", "=", "website"), ("state", "=", "installed")]):
            self.skipTest("module `website` absent : routes non servies")
        resa = self._reservation()
        resa._portal_ensure_token()
        uid = resa._bf_ics_uid()
        self.env.cr.flush()
        base = f"/appointment/b/{resa.id}/{resa.access_token}"
        page = self.url_open(base + "/cancel")
        self.assertEqual(page.status_code, 200)
        jeton = re.search(r'name="csrf_token"[^>]*value="([^"]+)"', page.text)
        self.assertTrue(jeton, "la page d'annulation porte son jeton CSRF")
        envois, espion = self._espion()
        with espion:
            reponse = self.url_open(base + "/cancel", data={
                "csrf_token": jeton.group(1),
            })
        self.assertEqual(reponse.status_code, 200)
        resa.invalidate_recordset()
        self.assertEqual(resa.state, "canceled")
        for qui in ("cliente-essai-p", "organisatrice-essai-p"):
            courriels = [e for e in envois if qui in e["to"]]
            self.assertEqual(len(courriels), 1, f"un avis d'annulation à {qui}")
            pieces = self._ics_de(courriels[0])
            self.assertEqual(len(pieces), 1, f"l'avis à {qui} porte un .ics")
            ics = _vevent(pieces[0][1])
            self.assertEqual((ics["method"], ics["uid"]), ("CANCEL", uid))
