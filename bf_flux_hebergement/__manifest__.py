# -*- coding: utf-8 -*-
{
    "name": "Flux RSS : exposition à notre pile",
    "summary": "Chaque avis de veille croisé avec les logiciels d'Hébergement et "
               "les services qui tournent : version installée contre version "
               "touchée ; Threat Matrix, bulletin de la pile, vue par client",
    "version": "18.0.1.3.0",
    "category": "Productivity",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    # ⚠️ « Other proprietary » est la valeur que le schéma de manifeste d'Odoo
    # offre pour dire BUSL-1.1 : il n'a pas de valeur BUSL. C'est le fichier
    # LICENSE qui gouverne, pas cette ligne.
    "license": "Other proprietary",
    "installable": True,
    "auto_install": True,
    "depends": ["bf_flux_ia", "hosting_management"],
    "data": [
        "security/ir.model.access.csv",
        "security/bf_wizard_owner_rules.xml",
        "data/flux_blocs.xml",
        "data/flux_categories.xml",
        "data/flux_modeles.xml",
        "views/flux_views.xml",
    ],
    "post_init_hook": "post_init_hook",
    "description": """
Flux RSS : exposition à notre pile
==================================

Un avis de sécurité ne dit rien tant qu'on ne sait pas s'il nous touche. Ce
module fait ce tri, en Python et sans modèle :

* **Le logiciel nommé.** Le texte de l'élément est croisé avec chaque
  logiciel d'Hébergement : son nom, son image Docker, et les noms déclarés
  dans l'onglet « Veille » (ce qu'il embarque : nginx pour Nginx Proxy
  Manager, postgresql pour Odoo). Un logiciel « hors de la veille » n'est
  jamais croisé.
* **Les produits voisins.** Un autre produit peut porter notre nom dans le
  sien (NGINX Unit pour nginx, ONLYOFFICE Workspace pour ONLYOFFICE Docs) ou
  l'embarquer (Zimbra et son paquet OnlyOffice). Déclarés dans le même
  onglet, leurs noms sont retirés du texte avant d'y chercher le nôtre : s'il
  n'y figure plus, l'avis ne nous nomme pas ; s'il y figure encore, le
  logiciel est au plus « possible », jamais « touché », et le détail nomme
  le voisin. Un titre qui ne nomme que le voisin (« NGINX Gateway Fabric
  Vulnerability ») le rend hors pile quand le texte ne cite que notre
  composant (le nginx qu'il embarque), jamais quand il nomme notre logiciel.
* **La version.** Les bornes que le texte donne (« before 6.1.14 »,
  « through 2.6.0 », « fixed in », « jusqu'à ») sont comparées à la version
  installée de chaque service en service, branche par branche.
* **Cinq niveaux** : touché, possible (on ne peut pas trancher), corrigé,
  retiré (le logiciel n'a plus de service actif), hors pile. Le détail dit
  quelles versions sur combien de services.
* **Gen le lit.** L'exposition est posée avant le jugement par IA et entre
  dans ce que le modèle lit de l'élément. Sans exposition, Gen ne présume pas
  que l'élément touche notre pile : l'inventaire ne recense pas tout, et la
  consigne de la liste prime (Docker, par exemple).
* **Elle se relit à l'envoi.** La pile change : une livraison qui s'en sert
  relit l'exposition des éléments qu'elle livre.
* **Les composants ont leur version.** Un avis qui nomme ce qu'un service
  embarque (OpenSSL dans le proxy, PostgreSQL sous Odoo) se tranche sur la
  version relevée dans le conteneur, pas sur celle de l'hôte. Le relevé se
  fait sur l'hôte, par un collecteur qui remet les versions à
  `hosting.service._flux_poser_composants()` ; sans lui, « possible ».
* **Une alerte dès que ça nous touche**, sans attendre le créneau et même si
  la liste n'alerte pas autrement, aux seules personnes qui gèrent
  l'Hébergement, une fois par personne et par élément ou CVE. Gen, qui lit
  l'exposition, garde un veto : écarté ou noté sous 50, rien ne part.
* **Corrigé chez nous** : un correctif rétroporté ne se voit pas dans une
  chaîne de version ; la gestion de l'Hébergement tranche à la main, avec sa
  raison, pour toutes les listes, jusqu'à ce qu'elle rouvre.
* **Une tâche de mise à jour d'un bouton**, dans le projet nommé par le
  paramètre `bf_flux_hebergement.projet_taches_id` : exposition, version
  corrigée lue dans l'avis, services, lien vers l'avis.
* **L'objet du courriel dit l'essentiel** : « Threat Matrix : 1 touché,
  5 possibles (25 éléments) ».
* **Un modèle de liste tiré de la pile** : les versions publiées sur GitHub
  par chaque logiciel en service.

Blocs ajoutés aux livraisons : matrice urgence × exposition, tableau de la
pile nommée, versions en retard et fins de vie. Catégories de départ : Threat
Matrix (deux fois par jour), Bulletin de la pile, Vue par client (interne),
Nouveautés et fins de vie de notre pile.
""",
}
