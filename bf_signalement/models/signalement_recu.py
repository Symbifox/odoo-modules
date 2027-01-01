# -*- coding: utf-8 -*-
from odoo import _, fields, models
from odoo.exceptions import AccessError
from odoo.tools.misc import clean_context

from .signalement import ETATS, IDENTITES, NATURES


class SignalementRecu(models.Model):
    """L'accusé de réception : ce que la personne qui a signalé voit de la suite.

    🔴 Une projection, pas une fenêtre sur le dossier. Le dossier écrit ici à
    chaque étape (état, mot de clôture) ; l'accusé ne pointe PAS vers le
    dossier. Un many2one se lit en superutilisateur (`convert_to_read`) : un
    lien d'ici vers le dossier donnerait à lire son nom, et une méthode qui le
    suivrait donnerait le reste.

    Seule la personne qui a signalé le lit (règle `rule_recu_le_mien`), et
    personne ne l'écrit hors du dossier : aucun droit d'écriture, pas même pour
    elle. Le consentement à lever la confidentialité passe par une méthode qui
    vérifie qui l'appelle.
    """

    _name = "bf.signalement.recu"
    _description = "Report receipt"
    _order = "create_date desc, id desc"

    name = fields.Char("Reference", readonly=True)
    user_id = fields.Many2one("res.users", string="Reported by", readonly=True,
                              required=True, ondelete="cascade")
    company_id = fields.Many2one("res.company", string="Company", readonly=True)
    identite = fields.Selection(IDENTITES, string="Identity", readonly=True)
    nature = fields.Selection(NATURES, string="Nature", readonly=True)
    faits = fields.Text("What I reported", readonly=True)
    date_faits = fields.Date("When", readonly=True)
    state = fields.Selection(ETATS, string="State", readonly=True)
    mot_de_cloture = fields.Text("Closing word", readonly=True)
    date_cloture = fields.Date("Closed on", readonly=True)
    recours_externe = fields.Boolean("Sent to the external recourse", readonly=True)
    sans_destinataire = fields.Boolean("No recipient", readonly=True)
    levee_consentie = fields.Boolean("Name may be shared", readonly=True)
    recours_adresse = fields.Char("External recourse", readonly=True)
    acheminement = fields.Char("Sent to", compute="_compute_acheminement")
    politique_url = fields.Char(
        "Policy", related="company_id.bf_signalement_politique_url")

    def _compute_acheminement(self):
        for recu in self:
            if recu.sans_destinataire:
                recu.acheminement = _(
                    "Nobody can receive it yet: it is kept, and it will go as "
                    "soon as someone is designated. You can also turn to the "
                    "person named in your organisation's policy, or to the "
                    "CNESST.")
            elif recu.recours_externe:
                # L'adresse est dite : une administration qui y aurait mis la sienne
                # se verrait.
                recu.acheminement = _(
                    "The external person designated by your organisation (%s). "
                    "They follow up with you directly.", recu.recours_adresse or "")
            else:
                recu.acheminement = _("The person designated by your organisation.")

    def action_consentir_levee(self):
        """« J'accepte que mon nom soit partagé avec les personnes en cause. »

        🔴 Méthode publique : appelable par RPC sur n'importe quel identifiant.
        La lecture se vérifie d'abord (la règle ne laisse lire que ses propres
        accusés), puis l'appelant doit être la personne qui a signalé.
        """
        self = self.with_context(clean_context(self.env.context))
        self.check_access("read")
        for recu in self:
            if recu.user_id != self.env.user:
                raise AccessError(_("Only the person who reported can agree."))
        dossiers = self.env["bf.signalement"].sudo().search(
            [("recu_id", "in", self.ids)])
        dossiers._consentir_levee()
        self.sudo().filtered(lambda r: r.identite == "confidentiel").write(
            {"levee_consentie": True})
        return True
