import logging

from markupsafe import Markup

from odoo import _, models
from odoo.exceptions import AccessError, UserError

_logger = logging.getLogger(__name__)

PARAMS = ("bf_calendar_nc_talk.url", "bf_calendar_nc_talk.user", "bf_calendar_nc_talk.password")


class DiscussChannel(models.Model):
    _inherit = "discuss.channel"

    def _bf_espace_appel_possible(self):
        """Le pont Talk est réglé. Pareil pour tous : sans dévoiler le réglage."""
        params = self.env["ir.config_parameter"].sudo()
        return all((params.get_param(cle) or "").strip() for cle in PARAMS)

    def _bf_espace_infos(self):
        infos = super()._bf_espace_infos()
        infos["appel"] = self._bf_espace_appel_possible()
        return infos

    def bf_espace_appel(self):
        """Crée une salle Talk neuve et en poste le lien dans le canal d'équipe.

        Une salle par appel, comme le bouton de l'agenda : un lien de salle publique
        qui resterait d'un appel à l'autre ouvrirait la salle à quiconque l'a vu
        passer une fois. Seuls les membres du canal, usagers internes, appellent.
        """
        self.ensure_one()
        if not self.env.user._is_internal():
            raise AccessError(_("Only internal users can start a call."))
        if not self.bf_equipe_source or self.parent_channel_id or not self.active:
            raise UserError(_("Calls start from a team channel."))
        # Lire le canal prouve l'accès ; seul un MEMBRE appelle, même si le canal
        # est ouvert à tout le personnel (canal de projet non réservé).
        self.check_access("read")
        if not self.is_member:
            raise AccessError(_("Join the team channel to start a call."))
        # 🔴 La salle est un effet EXTERNE que l'annulation ne défait pas. Odoo rejoue
        # toute la requête sur une collision de sérialisation : si elle survenait au
        # `message_post` (date d'intérêt du canal, ligne du membre), chaque rejeu
        # créerait une salle publique de plus. On prend donc d'abord les verrous des
        # lignes que le message écrira : une collision éclate ICI, avant la salle.
        moi = self.env["discuss.channel.member"].search(
            [("channel_id", "=", self.id), ("is_self", "=", True)])
        self.env.cr.execute(
            "SELECT 1 FROM discuss_channel WHERE id = %s FOR NO KEY UPDATE", [self.id])
        self.env.cr.execute(
            "SELECT 1 FROM discuss_channel_member WHERE id = %s FOR NO KEY UPDATE", [moi.id])
        url = self.env["calendar.event"]._create_nc_talk_room(self.name, self.env.user)
        self.message_post(
            body=Markup('📞 %s <a href="%s" target="_blank" rel="noopener">%s</a>') % (
                _("Call started:"), url, _("join the call"),
            ),
            message_type="comment",
            subtype_xmlid="mail.mt_comment",
        )
        _logger.info("bf_team_space_talk : appel du canal %s par %s", self.id, self.env.user.login)
        return url
