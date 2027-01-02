# -*- coding: utf-8 -*-
"""La fiche contact répond à « est-ce que je lui ai déjà souhaité ? ».

Tout ce qui est posé ici est PROPRE À L'USAGER qui regarde : un compte, un
bandeau, une date. Rien n'est stocké sur le contact, et rien ne dit à un
collègue ce que l'usager a fait ou non. D'où `depends_context("uid", "lang")` :
sans lui, le cache servirait à un usager le bandeau calculé pour un autre, ou
dans une autre langue.
"""

from markupsafe import Markup

from odoo import _, api, fields, models


class ResPartner(models.Model):
    _inherit = "res.partner"

    bf_gesture_count = fields.Integer(
        string="Gestures", compute="_compute_bf_gesture", groups="base.group_user")
    bf_gesture_banner = fields.Html(
        string="Wishes this season", compute="_compute_bf_gesture",
        sanitize=False, groups="base.group_user")
    bf_gesture_last_written = fields.Datetime(
        string="Last written to", compute="_compute_bf_gesture_last_written",
        groups="base.group_user")
    # La liste « à souhaiter » se relit à chaque rechargement : un contact
    # marqué « Souhaité » ou « Pas pour cette personne » en sort aussitôt. Un
    # domaine `id in [...]` figé au clic l'y laissait jusqu'à la réouverture.
    bf_gesture_pending = fields.Boolean(
        string="Pending gesture", compute="_compute_bf_gesture_pending",
        search="_search_bf_gesture_pending", groups="base.group_user")

    # 🔴 `lang` aussi : le bandeau est une phrase. Sans lui, le cache sert au
    # francophone le bandeau rendu en anglais pour un autre (essai bilingue).
    @api.depends_context("uid", "lang", "bf_gesture_today")
    def _compute_bf_gesture(self):
        Geste = self.env["bf.celebration.gesture"]
        Occ = self.env["bf.celebration.gesture.occasion"]
        jour = Occ._aujourdhui()
        en_cours = Occ.search([("start_month", "!=", False), ("yearly", "=", True)]).filtered(
            lambda o: o._dans_la_periode(jour))
        reels = self.filtered("id")
        gestes = Geste.search([
            ("user_id", "=", self.env.uid), ("partner_id", "in", reels.ids),
        ]) if reels else Geste
        canaux = dict(Geste._fields["channel"]._description_selection(self.env))
        for partenaire in self:
            siens = gestes.filtered(lambda g: g.partner_id.id == partenaire.id)
            partenaire.bf_gesture_count = len(siens)
            lignes = []
            # Une fiche pas encore enregistrée n'a ni vœux ni bandeau.
            for occ in (en_cours if partenaire.id else []):
                saison = occ._saison(jour)
                de_saison = siens.filtered(
                    lambda g: g.occasion_id == occ and g.season == saison)
                donne = de_saison.filtered(lambda g: g.direction == "given")[:1]
                ignore = de_saison.filtered(lambda g: g.direction == "skipped")[:1]
                recu = de_saison.filtered(lambda g: g.direction == "received")[:1]
                titre = Markup("%s <strong>%s %s</strong> — ") % (
                    occ.emoji or "", occ.name, saison)
                if donne:
                    etat = _("greeted on %(date)s (%(canal)s)",
                             date=fields.Date.to_string(donne.date),
                             canal=canaux.get(donne.channel, ""))
                    classe = "text-success"
                elif ignore:
                    etat = _("not for this person")
                    classe = "text-muted"
                else:
                    etat = _("not greeted yet")
                    classe = "text-warning"
                ligne = titre + Markup('<span class="%s">%s</span>') % (classe, etat)
                if recu:
                    ligne += Markup(" · %s") % _(
                        "they wished you on %(date)s",
                        date=fields.Date.to_string(recu.date))
                lignes.append(ligne)
            partenaire.bf_gesture_banner = (
                Markup("<br/>").join(lignes) if lignes else False)

    @api.depends_context("uid")
    def _compute_bf_gesture_last_written(self):
        reels = self.filtered("id")
        dates = {}
        if reels:
            self.env.flush_all()
            self.env.cr.execute("""
                SELECT rel.res_partner_id, MAX(m.date)
                  FROM mail_message m
                  JOIN mail_message_res_partner_rel rel ON rel.mail_message_id = m.id
             LEFT JOIN mail_message_subtype st ON st.id = m.subtype_id
                 WHERE m.author_id = %s
                   AND rel.res_partner_id IN %s
                   AND m.message_type IN ('email', 'comment', 'email_outgoing')
                   AND COALESCE(m.is_internal, FALSE) = FALSE
                   AND COALESCE(st.internal, FALSE) = FALSE
              GROUP BY rel.res_partner_id
            """, (self.env.user.partner_id.id, tuple(reels.ids)))
            dates = dict(self.env.cr.fetchall())
        for partenaire in self:
            partenaire.bf_gesture_last_written = dates.get(partenaire.id, False)

    def _compute_bf_gesture_pending(self):
        # Champ de recherche seulement : sa valeur n'a de sens que dans la
        # liste ouverte depuis une occasion, qui la filtre.
        for partenaire in self:
            partenaire.bf_gesture_pending = False

    def _search_bf_gesture_pending(self, operator, value):
        """Les contacts de la liste ouverte : « à souhaiter » par défaut, « à
        rendre » si le contexte porte `bf_gesture_list = 'return'`, pour
        l'occasion du contexte et l'usager qui regarde."""
        if operator not in ("=", "!="):
            raise NotImplementedError(_("Unsupported search on pending gestures."))
        Occ = self.env["bf.celebration.gesture.occasion"]
        occ_id = self.env.context.get("bf_gesture_occasion_id")
        occ = Occ.browse(occ_id).exists() if occ_id else Occ
        ids = []
        if occ:
            a_souhaiter, a_rendre, _g = occ._listes()
            ids = a_rendre if self.env.context.get("bf_gesture_list") == "return" else a_souhaiter
        positif = (operator == "=") == bool(value)
        return [("id", "in" if positif else "not in", ids)]

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------

    def action_bf_gestures(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Gestures: %(nom)s", nom=self.name),
            "res_model": "bf.celebration.gesture",
            "view_mode": "list,form",
            "domain": [("partner_id", "=", self.id)],
            "context": {"default_partner_id": self.id},
        }

    def action_bf_gesture_greeted(self):
        """Ouvre un geste prérempli : ce contact, l'occasion de la liste."""
        self.ensure_one()
        contexte = {
            "default_partner_id": self.id,
            "default_direction": "given",
        }
        occ_id = self.env.context.get("bf_gesture_occasion_id")
        if occ_id:
            contexte["default_occasion_id"] = occ_id
        return {
            "type": "ir.actions.act_window",
            "name": _("I wished them"),
            "res_model": "bf.celebration.gesture",
            "view_mode": "form",
            "views": [(self.env.ref("bf_celebrations.view_celebration_gesture_form").id, "form")],
            "target": "new",
            "context": contexte,
        }

    def action_bf_gesture_skip(self):
        """« Pas pour cette personne » : elle sort de la liste de la saison."""
        occ_id = self.env.context.get("bf_gesture_occasion_id")
        Occ = self.env["bf.celebration.gesture.occasion"]
        occ = Occ.browse(occ_id).exists() if occ_id else Occ
        if not occ:
            return False
        jour = Occ._aujourdhui()
        saison = occ._saison(jour)
        Geste = self.env["bf.celebration.gesture"]
        deja = Geste.search([
            ("user_id", "=", self.env.uid), ("partner_id", "in", self.ids),
            ("occasion_id", "=", occ.id), ("direction", "=", "skipped"),
            ("season", "=", saison or 0),
        ]).partner_id
        Geste.create([{
            "partner_id": p.id,
            "occasion_id": occ.id,
            "direction": "skipped",
            "date": jour,
            "channel": False,
        } for p in self - deja])
        return {"type": "ir.actions.client", "tag": "soft_reload"}
