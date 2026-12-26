# -*- coding: utf-8 -*-
{
    "name": "Cartographie de processus — Gen",
    "version": "18.0.1.0.3",
    "category": "Services/Project",
    "summary": "Raffiner la prose du livrable avec Gen : il propose,"
               " un humain applique, et le tracé n'est jamais touché",
    "description": """
Cartographie de processus — Gen
==================================

`bf_process` porte désormais la prose du livrable : hypothèses, questions
ouvertes, constats. Elle s'écrit à la main, et c'est bien ainsi — mais relire
une carte de sept niveaux pour vérifier qu'aucune hypothèse ne manque est
exactement le genre de travail qu'on remet à plus tard.

Ce module ajoute le bouton **« Raffiner avec Gen »** sur la fiche de
cartographie, sur le même principe que `bf_meeting` : un assistant recueille
des consignes libres, la passe part en arrière-plan, l'état s'affiche sur la
fiche et le résultat est posté au chatter.

Ce que la passe touche, et ce qu'elle ne touche pas
---------------------------------------------------
* Elle travaille **la prose** : les sections du livrable.
* Elle ne touche **jamais le tracé**. Pools, couloirs, nœuds, flux et
  messages viennent des verbatims et ont passé le contrôle qualité ; une
  passe automatique n'a rien à y faire. Ce n'est pas une consigne écrite
  dans un coin : le module prend une empreinte du tracé avant la passe et,
  si elle a bougé, marque la passe en échec et le dit au chatter.

Dépendance à Gen — souple, aux deux niveaux
-----------------------------------------------
* **Au niveau du module** : c'est un module à part. Sans Gen sur
  l'instance, on ne l'installe pas, et `bf_process` ne sait rien de lui.
* **À l'exécution** : le bouton n'apparaît que si la socket du pont répond
  (`bf.ai.bridge.available()`). Gen arrêté, le bouton disparaît au lieu
  d'offrir une promesse qu'on ne tient pas.
    """,
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",
    "depends": [
        "bf_process",
        "bf_ai_bridge",
    ],
    "data": [
        "security/ir.model.access.csv",
        "security/bf_wizard_owner_rules.xml",
        "views/bf_process_genfox_views.xml",
        "wizards/bf_process_refine_wizard_views.xml",
    ],
    "installable": True,
    "application": False,
    # ⚠️ Volontairement FAUX. Un module `auto_install` déposé dans l'arbre
    # s'installe dès que ses dépendances sont là, embarqué par le `-i` ou le
    # `-u` de n'importe quel autre module, lancé par n'importe qui. Le module
    # se retrouverait installé sans que personne l'ait décidé, sans repli
    # pris. La dépendance souple se joue à l'installation et à l'exécution,
    # pas par une installation qui se déclenche toute seule.
    "auto_install": False,
}
