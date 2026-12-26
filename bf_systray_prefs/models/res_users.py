import json

from odoo import api, fields, models


class ResUsers(models.Model):
    _inherit = "res.users"

    # JSON list of systray registry keys this user has chosen to hide.
    bf_systray_hidden = fields.Char(
        string="Hidden systray icons",
        size=4096,
        default="[]",
        help="JSON list of the systray icon keys hidden for this user.",
    )

    @api.model
    def bf_get_systray_prefs(self):
        """Return the calling user's list of hidden systray keys."""
        raw = self.env.user.sudo().bf_systray_hidden or "[]"
        try:
            data = json.loads(raw)
        except (ValueError, TypeError):
            return []
        return [str(k) for k in data] if isinstance(data, list) else []

    @api.model
    def bf_set_systray_prefs(self, keys):
        """Persist the calling user's hidden systray keys (own record only)."""
        if not isinstance(keys, (list, tuple)):
            keys = []
        # Bound both the number of keys and the length of each (registry keys
        # are short) so a client cannot bloat its own user row.
        clean = [str(k)[:64] for k in keys][:50]
        self.env.user.sudo().bf_systray_hidden = json.dumps(clean)
        return True

    # ── Disposition de la barre ───────────────────────────────────────────────
    # Un dictionnaire JSON : l'ordre choisi, les icônes rangées dans « Plus » et
    # l'interrupteur du rangement automatique. Les icônes masquées restent dans
    # `bf_systray_hidden`, que les versions d'avant lisent déjà.
    # Sans `size` : un Char borné TRONQUE en silence, et un JSON coupé se relit
    # comme {} (la disposition perdue). Les bornes sont posées à l'écriture.
    bf_systray_layout = fields.Char(
        string="Systray layout",
        default="{}",
        help="JSON: order of the systray icons, icons kept in the More band, "
             "and whether icons that do not fit move there by themselves.",
    )

    @staticmethod
    def _bf_cles(valeur):
        """Une liste de clés propre et bornée, quoi que le client envoie."""
        if not isinstance(valeur, (list, tuple)):
            return []
        return [str(k)[:64] for k in valeur][:50]

    @api.model
    def bf_get_systray_layout(self):
        """Disposition complète de l'usager courant : masquées, « Plus », ordre, auto."""
        raw = self.env.user.sudo().bf_systray_layout or "{}"
        try:
            data = json.loads(raw)
        except (ValueError, TypeError):
            data = {}
        if not isinstance(data, dict):
            data = {}
        return {
            "hidden": self.bf_get_systray_prefs(),
            "more": self._bf_cles(data.get("more")),
            "order": self._bf_cles(data.get("order")),
            "auto": data.get("auto", True) is not False,
        }

    @api.model
    def bf_set_systray_layout(self, layout):
        """Enregistre la disposition de l'usager courant (sa propre fiche seulement)."""
        if not isinstance(layout, dict):
            layout = {}
        self.bf_set_systray_prefs(layout.get("hidden", []))
        self.env.user.sudo().bf_systray_layout = json.dumps({
            "more": self._bf_cles(layout.get("more")),
            "order": self._bf_cles(layout.get("order")),
            "auto": layout.get("auto", True) is not False,
        })
        return True
