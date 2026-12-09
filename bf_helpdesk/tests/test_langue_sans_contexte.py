"""Ce qui s'écrit sans langue au contexte se lit dans la langue de son lecteur.

Depuis la bascule de la source en anglais, les tables de code (raisons, échelle d'effort) sont
anglaises : la page publique du sondage les montrait telles quelles à un client francophone, et
la note au fil des agents écrivait « Reason: It took too long. ». Le cron des relances et la
réouverture sur réponse du client écrivaient le suivi de l'attente en anglais.
"""
import ast

from odoo.tests import TransactionCase, tagged
from odoo.tools import file_open

from .test_csat_v2 import CsatCommon


@tagged("post_install", "-at_install", "bf_helpdesk")
class TestLangueSansContexte(CsatCommon, TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._setup_csat()
        cls.env["ir.module.module"]._load_module_terms(["bf_helpdesk"], ["fr_CA"], overwrite=True)
        cls.team.csat_delay_hours = 0

    def test_la_note_au_fil_suit_la_langue_de_la_societe(self):
        ticket = self._closed_ticket()
        ticket.company_id.partner_id.lang = "fr_CA"
        csat = ticket.csat_ids.with_env(self.env(context={}))
        csat._record_answer("2", reason="slow", ces="2", comment="x")
        corps = " ".join(ticket.message_ids.mapped(lambda m: m.body or ""))
        self.assertIn("Le délai a été trop long", corps)
        self.assertNotIn("It took too long", corps)

    def test_les_travaux_sans_langue_fixent_la_leur(self):
        with file_open("bf_helpdesk/models/helpdesk_ticket.py") as f:
            arbre = ast.parse(f.read())
        for nom in ("_cron_waiting_reminders", "_bf_on_client_reply"):
            fonction = [n for n in ast.walk(arbre) if isinstance(n, ast.FunctionDef) and n.name == nom]
            self.assertEqual(len(fonction), 1, nom)
            source = ast.unparse(fonction[0])
            self.assertIn("if not self.env.lang:", source, nom)
            self.assertIn("get_lang(self.env).code", source, nom)


@tagged("post_install", "-at_install", "bf_helpdesk")
class TestLangueSansContextePage(CsatCommon, TransactionCase):
    """Les choix de la page publique, dans la langue du client. La page elle-même ne s'éprouve pas
    en HTTP sur toutes les bases (les essais de page du module y tombent déjà) : on éprouve la
    fonction qui lui fournit ses listes, sous une requête simulée dans une autre langue."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._setup_csat()
        cls.env["res.lang"]._activate_lang("en_US")
        cls.env["ir.module.module"]._load_module_terms(["bf_helpdesk"], ["fr_CA"], overwrite=True)
        cls.team.csat_delay_hours = 0

    def test_la_page_publique_montre_les_raisons_dans_la_langue_du_client(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        from odoo.addons.bf_helpdesk.controllers import csat as page
        from odoo.addons.bf_helpdesk.models.helpdesk_ticket_csat import REASONS_EN
        csat = self._closed_ticket().csat_ids
        # La requête simulée rend les VALEURS du gabarit : on lit ce que la page aurait affiché.
        requete = SimpleNamespace(env=self.env(context={"lang": "en_US"}), render=lambda gabarit, valeurs: valeurs)

        def raisons(lang):
            csat.ticket_id.client_lang = lang
            with patch.object(page, "request", requete):
                return dict(page.HelpdeskCsatController()._render(csat)["reasons"])
        self.assertEqual(raisons("fr_CA")["slow"], "Le délai a été trop long")
        self.assertEqual(raisons("en_US")["slow"], REASONS_EN["slow"])


@tagged("post_install", "-at_install", "bf_helpdesk")
class TestSuiviDansLaLangueDeLAgent(CsatCommon, TransactionCase):
    """Le suivi d'une note négative naît sur la page publique : dans la langue de l'agent."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._setup_csat()
        cls.env["res.lang"]._activate_lang("en_US")
        cls.env["ir.module.module"]._load_module_terms(["bf_helpdesk"], ["fr_CA"], overwrite=True)
        cls.team.csat_delay_hours = 0

    def test_le_suivi_suit_l_agent_et_non_la_session_du_client(self):
        self.agent.lang = "fr_CA"
        ticket = self._closed_ticket()
        csat = ticket.csat_ids.with_context(lang="en_US")
        csat._record_answer("2", reason="slow", ces="2", comment="x")
        self.assertEqual(csat.followup_activity_id.summary, "Suivi : satisfaction négative")
