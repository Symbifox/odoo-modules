# -*- coding: utf-8 -*-
from odoo import _, api, fields, models
from odoo.exceptions import UserError

# Les états où la présence se constate encore à la porte. En brouillon, la liste
# n'est pas convoquée ; close ou annulée, elle ne change plus.
STATES_OPEN_TO_ATTENDANCE = ("convened", "open")


class BfWheel(models.Model):
    _inherit = "bf.wheel"
    _check_company_auto = True

    assembly_id = fields.Many2one(
        "bf.membership.assembly", string="Assemblée", check_company=True, copy=False,
        domain="[('state', 'in', ('convened', 'open'))]",
        help="Un membre connecté à son compte qui scanne le code QR est aussi noté "
             "« sur place » à la liste des votants de cette assemblée. Une personne "
             "sans compte compte pour le tirage seulement.")

    # ------------------------------------------------------------------
    # Lier une assemblée
    # ------------------------------------------------------------------
    def _check_assembly_link(self, vals):
        """🔴 Lier une assemblée, c'est permettre à la roue d'écrire sa liste de
        votants en sudo. Il faut donc le droit d'écrire CETTE assemblée : sans ce
        contrôle, un responsable de roue sans droit sur les membres ferait noter
        des présences au quorum. Et une roue qui a déjà des inscriptions ne change
        pas d'assemblée : ses membres déjà inscrits n'y seraient jamais notés, ou
        le seraient à la mauvaise."""
        if self.env.su or "assembly_id" not in vals:
            return
        assemblee = self.env["bf.membership.assembly"].browse(vals["assembly_id"] or [])
        if assemblee:
            assemblee.check_access("write")
        for wheel in self:
            if wheel.assembly_id.id != (vals["assembly_id"] or False) and \
                    wheel.with_context(active_test=False).attendee_ids:
                raise UserError(_(
                    "La roue « %(roue)s » a déjà des inscriptions : videz la liste des "
                    "présences avant de changer d'assemblée.", roue=wheel.name))

    @api.model_create_multi
    def create(self, vals_list):
        # 🔴 Le contrôle se fait APRÈS la création, sur ce qui est écrit : un
        # `default_assembly_id` du contexte n'est pas dans `vals`, et l'ORM l'ajoute
        # pendant `super().create` (le module d'assemblée connaît le même
        # piège, `voter.py`).
        wheels = super().create(vals_list)
        if not self.env.su:
            for assemblee in wheels.assembly_id:
                assemblee.check_access("write")
        return wheels

    def write(self, vals):
        self._check_assembly_link(vals)
        return super().write(vals)

    # ------------------------------------------------------------------
    # L'inscription
    # ------------------------------------------------------------------
    def _register_attendee(self, user=None, device_token=None, name=None):
        presence = super()._register_attendee(
            user=user, device_token=device_token, name=name)
        if self.assembly_id and presence.active and presence.kind == "user" \
                and not presence.assembly_checked:
            self._note_assembly_presence(presence)
        return presence

    def _assembly_lines(self, partner):
        """Les lignes de la liste où cette personne est celle qui vote.

        Une même personne peut en porter plusieurs : la sienne, et celle d'une
        organisation membre dont elle est la déléguée votante.
        """
        self.ensure_one()
        if not partner:
            return self.env["bf.membership.assembly.voter"]
        return self.env["bf.membership.assembly.voter"].sudo().search([
            ("assembly_id", "=", self.assembly_id.id),
            ("representative_id", "=", partner.id),
        ])

    def _note_assembly_presence(self, presence):
        """Note « sur place » les lignes ABSENTES de la personne connectée.

        🔴 Le code ne touche que l'absence. Une ligne à distance est déjà
        présente ; une procuration est un écrit que la porte ne défait pas : la
        personne qui l'a donnée s'adresse au secrétariat.

        L'écriture se fait en sudo, mais sous le compte de la personne : le fil
        de l'assemblée la trace à son nom, et les verrous de la liste (assemblée
        close) jouent comme pour le secrétariat.
        """
        self.ensure_one()
        assembly = self.assembly_id
        presence.sudo().write({"assembly_checked": True})
        if assembly.state not in STATES_OPEN_TO_ATTENDANCE:
            return
        lignes = self._assembly_lines(presence.user_id.partner_id).filtered(
            lambda v: v.attendance == "absent")
        if not lignes:
            return
        lignes.write({"attendance": "onsite"})
        presence.sudo().write({"voter_ids": [(4, ligne.id) for ligne in lignes]})
        assembly.sudo()._message_log(body=_(
            "Présence sur place notée par le code QR de la roue « %(roue)s » : %(noms)s.",
            roue=self.name, noms=", ".join(lignes.mapped("display_name"))))

    # ------------------------------------------------------------------
    # Ce que voient la personne et la salle
    # ------------------------------------------------------------------
    def _checkin_notes(self, user, presence):
        notes = super()._checkin_notes(user, presence)
        assembly = self.assembly_id
        if not assembly or not presence.active:
            return notes
        if presence.kind != "user" or presence.user_id != user:
            notes.append({"kind": "info", "text": _(
                "Membre de l'organisme? Connectez-vous à votre compte pour que votre "
                "présence compte aussi à l'assemblée « %(assemblee)s ».",
                assemblee=assembly.name)})
            return notes
        lignes = self._assembly_lines(user.partner_id)
        if not lignes:
            notes.append({"kind": "info", "text": _(
                "Votre compte ne figure pas à la liste des votants de « %(assemblee)s » : "
                "votre présence compte pour le tirage seulement.", assemblee=assembly.name)})
            return notes
        for ligne in lignes:
            pour = ligne.display_name
            if ligne.attendance in ("onsite", "remote"):
                notes.append({"kind": "success", "text": _(
                    "Présence notée à l'assemblée « %(assemblee)s » : %(ligne)s.",
                    assemblee=assembly.name, ligne=pour)})
            elif ligne.attendance == "proxy":
                notes.append({"kind": "warning", "text": _(
                    "%(ligne)s a donné une procuration pour « %(assemblee)s », et elle "
                    "reste inscrite. Pour voter vous-même, adressez-vous au secrétariat.",
                    ligne=pour, assemblee=assembly.name)})
            else:
                notes.append({"kind": "warning", "text": _(
                    "La présence à « %(assemblee)s » ne se note pas par ce code en ce "
                    "moment (%(ligne)s) : adressez-vous au secrétariat.",
                    assemblee=assembly.name, ligne=pour)})
        return notes

    def _checkin_confirm_notes(self, user):
        notes = super()._checkin_confirm_notes(user)
        assembly = self.assembly_id
        if not assembly or assembly.state not in STATES_OPEN_TO_ATTENDANCE:
            return notes
        if self._assembly_lines(user.partner_id).filtered(lambda v: v.attendance == "absent"):
            # Une assemblée hybride : le lien peut circuler dans un clavardage. La
            # personne doit savoir, AVANT le bouton, qu'il la dit dans la salle.
            notes.append({"kind": "info", "text": _(
                "En confirmant, votre présence SUR PLACE est aussi notée à l'assemblée "
                "« %(assemblee)s ». Si vous suivez l'assemblée à distance, adressez-vous "
                "au secrétariat plutôt.", assemblee=assembly.name)})
        return notes

    def _presence_display(self):
        data = super()._presence_display()
        assembly = self.assembly_id.sudo()
        if not assembly:
            return data
        membres = self.env["bf.wheel.attendee"].sudo().search_count([
            ("wheel_id", "=", self.id), ("voter_ids", "!=", False)])
        data["lines"].append(
            # En français, zéro et un prennent le singulier.
            _("%(n)s membre votant", n=membres) if membres <= 1
            else _("%(n)s membres votants", n=membres))
        if assembly.quorum_met:
            data["lines"].append(_("quorum atteint"))
        else:
            data["lines"].append(_(
                "quorum : %(voix)s voix sur %(requis)s",
                voix=assembly.voice_count, requis=assembly.quorum_required))
        return data
