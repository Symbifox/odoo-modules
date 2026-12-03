"""Le pont Fox Quest ↔ helpdesk : ce que le cœur faisait, le pont le fait."""
import importlib.util
import os
from datetime import datetime, timedelta

from odoo import fields
from odoo.modules import module as odoo_module
from odoo.tests import TransactionCase, new_test_user, tagged

from odoo.addons.bf_gamification_helpdesk import (
    MIGRATED_FORMAT, MIGRATED_KEY, _load_bridge_data, _post_init_backfill, _pre_init_take_over,
    _uninstall_give_back,
)

MOVED = (
    ("xp_rule_ticket_resolve", "bf.gamification.xp.rule"),
    ("badge_first_ticket", "bf.gamification.badge"),
    ("badge_10_tickets", "bf.gamification.badge"),
    ("badge_25_tickets", "bf.gamification.badge"),
    ("challenge_resolve_ticket", "bf.gamification.challenge"),
)


@tagged("post_install", "-at_install")
class TestHelpdeskXp(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True))
        cls.agent = new_test_user(cls.env, login="fq_hd_agent", name="Fox Agent",
                                  groups="base.group_user,helpdesk_mgmt.group_helpdesk_user")
        cls.Stage = cls.env["helpdesk.ticket.stage"]
        cls.open_stage = cls.Stage.create({"name": "FQ ouvert", "fold": False, "sequence": 1})
        cls.done_stage = cls.Stage.create({"name": "FQ résolu", "fold": True, "closed": True,
                                           "sequence": 90})
        cls.done_again = cls.Stage.create({"name": "FQ archivé", "fold": True, "closed": True,
                                           "sequence": 91})
        cls.Txn = cls.env["bf.gamification.xp.transaction"].sudo()
        cls.rule = cls.env.ref("bf_gamification_helpdesk.xp_rule_ticket_resolve")
        cls.env["ir.config_parameter"].sudo().set_param("bf_gamification.gamification_enabled", "True")

    def _ticket(self, **vals):
        values = {"name": "FQ imprimante", "description": "<p>Bourrage</p>",
                  "stage_id": self.open_stage.id, "user_id": self.agent.id}
        values.update(vals)
        return self.env["helpdesk.ticket"].create(values)

    def _txns(self, ticket):
        return self.Txn.search([("reference", "=", "helpdesk.ticket,%s" % ticket.id)])

    # ------------------------------------------------------------------
    # Ce qui a déménagé
    # ------------------------------------------------------------------

    def test_the_five_records_belong_to_the_bridge_and_only_to_it(self):
        Data = self.env["ir.model.data"].sudo()
        for name, model in MOVED:
            record = self.env.ref("bf_gamification_helpdesk.%s" % name)
            self.assertEqual(record._name, model)
            xmlids = Data.search([("model", "=", model), ("res_id", "=", record.id)])
            self.assertEqual(xmlids.mapped("module"), ["bf_gamification_helpdesk"], name)
            self.assertFalse(Data.search([("module", "=", "bf_gamification"), ("name", "=", name)]),
                             "%s : un identifiant est resté au cœur" % name)
            self.assertEqual(len(self.env[model].with_context(active_test=False).search(
                [("name", "=", record.name)])), 1, "%s en double" % name)

    def test_the_shipped_catalogue_pays_the_tickets(self):
        self.assertEqual((self.rule.source, self.rule.trigger, self.rule.xp_amount),
                         ("helpdesk", "complete", 5))
        challenge = self.env.ref("bf_gamification_helpdesk.challenge_resolve_ticket")
        self.assertEqual((challenge.source, challenge.model_name), ("helpdesk", "helpdesk.ticket"))
        for name in ("badge_first_ticket", "badge_10_tickets", "badge_25_tickets"):
            badge = self.env.ref("bf_gamification_helpdesk.%s" % name)
            self.assertEqual(badge.condition_model, "helpdesk.ticket")
            self.assertEqual(badge.category_id, self.env.ref("bf_gamification.badge_cat_teamwork"))

    def test_the_core_no_longer_depends_on_the_helpdesk(self):
        core = odoo_module.get_manifest("bf_gamification")
        self.assertNotIn("helpdesk_mgmt", core["depends"])
        bridge = odoo_module.get_manifest("bf_gamification_helpdesk")
        self.assertEqual(bridge["license"], "AGPL-3")
        self.assertTrue(bridge["auto_install"])
        self.assertEqual(set(bridge["depends"]), {"bf_gamification", "helpdesk_mgmt"})
        # Chargées par la clé `data`, les fiches le seraient en mode init à un `-i` : réécrites.
        self.assertFalse(bridge.get("data"), "règle, badges et défi passent par le crochet")
        self.assertEqual((bridge.get("pre_init_hook"), bridge.get("uninstall_hook")),
                         ("_pre_init_take_over", "_uninstall_give_back"))

    # ------------------------------------------------------------------
    # Chargement des données par le crochet
    # ------------------------------------------------------------------

    def test_loading_the_data_keeps_what_a_manager_changed(self):
        # Base migrée : les fiches existent sous l'identifiant du pont, un gestionnaire en
        # a changé une ; le chargement du crochet ne la réécrit pas.
        challenge = self.env.ref("bf_gamification_helpdesk.challenge_resolve_ticket")
        self.rule.write({"xp_amount": 7, "name": "Ticket fermé"})
        challenge.write({"xp_reward": 3})
        _load_bridge_data(self.env)
        self.assertEqual((self.rule.xp_amount, self.rule.name), (7, "Ticket fermé"))
        self.assertEqual(challenge.xp_reward, 3)
        self.test_the_five_records_belong_to_the_bridge_and_only_to_it()

    def test_loading_the_data_creates_what_is_missing(self):
        # Base neuve : aucune des fiches n'existe ; le crochet les crée sous l'identifiant
        # du pont, avec les valeurs du XML.
        Data = self.env["ir.model.data"].sudo()
        Badge = self.env["bf.gamification.badge"].with_context(active_test=False)
        domain = [("module", "=", "bf_gamification_helpdesk"), ("name", "=", "badge_25_tickets")]
        old = self.env.ref("bf_gamification_helpdesk.badge_25_tickets")
        old.unlink()
        self.assertFalse(Data.search(domain))
        self.assertFalse(Badge.search([("name", "=", "Renard Serviable")]))
        _load_bridge_data(self.env)
        xmlid = Data.search(domain)
        self.assertEqual(len(xmlid), 1)
        self.assertTrue(xmlid.noupdate, "créée noupdate : une montée ne la remet pas")
        created = Badge.search([("name", "=", "Renard Serviable")])
        self.assertEqual(created.ids, [xmlid.res_id], "une seule, celle de l'identifiant")
        self.assertEqual((created.condition_threshold, created.xp_reward, created.condition_model),
                         (25, 50, "helpdesk.ticket"))

    # ------------------------------------------------------------------
    # L'XP d'un ticket résolu
    # ------------------------------------------------------------------

    def test_resolving_a_ticket_pays_its_assignee_once(self):
        ticket = self._ticket()
        self.assertFalse(self._txns(ticket))
        ticket.stage_id = self.done_stage
        txn = self._txns(ticket)
        self.assertEqual(len(txn), 1)
        self.assertEqual((txn.user_id, txn.source, txn.xp_amount),
                         (self.agent, "helpdesk", self.rule.xp_amount))
        # D'une étape repliée à une autre : pas une deuxième résolution.
        ticket.stage_id = self.done_again
        self.assertEqual(len(self._txns(ticket)), 1)

    def test_no_xp_for_a_ticket_that_stays_open_or_when_fox_quest_is_off(self):
        ticket = self._ticket()
        ticket.name = "FQ imprimante (suite)"
        self.assertFalse(self._txns(ticket))
        self.env["ir.config_parameter"].sudo().set_param("bf_gamification.gamification_enabled", "False")
        ticket.stage_id = self.done_stage
        self.assertFalse(self._txns(ticket))

    def test_an_archived_rule_pays_nothing(self):
        self.rule.active = False
        ticket = self._ticket()
        ticket.stage_id = self.done_stage
        self.assertFalse(self._txns(ticket))

    # ------------------------------------------------------------------
    # Badges : le pont rend helpdesk.ticket permis
    # ------------------------------------------------------------------

    def test_ticket_badges_count_resolved_tickets(self):
        Badge = self.env["bf.gamification.badge"]
        self.assertIn("helpdesk.ticket", Badge._bf_allowed_condition_models())
        badge = self.env.ref("bf_gamification_helpdesk.badge_first_ticket")
        before = badge._get_user_progress(self.agent)
        self.assertEqual((before["current"], before["earned"]), (0, False))
        self._ticket().stage_id = self.done_stage
        earned = self.env["bf.gamification.user.badge"].search(
            [("user_id", "=", self.agent.id), ("badge_id", "=", badge.id)])
        self.assertEqual(len(earned), 1, "le premier ticket résolu donne le Dépanneur")

    # ------------------------------------------------------------------
    # Rattrapage
    # ------------------------------------------------------------------

    def test_backfill_catches_up_tickets_only_and_never_twice(self):
        ticket = self._ticket()
        # Résolu sans passer par write (créé replié) : le direct ne l'a pas payé.
        resolved = self._ticket(name="FQ créé résolu", stage_id=self.done_stage.id)
        self.assertFalse(self._txns(resolved))
        # Une fiche du cœur à rattraper : un message de l'agent sans sa transaction.
        self.env.ref("bf_gamification.xp_rule_message").write({"active": True, "xp_amount": 1})
        message = self.env["res.partner"].create({"name": "FQ fiche"}).message_post(
            body="Une note", message_type="comment", subtype_xmlid="mail.mt_note",
            author_id=self.agent.partner_id.id)
        message_ref = "mail.message,%s" % message.id
        self.Txn.search([("reference", "=", message_ref)]).unlink()
        Profile = self.env["bf.gamification.profile"]
        Profile._backfill_recent_xp(hours=1, extensions_only=True)
        txn = self._txns(resolved)
        self.assertEqual(len(txn), 1)
        self.assertIn("(rétroactif)", txn.description)
        self.assertFalse(txn.from_request, "un rattrapage n'est jamais un geste")
        self.assertFalse(self._txns(ticket), "un ticket ouvert n'est pas rattrapé")
        self.assertFalse(self.Txn.search([("reference", "=", message_ref)]),
                         "extensions_only ne rejoue pas les sources du cœur")
        Profile._backfill_recent_xp(hours=1, extensions_only=True)
        self.assertEqual(len(self._txns(resolved)), 1, "rattrapé une seule fois")

    def _resolved_hours_ago(self, name, hours):
        """Un ticket résolu sans passer par write (le direct ne l'a pas payé), touché il y a
        ``hours`` heures."""
        ticket = self._ticket(name=name, stage_id=self.done_stage.id)
        # Vider d'abord : une écriture en attente reposerait `write_date` à maintenant.
        self.env.flush_all()
        self.env.cr.execute("UPDATE helpdesk_ticket SET write_date = %s WHERE id = %s",
                            (fields.Datetime.now() - timedelta(hours=hours), ticket.id))
        ticket.invalidate_recordset(["write_date"])
        return ticket

    def _mark_moved(self, value):
        self.env["ir.config_parameter"].sudo().set_param(MIGRATED_KEY, value)

    def _marker(self):
        self.env.cr.execute("SELECT value FROM ir_config_parameter WHERE key = %s",
                            (MIGRATED_KEY,))
        row = self.env.cr.fetchone()
        return row and row[0]

    def _hours_ago(self, hours):
        return (fields.Datetime.now() - timedelta(hours=hours)).strftime(MIGRATED_FORMAT)

    def test_after_the_move_only_tickets_since_the_move_are_caught_up(self):
        # Avant le déménagement, le cœur payait en direct : ce qu'il a laissé de côté le
        # reste. Après, plus rien ne payait : le pont rattrape.
        before = self._resolved_hours_ago("FQ avant", 3)
        after = self._resolved_hours_ago("FQ après", 1)
        self._mark_moved(self._hours_ago(2))
        _post_init_backfill(self.env)
        self.assertFalse(self._txns(before), "résolu avant le déménagement : pas rattrapé")
        self.assertEqual(len(self._txns(after)), 1, "résolu après : rattrapé")
        self.assertFalse(self._marker(), "le marqueur ne sert qu'une fois")
        _post_init_backfill(self.env)
        self.assertEqual(len(self._txns(before)), 1, "installation neuve : 96 h")
        self.assertEqual(len(self._txns(after)), 1)

    def test_an_old_move_is_caught_up_on_96_hours_at_most(self):
        too_old = self._resolved_hours_ago("FQ trop ancien", 100)
        recent = self._resolved_hours_ago("FQ récent", 90)
        self._mark_moved(self._hours_ago(200))
        _post_init_backfill(self.env)
        self.assertFalse(self._txns(too_old))
        self.assertEqual(len(self._txns(recent)), 1)

    def test_a_move_in_the_future_or_an_unreadable_marker_catches_up_nothing(self):
        resolved = self._resolved_hours_ago("FQ marqueur", 0)
        self._mark_moved(self._hours_ago(-1))
        _post_init_backfill(self.env)
        self.assertFalse(self._txns(resolved), "0 h écoulée : rien")
        self.assertFalse(self._marker())
        self._mark_moved("1")
        with self.assertLogs("odoo.addons.bf_gamification_helpdesk", "WARNING") as logs:
            _post_init_backfill(self.env)
        self.assertIn("illisible", logs.output[0])
        self.assertFalse(self._txns(resolved), "illisible : rien")
        self.assertFalse(self._marker(), "illisible : retiré quand même")

    # ------------------------------------------------------------------
    # Pré-migration du cœur (18.0.3.3.0)
    # ------------------------------------------------------------------

    def _pre_migration(self):
        path = os.path.join(odoo_module.get_module_path("bf_gamification"),
                            "migrations", "18.0.3.3.0", "pre-migrate.py")
        spec = importlib.util.spec_from_file_location("bf_gamification_pre_18_0_3_3_0", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module.migrate

    def _xmlids(self):
        self.env.cr.execute(
            "SELECT module, name, res_id FROM ir_model_data WHERE name IN %s"
            " AND module IN ('bf_gamification', 'bf_gamification_helpdesk') ORDER BY name",
            (tuple(name for name, _model in MOVED),))
        return self.env.cr.fetchall()

    def _noupdates(self):
        return {noupdate for (noupdate,) in self._rows(
            "SELECT noupdate FROM ir_model_data WHERE name IN %s"
            " AND module IN ('bf_gamification', 'bf_gamification_helpdesk')")}

    def _rows(self, query):
        self.env.cr.execute(query, (tuple(name for name, _model in MOVED),))
        return self.env.cr.fetchall()

    def _back_to_the_core(self):
        """L'état d'avant la 18.0.3.3.0 : les cinq identifiants au cœur, sans marqueur.
        `noupdate = false` : le pire cas, que chaque déménagement doit corriger."""
        self.env.cr.execute(
            "UPDATE ir_model_data SET module = 'bf_gamification', noupdate = false"
            " WHERE module = 'bf_gamification_helpdesk' AND name IN %s",
            (tuple(name for name, _model in MOVED),))
        self.env.cr.execute("DELETE FROM ir_config_parameter WHERE key = %s", (MIGRATED_KEY,))
        self.env.invalidate_all()
        self.addCleanup(self.env.registry.clear_cache)

    def test_the_pre_migration_moves_the_five_ids_once_and_dates_the_move(self):
        migrate = self._pre_migration()
        res_ids = {name: res_id for _module, name, res_id in self._xmlids()}
        self.assertEqual(len(res_ids), 5)
        self._back_to_the_core()
        self.assertEqual({module for module, _name, _res in self._xmlids()}, {"bf_gamification"})
        migrate(self.env.cr, "18.0.3.2.4")
        marker = self._marker()
        migrate(self.env.cr, "18.0.3.2.4")
        rows = self._xmlids()
        self.assertEqual(len(rows), 5, "aucun doublon d'identifiant")
        self.assertEqual({module for module, _name, _res in rows}, {"bf_gamification_helpdesk"})
        self.assertEqual({name: res_id for _module, name, res_id in rows}, res_ids,
                         "les mêmes fiches")
        self.assertEqual(self._noupdates(), {True}, "noupdate forcé, même parti de false")
        self.assertTrue(marker, "marqueur posé")
        self.assertEqual(self._marker(), marker, "une passe reprise garde l'heure de la première")
        moved_at = datetime.strptime(marker, MIGRATED_FORMAT)
        self.assertLess(abs((fields.Datetime.now() - moved_at).total_seconds()), 3600,
                        "l'heure UTC du déménagement")

    def test_the_pre_migration_does_nothing_on_a_fresh_install(self):
        migrate = self._pre_migration()
        self._back_to_the_core()
        migrate(self.env.cr, None)
        self.assertEqual({module for module, _name, _res in self._xmlids()}, {"bf_gamification"})
        self.assertFalse(self._marker())

    # ------------------------------------------------------------------
    # Crochets d'installation et de désinstallation
    # ------------------------------------------------------------------

    def _count_by_name(self):
        counts = {}
        for name, model in MOVED:
            record = self.env.ref("bf_gamification.%s" % name, raise_if_not_found=False) \
                or self.env.ref("bf_gamification_helpdesk.%s" % name)
            counts[name] = len(self.env[model].with_context(active_test=False).search(
                [("name", "=", record.name)]))
        return counts

    def test_pre_init_takes_over_the_ids_left_in_the_core(self):
        # Le pont installé AVANT la montée du cœur : les cinq identifiants sont encore au
        # cœur ; sans le crochet, le chargement des données créerait cinq doublons.
        res_ids = {name: res_id for _module, name, res_id in self._xmlids()}
        self._back_to_the_core()
        _pre_init_take_over(self.env)
        marker = self._marker()
        _pre_init_take_over(self.env)
        _load_bridge_data(self.env)
        rows = self._xmlids()
        self.assertEqual({module for module, _name, _res in rows}, {"bf_gamification_helpdesk"})
        self.assertEqual({name: res_id for _module, name, res_id in rows}, res_ids,
                         "les mêmes fiches, aucun doublon d'identifiant")
        self.assertEqual(set(self._count_by_name().values()), {1}, "aucune fiche en double")
        self.assertEqual(self._noupdates(), {True}, "noupdate forcé, même parti de false")
        self.assertTrue(marker, "déménagement daté")
        self.assertEqual(self._marker(), marker, "rejoué, il garde l'heure de la première passe")
        datetime.strptime(marker, MIGRATED_FORMAT)

    def test_pre_init_on_a_migrated_base_moves_nothing_and_dates_nothing(self):
        before = self._xmlids()
        _pre_init_take_over(self.env)
        self.assertEqual(self._xmlids(), before)
        self.assertFalse(self._marker(), "rien déplacé : pas de marqueur")

    def test_uninstall_gives_the_ids_back_and_reinstall_takes_them_again(self):
        badge = self.env.ref("bf_gamification_helpdesk.badge_first_ticket")
        ticket = self._ticket()
        ticket.stage_id = self.done_stage
        UserBadge = self.env["bf.gamification.user.badge"]
        earned = UserBadge.search([("badge_id", "=", badge.id)])
        self.assertIn(self.agent, earned.user_id)
        txns = self.Txn.search([("source", "=", "helpdesk")])
        res_ids = {name: res_id for _module, name, res_id in self._xmlids()}
        # Une ligne d'origine `noupdate = false` : rendue au cœur, elle doit être true, sinon
        # la prochaine montée du cœur supprimerait sa fiche (`_process_end`).
        self.env.cr.execute("UPDATE ir_model_data SET noupdate = false"
                            " WHERE module = 'bf_gamification_helpdesk' AND name = 'badge_10_tickets'")
        _uninstall_give_back(self.env)
        rows = self._xmlids()
        self.assertEqual({module for module, _name, _res in rows}, {"bf_gamification"})
        self.assertEqual({name: res_id for _module, name, res_id in rows}, res_ids)
        self.assertEqual(self._noupdates(), {True})
        # Ce qu'Odoo fait ensuite : supprimer les données du pont. Les cinq n'en sont plus.
        self.env["ir.model.data"]._module_data_uninstall(["bf_gamification_helpdesk"])
        self.env.invalidate_all()
        self.addCleanup(self.env.registry.clear_cache)
        for name, model in MOVED:
            self.assertTrue(self.env[model].browse(res_ids[name]).exists(), "%s supprimée" % name)
        self.assertEqual(UserBadge.search([("badge_id", "=", badge.id)]), earned,
                         "badges obtenus intacts")
        self.assertEqual(self.Txn.search([("source", "=", "helpdesk")]), txns, "journal intact")
        # Réinstallation : le pont reprend les mêmes fiches, sans doublon.
        _pre_init_take_over(self.env)
        _load_bridge_data(self.env)
        rows = self._xmlids()
        self.assertEqual({module for module, _name, _res in rows}, {"bf_gamification_helpdesk"})
        self.assertEqual({name: res_id for _module, name, res_id in rows}, res_ids)
        self.assertEqual(set(self._count_by_name().values()), {1}, "aucune fiche en double")
        self.assertEqual(self._noupdates(), {True})
        self.assertEqual(UserBadge.search([("badge_id", "=", badge.id)]), earned)

    def test_uninstall_never_overwrites_an_id_already_in_the_core(self):
        Data = self.env["ir.model.data"].sudo()
        rule_xmlid = Data.search([("module", "=", "bf_gamification_helpdesk"),
                                  ("name", "=", "xp_rule_ticket_resolve")])
        stray = self.env["bf.gamification.xp.rule"].create(
            {"name": "FQ égarée", "source": "helpdesk", "trigger": "create", "xp_amount": 0})
        Data.create({"module": "bf_gamification", "name": "xp_rule_ticket_resolve",
                     "model": "bf.gamification.xp.rule", "res_id": stray.id, "noupdate": True})
        _uninstall_give_back(self.env)
        core = Data.search([("module", "=", "bf_gamification"), ("name", "=", "xp_rule_ticket_resolve")])
        self.assertEqual(core.res_id, stray.id, "la ligne déjà au cœur gagne")
        self.assertEqual(rule_xmlid.module, "bf_gamification_helpdesk", "l'autre reste au pont")
        self.assertEqual(len(self._xmlids()), 6)

    def test_backfill_window_is_respected(self):
        old = self._ticket(name="FQ ancien", stage_id=self.done_stage.id)
        self.env.cr.execute("UPDATE helpdesk_ticket SET write_date = %s WHERE id = %s",
                            (fields.Datetime.now() - timedelta(days=10), old.id))
        old.invalidate_recordset(["write_date"])
        self.env["bf.gamification.profile"]._backfill_recent_xp(hours=96, extensions_only=True)
        self.assertFalse(self._txns(old))

    # ------------------------------------------------------------------
    # Défi du jour
    # ------------------------------------------------------------------

    def test_the_ticket_challenge_is_offered_only_while_the_rule_pays(self):
        Profile = self.env["bf.gamification.profile"]
        challenge = self.env.ref("bf_gamification_helpdesk.challenge_resolve_ticket")
        self.assertIn(challenge, Profile._bf_challenge_pool(self.agent))
        self.rule.active = False
        self.assertNotIn(challenge, Profile._bf_challenge_pool(self.agent))
