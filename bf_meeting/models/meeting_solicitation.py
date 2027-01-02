"""Les demandes qui suivent un compte rendu, dans une seule file.

Avant : chaque module qui sollicite après une rencontre s'accrochait à sa façon
à l'envoi (écriture de `report_state`, composeur, `action_send_report_direct`)
et partait à l'instant même. Une déclaration d'envoi manuel, un glisser au
kanban ou une écriture par RPC sollicitaient donc les présents « avec le compte
rendu » qui n'était jamais parti, et un externe pouvait recevoir le CR puis
l'avis dans la même minute.

Maintenant : seul un envoi PAR ODOO (`_bf_report_sent`, canaux `direct`,
`auto`, `composer`) inscrit une ligne par genre de demande, due 24 h plus tard.
Le cron la traite : le compte rendu n'est plus envoyé, ou l'envoi a été
requalifié de manuel → annulée ; le projet ne sollicite pas → écartée ; sinon
le module du genre envoie, en excluant les personnes déjà sollicitées pour ce
compte rendu (par un autre genre, ou par une demande d'approbation partie).

Un module qui sollicite :
  - ajoute son genre à `_bf_solicitation_kinds()` ;
  - répond à `_bf_solicitation_send(genre, ligne, deja)` par les contacts
    sollicités (`res.partner`), vide s'il n'a rien envoyé.
"""

import logging

import psycopg2
from datetime import timedelta

from odoo import _, api, fields, models, modules
from odoo.service.model import PG_CONCURRENCY_EXCEPTIONS_TO_RETRY

_logger = logging.getLogger(__name__)

DELAI_SOLLICITATION = timedelta(hours=24)
CANAUX_ODOO = ("direct", "auto", "composer")


class MeetingSolicitation(models.Model):
    _name = "meeting.solicitation"
    _description = "Demande après une rencontre"
    _order = "due_date desc, id desc"

    record_id = fields.Many2one(
        "meeting.record", string="Compte rendu", required=True,
        ondelete="cascade", index=True)
    company_id = fields.Many2one(
        related="record_id.company_id", store=True, string="Société")
    kind = fields.Selection(
        selection="_selection_kind", string="Demande", required=True)
    channel = fields.Selection([
        ("direct", "Envoi direct"),
        ("auto", "Envoi automatique"),
        ("composer", "Assistant de courriel"),
    ], string="Envoi du compte rendu", required=True)
    recipient_ids = fields.Many2many(
        "res.partner", "meeting_solicitation_recipient_rel",
        "solicitation_id", "partner_id",
        string="Destinataires du compte rendu")
    due_date = fields.Datetime(string="Prévue le", required=True, index=True)
    state = fields.Selection([
        ("pending", "En attente"),
        ("done", "Envoyée"),
        ("skipped", "Écartée"),
        ("cancelled", "Annulée"),
    ], string="État", default="pending", required=True, index=True)
    solicited_partner_ids = fields.Many2many(
        "res.partner", "meeting_solicitation_solicited_rel",
        "solicitation_id", "partner_id", string="Personnes sollicitées",
        # Qui a reçu le sondage anonyme des employés aiderait à deviner qui a
        # répondu : réservé aux administrateurs. La garde le lit en sudo.
        groups="base.group_system")
    reason = fields.Char(string="Motif")
    done_date = fields.Datetime(string="Traitée le")

    _sql_constraints = [  # noqa: RUF012 (forme d'Odoo)
        ("record_kind_uniq", "unique(record_id, kind)",
         "Une seule demande de chaque genre par compte rendu."),
    ]

    @api.model
    def _selection_kind(self):
        return self.env["meeting.record"]._bf_solicitation_kinds()

    # ------------------------------------------------------------------
    # Le cron
    # ------------------------------------------------------------------

    @api.model
    def _cron_process(self, limit=200):
        """Traite les demandes échues, une transaction par ligne."""
        lignes = self.sudo().search([
            ("state", "=", "pending"),
            ("due_date", "<=", fields.Datetime.now()),
        ], order="due_date, id", limit=limit)
        # Pas de commit sous les essais : il casserait leur transaction.
        auto_commit = not modules.module.current_test
        for ligne in lignes:
            try:
                with self.env.cr.savepoint():
                    ligne._bf_process()
            except PG_CONCURRENCY_EXCEPTIONS_TO_RETRY:
                raise
            except Exception as exc:  # noqa: BLE001 - une ligne ne bloque pas les autres
                _logger.exception("Demande après rencontre #%s en échec", ligne.id)
                ligne.write({
                    "state": "skipped",
                    "reason": _("Erreur : %s") % str(exc)[:200],
                    "done_date": fields.Datetime.now(),
                })
            if auto_commit:
                self.env.cr.commit()
        return True

    def _bf_process(self):
        self.ensure_one()
        # Au nom de qui a envoyé le compte rendu (créateur de la ligne : le geste
        # crée en sudo, qui garde l'uid), en sudo : le cron tourne en root, et
        # un gabarit sans expéditeur serait parti d'OdooBot.
        expediteur = self.create_uid
        record = self.record_id
        if expediteur and expediteur.active and not expediteur._is_public():
            record = record.with_user(expediteur)
        # Dans la langue de la société : le cron n'en a aucune, et le motif
        # d'une demande écartée se lisait dans la langue source du module.
        langue = (record.sudo().company_id or self.env.company).partner_id.lang
        record = record.sudo().with_context(lang=langue or self.env.lang)
        now = fields.Datetime.now()
        if record.report_state != "sent" or record.report_sent_manually:
            self.write({
                "state": "cancelled", "done_date": now,
                "reason": _("Le compte rendu n'est plus envoyé par Odoo."),
            })
            return
        if not record._bf_solicitation_allowed():
            self.write({
                "state": "skipped", "done_date": now,
                "reason": _("Le projet ne sollicite personne après ses rencontres."),
            })
            return
        deja = record._bf_solicited_partners(exclude=self)
        sollicites = record._bf_solicitation_send(self.kind, self, deja)
        if sollicites is None:
            sollicites = self.env["res.partner"]
        self.write({
            "state": "done" if sollicites else "skipped",
            "done_date": now,
            "solicited_partner_ids": [(6, 0, sollicites.ids)],
            # Un module peut dire pourquoi il n'a sollicité personne, par le
            # contexte du jeu (vide) qu'il rend.
            "reason": False if sollicites else (
                sollicites.env.context.get("bf_solicitation_reason")
                or _("Personne à solliciter.")),
        })


class MeetingRecord(models.Model):
    _inherit = "meeting.record"

    solicitation_ids = fields.One2many(
        "meeting.solicitation", "record_id", string="Demandes après la rencontre")

    # ------------------------------------------------------------------
    # Le geste « envoyé »
    # ------------------------------------------------------------------

    def _bf_report_sent(self, channel, recipients=None):
        """Le seul geste de l'interface qui fait d'un compte rendu un compte rendu envoyé.

        `channel` : `direct`, `auto` ou `composer` quand Odoo a envoyé le
        courriel ; `manual` quand l'envoi a eu lieu hors d'Odoo. Pose l'état,
        la date (gardée si elle existe déjà) et le drapeau manuel ; inscrit les
        demandes de suivi pour un envoi par Odoo seulement.

        Une écriture brute de `report_state` (RPC, import) n'y passe pas, et
        c'est voulu : l'état change sans date, le compte rendu reste donc
        invisible au portail et à la page de rencontre (aucun courriel n'est
        parti), et personne n'est sollicité. Le glisser au kanban, seul chemin
        brut de l'interface, est coupé.
        """
        manual = channel == "manual"
        now = fields.Datetime.now()
        for rec in self:
            vals = {
                "report_state": "sent",
                "report_sent_manually": manual,
            }
            if manual:
                vals["report_sent_date"] = rec.report_sent_date or now
            else:
                vals["report_sent_date"] = now
            rec.write(vals)
            if not manual:
                rec._bf_solicitation_schedule(channel, recipients)
        return True

    def _bf_solicitation_schedule(self, channel, recipients=None):
        """Une ligne par genre, due 24 h après l'envoi. Un renvoi n'en ajoute pas."""
        self.ensure_one()
        if channel not in CANAUX_ODOO:
            return
        kinds = [k for k, _label in self._bf_solicitation_kinds()]
        if not kinds:
            return
        recipients = recipients if recipients is not None else self.report_recipient_ids
        File = self.env["meeting.solicitation"].sudo()
        existants = set(File.search([("record_id", "=", self.id)]).mapped("kind"))
        due = fields.Datetime.now() + DELAI_SOLLICITATION
        valeurs = [{
            "record_id": self.id,
            "kind": kind,
            "channel": channel,
            "recipient_ids": [(6, 0, recipients.ids)],
            "due_date": due,
        } for kind in kinds if kind not in existants]
        if not valeurs:
            return
        try:
            # Deux envois du même compte rendu à la même seconde : le second
            # bute sur unique(record_id, kind). Sa demande existe déjà ; le
            # courriel, lui, est parti et ne doit pas être annulé.
            with self.env.cr.savepoint():
                File.create(valeurs)
        except psycopg2.IntegrityError:
            _logger.info("Demandes déjà inscrites pour le compte rendu %s", self.id)

    # ------------------------------------------------------------------
    # Points d'extension des modules qui sollicitent
    # ------------------------------------------------------------------

    @api.model
    def _bf_solicitation_kinds(self):
        """[(genre, libellé)] : un module qui sollicite y ajoute le sien."""
        return []

    def _bf_solicitation_allowed(self):
        """Le projet permet-il de solliciter après ses rencontres? Oui sans projet."""
        self.ensure_one()
        project = self.sudo().project_id
        return not project or project.meeting_solicit_after

    def _bf_solicited_partners(self, exclude=None):
        """Les contacts déjà sollicités pour ce compte rendu, tous genres confondus."""
        self.ensure_one()
        lignes = self.sudo().solicitation_ids.filtered(lambda s: s.state == "done")
        if exclude:
            lignes -= exclude
        return lignes.solicited_partner_ids

    def _bf_solicitation_send(self, kind, solicitation, already):
        """Rend les contacts sollicités. Rien par défaut : genre inconnu."""
        return self.env["res.partner"]
