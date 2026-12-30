# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""Les liens existants gardent tout ce qu'ils montraient.

La colonne neuve « seulement les agendas cochés » naît vraie (défaut des
liens neufs) : un lien d'avant, qui montrait tout, n'aurait plus rien montré
de ses agendas non cochés. Les modules d'agendas (pont Nextcloud) reposent
ensuite le choix des liens qui en avaient un.
"""


def migrate(cr, version):
    cr.execute("UPDATE bf_calendar_share_link SET bf_scope_restricted = FALSE")
