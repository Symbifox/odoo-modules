"""Un seul « envoyé », la file des demandes, la série qui bouge.

Ce que ces essais gardent :

* **un seul geste** : les trois chemins de l'interface (envoi direct ou
  automatique, assistant de courriel, déclaration manuelle) posent l'état ET la
  date ; le kanban ne se glisse plus ; une écriture brute (RPC, import) change
  l'état sans date et ne sollicite personne ;
* **la file** : seul un envoi par Odoo inscrit des demandes, dues 24 h plus
  tard, une par genre même après un renvoi ; le cron annule celles d'un compte
  rendu qui n'est plus envoyé par Odoo, écarte celles d'un projet qui ne
  sollicite pas, et ne sollicite jamais deux fois la même personne pour le même
  compte rendu ;
* **la série** : quand une série change, l'OdJ et le compte rendu passent à
  l'occurrence qui remplace la leur, et le drapeau « série masquée » survit.
"""

from datetime import timedelta
from unittest.mock import patch

from lxml import etree

from odoo import Command, fields
from odoo.tests import Form, TransactionCase, tagged

GENRES = [("essai_a", "Essai A"), ("essai_b", "Essai B")]


@tagged("post_install", "-at_install")
class TestGesteEnvoye(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Record = cls.env["meeting.record"]
        cls.alice = cls.env["res.partner"].create(
            {"name": "Alice Essai", "email": "alice@essai.test"})
        cls.bruno = cls.env["res.partner"].create(
            {"name": "Bruno Essai", "email": "bruno@essai.test"})
        cls.projet = cls.env["project.project"].create({"name": "Projet essai"})

    def _cr(self, **vals):
        base = {
            "name": "CR essai",
            "date": "2026-12-15 15:00:00",
            "duration_minutes": 30,
            "project_id": self.projet.id,
            "report_recipient_ids": [Command.set((self.alice | self.bruno).ids)],
        }
        base.update(vals)
        return self.Record.create(base)

    def _genres(self):
        return patch.object(type(self.Record), "_bf_solicitation_kinds",
                            lambda self_: list(GENRES))

    # --- un seul geste --------------------------------------------------

    def test_l_envoi_direct_pose_etat_date_et_inscrit_les_demandes(self):
        cr = self._cr()
        with self._genres():
            cr.action_send_report_direct()
        self.assertEqual(cr.report_state, "sent")
        self.assertTrue(cr.report_sent_date)
        self.assertFalse(cr.report_sent_manually)
        self.assertEqual(sorted(cr.solicitation_ids.mapped("kind")), ["essai_a", "essai_b"])
        for ligne in cr.solicitation_ids:
            self.assertEqual(ligne.state, "pending")
            self.assertEqual(ligne.channel, "direct")
            self.assertEqual(ligne.recipient_ids, self.alice | self.bruno)
            ecart = ligne.due_date - cr.report_sent_date
            self.assertAlmostEqual(ecart.total_seconds(), 24 * 3600, delta=120)

    def test_un_renvoi_n_ajoute_aucune_demande(self):
        cr = self._cr()
        with self._genres():
            cr.action_send_report_direct()
            cr._bf_report_sent("direct")
        self.assertEqual(len(cr.solicitation_ids), 2)

    def test_la_declaration_manuelle_n_inscrit_rien(self):
        cr = self._cr()
        with self._genres():
            cr.action_mark_report_sent_manually()
        self.assertEqual(cr.report_state, "sent")
        self.assertTrue(cr.report_sent_date)
        self.assertTrue(cr.report_sent_manually)
        self.assertFalse(cr.solicitation_ids)

    def test_une_ecriture_brute_n_envoie_rien_ne_date_rien_ne_sollicite_personne(self):
        """RPC, import : l'état change, mais aucun courriel n'est parti. Sans
        date, le compte rendu reste hors du portail et de la page de rencontre
        (bf_meeting_landing, `test_report_only_once_really_sent`)."""
        cr = self._cr()
        with self._genres():
            cr.write({"report_state": "sent"})
        self.assertFalse(cr.report_sent_date)
        self.assertFalse(cr.solicitation_ids)

    def test_l_assistant_de_courriel_pose_etat_date_et_demandes(self):
        cr = self._cr()
        action = cr.action_send_report()
        with self._genres():
            composer = Form(self.env["mail.compose.message"].with_context(
                action["context"]))
            composer.save().action_send_mail()
        self.assertEqual(cr.report_state, "sent")
        self.assertTrue(cr.report_sent_date)
        self.assertFalse(cr.report_sent_manually)
        self.assertEqual(set(cr.solicitation_ids.mapped("channel")), {"composer"})

    def test_un_autre_courriel_du_composeur_ne_rend_pas_envoye(self):
        cr = self._cr()
        composer = self.env["mail.compose.message"].with_context(
            default_model="meeting.record", default_res_ids=cr.ids,
            default_composition_mode="comment").create({"body": "Bonjour"})
        composer.action_send_mail()
        self.assertEqual(cr.report_state, "draft")
        self.assertFalse(cr.solicitation_ids)

    def test_le_kanban_ne_se_glisse_plus(self):
        arch = self.env["meeting.record"].get_view(view_type="kanban")["arch"]
        kanban = etree.fromstring(arch)
        self.assertEqual(kanban.get("records_draggable"), "0")

    # --- le cron ---------------------------------------------------------

    def _echoir(self, cr):
        cr.solicitation_ids.write({"due_date": fields.Datetime.now() - timedelta(minutes=1)})

    def test_rien_ne_part_avant_l_echeance(self):
        cr = self._cr()
        envoyes = []
        with self._genres(), patch.object(
                type(self.Record), "_bf_solicitation_send",
                lambda s, k, l, d: envoyes.append(k) or s.env["res.partner"]):
            cr.action_send_report_direct()
            self.env["meeting.solicitation"]._cron_process()
        self.assertEqual(envoyes, [])
        self.assertEqual(set(cr.solicitation_ids.mapped("state")), {"pending"})

    def test_une_personne_n_est_sollicitee_qu_une_fois(self):
        cr = self._cr()
        vus = {}

        def envoyer(s, kind, ligne, deja):
            vus[kind] = deja
            return (ligne.recipient_ids - deja)[:1]

        with self._genres(), patch.object(
                type(self.Record), "_bf_solicitation_send", envoyer):
            cr.action_send_report_direct()
            self._echoir(cr)
            self.env["meeting.solicitation"]._cron_process()
        a = cr.solicitation_ids.filtered(lambda s: s.kind == "essai_a")
        b = cr.solicitation_ids.filtered(lambda s: s.kind == "essai_b")
        self.assertEqual(a.state, "done")
        self.assertEqual(b.state, "done")
        self.assertFalse(a.solicited_partner_ids & b.solicited_partner_ids)
        self.assertIn(a.solicited_partner_ids, (vus["essai_b"],),
                      "le second genre doit recevoir qui le premier a sollicité")

    def test_un_envoi_requalifie_manuel_annule_les_demandes(self):
        cr = self._cr()
        with self._genres():
            cr.action_send_report_direct()
            cr.write({"report_sent_manually": True})
            self._echoir(cr)
            self.env["meeting.solicitation"]._cron_process()
        self.assertEqual(set(cr.solicitation_ids.mapped("state")), {"cancelled"})

    def test_un_compte_rendu_plus_envoye_annule_les_demandes(self):
        cr = self._cr()
        with self._genres():
            cr.action_send_report_direct()
            cr.write({"report_state": "reviewed"})
            self._echoir(cr)
            self.env["meeting.solicitation"]._cron_process()
        self.assertEqual(set(cr.solicitation_ids.mapped("state")), {"cancelled"})

    def test_un_projet_qui_ne_sollicite_pas_ecarte_les_demandes(self):
        self.projet.meeting_solicit_after = False
        cr = self._cr()
        envoyes = []
        with self._genres(), patch.object(
                type(self.Record), "_bf_solicitation_send",
                lambda s, k, l, d: envoyes.append(k) or l.recipient_ids):
            cr.action_send_report_direct()
            self._echoir(cr)
            self.env["meeting.solicitation"]._cron_process()
        self.assertEqual(envoyes, [])
        self.assertEqual(set(cr.solicitation_ids.mapped("state")), {"skipped"})

    def test_une_erreur_d_un_genre_n_arrete_pas_l_autre(self):
        cr = self._cr()

        def envoyer(s, kind, ligne, deja):
            if kind == "essai_a":
                raise ValueError("panne du genre A")
            return ligne.recipient_ids[:1]

        with self._genres(), patch.object(
                type(self.Record), "_bf_solicitation_send", envoyer), \
                self.assertLogs("odoo.addons.bf_meeting.models.meeting_solicitation",
                                level="ERROR"):
            cr.action_send_report_direct()
            self._echoir(cr)
            self.env["meeting.solicitation"]._cron_process()
        a = cr.solicitation_ids.filtered(lambda s: s.kind == "essai_a")
        b = cr.solicitation_ids.filtered(lambda s: s.kind == "essai_b")
        self.assertEqual(a.state, "skipped")
        self.assertIn("panne du genre A", a.reason)
        self.assertEqual(b.state, "done")

    def test_les_personnes_sollicitees_reservees_aux_administrateurs(self):
        champ = self.env["meeting.solicitation"]._fields["solicited_partner_ids"]
        self.assertEqual(champ.groups, "base.group_system")


@tagged("post_install", "-at_install")
class TestSerieQuiBouge(TransactionCase):
    """L'OdJ et le compte rendu suivent la nouvelle occurrence."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Event = cls.env["calendar.event"].with_context(
            no_mail_to_attendees=True, mail_create_nolog=True)
        cls.projet = cls.env["project.project"].create({"name": "Projet série"})

    def _serie(self, debut="2027-02-01 15:00:00", nombre=4):
        base = self.Event.create({
            "name": "Comité hebdo essai",
            "start": debut,
            "stop": fields.Datetime.to_datetime(debut) + timedelta(hours=1),
            "recurrency": True,
            "rrule_type": "weekly",
            "interval": 1,
            "count": nombre,
            "end_type": "count",
            "mon": True,
        })
        return base.recurrence_id.calendar_event_ids.sorted("start")

    def _odj(self, event):
        return self.env["meeting.agenda"].create({
            "name": "OdJ essai",
            "calendar_event_id": event.id,
            "project_id": self.projet.id,
        })

    def _vivantes(self, nom="Comité hebdo essai"):
        return self.env["calendar.event"].search(
            [("name", "=", nom)], order="start")

    def test_tous_les_evenements_une_heure_plus_tard(self):
        occ = self._serie()
        odj = self._odj(occ[1])
        cr = self.env["meeting.record"].create({
            "name": "CR essai", "date": occ[0].start, "calendar_event_id": occ[0].id})
        occ[0].write({
            "start": occ[0].start + timedelta(hours=1),
            "stop": occ[0].stop + timedelta(hours=1),
            "recurrence_update": "all_events",
        })
        vivantes = self._vivantes()
        self.assertTrue(odj.calendar_event_id.active, "l'OdJ est resté sur l'occurrence archivée")
        self.assertEqual(odj.calendar_event_id, vivantes[1])
        self.assertTrue(cr.calendar_event_id.active)
        self.assertEqual(cr.calendar_event_id, vivantes[0])
        self.assertTrue(self.env["mail.message"].search_count([
            ("model", "=", "meeting.agenda"), ("res_id", "=", odj.id),
            ("body", "ilike", "série de la rencontre a été modifiée")]))

    def test_un_autre_jour_de_semaine(self):
        occ = self._serie()
        odj = self._odj(occ[2])
        occ[0].recurrence_id.bf_skip_dashboard = True
        occ[0].write({
            "start": occ[0].start + timedelta(days=1),
            "stop": occ[0].stop + timedelta(days=1),
            "mon": False, "tue": True,
            "recurrence_update": "all_events",
        })
        vivantes = self._vivantes()
        self.assertEqual(odj.calendar_event_id, vivantes[2])
        self.assertTrue(vivantes.recurrence_id.bf_skip_dashboard,
                        "la série masquée est revenue au tableau")

    def test_cet_evenement_et_les_suivants(self):
        occ = self._serie()
        odj = self._odj(occ[3])
        occ[2].write({
            "start": occ[2].start + timedelta(hours=2),
            "stop": occ[2].stop + timedelta(hours=2),
            "recurrence_update": "future_events",
        })
        self.assertTrue(odj.calendar_event_id.active)
        self.assertEqual(odj.calendar_event_id.start,
                         occ[3].start + timedelta(hours=2))

    def test_une_occurrence_qui_a_deja_son_odj_n_en_recoit_pas_un_second(self):
        """La garde, appelée directement : dans le vrai flux, les occurrences
        neuves ont des id neufs et aucune création d'événement ne pose d'OdJ
         ; l'essai par `write` ne la confrontait à rien."""
        occ = self._serie()
        odj = self._odj(occ[1])
        self.env.cr.execute("SELECT max(id) FROM calendar_event")
        dernier = self.env.cr.fetchone()[0]
        nouvelle = self.Event.create({
            "name": "Comité hebdo essai (neuve)",
            "start": occ[1].start + timedelta(hours=1),
            "stop": occ[1].stop + timedelta(hours=1),
            "recurrency": True, "rrule_type": "weekly", "interval": 1,
            "count": 1, "end_type": "count", "mon": True,
        })
        deja = self._odj(nouvelle)
        occ[1].active = False
        self.env["calendar.event"]._bf_series_follow(occ, dernier)
        self.assertEqual(odj.calendar_event_id, occ[1], "un second OdJ a été posé")
        self.assertEqual(deja.calendar_event_id, nouvelle)
        # Sans OdJ sur la neuve, le même appel le déplace : c'est bien la garde
        # qui l'a retenu.
        deja.unlink()
        self.env["calendar.event"]._bf_series_follow(occ, dernier)
        self.assertEqual(odj.calendar_event_id, nouvelle)

    def test_une_occurrence_retiree_garde_son_odj(self):
        occ = self._serie(nombre=4)
        odj = self._odj(occ[3])
        occ[0].write({"count": 2, "recurrence_update": "all_events"})
        self.assertEqual(odj.calendar_event_id, occ[3])
