{
    "name": "Step-by-Step: beneficiary on the client page",
    "summary": "The progress page names the beneficiary of the mandate, and "
               "speaks its language, when someone else orders and pays",
    # Un pont, et non une dépendance de bf_stepbystep_clients vers
    # bf_project_beneficiary. Le portail est posé sur des bases qui n'ont
    # aucun bénéficiaire, et une dépendance franche y aurait emporté le champ
    # ET le renommage du client standard en « donneur d'ordre » sur tous
    # leurs projets.
    #
    # 🔴 `auto_install` ne pose le pont QUE dans la passe où l'une des deux
    # dépendances est elle-même en train de s'installer. `button_install()`
    # (odoo/addons/base/models/ir_module.py) exige `'to install' in states` :
    # deux dépendances DÉJÀ installées ne le déclenchent pas, et un `-u` ne
    # passe jamais par cette branche. Le pont reste alors `uninstalled`, SANS
    # une ligne d'erreur. Une pose doit donc le nommer en `-i`, toujours ;
    # `auto_install` ne sert qu'au locataire qui installera plus tard l'un des
    # deux, et à ne RIEN poser là où un seul des deux existe.
    # 18.0.1.1.0 : le destinataire choisi du code d'accès. ⚠️ Exige
    # bf_stepbystep_clients >= 18.0.2.12.0, qui porte le champ, sa garde et la
    # purge (`_progression_otp_destinataire_choisi`, `_progression_otp_oublier`).
    # 18.0.1.2.0 : nommer, changer ou retirer le bénéficiaire remplace
    #   l'adresse de la page, comme changer le client au module porteur ; la
    #   fiche du bénéficiaire rattachée ailleurs, supprimée ou fusionnée aussi.
    #   ⚠️ Exige bf_stepbystep_clients >= 18.0.2.13.0
    #   (`_progression_champs_de_la_partie`, `_progression_domaine_des_mandats_de`).
    # 18.0.1.2.1 : essais seulement. Le code part sur le bouton « Send me a
    #   code », plus au chargement. ⚠️ Ses essais exigent
    #   bf_stepbystep_clients >= 18.0.2.13.2 (`demander_le_code`).
    "version": "18.0.1.2.1",
    "category": "Project",
    "website": "https://symbifox.com",
    "author": "Les services de consultation Blue Fox, Inc.",
    "license": "Other proprietary",
    "depends": [
        "bf_stepbystep_clients",
        "bf_project_beneficiary",
    ],
    "installable": True,
    "auto_install": True,
    "application": False,
}
