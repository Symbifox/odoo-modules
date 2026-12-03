# -*- coding: utf-8 -*-
"""18.0.1.3.0 : nature des sujets et sujets de chaque retenue.

- Un sujet qui nomme une société de la base (nous-mêmes) est « nous » ; les
  autres gardent « client », la valeur par défaut posée à la création de la
  colonne. On règle le reste à la main : un nom sans fiche peut être n'importe quoi.
- Les retenues d'avant gardaient le sujet dans le seul motif, une phrase
  traduite (« Sujet : X », « Topic: X »). On relie ce qu'on y reconnaît.
"""


def migrate(cr, version):
    if not version:
        return
    cr.execute("""
        UPDATE bf_flux_sujet s SET nature = 'nous'
          FROM res_company c
         WHERE c.partner_id = s.partner_id
    """)
    cr.execute("SELECT id, liste_id, name FROM bf_flux_sujet")
    for sujet_id, liste_id, nom in cr.fetchall():
        # Égalité sur chaque motif séparé par « , » : un LIKE ferait de « _ »
        # un joker, et « Blue Fox » trouverait « Blue Foxes ».
        cr.execute("""
            INSERT INTO bf_flux_retenue_sujet_rel (retenue_id, sujet_id)
            SELECT r.id, %(sujet)s
              FROM bf_flux_retenue r
             WHERE r.liste_id = %(liste)s
               AND (%(fr)s = ANY(string_to_array(r.motifs, ', '))
                    OR %(en)s = ANY(string_to_array(r.motifs, ', ')))
            ON CONFLICT DO NOTHING
        """, {"sujet": sujet_id, "liste": liste_id,
              "fr": f"Sujet : {nom}", "en": f"Topic: {nom}"})
