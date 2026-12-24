"""L'onglet « À facturer » du classeur liste les heures que les
factures validées ne couvrent pas encore, les plus anciennes couvertes d'abord.

Jusqu'à la 18.0.1.18.1, l'onglet parcourait les entrées de la plus ancienne à
la plus récente et s'arrêtait au premier crédit : il rendait les heures d'AVANT
la première facture, donc des heures déjà facturées dès qu'une facture suivait
d'autres heures."""
import io
import math
import re
from datetime import date, timedelta

from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged

try:
    import openpyxl
except ImportError:  # pragma: no cover
    openpyxl = None



def _cumuls(html):
    """La colonne du solde cumulatif (3e cellule des lignes datées) du PDF ou du
    portail. Seulement elle : les totaux des sommaires sont un autre calcul."""
    return re.findall(
        r'<td[^>]*>\d{4}-\d{2}-\d{2}</td>\s*<td class="[^"]*">[^<]*</td>\s*'
        r'<td class="[^"]*">([^<]*)</td>', html)


@tagged('post_install', '-at_install', 'bf_hour_bank')
class TestOngletAFacturer(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.client = cls.env['res.partner'].create({'name': 'Onglet Co', 'is_company': True})
        cls.projet = cls.env['project.project'].create({
            'name': 'Projet Onglet', 'allow_timesheets': True, 'partner_id': cls.client.id,
        })
        cls.tache = cls.env['project.task'].create({
            'name': 'Tâche Onglet', 'project_id': cls.projet.id,
        })
        cls.heures = cls.env['product.product'].create({
            'name': 'Heures onglet', 'type': 'service', 'list_price': 100.0,
        })
        cls.journal = cls.env['account.journal'].search(
            [('type', '=', 'sale'), ('company_id', '=', cls.env.company.id)], limit=1,
        )
        cls.employe = cls.env.ref('hr.employee_admin', raise_if_not_found=False) \
            or cls.env['hr.employee'].create({'name': 'Employé Onglet'})
        cls.today = date.today()

    def setUp(self):
        super().setUp()
        if not openpyxl:
            self.skipTest("openpyxl absent")
        self.banque = self.env['hour.bank.client'].create({
            'partner_id': self.client.id,
            'project_ids': [(6, 0, [self.projet.id])],
            'product_filter_mode': 'include',
            'filter_product_ids': [(6, 0, [self.heures.id])],
        })

    def _fdt(self, heures, jours, nom=None):
        return self.env['account.analytic.line'].create({
            'name': nom or 'FDT %s h' % heures,
            'date': self.today - timedelta(days=jours),
            'unit_amount': heures,
            'project_id': self.projet.id,
            'task_id': self.tache.id,
            'employee_id': self.employe.id,
        })

    def _facture(self, qty, jours, poster=True):
        move = self.env['account.move'].create({
            'move_type': 'out_invoice',
            'partner_id': self.client.id,
            'invoice_date': self.today - timedelta(days=jours),
            'journal_id': self.journal.id,
            'invoice_line_ids': [(0, 0, {
                'product_id': self.heures.id, 'quantity': qty, 'price_unit': 100.0,
            })],
        })
        if poster:
            move.action_post()
        return move

    def _onglet(self):
        """Lignes de l'onglet (sans l'en-tête ni le total), puis le total."""
        classeur = openpyxl.load_workbook(io.BytesIO(self.banque._generate_xlsx_binary()))
        feuille = classeur.worksheets[3]
        lignes = [tuple(c.value for c in r) for r in feuille.iter_rows(min_row=2)]
        *corps, total = lignes
        return corps, total[1]

    def test_deux_factures_solde_positif_onglet_vide(self):
        # Le cas du constat : tout est couvert, il ne reste rien à facturer.
        self._fdt(3.0, 60)
        self._facture(3.0, 50)
        self._fdt(2.0, 40)
        self._facture(4.0, 30)
        self.assertAlmostEqual(self.banque._get_report_data()['balance'], 2.0, places=2)
        corps, total = self._onglet()
        self.assertEqual(corps, [])
        self.assertAlmostEqual(total, 0.0, places=2)

    def test_heures_apres_la_derniere_facture(self):
        self._fdt(3.0, 60)
        self._facture(3.0, 50)
        self._fdt(1.5, 10, nom='Après la facture')
        corps, total = self._onglet()
        self.assertEqual(len(corps), 1)
        ligne = corps[0]
        self.assertEqual(ligne[0].date(), self.today - timedelta(days=10))
        self.assertAlmostEqual(ligne[1], -1.5, places=2)
        self.assertEqual(ligne[2], 'Après la facture')
        self.assertEqual(ligne[3], 'Projet Onglet')
        self.assertEqual(ligne[4], 'Tâche Onglet')
        self.assertAlmostEqual(total, -1.5, places=2)

    def test_facture_partielle_couvre_les_plus_anciennes(self):
        # La dernière facture ne couvre qu'une partie des heures : « depuis le
        # dernier crédit » oublierait le reste de la FDT d'avant (1 h).
        self._fdt(3.0, 60, nom='Ancienne')
        self._facture(2.0, 50)
        self._fdt(2.0, 40, nom='Récente')
        corps, total = self._onglet()
        self.assertEqual([r[2] for r in corps], ['Ancienne', 'Récente'])
        self.assertAlmostEqual(corps[0][1], -1.0, places=2)
        self.assertAlmostEqual(corps[1][1], -2.0, places=2)
        self.assertAlmostEqual(total, -3.0, places=2)

    def test_total_egal_au_solde_negatif(self):
        # Invariant : le total de l'onglet est le solde quand il est négatif.
        self._fdt(4.0, 90)
        self._facture(5.0, 80)
        self._fdt(2.5, 70)
        self._facture(1.0, 60)
        self._fdt(0.75, 20)
        solde = self.banque._get_report_data()['balance']
        self.assertLess(solde, 0)
        corps, total = self._onglet()
        self.assertAlmostEqual(total, solde, places=2)
        self.assertAlmostEqual(sum(r[1] for r in corps), solde, places=2)

    def test_brouillon_ne_couvre_pas(self):
        # Comme le solde : seule une facture validée couvre des heures.
        self._fdt(2.0, 30)
        self._facture(2.0, 20, poster=False)
        corps, total = self._onglet()
        self.assertEqual(len(corps), 1)
        self.assertAlmostEqual(total, -2.0, places=2)

    def test_solde_cumulatif_arrondi_jamais_moins_zero(self):
        # Une ligne qui retombe à −0,0033 h s'affichait « −0,00 » (PDF, portail).
        self._facture(1.0, 30)
        self._fdt(1.0033, 20)
        donnees = self.banque._get_report_data()
        cumul = donnees['entries'][0]['cumulative']
        self.assertEqual(cumul, 0.0)
        self.assertEqual(math.copysign(1.0, cumul), 1.0)
        # L'en-tête aussi : « Solde restant » ne dit pas « −0,00 » en rouge
        # au-dessus d'une ligne à « 0,00 ».
        self.assertEqual(math.copysign(1.0, donnees['balance_display']), 1.0)
        self.assertLess(donnees['balance'], 0)
        html = self.env['ir.actions.report']._render_qweb_html(
            'bf_hour_bank.report_hour_bank', self.banque.ids)[0].decode()
        en_tete = re.findall(r'hb-meta-value (balance-\w+)">\s*([^<]*?)\s*h\s*</div>', html)
        # Le PDF sort dans la langue du client : virgule ou point décimal.
        self.assertEqual([(c, v.replace(',', '.')) for c, v in en_tete],
                         [('balance-positive', '0.00')])
        self.assertEqual([c.replace(',', '.') for c in _cumuls(html)], ['0.00', '1.00'])
        # Et l'onglet : un reste de 0,0033 h n'est pas une ligne « −0,00 ».
        corps, total = self._onglet()
        self.assertEqual(corps, [])
        self.assertEqual(math.copysign(1.0, total), 1.0)

    def test_reste_minuscule_hors_de_l_onglet(self):
        # 0,00003 h non couvertes (relevé en production) : pas de ligne.
        self._facture(1.0, 30)
        self._fdt(1.00003, 20, nom='Presque couverte')
        self._fdt(0.5, 10, nom='Vraie')
        corps, total = self._onglet()
        self.assertEqual([r[2] for r in corps], ['Vraie'])
        self.assertAlmostEqual(total, -0.5, places=4)


@tagged('post_install', '-at_install', 'bf_hour_bank')
class TestPortailSoldeArrondi(HttpCase):

    def test_en_tete_du_portail_sans_moins_zero(self):
        # −0,0033 h de solde : l'en-tête du portail disait « -0.00 h » en rouge
        # au-dessus d'une dernière ligne à « 0.00 ».
        client = self.env['res.partner'].create({'name': 'Portail Onglet Co', 'is_company': True})
        portail = new_test_user(self.env, login='banc_hb_onglet', groups='base.group_portal',
                                password='banc_hb_onglet')
        portail.partner_id.parent_id = client
        projet = self.env['project.project'].create({
            'name': 'Projet Portail Onglet', 'partner_id': client.id, 'allow_timesheets': True})
        employe = self.env['hr.employee'].create({'name': 'Employé Portail Onglet'})
        banque = self.env['hour.bank.client'].create({
            'partner_id': client.id, 'project_ids': [(6, 0, projet.ids)],
            'threshold_mode': 'disabled', 'notify_internal_followers': False,
        })
        self.env['hour.bank.adjustment'].create({
            'hour_bank_id': banque.id, 'date': date.today() - timedelta(days=5),
            'hours': 1.0, 'description': 'Crédit'})
        self.env['account.analytic.line'].create({
            'name': 'travail', 'date': date.today(), 'unit_amount': 1.0033,
            'project_id': projet.id, 'employee_id': employe.id})
        self.assertLess(banque._get_report_data()['balance'], 0)
        self.authenticate('banc_hb_onglet', 'banc_hb_onglet')
        corps = self.url_open('/my/hour-banks/%s' % banque.id).text
        en_tete = re.findall(r'fs-2 fw-bold (text-\w+)">\s*([^<]*?)\s*h\s*</div>', corps)
        self.assertEqual(len(en_tete), 1)
        self.assertEqual(en_tete[0][0], 'text-success')
        self.assertNotIn('-', en_tete[0][1])
        self.assertTrue(all('-' not in c for c in _cumuls(corps)))
