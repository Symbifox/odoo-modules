# -*- coding: utf-8 -*-
"""Sauvegarde Zoho CRM FICTIVE, construite en mémoire pour les essais.

Les en-têtes sont ceux d'une vraie sauvegarde d'organisation francophone
(mesurés le 2026-12-21) ; les données sont inventées.
"""
import base64
import csv
import io
import zipfile

ID = "Id de l’enregistrement"

COMPTES = [
    {ID: "zcrm_100", "Nom du Compte": "Érablière Fictive inc.", "Téléphone": "819 555-0101",
     "Site Web": "erabliere.example", "Description": "Client <b>fidèle</b>",
     "Rue de facturation": "1 rang des Érables", "Ville de facturation": "Sherbrooke",
     "Région de facturation": "QC", "Code postal de facturation": "J1H 0A1",
     "Pays de facturation": "CANADA", "Société Mère du Compte.id": ""},
    # Société sans adresse : Odoo lui donnerait celle de son premier contact.
    {ID: "zcrm_101", "Nom du Compte": "Atelier Sans Adresse", "Téléphone": "",
     "Site Web": "", "Description": "", "Rue de facturation": "", "Ville de facturation": "",
     "Région de facturation": "", "Code postal de facturation": "", "Pays de facturation": "",
     "Société Mère du Compte.id": "zcrm_100"},
]
FOURNISSEURS = [
    {ID: "zcrm_200", "Nom du Fournisseur": "Fournitures Imaginaires", "Téléphone": "",
     "E-mail": "ventes@fournitures.example", "Site Web": "", "Description": "", "Rue": "",
     "Ville": "Montréal", "Région": "Québec", "Code postal": "", "Pays": "Canada"},
]
CONTACTS = [
    # Même adresse que sa société, autre graphie de région : type contact.
    {ID: "zcrm_300", "Prénom": "Alex", "Nom": "Fictif", "Nom complet": "Alex Fictif",
     "Nom du Compte.id": "zcrm_100", "Nom du Fournisseur.id": "", "E-mail": "alex@erabliere.example",
     "Titre": "Directeur", "Téléphone": "", "Portable": "", "Description": "",
     "Rue de correspondance": "1 rang des Érables", "Ville de correspondance": "Sherbrooke",
     "Région de correspondance": "Québec", "Code postal de correspondance": "J1H0A1",
     "Pays de correspondance": "Canada"},
    # Adresse propre : doit la garder.
    {ID: "zcrm_301", "Prénom": "Sam", "Nom": "Gagnon", "Nom complet": "Sam Gagnon",
     "Nom du Compte.id": "zcrm_100", "Nom du Fournisseur.id": "", "E-mail": "sam@erabliere.example",
     "Titre": "", "Téléphone": "", "Portable": "", "Description": "",
     "Rue de correspondance": "99 rue du Bureau", "Ville de correspondance": "Magog",
     "Région de correspondance": "QC", "Code postal de correspondance": "J1X 0B2",
     "Pays de correspondance": "Canada"},
    # Premier contact d'une société sans adresse.
    {ID: "zcrm_302", "Prénom": "Kim", "Nom": "Roy", "Nom complet": "Kim Roy",
     "Nom du Compte.id": "zcrm_101", "Nom du Fournisseur.id": "", "E-mail": "kim@atelier.example",
     "Titre": "", "Téléphone": "", "Portable": "", "Description": "",
     "Rue de correspondance": "5 rue Perso", "Ville de correspondance": "Granby",
     "Région de correspondance": "QC", "Code postal de correspondance": "J2G 0C3",
     "Pays de correspondance": "Canada"},
    {ID: "zcrm_303", "Prénom": "Lou", "Nom": "Côté", "Nom complet": "Lou Côté",
     "Nom du Compte.id": "", "Nom du Fournisseur.id": "zcrm_200", "E-mail": "",
     "Titre": "", "Téléphone": "", "Portable": "", "Description": "",
     "Rue de correspondance": "", "Ville de correspondance": "", "Région de correspondance": "",
     "Code postal de correspondance": "", "Pays de correspondance": ""},
]
PISTES = [
    {ID: "zcrm_400", "Société": "Ferme Inventée", "Prénom": "Max", "Nom": "Lavoie",
     "Nom complet": "Max Lavoie", "Titre": "", "E-mail": "max@ferme.example", "Téléphone": "",
     "Portable": "", "Site Web": "", "Origine du Prospect": "Salon", "Statut du Prospect": "",
     "Description": "", "Est converti": "false", "Rue": "", "Ville": "", "Région": "",
     "Code postal": "", "Pays": ""},
    {ID: "zcrm_401", "Société": "Déjà Convertie", "Prénom": "", "Nom": "X", "Nom complet": "X",
     "Titre": "", "E-mail": "", "Téléphone": "", "Portable": "", "Site Web": "",
     "Origine du Prospect": "", "Statut du Prospect": "", "Description": "", "Est converti": "true",
     "Rue": "", "Ville": "", "Région": "", "Code postal": "", "Pays": ""},
]
OPPORTUNITES = [
    {ID: "zcrm_500", "Nom de l’Opportunité": "Agrandissement", "Montant": "12500",
     "Date de clôture": "2027-03-31", "Nom du Compte.id": "zcrm_100", "Nom du Contact.id": "",
     "Étape": "Qualification", "Probabilité": "20", "Description": ""},
]
PRODUITS = [
    {ID: "zcrm_600", "Nom de Produit": "Accompagnement", "Code Produit": "ACC-1",
     "Prix unitaire": "105", "Produit Actif": "true", "Description": ""},
]
RENCONTRES = [
    # 19 h à Toronto (heure normale) = minuit UTC le lendemain.
    {ID: "zcrm_700", "Titre": "Visite", "Emplacement": "Sherbrooke", "Nom du contact.id": "zcrm_300",
     "Relatif à.id": "", "Hôte.id": "zcrm_900", "Description": "", "Toute la journée": "false",
     "De": "2025-01-15 19:00:00", "Au": "2025-01-15 20:00:00"},
    {ID: "zcrm_701", "Titre": "Salon", "Emplacement": "", "Nom du contact.id": "", "Relatif à.id": "",
     "Hôte.id": "", "Description": "", "Toute la journée": "true",
     "De": "2025-06-10 00:00:00", "Au": "2025-06-10 23:59:59"},
    # Dans le futur, avec un invité : aucune invitation ne doit partir.
    {ID: "zcrm_702", "Titre": "Suivi", "Emplacement": "", "Nom du contact.id": "",
     "Relatif à.id": "", "Hôte.id": "", "Description": "", "Toute la journée": "false",
     "De": "2099-01-01 10:00:00", "Au": "2099-01-01 11:00:00"},
]
INVITES = [
    {ID: "zcrm_710", "Titre.id": "zcrm_702", "Nom du Participant.id": "zcrm_301",
     "Participant Name.Module": "Contacts", "E-mail": ""},
    {ID: "zcrm_711", "Titre.id": "zcrm_702", "Nom du Participant.id": "",
     "Participant Name.Module": "Email", "E-mail": "inconnu@nulle-part.example"},
]
APPELS = [
    {ID: "zcrm_800", "Objet": "Relance", "Type d’Appel": "Sortant", "Objectif de l’appel": "",
     "Nom du contact.id": "zcrm_300", "Relatif à.id": "", "Heure de Début de l’Appel": "2024-05-02 09:30:00",
     "Durée de l’Appel": "00:12", "Résultat de l’Appel": "", "Description": "", "Heure de création": ""},
    {ID: "zcrm_801", "Objet": "Orphelin", "Type d’Appel": "", "Objectif de l’appel": "",
     "Nom du contact.id": "", "Relatif à.id": "", "Heure de Début de l’Appel": "2024-05-02 09:30:00",
     "Durée de l’Appel": "", "Résultat de l’Appel": "", "Description": "", "Heure de création": ""},
]
NOTES = [
    {ID: "zcrm_850", "Titre de la remarque": "Préférence", "Contenu de la remarque":
     "Aime le <script>sirop</script>\nlivré en mars", "ID de parent.id": "zcrm_300",
     "Parent Id.Module": "Contacts", "Heure de création": "2023-11-20 14:00:00"},
    {ID: "zcrm_851", "Titre de la remarque": "", "Contenu de la remarque": "Note sur l'appel",
     "ID de parent.id": "zcrm_800", "Parent Id.Module": "Calls", "Heure de création": "2024-05-02 10:00:00"},
]
TACHES = [
    {ID: "zcrm_860", "Objet": "Envoyer l'offre", "Date d’échéance": "2024-06-01",
     "Nom du contact.id": "", "Relatif à.id": "zcrm_100", "État": "Achevé", "Priorité": "Haute",
     "Description": "", "Heure de création": "2024-05-20 08:00:00"},
]
COURRIELS = [
    {ID: "zcrm_870", "Objet": "Votre offre", "Nom de l’enregistrement.id": "zcrm_301",
     "Module": "Contacts", "Envoyé à": "sam@erabliere.example", "Cc": "", "Expéditeur": "nous@example.com",
     "Envoyé le": "2024-05-21 08:00:00", "Heure de création": "", "État": "Envoyé"},
]
USAGERS = [{ID: "zcrm_900", "E-mail": "admin@yourcompany.example.com"}]


def _csv(lignes):
    entetes = []
    for ligne in lignes:
        for k in ligne:
            if k not in entetes:
                entetes.append(k)
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=entetes)
    w.writeheader()
    w.writerows(lignes)
    return buf.getvalue().encode("utf-8-sig")


def sauvegarde_crm(**remplacements):
    """ZIP de sauvegarde Zoho CRM. `remplacements` : module → lignes."""
    modules = {
        "Accounts": COMPTES, "Vendors": FOURNISSEURS, "Contacts": CONTACTS, "Leads": PISTES,
        "Potentials": OPPORTUNITES, "Products": PRODUITS, "Meetings": RENCONTRES,
        "Invitees": INVITES, "Calls": APPELS, "Notes": NOTES, "Tasks": TACHES,
        "Emails": COURRIELS, "Users": USAGERS,
    }
    modules.update(remplacements)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("Metadata/BackupDetails.properties",
                   "VERSION=1.0\nTIMEZONE=America/Toronto\nLOCALE=fr_FR\n")
        for nom, lignes in modules.items():
            if lignes is not None:
                z.writestr("Data/%s_001.csv" % nom, _csv(lignes))
    return base64.b64encode(buf.getvalue())
