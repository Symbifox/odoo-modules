# -*- coding: utf-8 -*-
"""Le fichier d'agenda d'un invité, et la description de l'événement (18.0.3.3.1).

Un invité additionnel recevait le .ics du DEMANDEUR : les liens à jeton « Voir
mon rendez-vous », « Modifier l'horaire » et « Annuler », et ses réponses au
formulaire. Le lien « Déplacer ce rendez-vous » partait aussi dans la
description de l'événement d'agenda, que tous les participants reçoivent. Un
invité pouvait donc déplacer ou annuler le rendez-vous d'un autre.
"""
import base64
import datetime

import pytz

from odoo import Command, fields
from odoo.tests import TransactionCase, tagged


@tagged("bf_appointment", "bf_appointment_guests")
class TestIcsInvites(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True, tz="UTC"))
        att = [Command.create({"name": "j%s" % d, "dayofweek": str(d),
                               "hour_from": 0.0, "hour_to": 24.0,
                               "day_period": "morning"}) for d in range(7)]
        cls.calendar = cls.env["resource.calendar"].create({
            "name": "24/7 ics invites", "attendance_ids": att, "tz": "UTC"})
        res = cls.env["resource.resource"].create({
            "name": "ics invites mat", "calendar_id": cls.calendar.id,
            "resource_type": "material", "tz": "UTC"})
        combo = cls.env["resource.booking.combination"].create({
            "resource_ids": [Command.set([res.id])]})
        cls.booking_type = cls.env["resource.booking.type"].create({
            "name": "Type ics invités", "duration": 1.0, "slot_duration": 1.0,
            "modifications_deadline": 0.0, "combination_assignment": "sorted",
            "resource_calendar_id": cls.calendar.id, "is_public": True,
            "allow_guests": True, "max_guests": 3,
            "combination_rel_ids": [
                Command.create({"sequence": 0, "combination_id": combo.id})]})
        cls.demandeur = cls.env["res.partner"].create({
            "name": "Demandeur ics", "email": "demandeur-ics@test.invalid"})
        cls.champ = cls.env["appointment.intake.field"].create({
            "type_id": cls.booking_type.id, "name": "Sujet confidentiel"})

    def _booking(self):
        d = fields.Datetime.context_timestamp(
            self.booking_type, fields.Datetime.now()) + datetime.timedelta(days=2)
        f = d + datetime.timedelta(days=10)
        quand = self.booking_type._bf_candidate_slots(d, f, limit=1)[0]
        b = self.booking_type._bf_create_booking(
            quand.astimezone(pytz.utc).replace(tzinfo=None),
            partners=self.demandeur)
        b._portal_ensure_token()
        self.env["appointment.intake.answer"].create({
            "booking_id": b.id, "field_id": self.champ.id,
            "value": "Litige avec un fournisseur"})
        return b

    @staticmethod
    def _deplie(ics):
        return ics.decode().replace("\r\n ", "").replace("\r\n\t", "")

    def test_booker_ics_keeps_its_links(self):
        """Le demandeur garde ses liens et ses réponses : rien ne change pour lui."""
        b = self._booking()
        ics = self._deplie(b._generate_ics_data())
        self.assertIn(b.access_token, ics)
        self.assertIn("Litige avec un fournisseur", ics)

    def test_guest_ics_has_no_booker_token(self):
        """🔴 Le .ics d'un invité ne donne la main sur rien."""
        b = self._booking()
        ics = self._deplie(b._generate_ics_data(audience="guest"))
        self.assertIn("BEGIN:VEVENT", ics)
        self.assertNotIn(b.access_token, ics, "le jeton du demandeur part chez l'invité")
        self.assertNotIn("/appointment/b/", ics)

    def test_guest_ics_hides_intake_answers(self):
        b = self._booking()
        ics = self._deplie(b._generate_ics_data(audience="guest"))
        self.assertNotIn("Litige avec un fournisseur", ics,
                         "les réponses du demandeur partent chez l'invité")

    def test_guest_ics_shares_answers_when_the_type_says_so(self):
        self.booking_type.guests_see_intake = True
        b = self._booking()
        ics = self._deplie(b._generate_ics_data(audience="guest"))
        self.assertIn("Litige avec un fournisseur", ics)
        self.assertNotIn(b.access_token, ics, "partager les réponses ne partage pas le jeton")

    def test_guest_invitation_mail_carries_the_guest_ics(self):
        """Le chemin réel : la confirmation de l'invité, et sa pièce .ics."""
        b = self._booking()
        avant = self.env["mail.mail"].search([], order="id desc", limit=1).id or 0
        g = self.env["resource.booking.guest"].create({
            "booking_id": b.id, "email": "invite-ics@x.invalid"})
        g._bf_confirm()
        mails = self.env["mail.mail"].search(
            [("id", ">", avant), ("model", "=", "resource.booking.guest"),
             ("res_id", "=", g.id)])
        self.assertTrue(mails, "aucune invitation pour l'invité")
        pieces = mails.attachment_ids.filtered(lambda a: a.mimetype == "text/calendar")
        self.assertTrue(pieces, "l'invitation n'a plus de .ics")
        for piece in pieces:
            contenu = self._deplie(base64.b64decode(piece.datas))
            self.assertNotIn(b.access_token, contenu)
            self.assertNotIn("Litige avec un fournisseur", contenu)

    def test_reschedule_link_stays_out_of_the_meeting_description(self):
        """🔴 La description de l'événement part à TOUS les participants."""
        b = self._booking()
        liens = b.bf_extra_links()
        deplacer = [lien for lien in liens if lien.get("booker_only")]
        self.assertTrue(deplacer, "le lien de déplacement devrait être offert ici")
        self.env["resource.booking.guest"].create({
            "booking_id": b.id, "email": "autre-ics@x.invalid"})._bf_confirm()
        description = str(b._bf_meeting_description() or "")
        for lien in deplacer:
            self.assertNotIn(lien["url"], description)
        self.assertNotIn(b.access_token, description)
        # Ce que l'événement PORTE, pas seulement ce que la méthode rend.
        b._bf_sync_meeting_description()
        self.assertTrue(b.meeting_id)
        self.assertNotIn(b.access_token, str(b.meeting_id.description or ""))

    def test_reschedule_link_still_offered_to_the_booker(self):
        """Le demandeur le voit toujours dans SON .ics (et ses courriels)."""
        b = self._booking()
        deplacer = [lien for lien in b.bf_extra_links() if lien.get("booker_only")]
        self.assertTrue(deplacer)
        ics = self._deplie(b._generate_ics_data())
        self.assertIn(deplacer[0]["url"], ics)

    def test_neutral_satellite_link_still_reaches_everyone(self):
        """Un lien qui regarde tous les participants (l'ordre du jour) passe
        toujours ; un lien à jeton sans la clé ``booker_only`` ne passe pas."""
        from unittest.mock import patch

        b = self._booking()
        self.env["resource.booking.guest"].create({
            "booking_id": b.id, "email": "neutre-ics@x.invalid"})._bf_confirm()
        neutre = {"label": "Ordre du jour", "url": "https://exemple.invalid/odj/abc"}
        oublie = {"label": "Sans la clé",
                  "url": "https://exemple.invalid/appointment/b/%d/%s/x" % (b.id, b.access_token)}
        classe = type(b)
        with patch.object(classe, "bf_extra_links", lambda self: [dict(neutre), dict(oublie)]):
            ics = self._deplie(b._generate_ics_data(audience="guest"))
            description = str(b._bf_meeting_description() or "")
            ics_demandeur = self._deplie(b._generate_ics_data())
        self.assertIn(neutre["url"], ics)
        self.assertIn(neutre["url"], description)
        self.assertNotIn(b.access_token, ics)
        self.assertNotIn(b.access_token, description)
        self.assertIn(oublie["url"], ics_demandeur, "le demandeur garde ses liens")

    def test_le_repli_du_demandeur_ecarte_les_invites(self):
        """Le demandeur est stocké. S'il est retiré des participants,
        le repli prend un autre participant, jamais un invité qui trie avant."""
        b = self._booking()
        aaron = self.env["res.partner"].create({
            "name": "Aaron Avant essai", "email": "aaron-essai@x.invalid"})
        g = self.env["resource.booking.guest"].create({
            "booking_id": b.id, "email": "aaron-essai@x.invalid"})
        g._bf_confirm()
        collegue = self.env["res.partner"].create({
            # « Bb » trie AVANT « Demandeur ics » : l'ancien calcul par nom
            # (même sans les invités) en faisait le demandeur.
            "name": "Bb Collègue essai", "email": "collegue-essai@x.invalid"})
        b.partner_ids = [Command.link(collegue.id)]
        b.invalidate_recordset(["partner_ids", "partner_id", "guest_ids"])
        self.assertEqual(b.partner_id, self.demandeur)
        b.partner_ids = [Command.unlink(self.demandeur.id)]
        b.invalidate_recordset(["partner_ids", "partner_id", "guest_ids"])
        self.assertEqual(b.partner_ids[:1], aaron, "l'essai doit mettre l'invité en tête")
        self.assertEqual(b.partner_id, collegue)

    def test_a_guest_sorting_first_never_becomes_the_booker(self):
        """🔴 `partner_ids[:1]` suit l'ordre alphabétique : un invité « Aaron »
        devenait le demandeur et recevait ses courriels à jeton."""
        b = self._booking()
        aaron = self.env["res.partner"].create({
            "name": "Aaron Avant", "email": "aaron-ics@x.invalid"})
        g = self.env["resource.booking.guest"].create({
            "booking_id": b.id, "email": "aaron-ics@x.invalid"})
        g._bf_confirm()
        self.assertEqual(g.partner_id, aaron)
        b.invalidate_recordset(["partner_ids", "partner_id", "guest_ids"])
        self.assertEqual(b.partner_ids[:1], aaron, "l'essai doit mettre l'invité en tête")
        self.assertEqual(b.partner_id, self.demandeur)
        # La surface qui compte : un courriel « au demandeur » part chez lui.
        gabarit = self.env.ref("bf_appointment.mail_template_appointment_confirmation",
                               raise_if_not_found=False)
        self.assertTrue(gabarit, "gabarit de confirmation introuvable")
        avant = self.env["mail.mail"].search([], order="id desc", limit=1).id or 0
        from unittest.mock import patch

        # `mail.send()` l'enverrait puis l'effacerait (auto_delete) : on le
        # garde pour lire à qui il est adressé.
        with patch.object(type(self.env["mail.mail"]), "send", lambda self, *a, **k: True):
            b._send_appointment_email(gabarit, recipient="booker")
        mails = self.env["mail.mail"].search(
            [("id", ">", avant), ("model", "=", "resource.booking"), ("res_id", "=", b.id)])
        self.assertTrue(mails)
        destinataires = " ".join(
            (m.email_to or "") + " " + " ".join(m.recipient_ids.mapped("email")) for m in mails)
        self.assertIn("demandeur-ics@test.invalid", destinataires)
        self.assertNotIn("aaron-ics@x.invalid", destinataires)
        self.assertEqual(b._bf_consent_subject(), self.demandeur)
