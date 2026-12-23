"""« Faire le ménage » : traiter ce qui dort depuis longtemps.

Mesuré sur une base réelle le 2026-09-13 : **1 420 des 1 528 lignes en boîte ont
plus de 90 jours**, et aucune n'a plus d'un an. Ce n'est plus une boîte de
réception, c'est un dépôt.

⚠️ L'assistant COMPTE avant de faire, et le compte se recalcule quand on change
le nombre de jours. Un bouton qui traite 1 420 lignes sans montrer combien est
un bouton qu'on n'ose pas appuyer, donc un bouton qui ne sert pas.

⚠️ Il ne touche ni au serveur IMAP ni à l'état « lu ». « Traité » veut dire
« hors de ma boîte » et rien d'autre, ici comme ailleurs dans le module, et
c'est réversible d'un « Remettre en boîte ».
"""
from odoo import _, api, fields, models
from odoo.exceptions import UserError

PLAFOND = 5000


class BfEmailCleanup(models.TransientModel):
    _name = "bf.email.cleanup"
    _description = "Handle emails that have been sitting"

    days = fields.Integer(
        string="Older than (days)",
        default=90,
        required=True,
    )
    keep_questions = fields.Boolean(
        string="Spare those that ask a question",
        default=True,
        help="The `is_question` signal comes from Dabbish & Kraut 2006: a "
             "question is about four times more likely to await a reply. "
             "It is the only safety net, and it is checked by default.",
    )
    keep_to_me = fields.Boolean(
        string="Spare those addressed directly to me",
        default=False,
        help="`is_to_me`: I am in \"To\", not just in copy.",
    )
    match_count = fields.Integer(
        string="Emails targeted",
        compute="_compute_match_count",
    )
    sample = fields.Text(
        string="Preview",
        compute="_compute_match_count",
    )

    @api.depends("days", "keep_questions", "keep_to_me")
    def _compute_match_count(self):
        for wiz in self:
            lignes = wiz._targets(limit=10)
            wiz.match_count = wiz.env["bf.email"].search_count(wiz._domain())
            wiz.sample = "\n".join(
                "%s  %s  %s" % (
                    fields.Datetime.to_string(l.date)[:10] if l.date else "?",
                    (l.email_from or "")[:40],
                    (l.subject or _("(no subject)"))[:50],
                )
                for l in lignes
            ) or _("Nothing matches.")

    def _domain(self):
        self.ensure_one()
        jours = max(int(self.days or 0), 1)
        limite = fields.Datetime.subtract(fields.Datetime.now(), days=jours)
        domaine = self.env["bf.email"]._inbox_domain() + [
            ("user_id", "=", self.env.uid),
            ("date", "<", limite),
        ]
        if self.keep_questions:
            domaine.append(("is_question", "=", False))
        if self.keep_to_me:
            domaine.append(("is_to_me", "=", False))
        return domaine

    def _targets(self, limit=None):
        self.ensure_one()
        return self.env["bf.email"].search(
            self._domain(), limit=limit or PLAFOND, order="date asc")

    def action_clean(self):
        self.ensure_one()
        lignes = self._targets()
        if not lignes:
            raise UserError(_("Nothing matches: the inbox is already up "
                              "to date."))
        nombre = len(lignes)
        # ⚠️ `action_archive` du module, pas celui d'Odoo : c'est lui qui pose
        # `is_handled` et déclenche la recopie IMAP. `active` reste vrai, la
        # ligne n'est pas jetée.
        lignes.action_archive()
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "title": _("Cleanup done"),
                "message": _("%s email(s) taken out of the inbox. \"Back "
                             "to inbox\" brings them back.", nombre),
                "type": "success",
                "sticky": False,
                "next": {"type": "ir.actions.act_window_close"},
            },
        }
