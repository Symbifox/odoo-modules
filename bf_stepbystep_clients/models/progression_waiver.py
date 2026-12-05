# -*- coding: utf-8 -*-
"""« Je n'ai rien à fournir ici » : le client écarte une pièce FACULTATIVE.

Une pièce facultative sans dépôt reste affichée « À envoyer » : le client ne
sait pas si on l'attend encore, et le responsable du mandat ne sait pas si
elle viendra. Le bouton règle les deux d'un clic : la pièce s'affiche « Rien à
fournir », et le dossier le dit.

`bf.progression.waiver` : une ligne par (mandat, pièce). Une pièce sert
plusieurs mandats (elle est déclarée sur la colonne) : l'état « rien à
fournir » ne peut donc pas vivre sur elle.

Ce que la ligne ne fait PAS :

- elle ne ferme pas le dépôt. Le champ de fichier reste, et un fichier envoyé
  ensuite remet la pièce à « Reçue » ; la ligne reste au dossier comme trace ;
- elle ne vaut que pour une pièce facultative. Une pièce requise ne s'écarte
  pas, et une pièce devenue requise après coup redevient « À envoyer » ;
- elle ne s'annule pas depuis la page. Un administrateur de projets la
  supprime depuis la fiche du mandat.
"""
import logging

from psycopg2 import IntegrityError

from odoo import _, api, fields, models

_logger = logging.getLogger(__name__)


class ProgressionWaiver(models.Model):
    _name = "bf.progression.waiver"
    _description = "Optional document the client has nothing to provide for"
    _order = "declared_at desc, id desc"
    _rec_name = "document_name"

    project_id = fields.Many2one(
        "project.project", string="Project", required=True, ondelete="cascade",
        index=True, readonly=True)
    # `set null`, comme le dépôt : la trace survit à la pièce qu'on retire de
    # l'étape, avec le nom qu'elle portait.
    document_id = fields.Many2one(
        "bf.progression.document", string="Expected document",
        ondelete="set null", index=True, readonly=True)
    document_name = fields.Char(
        string="Document", readonly=True,
        help="Name of the expected document when the client set it aside.")
    task_id = fields.Many2one(
        "project.task", string="Task", ondelete="set null", readonly=True)
    declared_at = fields.Datetime(string="Declared on", readonly=True)
    ip_address = fields.Char(string="IP address", readonly=True)
    company_id = fields.Many2one(related="project_id.company_id", store=True)

    _sql_constraints = [
        # Le filet : `_declarer` sérialise déjà les clics d'un même mandat.
        ("project_document_uniq", "unique(project_id, document_id)",
         "This document is already marked as nothing to provide for this mandate."),
    ]

    @api.model
    def _de(self, projet, document):
        """La déclaration de ce mandat pour cette pièce, s'il y en a une."""
        return self.sudo().search([
            ("project_id", "=", projet.id), ("document_id", "=", document.id)], limit=1)

    @api.model
    def _declarer(self, projet, document, ip=None):
        """Consigne que le client n'a rien à fournir pour cette pièce.

        Appelé en sudo par le contrôleur, APRÈS les gardes du portail (jeton,
        publication, code d'accès, pièce facultative d'une étape faite ou en
        cours). Rend la déclaration, neuve ou déjà là ; un ensemble vide si la
        pièce a déjà reçu un fichier — elle est « Reçue », il n'y a rien à
        écarter.

        Un second clic ne consigne rien de plus : ni ligne, ni note, ni avis.
        Le nombre d'écritures d'un mandat est donc borné par le nombre de ses
        pièces facultatives, sans plafond horaire à tenir.
        """
        Depot = self.env["bf.progression.deposit"].sudo()
        domaine = [("project_id", "=", projet.id), ("document_id", "=", document.id)]
        if Depot.search_count(domaine, limit=1):
            return self.sudo().browse()
        deja = self._de(projet, document)
        if deja:
            return deja
        # Deux clics simultanés compteraient chacun zéro déclaration avant que
        # l'autre ne soit écrite. Même verrou que le dépôt (`_controler_depot`) :
        # une ÉCRITURE réelle de la ligne du projet. La transaction concurrente
        # lève `SerializationFailure` après la validation de la première, Odoo
        # rejoue sa requête sur un instantané neuf, et elle trouve la ligne.
        self.env.cr.execute(
            "UPDATE project_project SET write_date = write_date WHERE id = %s", (projet.id,))
        tache = projet._progression_tache_du_depot(document.stage_id)
        cible = (tache or projet).sudo()
        try:
            with self.env.cr.savepoint():
                declaration = self.sudo().create({
                    "project_id": projet.id,
                    "document_id": document.id,
                    "document_name": document.name,
                    "task_id": tache.id or False,
                    "declared_at": fields.Datetime.now(),
                    "ip_address": (ip or "")[:64],
                })
        except IntegrityError:
            # Le filet de la contrainte d'unicité : la ligne existe, écrite par
            # une transaction que le verrou n'a pas arrêtée. Rien à refaire, et
            # surtout pas une erreur rendue au client pour un double clic.
            _logger.info(
                "Portail Progression : pièce %s déjà écartée pour le projet %s",
                document.id, projet.id)
            return self._de(projet, document)
        # 🔴 Une NOTE CONSIGNÉE (`_message_log`), comme le dépôt : un
        # `message_post` abonnerait le client au fil de la tâche.
        auteur = projet._progression_auteur_des_notes()
        cible._message_log(
            body=_("The client indicated on the portal that they have nothing "
                   "to provide for: %(doc)s.", doc=document.name),
            author_id=auteur.id,
            message_type="comment",
        )
        # L'avis au responsable est un RÉGLAGE de société, décoché par défaut :
        # quatre pièces écartées à la suite feraient quatre activités et quatre
        # courriels. La note au fil, elle, est toujours là.
        if projet._progression_aviser_du_rien_a_fournir():
            projet._progression_aviser("nothing", cible=cible, waiver_id=declaration.id)
        return declaration


class ProjectProject(models.Model):
    _inherit = "project.project"

    progression_waiver_ids = fields.One2many(
        "bf.progression.waiver", "project_id",
        string="Optional documents set aside by the client")

    def _progression_aviser_du_rien_a_fournir(self):
        """Vrai si la société du mandat veut être avisée d'une pièce écartée.
        La même société que celle dont `_envoyer` lit les canaux."""
        self.ensure_one()
        projet = self.sudo()
        societe = projet.company_id or projet.user_id.company_id
        return bool(societe and societe.progression_notify_nothing)
