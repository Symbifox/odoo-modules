"""Garde du découpage du courriel de feedback après rendez-vous : voir end-migrate.

Ce que le découpage exige se vérifie ICI, avant qu'Odoo inscrive la version :
il valide chaque module avant d'écrire sa version, et les `end-` jouent après
tout le graphe ; une erreur levée là ne désinscrirait rien, et le découpage ne
rejouerait jamais. bf_cx 18.0.1.14.1 ou plus doit être sur le disque (son
`coquille`, et son `rating_send_request` qui fait suivre au rail des
évaluations la mise en page du gabarit), et la mise en page commune en base.
"""

MODULE = "bf_cx_appointment"
VERSION = "18.0.1.3.1"


def migrate(cr, version):
    if not version:
        return
    try:
        from odoo.addons.bf_cx.coquille import exiger_mise_en_page
    except ImportError as erreur:
        raise RuntimeError(
            "%s %s : bf_cx 18.0.1.14.1 ou plus requis sur le disque (bf_cx.coquille "
            "introuvable). Sans lui, le rail des évaluations enverrait le corps "
            "découpé sous la mise en page légère : montée refusée, rien n'est "
            "inscrit." % (MODULE, VERSION)) from erreur
    exiger_mise_en_page(cr, MODULE, VERSION)
