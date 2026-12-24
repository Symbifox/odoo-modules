from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class EmployerScope(models.AbstractModel):
    """La portée d'un objet de l'employeur : l'unité si une convention s'en
    mêle, la société sinon.

    🔴 Une société sans syndicat a quand même des obligations légales
    (affichage des normes du travail, politique de harcèlement, équité
    salariale), un comité de santé et de sécurité et des affichages internes.
    Exiger une unité la forçait à inventer un syndicat pour s'en servir. L'unité
    est donc facultative, et c'est la SOCIÉTÉ qui porte la portée, règles
    d'enregistrement multi-société comprises.

    Quand une unité est choisie, la société la suit, et une garde refuse
    qu'elles divergent : un objet rattaché à une unité vit dans la société de
    l'unité, comme avant.

    ⚠️ `company_id` n'a PAS de `default=` : un défaut sur un champ calculé
    éditable passe avant le calcul, et une obligation créée avec l'unité d'une
    autre société que la société active prendrait la société active, puis
    tomberait sur la garde. Le repli sur la société active se fait dans le
    calcul, seulement quand il n'y a pas d'unité.
    """

    _name = "bf.labour.employer.scope"
    _description = "Employer scope: unit or company"

    unit_id = fields.Many2one(
        "bf.labour.unit", string="Bargaining unit",
        ondelete="cascade", index=True,
        help="If left empty, the record applies to the whole company, "
             "unionized or not.",
    )
    company_id = fields.Many2one(
        "res.company", string="Company", required=True, index=True,
        compute="_compute_company_id", store=True, readonly=False,
        precompute=True,
        # Un champ calculé ne se recopie pas par défaut. Sans ceci, la
        # reconduction d'une obligation sans unité tomberait dans la société
        # ACTIVE de la personne qui la marque faite, pas dans la sienne.
        copy=True,
        help="Follows the unit when there is one. Without a unit, it "
             "determines which company the record belongs to.",
    )

    @api.depends("unit_id.company_id")
    def _compute_company_id(self):
        for record in self:
            if record.unit_id:
                record.company_id = record.unit_id.company_id
            elif not record.company_id:
                record.company_id = self.env.company

    @api.constrains("unit_id", "company_id")
    def _check_unit_company(self):
        for record in self:
            if record.unit_id and record.unit_id.company_id != record.company_id:
                raise ValidationError(_(
                    "The unit “%(unite)s” belongs to %(sienne)s, not to "
                    "%(autre)s. A record attached to a unit lives in the "
                    "unit's company; without a unit, it applies to the "
                    "chosen company.",
                    unite=record.unit_id.display_name,
                    sienne=record.unit_id.company_id.display_name,
                    autre=record.company_id.display_name,
                ))
