"""Ce que les caméras ajoutent à l'organisation : la conservation du journal,
la purge de nuit et la section de l'EFVP du contrôle d'accès."""
from odoo import _, api, fields, models
from odoo.exceptions import ValidationError


class BfPropertyOrganisation(models.Model):
    _inherit = "bf.property.organisation"

    camera_log_retention_days = fields.Integer(
        string="Conservation du journal des caméras (jours)",
        default=365,
        help="Consultations, extractions et demandes d'accès répondues : "
             "supprimées après ce délai. 0 = jamais, à justifier dans l'EFVP. "
             "Une demande sans réponse, ou en recours, n'est jamais supprimée.",
    )

    @api.constrains("camera_log_retention_days")
    def _check_camera_log_retention(self):
        for org in self:
            if org.camera_log_retention_days < 0:
                raise ValidationError(_("La conservation ne peut pas être négative."))

    @api.model
    def _cron_camera_purge(self):
        """Supprime le journal échu. Jamais une demande encore à répondre, ni
        une ligne de journal liée à une demande qu'on garde."""
        today = fields.Date.context_today(self)
        Log = self.env["bf.property.camera.log"].sudo().with_context(bf_camera_purge=True)
        Request = self.env["bf.property.camera.request"].sudo().with_context(
            bf_camera_purge=True)
        # Une organisation archivée garde des renseignements : elle se purge aussi.
        orgs = self.sudo().with_context(active_test=False).search(
            [("camera_log_retention_days", ">", 0)])
        limits = {org.id: fields.Datetime.to_datetime(
            fields.Date.subtract(today, days=org.camera_log_retention_days)) for org in orgs}
        # Les demandes échues, toutes organisations : closes par le serveur
        # (closed_at, jamais une date saisie) avant le délai de LEUR organisation.
        old_requests = Request.browse()
        for org in orgs:
            old_requests |= Request.search([
                ("organisation_id", "=", org.id),
                ("state", "!=", "received"),
                ("recourse_pending", "=", False),
                ("closed_at", "!=", False),
                ("closed_at", "<", limits[org.id]),
            ])
        # Chaque ligne s'en va à SA date et au délai de SON organisation : jamais
        # parce que sa demande est vieille. Une ligne d'une demande qu'on garde
        # reste avec elle, même si la demande a changé d'organisation.
        for org in orgs:
            Log.search([
                ("organisation_id", "=", org.id),
                ("date", "<", limits[org.id]),
                "|", ("request_id", "=", False), ("request_id", "in", old_requests.ids),
            ]).unlink()
        # Une demande ne part que lorsque plus rien du journal ne s'y rattache.
        still = set(Log.search([("request_id", "in", old_requests.ids)]).request_id.ids)
        old_requests.filtered(lambda r: r.id not in still).unlink()

    def _bf_access_efvp_extras(self):
        extras = super()._bf_access_efvp_extras()
        cams = self.env["bf.property.camera"].sudo().search(
            [("organisation_id", "in", self.ids)])
        if not cams:
            return extras
        Cam = cams._fields
        modes = dict(Cam["recording_mode"]._description_selection(self.env))
        places = dict(Cam["storage_location"]._description_selection(self.env))
        items = []
        areas = self.env["bf.property.camera.area"].sudo().search(
            [("organisation_id", "in", self.ids)])
        types = dict(self.env["bf.property.camera.area"]._fields["area_type"]
                     ._description_selection(self.env))
        for area in areas:
            items.append(" ".join([
                _("Aire filmée : %(area)s (%(type)s, %(building)s), %(n)d caméra(s).") % {
                    "area": area.name, "type": types.get(area.area_type, ""),
                    "building": area.building_id.name, "n": len(area.camera_ids)},
                _("Pourquoi la filmer : %s.") % (area.reason or "").strip().rstrip("."),
                (_("Solutions moins intrusives envisagées : %s.")
                 % area.alternatives.strip().rstrip(".")
                 if (area.alternatives or "").strip()
                 else _("Solutions moins intrusives envisagées : rien n'est déclaré, "
                        "à compléter.")),
                (_("Affiche de l'aire posée le %(date)s%(where)s.") % {
                    "date": fields.Date.to_string(area.sign_date),
                    "where": (", " + area.sign_location) if area.sign_location else ""}
                 if area.sign_date else _("Aucune affiche déclarée pour l'aire.")),
            ]))
        for cam in cams:
            where = " / ".join(n for n in (cam.access_point_id.name, cam.area_id.name) if n)
            parts = [
                _("%(cam)s (%(point)s) : filme %(fov)s.") % {
                    "cam": cam.name, "point": where,
                    "fov": (cam.field_of_view or "").strip()},
                (_("Exclu du champ : %s.") % cam.field_excluded.strip()
                 if (cam.field_excluded or "").strip()
                 else _("Exclu du champ : rien n'est déclaré, à compléter.")),
                _("Enregistrement : %(mode)s ; conservation de %(days)d jours ; "
                  "images gardées : %(where)s%(provider)s.") % {
                    "mode": modes.get(cam.recording_mode, ""),
                    "days": cam.retention_days,
                    "where": places.get(cam.storage_location, ""),
                    "provider": (" (%s)" % cam.provider) if cam.provider else ""},
                (_("Son capté : à justifier.") if cam.records_audio
                 else _("Aucun son capté.")),
                (_("Affiche posée le %(date)s%(where)s.") % {
                    "date": fields.Date.to_string(cam.sign_date),
                    "where": (", " + cam.sign_location) if cam.sign_location else ""}
                 if cam.sign_date else
                 _("Affiche : celle de l'aire.") if cam.area_id.sign_date else
                 _("Aucune affiche déclarée : à poser avant de filmer.")),
                # Le gabarit ne nomme personne : un nombre, pas des noms.
                (_("Personnes qui ont accès aux images : %d.") % len(cam.viewer_ids)
                 if cam.viewer_ids else _("Personne n'a accès aux images depuis le "
                                          "logiciel.")),
            ]
            items.append(" ".join(parts))
        items += [
            _("Ce que le logiciel garde : la description de chaque caméra, qui a "
              "accès aux images, un journal de chaque ouverture du flux et de "
              "chaque extraction (qui, quand, pourquoi, à qui), et les demandes "
              "d'accès des personnes filmées. Aucune image, aucun identifiant de "
              "connexion à l'enregistreur."),
            _("Conservation de ce journal : %s.") % (
                _("%d jours") % self[:1].camera_log_retention_days
                if self[:1].camera_log_retention_days else _("illimitée, à justifier")),
            _("Le logiciel ne fait aucune reconnaissance faciale ni autre "
              "biométrie. Si l'enregistreur ou le service du fabricant en offre "
              "(recherche par visage), la fonction est désactivée, ou déclarée à "
              "la Commission d'accès à l'information avant usage (LCCJTI, art. 44 "
              "et 45)."),
            _("Le journal ne voit que les ouvertures du flux faites depuis le "
              "logiciel. Une consultation par l'application du fabricant ou à "
              "l'écran de l'enregistreur n'y paraît pas : l'organisation la "
              "consigne par « Consigner une extraction » si elle copie des images, "
              "et encadre les autres accès chez le fabricant."),
            _("Le suivi de la fiche de chaque caméra garde l'historique des "
              "personnes autorisées à voir les images, tant que la caméra existe."),
            _("À encadrer hors du logiciel : entente écrite avec le fournisseur "
              "du nuage, s'il y en a un, et évaluation préalable si les images "
              "sont gardées hors du Québec (LPRPSP, art. 17) ; réglage de la conservation "
              "dans l'enregistreur lui-même."),
        ]
        extras.append({"title": _("Caméras"), "items": items})
        return extras
