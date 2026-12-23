"""La carte d'invitation de l'aperçu.

Ce qu'elle doit dire, et à qui : l'heure du LECTEUR (pas celle de
l'expéditeur), un lien de visio qui ne peut pas être un `javascript:`, la
rencontre déjà créée, ce qui chevauche dans MON agenda (pas ce que j'ai
refusé), et rien du tout plutôt qu'une erreur quand l'agenda est illisible.
"""
import base64
from datetime import datetime
from unittest.mock import patch

from odoo.tests import TransactionCase, tagged

MOI = "titulaire.carte@boite.test"
ORGA = "orga@ailleurs.test"
INVITE = "invite.carte@ailleurs.test"


@tagged("post_install", "-at_install")
class TestCarteInvitation(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.owner = cls.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Titulaire Carte",
            "login": MOI,
            "email": MOI,
            "tz": "America/Montreal",
            "groups_id": [(6, 0, [cls.env.ref("base.group_user").id])],
        })
        cls.account = cls.env["bf.email.account"].sudo().create({
            "name": "Boîte carte", "user_id": cls.owner.id,
            "host": "imap.boite.test", "port": 993, "login": MOI, "password": "x",
        })
        cls.invite = cls.env["res.partner"].create({"name": "Alex Invité", "email": INVITE})
        cls.Event = cls.env["calendar.event"].sudo().with_context(
            no_mail_to_attendees=True, mail_create_nolog=True)
        cls._n = 0

    # -- outillage -----------------------------------------------------
    @staticmethod
    def _ics(uid, method="REQUEST", debut="20300107T190000Z", fin="20300107T200000Z",
             extra=(), date_seule=False):
        lignes = ["BEGIN:VCALENDAR", "VERSION:2.0", "METHOD:%s" % method,
                  "BEGIN:VEVENT", "UID:%s" % uid, "SUMMARY:Rencontre de suivi"]
        if date_seule:
            lignes += ["DTSTART;VALUE=DATE:%s" % debut, "DTEND;VALUE=DATE:%s" % fin]
        else:
            lignes += ["DTSTART:%s" % debut, "DTEND:%s" % fin]
        lignes += ["DTSTAMP:20291201T000000Z",
                   "ORGANIZER;CN=Orga Externe:mailto:%s" % ORGA,
                   "ATTENDEE;PARTSTAT=NEEDS-ACTION:mailto:%s" % MOI]
        lignes += list(extra)
        return "\r\n".join(lignes + ["END:VEVENT", "END:VCALENDAR"])

    def _courriel(self, ics, expediteur=ORGA, brut=None):
        self._n += 1
        if brut is None:
            brut = (
                "From: %s\r\nTo: %s\r\nSubject: Invitation\r\n"
                "Message-ID: <carte-%s@boite.test>\r\nMIME-Version: 1.0\r\n"
                "Content-Type: text/calendar; charset=utf-8; method=REQUEST\r\n\r\n%s"
                % (expediteur, MOI, self._n, ics))
        return self.env["bf.email"].sudo().create({
            "subject": "Invitation", "email_from": expediteur, "email_to": MOI,
            "direction": "in", "source": "imap", "account_id": self.account.id,
            "user_id": self.owner.id, "has_calendar_part": True, "is_invitation": True,
            "imap_in_inbox": True, "imap_folder": "INBOX",
            "message_id_header": "<carte-%s@boite.test>" % self._n,
            "date": datetime(2029, 12, 1),
            "raw_rfc822": base64.b64encode(brut.encode()).decode(),
        })

    def _carte(self, ligne, lang=None):
        Email = self.env["bf.email"].with_user(self.owner)
        if lang:
            # Le contexte d'une requête du lecteur : la carte parle SA langue.
            # Une langue inactive ferait lever `env.lang` : on l'active.
            self.env["res.lang"]._activate_lang(lang)
            Email = Email.with_context(lang=lang)
        return Email.inbox_get_body(ligne.id)["invitation"]

    def _rencontre(self, uid, debut="2030-01-07 19:00:00", fin="2030-01-07 20:00:00",
                   nom="Rencontre de suivi", **extra):
        vals = {"name": nom, "start": debut, "stop": fin, "user_id": self.owner.id,
                "partner_ids": [(6, 0, [self.owner.partner_id.id])]}
        if uid:
            vals["x_imip_uid"] = uid
        vals.update(extra)
        return self.Event.create(vals)

    # -- ce que la carte dit -------------------------------------------
    def test_l_heure_est_celle_du_lecteur(self):
        carte = self._carte(self._courriel(self._ics("c1@x")))
        self.assertEqual(carte["label"], "Invitation")
        self.assertEqual(carte["summary"], "Rencontre de suivi")
        self.assertIn("14:00 – 15:00", carte["when"], "19 h UTC = 14 h à Montréal en janvier")
        self.assertIn("2030", carte["when"])
        self.assertEqual(carte["organizer"], "Orga Externe <%s>" % ORGA)
        self.assertTrue(carte["verified"])

    def test_le_lien_de_visio_est_rendu_s_il_est_http(self):
        ics = self._ics("c2@x", extra=["LOCATION:https://meet.google.com/abc-defg-hij"])
        carte = self._carte(self._courriel(ics))
        self.assertEqual(carte["conference"], "https://meet.google.com/abc-defg-hij")
        self.assertEqual(carte["location"], "", "le lieu n'est pas répété quand c'est la visio")

    def test_un_lien_javascript_n_atteint_jamais_le_href(self):
        Email = self.env["bf.email"]
        for url in ("javascript:alert(1)", "data:text/html,x", " JavaScript:alert(1)",
                    "vbscript:x", ""):
            with self.subTest(url=url):
                self.assertEqual(Email._bf_lien_sur(url), "")
        self.assertEqual(Email._bf_lien_sur("http://a.test/x"), "http://a.test/x")

    def test_la_rencontre_liee_et_ma_reponse(self):
        rencontre = self._rencontre("c3@x")
        carte = self._carte(self._courriel(self._ics("c3@x")))
        self.assertEqual(carte["event_id"], rencontre.id)
        self.assertTrue(carte["my_state"])
        self.assertEqual(carte["conflicts"], [], "la rencontre elle-même n'est pas un conflit")

    def test_la_rencontre_d_un_autre_ne_se_montre_pas(self):
        autre = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Collègue", "login": "collegue.carte@boite.test",
            "groups_id": [(6, 0, [self.env.ref("base.group_user").id])]})
        self.Event.create({"name": "Chez le collègue", "start": "2030-01-07 19:00:00",
                           "stop": "2030-01-07 20:00:00", "user_id": autre.id,
                           "partner_ids": [(6, 0, [autre.partner_id.id])],
                           "x_imip_uid": "c4@x"})
        carte = self._carte(self._courriel(self._ics("c4@x")))
        self.assertFalse(carte["event_id"])
        self.assertEqual(carte["conflicts"], [], "son agenda n'est pas le mien")

    def test_un_chevauchement_est_signale_pas_ce_que_j_ai_refuse(self):
        occupe = self._rencontre(False, "2030-01-07 19:30:00", "2030-01-07 20:30:00",
                                 nom="Appel client")
        refuse = self._rencontre(False, "2030-01-07 19:00:00", "2030-01-07 19:30:00",
                                 nom="Refusée")
        refuse.attendee_ids.filtered(
            lambda a: a.partner_id == self.owner.partner_id).state = "declined"
        self._rencontre(False, "2030-01-07 20:00:00", "2030-01-07 21:00:00",
                        nom="Juste après")
        carte = self._carte(self._courriel(self._ics("c5@x")))
        self.assertEqual([c["name"] for c in carte["conflicts"]], ["Appel client"])
        self.assertEqual(carte["conflicts"][0]["id"], occupe.id)
        self.assertEqual(carte["conflicts"][0]["when"], "14:30 – 15:30")

    def test_une_annulation_est_marquee_sans_conflits(self):
        self._rencontre(False, "2030-01-07 19:30:00", "2030-01-07 20:30:00")
        carte = self._carte(self._courriel(self._ics("c6@x", method="CANCEL")))
        self.assertTrue(carte["cancelled"])
        self.assertEqual(carte["label"], "Cancellation")
        self.assertEqual(carte["conflicts"], [])

    def test_une_reponse_dit_qui_et_quoi(self):
        ics = self._ics("c7@x", method="REPLY").replace(
            "ATTENDEE;PARTSTAT=NEEDS-ACTION:mailto:%s" % MOI,
            "ATTENDEE;PARTSTAT=DECLINED:mailto:%s" % INVITE)
        ligne = self._courriel(ics, expediteur="Alex Invité <%s>" % INVITE)
        self.assertEqual(self._carte(ligne)["answer"], "Alex Invité has declined")
        # Source anglaise : la même carte, lue par un francophone.
        self.assertEqual(self._carte(ligne, lang="fr_CA")["answer"],
                         "Alex Invité a refusé")

    def test_un_jour_entier_compte_sa_fin_exclusive(self):
        carte = self._carte(self._courriel(self._ics(
            "c8@x", debut="20300107", fin="20300108", date_seule=True)))
        self.assertTrue(carte["allday"])
        self.assertIn("(all day)", carte["when"])
        self.assertNotIn("–", carte["when"], "DTEND exclusif : un seul jour")
        # Source anglaise : en fr_CA, la mention ET le jour sont en français.
        carte_fr = self._carte(self._courriel(self._ics(
            "c8b@x", debut="20300107", fin="20300108", date_seule=True)), lang="fr_CA")
        self.assertIn("lundi 7 janvier 2030", carte_fr["when"])
        self.assertIn("(toute la journée)", carte_fr["when"])
        self.assertNotIn("–", carte_fr["when"], "DTEND exclusif : un seul jour")

    def test_un_agenda_illisible_ne_casse_pas_l_apercu(self):
        ligne = self._courriel(None, brut="From: %s\r\nContent-Type: text/calendar\r\n\r\n"
                                           "BEGIN:VCALENDAR\r\nnimporte quoi" % ORGA)
        data = self.env["bf.email"].with_user(self.owner).inbox_get_body(ligne.id)
        self.assertFalse(data["invitation"])
        self.assertIn("body_html", data)

    def test_un_courriel_ordinaire_n_a_pas_de_carte(self):
        ligne = self._courriel(None, brut="From: %s\r\nTo: %s\r\nSubject: Bonjour\r\n"
                                           "Content-Type: text/plain\r\n\r\nUn mot." % (ORGA, MOI))
        # `is_invitation` se déduit aussi de l'objet : « Invitation » en ferait une.
        ligne.write({"subject": "Bonjour", "has_calendar_part": False})
        self.assertFalse(ligne.is_invitation or ligne.has_calendar_part)
        self.assertFalse(self._carte(ligne))

    def test_une_erreur_dans_la_carte_ne_casse_pas_l_apercu(self):
        ligne = self._courriel(self._ics("c10@x"))
        Email = type(self.env["bf.email"])
        with patch.object(Email, "_bf_carte_depuis", side_effect=ValueError("piège")):
            data = self.env["bf.email"].with_user(self.owner).inbox_get_body(ligne.id)
        self.assertFalse(data["invitation"])
        self.assertIn("body_html", data)

    # -- les gardes de la relève ----------------------------------------
    def test_une_annulation_d_un_co_invite_n_est_pas_rattachee(self):
        # Un co-invité connaît l'UID et écrit un CANCEL à son nom : la relève
        # l'ignore, la carte ne doit ni l'habiller en annulation, ni ouvrir la
        # vraie rencontre, ni montrer ma réponse.
        self._rencontre("c20@x", x_imip_uid="c20@x")
        carte = self._carte(self._courriel(self._ics("c20@x", method="CANCEL"),
                                           expediteur=INVITE))
        self.assertFalse(carte["verified"])
        self.assertFalse(carte["cancelled"])
        self.assertFalse(carte["event_id"])
        self.assertFalse(carte["my_state"])
        self.assertEqual(carte["unverified_reason"], "the sender is not the organizer")

    def test_un_echec_dmarc_n_est_pas_verifie(self):
        self._rencontre("c21@x", x_imip_uid="c21@x")
        ics = self._ics("c21@x")
        brut = ("Authentication-Results: mx.boite.test; dmarc=fail header.from=ailleurs.test\r\n"
                "From: %s\r\nTo: %s\r\nSubject: Invitation\r\nMIME-Version: 1.0\r\n"
                "Content-Type: text/calendar; charset=utf-8; method=REQUEST\r\n\r\n%s"
                % (ORGA, MOI, ics))
        carte = self._carte(self._courriel(None, brut=brut))
        self.assertFalse(carte["verified"])
        self.assertFalse(carte["event_id"])

    def test_l_organisateur_verifie_ouvre_la_rencontre(self):
        ev = self._rencontre("c22@x", x_imip_uid="c22@x")
        carte = self._carte(self._courriel(self._ics("c22@x", method="CANCEL")))
        self.assertTrue(carte["verified"])
        self.assertTrue(carte["cancelled"])
        self.assertEqual(carte["event_id"], ev.id)

    def test_le_nom_de_l_organisateur_porte_son_adresse(self):
        carte = self._carte(self._courriel(self._ics("c23@x")))
        self.assertEqual(carte["organizer"], "Orga Externe <%s>" % ORGA)

    def test_deux_copies_du_meme_uid_ne_se_chevauchent_pas(self):
        self._rencontre("c24@x", x_imip_uid="c24@x")
        self._rencontre("c24@x", x_nc_uid="c24@x") if "x_nc_uid" in self.Event._fields \
            else self._rencontre("c24@x", x_imip_uid="c24@x")
        carte = self._carte(self._courriel(self._ics("c24@x")))
        self.assertEqual(carte["conflicts"], [])

    def test_un_fuseau_piege_ne_retient_pas_l_apercu(self):
        import time
        fuseau = ["BEGIN:VTIMEZONE", "TZID:Piege"]
        for nom, de, a in (("STANDARD", "-0400", "-0500"), ("DAYLIGHT", "-0500", "-0400")):
            fuseau += ["BEGIN:%s" % nom, "DTSTART:16010101T000000", "TZOFFSETFROM:%s" % de,
                       "TZOFFSETTO:%s" % a, "RRULE:FREQ=DAILY", "END:%s" % nom]
        fuseau.append("END:VTIMEZONE")
        ics = self._ics("c25@x").replace("BEGIN:VEVENT", "\r\n".join(fuseau) + "\r\nBEGIN:VEVENT", 1)
        # Le fuseau est retiré AVANT vobject. C'est la garde elle-même qu'on
        # éprouve : sans elle, une sous-composante +0000 → +0000 tient le
        # processus des minutes, et l'essai bloquerait la suite au lieu
        # d'échouer.
        from odoo.addons.bf_email_management.models import imip
        self.assertNotIn("VTIMEZONE", imip._sans_fuseau_dangereux(ics))
        # De bout en bout, avec des décalages réalistes : plus d'une seconde
        # sans la garde, quelques millisecondes avec.
        ligne = self._courriel(ics)
        debut = time.monotonic()
        carte = self._carte(ligne)
        self.assertLess(time.monotonic() - debut, 0.5)
        self.assertEqual(carte["summary"], "Rencontre de suivi")

    def test_seules_les_regles_de_fuseau_annuelles_simples_passent(self):
        from odoo.addons.bf_email_management.models import imip
        for sure in ("FREQ=YEARLY;BYDAY=1SU;BYMONTH=11",
                     "FREQ=YEARLY;BYMONTH=3;BYDAY=2SU",
                     "FREQ=YEARLY;INTERVAL=1;BYDAY=-1SU;BYMONTH=10"):
            self.assertTrue(imip._regle_de_fuseau_sure(sure), sure)
        for piege in ("FREQ=DAILY;BYMONTH=3", "FREQ=WEEKLY;BYMONTH=3",
                      "FREQ=YEARLY;BYDAY=MO,TU;BYMONTH=3",
                      "FREQ=YEARLY;BYMONTH=3,4;BYDAY=1SU",
                      "FREQ=YEARLY;BYMONTH=3;BYDAY=2SU;BYHOUR=1",
                      "FREQ=YEARLY;BYDAY=2SU", "FREQ=YEARLY;BYMONTH=3;JUNK"):
            self.assertFalse(imip._regle_de_fuseau_sure(piege), piege)

    def test_une_partie_calendrier_geante_est_ignoree(self):
        ics = self._ics("c26@x", extra=["X-BOURRE:" + "a" * 1100000])
        self.assertFalse(self._carte(self._courriel(ics)))
        # Sous le plafond, une grosse partie se lit encore (la relève en dépend).
        ics = self._ics("c26b@x", extra=["X-BOURRE:" + "a" * 600000])
        self.assertTrue(self._carte(self._courriel(ics)))

    def test_une_partie_de_trop_de_vevent_est_ignoree(self):
        ev = ("BEGIN:VEVENT\r\nUID:v%d@x\r\nSUMMARY:v\r\nDTSTART:20300108T190000Z\r\n"
              "DTEND:20300108T200000Z\r\nEND:VEVENT")
        bourre = "\r\n".join(ev % i for i in range(501))
        ics = self._ics("c28@x").replace("END:VCALENDAR", bourre + "\r\nEND:VCALENDAR")
        self.assertFalse(self._carte(self._courriel(ics)))

    def test_les_autres_occurrences_ne_comptent_que_le_meme_uid(self):
        ics = self._ics("c27@x").replace(
            "END:VCALENDAR",
            "BEGIN:VEVENT\r\nUID:autre@x\r\nSUMMARY:Autre\r\nDTSTART:20300108T190000Z\r\n"
            "DTEND:20300108T200000Z\r\nORGANIZER:mailto:%s\r\nEND:VEVENT\r\nEND:VCALENDAR" % ORGA)
        self.assertEqual(self._carte(self._courriel(ics))["other_events"], 0)
