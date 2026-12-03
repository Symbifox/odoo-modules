# -*- coding: utf-8 -*-
"""18.0.1.4.0 : « Une ligne par CVE » vaut pour toutes les catégories, sauf le
résumé simple, qui garde le format d'avant à l'identique. Ses données sont en
noupdate : la montée ne les relit pas."""


def migrate(cr, version):
    cr.execute("UPDATE bf_flux_categorie SET fusionner_cve = FALSE WHERE code = 'resume_simple'")
