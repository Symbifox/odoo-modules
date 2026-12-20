"""La section « Mandats sans mouvement » du digest."""
from datetime import date, timedelta

from odoo.tests import TransactionCase, new_test_user, tagged


@tagged("post_install", "-at_install")
class TestSectionMandatsSansMouvement(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.lecteur = new_test_user(
            cls.env, login="lecteur_digest_progression",
            groups="base.group_user,project.group_project_user")
        cls.config = cls.env["daily.digest.config"].create({
            "name": "Digest d'essai", "user_ids": [(6, 0, [cls.lecteur.id])],
        })
        cls.employe = cls.env["hr.employee"].create({
            "name": "Saisie digest", "user_id": cls.env.user.id,
            "company_id": cls.env.company.id,
        })

    def _mandat(self, nom, il_y_a, seuil=3):
        projet = self.env["project.project"].create({
            "name": nom, "allow_timesheets": True,
            "progression_stale_days": seuil,
        })
        self.env["project.task.type"].create({
            "name": f"Étape de {nom}", "progression_step_number": 1,
            "progression_client_visible": True, "project_ids": [(4, projet.id)],
        })
        self.env["account.analytic.line"].create({
            "name": "Travail", "project_id": projet.id,
            "employee_id": self.employe.id, "unit_amount": 1,
            "date": date.today() - timedelta(days=il_y_a),
        })
        # L'ouverture compte comme premier mouvement : antidater le mandat.
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE project_project SET create_date = now() - interval '60 days'"
            " WHERE id = %s", (projet.id,))
        projet.invalidate_recordset(["create_date"])
        return projet

    def _section(self, user=None):
        return self.config._render_progression_stale_section(user or self.lecteur)

    def test_le_mandat_immobile_paraît(self):
        self._mandat("Coupesag immobile", 5)
        self._mandat("Mandat qui bouge", 1)
        section = self._section()
        self.assertIn("Coupesag immobile", section)
        self.assertNotIn("Mandat qui bouge", section)
        self.assertIn("5", section)

    def test_le_nom_du_mandat_est_echappe(self):
        self._mandat("<script>alert(1)</script>Coupesag", 5)
        section = self._section()
        self.assertNotIn("<script>", section)
        self.assertIn("&lt;script&gt;", section)

    def test_rien_a_signaler_aucune_section(self):
        for projet in self.env["project.project"].search([]):
            projet.progression_dashboard_hidden = True
        self._mandat("Mandat qui bouge", 1)
        self.assertEqual(self._section(), "")

    def test_l_interrupteur_eteint_la_section(self):
        self._mandat("Coupesag immobile", 5)
        self.config.include_progression_stale = False
        self.assertEqual(self._section(), "")

    def test_un_lecteur_hors_projets_ne_voit_rien(self):
        self._mandat("Coupesag immobile", 5)
        interne = new_test_user(self.env, login="hors_projets_digest",
                                groups="base.group_user")
        self.assertNotIn("Coupesag immobile", self._section(interne))

    def test_la_section_est_dans_le_courriel(self):
        self._mandat("Coupesag immobile", 5)
        data = self.config._gather_digest_data(self.lecteur, tz_name="America/Toronto")
        html = self.config._generate_html(data, self.lecteur)
        self.assertIn("Coupesag immobile", html)
        debut = html.index("Coupesag immobile")
        self.assertLess(debut, html.index("<!-- Divider -->"))
        self.assertTrue(self.config._any_section_on(self.lecteur))


@tagged("post_install", "-at_install")
class TestCaseSurLeModele(TransactionCase):
    """La case est sur le formulaire du modèle de digest : on peut la décocher."""

    def test_la_case_est_sur_le_formulaire(self):
        arch = self.env["daily.digest.config"].get_views([(False, "form")])[
            "views"]["form"]["arch"]
        self.assertIn('name="include_progression_stale"', arch)
