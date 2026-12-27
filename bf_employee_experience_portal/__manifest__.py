{
    "name": "Expérience employé — portail",
    "summary": "La personne voit à quoi elle a droit, ce qu'elle a pris et ce "
               "qu'elle attend, et fait ses demandes elle-même",
    "version": "18.0.1.0.0",
    "category": "Human Resources",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",
    "application": False,
    "installable": True,
    "auto_install": True,
    "description": """
Expérience employé — portail
============================

Le socle sert l'administration des avantages. Ce pont donne à la personne sa
propre vue, à l'adresse ``/my/benefits`` : c'est ce qui fait vivre le module
toute l'année plutôt qu'à la rencontre annuelle.

Ce qu'elle y voit
-----------------

* ses droits ouverts ;
* le reste du catalogue, avec la règle qui y donnerait droit ;
* ses demandes et leur état, avec le motif d'un refus ;
* ce qu'elle a pris, y compris ce qu'elle a déclaré et qui attend confirmation ;
* son relevé personnel en PDF, le même que celui du socle.

Ce qu'elle peut faire
---------------------

* demander un avantage qui exige une approbation, si elle y a droit ;
* déclarer un usage d'un avantage qui n'en exige pas, si elle y a droit. La
  ligne arrive en brouillon ; l'administration la confirme.

Étanchéité
----------

⚠️ Une porte de plus sur une donnée sensible : le registre d'usage touche la
santé. Le contrôleur lit en sudo, mais chaque requête est bornée à la fiche
employé de l'utilisateur connecté, et les gabarits ne reçoivent que des
dictionnaires en liste blanche, jamais un enregistrement. À l'écriture, seuls
l'avantage, la date, la quantité, le montant et le texte viennent du
formulaire ; la personne, l'origine et l'état sont forcés côté serveur. Un
identifiant d'avantage hors de ses droits est refusé comme s'il n'existait pas.
""",
    "depends": [
        "bf_employee_experience",
        "portal",
    ],
    "data": [
        "views/portal_templates.xml",
    ],
}
