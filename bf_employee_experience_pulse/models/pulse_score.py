"""L'agrégat, et la seule porte par laquelle un résultat sort.

Le registre des réponses n'est lisible par personne. Les seuils ne sont donc
pas une politesse d'affichage : la table qu'ils protègent n'a pas d'autre
sortie. Sous le seuil, un score dit « pas assez de réponses », jamais zéro et
jamais une approximation.
"""

from datetime import timedelta

from markupsafe import Markup

from odoo import api, fields, models

SOUS_LE_SEUIL = "Pas assez de réponses"


class PulseScore(models.Model):
    _name = "bf.ex.pulse.score"
    # Un pont peut poser un suivi sur un score (la revue d'une série, pour les
    # rencontres) : l'activité se lit avec le score, donc par ses seuls
    # lecteurs, et non par quiconque lit la fiche d'où il vient. `mail.thread`
    # parce qu'Odoo abonne et avise la personne assignée sur le document.
    _inherit = ("mail.thread", "mail.activity.mixin")
    _description = "Pulse score by dimension and segment"
    _order = "period_end desc, metric_id, segment_key"

    @api.model_create_multi
    def create(self, vals_list):
        # Les vagues recréent leurs scores à chaque passage du cron : ni
        # message de création, ni abonné, ni suivi.
        return super(PulseScore, self.with_context(
            mail_create_nolog=True, mail_create_nosubscribe=True,
            tracking_disable=True)).create(vals_list)

    def message_subscribe(self, partner_ids=None, subtype_ids=None):
        """🔴 Personne ne s'abonne à un score. `mail.followers` se lit par tout
        employé : l'abonné qu'une activité de revue posait disait à chacun
        quelle série d'un organisateur avait franchi le seuil.
        L'activité avise sa personne sans abonnement."""
        return True

    def _message_subscribe(self, partner_ids=None, subtype_ids=None, customer_ids=None):
        return True

    campaign_id = fields.Many2one(
        "bf.ex.pulse.campaign", string="Reference wave", required=True,
        ondelete="cascade", index=True,
    )
    company_id = fields.Many2one(
        "res.company", string="Company", required=True, index=True,
    )
    metric_id = fields.Many2one(
        "bf.ex.pulse.metric", string="Dimension", required=True, ondelete="cascade",
    )
    segment_key = fields.Char(string="Segment", index=True)
    segment_label = fields.Char(string="Team")
    period_start = fields.Date(string="From", required=True)
    period_end = fields.Date(string="Until", required=True)

    @api.depends("metric_id", "segment_label", "period_start", "period_end")
    def _compute_display_name(self):
        """Le nom d'un résultat : axe, équipe, période. Sans lui, le fil d'Ariane
        affichait « bf.ex.pulse.score,6 ». Rien de plus que ce que la fiche
        montre déjà à qui la lit, et aucun champ relationnel ne pointe vers un
        score : ce nom ne se lit pas ailleurs."""
        for rec in self:
            periode = rec.period_start and rec.period_start.strftime("%Y-%m") or ""
            rec.display_name = " · ".join(
                p for p in (rec.metric_id.name, rec.segment_label, periode) if p)

    respondent_count = fields.Integer(
        string="Respondents", required=True, default=0,
        help="Number of distinct responses behind this score, over the "
             "rolling window.",
    )
    # 🔴 Les valeurs brutes ne se lisent pas hors de l'administration
    # technique, même sous le seuil. Sans `groups`, un agent RH
    # lisait `score` par RPC sur un segment d'une personne, et apprenait sa
    # réponse. Tout ce qui s'affiche passe par les valeurs publiées, qui
    # valent zéro sous le seuil du segment.
    score = fields.Float(
        string="Raw score", digits=(3, 1), groups="base.group_system",
    )
    is_displayable = fields.Boolean(string="Above the threshold")
    display_score = fields.Char(
        string="Score", compute="_compute_display", store=False,
    )
    score_publie = fields.Float(
        string="Average score", digits=(3, 1), aggregator="avg",
        compute="_compute_publie", store=True,
        help="The raw score when the segment clears the threshold, zero "
             "otherwise.",
    )

    enps = fields.Float(
        string="Raw eNPS", digits=(4, 0), groups="base.group_system",
    )
    enps_publie = fields.Float(
        string="eNPS", digits=(4, 0), aggregator="avg",
        compute="_compute_publie", store=True,
        help="The raw eNPS when the segment clears the threshold, zero "
             "otherwise.",
    )
    is_enps_metric = fields.Boolean(string="eNPS dimension")

    verbatim_count = fields.Integer(string="Number of comments", default=0)
    verbatims_displayable = fields.Boolean(string="Comments readable")
    # Lecture par segment (campagne continue). Un segment sans propriétaire se
    # lit par RH ; un segment nominatif (un organisateur) par son propriétaire,
    # et au-delà selon le réglage `reader_scope` de la campagne. Les règles
    # d'accès lisent ces trois champs, posés au calcul et jamais à la main.
    owner_user_id = fields.Many2one(
        "res.users", string="Owner", index=True, readonly=True,
        help="The person this segment belongs to, for example the "
             "organizer of the meetings.",
    )
    reader_user_ids = fields.Many2many(
        "res.users", "bf_ex_pulse_score_reader_rel", "score_id", "user_id",
        string="Also readable by", readonly=True,
    )
    hr_visible = fields.Boolean(string="Readable by HR", default=True, readonly=True)
    distribution_html = fields.Html(
        string="Distribution", sanitize=True, readonly=True,
        help="Share of each choice, for a single-choice question. Written "
             "only above the threshold.",
    )
    flag_share = fields.Float(
        string="Signal share (%)", digits=(5, 0), readonly=True,
        help="Share of the signal choice (for example \"an email would "
             "have been enough\"). Zero below the threshold.",
    )
    verbatim_html = fields.Html(
        string="Comments", compute="_compute_verbatims", sanitize=True,
        help="Returns something only above the comment threshold. The "
             "threshold is applied here because the response register is "
             "readable by no role.",
    )

    @api.depends("score", "enps", "is_displayable")
    def _compute_publie(self):
        for rec in self:
            rec.score_publie = rec.score if rec.is_displayable else 0.0
            rec.enps_publie = rec.enps if rec.is_displayable else 0.0

    @api.depends("score_publie", "is_displayable", "enps_publie",
                 "is_enps_metric")
    def _compute_display(self):
        for rec in self:
            if not rec.is_displayable:
                rec.display_score = SOUS_LE_SEUIL
            elif rec.is_enps_metric:
                rec.display_score = "%+d" % round(rec.enps_publie)
            else:
                rec.display_score = "%.1f / 10" % rec.score_publie

    @api.depends("verbatims_displayable", "campaign_id", "metric_id",
                 "segment_key")
    def _compute_verbatims(self):
        Answer = self.env["bf.ex.pulse.answer"].sudo()
        for rec in self:
            if not rec.verbatims_displayable:
                rec.verbatim_html = False
                continue
            domaine = [
                ("company_id", "=", rec.company_id.id),
                ("metric_id", "=", rec.metric_id.id),
                ("segment_key", "=", rec.segment_key),
                ("period", ">=", rec.period_start),
                ("period", "<=", rec.period_end),
                ("value_text", "!=", False),
            ]
            # 🔴 Une clé de segment ne suffit pas à dire d'où vient une réponse :
            # `company-<id>` est la clé d'une vague « toute l'entreprise » ET du
            # segment société d'une campagne continue. Une campagne continue ne
            # lit que ses propres réponses (deux campagnes successives de la même
            # source partagent leurs clés), une vague que celles des vagues.
            if rec.campaign_id.mode == "continuous":
                domaine.append(("campaign_id", "=", rec.campaign_id.id))
            else:
                domaine.append(("campaign_id.mode", "=", "wave"))
            rows = Answer.search(domaine)
            # 🔴 Triés par leur texte, pas par `id` : l'ordre de versement dirait
            # quel commentaire est arrivé seul dans le dernier lot.
            textes = sorted(
                (r.value_text.strip() for r in rows if r.value_text.strip()),
                key=str.casefold)
            if not textes:
                rec.verbatim_html = False
                continue
            rec.verbatim_html = Markup("").join(
                Markup("<blockquote>%s</blockquote>") % t for t in textes
            )

    # ------------------------------------------------------------------

    @api.model
    def _rebuild_for_campaign(self, campaign):
        """Recalcule les scores de la fenêtre qui se termine à cette vague.

        🔴 Un score appartient à la FENÊTRE, pas à la vague. Vu en production
        à l'essai : deux vagues ouvertes le même jour produisaient deux
        jeux de lignes aux chiffres identiques, et l'écran des scores montrait
        chaque axe en double. Le ménage porte donc sur la fenêtre (société,
        début, fin) et non sur la vague, et la vague ne sert plus que de
        référence pour dire laquelle a fermé la fenêtre.
        """
        if not campaign.date_open:
            self.search([("campaign_id", "=", campaign.id)]).unlink()
            return self.browse()

        period_end = campaign.date_open
        period_start = period_end - timedelta(days=campaign.window_days - 1)
        # 🔴 Les réponses et les scores des campagnes CONTINUES n'entrent pas
        # dans une fenêtre de vague : leurs questions, leurs segments et leur
        # calendrier de publication sont les leurs.
        self.search([
            ("company_id", "=", campaign.company_id.id),
            ("period_start", "=", period_start),
            ("period_end", "=", period_end),
            ("campaign_id.mode", "=", "wave"),
        ]).unlink()
        Answer = self.env["bf.ex.pulse.answer"].sudo()
        rows = Answer.search([
            ("company_id", "=", campaign.company_id.id),
            ("period", ">=", period_start),
            ("period", "<=", period_end),
            ("campaign_id.mode", "=", "wave"),
        ])
        if not rows:
            return self.browse()

        labels = self._segment_labels(rows.mapped("segment_key"))
        groupes = {}
        for row in rows:
            groupes.setdefault((row.metric_id.id, row.segment_key), []).append(row)

        vals = []
        for (metric_id, segment_key), lignes in groupes.items():
            notes = [l for l in lignes if l.question_id.question_kind == "scale"]
            textes = [
                l for l in lignes
                if l.question_id.question_kind == "text"
                and (l.value_text or "").strip()
            ]
            repondants = self._plancher_repondants(notes)
            enps_lignes = [l for l in notes if l.question_id.is_enps]
            is_enps = bool(enps_lignes)
            affichable = repondants >= campaign.score_threshold
            vals.append({
                "campaign_id": campaign.id,
                "company_id": campaign.company_id.id,
                "metric_id": metric_id,
                "segment_key": segment_key,
                "segment_label": labels.get(segment_key, segment_key),
                "period_start": period_start,
                "period_end": period_end,
                "respondent_count": repondants,
                "score": (
                    sum(l.value_scale for l in notes) / len(notes)
                    if notes else 0.0
                ),
                "is_displayable": affichable,
                "is_enps_metric": is_enps,
                "enps": self._enps(enps_lignes) if is_enps else 0.0,
                "verbatim_count": len(textes),
                "verbatims_displayable": (
                    self._plancher_repondants(textes) >= campaign.text_threshold
                ),
            })
        return self.create(vals)

    # ------------------------------------------------------------------
    # Campagne continue : une période fermée, des personnes comptées
    # ------------------------------------------------------------------

    @api.model
    def _rebuild_continuous(self, campaign, period_start, period_end):
        """Calcule les scores d'une période close d'une campagne continue.

        🔴 Le nombre de répondants se compte en PERSONNES, sur le registre des
        invitations, et pas sur les réponses. En continu, une personne répond à
        la même question une fois par événement : cinq rencontres, cinq
        lignes, une seule personne. `_plancher_repondants` la compterait cinq
        fois et une seule plume franchirait le seuil. Le registre des réponses
        reste sans personne ; c'est l'autre registre, déjà nominatif, qui sait
        combien de personnes ont répondu dans chaque segment.

        🔴 Les segments s'emboîtent (série, organisateur, société). Publier la
        société et un organisateur laisse lire le reste par soustraction : on
        masque donc aussi, par complément, ce qui laisserait un reste de moins
        de `score_threshold` personnes (voir `_masquer_par_complement`).
        """
        self.search([
            ("campaign_id", "=", campaign.id),
            ("period_start", "=", period_start),
            ("period_end", "=", period_end),
        ]).unlink()
        Answer = self.env["bf.ex.pulse.answer"].sudo()
        rows = Answer.search([
            ("campaign_id", "=", campaign.id),
            ("period", ">=", period_start),
            ("period", "<=", period_end),
        ])
        if not rows:
            return self.browse()

        personnes, plumes, directs, directs_plumes = self._personnes_par_segment(
            campaign, period_start, period_end)
        cles = set(rows.mapped("segment_key"))
        visibles = self._masquer_par_complement(
            campaign, cles, personnes, directs, campaign.score_threshold)
        # Les commentaires se masquent sur TOUS les segments, masqués compris :
        # retirer d'abord ceux dont le score est muet ferait disparaître leurs
        # plumes du reste, et la soustraction redeviendrait possible.
        lisibles = visibles & self._masquer_par_complement(
            campaign, cles, plumes, directs_plumes, campaign.text_threshold)

        labels = self._segment_labels(list(cles))
        groupes = {}
        for row in rows:
            groupes.setdefault((row.metric_id.id, row.segment_key), []).append(row)

        vals = []
        for (metric_id, segment_key), lignes in groupes.items():
            notes = [
                l for l in lignes
                if l.question_id.question_kind in ("scale", "choice")
            ]
            textes = [
                l for l in lignes
                if l.question_id.question_kind == "text"
                and (l.value_text or "").strip()
            ]
            # Le plancher par question borne aussi : une personne ne pèse pas
            # plus qu'une ligne, donc moins de lignes que de personnes veut
            # dire que certaines n'ont pas répondu à cet axe.
            repondants = min(len(personnes.get(segment_key, ())),
                             self._plancher_repondants(notes) if notes else 0)
            affichable = (segment_key in visibles
                          and repondants >= campaign.score_threshold)
            acces = campaign._segment_access(segment_key)
            enps_lignes = [l for l in notes if l.question_id.is_enps]
            moyenne = (sum(l.value_scale for l in notes) / len(notes)
                       if notes else 0.0)
            repartition, part_signal = (
                self._repartition(notes) if affichable else (False, 0.0))
            vals.append({
                "campaign_id": campaign.id,
                "company_id": campaign.company_id.id,
                "metric_id": metric_id,
                "segment_key": segment_key,
                "segment_label": labels.get(segment_key, segment_key),
                "period_start": period_start,
                "period_end": period_end,
                "respondent_count": repondants,
                "score": moyenne,
                "is_displayable": affichable,
                "is_enps_metric": bool(enps_lignes),
                "enps": self._enps(enps_lignes) if enps_lignes else 0.0,
                # Sous le seuil des commentaires, leur NOMBRE dirait déjà qu'une
                # des quelques personnes a écrit : zéro, comme le texte.
                "verbatim_count": (
                    len(textes) if affichable and segment_key in lisibles
                    and len(plumes.get(segment_key, ())) >= campaign.text_threshold
                    else 0),
                "verbatims_displayable": (
                    affichable and segment_key in lisibles
                    and len(plumes.get(segment_key, ())) >= campaign.text_threshold
                ),
                "distribution_html": repartition,
                "flag_share": part_signal,
                "owner_user_id": acces.get("owner_user_id") or False,
                "reader_user_ids": [(6, 0, acces.get("reader_user_ids") or [])],
                "hr_visible": acces.get("hr_visible", True),
            })
        return self.create(vals)

    @api.model
    def _personnes_par_segment(self, campaign, period_start, period_end):
        """Personnes distinctes par segment : ayant répondu, ayant commenté.

        Rend aussi les personnes DIRECTES de chaque segment, celles dont
        l'invitation s'arrête à lui (son segment le plus fin) : une rencontre
        sans série compte pour l'organisateur sans appartenir à aucune de ses
        séries. Ce reste direct entre dans le masquage par complément.
        """
        Invitation = self.env["bf.ex.pulse.invitation"].sudo()
        invitations = Invitation.search([
            ("campaign_id", "=", campaign.id),
            ("used", "=", True),
            ("period_start", ">=", period_start),
            ("period_start", "<=", period_end),
        ])
        personnes, plumes, directs, directs_plumes = {}, {}, {}, {}
        for invitation in invitations:
            cles = invitation._segment_keys()
            qui = invitation.employee_id.id
            for cle in cles:
                personnes.setdefault(cle, set()).add(qui)
                if invitation.commented:
                    plumes.setdefault(cle, set()).add(qui)
            if cles:
                directs.setdefault(cles[0], set()).add(qui)
                if invitation.commented:
                    directs_plumes.setdefault(cles[0], set()).add(qui)
        return personnes, plumes, directs, directs_plumes

    @api.model
    def _masquer_par_complement(self, campaign, cles, personnes, directs, seuil):
        """Les segments publiables, après masquage par seuil puis par complément.

        Pour chaque parent publiable, le reste (ce qu'on retrouverait par
        parent moins enfants publiés : les enfants masqués et les personnes
        directes du parent) doit être nul ou d'au moins `seuil` personnes. Sinon on masque aussi le plus
        petit enfant publié, et on recommence. Un parent masqué masque toute
        sa descendance : ses enfants sont plus petits que lui.

        Le parcours va du haut vers le bas, pour que la décision prise sur un
        organisateur tienne compte de celle prise sur la société.
        """
        cles = set(cles)
        parents = {k: campaign._segment_parent(k) for k in cles}
        enfants = {}
        for cle, parent in parents.items():
            if parent:
                enfants.setdefault(parent, []).append(cle)

        def profondeur(cle):
            n, vus = 0, set()
            while parents.get(cle) and cle not in vus:
                vus.add(cle)
                cle = parents[cle]
                n += 1
            return n

        visibles = {k for k in cles if len(personnes.get(k, ())) >= seuil}
        for parent in sorted(cles, key=profondeur):
            fratrie = enfants.get(parent, [])
            if not fratrie:
                continue
            if parent not in visibles:
                visibles.difference_update(fratrie)
                continue
            while True:
                publies = [k for k in fratrie if k in visibles]
                reste = set(directs.get(parent, ()))
                for k in fratrie:
                    if k not in visibles:
                        reste |= personnes.get(k, set())
                if not publies or not reste or len(reste) >= seuil:
                    break
                plus_petit = min(publies, key=lambda k: (len(personnes.get(k, ())), k))
                visibles.discard(plus_petit)
        return visibles

    @api.model
    def _repartition(self, notes):
        """Part de chaque choix (questions à choix), et part du choix signal."""
        choix = [l for l in notes if l.value_choice_id]
        if not choix:
            return False, 0.0
        total = len(choix)
        comptes = {}
        for ligne in choix:
            comptes[ligne.value_choice_id] = comptes.get(ligne.value_choice_id, 0) + 1
        ordre = sorted(comptes, key=lambda c: (c.sequence, c.id))
        signal = sum(n for c, n in comptes.items() if c.is_flag)
        html = Markup("<ul>%s</ul>") % Markup("").join(
            Markup("<li>%s : %s %%</li>") % (c.label, round(100.0 * comptes[c] / total))
            for c in ordre
        )
        return html, 100.0 * signal / total

    @staticmethod
    def _plancher_repondants(lignes):
        """Combien de personnes, au moins, derrière ces réponses.

        🔴 Le registre ne porte aucun identifiant de répondant, et c'est voulu.
        Compter les LIGNES surestimerait : un axe qui porte deux questions à
        échelle dans la même vague ferait compter deux fois chaque personne, et
        deux répondants franchiraient un seuil de trois.

        Une personne répond au plus une fois à une question donnée. Le nombre de
        réponses à la question la plus répondue est donc un plancher du nombre
        de personnes, et c'est ce plancher que le seuil doit regarder.
        """
        if not lignes:
            return 0
        par_question = {}
        for ligne in lignes:
            par_question[ligne.question_id.id] = (
                par_question.get(ligne.question_id.id, 0) + 1
            )
        return max(par_question.values())

    @staticmethod
    def _enps(lignes):
        """eNPS : promoteurs moins détracteurs, en points de pourcentage."""
        if not lignes:
            return 0.0
        total = len(lignes)
        promoteurs = len([l for l in lignes if l.value_scale >= 9])
        detracteurs = len([l for l in lignes if l.value_scale <= 6])
        return 100.0 * (promoteurs - detracteurs) / total

    def action_new_commitment(self):
        """Ouvrir un engagement qui répond à ce résultat publié."""
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Commitment"),
            "res_model": "bf.ex.pulse.commitment",
            "view_mode": "form",
            "target": "current",
            "context": {
                "default_campaign_id": self.campaign_id.id,
                "default_metric_id": self.metric_id.id,
                "default_segment_key": self.segment_key or False,
                "default_period_start": (
                    self.period_start if self.campaign_id.mode == "continuous" else False),
            },
        }

    @api.model
    def _segment_labels(self, keys):
        """Traduit les clés de segment en noms lisibles."""
        labels = {}
        dept_ids = []
        for key in set(keys):
            if key and key.startswith("dept-"):
                try:
                    dept_ids.append(int(key.split("-", 1)[1]))
                except ValueError:
                    continue
        departments = self.env["hr.department"].sudo().browse(dept_ids).exists()
        noms = {d.id: d.name for d in departments}
        for key in set(keys):
            if not key:
                continue
            if key.startswith("dept-"):
                try:
                    labels[key] = noms.get(
                        int(key.split("-", 1)[1]), "Département retiré")
                except ValueError:
                    labels[key] = key
            elif key.startswith("company-"):
                labels[key] = dict(self.env["bf.ex.pulse.campaign"]._fields["segment_mode"]
                                   ._description_selection(self.env)).get("company", key)
            else:
                labels[key] = key
        return labels
