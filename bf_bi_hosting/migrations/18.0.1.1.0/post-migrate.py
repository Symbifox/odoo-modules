"""« Services down » ne compte que ce qu'une sonde a mesuré en panne.

La mesure est livrée en noupdate : une mise à jour ne relit pas son domaine. On le pose ici,
seulement si la mesure porte encore le domaine livré avant 18.0.1.1.0 (un domaine ajusté à la
main n'est pas écrasé)."""
from odoo import SUPERUSER_ID, api

ANCIEN = "[('state', '=', 'active'), ('is_service_up', '=', False)]"
NOUVEAU = ("[('state', '=', 'active'), ('health_coverage', '=', 'probed'), "
           "('last_health_status', 'in', ['down', 'timeout', 'degraded'])]")


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    measure = env.ref("bf_bi_hosting.measure_services_down", raise_if_not_found=False)
    if measure and (measure.domain or "").replace(" ", "") == ANCIEN.replace(" ", ""):
        measure.domain = NOUVEAU
