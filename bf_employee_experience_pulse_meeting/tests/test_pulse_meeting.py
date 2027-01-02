"""Avis sur les rencontres : qui est invité, quand, et qui lit quoi."""

from datetime import date, timedelta
from unittest.mock import patch

from odoo import Command, fields
from odoo.tests.common import TransactionCase, tagged

from odoo.addons.bf_employee_experience_pulse_meeting.models.pulse_campaign import (
    cle_organisateur,
    cle_serie,
    cle_societe,
)


@tagged("post_install", "-at_install")
class TestPulseMeeting(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        groupe = cls.env.ref("base.group_user")

        def personne(nom, manager=None, compte=True):
            user = cls.env["res.users"]
            if compte:
                user = cls.env["res.users"].create({
                    "name": nom, "login": "pm-%s" % nom.lower().replace(" ", "-"),
                    "email": "%s@exemple.test" % nom.lower().replace(" ", "."),
                    "groups_id": [Command.set([groupe.id])],
                })
            employe = cls.env["hr.employee"].create({
                "name": nom, "company_id": cls.company.id,
                "user_id": user.id or False,
                "work_email": "%s@exemple.test" % nom.lower().replace(" ", "."),
                "parent_id": manager.id if manager else False,
            })
            return user, employe

        cls.chef_user, cls.chef = personne("Cheffe Essai")
        cls.org, cls.org_emp = personne("Organisatrice Essai", manager=cls.chef)
        cls.presents = cls.env["hr.employee"]
        cls.users = cls.env["res.users"]
        for i in range(6):
            user, emp = personne("Present %s" % i)
            cls.presents |= emp
            cls.users |= user
        _rien, cls.sans_compte = personne("Sans Compte", compte=False)
        cls.absent_user, cls.absent = personne("Absent Essai")
        cls.externe = cls.env["res.partner"].create({
            "name": "Cliente Externe", "email": "cliente@exemple.test"})

    # ------------------------------------------------------------------

    def _activer(self, **vals):
        action = self.env["bf.ex.pulse.campaign"].action_bf_pulse_meeting_activate()
        campagne = self.env["bf.ex.pulse.campaign"].browse(action["res_id"])
        vals.setdefault("weekly_cap", 50)
        # Les rencontres d'essai sont de novembre : la campagne doit être
        # ouverte depuis, sinon elles tombent avant sa première période.
        date_open = vals.pop("date_open", date(2026, 11, 1))
        campagne.write(vals)
        if campagne.state == "draft":
            campagne.action_open()
        campagne.write({"date_open": date_open})
        return campagne

    def _rencontre(self, serie="Comité hebdo", jour="2026-11-12 15:00:00", **vals):
        presences = [Command.create({"partner_id": e.work_contact_id.id})
                     for e in self.presents | self.sans_compte]
        presences.append(Command.create({"partner_id": self.absent.work_contact_id.id,
                                         "status": "absent"}))
        presences.append(Command.create({"partner_id": self.externe.id}))
        presences.append(Command.create({"partner_id": self.org.partner_id.id}))
        valeurs = {
            "name": "Rencontre d'essai", "date": jour, "duration_minutes": 60,
            "series_name": serie, "organizer_id": self.org.id,
            "attendance_ids": presences,
        }
        valeurs.update(vals)
        return self.env["meeting.record"].create(valeurs)

    def _invitations(self, campagne, rencontre):
        return self.env["bf.ex.pulse.invitation"].sudo().search([
            ("campaign_id", "=", campagne.id),
            ("occurrence_key", "=", "meeting.record,%s" % rencontre.id),
        ])

    def _envoyer(self, rencontre, canal="direct"):
        """Un envoi par Odoo, puis la file échue : l'invitation
        part 24 h après le compte rendu, par le cron de bf_meeting."""
        rencontre._bf_report_sent(canal)
        self._vider_la_file(rencontre)

    def _vider_la_file(self, rencontre):
        rencontre.sudo().solicitation_ids.write(
            {"due_date": fields.Datetime.now() - timedelta(minutes=1)})
        self.env["meeting.solicitation"]._cron_process()

    def _aujourdhui(self, jour):
        return patch("odoo.fields.Date.context_today", lambda *a, **k: jour)

    # Déclencheur -----------------------------------------------------------

    def test_une_rencontre_d_avant_l_ouverture_n_invite_pas(self):
        campagne = self._activer(date_open=date(2026, 12, 3))
        rencontre = self._rencontre()
        with self._aujourdhui(date(2026, 12, 4)):
            self._envoyer(rencontre)
        self.assertFalse(self._invitations(campagne, rencontre))

    def test_le_menu_cree_un_brouillon_que_rh_regle_puis_ouvre(self):
        """Lecture et rythme se choisissent AVANT l'ouverture : ouverte, la
        campagne fige son rythme et ne laisse que resserrer la lecture."""
        Campagne = self.env["bf.ex.pulse.campaign"]
        rh_manager = self.env["res.users"].create({
            "name": "RH Gestion Essai", "login": "rh-gestion-essai", "email": "rh-gestion@exemple.test",
            "groups_id": [Command.set([self.env.ref("base.group_user").id,
                                       self.env.ref("hr.group_hr_manager").id])],
        })
        action = Campagne.with_user(rh_manager).action_bf_pulse_meeting_activate()
        campagne = Campagne.browse(action["res_id"])
        self.assertEqual(campagne.state, "draft")
        self.assertEqual(campagne.source_key, "meeting")
        self.assertFalse(Campagne._bf_pulse_meeting_campaign(self.company))
        rencontre = self._rencontre()
        with self._aujourdhui(date(2026, 11, 12)):
            self._envoyer(rencontre)
        self.assertFalse(self.env["bf.ex.pulse.invitation"].sudo().search([
            ("campaign_id", "=", campagne.id)]), "un brouillon n'invite personne")
        # Le menu rouvert retrouve le même brouillon, sans en créer un second.
        self.assertEqual(Campagne.action_bf_pulse_meeting_activate()["res_id"], campagne.id)
        campagne.with_user(rh_manager).write({"reader_scope": "manager", "period_kind": "quarter"})
        campagne.with_user(rh_manager).action_open()
        self.assertEqual(campagne.state, "open")
        self.assertEqual((campagne.reader_scope, campagne.period_kind), ("manager", "quarter"))
        self.assertEqual(Campagne._bf_pulse_meeting_campaign(self.company), campagne)
        self.assertEqual(Campagne.action_bf_pulse_meeting_activate()["res_id"], campagne.id)

    def test_rien_ne_part_sans_campagne_activee(self):
        rencontre = self._rencontre()
        self._envoyer(rencontre)
        self.assertFalse(self.env["bf.ex.pulse.invitation"].sudo().search([
            ("occurrence_key", "=", "meeting.record,%s" % rencontre.id)]))

    def test_les_presents_sont_invites_et_seulement_eux(self):
        campagne = self._activer()
        rencontre = self._rencontre()
        with self._aujourdhui(date(2026, 11, 12)):
            self._envoyer(rencontre)
        invites = self._invitations(campagne, rencontre).mapped("employee_id")
        self.assertEqual(invites, self.presents | self.sans_compte,
                         "organisatrice, absent et externe doivent être écartés")
        invitation = self._invitations(campagne, rencontre)[0]
        self.assertEqual(invitation._segment_keys(), [
            cle_serie(self.org, "Comité hebdo"),
            cle_organisateur(self.org),
            cle_societe(self.company),
        ])
        self.assertEqual(invitation.period_start, date(2026, 11, 1))

    def test_un_renvoi_n_invite_personne_deux_fois(self):
        campagne = self._activer()
        rencontre = self._rencontre()
        with self._aujourdhui(date(2026, 11, 12)):
            self._envoyer(rencontre)
            nombre = len(self._invitations(campagne, rencontre))
            rencontre.write({"report_state": "reviewed"})
            self._envoyer(rencontre)
            rencontre._bf_pulse_meeting_invite()
        self.assertEqual(len(self._invitations(campagne, rencontre)), nombre)

    def test_l_envoi_par_l_assistant_invite_aussi(self):
        campagne = self._activer()
        rencontre = self._rencontre()
        rencontre.report_recipient_ids = [Command.set(self.externe.ids)]
        gabarit = self.env.ref("bf_meeting.meeting_report_mail_template")
        composeur = self.env["mail.compose.message"].with_context(
            default_model="meeting.record", default_res_ids=rencontre.ids,
            default_composition_mode="comment",
            default_template_id=gabarit.id,
        ).create({})
        with self._aujourdhui(date(2026, 11, 12)):
            composeur._action_send_mail()
            self.assertFalse(self._invitations(campagne, rencontre),
                             "rien ne part avant 24 h")
            self._vider_la_file(rencontre)
        self.assertTrue(self._invitations(campagne, rencontre))

    def test_un_autre_gabarit_n_invite_pas(self):
        campagne = self._activer()
        rencontre = self._rencontre()
        composeur = self.env["mail.compose.message"].with_context(
            default_model="meeting.record", default_res_ids=rencontre.ids,
            default_composition_mode="comment",
        ).create({"body": "Un simple mot", "partner_ids": [Command.set(self.externe.ids)]})
        composeur._action_send_mail()
        self._vider_la_file(rencontre)
        self.assertFalse(self._invitations(campagne, rencontre))

    def test_le_courriel_nomme_la_rencontre_et_dit_qui_lit(self):
        self._activer(reader_scope="manager")
        rencontre = self._rencontre(name="Revue de portefeuille")
        # L'organisatrice envoie elle-même, comme en production.
        self.org.groups_id = [Command.link(self.env.ref("bf_meeting.group_meeting_user").id)]
        with self._aujourdhui(date(2026, 11, 12)):
            self._envoyer(rencontre.with_user(self.org))
        courriel = self.env["mail.mail"].sudo().search([
            ("subject", "ilike", "Revue de portefeuille")], limit=1)
        self.assertTrue(courriel, "aucune invitation en file")
        # Dans la langue de la personne invitée : une base en fr_CA.
        self.assertTrue(
            any(phrase in courriel.body_html
                for phrase in ("their manager", "celle qui la gère")),
            "le courriel ne dit pas qui lit")
        self.assertIn("/pulse/", courriel.body_html)
        # 🔴 L'organisatrice crée le courriel en envoyant le compte rendu : le
        # lien personnel ne doit pas lui être lisible (`create_uid`).
        self.env.invalidate_all()
        self.assertFalse(courriel.mail_message_id.model)
        Message = self.env["mail.message"]
        self.assertFalse(Message.with_user(self.org).search([
            ("id", "=", courriel.mail_message_id.id)]))

    # Segments et lecture ---------------------------------------------------

    def test_la_hierarchie_des_segments(self):
        campagne = self._activer()
        serie = cle_serie(self.org, "Comité hebdo")
        self.assertEqual(campagne._segment_parent(serie), cle_organisateur(self.org))
        self.assertEqual(campagne._segment_parent(cle_organisateur(self.org)),
                         cle_societe(self.company))
        self.assertIsNone(campagne._segment_parent(cle_societe(self.company)))

    def test_la_cle_de_serie_ignore_la_casse_et_les_espaces(self):
        self.assertEqual(cle_serie(self.org, "Comité  Hebdo "),
                         cle_serie(self.org, "comité hebdo"))
        self.assertNotIn("hebdo", cle_serie(self.org, "Comité hebdo"))

    def test_le_reglage_de_lecture(self):
        cle = cle_organisateur(self.org)
        seule = self._activer()._segment_access(cle)
        self.assertEqual(seule["owner_user_id"], self.org.id)
        self.assertEqual(seule["reader_user_ids"], [])
        self.assertFalse(seule["hr_visible"])
        campagne = self.env["bf.ex.pulse.campaign"].search([
            ("source_key", "=", "meeting"), ("state", "=", "open"),
            ("company_id", "=", self.company.id)])
        campagne.reader_scope = "manager"
        avec_chef = campagne._segment_access(cle)
        self.assertEqual(avec_chef["reader_user_ids"], self.chef_user.ids)
        self.assertFalse(avec_chef["hr_visible"])
        campagne.reader_scope = "hr"
        self.assertTrue(campagne._segment_access(cle)["hr_visible"])
        self.assertTrue(campagne._segment_access(cle_societe(self.company))["hr_visible"])

    # Publication et revue des séries -----------------------------------------

    def _repondre(self, invitation, choix):
        lignes = [{
            "campaign_id": invitation.campaign_id.id, "token": invitation.token,
            "segment_key": cle, "period": invitation.period_start,
            "question_id": choix.question_id.id, "value_scale": choix.value,
            "value_choice_id": choix.id,
        } for cle in invitation._segment_keys()]
        invitation.write({"used": True})
        self.env["bf.ex.pulse.staging"].sudo().create(lignes)

    def _publier_une_serie(self, choix):
        campagne = self._activer()
        rencontre = self._rencontre()
        with self._aujourdhui(date(2026, 11, 12)):
            self._envoyer(rencontre)
        for invitation in self._invitations(campagne, rencontre):
            self._repondre(invitation, choix)
        with self._aujourdhui(date(2026, 12, 20)):
            campagne._publish_due_periods()
        return campagne, rencontre

    def test_une_serie_jugee_inutile_donne_une_revue_sans_chiffre_d_avis(self):
        courriel = self.env.ref("bf_employee_experience_pulse_meeting.choice_meeting_email")
        campagne, rencontre = self._publier_une_serie(courriel)
        activite = self._activite_de_revue(campagne)
        self.assertEqual(len(activite), 1)
        self.assertEqual(activite.user_id, self.org)
        self.assertIn("Comité hebdo", activite.summary)
        self.assertNotIn("%", activite.note or "")
        self.assertIn("9.0", activite.note, "le coût : 1 h × 9 présents")
        # 🔴 Rien sur la fiche de la rencontre : sa seule présence y disait le
        # résultat à tous les participants.
        self.assertFalse(rencontre.activity_ids)

    def _activite_de_revue(self, campagne):
        score = self.env["bf.ex.pulse.score"].sudo().search([
            ("campaign_id", "=", campagne.id),
            ("segment_key", "=", cle_serie(self.org, "Comité hebdo"))])
        return score.activity_ids

    def test_un_present_ne_voit_pas_l_activite_de_revue(self):
        courriel = self.env.ref("bf_employee_experience_pulse_meeting.choice_meeting_email")
        campagne, _rencontre = self._publier_une_serie(courriel)
        activite = self._activite_de_revue(campagne)
        self.env.invalidate_all()
        Activity = self.env["mail.activity"]
        self.assertFalse(Activity.with_user(self.users[0]).search([("id", "in", activite.ids)]))
        self.assertEqual(Activity.with_user(self.org).search([("id", "in", activite.ids)]), activite)
        # 🔴 Ni par les abonnés : `mail.followers` se lit par tout employé.
        self.assertFalse(self.env["mail.followers"].sudo().search([
            ("res_model", "=", "bf.ex.pulse.score")]))
        self.assertFalse(self.env["mail.message"].sudo().search([
            ("model", "=", "bf.ex.pulse.score"), ("message_type", "!=", "user_notification")]))

    def test_une_serie_jugee_utile_ne_donne_rien(self):
        utile = self.env.ref("bf_employee_experience_pulse_meeting.choice_meeting_needed")
        campagne, _rencontre = self._publier_une_serie(utile)
        self.assertFalse(self._activite_de_revue(campagne))

    def test_les_segments_portent_des_noms_lisibles(self):
        utile = self.env.ref("bf_employee_experience_pulse_meeting.choice_meeting_needed")
        campagne, _rencontre = self._publier_une_serie(utile)
        scores = self.env["bf.ex.pulse.score"].sudo().search([
            ("campaign_id", "=", campagne.id)])
        noms = dict(zip(scores.mapped("segment_key"), scores.mapped("segment_label"), strict=True))
        self.assertEqual(noms[cle_organisateur(self.org)], self.org.name)
        self.assertEqual(noms[cle_serie(self.org, "Comité hebdo")], "Comité hebdo")
        self.assertTrue(all(s.bf_pulse_source == "meeting" for s in scores))

    def test_l_organisatrice_lit_ses_resultats_et_pas_un_present(self):
        utile = self.env.ref("bf_employee_experience_pulse_meeting.choice_meeting_needed")
        self._publier_une_serie(utile)
        self.env.invalidate_all()
        Score = self.env["bf.ex.pulse.score"]
        siens = Score.with_user(self.org).search([("bf_pulse_source", "=", "meeting")])
        self.assertEqual(set(siens.mapped("segment_key")), {
            cle_organisateur(self.org), cle_serie(self.org, "Comité hebdo")})
        self.assertFalse(Score.with_user(self.users[0]).search([
            ("bf_pulse_source", "=", "meeting")]))

    def test_les_heures_personnes(self):
        rencontre = self._rencontre()
        # 60 minutes, 7 employés présents + l'externe + l'organisatrice = 9.
        self.assertAlmostEqual(rencontre._bf_pulse_person_hours(), 9.0)

    # Cas limites -------------------------------------------------------------

    def test_une_invitation_par_organisateur_et_par_mois(self):
        """Présente à toutes ses rencontres, une personne pèserait d'autant."""
        campagne = self._activer()
        premiere = self._rencontre()
        seconde = self._rencontre(serie="Autre série", jour="2026-11-19 15:00:00")
        decembre = self._rencontre(jour="2026-12-03 15:00:00")
        with self._aujourdhui(date(2026, 12, 3)):
            for rencontre in (premiere, seconde, decembre):
                self._envoyer(rencontre)
        self.assertTrue(self._invitations(campagne, premiere))
        self.assertFalse(self._invitations(campagne, seconde))
        self.assertTrue(self._invitations(campagne, decembre))

    def test_rh_ne_lit_pas_un_organisateur_par_un_engagement(self):
        """`reader_scope = owner` : un engagement ne rend pas le score à RH."""
        from odoo.exceptions import ValidationError
        utile = self.env.ref("bf_employee_experience_pulse_meeting.choice_meeting_needed")
        campagne, _rencontre = self._publier_une_serie(utile)
        rh = self.env["res.users"].create({
            "name": "RH Essai", "login": "pm-rh-essai",
            "groups_id": [Command.set([self.env.ref("base.group_user").id,
                                       self.env.ref("hr.group_hr_user").id])],
        })
        with self.assertRaises(ValidationError):
            self.env["bf.ex.pulse.commitment"].with_user(rh).create({
                "campaign_id": campagne.id,
                "metric_id": self.env.ref(
                    "bf_employee_experience_pulse_meeting.metric_meeting_format").id,
                "segment_key": cle_organisateur(self.org),
                "period_start": date(2026, 11, 1),
                "heard": "Entendu", "action": "Fait",
            })

    def test_un_present_d_une_autre_societe_n_est_pas_retenu(self):
        """Même contact de travail, autre société : écarté dès la recherche,
        pas seulement par la garde de l'invitation."""
        autre = self.env["res.company"].create({"name": "Société voisine d'essai"})
        rencontre = self._rencontre()
        partenaire = self.presents[0].work_contact_id
        jumeau = self.env["hr.employee"].create({
            "name": "Jumeau ailleurs", "company_id": autre.id,
            "work_contact_id": partenaire.id})
        retenus = rencontre._bf_pulse_meeting_employees(self.company)
        self.assertIn(self.presents[0], retenus)
        self.assertNotIn(jumeau, retenus)

    # Rien pour un envoi qui n'est pas parti d'Odoo --------

    def test_une_declaration_manuelle_n_invite_personne(self):
        campagne = self._activer()
        rencontre = self._rencontre()
        with self._aujourdhui(date(2026, 11, 12)):
            rencontre.action_mark_report_sent_manually()
            self._vider_la_file(rencontre)
        self.assertFalse(self._invitations(campagne, rencontre))

    def test_une_ecriture_brute_n_invite_personne(self):
        campagne = self._activer()
        rencontre = self._rencontre()
        with self._aujourdhui(date(2026, 11, 12)):
            rencontre.write({"report_state": "sent"})
            self._vider_la_file(rencontre)
        self.assertFalse(self._invitations(campagne, rencontre))

    def test_une_personne_deja_sollicitee_n_est_pas_invitee(self):
        campagne = self._activer()
        rencontre = self._rencontre()
        deja = self.presents[:1]
        with self._aujourdhui(date(2026, 11, 12)), patch.object(
                type(rencontre), "_bf_solicited_partners",
                lambda s, exclude=None: deja.work_contact_id):
            self._envoyer(rencontre)
        invites = self._invitations(campagne, rencontre).mapped("employee_id")
        self.assertTrue(invites)
        self.assertNotIn(deja, invites)

    def test_la_file_nomme_les_personnes_invitees(self):
        campagne = self._activer()
        rencontre = self._rencontre()
        with self._aujourdhui(date(2026, 11, 12)):
            self._envoyer(rencontre)
        ligne = rencontre.sudo().solicitation_ids.filtered(lambda l: l.kind == "pulse")
        self.assertEqual(ligne.state, "done")
        invites = self._invitations(campagne, rencontre).mapped("employee_id")
        self.assertEqual(ligne.solicited_partner_ids,
                         invites.mapped(lambda e: e.work_contact_id or e.user_id.partner_id))


@tagged("post_install", "-at_install")
class TestMigrationPhraseAccueil(TransactionCase):
    """18.0.1.0.2 : la phrase d'accueil française, corrigée sans toucher à un
    texte retouché."""

    def _migration(self):
        import importlib.util
        from odoo.modules.module import get_module_path
        chemin = "%s/migrations/18.0.1.0.2/post-migrate.py" % get_module_path(
            "bf_employee_experience_pulse_meeting")
        spec = importlib.util.spec_from_file_location("migration_1_0_2", chemin)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_la_phrase_d_origine_est_remplacee(self):
        m = self._migration()
        avant = ("Vous étiez à <b t-out=\"rencontre.name or ''\"/>. Une rencontre\n"
                 "              était-elle le bon format ? Une question")
        apres = m.MOTIF.sub(m.NEUF, avant)
        self.assertIn("Vous avez participé à la rencontre <b t-out=", apres)
        self.assertNotIn("Vous étiez", apres)

    def test_un_texte_retouche_reste_tel_quel(self):
        m = self._migration()
        retouche = "Vous étiez à notre réunion d'équipe. Était-ce utile ?"
        self.assertEqual(m.MOTIF.sub(m.NEUF, retouche), retouche)

