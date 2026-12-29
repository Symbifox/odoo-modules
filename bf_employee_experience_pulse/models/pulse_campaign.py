"""La vague : ce qu'on demande, à qui, et pendant combien de temps.

Deux modes. La VAGUE invite tout l'effectif d'un coup et publie sur une
fenêtre glissante. La campagne CONTINUE (18.0.1.3.0) reste ouverte : un pont
l'appelle à chaque événement (une rencontre, par exemple) pour inviter les
personnes concernées, et elle publie par période FERMÉE, un mois ou un
trimestre, jamais en glissement.

🔴 Pourquoi jamais en glissement en continu : un score recalculé après chaque
événement se lit par différence. L'écart entre deux lectures, c'est la réponse
des derniers invités. Des périodes qui ne se chevauchent pas n'ont pas d'écart
à lire.
"""

import logging
import random
from datetime import date, timedelta

from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools.misc import get_lang

_logger = logging.getLogger(__name__)


# Champs qu'une campagne continue ouverte ne change plus (voir `write`).
FIGES_CONTINU = {
    "question_ids", "mode", "period_kind", "published_until", "date_open",
    "company_id", "source_key", "score_threshold", "text_threshold",
}
# Une campagne continue ne change d'état que par ses boutons (en sudo) :
# revenue au brouillon, elle échappait au gel.
ETAT_CONTINU = {"state", "date_close"}
# Du plus fermé au plus ouvert : un réglage de lecture ne monte pas.
RANG_LECTURE = {"owner": 0, "manager": 1, "hr": 2}


class PulseCampaign(models.Model):
    _name = "bf.ex.pulse.campaign"
    _description = "Pulse wave"
    _inherit = ["mail.thread"]
    _order = "date_open desc, id desc"

    name = fields.Char(string="Wave", required=True, tracking=True)
    company_id = fields.Many2one(
        "res.company", string="Company", required=True,
        default=lambda self: self.env.company,
    )
    state = fields.Selection(
        [("draft", "Draft"), ("open", "Open"), ("closed", "Closed")],
        string="Status", default="draft", required=True, tracking=True,
    )
    date_open = fields.Date(string="Opened on", tracking=True)
    date_close = fields.Date(string="Closed on", tracking=True)
    mode = fields.Selection(
        [("wave", "Wave"), ("continuous", "Continuous")],
        string="Mode", default="wave", required=True,
        help="A wave invites everyone at once. A continuous campaign stays "
             "open and invites the people concerned by each event, then "
             "publishes by closed period.",
    )
    source_key = fields.Char(
        string="Source", readonly=True, copy=False,
        help="Set by the bridge that feeds this continuous campaign "
             "(\"meeting\" for meetings). One open campaign per source "
             "and company.",
    )
    period_kind = fields.Selection(
        [("month", "Monthly"), ("quarter", "Quarterly")],
        string="Publication", default="month", required=True,
        help="Continuous campaign: results are published once the period "
             "is over, for that period alone. A quarter clears the "
             "threshold more easily, a month shows changes sooner.",
    )
    grace_days = fields.Integer(
        string="Grace period (days)", default=7, required=True,
        help="Days after the end of a period during which late responses "
             "are still accepted, before the period is published.",
    )
    published_until = fields.Date(
        string="Published up to", readonly=True, copy=False,
        help="Last day of the last published period. A link whose event "
             "falls in a published period no longer accepts responses.",
    )
    weekly_cap = fields.Integer(
        string="Invitations per person per week", default=2, required=True,
        help="Continuous campaign: beyond this number of invitations over "
             "the last seven days (all continuous campaigns of the company), "
             "a person is not invited again. Fatigue is what kills an "
             "always-on survey.",
    )
    sampling_rate = fields.Integer(
        string="Sampling (%)", default=100, required=True,
        help="Share of eligible people who receive each invitation, drawn "
             "at random. Below 100, everyone is asked less often.",
    )
    reader_scope = fields.Selection(
        [
            ("owner", "The owner only"),
            ("manager", "The owner and their manager"),
            ("hr", "The owner, their manager and HR"),
        ],
        string="Who reads a person's results", default="owner", required=True,
        help="Continuous campaign: who reads the results of a segment that "
             "belongs to someone (an organizer, for meetings). The "
             "company-wide result stays with HR. Once the campaign is open, "
             "this setting can only be tightened: the people who answered "
             "were told who would read. To loosen it, close the campaign and "
             "open a new one.",
    )
    question_ids = fields.Many2many(
        "bf.ex.pulse.question", string="Questions asked",
        help="Three to five questions are enough. A long questionnaire "
             "gets answered once.",
    )
    segment_mode = fields.Selection(
        [("company", "The whole company"), ("department", "By department")],
        string="Breakdown", default="company", required=True,
        help="Breaking results down by department only makes sense above "
             "the threshold: below it, every segment stays silent and the "
             "table is empty.",
    )

    score_threshold = fields.Integer(
        string="Score threshold", default=5, required=True,
        help="Number of respondents below which a numeric score is not "
             "shown. Five: stricter than the three the market uses, and "
             "never to be lowered.",
    )
    text_threshold = fields.Integer(
        string="Comment threshold", default=5, required=True,
        help="Number of respondents below which written comments are not "
             "shown. Higher than the score threshold, because a verbatim "
             "comment gives its author away by their style.",
    )
    window_days = fields.Integer(
        string="Rolling window (days)", default=90, required=True,
        help="Scores aggregate the waves of the last N days. That is what "
             "lets a small team reach the threshold over the quarter "
             "instead of never over the week.",
    )

    invitation_ids = fields.One2many(
        "bf.ex.pulse.invitation", "campaign_id", string="Invitations",
    )
    commitment_ids = fields.One2many(
        "bf.ex.pulse.commitment", "campaign_id", string="Commitments",
    )
    invitation_count = fields.Integer(
        string="People invited", compute="_compute_counters",
    )
    response_count = fields.Integer(
        string="Responses received", compute="_compute_counters",
        help="The number of people who have responded. Never which ones, "
             "never when.",
    )
    # ⚠️ Échelle 0 à 100 : une vue ne lui met jamais `widget="percentage"`,
    # qui attend 0 à 1 et multiplie par cent.
    response_rate = fields.Float(
        string="Response rate (%)", compute="_compute_counters",
    )
    pending_flush_count = fields.Integer(
        string="Awaiting flush", compute="_compute_counters",
        help="Responses in the staging area, not yet counted in the "
             "scores. They are flushed as a batch, in a randomly drawn "
             "order.",
    )

    @api.constrains("score_threshold", "text_threshold")
    def _check_thresholds(self):
        for rec in self:
            if rec.score_threshold < 5:
                raise ValidationError(rec.env._(
                    "A score threshold does not go below five respondents. "
                    "Under that number, a department de-anonymises itself by "
                    "subtraction."
                ))
            if rec.text_threshold < rec.score_threshold:
                raise ValidationError(rec.env._(
                    "The comment threshold cannot be lower than a score's: a "
                    "verbatim comment says more than a number."
                ))

    @api.constrains("mode", "source_key", "company_id", "state")
    def _check_one_source_per_company(self):
        for rec in self.filtered(lambda c: c.source_key and c.state == "open"):
            autres = self.search_count([
                ("id", "!=", rec.id),
                ("source_key", "=", rec.source_key),
                ("company_id", "=", rec.company_id.id),
                ("state", "=", "open"),
            ])
            if autres:
                raise ValidationError(rec.env._(
                    "This company already has an open continuous campaign "
                    "for this source."
                ))

    @api.constrains("weekly_cap", "sampling_rate", "grace_days")
    def _check_fatigue_settings(self):
        for rec in self:
            if rec.weekly_cap < 1:
                raise ValidationError(rec.env._(
                    "At least one invitation per person per week, or the "
                    "campaign asks nobody."
                ))
            if rec.sampling_rate < 1 or rec.sampling_rate > 100:
                raise ValidationError(rec.env._(
                    "Sampling is a percentage, from 1 to 100."
                ))
            if rec.grace_days < 0:
                raise ValidationError(rec.env._(
                    "The grace period cannot be negative."
                ))

    def write(self, vals):
        """Une campagne continue ouverte garde son calendrier et sa promesse.

        🔴 Les questions : les personnes derrière un score se comptent sur les
        invitations, en supposant que chacune a répondu à TOUTES les questions
        à échelle ou à choix.
        🔴 Le calendrier (`period_kind`, `published_until`, `date_open`) :
        passer du mois au trimestre, ou remettre `published_until` à zéro,
        republiait une période déjà lue (lecture par différence) et rouvrait
        ses liens. `readonly` ne protège que l'écran : RH écrit par RPC.
        Seule la publication elle-même, en superutilisateur, avance
        `published_until`.
        🔴 `reader_scope` se resserre, jamais ne se relâche : les personnes
        ont répondu sous une promesse, la période en cours se lirait sous
        une autre.
        """
        if not self.env.su:
            figes = FIGES_CONTINU & set(vals)
            for rec in self:
                if "mode" in vals and rec.state != "draft" and vals["mode"] != rec.mode:
                    raise UserError(rec.env._(
                        "A campaign keeps its mode once it is open."))
                continu = "continuous" in (rec.mode, vals.get("mode"))
                if continu and ETAT_CONTINU & set(vals):
                    raise UserError(rec.env._(
                        "A continuous campaign opens and closes with its "
                        "buttons only."))
                if rec.mode != "continuous" or rec.state == "draft":
                    continue
                if figes:
                    raise UserError(rec.env._(
                        "The questions, the mode and the calendar of a "
                        "continuous campaign are fixed once it is open. Close "
                        "it and open a new one."
                    ))
                if "reader_scope" in vals and RANG_LECTURE.get(
                        vals["reader_scope"], 99) > RANG_LECTURE[rec.reader_scope]:
                    raise UserError(rec.env._(
                        "Who reads the results can only be tightened once the "
                        "campaign is open: the people who answered were told "
                        "who would read. Close it and open a new one."
                    ))
        return super().write(vals)

    @api.constrains("window_days")
    def _check_window(self):
        for rec in self:
            if rec.window_days < 1:
                raise ValidationError(
                    "La fenêtre glissante se compte en jours, au moins un."
                )

    @api.depends("invitation_ids", "invitation_ids.used")
    def _compute_counters(self):
        Staging = self.env["bf.ex.pulse.staging"].sudo()
        for rec in self:
            # En sudo : la règle `rule_invitation_continuous` cache le registre
            # du continu, ses totaux restent lisibles.
            invitations = rec.sudo().invitation_ids
            rec.invitation_count = len(invitations)
            rec.response_count = len(invitations.filtered("used"))
            rec.response_rate = (
                100.0 * rec.response_count / rec.invitation_count
                if rec.invitation_count else 0.0
            )
            staged = Staging.search_read(
                [("campaign_id", "=", rec.id)], ["token"],
            )
            rec.pending_flush_count = len({row["token"] for row in staged})

    # ------------------------------------------------------------------
    # Cycle de vie
    # ------------------------------------------------------------------

    def _target_employees(self):
        """Les personnes invitées : l'effectif actif de la société."""
        self.ensure_one()
        return self.env["hr.employee"].search([
            ("company_id", "=", self.company_id.id),
        ])

    def _company_wide_keys(self):
        """Les clés de segment qui veulent dire « toute l'entreprise ».

        🔴 Une vague ne produit jamais de ligne sans segment : en mode
        « toute l'entreprise », chacun porte `company-<id>`. En mode « par
        département », `company-<id>` ne désigne que les personnes SANS
        département : ce n'est pas l'entreprise, c'est un reste, et il ne se
        montre pas à tous. Le pont du babillard ne cherchait que la clé vide
        et ne posait donc jamais de carte.
        """
        self.ensure_one()
        cles = [False, ""]
        if self.mode == "wave" and self.segment_mode == "company":
            cles.append("company-%s" % self.company_id.id)
        return cles

    def _segment_of(self, employee):
        self.ensure_one()
        if self.segment_mode == "department" and employee.department_id:
            return "dept-%s" % employee.department_id.id
        return "company-%s" % self.company_id.id

    def action_open(self):
        """Ouvre la vague et tire un jeton par personne."""
        Invitation = self.env["bf.ex.pulse.invitation"].sudo()
        for rec in self:
            if rec.state != "draft":
                raise UserError(
                    "Une vague ne s'ouvre qu'une fois. Celle-ci est déjà %s."
                    % dict(rec._fields["state"]._description_selection(rec.env))[rec.state].lower()
                )
            if not rec.question_ids:
                raise UserError(
                    "Une vague sans question ne mesure rien. Choisissez au "
                    "moins une question."
                )
            rec.question_ids._check_choices_complete()
            if rec.mode == "continuous":
                # Personne n'est invité à l'ouverture : les invitations naissent
                # des événements, par `_bf_pulse_invite`.
                rec.sudo().write({
                    "state": "open",
                    "date_open": fields.Date.context_today(rec),
                })
                rec.message_post(body=rec.env._(
                    "Continuous campaign opened. Invitations will follow the "
                    "events."
                ))
                continue
            employees = rec._target_employees()
            if not employees:
                raise UserError(
                    "Aucune personne à inviter dans cette société."
                )
            Invitation.create([
                {
                    "campaign_id": rec.id,
                    "employee_id": employee.id,
                    "token": Invitation._new_token(),
                    "segment_key": rec._segment_of(employee),
                }
                for employee in employees
            ])
            rec.write({
                "state": "open",
                "date_open": fields.Date.context_today(rec),
            })
            rec.message_post(
                body="Vague ouverte. %s personnes invitées."
                     % len(employees)
            )
        return True

    def action_close(self):
        """Ferme la vague et verse ce qui reste au sas, seuil ou pas."""
        for rec in self:
            if rec.state != "open":
                raise UserError("Seule une vague ouverte se ferme.")
            rec.sudo().write({
                "state": "closed",
                "date_close": fields.Date.context_today(rec),
            })
            if rec.mode == "continuous":
                # La période en cours se publie telle quelle : elle ne
                # chevauche aucune autre, donc rien ne se lit par différence.
                rec._publish_periods(until=rec._period_bounds(
                    fields.Date.context_today(rec))[1])
                rec.message_post(body=rec.env._(
                    "Continuous campaign closed. %(n)s responses out of "
                    "%(total)s invitations.",
                    n=rec.response_count, total=rec.invitation_count,
                ))
                continue
            rec._flush_staged(force=True)
            rec.message_post(
                body="Vague fermée. %s réponses sur %s invitations."
                     % (rec.response_count, rec.invitation_count)
            )
            rec._rebuild_scores()
        return True

    # ------------------------------------------------------------------
    # Le versement, qui est tout l'intérêt du module
    # ------------------------------------------------------------------

    def _flush_staged(self, force=False, period_until=None):
        """Verse le sas dans le registre définitif, en ordre tiré au hasard.

        Tant que le lot compte moins de répondants que le seuil des
        commentaires, rien ne bouge : verser une réponse seule la daterait par
        son rang. `force` n'est employé qu'à la fermeture de la vague, où
        l'attente n'a plus d'objet.
        """
        Staging = self.env["bf.ex.pulse.staging"].sudo()
        Answer = self.env["bf.ex.pulse.answer"].sudo()
        versees = 0
        for rec in self:
            domaine = [("campaign_id", "=", rec.id)]
            if period_until:
                domaine.append(("period", "<=", period_until))
            staged = Staging.search(domaine)
            if rec.mode == "continuous" and rec.published_until:
                # 🔴 Une réponse d'une période DÉJÀ publiée (arrivée pendant la
                # passe de publication, avant que son lien se ferme) changerait
                # un résultat déjà lu : l'écart serait sa réponse. Elle ne
                # quitte donc jamais le sas.
                tardives = staged.filtered(
                    lambda r, borne=rec.published_until: r.period and r.period <= borne)
                if tardives:
                    _logger.info(
                        "Pulse : %s ligne(s) tardive(s) écartée(s), campagne %s.",
                        len(tardives), rec.id)
                    tardives.unlink()
                    staged -= tardives
            if not staged:
                continue
            repondants = len(set(staged.mapped("token")))
            if not force and repondants < rec.text_threshold:
                continue
            vals = [
                {
                    "campaign_id": rec.id,
                    "company_id": rec.company_id.id,
                    "question_id": row.question_id.id,
                    "metric_id": row.question_id.metric_id.id,
                    "segment_key": row.segment_key,
                    "period": (row.period or rec.date_open
                               or fields.Date.context_today(rec)),
                    "value_scale": row.value_scale,
                    "value_choice_id": row.value_choice_id.id,
                    "value_text": row.value_text,
                }
                for row in staged
            ]
            random.shuffle(vals)
            Answer.create(vals)
            staged.unlink()
            versees += len(vals)
        return versees

    @api.model
    def _cron_flush_and_score(self):
        """Passe périodique : verse ce qui peut l'être, recalcule les scores."""
        # Sans langue au contexte (travail planifié, passerelle de courriel), le suivi au fil et
        # les libellés stockés sortaient en anglais depuis la bascule de la source.
        if not self.env.lang:
            self = self.with_context(lang=get_lang(self.env).code)
        campaigns = self.search([("state", "in", ("open", "closed"))])
        vagues = campaigns.filtered(lambda c: c.mode == "wave")
        continues = campaigns - vagues
        versees = campaigns._flush_staged()
        vagues._rebuild_scores()
        # 🔴 Une campagne continue ne recalcule RIEN entre deux publications :
        # c'est ce qui empêche la lecture par différence.
        continues.filtered(lambda c: c.state == "open")._publish_due_periods()
        _logger.info(
            "Pulse : %s réponses versées, scores recalculés sur %s vagues.",
            versees, len(campaigns),
        )
        return True

    def _rebuild_scores(self):
        """Une seule reconstruction par FENÊTRE, pas une par vague.

        Deux vagues d'une même société ouvertes le même jour partagent leur
        fenêtre : les recalculer toutes les deux referait deux fois le même
        travail, et la seconde effacerait la première. On ne garde donc que la
        vague la plus récente de chaque fenêtre, qui sert de référence.
        """
        Score = self.env["bf.ex.pulse.score"].sudo()
        fenetres = {}
        for rec in self.filtered(lambda c: c.mode == "wave"):
            if not rec.date_open:
                continue
            cle = (rec.company_id.id, rec.date_open, rec.window_days)
            precedente = fenetres.get(cle)
            if not precedente or rec.id > precedente.id:
                fenetres[cle] = rec
        for rec in fenetres.values():
            Score._rebuild_for_campaign(rec)
        return True

    # ------------------------------------------------------------------
    # Envoi
    # ------------------------------------------------------------------

    def action_send_invitations(self):
        """Envoie le lien personnel à qui n'a pas encore répondu.

        La relance vise `used = False`. Le module sait donc qui n'a pas
        répondu, et c'est assumé : sans ça, une relance sursollicite ceux qui
        ont déjà joué le jeu. Ce qu'il ne sait pas, c'est ce qu'ont répondu
        les autres.
        """
        template = self.env.ref(
            "bf_employee_experience_pulse.mail_template_pulse_invite",
            raise_if_not_found=False,
        )
        if not template:
            raise UserError("Le gabarit d'invitation est introuvable.")
        envoyes = 0
        for rec in self:
            if rec.state != "open":
                raise UserError(
                    "Une vague qui n'est pas ouverte n'a pas de lien à "
                    "envoyer."
                )
            if rec.mode == "continuous":
                raise UserError(rec.env._(
                    "A continuous campaign sends its links itself, event by "
                    "event."
                ))
            for invitation in rec.invitation_ids.filtered(lambda i: not i.used):
                if not invitation.employee_id.work_email:
                    continue
                # Le gabarit n'a pas de langue : sans elle, l'invitation sortait dans la langue de qui
                # l'envoie (un appel sans langue la mettait en anglais pour tout le personnel). La
                # langue de la personne invitée, sinon celle de la société.
                emp = invitation.employee_id
                lang = get_lang(rec.env, emp.user_id.lang or emp.work_contact_id.lang
                                or rec.company_id.partner_id.lang).code
                invitation._bf_pulse_send(template, lang)
                envoyes += 1
            rec.message_post(body="%s invitations mises à la file." % envoyes)
        return envoyes

    # ------------------------------------------------------------------
    # Campagne continue
    # ------------------------------------------------------------------

    def _period_bounds(self, day):
        """Premier et dernier jour de la période qui contient `day`."""
        self.ensure_one()
        if self.period_kind == "quarter":
            debut = date(day.year, 3 * ((day.month - 1) // 3) + 1, 1)
            fin = debut + relativedelta(months=3) - timedelta(days=1)
        else:
            debut = date(day.year, day.month, 1)
            fin = debut + relativedelta(months=1) - timedelta(days=1)
        return debut, fin

    def _recent_invitation_counts(self, employees, today):
        """Invitations reçues sur sept jours, toutes campagnes continues de la société."""
        self.ensure_one()
        Invitation = self.env["bf.ex.pulse.invitation"].sudo()
        groupes = Invitation._read_group(
            [
                ("employee_id", "in", employees.ids),
                ("campaign_id.mode", "=", "continuous"),
                ("campaign_id.company_id", "=", self.company_id.id),
                ("invited_on", ">=", today - timedelta(days=6)),
            ],
            ["employee_id"], ["__count"],
        )
        return {employee.id: count for employee, count in groupes}

    def _bf_pulse_invite(self, employees, segment_keys, occurrence_key,
                         event_date=None, template=None, once_per_key=None):
        """Invite des personnes à propos d'un événement. Point d'entrée des ponts.

        `segment_keys` : les segments où la réponse comptera, du plus fin au plus
        large (« series-… org-… company-… »). `occurrence_key` : l'événement,
        pour qu'un renvoi n'invite pas deux fois. Rend les invitations créées.

        Ce qui écarte une personne, dans l'ordre : déjà invitée à cet
        événement, période de l'événement déjà publiée, plafond de la semaine
        atteint, puis le tirage de l'échantillon.

        `once_per_key` : un segment où la personne ne répond qu'UNE fois par
        période. 🔴 Le score d'un segment est une moyenne de LIGNES : une
        personne présente à huit rencontres d'un même organisateur pesait huit
        fois, et l'organisateur, qui connaît les présences, lui attribuait le
        résultat.
        """
        self.ensure_one()
        Invitation = self.env["bf.ex.pulse.invitation"].sudo()
        if self.mode != "continuous" or self.state != "open":
            return Invitation
        today = fields.Date.context_today(self)
        event_date = event_date or today
        period_start, period_end = self._period_bounds(event_date)
        if self.published_until and period_end <= self.published_until:
            return Invitation
        # 🔴 La publication commence à la période d'ouverture : un événement
        # d'avant (un compte rendu envoyé en retard) recevrait des réponses
        # qu'aucune publication ne lirait jamais.
        if self.date_open and period_start < self._period_bounds(self.date_open)[0]:
            return Invitation
        employees = employees.filtered(
            lambda e: e.company_id == self.company_id and e.active)
        if not employees:
            return Invitation
        # Un même événement n'invite qu'une fois, même si la campagne a été
        # fermée puis remplacée : toutes les campagnes continues de la source.
        deja = set(Invitation.search([
            ("campaign_id.company_id", "=", self.company_id.id),
            ("campaign_id.mode", "=", "continuous"),
            ("campaign_id.source_key", "=", self.source_key),
            ("occurrence_key", "=", occurrence_key),
            ("employee_id", "in", employees.ids),
        ]).mapped("employee_id").ids)
        if once_per_key:
            deja |= {
                inv.employee_id.id
                for inv in Invitation.search([
                    ("campaign_id", "=", self.id),
                    ("period_start", "=", period_start),
                    ("employee_id", "in", employees.ids),
                ])
                if once_per_key in inv._segment_keys()
            }
        recentes = self._recent_invitation_counts(employees, today)
        tirage = random.SystemRandom()
        vals = []
        for employee in employees:
            if employee.id in deja:
                continue
            if recentes.get(employee.id, 0) >= self.weekly_cap:
                continue
            if self.sampling_rate < 100 and tirage.randrange(100) >= self.sampling_rate:
                continue
            vals.append({
                "campaign_id": self.id,
                "employee_id": employee.id,
                "token": Invitation._new_token(),
                "segment_key": " ".join(segment_keys),
                "occurrence_key": occurrence_key,
                "period_start": period_start,
                "invited_on": today,
            })
        invitations = Invitation.create(vals) if vals else Invitation
        if invitations and template:
            for invitation in invitations:
                emp = invitation.employee_id
                if not emp.work_email:
                    continue
                lang = get_lang(self.env, emp.user_id.lang or emp.work_contact_id.lang
                                or self.company_id.partner_id.lang).code
                invitation._bf_pulse_send(template, lang)
        return invitations

    def _publication_due_until(self, today):
        """Dernier jour de la dernière période dont la grâce est écoulée."""
        self.ensure_one()
        debut, _fin = self._period_bounds(today - timedelta(days=self.grace_days))
        return debut - timedelta(days=1)

    def _publish_due_periods(self):
        today = fields.Date.context_today(self)
        for rec in self:
            rec._publish_periods(until=rec._publication_due_until(today))
        return True

    def _publish_periods(self, until):
        """Publie chaque période complète jusqu'à `until`, une seule fois.

        Pour chaque période : verse le sas de la période (seuil ou pas, la
        période est close), calcule ses scores, avance `published_until`,
        puis laisse les ponts réagir (`_bf_pulse_after_publication`).
        """
        Score = self.env["bf.ex.pulse.score"].sudo()
        for rec in self:
            if not rec.date_open:
                continue
            debut = (rec.published_until + timedelta(days=1)
                     if rec.published_until
                     else rec._period_bounds(rec.date_open)[0])
            while True:
                p_debut, p_fin = rec._period_bounds(debut)
                if p_fin > until:
                    break
                rec._flush_staged(force=True, period_until=p_fin)
                scores = Score._rebuild_continuous(rec, p_debut, p_fin)
                # En superutilisateur : `write` refuse ce champ à tout autre.
                rec.sudo().write({"published_until": p_fin})
                rec._bf_pulse_after_publication(p_debut, p_fin, scores)
                debut = p_fin + timedelta(days=1)
        return True

    def _bf_pulse_after_publication(self, period_start, period_end, scores):
        """Crochet des ponts, appelé une fois par période publiée."""
        return True

    # Crochets de segmentation, que les ponts complètent -------------------

    def _segment_parent(self, key):
        """Le segment qui contient `key`, ou None. Sert au masquage par complément.

        Sans pont, aucun segment n'en contient un autre.
        """

    def _segment_access(self, key):
        """Qui lit le score d'un segment : propriétaire, lecteurs, RH.

        Un segment sans propriétaire (la société, un département) se lit par
        RH comme avant. Un pont qui crée des segments nominatifs (un
        organisateur) les déclare ici, selon `reader_scope`.
        """
        return {"owner_user_id": False, "reader_user_ids": [], "hr_visible": True}
