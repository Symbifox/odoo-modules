"""La campagne « Rencontres » : ses segments, qui les lit, et la revue des séries.

Les segments s'emboîtent : une série appartient à son organisateur, un
organisateur à la société. Le pulse masque par complément sur cette
hiérarchie, ce qui empêche de lire un organisateur en soustrayant les autres
de la société, ou une rencontre hors série en soustrayant les séries.
"""

import hashlib

from markupsafe import Markup

from odoo import api, fields, models

SOURCE = "meeting"


def cle_societe(company):
    return "company-%s" % company.id


def cle_organisateur(user):
    return "org-%s" % user.id


def cle_serie(user, nom):
    """Clé stable d'une série : l'organisateur et l'empreinte du nom.

    Le nom n'entre pas en clair dans la clé (elle voyage dans les invitations
    et les réponses), et sa casse ou ses espaces ne créent pas une série de
    plus.
    """
    empreinte = hashlib.sha1(" ".join(nom.split()).lower().encode()).hexdigest()[:10]
    return "series-%s-%s" % (user.id, empreinte)


def uid_de(cle):
    """L'utilisateur d'une clé « org-<uid> » ou « series-<uid>-<empreinte> »."""
    try:
        return int(cle.split("-")[1])
    except (IndexError, ValueError):
        return None


class PulseCampaign(models.Model):
    _inherit = "bf.ex.pulse.campaign"

    review_threshold = fields.Integer(
        string="Series review threshold (%)", default=40,
        help="Meetings: when this share of the people present or more find "
             "that an email would have been enough for a recurring series, "
             "its organizer receives a review activity after publication.",
    )

    @api.model
    def _bf_pulse_meeting_campaign(self, company):
        return self.sudo().search([
            ("source_key", "=", SOURCE),
            ("company_id", "=", company.id),
            ("state", "=", "open"),
        ], limit=1)

    @api.model
    def action_bf_pulse_meeting_activate(self):
        """Ouvre la fiche de la campagne « Rencontres » de la société active.

        Sans campagne ouverte ni brouillon, elle naît en BROUILLON : la lecture
        (`reader_scope`) et le rythme (`period_kind`) se choisissent avant
        l'ouverture, parce qu'une campagne ouverte fige son rythme et ne laisse
        que resserrer la lecture. Avant 18.0.1.0.1, le menu l'ouvrait aussitôt
        avec les valeurs par défaut : aucune organisation ne pouvait choisir
        « avec le gestionnaire » ni « trimestriel ». RH l'ouvre ensuite par son
        bouton ; rien ne part avant.
        """
        campagne = self._bf_pulse_meeting_campaign(self.env.company) or self.search([
            ("source_key", "=", SOURCE),
            ("company_id", "=", self.env.company.id),
            ("state", "=", "draft"),
        ], limit=1)
        if not campagne:
            questions = (
                self.env.ref("bf_employee_experience_pulse_meeting.question_meeting_format")
                | self.env.ref("bf_employee_experience_pulse_meeting.question_meeting_comment")
            )
            campagne = self.create({
                "name": self.env._("Meetings"),
                "mode": "continuous",
                "source_key": SOURCE,
                "company_id": self.env.company.id,
                "question_ids": [(6, 0, questions.ids)],
            })
        return {
            "type": "ir.actions.act_window",
            "res_model": "bf.ex.pulse.campaign",
            "res_id": campagne.id,
            "views": [(False, "form")],
            "target": "current",
        }

    # Hiérarchie et lecture -------------------------------------------------

    def _segment_parent(self, key):
        if self.source_key != SOURCE or not key:
            return super()._segment_parent(key)
        if key.startswith("series-"):
            uid = uid_de(key)
            return "org-%s" % uid if uid else None
        if key.startswith("org-"):
            return cle_societe(self.company_id)
        return super()._segment_parent(key)

    def _segment_access(self, key):
        if self.source_key != SOURCE or not key \
                or not key.startswith(("org-", "series-")):
            return super()._segment_access(key)
        user = self.env["res.users"].sudo().browse(uid_de(key) or 0).exists()
        lecteurs = self.env["res.users"]
        if user and self.reader_scope in ("manager", "hr"):
            employes = self.env["hr.employee"].sudo().search([
                ("user_id", "=", user.id),
                ("company_id", "=", self.company_id.id),
            ])
            lecteurs = employes.parent_id.user_id
        return {
            "owner_user_id": user.id if user else False,
            "reader_user_ids": lecteurs.ids,
            "hr_visible": self.reader_scope == "hr",
        }

    # Revue des séries ------------------------------------------------------

    def _bf_pulse_after_publication(self, period_start, period_end, scores):
        res = super()._bf_pulse_after_publication(period_start, period_end, scores)
        if self.source_key != SOURCE:
            return res
        metric = self.env.ref(
            "bf_employee_experience_pulse_meeting.metric_meeting_format",
            raise_if_not_found=False)
        a_revoir = scores.filtered(
            lambda s: s.metric_id == metric and s.is_displayable
            and s.segment_key.startswith("series-") and s.owner_user_id
            and s.flag_share >= self.review_threshold)
        Meeting = self.env["meeting.record"].sudo()
        for score in a_revoir:
            rencontres = Meeting._bf_pulse_meetings_of_series(
                score.segment_key, self.company_id, period_start, period_end)
            if not rencontres:
                continue
            heures = sum(r._bf_pulse_person_hours() for r in rencontres)
            derniere = rencontres.sorted(lambda r: (r.date, r.id))[-1]
            # 🔴 L'activité est posée sur le SCORE de la série, pas sur la
            # rencontre : sur la fiche de la rencontre, sa seule présence disait
            # aux participants que 40 % ou plus avaient jugé qu'un courriel
            # aurait suffi. Le score ne se lit
            # que par son propriétaire et ses lecteurs. Elle ne porte toujours
            # aucun chiffre de l'avis : seulement le coût.
            score.activity_schedule(
                "mail.mail_activity_data_todo",
                user_id=score.owner_user_id.id,
                summary=self.env._("Review the series \"%(serie)s\"",
                                   serie=derniere.series_name),
                note=Markup("<p>%s</p><p>%s</p>") % (
                    self.env._(
                        "The feedback of the people present on this series is "
                        "published for %(debut)s to %(fin)s. Read it in "
                        "Meetings > My meeting feedback.",
                        debut=period_start, fin=period_end),
                    self.env._(
                        "Cost of the series over the period: %(heures)s "
                        "person-hours over %(n)s meetings. Keep it, space it "
                        "out, shorten it or stop it: the decision is yours.",
                        heures=round(heures, 1), n=len(rencontres)),
                ),
            )
        return res
