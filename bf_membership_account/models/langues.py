"""Choisir une langue que la base sait rendre.

Odoo 18 refuse un environnement dans une langue inactive (« Invalid language
code ») : une langue lue sur un contact, une société ou un reçu peut avoir été
désactivée depuis. On prend la première langue ACTIVE des candidates ; à défaut,
une langue active de la même famille (en_CA désactivée -> en_US), fr_CA et en_US
d'abord ; sinon False.
"""

PREFEREES = ("fr_CA", "en_US")


def premiere_langue_active(env, *candidates):
    actives = [code for code, _name in env["res.lang"].get_installed()]
    for lang in candidates:
        if lang and lang in actives:
            return lang
    for lang in candidates:
        if not lang:
            continue
        famille = lang.split("_")[0]
        voisines = sorted((c for c in actives if c.split("_")[0] == famille),
                          key=lambda c: (c not in PREFEREES, c))
        if voisines:
            return voisines[0]
    return False
