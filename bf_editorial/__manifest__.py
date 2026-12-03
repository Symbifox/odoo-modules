# -*- coding: utf-8 -*-
{
    "name": "Atelier éditorial",
    # 18.0.1.11.0: les libellés sont écrits en anglais dans la source, et
    #   fr_CA.po porte le français. Odoo ne traduit jamais vers en_US,
    #   la langue source : un usager réglé en anglais lisait le module
    #   en français.
    # 18.0.1.12.0 : chemin de publication calculé, finitions à
    #   échéance, approbation du relecteur, version sœur à relire, garde
    #   outrepassable (dérogation sur tous les motifs, « Publier quand même »).
    # 18.0.1.12.1 : le menu et l'action des gabarits de finitions gardaient
    #   leur ancien libellé français (« Gabarits de contrôle »).
    "version": "18.0.1.12.1",
    "category": "Marketing",
    "summary": "Calendrier éditorial, cadence mesurée et contrôles de publication"
               " pour le blogue — l'état se calcule, seules les décisions se stockent",
    "description": """
Atelier éditorial
=================

Odoo Community sait si un billet est publié ou non. Il ne sait rien d'autre :
ni le pilier, ni la cadence, ni ce qui bloque quoi, ni si l'anglais suit. Ce
module ajoute la couche qui manque, et il la calcule au lieu de la recopier.

Le principe de conception tient en une phrase : **ne stocker que les décisions,
dériver tout le reste**. Un calendrier éditorial tenu à la main dérive parce
qu'il recopie des faits (dernière publication, nombre de visites, nombre de
mots) que la base connaît déjà. Ici, ces faits sont des champs calculés.

Fonctionnalités
---------------
* **Entrée éditoriale** rattachée ou non à un billet : angle, promesse,
  audience, mot-clé visé, dépendances de publication, sources et affirmations
  vérifiées, finitions à échéance (visuels, texte alternatif, liens croisés).
* **Chemin de publication** : six jalons calculés depuis les faits (cadrage,
  rédaction, vérification, finitions, relecture, publication), en haut du
  formulaire et sur la carte. L'étape suit d'elle-même le premier jalon non
  franchi, et la carte dit depuis combien de jours l'entrée y est.
* **Approbation du relecteur** : nommée, datée, et périmée dès que le texte
  source change.
* **Version sœur** : un créneau relu repasse « à relire » quand la source
  change sur le fond (paragraphe, intertitre, chiffre, lien), pas à chaque
  coquille.
* **Créneaux de langue** : une entrée porte une version par langue, avec son
  état, ses mots et son slug figé. Une entrée reste incomplète tant que toutes
  ses langues requises ne sont pas sorties, et ce comportement se règle.
  Les cases « Toutes les langues relues » et « Toutes les langues livrées »
  se calculent depuis les créneaux et se cochent aussi : cocher prend la
  décision pour tous les créneaux exigés d'un coup.
* **Proposition du prochain article** : cadence, ratio par pilier, dépendances
  et blocages sont évalués en base, pas dans une note. La recommandation
  s'explique, ligne par ligne.
* **Contrôles déterministes** sans intelligence artificielle : tiret cadratin,
  formules bannies en français et en anglais, titres vides, `th` sans portée,
  images sans texte alternatif, couleurs en ligne à faible contraste,
  marqueurs de rédaction oubliés, plancher de mots, cohérence de structure
  entre créneaux de langue.
* **Garde de pré-vol** : la publication refuse tant que les finitions, la QA,
  les langues ou l'approbation ne sont pas vertes, que la publication soit
  manuelle ou différée. « Publier quand même » passe outre, raison écrite à
  l'appui, et le chatter le dit.
* **Dérogation signée** : quand un motif est acceptable sur cet article-là,
  la direction éditoriale le dit par écrit et le refus cède sur ce motif, mot
  pour mot, y compris à la date planifiée, et jusqu'à ce qu'il change.
* **Réparations mécaniques** : les deux défauts qui n'appellent aucun
  arbitrage (titre vide laissé par l'éditeur, en-tête de tableau sans portée)
  se corrigent d'un bouton, dans toutes les langues.
* **Dérive de version** : un billet qui documente un module signale de lui-même
  que le module a bougé depuis le dernier fact-check.
* **Piliers et sujets** repris de la taxonomie native du blogue, donc visibles
  et filtrables sur le site public sans travail supplémentaire.

Limites assumées
----------------
* Le module tient l'état et les contrôles mécaniques. Il ne juge pas un angle,
  ne décide pas qu'un sujet est mort, et ne remplace pas une relecture.
* Les contrôles de langue portent sur la structure et le vocabulaire, jamais
  sur la qualité d'une traduction.
* Le module ne rédige pas. Il n'écrit dans le contenu d'un billet que pour
  deux réparations mécaniques, énumérées et sans arbitrage possible. Tout ce
  qui demande un jugement — un cadratin à remplacer, une formule à réécrire,
  un visuel qui manque — reste la charge d'un humain.
    """,
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",
    "depends": ["bf_color", 
        "mail",
        "website_blog",
        "utm",
        "link_tracker",
        "project",
    ],
    "data": [
        "security/bf_editorial_security.xml",
        "security/ir.model.access.csv",
        "security/bf_wizard_owner_rules.xml",
        "data/bf_editorial_data.xml",
        "views/bf_editorial_calendar_views.xml",
        "views/bf_editorial_entry_views.xml",
        "views/bf_editorial_satellite_views.xml",
        "views/blog_views.xml",
        "views/res_config_settings_views.xml",
        "wizard/derogation_views.xml",
        "views/menu_views.xml",
        "data/bf_color_rules.xml",
    ],
    "application": True,
    "installable": True,
    "auto_install": False,
}
