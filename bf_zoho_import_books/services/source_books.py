# -*- coding: utf-8 -*-
"""Lecture d'une sauvegarde Zoho Books (Paramètres → Developer Space → Data
Backup).

🔴 Les classeurs sont des `.xls` BINAIRES (CDFV2), pas du texte : lus avec
xlrd. Les dates y sont des SÉRIES Excel (44592.0), converties ici une fois pour
toutes. Les noms de fichiers suivent la langue de l'organisation (« Facture »,
« Plan_comptable ») ; les en-têtes de colonnes, eux, sont en ANGLAIS.
"""
import csv
import io
from datetime import date, datetime

from odoo.addons.bf_zoho_import.services.source import SourceError, ZipSource, norm

try:
    import xlrd
except ImportError:  # pragma: no cover
    xlrd = None

#: module canonique → noms de fichier possibles (sans extension). Le français
#: est mesuré sur une vraie sauvegarde ; l'anglais suit les libellés de Zoho
#: (non éprouvé sur une vraie sauvegarde anglaise).
FICHIERS = {
    "accounts": ["Plan_comptable", "Chart_of_Accounts"],
    "taxes": ["Taxe", "Tax"],
    "tax_groups": ["Groupe_de_taxes", "Tax_Group"],
    "contacts": ["Contacts", "Contact"],
    "contact_persons": ["Personnes_à_contacter", "Contact_Persons"],
    "vendor_persons": ["Personnes_à_contacter_auprès_du_fournisseur", "Vendor_Contact_Persons"],
    "items": ["Article", "Item"],
    "invoices": ["Facture", "Invoice"],
    "credit_notes": ["Facture_d'avoir", "Credit_Note"],
    "bills": ["Facture_fournisseur", "Bill"],
    "vendor_credits": ["Avoirs_fournisseur", "Vendor_Credits"],
    "customer_payments": ["Paiement_de_client", "Customer_Payment"],
    "vendor_payments": ["Paiement_de_fournisseur", "Vendor_Payment"],
    "expenses": ["Dépenses", "Expense"],
    "journals": ["Journal"],
}


def valeur(cellule, mode):
    """Cellule xlrd → str, float ou date."""
    if cellule.ctype == xlrd.XL_CELL_DATE:
        return datetime(*xlrd.xldate_as_tuple(cellule.value, mode))
    if cellule.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
        return ""
    return cellule.value


def jour(v, mode=0):
    """Date de Books : série Excel, `datetime`, ou texte ISO → `date`."""
    if v in ("", None):
        return False
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    if isinstance(v, (int, float)):
        return datetime(*xlrd.xldate_as_tuple(float(v), mode)).date()
    texte = str(v).strip()
    for fmt in ("%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%d/%m/%Y", "%m/%d/%Y"):
        try:
            return datetime.strptime(texte[:19], fmt).date()
        except ValueError:
            continue
    try:
        return datetime(*xlrd.xldate_as_tuple(float(texte), mode)).date()
    except (ValueError, TypeError):
        return False


def ident(v):
    """Identifiant, code ou numéro de Books en texte. Une cellule numérique
    rendrait « 1001.0 » : un entier s'écrit sans décimale."""
    if v in ("", None):
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def nombre(v):
    if v in ("", None):
        return 0.0
    if isinstance(v, (int, float)):
        return float(v)
    texte = str(v).strip().replace("\u00a0", "").replace(" ", "").rstrip("%")
    if "," in texte and "." not in texte:
        texte = texte.replace(",", ".")
    try:
        return float(texte)
    except ValueError:
        return 0.0


class BooksBackupSource(ZipSource):
    def __init__(self, data):
        if xlrd is None:
            raise SourceError("The Python library xlrd is required to read Zoho Books backups.")
        super().__init__(data)
        self.membres = {}
        for info in self._membres():
            base = self._base(info.filename)
            stem, _point, ext = base.rpartition(".")
            if ext.lower() in ("xls", "xlsx", "csv") and stem:
                self.membres[norm(stem)] = (stem, ext.lower(), info.filename)
        if not any(norm(n) in self.membres for noms in FICHIERS.values() for n in noms):
            raise SourceError(
                "No Zoho Books data found: expected workbooks such as Invoice.xls or "
                "Facture.xls. Use Settings > Developer Space > Data Backup in Zoho Books.")
        self.datemode = 0

    def _trouver(self, module):
        for nom in FICHIERS.get(module, [module]):
            m = self.membres.get(norm(nom))
            if m:
                return m
        return None

    def modules(self):
        connus = {norm(n) for noms in FICHIERS.values() for n in noms}
        res = {}
        for cle, (stem, _ext, _nom) in self.membres.items():
            canon = next((m for m, noms in FICHIERS.items() if cle in {norm(n) for n in noms}), None)
            res[canon or stem] = len(self.rows(canon or stem)) if canon else self._compter(stem)
        return res

    def _compter(self, stem):
        m = self.membres.get(norm(stem))
        return len(self._lire(*m)) if m else 0

    def rows(self, module):
        if module in self._cache:
            return self._cache[module]
        m = self._trouver(module)
        self._cache[module] = self._lire(*m) if m else []
        return self._cache[module]

    def _lire(self, stem, ext, nom):
        data = self.zip.read(nom)
        if ext == "csv":
            return list(csv.DictReader(io.StringIO(data.decode("utf-8-sig", "replace"), newline="")))
        if ext == "xlsx":
            import openpyxl
            wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
            it = wb.worksheets[0].iter_rows(values_only=True)
            entetes = [str(h or "") for h in next(it, [])]
            return [{h: ("" if v is None else v) for h, v in zip(entetes, r)} for r in it]
        try:
            wb = xlrd.open_workbook(file_contents=data)
        except xlrd.XLRDError as exc:
            raise SourceError("%s: unreadable workbook (%s)." % (stem, exc)) from exc
        self.datemode = wb.datemode
        sh = wb.sheet_by_index(0)
        if not sh.nrows:
            return []
        entetes = [str(sh.cell_value(0, c)).strip() for c in range(sh.ncols)]
        return [{entetes[c]: valeur(sh.cell(r, c), wb.datemode) for c in range(sh.ncols)}
                for r in range(1, sh.nrows)]
