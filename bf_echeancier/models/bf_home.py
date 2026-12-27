from datetime import timedelta

from odoo import _, api, fields, models


class BfHome(models.AbstractModel):
    _inherit = "bf.home"

    @api.model
    def get_home_data(self):
        """Une bande de plus, « Ce qui s'en vient », toujours en dernier.

        Elle ne touche ni la phrase d'en-tête ni l'ordre des autres : ce qui
        s'en vient n'est pas ce qui presse, et l'accueil est ordonné par qui
        est bloqué. Une bande vide disparaît, comme les autres.
        """
        data = super().get_home_data()
        rows = self._safe(self._c_echeancier)
        if rows:
            data["bands"].append({
                "key": "next", "title": _("Ce qui s'en vient"),
                "q": _("les routines des prochaines semaines"),
                "rows": rows, "sev": "calm", "count": len(rows),
            })
        return data

    def _c_echeancier(self):
        resume = self.env["bf.echeancier"].get_resume(days=7)
        if not resume["prochains"] and not resume["semaine_chargee_n"]:
            return []
        sub = ""
        if resume["semaine_chargee"]:
            debut = fields.Date.from_string(resume["semaine_chargee"])
            sub = _("Semaine la plus chargée : du %(debut)s au %(fin)s (%(n)s)",
                    debut=debut.strftime("%d/%m"),
                    fin=(debut + timedelta(days=6)).strftime("%d/%m"),
                    n=resume["semaine_chargee_n"])
        # `bf_home` exige que toute ligne ait un modèle à ouvrir
        # (test_every_row_can_be_opened). Les tâches récurrentes sont le repli
        # honnête si le correctif JS manquait ; avec lui, `action` l'emporte et
        # ouvre l'échéancier.
        row = self._row(
            "calm", "bf_echeancier",
            _("%s échéance(s) dans les 7 prochains jours") % resume["prochains"],
            sub, str(resume["prochains"]), _("Voir l'échéancier"),
            "project.task", [("recurring_task", "=", True)])
        row["action"] = "bf_echeancier.action_echeancier"
        return [row]
