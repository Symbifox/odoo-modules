"""Les téléphones du chronomètre rejoignent « Mes appareils ».

🔴 **Aucun attribut de classe ici, et c'est la leçon de ce fichier.**
``bf_devices`` lit ``self.SOURCES`` et ``self.CAPACITES``, qui se résolvent par
l'ordre de résolution des méthodes vers UNE seule classe. Deux ponts qui
redéfinissent chacun ``SOURCES = Base.SOURCES + (...)`` ne s'additionnent pas :
le dernier chargé gagne, l'autre famille disparaît de la page, et « Tout
retirer » l'oublie. Vérifié à côté de ``bf_nfc_devices`` : la page ne
listait plus que le chronomètre.

On surcharge donc les deux MÉTHODES qui lisent ces attributs : ``super()``
rend ce que les autres ponts ont déjà ajouté, quel que soit l'ordre de
chargement, et on y ajoute notre source.

🔴 ``efface`` reprend ce que le ``/auth/logout`` du module remet à faux :
rien de plus que ``active``. C'est ``bf.timer.device.write`` qui efface le
jeton quand un appareil est désactivé, par ce chemin comme par les autres.
"""
from odoo import api, models

SOURCE = {
    "model": "bf.timer.device",
    "libelle": "Chronomètre",
    "efface": (),
}
MODULE = "bf_timesheet_timer_mobile"
CAPACITE = "Chronomètre"


class RegistreAppareilsChronometre(models.AbstractModel):
    _inherit = "bf.device.registry"

    @api.model
    def _sources_presentes(self):
        sources = list(super()._sources_presentes())
        if SOURCE["model"] in self.env \
                and all(s["model"] != SOURCE["model"] for s in sources):
            sources.append(SOURCE)
        return sources

    @api.model
    def _capacites_par_source(self):
        par_source = super()._capacites_par_source()
        installe = self.env["ir.module.module"].sudo().search_count([
            ("name", "=", MODULE), ("state", "=", "installed"),
        ])
        if installe:
            # Copie de la liste : ne jamais muter ce qu'un autre pont a rendu.
            libelles = list(par_source.get(SOURCE["model"], []))
            if CAPACITE not in libelles:
                libelles.append(CAPACITE)
            par_source[SOURCE["model"]] = libelles
        return par_source
