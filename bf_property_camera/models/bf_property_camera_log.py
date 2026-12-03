"""Journal des consultations et des extractions d'images.

Ajout seulement : personne ne corrige ni ne supprime une ligne. Seule la purge
de nuit (Loi 25, délai de l'organisation) en retire. Une ligne se crée par
l'assistant « Ouvrir le flux » ou « Consigner une extraction », au nom de la
personne connectée, jamais au nom d'une autre.
"""
from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

LOG_KINDS = [
    ("consultation", "Consultation du flux"),
    ("extraction", "Extraction d'images"),
]

LOG_REASONS = [
    ("incident", "Incident dans l'immeuble"),
    ("police", "Demande d'un corps policier"),
    ("access_request", "Demande d'accès d'une personne filmée"),
    ("maintenance", "Vérification du fonctionnement"),
    ("other", "Autre motif"),
]


class BfPropertyCameraLog(models.Model):
    _name = "bf.property.camera.log"
    _description = "Consultation ou extraction d'images"
    _order = "date desc, id desc"
    _rec_name = "camera_id"

    camera_id = fields.Many2one(
        "bf.property.camera", string="Caméra", required=True,
        ondelete="restrict", index=True, readonly=True,
        help="Une caméra qui a un journal s'archive, elle ne se supprime pas.",
    )
    # Figés à la création, pas liés : déplacer une caméra ne doit pas
    # réécrire le passé (ni la faire changer de société, ni d'organisation,
    # donc de délai de purge).
    building_id = fields.Many2one(
        "bf.property.building", string="Immeuble", readonly=True, index=True,
        ondelete="restrict")
    organisation_id = fields.Many2one(
        "bf.property.organisation", string="Organisation", readonly=True, index=True,
        ondelete="restrict")
    company_id = fields.Many2one("res.company", string="Société", readonly=True, index=True)
    user_id = fields.Many2one(
        "res.users", string="Par", required=True, readonly=True, index=True)
    date = fields.Datetime(string="Le", required=True, readonly=True)
    kind = fields.Selection(LOG_KINDS, string="Geste", required=True, readonly=True)
    reason = fields.Selection(LOG_REASONS, string="Motif", required=True, readonly=True)
    reason_note = fields.Text(string="Précisions", readonly=True)
    request_id = fields.Many2one(
        "bf.property.camera.request", string="Demande d'accès",
        ondelete="restrict", readonly=True)
    period_from = fields.Datetime(string="Images du", readonly=True)
    period_to = fields.Datetime(string="Images au", readonly=True)
    recipient = fields.Char(string="Remises à", readonly=True)

    @api.constrains("kind", "reason", "reason_note", "request_id",
                    "period_from", "period_to", "recipient")
    def _check_complete(self):
        for log in self:
            if log.reason in ("incident", "police", "other") and not (log.reason_note or "").strip():
                raise ValidationError(_("Précisez le motif : quel incident, quel "
                                        "corps policier et quel dossier, ou lequel."))
            if log.reason == "access_request" and not log.request_id:
                raise ValidationError(_("Rattachez la demande d'accès qui motive ce geste."))
            if log.request_id and log.camera_id not in log.request_id.camera_ids:
                raise ValidationError(_("Cette caméra n'est pas visée par la demande "
                                        "d'accès choisie."))
            if log.kind == "extraction":
                if not (log.period_from and log.period_to):
                    raise ValidationError(_("Une extraction dit quelles images : du "
                                            "quand au quand."))
                if log.period_to < log.period_from:
                    raise ValidationError(_("La fin de la période précède son début."))
                if not (log.recipient or "").strip():
                    raise ValidationError(_("Une extraction dit à qui les images ont "
                                            "été remises."))

    @api.model_create_multi
    def create(self, vals_list):
        # Ni le nom ni l'heure ne se choisissent : ce sont ceux de l'appelant,
        # maintenant. L'assistant crée en sudo ; le sudo garde l'uid.
        now = fields.Datetime.now()
        Camera = self.env["bf.property.camera"].sudo()
        for vals in vals_list:
            vals["user_id"] = self.env.uid
            vals["date"] = now
            camera = Camera.browse(vals.get("camera_id"))
            vals["building_id"] = camera.building_id.id
            vals["organisation_id"] = camera.organisation_id.id
            vals["company_id"] = camera.company_id.id
        return super().create(vals_list)

    def write(self, vals):
        raise ValidationError(_("Le journal des caméras ne se corrige pas : "
                                "consignez une nouvelle ligne."))

    def unlink(self):
        if not (self.env.su and self.env.context.get("bf_camera_purge")):
            raise ValidationError(_("Le journal des caméras ne se supprime pas à la "
                                    "main : la purge de nuit le fait au délai de "
                                    "l'organisation."))
        return super().unlink()
