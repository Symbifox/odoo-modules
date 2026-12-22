#!/usr/bin/env python3
"""Fabrique `books_fictif.zip` : une sauvegarde Zoho Books FICTIVE pour les
essais. En-têtes et format (.xls binaire, dates en séries Excel) identiques à
une vraie sauvegarde mesurée le 2026-12-21 ; données inventées.

    pip install xlwt && python3 generer_books_fictif.py
"""
import io
import pathlib
import zipfile

import xlwt

J = 45658.0  # 2025-01-01 en série Excel

FEUILLES = {
    "Plan_comptable": (["Account ID", "Account Name", "Account Code", "Description", "Account Type",
                        "Account Status", "Currency", "Parent Account"], [
        ["77199000000010001", "Compte courant", "10100", "", "Bank", "Active", "CAD", ""],
        # Deux comptes sans code qui finissent pareil sur 4 chiffres.
        ["77199000000015001", "Petite caisse", "", "", "Cash", "Active", "CAD", ""],
        ["77199000000011000", "Comptes clients", "11000", "", "Accounts Receivable", "Active", "CAD", ""],
        ["77199000000020000", "Comptes fournisseurs", "20000", "", "Accounts Payable", "Active", "CAD", ""],
        ["77199000000040000", "Ventes", "40000", "Ventes de services", "Income", "Active", "CAD", ""],
        ["77199000000051000", "↳ Fournitures de bureau", "51000", "", "Expense", "Active", "CAD", "x"],
        ["77199000000025001", "Remboursements des employés", "", "", "Other Current Liability",
         "Active", "CAD", ""],
        ["77199000000059000", "Autres charges", "59000", "", "Other Expense", "Active", "CAD", ""],
        ["77199000000099999", "Compte exotique", "99999", "", "Weird Type", "Active", "CAD", ""],
    ]),
    "Taxe": (["Tax Display Name", "Tax Name", "Tax Percentage", "Tax Type", "Tax Status"], [
        ["Taxe test", "Taxe test", "15.000000", "tax", "Active"],
    ]),
    "Groupe_de_taxes": (["Tax Group Name", "Tax Name", "Tax Percentage", "Tax Status"], [
        ["Groupe inconnu", "Partie A", "3.000000", "Active"],
        ["Groupe inconnu", "Partie B", "4.000000", "Active"],
    ]),
    "Contacts": (["Contact ID", "Display Name", "Company Name", "First Name", "Last Name", "EmailID",
                  "Phone", "Contact Type", "Status", "Accounts Receivable", "Billing Address",
                  "Billing City", "Billing Country", "Billing Code"], [
        ["77199000000100001", "Client Alpha inc.", "Client Alpha inc.", "", "", "alpha@client.example",
         "", "customer", "Active", "Comptes clients", "10 rue Alpha", "Québec", "Canada", "G1A 1A1"],
        ["77199000000100002", "Client Bêta", "Client Bêta", "", "", "", "", "customer", "Active", "",
         "", "", "", ""],
        ["77199000000100003", "Ambigu Ltée", "Ambigu Ltée", "", "", "", "", "customer", "Active", "",
         "", "", "", ""],
        # Même nom une fois normalisé que « Client Alpha inc. » : une AUTRE fiche.
        ["77199000000100004", "Client Alpha Ltée", "Client Alpha Ltée", "", "", "", "", "customer",
         "Active", "", "", "", "", ""],
        # Même raison sociale, deux contacts de Books (nom d'affichage unique).
        ["77199000000100005", "Hydro Delta (Mtl)", "Hydro Delta", "", "", "", "", "vendor", "Active",
         "", "", "", "", ""],
        ["77199000000100006", "Hydro Delta (Qc)", "Hydro Delta", "", "", "", "", "vendor", "Active",
         "", "", "", "", ""],
    ]),
    "Personnes_à_contacter": (["Customer ID", "Customer Name", "First Name", "Last Name", "EmailID",
                               "Phone", "Contact Person ID", "Designation"], [
        ["77199000000100001", "Client Alpha inc.", "Dany", "Alpha", "dany@client.example", "",
         "77199000000110001", "Comptable"],
    ]),
    "Article": (["Item ID", "Item Name", "SKU", "Description", "Rate", "Account", "Account Code",
                 "Purchase Rate", "Purchase Account", "Product Type", "Status"], [
        ["77199000000200001", "Conseil", "", "Heures de conseil", 100.0, "Ventes", "", "", "",
         "service", "Active"],
        # Deux articles au même SKU : deux produits, jamais un seul.
        ["77199000000200002", "Atelier court", "ATL", "", 300.0, "Ventes", "", "", "", "service",
         "Active"],
        ["77199000000200003", "Atelier long", "ATL", "", 600.0, "Ventes", "", "", "", "service",
         "Active"],
    ]),
    "Facture": (["Invoice Date", "Invoice ID", "Invoice Number", "Invoice Status", "Customer ID",
                 "Customer Name", "Is Inclusive Tax", "Due Date", "PurchaseOrder", "Currency Code",
                 "Total", "Adjustment", "Adjustment Description", "Adjustment Account",
                 "Entity Discount Amount", "Shipping Charge", "Round Off", "Item Name", "Item Desc",
                 "Quantity", "Discount", "Discount Amount", "Item Price", "Product ID", "Account",
                 "Account Code", "Item Tax", "Item Tax %", "Accounts Receivable", "Notes"], [
        [J, "F1", "FAC-0001", "Closed", "77199000000100001", "Client Alpha inc.", "false", J + 30, "BC-9",
         "CAD", 270.0, -10.0, "Geste commercial", "Autres charges", 0.0, 0.0, 0.0, "Conseil",
         "Janvier", 2.0, "0.00", 0.0, 100.0, "77199000000200001", "Ventes", "", "Taxe test", "15",
         "Comptes clients", "Merci"],
        [J, "F1", "FAC-0001", "Closed", "77199000000100001", "Client Alpha inc.", "false", J + 30, "BC-9",
         "CAD", 270.0, -10.0, "Geste commercial", "Autres charges", 0.0, 0.0, 0.0, "Frais",
         "", 1.0, "0.00", 0.0, 50.0, "", "Ventes", "", "", "", "Comptes clients", "Merci"],
        [J + 1, "F2", "FAC-0002", "Void", "77199000000100002", "Client Bêta", "false", J + 31, "",
         "CAD", 115.0, 0.0, "", "", 0.0, 0.0, 0.0, "Conseil", "", 1.0, "0.00", 0.0, 100.0, "",
         "Ventes", "", "Taxe test", "15", "", ""],
        [J + 2, "F3", "FAC-0003", "Overdue", "77199000000100003", "Ambigu Ltée", "false", J + 32, "",
         "CAD", 115.0, 0.0, "", "", 0.0, 0.0, 0.0, "Conseil", "", 1.0, "0.00", 0.0, 100.0, "",
         "Ventes", "", "Taxe test", "15", "", ""],
        [J + 3, "F4", "FAC-0004", "Overdue", "77199000000100001", "Client Alpha inc.", "false", J + 33,
         "", "CAD", 107.0, 0.0, "", "", 0.0, 0.0, 0.0, "Conseil", "", 1.0, "0.00", 0.0, 100.0, "",
         "Ventes", "", "Groupe inconnu", "7", "", ""],
    ]),
    "Facture_fournisseur": (["Bill Date", "Due Date", "Bill ID", "Vendor Name", "Bill Number",
                             "Currency Code", "Total", "Adjustment", "Adjustment Description",
                             "Adjustment Account", "Is Inclusive Tax", "Bill Status", "Item Name",
                             "Account", "Account Code", "Description", "Quantity", "Rate",
                             "Discount", "Discount Amount", "Tax Name", "Tax Percentage",
                             "Product ID", "Accounts Payable", "Vendor Notes"], [
        [J + 5, J + 35, "B1", "Fournisseur Gamma", "FOURN-77", "CAD", 92.0, 0.0, "", "", "false",
         "Draft", "", "↳ Fournitures de bureau", "51000", "Papier", 1.0, 80.0, "0.00", 0.0,
         "Taxe test", "15", "", "Comptes fournisseurs", ""],
        [J + 6, J + 36, "B2", "Fournisseur Gamma", "FOURN-78", "CAD", 23.0, 0.0, "", "", "false",
         "Open", "", "Fournitures de bureau", "", "Encre", 1.0, 20.0, "0.00", 0.0, "Taxe test", "15",
         "", "Comptes fournisseurs", ""],
        # Deux fournisseurs, chacun sa facture « 1001 » (cellule NUMÉRIQUE).
        [J + 13, J + 43, "B3", "Hydro Delta (Qc)", 1001.0, "CAD", 115.0, 0.0, "", "", "false",
         "Open", "", "Autres charges", "", "Électricité", 1.0, 100.0, "0.00", 0.0, "Taxe test", "15",
         "", "Comptes fournisseurs", ""],
        [J + 13, J + 43, "B4", "Hydro Delta (Mtl)", 1001.0, "CAD", 115.0, 0.0, "", "", "false",
         "Pending Approval", "", "Autres charges", "", "Électricité", 1.0, 100.0, "0.00", 0.0,
         "Taxe test", "15", "", "Comptes fournisseurs", ""],
    ]),
    "Paiement_de_client": (["Payment Number", "CustomerPayment ID", "Mode", "CustomerID", "Amount",
                            "Bank Charges", "Reference Number", "Currency Code", "Customer Name",
                            "Date", "Deposit To", "Deposit To Account Code",
                            "Montant appliqué à la facture", "Invoice Number"], [
        ["1", "P1", "Transfert bancaire", "77199000000100001", 270.0, "0.000", "", "CAD",
         "Client Alpha inc.", J + 10, "Compte courant", "10100", 270.0, "FAC-0001"],
        ["2", "P2", "Comptant", "77199000000100001", 107.0, "0.000", "", "CAD", "Client Alpha inc.",
         J + 11, "Remboursements des employés", "", 107.0, "FAC-0004"],
    ]),
    "Paiement_de_fournisseur": (["Payment Number", "VendorPayment ID", "Mode", "Amount",
                                 "Reference Number", "Currency Code", "Bank Charges", "Date",
                                 "Vendor Name", "Paid Through", "Paid Through Account Code",
                                 "Bill Amount", "Bill Number", "Bill ID"], [
        ["1", "VP1", "Comptant", 23.0, "", "CAD", 0.0, J + 12, "Fournisseur Gamma", "Petite caisse",
         "", 23.0, "FOURN-78", ""],
        # Sans « Bill ID » : le numéro seul, départagé par le fournisseur.
        ["2", "VP2", "Transfert bancaire", 115.0, "", "CAD", 0.0, J + 14, "Hydro Delta (Qc)",
         "Compte courant", "", 115.0, 1001.0, ""],
        # Désigne une facture absente de la sauvegarde (« B9 ») qui porte le
        # même numéro qu'une facture importée : rien ne se règle au hasard.
        ["3", "VP3", "Comptant", 23.0, "", "CAD", 0.0, J + 15, "Fournisseur Gamma", "Petite caisse",
         "", 23.0, "FOURN-78", "B9"],
    ]),
    "Dépenses": (["Expense Date", "Expense Description", "Expense Account", "Expense Account Code",
                  "Paid Through", "Paid Through Account Code", "Vendor", "Entry Number",
                  "Currency Code", "Is Inclusive Tax", "Tax Name", "Tax Percentage", "Tax Amount",
                  "Expense Amount", "Total", "Reference#", "Expense Reference ID"], [
        [J + 7, "Papeterie", "Fournitures de bureau", "", "Remboursements des employés", "", "", "1",
         "CAD", "false", "", "", 0.0, 40.0, 40.0, "", "E1"],
        [J + 8, "Imprimante", "Fournitures de bureau", "", "Compte courant", "", "", "2", "CAD",
         "false", "Taxe test", "15", 15.0, 100.0, 115.0, "R-2", "E2"],
    ]),
    "Journal": (["Journal Number", "Journal Date", "Journal ID", "Status", "Reference Number",
                 "Notes", "Debit", "Credit", "Account", "Account Code", "Contact Name",
                 "Description"], [
        ["J-1", J + 9, "JR1", "published", "", "Reclassement", 25.0, 0.0, "Autres charges", "",
         "", ""],
        ["J-1", J + 9, "JR1", "published", "", "Reclassement", 0.0, 25.0, "Compte courant", "",
         "", ""],
    ]),
    # Classeur présent et non repris : il doit figurer au relevé.
    "Projets": (["Project ID", "Project Name"], [["X1", "Projet fictif"]]),
}


def classeur(entetes, lignes):
    wb = xlwt.Workbook()
    sh = wb.add_sheet("Feuille1")
    for c, h in enumerate(entetes):
        sh.write(0, c, h)
    for r, ligne in enumerate(lignes, 1):
        for c, v in enumerate(ligne):
            sh.write(r, c, v)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def main():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for nom, (entetes, lignes) in FEUILLES.items():
            z.writestr("%s.xls" % nom, classeur(entetes, lignes))
    sortie = pathlib.Path(__file__).with_name("books_fictif.zip")
    sortie.write_bytes(buf.getvalue())
    print(sortie, len(buf.getvalue()))


if __name__ == "__main__":
    main()
