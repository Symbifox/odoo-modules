"""Pont Babillard → Discuss.

Une publication arrivée au fil s'annonce, une seule fois, dans les canaux Discuss
dont TOUS les lecteurs font partie de son audience.
"""
import logging
from contextlib import contextmanager
from textwrap import shorten

from markupsafe import Markup

from odoo import api, fields, models
from odoo.service.model import PG_CONCURRENCY_EXCEPTIONS_TO_RETRY
from odoo.tools import html2plaintext, str2bool

_logger = logging.getLogger(__name__)

PARAM_ACTIF = "bf_babillard_discuss.actif"
PARAM_CANAL = "bf_babillard_discuss.channel_id"
LONGUEUR_EXTRAIT = 280



@contextmanager
def point_isole(env, quoi):
    """Un essai qui peut échouer sans emporter le geste de l'usager.

    - vide l'ORM d'abord, puis un point de sauvegarde qui ne vide PAS : un point « qui
      vide » lancerait `cr.flush()`, donc les pré-commits de tous les modules ;
    - une collision avec une requête voisine REMONTE : Odoo rejoue toute la requête ;
    - toute autre panne est consignée ; le cache est effacé (`clear()`, pas
      `invalidate_all()`, qui écrirait d'abord en base ce que l'annulation a défait) ;
    - les notifications du bus posées pendant l'essai annulé sont retirées :
      `ROLLBACK TO SAVEPOINT` ne touche pas `cr.precommit.data`.
    """
    env.flush_all()
    data = env.cr.precommit.data
    bus_avant = data.get("bus.bus.values")
    n_avant = len(bus_avant) if bus_avant is not None else 0
    try:
        with env.cr.savepoint(flush=False):
            yield
            env.flush_all()
    except PG_CONCURRENCY_EXCEPTIONS_TO_RETRY:
        raise
    except Exception:
        env.clear()
        bus_apres = data.get("bus.bus.values")
        if bus_apres is not None:
            del bus_apres[n_avant if bus_apres is bus_avant else 0:]
        _logger.exception("%s : en échec, rien n'en reste", quoi)


class BabillardPost(models.Model):
    _inherit = "bf.babillard.post"

    discuss_annonce_le = fields.Datetime(
        "Announced in Discuss on", readonly=True, copy=False,
        help="When this publication was announced in Discuss. It is announced once: "
             "taken down then published again, it is not announced a second time.",
    )

    def _apres_passage_au_fil(self):
        res = super()._apres_passage_au_fil()
        a_annoncer = self.filtered(lambda p: p.state == "publie" and not p.discuss_annonce_le)
        if a_annoncer and a_annoncer._bf_discuss_actif():
            # Un point de sauvegarde « qui vide » lancerait ici, au milieu du geste, les
            # pré-commits de tous les modules (suivi des champs, bf_team_space), et son
            # annulation les effacerait (`cr.clear()`). On vide nous-mêmes, puis un point
            # qui ne vide pas.
            # 🔴 Une collision avec une requête voisine REMONTE :
            # Odoo rejoue toute la requête. L'avaler publiait sans
            # annonce, pour toujours.
            for post in a_annoncer:
                with point_isole(self.env, f"bf_babillard_discuss : publication {post.id} non "
                                           "annoncée dans Discuss ; elle reste au babillard"):
                    post._bf_discuss_annoncer()
        return res

    @api.model
    def _bf_discuss_actif(self):
        return str2bool(self.env["ir.config_parameter"].sudo().get_param(PARAM_ACTIF, "False"), False)

    @api.model
    def _bf_discuss_canal_choisi(self):
        """Le canal des paramètres, sinon #general."""
        Canal = self.env["discuss.channel"].sudo()
        try:
            canal_id = int(self.env["ir.config_parameter"].sudo().get_param(PARAM_CANAL) or 0)
        except (TypeError, ValueError):
            canal_id = 0
        canal = Canal.browse(canal_id).exists() if canal_id else Canal
        return canal or self.env.ref("mail.channel_all_employees", raise_if_not_found=False) or Canal

    def _bf_discuss_candidats(self):
        self.ensure_one()
        Canal = self.env["discuss.channel"].sudo()
        candidats = self._bf_discuss_canal_choisi()
        # Le canal d'équipe de chaque département visé, si bf_team_space est là.
        if self.audience == "departements" and "bf_department_id" in Canal._fields:
            candidats |= Canal.search([("bf_department_id", "in", self.department_ids.ids)])
        return candidats

    def _bf_discuss_canaux(self):
        """🔴 Les candidats dont chaque lecteur est un destinataire de la publication.

        Lecteur = qui peut ouvrir le canal, membre ou non :
        - un membre : un invité, ou un partenaire qui a un compte actif (interne OU
          portail). Un canal avec un invité n'est jamais retenu ;
        - 🔴 un canal ORDINAIRE se lit aussi sans en être membre : Odoo l'ouvre à tout
          son groupe autorisé (`group_public_id`, les internes de TOUTES les sociétés), et
          à tout le monde, portail compris, quand ce groupe est vide. Seul un canal d'équipe privé (`bf_team_space`) se borne à ses
          membres.
        Le contrôle se fait sur le canal réel, pas sur son nom : #general reçoit tout le
        monde, y compris d'autres sociétés et des comptes techniques.
        """
        self.ensure_one()
        destinataires = self._destinataires().partner_id
        Users = self.env["res.users"].sudo().with_context(active_test=True)
        retenus = self.env["discuss.channel"].sudo()
        for canal in self._bf_discuss_candidats():
            if not canal.active or canal.channel_type != "channel" or canal.parent_channel_id:
                continue
            membres = canal.channel_member_ids
            if membres.filtered("guest_id"):
                continue
            lecteurs = membres.partner_id.filtered(
                lambda p: p.with_context(active_test=True).user_ids)
            if not canal._fields.get("bf_equipe_privee") or not canal.bf_equipe_privee:
                if not canal.group_public_id:
                    continue  # ouvert à tous, portail compris : jamais retenu
                # Les administrateurs lisent tout canal ordinaire (règle du cœur
                # `ir_rule_discuss_channel_group_system`, en OU) : lecteurs eux aussi.
                lecteurs |= Users.search([("groups_id", "in", (
                    canal.group_public_id | self.env.ref("base.group_system")).ids)]).partner_id
            if lecteurs and not (lecteurs - destinataires):
                retenus |= canal
        return retenus

    def _bf_discuss_corps(self):
        self.ensure_one()
        env = self.env
        lien = f"{self.get_base_url()}/mail/view?model=bf.babillard.post&res_id={self.id}"
        libelle = dict(self._fields["type_publication"]._description_selection(env)).get(
            self.type_publication, "")
        corps = Markup("<p>📌 <b>%s</b> : <a href=\"%s\">%s</a></p>") % (libelle, lien, self.name)
        # `shorten` recolle les blancs : les paragraphes du corps deviennent une ligne.
        extrait = shorten(html2plaintext(self.corps_html or ""), LONGUEUR_EXTRAIT, placeholder=" …")
        if extrait:
            corps += Markup("<p>%s</p>") % extrait
        if self.lecture_requise:
            corps += Markup("<p><i>%s</i></p>") % env._("To read and confirm on the noticeboard.")
        return corps

    def _bf_discuss_annoncer(self):
        self.ensure_one()
        langue = self.company_id.partner_id.lang or self._langue_de_la_maison()
        post = self.sudo().with_context(lang=langue)
        canaux = post._bf_discuss_canaux()
        if canaux:
            corps = post._bf_discuss_corps()
            auteur = post.auteur_user_id.partner_id
            for canal in canaux:
                canal.message_post(
                    body=corps, author_id=auteur.id or None,
                    message_type="comment", subtype_xmlid="mail.mt_comment",
                )
        # Daté même sans canal retenu : republier plus tard ne réannonce pas.
        post.discuss_annonce_le = fields.Datetime.now()
        return canaux
