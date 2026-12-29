"""Ce qu'on a entendu, ce qu'on fait : la boucle fermée du pulse.

Le suivi d'un détracteur, dans `bf_cx`, se fait personne par personne. Ici, c'est
impossible : le pulse ne sait pas qui a répondu quoi. La boucle se ferme donc en
COLLECTIF : un engagement répond à un résultat publié, et la vague suivante le
rappelle à tout le monde (« depuis la dernière fois »).

🔴 Un engagement ne pointe pas vers une ligne de score. Le cron reconstruit les
scores des vagues, fermées comprises, en effaçant puis recréant les lignes : un
lien vers le score tomberait (ou, en cascade, l'engagement avec). Il porte
l'IDENTITÉ du score (campagne, axe, segment, période) et le retrouve au besoin.

🔴 Il ne répond qu'à un résultat publié et au-dessus du seuil. « Ce qu'on a
entendu » est un texte libre écrit par RH ; l'adosser à un score muet
reviendrait à publier en toutes lettres ce que le seuil retient.
"""

from odoo import api, fields, models
from odoo.exceptions import ValidationError


class PulseCommitment(models.Model):
    _name = "bf.ex.pulse.commitment"
    _description = "Pulse commitment"
    _inherit = "mail.thread"
    _order = "campaign_id desc, sequence, id"

    sequence = fields.Integer(default=10)
    campaign_id = fields.Many2one(
        "bf.ex.pulse.campaign", string="Wave", required=True, ondelete="cascade",
        index=True,
    )
    company_id = fields.Many2one(
        related="campaign_id.company_id", store=True, string="Company",
    )
    metric_id = fields.Many2one(
        "bf.ex.pulse.metric", string="Dimension", required=True, ondelete="restrict",
    )
    segment_key = fields.Char(
        string="Segment",
        help="The segment of the score this commitment answers. Only a "
             "company-wide commitment is shown to everyone, on the next pulse "
             "and on the noticeboard.",
    )
    period_start = fields.Date(
        string="Period",
        help="Continuous campaign: the published period this commitment answers. "
             "Empty for a wave.",
    )
    heard = fields.Text(string="What we heard", required=True, tracking=True)
    action = fields.Text(string="What we are doing", required=True, tracking=True)
    user_id = fields.Many2one(
        "res.users", string="Responsible", required=True, tracking=True,
        default=lambda self: self.env.user,
    )
    date_deadline = fields.Date(string="Deadline", tracking=True)
    state = fields.Selection(
        [("planned", "Planned"), ("ongoing", "Under way"),
         ("done", "Done"), ("dropped", "Dropped")],
        string="Status", default="planned", required=True, tracking=True,
    )
    is_company_wide = fields.Boolean(
        string="Shown to everyone", compute="_compute_is_company_wide", store=True,
    )
    # 🔴 Lus avec les droits de la personne, jamais en superutilisateur : un
    # engagement posé par RPC sur le segment d'un organisateur rendait son
    # score et son nom à RH, que `reader_scope` en écarte.
    score_display = fields.Char(
        string="Published score", compute="_compute_score", compute_sudo=False,
    )
    segment_label = fields.Char(
        string="Team", compute="_compute_score", compute_sudo=False,
    )

    @api.depends("segment_key", "campaign_id.segment_mode", "campaign_id.company_id",
                 "campaign_id.mode")
    def _compute_is_company_wide(self):
        for rec in self:
            rec.is_company_wide = bool(rec.campaign_id) and (
                rec.segment_key or False) in rec.campaign_id._company_wide_keys()

    def _score(self):
        """Le score publié auquel cet engagement répond, s'il est lisible par
        l'appelant ; sinon un ensemble vide.

        ⚠️ Le score d'une vague appartient à sa FENÊTRE (société, fin de
        fenêtre), pas à la vague : deux vagues ouvertes le même jour partagent
        leurs lignes, rattachées à la plus récente. On le cherche donc par la
        fenêtre ; en continu, par la campagne et la période.
        """
        self.ensure_one()
        campagne = self.campaign_id
        domaine = [
            ("metric_id", "=", self.metric_id.id),
            ("segment_key", "=", self.segment_key) if self.segment_key
            else ("segment_key", "in", [False, ""]),
        ]
        if campagne.mode == "continuous":
            domaine += [("campaign_id", "=", campagne.id),
                        ("period_start", "=", self.period_start)]
        else:
            if not campagne.date_open:
                return self.env["bf.ex.pulse.score"]
            domaine += [("company_id", "=", campagne.company_id.id),
                        ("period_end", "=", campagne.date_open),
                        ("campaign_id.mode", "=", "wave")]
        # Avec les droits de l'appelant : un score qu'il ne lit pas n'existe pas
        # pour lui, et la contrainte le refuse comme un score absent.
        return self.env["bf.ex.pulse.score"].search(domaine, order="id desc", limit=1)

    @api.depends("campaign_id", "metric_id", "segment_key", "period_start")
    def _compute_score(self):
        for rec in self:
            score = rec._score() if rec.campaign_id and rec.metric_id else False
            rec.score_display = score.display_score if score else False
            rec.segment_label = score.segment_label if score else False

    def _is_published(self):
        """La campagne a rendu ce résultat public : vague fermée, ou période publiée."""
        self.ensure_one()
        campagne = self.campaign_id
        if campagne.mode == "continuous":
            return bool(self.period_start and campagne.published_until
                        and self.period_start <= campagne.published_until)
        return campagne.state == "closed"

    @api.constrains("campaign_id", "metric_id", "segment_key", "period_start")
    def _check_published_score(self):
        for rec in self:
            if rec.campaign_id.mode == "continuous" and not rec.period_start:
                raise ValidationError(self.env._(
                    "A commitment on a continuous campaign answers one published "
                    "period: set the period."))
            if not rec._is_published():
                raise ValidationError(self.env._(
                    "A commitment answers a published result: close the wave, or "
                    "wait for the period to be published."))
            score = rec._score()
            if not score or not score.is_displayable:
                raise ValidationError(self.env._(
                    "A commitment answers a result above the threshold. Below it, "
                    "what was heard would spell out what the threshold holds back."))

    def _state_label(self):
        self.ensure_one()
        return dict(self._fields["state"]._description_selection(self.env))[self.state]

    @api.model
    def _since_last_time(self, campaign):
        """Les engagements de la vague fermée qui précède `campaign`, pour tous.

        Seulement ceux de toute l'entreprise : un engagement d'équipe montré à
        toute l'organisation dirait à chacun où le problème a été entendu.
        """
        if not campaign or campaign.mode != "wave":
            return self.browse()
        Campaign = self.env["bf.ex.pulse.campaign"].sudo()
        domaine = [
            ("company_id", "=", campaign.company_id.id),
            ("mode", "=", "wave"),
            ("state", "=", "closed"),
            ("id", "!=", campaign.id),
        ]
        if campaign.date_open:
            domaine.append(("date_close", "<=", campaign.date_open))
        precedente = Campaign.search(domaine, order="date_close desc, id desc", limit=1)
        if not precedente:
            return self.browse()
        return self.sudo().search([
            ("campaign_id", "=", precedente.id),
            ("is_company_wide", "=", True),
        ])
