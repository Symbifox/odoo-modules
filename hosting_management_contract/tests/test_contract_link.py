from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestContractLink(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.partner = cls.env["res.partner"].create({"name": "Exemple Inc."})
        cls.contract = cls.env["contract.contract"].create({
            "name": "Contrat d'essai", "partner_id": cls.partner.id,
        })
        cls.software = cls.env["hosting.software"].create({
            "name": "Logiciel d'essai", "code": "essai-contrat",
        })

    def _service(self, **vals):
        Service = self.env["hosting.service"]
        base = Service.default_get(list(Service._fields))
        base.update({"name": "Service d'essai", "partner_id": self.partner.id,
                     "software_id": self.software.id})
        base.update(vals)
        return Service.create(base)

    def test_service_links_its_contract(self):
        service = self._service(contract_id=self.contract.id)
        self.assertEqual(service.contract_id, self.contract)
        action = service.action_view_contract()
        self.assertEqual(action["res_model"], "contract.contract")
        self.assertEqual(action["res_id"], self.contract.id)

    def test_no_contract_no_action(self):
        self.assertFalse(self._service().action_view_contract())

    def test_form_shows_the_contract_and_its_button(self):
        arch = self.env["hosting.service"].get_view(view_type="form")["arch"]
        self.assertIn('name="contract_id"', arch)
        self.assertIn('name="action_view_contract"', arch)

    def test_full_export_lists_the_contract_once(self):
        export = self.env.ref("hosting_management.export_hosting_service_full")
        lines = export.export_fields.filtered(lambda l: l.name == "contract_id/name")
        self.assertEqual(len(lines), 1)
