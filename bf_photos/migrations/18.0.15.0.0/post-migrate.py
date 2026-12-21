"""18.0.15.0.0: a page made before keeps its map closed on arrival.

A new page has its map on and open on arrival; a page already made, whose visitors know it with
the map waiting for its button, stays that way until its author ticks "Map open on arrival".
"""


def migrate(cr, version):
    if not version:
        return
    cr.execute("UPDATE bf_photo_page SET map_open = false WHERE map_open IS DISTINCT FROM false")
