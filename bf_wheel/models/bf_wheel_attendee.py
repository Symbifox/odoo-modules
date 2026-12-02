# -*- coding: utf-8 -*-
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import UserError

# Ce qu'une personne de la salle peut écrire : un nom affiché sur une part de la
# roue. Assez pour « Marie-Ève Bélanger-Tremblay », pas pour un paragraphe.
NAME_MAX = 60


class BfWheelAttendee(models.Model):
    """Une personne qui a scanné le code QR d'une roue : une part de la roue.

    🔴 Personne ne crée de présence à la main ni par RPC : la seule porte est la
    page publique du code QR (`/roue/<jeton>`), qui écrit en sudo après ses
    propres contrôles. Une main peut RETIRER une présence (l'animation écarte
    une inscription d'une personne absente) et la remettre, jamais en ajouter.
    """

    _name = "bf.wheel.attendee"
    _description = "Présence à une roue de fortune"
    _order = "wheel_id, create_date, id"

    wheel_id = fields.Many2one(
        "bf.wheel", string="Roue", required=True, ondelete="cascade",
        index=True, readonly=True)
    company_id = fields.Many2one(related="wheel_id.company_id", store=True, index=True)
    name = fields.Char(string="Nom affiché", required=True, readonly=True)
    kind = fields.Selection(
        [("user", "Avec son compte"), ("guest", "Sans compte")],
        string="Inscription", required=True, readonly=True)
    user_id = fields.Many2one(
        "res.users", string="Compte", readonly=True, ondelete="set null", index=True)
    # L'empreinte du témoin de l'appareil, jamais le témoin lui-même : la base ne
    # garde rien qui permettrait de se faire passer pour cet appareil.
    device_hash = fields.Char(string="Appareil", readonly=True, index=True, copy=False)
    active = fields.Boolean(
        string="En jeu", default=True, readonly=True,
        help="Une présence retirée par l'animation ne revient pas sur la roue, et "
             "l'appareil qui l'a faite ne peut pas s'inscrire de nouveau.")
    drawn = fields.Boolean(
        string="Tirée", readonly=True,
        help="Sortie de la roue par un tirage, quand la roue retire ses gagnants.")
    removed_by_id = fields.Many2one("res.users", string="Retirée par", readonly=True)
    removed_date = fields.Datetime(string="Retirée le", readonly=True)

    _sql_constraints = [
        # 🔴 Les deux gardes de doublon sont dans la BASE, pas seulement dans la
        # route : deux touches rapides sur le même téléphone partent en deux
        # requêtes simultanées, et une lecture « déjà inscrit ? » faite par
        # chacune répondrait non aux deux. NULL n'entre pas en conflit : un
        # invité n'a pas de compte, une personne connectée a son témoin.
        ("wheel_user_uniq", "unique(wheel_id, user_id)",
         "Ce compte est déjà inscrit à cette roue."),
        ("wheel_device_uniq", "unique(wheel_id, device_hash)",
         "Cet appareil a déjà inscrit une personne à cette roue."),
    ]

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            raise UserError(_(
                "Une présence s'inscrit par le code QR de la roue, pas à la main."))
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.su:
            raise UserError(_(
                "Une présence ne se modifie pas : l'animation la retire ou la remet."))
        return super().write(vals)

    # ------------------------------------------------------------------
    # L'animation retire, et remet
    # ------------------------------------------------------------------
    def _check_animation(self):
        for wheel in self.wheel_id:
            wheel._can_spin()

    def action_remove(self):
        """Retire une présence de la roue : une personne absente, un doublon."""
        self._check_animation()
        en_jeu = self.filtered("active")
        en_jeu.sudo().write({
            "active": False,
            "removed_by_id": self.env.user.id,
            "removed_date": fields.Datetime.now(),
        })
        return True

    def action_restore(self):
        """Remet une présence retirée par erreur."""
        self._check_animation()
        self.with_context(active_test=False).filtered(lambda a: not a.active).sudo().write({
            "active": True,
            "removed_by_id": False,
            "removed_date": False,
        })
        return True

    # ------------------------------------------------------------------
    # L'élagage
    # ------------------------------------------------------------------
    @api.model
    def _gc_attendees(self, now=None):
        """Efface les présences au terme du délai de conservation de la roue.

        Une liste de présents est un renseignement personnel : qui était dans la
        salle, tel jour. Elle sert le temps du tirage. Le registre garde le
        gagnant et le compte des candidats ; leurs noms partent avec lui.
        """
        now = now or fields.Datetime.now()
        wheels = self.env["bf.wheel"].sudo().with_context(active_test=False).search(
            [("claim_retention_days", ">", 0)])
        effaces = 0
        for wheel in wheels:
            limite = now - timedelta(days=wheel.claim_retention_days)
            presences = self.sudo().with_context(active_test=False).search([
                ("wheel_id", "=", wheel.id),
                ("create_date", "<", limite),
            ])
            effaces += len(presences)
            presences.unlink()
        return effaces
