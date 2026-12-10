"""Ce qu'un module hôte hérite pour lire l'approbation et s'y soumettre.

Un pont (document de la matrice, compte rendu) hérite de `bf.approval.mixin`
et appelle `_approval_require(geste)` avant le geste qu'une approbation doit
précéder (publier, envoyer, clore). Sans demande d'approbation, rien ne
change : une fiche qui n'en a pas besoin ne doit pas être forcée d'en inventer
une.
"""
import base64

from odoo import Command, _, fields, models
from odoo.exceptions import AccessError, UserError

ETATS_FICHE = [
    ("none", "No request"),
    ("draft", "Draft"),
    ("in_progress", "In progress"),
    ("approved", "Approved"),
    ("changes_requested", "Changes requested"),
]


class BfApprovalMixin(models.AbstractModel):
    _name = "bf.approval.mixin"
    _description = "Record that can be approved"

    # L'inverse est un Many2oneReference : l'ORM ajoute lui-même le filtre
    # sur `res_model`.
    approval_request_ids = fields.One2many(
        "bf.approval.request", "res_id", string="Approval requests")
    approval_state = fields.Selection(
        ETATS_FICHE, string="Approval", compute="_compute_approval_state")
    approval_request_count = fields.Integer(
        compute="_compute_approval_state")

    def _approval_derniere(self):
        self.ensure_one()
        return self.env["bf.approval.request"]._derniere_pour(self)

    def _compute_approval_state(self):
        Demande = self.env["bf.approval.request"].sudo()
        for rec in self:
            if not rec.id:
                rec.approval_state = "none"
                rec.approval_request_count = 0
                continue
            derniere = rec._approval_derniere()
            rec.approval_state = derniere.state if derniere else "none"
            rec.approval_request_count = Demande.search_count([
                ("res_model", "=", rec._name), ("res_id", "=", rec.id)])

    def _approval_peut_tenir(self, utilisateur):
        """Qui, en demandant, tient la fiche (verrou et déverrou). Par défaut :
        qui peut la modifier. Un pont resserre (le responsable d'un document,
        pas n'importe quel rédacteur)."""
        self.ensure_one()
        try:
            self.with_user(utilisateur).check_access("write")
        except AccessError:
            return False
        return True

    def _approval_bloquantes(self, derniere):
        """Les autres demandes qui tiennent encore la fiche quand la dernière
        est approuvée : une demande en cours, ou une correction demandée à
        laquelle aucun tour suivant n'a répondu. Une demande plus récente,
        approuvée au besoin par soi-même, ne fait oublier ni l'une ni
        l'autre."""
        self.ensure_one()
        Demande = self.env["bf.approval.request"].sudo()
        tenues = Demande.search([
            ("res_model", "=", self._name), ("res_id", "=", self.id),
            ("state", "in", ("in_progress", "changes_requested")),
            ("counts_for_lock", "=", True), ("id", "!=", derniere.id)],
            order="id")
        # Une correction est reprise par un tour suivant qui a été envoyé
        # (un brouillon ne reprend rien, une annulation non plus).
        reprises = Demande.search([
            ("previous_id", "in", tenues.ids),
            ("state", "in", ("in_progress", "approved",
                             "changes_requested"))]).previous_id
        return tenues.filtered(
            lambda d: d.state == "in_progress" or d not in reprises)

    def _approval_require(self, geste):
        """Refuse le geste tant que la fiche n'est pas approuvée : sa dernière
        demande, et aucune autre qui la tienne encore."""
        Demande = self.env["bf.approval.request"]
        for rec in self:
            derniere = Demande._derniere_pour(rec)
            if not derniere:
                continue
            if derniere.state == "approved":
                # Appel par la classe : un module hôte peut appeler le verrou
                # sur une fiche qui n'hérite pas du mixin.
                autre = BfApprovalMixin._approval_bloquantes(
                    rec, derniere)[:1]
                if autre.state == "in_progress":
                    raise UserError(_(
                        "%(geste)s: refused. The approval %(ref)s is still "
                        "in progress: wait for its answers, or cancel it.",
                        geste=geste, ref=autre.reference))
                if autre:
                    raise UserError(_(
                        "%(geste)s: refused. %(qui)s requested changes "
                        "(%(ref)s), and no later round answered them. "
                        "Request approval again: the new round takes the "
                        "same approvers.", geste=geste, ref=autre.reference,
                        qui=", ".join(autre.line_ids.filtered(
                            lambda l: l.decision == "changes"
                        ).mapped("partner_id.display_name"))))
                continue
            if derniere.state == "changes_requested":
                qui = ", ".join(derniere.line_ids.filtered(
                    lambda l: l.decision == "changes"
                ).mapped("partner_id.display_name"))
                raise UserError(_(
                    "%(geste)s: refused. %(qui)s requested changes "
                    "(%(ref)s).", geste=geste, qui=qui,
                    ref=derniere.reference))
            attente = derniere.line_ids.filtered(
                lambda l: l.required and l.decision == "pending")
            raise UserError(_(
                "%(geste)s: refused. The approval %(ref)s is not complete."
                "\n\nWaiting for %(qui)s.", geste=geste,
                ref=derniere.reference,
                qui=", ".join(attente.mapped("partner_id.display_name"))
                or _("the request to be sent")))

    def action_request_approval(self):
        return self.env["bf.approval.request"].action_new_for(self)

    def _approval_preparer(self, personnes, fichier=None, nom_fichier=None,
                           vals=None):
        """Pour un pont : la demande en brouillon, les personnes approbatrices
        et le fichier déjà posés, ouverte pour relecture. Rien ne part : la
        personne relit, retouche et envoie elle-même.

        `personnes` : couples (contact, réponse requise), dans l'ordre. S'y
        ajoutent celles de la demande précédente qui tenait la fiche (les
        invités externes ajoutés à la main ne se perdent pas), et la nouvelle
        en est le tour suivant (`previous_id`) : c'est elle qui répond à une
        correction demandée. Un brouillon déjà ouvert par la même personne
        sur la même fiche est rouvert, son fichier remis à jour."""
        self.ensure_one()
        # La lecture de la fiche est contrôlée à la création de la demande
        # (`_verifier_cible`).
        Demande = self.env["bf.approval.request"]
        valeurs_fichier = {}
        if fichier is not None:
            valeurs_fichier = {"document_file": base64.b64encode(fichier),
                               "document_filename": nom_fichier}
        demande = Demande.search([
            ("res_model", "=", self._name), ("res_id", "=", self.id),
            ("state", "=", "draft"), ("requester_id", "=", self.env.uid),
        ], order="id desc", limit=1)
        if demande:
            if valeurs_fichier:
                demande.write(valeurs_fichier)
            return demande._action_ouvrir()
        precedente = Demande._derniere_pour(self)
        if precedente.state == "approved":
            # Une correction restée sans réponse passe avant : c'est à elle
            # que le nouveau tour répond.
            precedente = self._approval_bloquantes(precedente).filtered(
                lambda d: d.state == "changes_requested")[:1] or precedente
        elif precedente.state != "changes_requested":
            precedente = Demande.browse()
        personnes = list(personnes)
        vus = {partenaire.id for partenaire, _requis in personnes}
        for ligne in precedente.sudo().line_ids.sorted("sequence"):
            if ligne.partner_id.id not in vus:
                vus.add(ligne.partner_id.id)
                personnes.append((ligne.partner_id, ligne.required))
        lignes = [Command.create({
            "partner_id": partenaire.id, "required": bool(requis),
            "sequence": rang}) for rang, (partenaire, requis)
            in enumerate(personnes, 1)]
        demande = Demande.create(dict(
            vals or {}, res_model=self._name, res_id=self.id,
            name=self.display_name, line_ids=lignes, **valeurs_fichier))
        if precedente:
            demande.sudo().previous_id = precedente
        return demande._action_ouvrir()

    def action_view_approval_requests(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Approvals"),
            "res_model": "bf.approval.request",
            "view_mode": "list,form",
            "domain": [("res_model", "=", self._name),
                       ("res_id", "=", self.id)],
            "context": {"default_res_model": self._name,
                        "default_res_id": self.id,
                        "default_name": self.display_name},
        }
