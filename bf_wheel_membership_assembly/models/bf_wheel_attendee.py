# -*- coding: utf-8 -*-
from odoo import _, api, fields, models

from .bf_wheel import STATES_OPEN_TO_ATTENDANCE


class BfWheelAttendee(models.Model):
    _inherit = "bf.wheel.attendee"

    voter_ids = fields.Many2many(
        "bf.membership.assembly.voter", "bf_wheel_attendee_voter_rel",
        "attendee_id", "voter_id", string="Présence notée à l'assemblée", readonly=True,
        help="Les lignes de la liste des votants que CE code QR a notées sur place. "
             "Le retrait de l'inscription les remet à « Absence ».")
    # Posé à la première inscription sous un compte : la présence à l'assemblée ne
    # s'examine qu'une fois, même si la personne rescanne d'un autre appareil.
    assembly_checked = fields.Boolean(
        string="Présence à l'assemblée examinée", readonly=True, copy=False)
    reverted_voter_ids = fields.Many2many(
        "bf.membership.assembly.voter", "bf_wheel_attendee_voter_reverted_rel",
        "attendee_id", "voter_id", string="Présence défaite au retrait", readonly=True,
        help="Les lignes que le RETRAIT de cette inscription a remises à l'absence : "
             "seules celles-là reviennent sur place si l'inscription est remise.")
    is_member = fields.Boolean(string="Membre votant", compute="_compute_is_member")

    @api.depends("voter_ids")
    def _compute_is_member(self):
        for presence in self:
            presence.is_member = bool(presence.voter_ids)

    def action_remove(self):
        """🔴 Retirer une inscription retire aussi la présence qu'ELLE a notée.

        Seules les lignes que ce code a fait passer « sur place » reviennent à
        l'absence, et seulement si elles y sont encore : une présence corrigée
        depuis par le secrétariat (à distance, procuration) ne se défait pas.
        Un votant qui porte des procurations ne peut pas redevenir absent : il
        sort quand même de la roue, sa présence reste, et le fil le dit.
        """
        self._check_animation()
        en_jeu = self.filtered("active")
        res = super().action_remove()
        for presence in en_jeu.with_context(active_test=False):
            lignes = self.env["bf.membership.assembly.voter"].sudo()
            for ligne in presence.voter_ids.sudo().filtered(
                    lambda v: v.attendance == "onsite"
                    and v.assembly_id.state in STATES_OPEN_TO_ATTENDANCE):
                soeur = presence._sibling_in_play(ligne)
                if soeur:
                    # 🔴 La personne est encore inscrite à une autre roue de la
                    # même assemblée : elle reste sur place, et c'est CETTE
                    # inscription qui porte désormais la ligne. Sans ce relais,
                    # retirer ensuite la sœur ne défaisait rien.
                    soeur.sudo().write({"voter_ids": [(4, ligne.id)]})
                    presence.sudo().write({"voter_ids": [(3, ligne.id)]})
                elif self._holds_proxies(ligne):
                    # Un votant qui porte des procurations ne redevient pas absent
                    # (la liste le refuse) : il sort de la roue, sa présence reste,
                    # et le fil de l'assemblée le dit au secrétariat.
                    ligne.assembly_id._message_log(body=_(
                        "Inscription retirée de la roue « %(roue)s » par %(qui)s : %(nom)s "
                        "porte des procurations, sa présence n'est pas défaite. Au "
                        "secrétariat de la corriger s'il y a lieu.",
                        roue=presence.wheel_id.name, qui=self.env.user.name,
                        nom=ligne.display_name))
                else:
                    lignes |= ligne
            presence.sudo().write({"reverted_voter_ids": [(6, 0, lignes.ids)]})
            if lignes:
                lignes.write({"attendance": "absent"})
                for assembly in lignes.assembly_id:
                    assembly._message_log(body=_(
                        "Inscription retirée de la roue « %(roue)s » par %(qui)s : la "
                        "présence notée par le code QR revient à l'absence (%(noms)s).",
                        roue=presence.wheel_id.name, qui=self.env.user.name,
                        noms=", ".join(lignes.filtered(
                            lambda v, a=assembly: v.assembly_id == a).mapped("display_name"))))
        return res

    def _sibling_in_play(self, ligne):
        """L'inscription EN JEU de la même personne à une AUTRE roue active liée à
        la même assemblée, s'il y en a une. `active` explicite : le contexte de
        l'appelant (la liste des présences porte `active_test: False`) ne doit
        pas faire compter une inscription retirée."""
        self.ensure_one()
        if not self.user_id:
            return self.browse()
        return self.sudo().with_context(active_test=True).search([
            ("id", "!=", self.id),
            ("active", "=", True),
            ("user_id", "=", self.user_id.id),
            ("wheel_id.active", "=", True),
            ("wheel_id.assembly_id", "=", ligne.assembly_id.id),
        ], limit=1)

    @api.model
    def _holds_proxies(self, ligne):
        return bool(ligne.sudo().search_count([
            ("proxy_holder_id", "=", ligne.id), ("attendance", "=", "proxy")]))

    def action_restore(self):
        """🔴 Ne remet sur place QUE ce que le retrait avait défait.

        Une ligne que le secrétariat a remise à l'absence entre-temps (la
        personne est partie) n'est pas dans `reverted_voter_ids` : « Retirer »
        puis « Remettre » ne la ramène pas au quorum.
        """
        self._check_animation()
        retirees = self.with_context(active_test=False).filtered(lambda a: not a.active)
        res = super().action_restore()
        for presence in retirees:
            lignes = presence.reverted_voter_ids.sudo().filtered(
                lambda v: v.attendance == "absent"
                and v.assembly_id.state in STATES_OPEN_TO_ATTENDANCE)
            presence.sudo().write({"reverted_voter_ids": [(5, 0, 0)]})
            if lignes:
                lignes.write({"attendance": "onsite"})
                for assembly in lignes.assembly_id:
                    assembly._message_log(body=_(
                        "Inscription remise sur la roue « %(roue)s » par %(qui)s : "
                        "présence sur place notée de nouveau (%(noms)s).",
                        roue=presence.wheel_id.name, qui=self.env.user.name,
                        noms=", ".join(lignes.filtered(
                            lambda v, a=assembly: v.assembly_id == a).mapped("display_name"))))
        return res
