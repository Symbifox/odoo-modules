# -*- coding: utf-8 -*-
{
    "name": "Cartographie de processus — portail client",
    # 18.0.1.0.2 : le fichier d'une ressource se sert par la règle de la route
    #   du code QR (`_piece_publique`, `_corps_a_rendre`). La pièce d'un autre
    #   dossier, posée sur une ressource héritée, ne sort plus par le portail ;
    #   une procédure tenue dans Odoo s'ouvre au lieu de boucler sur l'étape.
    "version": "18.0.1.0.2",
    "category": "Services/Project",
    "summary": "Le client lit sa cartographie dans son portail : le tracé,"
               " ce que chaque étape ouvre, et pourquoi elle existe",
    "description": """
Cartographie de processus — portail client
==========================================

Une carte qui ne sort pas de l'atelier n'est qu'un dessin. Ce module la met
entre les mains de celui dont elle décrit le travail.

* **Le tracé, navigable.** Le même dessin que le backend et que le PDF,
  posé en SVG **par le serveur**. Aucun JavaScript, donc rien à charger, une
  page qui s'imprime et qui tient sur un téléphone d'atelier. Cliquer un
  sous-processus ouvre son niveau.
* **Ce que l'étape ouvre.** La pastille ambre mène aux documents de l'étape,
  servis par la même règle que la page du code QR imprimé.
* **Pourquoi l'étape existe.** Les éléments de matrice rattachés au nœud,
  champ par champ : la décision, son motif, ce qui a été écarté, les
  conséquences. Les notes internes ne sortent pas.
* **La carte à emporter** : PDF, BPMN 2.0 et `.drawio`.

Accès
-----
Un utilisateur portail voit les cartes de son partenaire commercial. Un lien
à jeton ouvre une carte sans compte, ce qui permet de l'envoyer par courriel
ou de la mettre derrière un code QR. **Une carte ne part au portail que si
`Visible au portail` est coché** : porter le nom d'un client ne suffit pas.
""",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",
    "depends": ["bf_process", "portal"],
    "data": [
        "views/portal_templates.xml",
        "views/bf_process_views.xml",
    ],
    "installable": True,
    "application": False,
    "auto_install": False,
}
