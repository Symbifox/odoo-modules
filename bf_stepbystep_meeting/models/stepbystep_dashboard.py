# -*- coding: utf-8 -*-
"""Le temps de parole au fil d'un mandat, dans le détail d'un client.

Une ligne par compte rendu du projet, de la plus ancienne à la plus récente, avec la
part de parole de l'équipe, du client et de ce qui n'est pas identifié ; puis la part
moyenne sur ces rencontres, chacune pesée par sa durée.

Le tableau de bord se lit sous les droits de l'usager : un compte rendu qu'il ne peut
pas lire n'entre pas dans le calcul, et sans droit sur les rencontres la section
n'existe pas.
"""

import logging

from odoo import api, fields, models
from odoo.tools.misc import formatLang

try:
    from odoo.addons.bf_meeting.models.speaking_time import etiquette_generique
except ImportError:
    # bf_meeting antérieur à 18.0.3.80.0 (pas de temps de parole) : le module s'installe,
    # la carte reste absente.
    etiquette_generique = None

from .appariement import AUTRE, CLIENT, EQUIPE, repartir

_logger = logging.getLogger(__name__)

# Les dernières rencontres seulement : une barre par rencontre doit rester lisible.
RENCONTRES_MAX = 12


class StepByStepDashboard(models.AbstractModel):
    _inherit = "bf.stepbystep.dashboard"

    @api.model
    def get_client_detail(self, project_id):
        res = super().get_client_detail(project_id)
        if not isinstance(res, dict) or res.get("error"):
            return res
        try:
            res["speaking_time"] = self._progression_speaking_time(project_id)
        except Exception:
            # Une section en plus ne doit jamais faire tomber le détail du mandat.
            _logger.warning("Progression : temps de parole non calculé pour le projet %s",
                            project_id, exc_info=True)
            res["speaking_time"] = False
        return res

    # ------------------------------------------------------------------ calcul

    @api.model
    def _progression_speaking_time(self, project_id):
        """{'meetings': [...], 'team', 'client', 'other', 'count'} ou False."""
        project = self.env["project.project"].browse(project_id)
        company = project.company_id or self.env.company
        if not company.progression_speaking_time or etiquette_generique is None:
            return False
        if "speaking_stats_json" not in self.env["meeting.record"]._fields:
            return False
        Record = self.env["meeting.record"]
        if not Record.has_access("read"):
            return False
        records = Record.search(
            [("project_id", "=", project.id), ("speaking_stats_json", "!=", False)],
            order="date desc, id desc", limit=RENCONTRES_MAX)
        if not records:
            return False
        internes = self._progression_noms_internes(company)
        client = project.partner_id.commercial_partner_id
        # Un projet interne a pour « client » une société de la base : ce n'est pas un client,
        # et ses contacts sont l'équipe (sur une base réelle, un projet interne
        # comptait une part notable de parole « client »).
        toutes = self.env["res.company"].sudo().search([])
        societes = toutes.mapped("partner_id")
        if client in societes:
            client = client.browse()
        # Le côté d'une personne vient de son usager, d'où qu'elle vienne dans la liste.
        contacts_client = [(p.name, self._progression_est_interne(p))
                           for p in (client | client.child_ids) if p.name] if client else []
        # Toutes les sociétés de la base sont l'équipe (« Consultant Blue Fox » dans un projet
        # de la société « Blue Fox avant incorporation »).
        organisations = [(c.name, True) for c in toutes] + ([(client.name, False)] if client.name else [])
        equipe_du_mandat = self._progression_equipe_du_mandat(project)
        rencontres = []
        for rec in records.sorted(lambda r: (r.date or fields.Datetime.now(), r.id)):
            stats = rec._bf_speaking_stats()
            if not stats:
                continue
            candidats = self._progression_candidats(rec) + contacts_client + equipe_du_mandat
            parts = repartir(stats["speakers"], candidats, etiquette_generique, organisations,
                             complets=internes)
            if not parts:
                continue
            rencontres.append({
                "id": rec.id,
                "name": rec.display_name or "",
                "date": fields.Date.to_string(fields.Datetime.context_timestamp(rec, rec.date).date())
                if rec.date else "",
                "source": stats.get("source") or "",
                "minutes": rec.duration_minutes or 0,
                "_parole_min": sum(p["seconds"] for p in stats["speakers"]) / 60.0,
                "team": parts[EQUIPE],
                "client": parts[CLIENT],
                "other": parts[AUTRE],
            })
        if not rencontres:
            return False
        # Une rencontre de deux heures pèse plus qu'un appel de cinq minutes. Sans durée
        # saisie (fréquent sur une base réelle), le temps de parole mesuré la remplace ; à
        # défaut, une minute.
        poids = [max(r["minutes"] or r["_parole_min"], 1) for r in rencontres]
        for r in rencontres:
            del r["_parole_min"]
        total = float(sum(poids))
        moyenne = {
            cote: round(sum(r[cote] * w for r, w in zip(rencontres, poids)) / total, 1)
            for cote in ("team", "client", "other")
        }
        # Les parts brutes servent aux largeurs des barres (point décimal du CSS) ; les
        # libellés, à l'affichage, avec la virgule de la langue de l'usager.
        def libelles(parts):
            return {cote: formatLang(self.env, parts[cote], digits=1) for cote in ("team", "client", "other")}
        for r in rencontres:
            r["labels"] = libelles(r)
        return dict(meetings=rencontres, count=len(rencontres), labels=libelles(moyenne), **moyenne)

    @api.model
    def _progression_equipe_du_mandat(self, project):
        """L'équipe interne du mandat : le chargé de projet et les abonnés internes.

        Un prénom seul peut leur répondre, comme aux présences : plus de la moitié des
        comptes rendus d'une base réelle n'ont ni organisateur ni présences, et l'équipe d'un
        mandat y parle. Le reste des usagers ne répond qu'à son nom complet.
        """
        partenaires = project.sudo().user_id.partner_id | project.sudo().message_partner_ids
        return [(p.name, True) for p in partenaires
                if p.name and self._progression_est_interne(p)]

    @api.model
    def _progression_candidats(self, rec):
        """Les gens que le compte rendu connaît : présences et organisateur."""
        candidats = []
        partenaires = rec.attendance_ids.mapped("partner_id")
        if rec.organizer_id:
            partenaires |= rec.organizer_id.partner_id
        for p in partenaires:
            if p.name:
                candidats.append((p.name, self._progression_est_interne(p)))
        return candidats

    @api.model
    def _progression_est_interne(self, partner):
        # Même règle que bf_meeting (`calendar_event`) : un usager interne, même archivé.
        users = partner.with_context(active_test=False).sudo().user_ids
        return any(not u.share for u in users)

    @api.model
    def _progression_noms_internes(self, company):
        users = self.env["res.users"].sudo().search(
            [("share", "=", False), ("company_ids", "in", company.id)])
        return [(u.partner_id.name, True) for u in users if u.partner_id.name]
