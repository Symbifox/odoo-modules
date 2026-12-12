{
    "name": "Numériser depuis le téléphone",
    # 18.0.1.2.0 : API à jeton pour Symbifox Mobile (les mêmes gestes
    #   que la page, ouverts au jeton d'appareil). Corrige aussi le lien
    #   « Ouvrir la note » d'un document déposé, qui visait une action absente.
    # 18.0.1.4.0: les libellés sont écrits en anglais dans la source, et
    #   fr_CA.po porte le français. Odoo ne traduit jamais vers en_US,
    #   la langue source : un usager réglé en anglais lisait le module
    #   en français.
    # 18.0.1.4.1 : le cache du service worker passe à v5, pour que le
    #   scan.js corrigé de bf_contact_enrichment 18.0.2.6.5 atteigne les
    #   téléphones qui gardaient l'ancien.
    "version": "18.0.1.4.1",
    "category": "Productivity",
    "summary": "Photographier une carte d'affaires, une facture ou un document "
               "depuis le téléphone, et les ranger dans Odoo",
    "description": """
Numériser depuis le téléphone
=============================

``bf_contact_enrichment`` sert déjà une page autonome et installable à ``/scan``,
faite pour un geste de dix secondes à bout de bras : on photographie une carte
d'affaires, on corrige, on enregistre. Ce module garde cette page et lui ajoute
les deux autres papiers qui traînent dans une poche.

**Une facture.** La photo crée un brouillon de facture fournisseur et s'y
attache dans le fil. La lecture n'est pas faite ici : c'est ``bf_invoice_ocr``
qui lit, quand il sait lire la pièce. Tant qu'il ne sait pas, la facture reste
en attente de lecture plutôt que marquée en erreur — elle sera reprise par le
passage suivant, sans que personne n'ait à y revenir.

**Un document.** La photo va au bloc-notes (``bf.note``), avec un rappel qui
devient une activité, ou directement au fil d'une fiche choisie sur le
téléphone. Le bloc-notes est un tampon : on y dépose debout, on range assis.

Ce que ce module ne fait pas
----------------------------

* **Lire.** Aucune invite, aucun appel au modèle : la lecture appartient aux
  modules qui la portent déjà.
* **Deviner la fiche.** Le sélecteur passe par ``bf.chatter.target``, qui
  n'offre que des fiches lisibles par la personne connectée.
* **Élargir un droit.** Chaque tuile est gardée par le droit du geste qu'elle
  fait : les contacts pour la carte, la facturation pour la facture, le compte
  interne pour le document.
""",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",
    "depends": [
        "bf_contact_enrichment",
        "bf_bloc_notes",
        "account",
    ],
    "data": [
        "security/ir.model.access.csv",
        "views/scan_templates.xml",
        "data/scan_menu.xml",
    ],
    "installable": True,
    "application": True,
}
