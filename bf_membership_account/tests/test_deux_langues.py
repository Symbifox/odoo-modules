"""Le module se lit dans les deux langues, et chaque texte dans la BONNE.

🔴 Les autres essais du module tournent en anglais : ils ne prouvent que la
SOURCE. On pourrait livrer un `fr_CA.po` vide, ou rendre le reçu d'un membre
francophone dans la langue de qui l'imprime, et ils passeraient tous. Ceux-ci
lisent le français rendu par la base, et chacun nomme le correctif qu'il garde :
- le reçu se rend dans la langue FIGÉE à sa délivrance (`lang`), duplicata compris ;
- une langue inactive retombe sur celle de l'association ;
- la ligne de facture suit la langue du contact facturé, pas celle de qui la crée ;
- les notes au registre suivent la langue de l'association (`_association_env`) ;
- la migration donne une langue française aux reçus d'avant, et rien sans elle ;
- le nom du fichier PDF suit la langue du reçu.

⚠️ « Usager en_US » se dit par le CONTEXTE (`with_context(lang=...)`), comme le
fait une requête : `with_user` seul ne change pas la langue de l'environnement.

🔴 La montée a déjà posé le fr_CA en base. On l'efface puis on
recharge le catalogue LIVRÉ, sinon un catalogue vide laisserait passer ces essais.
"""

import importlib.util

from odoo.modules.module import get_module_path
from odoo.tests import tagged
from odoo.tools.safe_eval import safe_eval, time
from odoo.tools.translate import code_translations

from .common import MembershipAccountCase

MODULE = "bf_membership_account"


@tagged("post_install", "-at_install", "bf_membership_account")
class TestDeuxLangues(MembershipAccountCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env["res.lang"]._activate_lang("fr_CA")
        cls.env["res.lang"]._activate_lang("en_US")
        gabarit = cls.env.ref(f"{MODULE}.report_membership_receipt_document")
        cls.env.cr.execute("UPDATE ir_ui_view SET arch_db = arch_db - 'fr_CA' WHERE id = %s", (gabarit.id,))
        cls.env.invalidate_all()
        cls.env["ir.module.module"]._load_module_terms([MODULE], ["fr_CA"], overwrite=True)
        cls.env.invalidate_all()
        cls.env.registry.clear_cache("templates")
        # Les messages du code se lisent dans le FICHIER du catalogue, pas en base.
        code_translations.python_translations.pop((MODULE, "fr_CA"), None)
        cls.alice.lang = "fr_CA"
        cls.bruno.lang = "en_US"

    # ------------------------------------------------------------------

    def _paid(self, partner):
        membership = self._membership(partner)
        self._pay(self._invoice(membership, user=self.agent), self._day(days=-2))
        return membership

    def _issue(self, membership, lang="en_US"):
        membership.with_user(self.agent).with_context(lang=lang).action_issue_receipt()
        return membership.receipt_ids.filtered(lambda r: r.state == "issued")

    def _render(self, receipt, lang="en_US"):
        """Le PDF, rendu par un usager dans `lang` (en essai, Odoo rend le HTML)."""
        report = self.env["ir.actions.report"].with_user(self.agent).with_context(lang=lang)
        html, _type = report._render_qweb_pdf(f"{MODULE}.report_membership_receipt", receipt.ids)
        self._commit_like()
        return html.decode() if isinstance(html, bytes) else html

    def _notes(self, membership):
        self._commit_like()
        return " ".join(str(m.body) for m in membership.message_ids)

    # ------------------------------------------------------------------
    # Le reçu
    # ------------------------------------------------------------------

    def test_le_recu_d_un_membre_francophone_reste_francais_meme_en_duplicata(self):
        receipt = self._issue(self._paid(self.alice))
        self.assertEqual(receipt.lang, "fr_CA", "La langue du membre, pas celle de l'usager en_US.")
        html = self._render(receipt)
        self.assertIn("Reçu officiel aux fins de l'impôt sur le revenu", html)
        self.assertNotIn("Official receipt for income tax purposes", html)
        self.assertNotIn("DUPLICATA", html)
        duplicata = self._render(receipt)
        self.assertEqual(receipt.delivery_count, 2)
        self.assertIn("DUPLICATA", duplicata, "Le duplicata dit ce que disait l'original, en français.")
        self.assertNotIn("DUPLICATE", duplicata)

    def test_le_recu_d_un_membre_anglophone_est_anglais(self):
        receipt = self._issue(self._paid(self.bruno), lang="fr_CA")
        self.assertEqual(receipt.lang, "en_US")
        html = self._render(receipt, lang="fr_CA")
        self.assertIn("Official receipt for income tax purposes", html)
        self.assertNotIn("Reçu officiel", html)

    def test_une_langue_inactive_retombe_sur_celle_de_l_association(self):
        inactive = self.env["res.lang"].with_context(active_test=False).search(
            [("active", "=", False), ("code", "not like", "fr%"), ("code", "not like", "en%")], limit=1)
        self.assertTrue(inactive, "aucune langue inactive : l'essai ne mesure rien")
        self.company.partner_id.lang = "fr_CA"
        membership = self._paid(self.bruno)
        # Le sélecteur refuse une langue inactive : on la pose comme une base l'aurait gardée.
        self.env.cr.execute("UPDATE res_partner SET lang = %s WHERE id = %s", (inactive.code, self.bruno.id))
        self.env.invalidate_all()
        self.assertEqual(self.bruno.lang, inactive.code)
        receipt = self._issue(membership)
        self.assertEqual(receipt.lang, "fr_CA", "La langue de l'association, ni l'inactive ni celle de l'usager.")

    # ------------------------------------------------------------------
    # La facture et les notes
    # ------------------------------------------------------------------

    def test_la_ligne_de_facture_suit_la_langue_du_contact_facture(self):
        francophone = self._membership(self.alice)
        francophone.with_user(self.agent).with_context(lang="en_US").action_create_invoice()
        self.assertEqual(francophone.invoice_id.invoice_line_ids.name, "Cotisation %s %s" % (
            self.type_person.with_context(lang="fr_CA").name, francophone.with_context(lang="fr_CA").period_label))
        anglophone = self._membership(self.bruno)
        anglophone.with_user(self.agent).with_context(lang="fr_CA").action_create_invoice()
        self.assertEqual(anglophone.invoice_id.invoice_line_ids.name, "Membership dues %s %s" % (
            self.type_person.with_context(lang="en_US").name, anglophone.with_context(lang="en_US").period_label))

    def test_les_notes_suivent_la_langue_de_l_association(self):
        self.company.partner_id.lang = "fr_CA"
        membership = self._membership(self.bruno)
        membership.with_user(self.agent).with_context(lang="en_US").action_create_invoice()
        notes = self._notes(membership)
        self.assertIn("Cotisation facturée : ", notes)
        self.assertNotIn("Fee invoiced", notes)
        self._pay(membership.invoice_id, self._day(days=-2))
        receipt = self._issue(membership)
        notes = self._notes(membership)
        self.assertIn("Reçu fiscal ", notes)
        self.assertIn(" préparé.", notes)
        self.assertIn(receipt.name, notes)
        self.assertNotIn("Tax receipt", notes)

    def test_la_note_de_delivrance_suit_la_langue_de_l_association(self):
        """Imprimer le reçu, l'original puis un duplicata, laisse une note au
        registre : dans la langue de l'association, pas de qui imprime."""
        self.company.partner_id.lang = "fr_CA"
        receipt = self._issue(self._paid(self.bruno))
        self._render(receipt)
        self._render(receipt)
        notes = self._notes(receipt)
        self.assertIn("Reçu délivré (original).", notes)
        self.assertIn("Duplicata délivré.", notes)
        self.assertNotIn("Duplicate issued", notes)

    def test_la_note_facture_plus_payee_suit_la_langue_de_l_association(self):
        """Le paiement d'une cotisation déjà reçue est remis en brouillon par la
        comptabilité (usager en_US) : la note qui demande d'annuler le reçu est
        dans la langue de l'association."""
        self.company.partner_id.lang = "fr_CA"
        membership = self._membership(self.bruno)
        payments = self._pay(self._invoice(membership, user=self.agent), self._day(days=-2))
        self._issue(membership)
        payments.with_user(self.accountant).with_context(lang="en_US").action_draft()
        self._commit_like()
        self.assertEqual(membership.payment_state, "to_pay")
        notes = self._notes(membership)
        self.assertIn("n'est plus payée", notes)
        self.assertNotIn("is no longer paid", notes)

    def test_un_recu_dans_une_langue_desactivee_se_reimprime(self):
        """La langue figée a été désactivée depuis : le duplicata sort dans une
        langue active de la même famille, au lieu de lever."""
        inactive = self.env["res.lang"].with_context(active_test=False).search(
            [("code", "=like", "fr\\_%"), ("active", "=", False)], limit=1)
        self.assertTrue(inactive, "Il faut une langue fr inactive en base.")
        receipt = self._issue(self._paid(self.alice))
        self.env.cr.execute("UPDATE bf_membership_receipt SET lang = %s WHERE id = %s", (inactive.code, receipt.id))
        self.env.invalidate_all()
        self.assertEqual(receipt._print_lang(), "fr_CA")
        html = self._render(receipt, lang="en_US")
        self.assertIn("Reçu officiel aux fins de l'impôt sur le revenu", html)

    def test_le_recu_francais_dit_cotisation_de_membre(self):
        """Le reçu et la ligne de facture ont chacun leur texte : « Cotisation
        de membre » sur le reçu, « Cotisation » sur la facture."""
        receipt = self._issue(self._paid(self.alice))
        html = self._render(receipt, lang="en_US")
        self.assertIn("Cotisation de membre", html)
        self.assertNotIn("Membership fee", html)
        anglais = self._render(self._issue(self._paid(self.bruno)), lang="fr_CA")
        self.assertIn("Membership fee", anglais)

    def test_le_recu_de_remplacement_garde_la_langue_du_recu_remplace(self):
        original = self._issue(self._paid(self.alice))
        self.assertEqual(original.lang, "fr_CA")
        self.alice.lang = "en_US"
        self.env["bf.membership.receipt.cancel"].with_user(self.agent).with_context(lang="en_US").create({
            "receipt_id": original.id, "reason": "Reçu perdu", "replace": True}).action_confirm()
        self._commit_like()
        self.assertEqual(original.replaced_by_ids.lang, "fr_CA")
        self.assertEqual(original.replaced_by_ids.lang_name, self.env["res.lang"]._lang_get("fr_CA").name)

    def test_le_remplacement_d_un_recu_dans_une_langue_desactivee_reste_dans_sa_famille(self):
        """Reçu figé dans une langue fr désactivée depuis, membre passé à
        l'anglais : le remplacement reste en français."""
        inactive = self.env["res.lang"].with_context(active_test=False).search(
            [("code", "=like", "fr\\_%"), ("active", "=", False)], limit=1)
        original = self._issue(self._paid(self.alice))
        self.env.cr.execute("UPDATE bf_membership_receipt SET lang = %s WHERE id = %s", (inactive.code, original.id))
        self.env.invalidate_all()
        self.alice.lang = "en_US"
        self.env["bf.membership.receipt.cancel"].with_user(self.agent).with_context(lang="en_US").create({
            "receipt_id": original.id, "reason": "Reçu perdu", "replace": True}).action_confirm()
        self._commit_like()
        self.assertEqual(original.replaced_by_ids.lang, "fr_CA")

    def test_l_origine_de_la_facture_suit_la_langue_du_contact_facture(self):
        """Un agent francophone facture un membre anglophone : l'origine dit la
        période en anglais, comme la ligne. Catégorie à période glissante : une
        période fixe (« 2026-2027 ») se dit pareil dans les deux langues."""
        membership = self._membership(self.bruno, self.type_review)
        anglais = membership.with_context(lang="en_US").period_label
        francais = membership.with_context(lang="fr_CA").period_label
        self.assertNotEqual(anglais, francais, "La période doit se dire autrement en français.")
        membership.with_user(self.agent).with_context(lang="fr_CA").action_create_invoice()
        self.assertIn(anglais, membership.invoice_id.invoice_origin)
        self.assertNotIn(francais, membership.invoice_id.invoice_origin)

    def test_l_article_la_sequence_et_l_origine_se_lisent_dans_la_bonne_langue(self):
        """L'article et la série de reçus se nomment dans la langue de
        l'association, traduits dans les autres ; l'origine de la facture
        suit la langue du contact facturé, comme sa ligne."""
        self.company.partner_id.lang = "fr_CA"
        self.env["ir.sequence"].sudo().search([("code", "=", "bf.membership.receipt"),
                                               ("company_id", "=", self.company.id)]).unlink()
        self.type_person.sudo().product_id = False
        membership = self._membership(self.bruno)
        membership.with_user(self.agent).with_context(lang="en_US").action_create_invoice()
        product = self.type_person.product_id
        self.assertTrue(product.with_context(lang="fr_CA").name.startswith("Cotisation : "),
                        product.with_context(lang="fr_CA").name)
        self.assertTrue(product.with_context(lang="en_US").name.startswith("Fee: "),
                        product.with_context(lang="en_US").name)
        origine = membership.invoice_id.invoice_origin
        self.assertIn(membership.with_context(lang="en_US").period_label, origine)
        self._pay(membership.invoice_id, self._day(days=-2))
        self._issue(membership, lang="en_US")
        sequence = self.env["ir.sequence"].sudo().search([("code", "=", "bf.membership.receipt"),
                                                          ("company_id", "=", self.company.id)])
        self.assertTrue(sequence.name.startswith("Reçus fiscaux de cotisation"), sequence.name)

    # ------------------------------------------------------------------
    # La migration et le nom du fichier
    # ------------------------------------------------------------------

    def _migration(self):
        chemin = f"{get_module_path(MODULE)}/migrations/18.0.1.1.0/post-recus_langue.py"
        spec = importlib.util.spec_from_file_location("bf_membership_account_post_migrate_18_0_1_1_0", chemin)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module.migrate

    def _sans_langue(self, receipt):
        self.env.cr.execute("UPDATE bf_membership_receipt SET lang = NULL WHERE id = %s", (receipt.id,))
        self.env.invalidate_all()
        self.assertFalse(receipt.lang)

    def test_la_migration_donne_le_francais_aux_recus_d_avant(self):
        # Les caches des langues ne survivent pas à l'essai : la transaction recule.
        self.addCleanup(self.env.registry.clear_cache)
        migrate = self._migration()
        receipt = self._issue(self._paid(self.bruno))
        self.assertEqual(receipt.lang, "en_US")
        self._sans_langue(receipt)
        migrate(self.env.cr, "18.0.1.0.2")
        self.env.invalidate_all()
        self.assertEqual(receipt.lang, "fr_CA")
        # Sans aucune langue française active, rien ne s'écrit.
        self._sans_langue(receipt)
        self.env.cr.execute("UPDATE res_lang SET active = false WHERE code LIKE %s", ("fr%",))
        migrate(self.env.cr, "18.0.1.0.2")
        self.env.invalidate_all()
        self.assertFalse(receipt.lang)

    def test_le_nom_du_fichier_suit_la_langue_du_recu(self):
        action = self.env.ref(f"{MODULE}.action_report_membership_receipt")
        francais = self._issue(self._paid(self.alice))
        anglais = self._issue(self._paid(self.bruno))
        self.assertEqual((francais.lang, anglais.lang), ("fr_CA", "en_US"))
        # Le champ est traduisible : l'expression se lit dans la langue de qui imprime,
        # et le nom suit le reçu quelle que soit cette langue.
        for lecteur in ("en_US", "fr_CA"):
            expression = action.with_context(lang=lecteur).print_report_name
            with self.subTest(lecteur=lecteur):
                nom_fr = safe_eval(expression, {"object": francais, "time": time})
                nom_en = safe_eval(expression, {"object": anglais, "time": time})
                self.assertEqual(nom_fr, "Reçu fiscal %s" % francais.name)
                self.assertEqual(nom_en, "Tax Receipt %s" % anglais.name)
