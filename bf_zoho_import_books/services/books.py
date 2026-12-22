# -*- coding: utf-8 -*-
"""Moteur Zoho Books : plan comptable, contacts, articles, factures, avoirs,
factures fournisseurs, paiements, dépenses et écritures de journal.

Né d'un moteur d'importation éprouvé sur une vraie sauvegarde, avec ses
leçons, et ce qu'il ne tenait pas :

* **Les pièces arrivent en BROUILLON** : la personne qui tient les livres
  confirme. Un brouillon se corrige et se supprime, une pièce comptabilisée
  non. L'option « Comptabiliser » de l'importation fait l'inverse, pièce par
  pièce, et ne touche jamais une pièce que Books garde lui-même en brouillon
  (la majorité des factures fournisseurs d'une vraie sauvegarde, que l'ancien
  moteur avait toutes comptabilisées).
* **Une pièce déjà importée ne se réécrit pas.** Une sauvegarde Books est
  toujours complète : chaque passe re-présente tout l'historique. La passe
  reconnaît la pièce (lien, ou marque de l'ancien moteur, ou numéro) et la
  laisse telle quelle ; si son total a changé dans Books depuis, le relevé le
  dit.
* **Les tiers se rapprochent sans inventer** : le lien d'abord, puis le nom
  exact, puis la forme normalisée SEULEMENT si elle désigne une seule fiche
  (sur une base réelle, des centaines de raisons sociales se confondent une
  fois normalisées). Sinon la pièce est mise de côté et nommée. Créer une fiche
  n'arrive que si AUCUNE ne ressemble.
* **Un dépôt sur un compte qui n'est pas de la trésorerie** (« Remboursements
  des employés », une dette envers l'employé) est écarté, jamais rangé de
  force dans une banque.
* L'**ajustement** de Books vit au niveau de la facture, avec son PROPRE
  compte (sans lui, le montant part sur le mauvais compte).
* Un code de compte inventé pour un compte sans code se voit (`ZB` + fin de
  l'identifiant Books) et sa longueur se CALCULE : à 4 chiffres, plusieurs
  identifiants réels tombaient sur le même code.
* Les taxes ne sont jamais créées : elles se retrouvent parmi celles de la
  société, par composition (TPS 5 % + TVQ 9,975 % = le groupe de la société).
  Une taxe introuvable laisse la ligne sans taxe, et le relevé le dit.
"""
import re
import unicodedata
from collections import OrderedDict, defaultdict

from odoo import _, fields
from odoo.exceptions import UserError

from odoo.addons.bf_zoho_import.services.engine import Engine
from odoo.addons.bf_zoho_import.services.source import lignes, norm

from .source_books import BooksBackupSource, ident, jour, nombre

TYPES = {
    "accounts receivable": "asset_receivable",
    "accounts payable": "liability_payable",
    "bank": "asset_cash",
    "cash": "asset_cash",
    "payment clearing account": "asset_current",
    "other current asset": "asset_current",
    "other asset": "asset_non_current",
    "fixed asset": "asset_fixed",
    "stock": "asset_current",
    "input tax": "asset_current",
    "other current liability": "liability_current",
    "credit card": "liability_credit_card",
    "other liability": "liability_current",
    "non current liability": "liability_non_current",
    "long term liability": "liability_non_current",
    "output tax": "liability_current",
    "equity": "equity",
    "income": "income",
    "other income": "income_other",
    "expense": "expense",
    "other expense": "expense",
    "cost of goods sold": "expense_direct_cost",
}
TRESORERIE = {"bank", "cash"}
# Statuts de Books qu'on peut comptabiliser (normalisés). Tout autre statut
# (brouillon, en attente d'approbation, approuvé…) reste en brouillon.
A_COMPTABILISER = {"open", "sent", "viewed", "overdue", "partially paid", "partiallypaid", "paid",
                   "closed", "unpaid", "posted", "ouvert", "ouverte", "envoye", "envoyee",
                   "consulte", "consultee", "en retard", "en souffrance", "partiellement paye",
                   "partiellement payee", "paye", "payee", "ferme", "fermee", "impaye", "impayee"}
ANNULE = {"void", "annule", "annulee"}

A_ACCOUNTS = {
    "id": ["Account ID"], "name": ["Account Name"], "code": ["Account Code"],
    "description": ["Description"], "type": ["Account Type"], "status": ["Account Status"],
    "currency": ["Currency"],
}
A_TAXES = {"name": ["Tax Name"], "display": ["Tax Display Name"], "pct": ["Tax Percentage"]}
A_GROUPS = {"group": ["Tax Group Name"], "name": ["Tax Name"], "pct": ["Tax Percentage"]}
A_CONTACTS = {
    "id": ["Contact ID"], "display": ["Display Name"], "company": ["Company Name"],
    "first": ["First Name"], "last": ["Last Name"], "email": ["EmailID"], "phone": ["Phone"],
    "mobile": ["MobilePhone"], "website": ["Website"], "type": ["Contact Type"],
    "status": ["Status"], "vat": ["GST Registration Number", "Tax Registration Number", "TaxID"],
    "receivable": ["Accounts Receivable"], "payable": ["Accounts Payable"],
    "street": ["Billing Address"], "street2": ["Billing Street2"], "city": ["Billing City"],
    "state": ["Billing State"], "country": ["Billing Country"], "zip": ["Billing Code"],
    "notes": ["Notes"],
}
A_PERSONS = {
    "id": ["Contact Person ID", "ContactPerson ID"], "parent": ["Customer ID", "Vendor ID"],
    "first": ["First Name"], "last": ["Last Name"], "email": ["EmailID"], "phone": ["Phone"],
    "mobile": ["MobilePhone"], "title": ["Designation"],
}
A_ITEMS = {
    "id": ["Item ID"], "name": ["Item Name"], "sku": ["SKU"], "description": ["Description"],
    "rate": ["Rate"], "account": ["Account"], "account_code": ["Account Code"],
    "purchase_rate": ["Purchase Rate"], "purchase_account": ["Purchase Account"],
    "purchase_account_code": ["Purchase Account Code"], "type": ["Product Type"],
    "status": ["Status"],
}
# Pièces de vente et d'achat : mêmes clés, en-têtes propres à chaque classeur.
A_INVOICES = {
    "id": ["Invoice ID"], "number": ["Invoice Number"], "date": ["Invoice Date"],
    "due": ["Due Date"], "status": ["Invoice Status"], "partner_id": ["Customer ID"],
    "partner": ["Customer Name"], "currency": ["Currency Code"], "inclusive": ["Is Inclusive Tax"],
    "total": ["Total"], "adjustment": ["Adjustment"], "adj_label": ["Adjustment Description"],
    "adj_account": ["Adjustment Account"], "ref": ["PurchaseOrder"], "notes": ["Notes"],
    "entity_discount": ["Entity Discount Amount"], "shipping": ["Shipping Charge"],
    "shipping_account": ["Compte de frais d'expédition", "Shipping Charge Account"],
    "shipping_tax_pct": ["Shipping Charge Tax %"], "shipping_tax": ["Shipping Charge Tax Name"],
    "round_off": ["Round Off"], "receivable": ["Accounts Receivable"],
    # lignes
    "l_name": ["Item Name"], "l_desc": ["Item Desc"], "l_qty": ["Quantity"],
    "l_price": ["Item Price"], "l_disc_amount": ["Discount Amount"], "l_account": ["Account"],
    "l_account_code": ["Account Code"], "l_tax": ["Item Tax"], "l_tax_pct": ["Item Tax %"],
    "l_product": ["Product ID"],
}
A_CREDIT_NOTES = dict(A_INVOICES, id=["CreditNotes ID"], number=["Credit Note Number"],
                      date=["Credit Note Date"], status=["Credit Note Status"], due=[],
                      ref=["Reference#"], applied=["Applied Invoice Number"])
A_BILLS = {
    "id": ["Bill ID"], "number": ["Bill Number"], "date": ["Bill Date"], "due": ["Due Date"],
    "status": ["Bill Status"], "partner_id": ["Vendor ID"], "partner": ["Vendor Name"],
    "currency": ["Currency Code"], "inclusive": ["Is Inclusive Tax"], "total": ["Total"],
    "adjustment": ["Adjustment"], "adj_label": ["Adjustment Description"],
    "adj_account": ["Adjustment Account"], "ref": ["PurchaseOrder"], "notes": ["Vendor Notes"],
    "entity_discount": ["Entity Discount Amount"], "payable": ["Accounts Payable"],
    "l_name": ["Item Name"], "l_desc": ["Description"], "l_qty": ["Quantity"],
    "l_price": ["Rate"], "l_disc_amount": ["Discount Amount"], "l_account": ["Account"],
    "l_account_code": ["Account Code"], "l_tax": ["Tax Name"], "l_tax_pct": ["Tax Percentage"],
    "l_product": ["Product ID"],
}
A_VENDOR_CREDITS = dict(A_BILLS, id=["Vendor Credit ID"], number=["Vendor Credit Number"],
                        date=["Vendor Credit Date"], status=["Vendor Credit Status"], due=[],
                        ref=["Reference#"], notes=["Notes"], l_desc=["Item Desc"],
                        l_price=["Item Price"], l_tax=["Item Tax"], l_tax_pct=["Item Tax %"])
A_CPAY = {
    "id": ["CustomerPayment ID"], "number": ["Payment Number"], "date": ["Date"],
    "amount": ["Amount"], "partner_id": ["CustomerID", "Customer ID"], "partner": ["Customer Name"],
    "document_id": ["Invoice ID"],
    "account": ["Deposit To"], "account_code": ["Deposit To Account Code"],
    "currency": ["Currency Code"], "mode": ["Mode"], "ref": ["Reference Number"],
    "charges": ["Bank Charges"], "applied": ["Montant appliqué à la facture", "Amount Applied to Invoice"],
    "document": ["Invoice Number"], "description": ["Description"],
}
A_VPAY = {
    "id": ["VendorPayment ID"], "number": ["Payment Number"], "date": ["Date"],
    "amount": ["Amount"], "partner_id": ["Vendor ID"], "partner": ["Vendor Name"],
    "account": ["Paid Through"], "account_code": ["Paid Through Account Code"],
    "currency": ["Currency Code"], "mode": ["Mode"], "ref": ["Reference Number"],
    "charges": ["Bank Charges"], "applied": ["Bill Amount"], "document": ["Bill Number"],
    "document_id": ["Bill ID"],
    "description": ["Description"],
}
A_EXPENSES = {
    "id": ["Expense Reference ID"], "date": ["Expense Date"], "description": ["Expense Description"],
    "account": ["Expense Account"], "account_code": ["Expense Account Code"],
    "paid": ["Paid Through"], "paid_code": ["Paid Through Account Code"], "vendor": ["Vendor"],
    "currency": ["Currency Code"], "inclusive": ["Is Inclusive Tax"], "tax": ["Tax Name"],
    "tax_pct": ["Tax Percentage"], "tax_amount": ["Tax Amount"], "amount": ["Expense Amount"],
    "total": ["Total"], "ref": ["Reference#"], "entry": ["Entry Number"],
}
A_JOURNALS = {
    "id": ["Journal ID"], "number": ["Journal Number"], "date": ["Journal Date"],
    "status": ["Status"], "ref": ["Reference Number"], "notes": ["Notes"],
    "account": ["Account"], "account_code": ["Account Code"], "debit": ["Debit"],
    "credit": ["Credit"], "description": ["Description"], "contact": ["Contact Name"],
    "currency": ["Currency"],
}

SUFFIXES = {"inc", "ltee", "ltd", "llc", "enr", "senc", "sencrl", "corp", "co", "cie", "limitee",
            "limited", "incorporated", "the", "la", "le", "les"}


def nom_normalise(nom):
    """Raison sociale comparable : sans accents, ponctuation, forme juridique."""
    t = unicodedata.normalize("NFKD", nom or "")
    t = "".join(c for c in t if not unicodedata.combining(c)).casefold()
    mots = [m for m in re.split(r"[^0-9a-z]+", t) if m and m not in SUFFIXES]
    return " ".join(mots)


def vrai(v):
    return str(v).strip().lower() in ("true", "vrai", "1", "yes", "oui")


class BooksEngine(Engine):
    app = "books"
    source_class = BooksBackupSource
    phases = ("accounts", "contacts", "contact_persons", "items", "invoices", "credit_notes",
              "bills", "vendor_credits", "customer_payments", "vendor_payments", "expenses",
              "journals")
    modules_repris = ("accounts", "taxes", "tax_groups", "contacts", "contact_persons",
                      "vendor_persons", "items", "invoices", "credit_notes", "bills",
                      "vendor_credits", "customer_payments", "vendor_payments", "expenses",
                      "journals")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.poster_pieces = bool(self.run_rec.books_post)
        env = self.env
        self.P = env["res.partner"]
        self.A = env["account.account"].with_company(self.company)
        self.M = env["account.move"].with_company(self.company)
        self.J = env["account.journal"].with_company(self.company)
        self.comptes = {}          # nom normalisé → [account] (plan de Books)
        self.comptes_code = {}     # code → account
        self.types_books = {}      # nom normalisé → type Books
        self.tiers_ambigus = set()
        self._index_tiers = None
        self._index_pieces = {}
        self._taxes = None
        self.dom_societe = [("company_id", "in", [False, self.company.id])]

    # ------------------------------------------------------------------
    # Comptes
    # ------------------------------------------------------------------
    def _codes_inventes(self, rows):
        """Plus court suffixe (4 chiffres au moins) qui sépare les comptes sans
        code. Seuls ceux qui se heurtent s'allongent."""
        sans = [ident(r.get("id")) for r in rows if not ident(r.get("code"))]
        codes = {}
        for b in sans:
            taille = 4
            while taille < len(b) and sum(1 for x in sans if x[-taille:] == b[-taille:]) > 1:
                taille += 1
            codes[b] = "ZB" + b[-taille:]
        if len(set(codes.values())) != len(codes):
            raise UserError(_("Two Zoho Books accounts without a code cannot be told apart."))
        return codes

    def phase_accounts(self):
        rows = lignes(self.source, "accounts", A_ACCOUNTS, requis=("id", "name", "type"))
        inventes = self._codes_inventes(rows)
        for row in rows:
            zid = ident(row.get("id"))
            nom = (row.get("name") or "").lstrip("↳").strip()
            type_books = norm(row.get("type"))
            self.types_books[norm(nom)] = type_books
            type_odoo = TYPES.get(type_books)
            if not type_odoo:
                self.ecarter(_("Account %(a)s: Zoho type %(t)s is not mapped.", a=nom, t=row.get("type")),
                             "accounts", zid)
                continue
            code = ident(row.get("code")) or inventes[zid]
            vals = {
                "name": nom,
                "code": code,
                "account_type": type_odoo,
                "reconcile": type_odoo in ("asset_receivable", "liability_payable"),
                "deprecated": norm(row.get("status")) == "inactive",
            }
            if row.get("description"):
                vals["note"] = row.get("description")

            def ancien(zid=zid, code=code, nom=nom):
                # Le moteur de septembre marquait la note ; sinon un compte de
                # MÊME code ET de même nom est le même compte.
                rec = self.A.search([("note", "like", "ZOHO_BOOKS:%s" % zid),
                                     ("company_ids", "in", self.company.id)], limit=1)
                if rec:
                    return rec
                rec = self.A.search([("code", "=", code), ("company_ids", "in", self.company.id)],
                                    limit=1)
                return rec if rec and norm(rec.name) == norm(nom) else None

            rec = self.lien_ou_ancien("accounts", zid, ancien)
            if rec is None:
                pris = self.A.search([("code", "=", code), ("company_ids", "in", self.company.id)],
                                     limit=1)
                if pris:
                    self.ecarter(_("Account %(a)s: code %(c)s is already used by %(b)s.",
                                   a=nom, c=code, b=pris.display_name), "accounts", zid)
                    continue
                empreinte = self._empreinte({k: v for k, v in vals.items()
                                             if k not in ("note", "code")})
                vals["company_ids"] = [(6, 0, [self.company.id])]
                rec = self.A.create(vals)
                self.lier("accounts", zid, rec, empreinte)
                self.compter("created")
            else:
                vals.pop("note", None)
                vals.pop("code")  # un compte existant garde son code
                self.compter("updated" if self.mettre_a_jour("accounts", zid, rec, vals)
                             else "unchanged")
            self.comptes.setdefault(norm(nom), []).append(rec)
            self.comptes_code[code] = rec

    def compte(self, nom=None, code=None):
        """Compte de Books par code, sinon par nom ; None si absent ou ambigu."""
        if ident(code) in self.comptes_code:
            return self.comptes_code[ident(code)]
        if not self.comptes:
            self._charger_comptes()
        trouves = self.comptes.get(norm((nom or "").lstrip("↳").strip()), [])
        return trouves[0] if len(trouves) == 1 else None

    def _charger_comptes(self):
        """Phase des comptes non jouée (passe partielle) : relire la table."""
        for zid, (model, res_id) in self._charger_liens("accounts").items():
            rec = self.env[model].browse(res_id).exists()
            if rec:
                self.comptes.setdefault(norm(rec.name), []).append(rec)

    # ------------------------------------------------------------------
    # Taxes
    # ------------------------------------------------------------------
    def _charger_taxes(self):
        """Taxes de Books (nom → taux des composantes) et taxes de la société,
        indexées par composition."""
        books = defaultdict(list)
        for row in lignes(self.source, "taxes", A_TAXES):
            books[norm(row.get("name"))].append(nombre(row.get("pct")))
        for row in lignes(self.source, "tax_groups", A_GROUPS):
            books[norm(row.get("group"))].append(nombre(row.get("pct")))
        odoo = defaultdict(list)
        for t in self.env["account.tax"].search([("company_id", "=", self.company.id),
                                                  ("type_tax_use", "in", ("sale", "purchase"))]):
            if t.amount_type == "group":
                comp = tuple(sorted(round(c.amount, 4) for c in t.children_tax_ids))
            elif t.amount_type == "percent":
                comp = (round(t.amount, 4),)
            else:
                continue
            odoo[(t.type_tax_use, comp)].append(t)
        self._taxes = (books, odoo)

    def taxe(self, nom, pct, usage):
        """Taxe Odoo pour une ligne de Books, ou None. Rend aussi un message
        quand le choix n'est pas net."""
        if not nom and not pct:
            return None, None
        if self._taxes is None:
            self._charger_taxes()
        books, odoo = self._taxes
        comp = books.get(norm(nom))
        cles = []
        if comp:
            cles.append(tuple(sorted(round(c, 4) for c in comp)))
        if pct:
            cles.append((round(nombre(pct), 4),))
        for cle in cles:
            cands = odoo.get((usage, cle), [])
            if len(cands) == 1:
                return cands[0], None
            if cands:
                pareil = [t for t in cands if norm(t.name) == norm(nom)]
                choix = pareil[0] if len(pareil) == 1 else cands[0]
                return choix, None if len(pareil) == 1 else _(
                    "Tax %(n)s: %(k)s taxes match, %(c)s used.", n=nom, k=len(cands), c=choix.name)
        # Somme des composantes : une taxe unique au taux total (14,975 %).
        if comp:
            total = (round(sum(comp), 4),)
            cands = odoo.get((usage, total), [])
            if cands:
                return cands[0], None if len(cands) == 1 else _(
                    "Tax %(n)s: %(k)s taxes match, %(c)s used.", n=nom, k=len(cands), c=cands[0].name)
        return None, _("Tax %(n)s (%(p)s %%) has no match in this company: line left without tax.",
                       n=nom or "-", p=pct or "-")

    # ------------------------------------------------------------------
    # Tiers
    # ------------------------------------------------------------------
    def _index(self):
        if self._index_tiers is None:
            exact, normal = defaultdict(set), defaultdict(set)
            for p in self.P.with_context(active_test=False).search_read(
                    [("parent_id", "=", False)] + self.dom_societe, ["name"]):
                exact[(p["name"] or "").strip().casefold()].add(p["id"])
                normal[nom_normalise(p["name"])].add(p["id"])
            self._index_tiers = (exact, normal)
        return self._index_tiers

    def _indexer_tiers(self, rec):
        exact, normal = self._index()
        exact[(rec.name or "").strip().casefold()].add(rec.id)
        normal[nom_normalise(rec.name)].add(rec.id)

    def rapprocher(self, nom, exclure=()):
        """(partenaire, None) si UNE fiche correspond ; (None, message) si
        plusieurs ; (None, None) si aucune. `exclure` : fiches déjà liées à un
        autre contact de Books, qu'on n'adopte pas une seconde fois."""
        exact, normal = self._index()
        ids = exact.get((nom or "").strip().casefold(), set()) - set(exclure)
        if len(ids) == 1:
            return self.P.browse(next(iter(ids))), None
        if len(ids) > 1:
            return None, _("%(n)s: %(k)s contacts have this exact name.", n=nom, k=len(ids))
        ids = normal.get(nom_normalise(nom), set()) - set(exclure)
        if len(ids) == 1:
            return self.P.browse(next(iter(ids))), None
        if len(ids) > 1:
            return None, _("%(n)s: %(k)s contacts have a similar name; choose in Odoo.",
                           n=nom, k=len(ids))
        return None, None

    def tiers(self, zoho_id, nom, fournisseur=False, creer=True):
        """Fiche du tiers d'une pièce, créée seulement si rien ne ressemble
        (et si `creer`). Rend (partenaire ou None, message de mise de côté)."""
        zoho_id = ident(zoho_id)
        if zoho_id:
            rec = self.lien("contacts", zoho_id)
            if rec is not None:
                return rec, None
            if zoho_id in self.tiers_ambigus:
                return None, _("%s: contact set aside (ambiguous name).", nom)
        nom = (nom or "").strip()
        if not nom:
            return None, _("Document without a customer or vendor.")
        # Un identifiant à lier n'adopte pas une fiche déjà liée à un autre.
        rec, message = self.rapprocher(nom, self._deja_lies("res.partner") if zoho_id else ())
        if message:
            return None, message
        if rec is None and not creer:
            return None, None
        if rec is None:
            vals = {"name": nom, "is_company": True}
            if fournisseur:
                vals["supplier_rank"] = 1
            else:
                vals["customer_rank"] = 1
            rec = self.P.create(vals)
            self._indexer_tiers(rec)
            self.noter("info", _("Contact created: %s", nom), record=rec)
        if zoho_id:
            self.lier("contacts", zoho_id, rec)
        return rec, None

    def phase_contacts(self):
        for row in lignes(self.source, "contacts", A_CONTACTS, requis=("id",)):
            zid = ident(row.get("id"))
            # 🔴 Le nom d'affichage est UNIQUE dans Books ; la raison sociale ne
            # l'est pas (« Hydro (Mtl) » et « Hydro (Qc) ») : rapprocher sur
            # elle fusionnerait deux contacts et leurs pièces.
            nom = row.get("display") or row.get("company") or " ".join(
                x for x in (row.get("first"), row.get("last")) if x)
            if not zid or not nom:
                self.sauter(_("Contact without ID or name skipped."), "contacts", zid)
                continue
            rec = self.lien("contacts", zid)
            if rec is None:
                lies = self._deja_lies("res.partner")
                rec, message = self.rapprocher(nom, lies)
                if rec is None and not message and row.get("company") and row.get("company") != nom:
                    # La société du CRM porte souvent la raison sociale seule ;
                    # l'exclusion des fiches liées empêche un 2e contact de s'y fondre.
                    rec, message = self.rapprocher(row.get("company"), lies)
                if message:
                    self.tiers_ambigus.add(zid)
                    self.ecarter(message, "contacts", zid)
                    continue
                if rec is not None:
                    self.lier("contacts", zid, rec)
                    self.noter("info", _("Matched to the existing contact %s.", rec.display_name),
                               "contacts", zid, rec)
            pays = self.env["res.country"].search([("name", "=ilike", row.get("country"))], limit=1) \
                if row.get("country") else self.env["res.country"]
            vals = {
                "name": nom,
                "is_company": bool(row.get("company")),
                "email": row.get("email") or False,
                "phone": ident(row.get("phone")) or False,
                "street": row.get("street") or False,
                "street2": row.get("street2") or False,
                "city": row.get("city") or False,
                "zip": ident(row.get("zip")) or False,
                "country_id": pays.id or False,
            }
            if row.get("vat"):
                vals["vat"] = ident(row.get("vat"))
            typ = norm(row.get("type"))
            # Hors empreinte, à la création seulement : une personne du CRM ne
            # devient pas une société.
            creation = {"customer_rank" if typ != "vendor" else "supplier_rank": 1,
                        "is_company": vals.pop("is_company")}
            if rec is None:
                rec, _etat = self.poser("contacts", zid, "res.partner", vals, a_la_creation=creation)
                self._indexer_tiers(rec)
            else:
                # Fiche déjà là (CRM, ou passe précédente) : on complète ce
                # qui manque, on n'écrase pas ce que le CRM a posé.
                self.compter("updated" if self.mettre_a_jour("contacts", zid, rec, vals,
                                                             self.completer) else "unchanged")
            self._propriete_compte(rec, "property_account_receivable_id", row.get("receivable"))
            self._propriete_compte(rec, "property_account_payable_id", row.get("payable"))

    def completer(self, rec, vals, avec=None):
        """Comme le socle ; un numéro de taxes que la validation refuse est
        signalé, pas bloquant."""
        vals = dict(vals)
        tva = vals.pop("vat", None) if "vat" in rec._fields and not rec["vat"] else None
        vals.pop("vat", None)
        change = super().completer(rec, vals, avec)
        if tva:
            try:
                with self.env.cr.savepoint():
                    rec.write({"vat": tva})
                change = True
            except Exception as exc:  # noqa: BLE001
                self.noter("warning", _("%(n)s: tax number %(v)s refused by Odoo: %(e)s",
                                        n=rec.display_name, v=tva, e=str(exc)[:150]), record=rec)
        return change

    def _propriete_compte(self, partenaire, champ, nom_compte):
        """Le compte client/fournisseur de Books devient celui du tiers dans
        CETTE société. Sinon une facture s'impute sur le compte du plan livré
        avec la localisation (« Comptes clients » du plan générique)."""
        if not nom_compte:
            return
        cpt = self.compte(nom_compte)
        p = partenaire.with_company(self.company)
        if cpt and p[champ] != cpt:
            p.write({champ: cpt.id})

    def phase_contact_persons(self):
        for module in ("contact_persons", "vendor_persons"):
            for row in lignes(self.source, module, A_PERSONS):
                zid = ident(row.get("id"))
                parent = self.lien("contacts", ident(row.get("parent")))
                nom = " ".join(x for x in (row.get("first"), row.get("last")) if x)
                if not zid or not nom or parent is None:
                    self.sauter(None)
                    continue
                email = (row.get("email") or "").strip()

                def ancien(parent=parent, email=email, nom=nom):
                    # Sans limite : un courriel partagé (compta@) désigne
                    # plusieurs personnes ; celle qui porte aussi le NOM passe
                    # devant, et une fiche déjà liée est écartée ensuite.
                    dom = [("parent_id", "=", parent.id)]
                    dom += ["|", ("email", "=ilike", email), ("name", "=ilike", nom)] if email \
                        else [("name", "=ilike", nom)]
                    cands = self.P.with_context(active_test=False).search(dom)
                    return cands.sorted(lambda c: (norm(c.name) != norm(nom),
                                                   (c.email or "").lower() != email.lower(), c.id))

                vals = {"name": nom, "parent_id": parent.id, "type": "contact",
                        "email": email or False, "phone": ident(row.get("phone")) or False,
                        "function": row.get("title") or False}
                rec = self.lien_ou_ancien("contact_persons", zid, ancien)
                if rec is None:
                    self.poser("contact_persons", zid, "res.partner", vals)
                else:
                    self.compter("updated" if self.mettre_a_jour(
                        "contact_persons", zid, rec, vals, self.completer) else "unchanged")

    # ------------------------------------------------------------------
    # Articles
    # ------------------------------------------------------------------
    def phase_items(self):
        Prod = self.env["product.product"]
        for row in lignes(self.source, "items", A_ITEMS, requis=("id", "name")):
            zid, nom = ident(row.get("id")), row.get("name")
            if not zid or not nom:
                self.sauter(None)
                continue
            vals = {
                "name": nom,
                "default_code": ident(row.get("sku")) or False,
                "description_sale": row.get("description") or False,
                "list_price": nombre(row.get("rate")),
                "standard_price": nombre(row.get("purchase_rate")),
                "type": "consu" if norm(row.get("type")) == "goods" else "service",
                "active": norm(row.get("status")) != "inactive",
            }
            vente = self.compte(row.get("account"), row.get("account_code"))
            achat = self.compte(row.get("purchase_account"), row.get("purchase_account_code"))

            def ancien(sku=ident(row.get("sku")), nom=nom):
                dom = [("default_code", "=", sku)] if sku else [("name", "=ilike", nom)]
                trouves = Prod.with_context(active_test=False).search(dom + self.dom_societe, limit=2)
                return trouves if len(trouves) == 1 else None

            rec, etat = self.poser("items", zid, "product.product", vals, ancien)
            tmpl = rec.product_tmpl_id.with_company(self.company)
            props = {}
            if vente and tmpl.property_account_income_id != vente:
                props["property_account_income_id"] = vente.id
            if achat and tmpl.property_account_expense_id != achat:
                props["property_account_expense_id"] = achat.id
            if props:
                tmpl.write(props)

    # ------------------------------------------------------------------
    # Pièces : factures, avoirs, factures fournisseurs, avoirs fournisseurs
    # ------------------------------------------------------------------
    def _grouper(self, module, alias, requis):
        blocs = OrderedDict()
        for row in lignes(self.source, module, alias, requis=requis):
            zid = ident(row.get("id"))
            if not zid:
                continue
            blocs.setdefault(zid, []).append(row)
        return blocs

    def _devise(self, code):
        if not code:
            return self.company.currency_id, None
        devise = self.env["res.currency"].with_context(active_test=False).search(
            [("name", "=", code)], limit=1)
        if not devise:
            return None, _("Currency %s is unknown.", code)
        if not devise.active:
            return None, _("Currency %s is not active in Odoo: activate it, then import again.", code)
        return devise, None

    def _journal(self, type_):
        j = self.J.search([("type", "=", type_), ("company_id", "=", self.company.id)], limit=1)
        if not j:
            raise UserError(_("No %s journal in this company.", type_))
        return j

    def _ancien_document(self, zid, numero, move_type, partenaire=None):
        def chercher():
            rec = self.M.search([("ref", "=", "ZOHO_BOOKS:%s" % zid),
                                 ("company_id", "=", self.company.id)], limit=1)
            if rec:
                return rec
            if not numero:
                return None
            if move_type in ("out_invoice", "out_refund"):
                # Le numéro de Books EST le nom de la pièce (aucune collision
                # sur une vraie sauvegarde).
                rec = self.M.search([("name", "=", numero), ("move_type", "=", move_type),
                                     ("company_id", "=", self.company.id)], limit=1)
                return rec or None
            # 🔴 Achats : le numéro est celui du FOURNISSEUR ; deux fournisseurs
            # peuvent avoir chacun leur « 1001 ». Sans tiers sûr, on n'adopte rien.
            if partenaire is None:
                return None
            dom = [("move_type", "=", move_type), ("company_id", "=", self.company.id),
                   ("ref", "=", numero),
                   ("commercial_partner_id", "=", partenaire.commercial_partner_id.id)]
            rec = self.M.search(dom, limit=2)
            return rec if len(rec) == 1 else None
        return chercher

    def _document(self, module, alias, move_type, vente):
        blocs = self._grouper(module, alias, ("id", "date"))
        journal = self._journal("sale" if vente else "purchase")
        usage = "sale" if vente else "purchase"
        defaut = "income" if vente else "expense"
        for zid, rows in blocs.items():
            tete = rows[0]
            numero = ident(tete.get("number"))
            libelle = numero or zid
            statut = norm(tete.get("status"))
            existant = self.lien(module, zid)
            if existant is not None:
                self._deja_la(existant, tete, libelle, statut)
                continue
            # Pièce marquée par le moteur de septembre : adoptée avant tout,
            # même si son contact est devenu ambigu depuis.
            existant = self.lien_ou_ancien(module, zid, lambda zid=zid: self.M.search(
                [("ref", "=", "ZOHO_BOOKS:%s" % zid), ("company_id", "=", self.company.id)], limit=1))
            if existant is not None:
                self._deja_la(existant, tete, libelle, statut)
                continue
            # Le tiers d'abord, SANS le créer : un tiers ambigu met la pièce de
            # côté avant toute adoption (sinon elle adopterait la pièce d'un
            # autre au même numéro).
            partenaire, message = self.tiers(tete.get("partner_id"), tete.get("partner"),
                                             fournisseur=not vente, creer=False)
            if message:
                self.ecarter(_("%(d)s: %(m)s", d=libelle, m=message), module, zid)
                continue
            existant = self.lien_ou_ancien(module, zid, self._ancien_document(
                zid, numero, move_type, partenaire))
            if existant is not None:
                self._deja_la(existant, tete, libelle, statut)
                continue
            if partenaire is None:
                partenaire, message = self.tiers(tete.get("partner_id"), tete.get("partner"),
                                                 fournisseur=not vente)
                if message:
                    self.ecarter(_("%(d)s: %(m)s", d=libelle, m=message), module, zid)
                    continue
            devise, message = self._devise(tete.get("currency"))
            if message:
                self.ecarter(_("%(d)s: %(m)s", d=libelle, m=message), module, zid)
                continue
            if nombre(tete.get("entity_discount")):
                self.ecarter(_("%s: a discount on the whole document is not imported; "
                               "enter it by hand.", libelle), module, zid)
                continue
            inclusive = vrai(tete.get("inclusive"))
            lignes_move = []
            for r in rows:
                ligne, avert = self._ligne(r, usage, defaut, inclusive, libelle)
                lignes_move.append((0, 0, ligne))
                for a in avert:
                    self.noter("warning", "%s: %s" % (libelle, a), module, zid)
            # ⚠️ L'ajustement de Books vit au niveau de la pièce, avec SON compte.
            if nombre(tete.get("adjustment")):
                cpt = self.compte(tete.get("adj_account")) or self._repli(defaut)
                lignes_move.append((0, 0, {
                    "name": tete.get("adj_label") or _("Adjustment"),
                    "quantity": 1.0, "price_unit": nombre(tete.get("adjustment")),
                    "account_id": cpt.id if cpt else False, "tax_ids": [(6, 0, [])],
                }))
            if nombre(tete.get("shipping")):
                tx, msg = self.taxe(tete.get("shipping_tax"), tete.get("shipping_tax_pct"), usage)
                cpt = self.compte(tete.get("shipping_account")) or self._repli(defaut)
                lignes_move.append((0, 0, {
                    "name": _("Shipping"), "quantity": 1.0, "price_unit": nombre(tete.get("shipping")),
                    "account_id": cpt.id if cpt else False, "tax_ids": [(6, 0, tx.ids if tx else [])],
                }))
                if msg:
                    self.noter("warning", "%s: %s" % (libelle, msg), module, zid)
            if nombre(tete.get("round_off")):
                cpt = self._repli(defaut)
                lignes_move.append((0, 0, {
                    "name": _("Rounding"), "quantity": 1.0, "price_unit": nombre(tete.get("round_off")),
                    "account_id": cpt.id if cpt else False, "tax_ids": [(6, 0, [])],
                }))
            date_doc = jour(tete.get("date"), self.source.datemode)
            vals = {
                "move_type": move_type,
                "partner_id": partenaire.id,
                "invoice_date": date_doc,
                "date": date_doc,
                "journal_id": journal.id,
                "currency_id": devise.id,
                "invoice_line_ids": lignes_move,
                "narration": self.html_texte(tete.get("notes")) if tete.get("notes") else False,
            }
            echeance = jour(tete.get("due"), self.source.datemode) if "due" in tete else False
            if echeance:
                vals["invoice_date_due"] = echeance
            if vente:
                if numero:
                    vals["name"] = numero
                    vals["payment_reference"] = numero
                if tete.get("ref"):
                    vals["ref"] = tete.get("ref")
            else:
                vals["ref"] = numero or False
            self._propriete_compte(partenaire, "property_account_receivable_id" if vente
                                   else "property_account_payable_id",
                                   tete.get("receivable") if vente else tete.get("payable"))
            move = self.M.create(vals)
            self.lier(module, zid, move)
            self.compter("created")
            if vente and numero and move.name != numero:
                self.noter("warning", _("%(d)s: Odoo will number this document %(n)s when it is "
                                        "posted; the Zoho number is kept as its payment reference.",
                                        d=numero, n=move.name or "/"), module, zid, move)
            total = nombre(tete.get("total"))
            if total and abs(move.amount_total - total) > 0.02:
                self.noter("warning", _("%(d)s: total %(o).2f in Odoo, %(b).2f in Zoho Books.",
                                        d=libelle, o=move.amount_total, b=total), module, zid, move)
            self._statut(move, statut, libelle, module, zid)

    def _ligne(self, r, usage, defaut, inclusive, libelle):
        avert = []
        produit = self.lien("items", r.get("l_product")) if r.get("l_product") else None
        cpt = self.compte(r.get("l_account"), r.get("l_account_code"))
        if cpt is None and r.get("l_account"):
            avert.append(_("account %s not found, the default account is used.", r.get("l_account")))
        tx, msg = self.taxe(r.get("l_tax"), r.get("l_tax_pct"), usage)
        if msg:
            avert.append(msg)
        qte = nombre(r.get("l_qty")) or 1.0
        prix = nombre(r.get("l_price"))
        if inclusive and tx:
            # Books dit « taxes incluses » pièce par pièce ; Odoo le règle taxe
            # par taxe. On ramène le prix hors taxes.
            taux = sum(c.amount for c in (tx.children_tax_ids or tx)) / 100.0
            prix = prix / (1 + taux)
            avert.append(_("tax-inclusive prices converted to tax-exclusive."))
        # La remise de Books est un MONTANT sur le prix tel que saisi : son
        # pourcentage se calcule sur ce prix-là, avant toute conversion.
        remise = nombre(r.get("l_disc_amount"))
        brut = qte * nombre(r.get("l_price"))
        ligne = {
            "name": r.get("l_desc") or r.get("l_name") or libelle,
            "quantity": qte,
            "price_unit": prix,
            "discount": (remise / brut * 100.0) if remise and brut else 0.0,
            "tax_ids": [(6, 0, tx.ids if tx else [])],
        }
        if produit is not None:
            ligne["product_id"] = produit.id
        if cpt is not None:
            ligne["account_id"] = cpt.id
        elif produit is None:
            repli = self._repli(defaut)
            if repli:
                ligne["account_id"] = repli.id
        if r.get("l_name") and r.get("l_desc") and r.get("l_name") not in r.get("l_desc"):
            ligne["name"] = "%s\n%s" % (r.get("l_name"), r.get("l_desc"))
        return ligne, avert

    def _repli(self, type_odoo):
        for liste in self.comptes.values():
            for c in liste:
                if c.account_type == type_odoo and not c.deprecated:
                    return c
        return None

    def _statut(self, move, statut, libelle, module, zid):
        if statut in ANNULE:
            move.button_cancel()
            return
        if not self.poster_pieces:
            return
        if statut not in A_COMPTABILISER:
            # Brouillon, en attente d'approbation, approuvé, statut inconnu :
            # Books ne l'a pas émise ; Odoo non plus.
            if statut not in ("draft", "brouillon"):
                self.noter("warning", _("%(d)s: Zoho Books status %(s)s; left as draft.",
                                        d=libelle, s=statut or "-"), module, zid, move)
            return
        try:
            with self.env.cr.savepoint():
                move.action_post()
        except Exception as exc:  # noqa: BLE001 — la pièce reste en brouillon, nommée
            self.noter("warning", _("%(d)s left as draft: %(e)s", d=libelle, e=str(exc)[:200]),
                       module, zid, move)

    def _deja_la(self, move, tete, libelle, statut):
        """Pièce déjà importée : jamais réécrite. Un écart avec Books se dit."""
        self.compter("unchanged")
        total = nombre(tete.get("total"))
        if total and move.state != "cancel" and abs(move.amount_total - total) > 0.02:
            self.noter("warning", _("%(d)s: changed in Zoho Books since it was imported "
                                    "(total %(b).2f, %(o).2f in Odoo); not rewritten.",
                                    d=libelle, b=total, o=move.amount_total), record=move)
        if statut in ANNULE and move.state == "draft":
            move.button_cancel()
        elif statut in ANNULE and move.state == "posted":
            self.noter("warning", _("%s: void in Zoho Books but posted in Odoo; reverse it by hand.",
                                    libelle), record=move)

    def phase_invoices(self):
        self._document("invoices", A_INVOICES, "out_invoice", True)

    def phase_credit_notes(self):
        self._document("credit_notes", A_CREDIT_NOTES, "out_refund", True)

    def phase_bills(self):
        self._document("bills", A_BILLS, "in_invoice", False)

    def phase_vendor_credits(self):
        self._document("vendor_credits", A_VENDOR_CREDITS, "in_refund", False)

    # ------------------------------------------------------------------
    # Paiements
    # ------------------------------------------------------------------
    def _journal_tresorerie(self, nom, code):
        """Journal de banque ou de caisse dont le compte est celui de Books.
        Rend (journal, message de mise de côté)."""
        cpt = self.compte(nom, code)
        if cpt is None:
            return None, _("account %s is not in the imported chart of accounts.", nom)
        if self.types_books.get(norm(nom)) not in TRESORERIE and cpt.account_type != "asset_cash":
            # « Remboursements des employés » : une dette envers l'employé,
            # pas une banque. Le ranger dans une banque fausserait la caisse.
            return None, _("%s is not a bank or cash account.", nom)
        j = self.J.search([("default_account_id", "=", cpt.id), ("company_id", "=", self.company.id),
                           ("type", "in", ("bank", "cash"))], limit=1)
        if j:
            return j, None
        type_ = "cash" if self.types_books.get(norm(nom)) == "cash" else "bank"
        base = re.sub(r"[^A-Z0-9]", "", nom_normalise(nom).upper())[:3] or "ZB"
        code_j, n = base, 1
        while self.J.with_context(active_test=False).search_count(
                [("code", "=", code_j), ("company_id", "=", self.company.id)]):
            n += 1
            code_j = "%s%d" % (base[:5 - len(str(n))], n)  # 5 caractères au plus
        j = self.J.create({"name": cpt.name, "code": code_j, "type": type_,
                           "default_account_id": cpt.id, "company_id": self.company.id})
        self.noter("info", _("Journal %(j)s created for account %(a)s.", j=j.name, a=cpt.display_name),
                   record=j)
        return j, None

    def _paiements(self, module, alias, entrant):
        Pay = self.env["account.payment"].with_company(self.company)
        blocs = self._grouper(module, alias, ("id", "amount"))
        sens_piece = "out_invoice" if entrant else "in_invoice"
        modules_pieces = ("invoices",) if entrant else ("bills",)
        for zid, rows in blocs.items():
            tete = rows[0]
            libelle = ident(tete.get("number")) or zid

            def ancien(zid=zid):
                return Pay.search([("memo", "=", "ZOHO_BOOKS_PAY:%s" % zid),
                                   ("company_id", "=", self.company.id)], limit=1) or None

            existant = self.lien_ou_ancien(module, zid, ancien)
            if existant is not None:
                self.compter("unchanged")
                continue
            journal, message = self._journal_tresorerie(tete.get("account"), tete.get("account_code"))
            if message:
                self.ecarter(_("Payment %(p)s: %(m)s", p=libelle, m=message), module, zid)
                continue
            # Le tiers du paiement, SANS le créer : il départage deux pièces au
            # même numéro (le « 1001 » de deux fournisseurs).
            partenaire, message = self.tiers(tete.get("partner_id"), tete.get("partner"),
                                             fournisseur=not entrant, creer=False)
            if message:
                self.ecarter(_("Payment %(p)s: %(m)s", p=libelle, m=message), module, zid)
                continue
            pieces = self.env["account.move"]
            for r in rows:
                piece, avert = self._piece_payee(r, modules_pieces[0], sens_piece, partenaire)
                if avert:
                    self.noter("warning", _("Payment %(p)s: %(m)s", p=libelle, m=avert), module, zid)
                elif piece is not None:
                    pieces |= piece
            if partenaire is None:
                partenaire = pieces[:1].partner_id or None
            if partenaire is None:
                partenaire, message = self.tiers(tete.get("partner_id"), tete.get("partner"),
                                                 fournisseur=not entrant)
                if message:
                    self.ecarter(_("Payment %(p)s: %(m)s", p=libelle, m=message), module, zid)
                    continue
            devise, message = self._devise(tete.get("currency"))
            if message:
                self.ecarter(_("Payment %(p)s: %(m)s", p=libelle, m=message), module, zid)
                continue
            vals = {
                "payment_type": "inbound" if entrant else "outbound",
                "partner_type": "customer" if entrant else "supplier",
                "partner_id": partenaire.commercial_partner_id.id,
                "amount": abs(nombre(tete.get("amount"))),
                "date": jour(tete.get("date"), self.source.datemode),
                "journal_id": journal.id,
                "currency_id": devise.id,
                "memo": libelle if not tete.get("ref") else "%s %s" % (libelle, tete.get("ref")),
            }
            if pieces and "invoice_ids" in Pay._fields:
                vals["invoice_ids"] = [(6, 0, pieces.ids)]
            pay = Pay.create(vals)
            self.lier(module, zid, pay)
            self.compter("created")
            if nombre(tete.get("charges")):
                self.noter("warning", _("Payment %(p)s: bank charges of %(c)s are not imported.",
                                        p=libelle, c=tete.get("charges")), module, zid, pay)
            if self.poster_pieces:
                self._poster_et_lettrer(pay, pieces, entrant, libelle, module, zid)

    def _pieces_par_numero(self, module):
        """Numéro → pièces liées de ce module, construit UNE fois par passe."""
        if module not in self._index_pieces:
            index = defaultdict(set)
            ids = [r for (m, r) in self._charger_liens(module).values() if m == "account.move"]
            for m in self.M.browse(ids).exists():
                for cle in {m.name, m.ref, m.payment_reference} - {False, None, "", "/"}:
                    index[cle].add(m.id)
            self._index_pieces[module] = index
        return self._index_pieces[module]

    def _piece_payee(self, r, module, sens_piece, partenaire):
        """Pièce réglée par une ligne de paiement : par son identifiant Books
        s'il est là, sinon par son numéro, départagé par le tiers. Rend
        (pièce ou None, avertissement)."""
        zid_piece = ident(r.get("document_id"))
        if zid_piece:
            piece = self.lien(module, zid_piece)
            if piece is not None:
                return piece, None
            # La pièce désignée n'est pas importée (mise de côté) : une autre
            # au même numéro n'est pas elle.
            return None, _("document %s is not imported.", ident(r.get("document")) or zid_piece)
        num = ident(r.get("document"))
        if not num:
            return None, None
        cands = self.M.browse(sorted(self._pieces_par_numero(module).get(num, ())))
        if not cands:
            cands = self.M.search([("move_type", "=", sens_piece),
                                   ("company_id", "=", self.company.id),
                                   "|", "|", ("name", "=", num), ("ref", "=", num),
                                   ("payment_reference", "=", num)])
        if partenaire is not None:
            cands = cands.filtered(lambda m: m.commercial_partner_id
                                   == partenaire.commercial_partner_id)
        if len(cands) == 1:
            return cands, None
        if not cands:
            return None, _("document %s not found.", num)
        return None, _("%(k)s documents are numbered %(d)s; match it by hand.", k=len(cands), d=num)

    def _poster_et_lettrer(self, pay, pieces, entrant, libelle, module, zid):
        try:
            with self.env.cr.savepoint():
                pay.action_post()
        except Exception as exc:  # noqa: BLE001
            self.noter("warning", _("Payment %(p)s left as draft: %(e)s", p=libelle,
                                    e=str(exc)[:200]), module, zid, pay)
            return
        postees = pieces.filtered(lambda m: m.state == "posted")
        if not postees:
            return
        type_cpt = "asset_receivable" if entrant else "liability_payable"
        lignes_l = (pay.move_id.line_ids | postees.line_ids).filtered(
            lambda l: l.account_id.account_type == type_cpt and not l.reconciled)
        # 🔴 `reconcile()` sur un ensemble vide réussit sans rien faire : on
        # juge sur l'ÉTAT des pièces après, pas sur l'absence d'erreur.
        if len(lignes_l) >= 2:
            try:
                with self.env.cr.savepoint():
                    lignes_l.reconcile()
            except Exception as exc:  # noqa: BLE001
                self.noter("warning", _("Payment %(p)s not matched: %(e)s", p=libelle,
                                        e=str(exc)[:200]), module, zid, pay)
        postees.invalidate_recordset(["payment_state"])
        for m in postees:
            if m.payment_state not in ("paid", "in_payment", "partial"):
                self.noter("warning", _("Payment %(p)s: %(d)s is still %(s)s after matching.",
                                        p=libelle, d=m.name, s=m.payment_state), module, zid, m)

    def phase_customer_payments(self):
        self._paiements("customer_payments", A_CPAY, True)

    def phase_vendor_payments(self):
        self._paiements("vendor_payments", A_VPAY, False)

    # ------------------------------------------------------------------
    # Dépenses et écritures de journal
    # ------------------------------------------------------------------
    def _ecriture(self, module, zid, libelle, date_ecr, lignes_ecr, ref, publier):
        journal = self._journal("general")
        move = self.M.with_context(check_move_validity=False).create({
            "move_type": "entry", "journal_id": journal.id, "date": date_ecr,
            "ref": ref or libelle, "line_ids": lignes_ecr,
        })
        self.lier(module, zid, move)
        self.compter("created")
        ecart = round(sum(move.line_ids.mapped("balance")), 2)
        if ecart:
            self.noter("warning", _("%(d)s: entry unbalanced by %(e).2f; fix it before posting.",
                                    d=libelle, e=ecart), module, zid, move)
        elif publier and self.poster_pieces:
            self._statut(move, "posted", libelle, module, zid)
        return move

    def phase_expenses(self):
        for row in lignes(self.source, "expenses", A_EXPENSES, requis=("account", "paid")):
            zid = ident(row.get("id"))
            if not zid:
                self.sauter(_("Expense without reference skipped."), "expenses")
                continue
            libelle = row.get("description") or row.get("account")

            def ancien(zid=zid):
                return self.M.search([("ref", "=", "ZOHO_BOOKS_EXP:%s" % zid),
                                      ("company_id", "=", self.company.id)], limit=1) or None

            if self.lien_ou_ancien("expenses", zid, ancien) is not None:
                self.compter("unchanged")
                continue
            charge = self.compte(row.get("account"), row.get("account_code"))
            paye = self.compte(row.get("paid"), row.get("paid_code"))
            if charge is None or paye is None:
                self.ecarter(_("Expense %(d)s: account %(a)s or %(b)s not found.", d=libelle,
                               a=row.get("account"), b=row.get("paid")), "expenses", zid)
                continue
            montant = nombre(row.get("amount"))
            tx, msg = self.taxe(row.get("tax"), row.get("tax_pct"), "purchase")
            if msg:
                self.noter("warning", "%s: %s" % (libelle, msg), "expenses", zid)
            if vrai(row.get("inclusive")) and tx:
                montant = nombre(row.get("total")) - nombre(row.get("tax_amount"))
            total = nombre(row.get("total")) or montant
            partenaire = self.rapprocher(row.get("vendor"))[0] if row.get("vendor") else None
            lignes_ecr = [
                (0, 0, {"name": libelle, "account_id": charge.id, "debit": montant, "credit": 0.0,
                        "tax_ids": [(6, 0, tx.ids if tx else [])],
                        "partner_id": partenaire.id if partenaire else False}),
                (0, 0, {"name": libelle, "account_id": paye.id, "debit": 0.0, "credit": total,
                        "partner_id": partenaire.id if partenaire else False}),
            ]
            self._ecriture("expenses", zid, libelle, jour(row.get("date"), self.source.datemode),
                           lignes_ecr, row.get("ref") or _("Zoho Books expense %s", row.get("entry") or ""),
                           publier=True)

    def phase_journals(self):
        blocs = self._grouper("journals", A_JOURNALS, ("id", "account"))
        for zid, rows in blocs.items():
            tete = rows[0]
            libelle = ident(tete.get("number")) or zid
            if self.lien("journals", zid) is not None:
                self.compter("unchanged")
                continue
            lignes_ecr, manque = [], []
            for r in rows:
                cpt = self.compte(r.get("account"), r.get("account_code"))
                if cpt is None:
                    manque.append(r.get("account"))
                    continue
                partenaire = self.rapprocher(r.get("contact"))[0] if r.get("contact") else None
                lignes_ecr.append((0, 0, {
                    "name": r.get("description") or tete.get("notes") or libelle,
                    "account_id": cpt.id, "debit": nombre(r.get("debit")),
                    "credit": nombre(r.get("credit")),
                    "partner_id": partenaire.id if partenaire else False}))
            if manque:
                self.ecarter(_("Journal %(d)s: account(s) not found: %(a)s", d=libelle,
                               a=", ".join(sorted(set(filter(None, manque))))), "journals", zid)
                continue
            publie = norm(tete.get("status")) in ("published", "publie")
            self._ecriture("journals", zid, libelle, jour(tete.get("date"), self.source.datemode),
                           lignes_ecr, tete.get("ref") or libelle, publier=publie)
