"""Un propriétaire rattaché à une société archivée.

La réconciliation IMAP d'un module de courriel lit sous active_test=False ; company_ids rendait
alors aussi la société archivée, qu'Odoo refuse dans allowed_company_ids
(« Access to unauthorized or invalid companies »), et le courriel n'était jamais ingéré.
"""
from odoo.tests import new_test_user, tagged

from .common import WorkCategoryCase


@tagged("post_install", "-at_install")
class TestSocieteArchivee(WorkCategoryCase):

    def test_proprietaire_avec_societe_archivee(self):
        Company = self.env["res.company"]
        principale = self.env.company
        archivee = Company.create({"name": "WC société archivée"})
        owner = new_test_user(self.env, login="wc.archivee@essai.invalid",
                              groups="base.group_user,project.group_project_user",
                              company_id=principale.id, company_ids=[(6, 0, (principale | archivee).ids)])
        archivee.active = False
        lecteur = self.env["project.task"].with_context(active_test=False)
        # Le piège : sous active_test=False, la société archivée revient.
        self.assertIn(archivee, owner.with_context(active_test=False).company_ids)
        projet = self.project_client.with_context(active_test=False)
        lisibles = lecteur._bf_work_category_readable(projet, owner.with_context(active_test=False))
        self.assertEqual(lisibles, projet)
