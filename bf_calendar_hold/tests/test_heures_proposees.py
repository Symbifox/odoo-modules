# -*- coding: utf-8 -*-
"""Heures proposées par un invité : plage, activité, Accepter, Refuser."""

import base64
import html
from datetime import datetime, timedelta
from unittest.mock import patch

from odoo import Command, fields
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install", "bf_calendar_hold")
class TestHeuresProposees(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(
            cls.env.context, tracking_disable=True, no_mail_to_attendees=True,
            skip_nc_sync=True))
        # Les essais lisent le français ET l'anglais : une base d'une seule
        # langue ne les a pas toutes les deux.
        for code in ("fr_CA", "en_CA"):
            cls.env["res.lang"]._activate_lang(code)
        cls.env["ir.module.module"].sudo()._load_module_terms(
            ["bf_calendar_invite", "bf_calendar_hold"], ["fr_CA"])
        cls.Event = cls.env["calendar.event"]
        cls.organisateur = cls.env["res.users"].create({
            "name": "Organisateur essai", "login": "organisateur.essai@example.invalid",
            "email": "organisateur.essai@example.invalid", "tz": "America/Toronto",
            "groups_id": [Command.set([cls.env.ref("base.group_user").id])],
        })
        cls.invite = cls.env["res.partner"].create({
            "name": "Invité essai", "email": "invite.essai@example.invalid"})
        cls.autre = cls.env["res.partner"].create({
            "name": "Autre essai", "email": "autre.essai@example.invalid"})
        jour = fields.Date.today() + timedelta(days=20)
        cls.debut = datetime.combine(jour, datetime.min.time()).replace(hour=20)

    def _rencontre(self, **autres):
        vals = {
            "name": "Statutaire essai",
            "start": self.debut, "stop": self.debut + timedelta(hours=1),
            "user_id": self.organisateur.id,
            "partner_ids": [Command.set([self.organisateur.partner_id.id,
                                         self.invite.id, self.autre.id])],
        }
        vals.update(autres)
        return self.Event.create(vals)

    def _proposer(self, rencontre, decalage=timedelta(days=1, minutes=30),
                  duree=timedelta(hours=2), note="Mardi plutôt ?"):
        debut = rencontre.start + decalage
        return rencontre._bf_hold_counter_received(self.invite, debut, debut + duree,
                                                   comment=note)

    def _activites(self, rencontre):
        return self.env["mail.activity"].search([
            ("res_model", "=", "calendar.event"), ("res_id", "=", rencontre.id)])

    # -- réception -----------------------------------------------------------

    def test_la_plage_garde_l_heure_et_la_duree_proposees(self):
        rencontre = self._rencontre()
        plage = self._proposer(rencontre)
        self.assertEqual(plage.bf_hold_for_id, rencontre)
        self.assertEqual(plage.stop - plage.start, timedelta(hours=2))
        self.assertEqual(plage.bf_hold_proposed_by_id, self.invite)
        self.assertIn("Invité essai", plage.name)
        self.assertEqual(plage.with_context(active_test=False).partner_ids,
                         self.organisateur.partner_id)
        self.assertEqual(rencontre.bf_hold_proposal_ids, plage)
        acts = self._activites(rencontre)
        self.assertEqual(len(acts), 1)
        self.assertEqual(acts.user_id, self.organisateur)
        self.assertLessEqual(acts.date_deadline, fields.Date.to_date(rencontre.start))
        self.assertGreaterEqual(acts.date_deadline, fields.Date.today())
        self.assertTrue(rencontre.message_ids.filtered(
            lambda m: "Mardi plutôt" in (m.body or "")))

    def test_une_seconde_proposition_remplace_la_premiere(self):
        rencontre = self._rencontre()
        premiere = self._proposer(rencontre)
        seconde = self._proposer(rencontre, decalage=timedelta(days=2))
        self.assertFalse(premiere.exists())
        self.assertEqual(rencontre.bf_hold_proposal_ids, seconde)
        self.assertEqual(len(self._activites(rencontre)), 1, "une seule activité « Répondre »")

    def test_repondre_a_un_invite_garde_l_activite_de_l_autre(self):
        rencontre = self._rencontre()
        de_l_invite = self._proposer(rencontre)
        debut = rencontre.start + timedelta(days=2)
        de_l_autre = rencontre._bf_hold_counter_received(self.autre, debut, debut + timedelta(hours=1))
        self.assertEqual(len(self._activites(rencontre)), 2)
        de_l_invite._bf_proposal_decline("non")
        restantes = self._activites(rencontre)
        self.assertEqual(restantes, de_l_autre.bf_hold_proposal_activity_id)

    def test_rencontre_annulee_retire_l_activite(self):
        rencontre = self._rencontre()
        plage = self._proposer(rencontre)
        rencontre.write({"active": False})
        self.assertFalse(plage.exists())
        self.assertFalse(self._activites(rencontre))

    def test_proposition_hors_bornes_notee_sans_plage(self):
        rencontre = self._rencontre()
        debut = rencontre.start + timedelta(days=1)
        self.assertFalse(rencontre._bf_hold_counter_received(
            self.invite, debut, debut + timedelta(days=59)))
        self.assertFalse(rencontre._bf_hold_counter_received(
            self.invite, debut + timedelta(days=500), debut + timedelta(days=500, hours=1)))
        self.assertFalse(rencontre._bf_hold_counter_received(
            self.invite, debut, debut + timedelta(days=1), allday=True))
        self.assertFalse(rencontre.bf_hold_ids)
        self.assertFalse(self._activites(rencontre))
        self.assertTrue(rencontre.message_ids.filtered(lambda m: "Invité essai" in (m.body or "")))

    def test_l_activite_va_a_la_boite_et_pas_a_l_usager_1(self):
        rencontre = self._rencontre(user_id=self.env.ref("base.user_root").id)
        debut = rencontre.start + timedelta(days=1)
        rencontre._bf_hold_counter_received(self.invite, debut, debut + timedelta(hours=1),
                                            owner=self.organisateur)
        self.assertEqual(self._activites(rencontre).user_id, self.organisateur)

    def test_rien_sur_une_rencontre_annulee_ou_une_plage(self):
        rencontre = self._rencontre()
        plage = self._proposer(rencontre)
        self.assertFalse(plage._bf_hold_counter_received(
            self.invite, self.debut + timedelta(days=3), self.debut + timedelta(days=3, hours=1)))
        rencontre.write({"active": False})
        self.assertFalse(rencontre._bf_hold_counter_received(
            self.invite, self.debut + timedelta(days=3), self.debut + timedelta(days=3, hours=1)))

    def test_choisir_n_est_pas_offert_sur_une_proposition(self):
        rencontre = self._rencontre()
        plage = self._proposer(rencontre)
        self.assertRaises(UserError, plage.bf_hold_for_id.action_bf_proposal_answer)
        action = plage.action_bf_proposal_answer()
        self.assertEqual(action["res_model"], "bf.calendar.hold.answer")
        self.assertTrue(action.get("views"))

    # -- Accepter ------------------------------------------------------------

    def test_accepter_deplace_et_preremplit_l_avis(self):
        rencontre = self._rencontre()
        plage = self._proposer(rencontre)
        debut, fin = plage.start, plage.stop
        boite = self.env["bf.calendar.hold.answer"].create({
            "hold_id": plage.id, "note": "Va pour mardi."})
        self.assertIn("Proposed", str(boite.summary or ""))
        action = boite.with_user(self.organisateur).action_accept()
        self.assertEqual(rencontre.start, debut)
        self.assertEqual(rencontre.stop, fin, "la durée proposée est prise")
        self.assertFalse(plage.exists())
        self.assertFalse(self._activites(rencontre), "l'activité est fermée")
        self.assertEqual(action["res_model"], "bf.calendar.event.change.notice")
        self.assertEqual(action["context"]["default_note"], "Va pour mardi.")
        # Rien n'est parti : l'avis attend le second clic.
        self.assertTrue(rencontre.bf_change_notice_due)
        avis = self.env["bf.calendar.event.change.notice"].with_context(
            **action["context"]).create({})
        self.assertEqual(avis.note, "Va pour mardi.")
        avant = self.env["mail.mail"].search([]).ids
        avis.action_apply()
        mails = self.env["mail.mail"].search([("id", "not in", avant)])
        self.assertTrue(mails)
        self.assertTrue(all("Va pour mardi." in (m.body_html or "") for m in mails))
        self.assertFalse(rencontre.bf_change_note, "la note ne sert qu'une fois")

    def test_glisser_sur_la_proposition_ferme_l_activite(self):
        rencontre = self._rencontre()
        plage = self._proposer(rencontre)
        rencontre.write({"start": plage.start, "stop": plage.stop})
        self.assertFalse(plage.exists())
        self.assertFalse(self._activites(rencontre))

    def test_la_note_ne_survit_pas_a_un_avis_qui_ne_part_pas(self):
        """Rencontre sans destinataire : l'envoi saute, la note ne reste pas en place."""
        rencontre = self._rencontre()
        rencontre.write({"start": self.debut + timedelta(hours=2), "stop": self.debut + timedelta(hours=3)})
        avis = self.env["bf.calendar.event.change.notice"].with_context(
            default_event_ids=[Command.set(rencontre.ids)], default_note="Note orpheline").create({})
        with patch.object(type(rencontre), "_bf_send_change_notice", lambda recs: None):
            avis.action_apply()
        self.assertFalse(rencontre.bf_change_note)

    def test_l_avis_ordinaire_n_herite_d_aucune_note(self):
        rencontre = self._rencontre()
        rencontre.write({"start": self.debut + timedelta(hours=2),
                         "stop": self.debut + timedelta(hours=3)})
        action = rencontre.action_bf_change_notice()
        self.assertFalse(action["context"]["default_note"])

    # -- Refuser -------------------------------------------------------------

    def test_refuser_ecrit_au_seul_invite_avec_le_declinecounter(self):
        rencontre = self._rencontre()
        plage = self._proposer(rencontre)
        avant = self.env["mail.mail"].search([]).ids
        self.env["bf.calendar.hold.answer"].create({
            "hold_id": plage.id, "note": "Mardi, je suis en cour."}).action_decline()
        mails = self.env["mail.mail"].search([("id", "not in", avant)])
        self.assertEqual(len(mails), 1, "le courriel survit à la libération de la plage")
        self.assertEqual(mails.res_id, rencontre.id)
        self.assertEqual(mails.recipient_ids, self.invite, "l'autre invité n'est pas écrit")
        self.assertIn("Mardi, je suis en cour.", mails.body_html)
        self.assertIn("Statutaire essai", mails.subject)
        self.assertEqual(rencontre.start, self.debut, "la rencontre ne bouge pas")
        self.assertFalse(plage.exists())
        self.assertFalse(self._activites(rencontre))
        piece = mails.attachment_ids.filtered(lambda a: a.mimetype == "text/calendar")
        self.assertEqual(len(piece), 1)
        ics = base64.b64decode(piece.datas).decode().replace("\r\n ", "")
        self.assertIn("METHOD:DECLINECOUNTER", ics)
        self.assertIn("mailto:invite.essai@example.invalid", ics)
        self.assertNotIn("autre.essai", ics)
        self.assertNotIn("RRULE", ics)
        self.assertNotIn("VALARM", ics)
        self.assertIn("COMMENT:Mardi\\, je suis en cour.", ics)
        self.assertEqual(ics.count("BEGIN:VEVENT"), 1)

    def test_le_declinecounter_d_une_occurrence_nomme_l_occurrence(self):
        jour = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"][self.debut.weekday()]
        rencontre = self._rencontre(recurrency=True, rrule_type="weekly", interval=1,
                                    end_type="count", count=3, **{jour: True})
        occurrence = rencontre.recurrence_id.calendar_event_ids.sorted("start")[1]
        plage = self._proposer(occurrence)
        ics = occurrence._bf_declinecounter_ics(self.invite, plage, "").decode()
        self.assertIn("RECURRENCE-ID", ics)
        self.assertNotIn("RRULE", ics)

    def test_le_refus_reprend_l_identite_recue(self):
        rencontre = self._rencontre()
        debut = rencontre.start + timedelta(days=1)
        plage = rencontre._bf_hold_counter_received(
            self.invite, debut, debut + timedelta(hours=1),
            uid="_abc_R20260720T200000@google.com", recurrence_id=rencontre.start)
        ics = rencontre._bf_declinecounter_ics(self.invite, plage, "").decode().replace("\r\n ", "")
        self.assertIn("UID:_abc_R20260720T200000@google.com", ics)
        self.assertIn("RECURRENCE-ID:%s" % rencontre.start.strftime("%Y%m%dT%H%M%SZ"), ics)

    def test_refus_sans_adresse_le_dit(self):
        muet = self.env["res.partner"].create({"name": "Sans adresse essai"})
        rencontre = self._rencontre(partner_ids=[Command.set([self.organisateur.partner_id.id, muet.id])])
        debut = rencontre.start + timedelta(days=1)
        plage = rencontre._bf_hold_counter_received(muet, debut, debut + timedelta(hours=1))
        self.assertFalse(plage._bf_proposal_decline("non"))
        self.assertTrue(rencontre.message_ids.filtered(lambda m: "Nothing was sent" in (m.body or "")
                                                       or "Rien n'est parti" in (m.body or "")))

    def test_un_vieux_refus_relu_ne_libere_pas_une_proposition_neuve(self):
        rencontre = self._rencontre()
        plage = rencontre._bf_hold_counter_sent(
            self.organisateur.partner_id, self.debut + timedelta(days=1),
            self.debut + timedelta(days=1, hours=1), "")
        vieux = plage.create_date - timedelta(hours=1)
        rencontre._bf_hold_counter_turned_down("", stamp=vieux)
        self.assertTrue(plage.exists())

    def test_une_plage_sortante_ne_se_repond_pas(self):
        rencontre = self._rencontre()
        plage = rencontre._bf_hold_counter_sent(
            self.organisateur.partner_id, self.debut + timedelta(days=1),
            self.debut + timedelta(days=1, hours=1), "")
        self.assertTrue(plage.bf_hold_proposal_out)
        self.assertFalse(rencontre.bf_hold_proposal_ids, "hors de la liste à répondre")
        self.assertRaises(UserError, plage.action_bf_proposal_answer)
        rencontre._bf_hold_counter_turned_down("Non merci")
        self.assertFalse(plage.exists())

    # -- Cas limites des propositions -----------------------------------------

    def test_accepter_l_un_retire_l_activite_de_l_autre(self):
        """La plage de l'autre invité disparaît quand la première est choisie ; son activité aussi."""
        rencontre = self._rencontre()
        de_l_invite = self._proposer(rencontre)
        debut = rencontre.start + timedelta(days=2)
        de_l_autre = rencontre._bf_hold_counter_received(self.autre, debut, debut + timedelta(hours=1))
        self.assertEqual(len(self._activites(rencontre)), 2)
        self.env["bf.calendar.hold.answer"].create({"hold_id": de_l_invite.id}).action_accept()
        self.assertFalse(de_l_autre.exists())
        self.assertFalse(self._activites(rencontre))

    def test_supprimer_la_plage_directement_retire_l_activite(self):
        """Corbeille de la bulle, voie CalDAV, suppression relue de Nextcloud."""
        rencontre = self._rencontre()
        plage = self._proposer(rencontre)
        plage.unlink()
        self.assertFalse(self._activites(rencontre))

    def test_une_seconde_proposition_hors_bornes_remplace_quand_meme(self):
        """L'invité ne propose plus la première ; elle ne reste pas acceptable."""
        rencontre = self._rencontre()
        premiere = self._proposer(rencontre)
        debut = rencontre.start + timedelta(days=1)
        self.assertFalse(rencontre._bf_hold_counter_received(
            self.invite, debut, debut + timedelta(days=59)))
        self.assertFalse(premiere.exists())
        self.assertFalse(self._activites(rencontre))

    def test_le_declinecounter_d_une_serie_en_journee_entiere_garde_une_date(self):
        """RECURRENCE-ID du même type que le DTSTART (RFC 5545)."""
        jour = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"][self.debut.weekday()]
        rencontre = self._rencontre(
            allday=True, start_date=self.debut.date(), stop_date=self.debut.date(),
            recurrency=True, rrule_type="weekly", interval=1, end_type="count", count=3,
            **{jour: True})
        occurrence = rencontre.recurrence_id.calendar_event_ids.sorted("start")[1]
        debut = datetime.combine(occurrence.start_date + timedelta(days=1), datetime.min.time())
        plage = occurrence._bf_hold_counter_received(
            self.invite, debut, debut + timedelta(days=1), allday=True,
            recurrence_id=datetime.combine(occurrence.start_date, datetime.min.time()))
        self.assertTrue(plage)
        ics = occurrence._bf_declinecounter_ics(self.invite, plage, "").decode()
        self.assertIn("RECURRENCE-ID;VALUE=DATE:%s" % occurrence.start_date.strftime("%Y%m%d"), ics)

    def test_une_activite_faite_gardee_reste_une_trace(self):
        """Avec « garder les activités faites », le refus ne l'efface pas."""
        rencontre = self._rencontre()
        plage = self._proposer(rencontre)
        act = plage.bf_hold_proposal_activity_id
        act.activity_type_id.keep_done = True
        plage._bf_proposal_decline("non")
        self.assertFalse(plage.exists())
        trace = act.with_context(active_test=False).exists()
        self.assertTrue(trace, "l'activité faite est gardée")
        self.assertFalse(trace.active)

    # -- Cas limites ------------------------------------------------------------

    def test_une_proposition_a_l_heure_actuelle_ne_pose_rien(self):
        """La rencontre était déjà déplacée à la main sur l'heure proposée."""
        rencontre = self._rencontre()
        ancienne = self._proposer(rencontre)
        plage = rencontre._bf_hold_counter_received(
            self.invite, rencontre.start, rencontre.stop, comment="Ça me va finalement.")
        self.assertFalse(plage, "aucune plage par-dessus la rencontre")
        self.assertFalse(ancienne.exists(), "sa proposition précédente est remplacée")
        self.assertFalse(rencontre.bf_hold_proposal_ids)
        self.assertFalse(self._activites(rencontre), "rien à trancher, pas d'activité")
        self.assertTrue(rencontre.message_ids.filtered(
            lambda m: "Ça me va finalement." in (m.body or "")), "noté au fil")

    def test_un_quart_d_heure_plus_tard_reste_une_proposition(self):
        rencontre = self._rencontre()
        plage = rencontre._bf_hold_counter_received(
            self.invite, rencontre.start + timedelta(minutes=15),
            rencontre.stop + timedelta(minutes=15))
        self.assertTrue(plage)
        self.assertEqual(len(self._activites(rencontre)), 1)

    def test_la_meme_journee_entiere_ne_pose_rien(self):
        rencontre = self._rencontre(allday=True, start_date=self.debut.date(),
                                    stop_date=self.debut.date())
        debut = datetime.combine(rencontre.start_date, datetime.min.time())
        plage = rencontre._bf_hold_counter_received(
            self.invite, debut, debut + timedelta(days=1), allday=True)
        self.assertFalse(plage)
        self.assertFalse(self._activites(rencontre))

    def test_la_note_des_courriels_ne_commence_pas_par_une_ligne_vide(self):
        """``white-space:pre-line`` rendait le saut de ligne du gabarit : une ligne vide."""
        rencontre = self._rencontre()
        plage = self._proposer(rencontre)
        avant = self.env["mail.mail"].search([]).ids
        plage._bf_proposal_decline("Mardi, je suis en cour.")
        refus = self.env["mail.mail"].search([("id", "not in", avant)])
        self.assertRegex(refus.body_html, r'pre-line;?">Mardi, je suis en cour\.</td>')
        plage = self._proposer(rencontre)
        action = self.env["bf.calendar.hold.answer"].create({
            "hold_id": plage.id, "note": "Va pour mardi."}).with_user(self.organisateur).action_accept()
        avant = self.env["mail.mail"].search([]).ids
        self.env["bf.calendar.event.change.notice"].with_context(**action["context"]).create({}).action_apply()
        avis = self.env["mail.mail"].search([("id", "not in", avant)])
        self.assertTrue(avis)
        for m in avis:
            self.assertRegex(m.body_html, r'pre-line;?">Va pour mardi\.</td>')

    # -- 1.1.3 : l'heure au format court, la proposition sortante brandée ----

    def test_les_heures_s_ecrivent_au_format_court_de_la_langue(self):
        """« 15 h 30 » en français, comme les courriels ; plus « 15:30 »."""
        rencontre = self._rencontre()
        plage = self._proposer(rencontre)
        fr = plage._bf_proposal_when(lang="fr_CA")
        self.assertIn("15\xa0h\xa030 - 17\xa0h\xa030 (America/Toronto)", fr)
        self.assertNotRegex(fr, r"\d:\d")
        en = plage._bf_proposal_when(lang="en_CA")
        self.assertIn("3:30", en)
        self.assertNotIn("15:30", en)
        # La boîte « Répondre » lit la même chose.
        boite = self.env["bf.calendar.hold.answer"].with_context(lang="fr_CA").create(
            {"hold_id": plage.id})
        resume = html.unescape(str(boite.summary))
        self.assertIn("15\xa0h\xa030", resume)
        self.assertIn("15\xa0h\xa000", resume, "l'heure prévue aussi")

    def test_la_proposition_envoyee_porte_la_marque_et_la_signature(self):
        self.organisateur.lang = "fr_CA"
        rencontre = self._rencontre(partner_ids=[Command.set([self.organisateur.partner_id.id])])
        debut = rencontre.start + timedelta(days=1)
        plage = rencontre._bf_hold_counter_sent(
            self.organisateur.partner_id, debut, debut + timedelta(hours=1),
            "Mercredi m'irait mieux.")
        avant = self.env["mail.mail"].search([]).ids
        expediteur = '"Organisateur essai" <organisateur.essai@example.invalid>'
        mail = plage.with_context(lang="fr_CA")._bf_proposal_send_counter(
            "BEGIN:VCALENDAR\r\nMETHOD:COUNTER\r\nEND:VCALENDAR\r\n", expediteur,
            "externe.essai@example.invalid", answer="Peut-être",
            organizer_name="Externe essai")
        self.assertTrue(mail)
        self.assertEqual(self.env["mail.mail"].search([("id", "not in", avant)]), mail)
        self.assertEqual(mail.email_to, "externe.essai@example.invalid")
        self.assertFalse(mail.recipient_ids, "personne d'autre que l'organisateur")
        self.assertEqual(mail.email_from, expediteur)
        self.assertEqual(mail.reply_to, expediteur)
        self.assertEqual((mail.model, mail.res_id), ("calendar.event", rencontre.id),
                         "rattaché à la rencontre : la plage peut partir avant le courriel")
        piece = mail.attachment_ids
        self.assertEqual(piece.mimetype, "text/calendar")
        self.assertIn(b"METHOD:COUNTER", base64.b64decode(piece.datas))
        self.assertIn("Nouvelle heure proposée", mail.subject)
        corps = html.unescape(mail.body_html)
        self.assertIn("Externe essai", corps)
        self.assertIn("Peut-être", corps)
        self.assertRegex(corps, r'pre-line;?">Mercredi m\'irait mieux\.</td>')
        self.assertIn("15\xa0h\xa000 - 16\xa0h\xa000 (America/Toronto)", corps, "l'heure proposée")
        self.assertIn("Organisateur essai", corps, "signé")
        self.assertIn("border-left-color:#", corps, "au gabarit de la marque")
        self.assertNotRegex(corps, r"\d\d:\d\d")
        # La plage libérée ensuite n'emporte pas le courriel.
        plage._bf_hold_release()
        self.assertTrue(mail.exists())

    def test_sans_gabarit_la_proposition_rend_un_courriel_vide(self):
        """Le module de courriel envoie alors son courriel nu : rien ne se perd."""
        rencontre = self._rencontre()
        debut = rencontre.start + timedelta(days=1)
        plage = rencontre._bf_hold_counter_sent(
            self.organisateur.partner_id, debut, debut + timedelta(hours=1))
        self.env.ref("bf_calendar_hold.mail_template_counter_sent").unlink()
        self.assertFalse(plage._bf_proposal_send_counter(
            "BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n", "a@example.invalid", "b@example.invalid"))
