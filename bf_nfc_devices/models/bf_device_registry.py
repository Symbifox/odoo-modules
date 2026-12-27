"""Les pastilles rejoignent « Mes appareils ».

⚠️ ``SOURCES`` et ``CAPACITES`` sont des attributs de classe, pas des champs :
on les rallonge en important la classe de base plutôt qu'en les recopiant. Une
copie divergerait au premier ajout fait dans ``bf_devices``.

🔴 ``efface`` reprend, champ pour champ, ce que le ``/logout`` du module remet à
faux. Celui des pastilles ne fait que désactiver l'appareil : aucun jeton de
poussée à effacer, donc rien de plus à nommer ici. Révoquer depuis la page et se
déconnecter depuis le téléphone laissent exactement le même enregistrement.
"""
from odoo import models

from odoo.addons.bf_devices.models.bf_device_registry import RegistreAppareils as Base


class RegistreAppareilsPastilles(models.AbstractModel):
    _inherit = "bf.device.registry"

    SOURCES = Base.SOURCES + (
        {
            "model": "bf.nfc.device",
            "libelle": "Pastilles",
            "efface": (),
        },
    )

    CAPACITES = Base.CAPACITES + (
        {
            "module": "bf_nfc",
            "libelle": "Pastilles NFC",
            "sources": ("bf.nfc.device",),
        },
    )
