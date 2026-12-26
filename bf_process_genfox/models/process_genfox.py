# -*- coding: utf-8 -*-
"""Le raffinage de la prose d'une cartographie par GenFox.

Même mécanique que `bf_meeting` : un assistant recueille des consignes
libres, la passe part dans un fil détaché, l'état vit sur la fiche et le
résultat est posté au chatter. Ce qui change, c'est le **périmètre** : la
passe travaille la prose du livrable, jamais le tracé.

⚠️ Le tracé n'est pas protégé par une phrase dans un README. Une empreinte
est prise avant de lancer, et le module refuse le résultat si elle a bougé.
Une consigne qu'on ne peut pas vérifier n'est pas une garantie, c'est un
souhait — et le skill tourne avec `--dangerously-skip-permissions`.
"""
import hashlib
import json
import logging
import threading
from datetime import timedelta

from markupsafe import Markup, escape

from odoo import _, api, fields, models
from odoo.exceptions import UserError

from odoo.addons.bf_ai_bridge.tools import transport

_logger = logging.getLogger(__name__)

#: Le point de terminaison du pont.
ENDPOINT = "/carto-assist"

#: Au-delà, le pont a de toute façon rendu la main.
DEFAULT_TIMEOUT = 600

#: Au-delà de ce délai sans signal, une passe « en cours » est réputée perdue.
#: Sans ce garde-fou, un pont tombé en cours de route laisse le bouton caché
#: pour toujours et la fiche paraît figée.
STALE_MINUTES = 20

#: Plafond du détail d'état. Il est écrit par le pont, donc par du texte qui
#: ne vient pas d'ici.
MAX_MESSAGE = 500

#: Plafond des consignes. Elles sont collées dans le prompt : sans limite,
#: elles pousseraient le corps du skill hors de l'attention du modèle.
MAX_INSTRUCTIONS = 4000


class BfProcessGenfox(models.Model):
    _inherit = "bf.process"

    genfox_state = fields.Selection(
        [("none", "Jamais raffinée"),
         ("queued", "Raffinage en cours"),
         ("done", "Raffinée"),
         ("error", "Échec du raffinage")],
        string="Raffinage Gen", default="none", readonly=True, copy=False,
        help="Où en est la dernière passe Gen sur la prose du livrable.")
    genfox_date = fields.Datetime(
        string="Raffinage — dernier signal", readonly=True, copy=False)
    genfox_message = fields.Char(
        string="Raffinage — détail", readonly=True, copy=False)
    genfox_available = fields.Boolean(
        string="Gen joignable", compute="_compute_genfox_available",
        help="La socket du pont répond. Sans elle, le bouton se retire :"
             " mieux vaut pas de bouton qu'un bouton qui échoue.")
    genfox_pending = fields.Boolean(
        string="Raffinage en cours", compute="_compute_genfox_pending")

    def _compute_genfox_available(self):
        # une seule lecture pour tout le jeu : la vérification touche le
        # système de fichiers, et une fiche en liste l'appellerait par ligne
        joignable = self.env["bf.ai.bridge"].available()
        for rec in self:
            rec.genfox_available = joignable

    @api.depends("genfox_state", "genfox_date")
    def _compute_genfox_pending(self):
        """« En cours » se périme.

        Sans péremption, un pont tombé pendant une passe laisse l'état à
        « queued » pour toujours : le bouton reste caché et la fiche paraît
        figée sans que rien ne l'explique.
        """
        minutes = int(self.env["ir.config_parameter"].sudo().get_param(
            "bf_process_genfox.stale_minutes", STALE_MINUTES))
        limite = fields.Datetime.now() - timedelta(minutes=minutes)
        for rec in self:
            rec.genfox_pending = bool(
                rec.genfox_state == "queued"
                and rec.genfox_date
                and rec.genfox_date > limite
            )

    # ------------------------------------------------------------- empreinte
    def _genfox_empreinte_trace(self):
        """L'empreinte du TRACÉ, à l'exclusion de la prose.

        Ce qui est haché : les niveaux, les couloirs, les pools, les nœuds,
        les flux et les messages — tout ce que le contrôle qualité a validé.
        Les sections du livrable n'y sont pas, puisque ce sont elles que la
        passe a le droit de changer.
        """
        self.ensure_one()
        # `to_dicts()` rend exactement la forme qui part dans le PDF et dans
        # les deux XML : hacher ça, c'est hacher ce qu'on livre.
        brut = json.dumps(self.to_dicts(), sort_keys=True, ensure_ascii=False,
                          default=str)
        return hashlib.sha256(brut.encode("utf-8")).hexdigest()

    # ---------------------------------------------------------------- gardes
    def _check_genfox_access(self):
        """Réservé aux gestionnaires de cartographie.

        Le pont lance `claude -p --dangerously-skip-permissions`, qui
        contourne toute vérification côté Claude. La garde est donc ici, et
        elle est la seule.
        """
        if not self.env.user.has_group("bf_process.group_bf_process_manager"):
            raise UserError(_(
                "Le raffinage Gen est réservé aux gestionnaires de"
                " cartographies."))

    def _check_genfox_possible(self):
        """Ce qu'il faut pour que la passe ait un sens."""
        self.ensure_one()
        self._check_genfox_access()
        if self.state == "valide":
            raise UserError(_(
                "« %s » est une version validée : sa prose est gelée."
                " Rouvrez-la, ou créez la version suivante.") % self.name)
        if not self.diagram_ids:
            raise UserError(_(
                "« %s » n'a encore aucun niveau : il n'y a pas de carte à"
                " commenter.") % self.name)
        self.env["bf.ai.bridge"].check_available(_("le raffinage Gen"))

    def set_genfox_state(self, state, message=""):
        """Surface RPC : le pont écrit l'avancement par ce chemin."""
        if state not in dict(self._fields["genfox_state"].selection):
            _logger.warning("set_genfox_state : état inconnu %r", state)
            return False
        self.write({
            "genfox_state": state,
            "genfox_date": fields.Datetime.now(),
            "genfox_message": (message or "").strip()[:MAX_MESSAGE] or False,
        })
        return True

    # --------------------------------------------------------------- actions
    def action_ouvrir_assistant_genfox(self):
        self.ensure_one()
        self._check_genfox_access()
        return {
            "type": "ir.actions.act_window",
            "name": _("Raffiner avec Gen"),
            "res_model": "bf.process.refine.wizard",
            "view_mode": "form",
            "target": "new",
            "context": {"default_process_id": self.id},
        }

    def action_raffiner_genfox(self, instructions=None):
        """Lancer la passe. Le fil est détaché : elle dure des minutes."""
        self.ensure_one()
        self._check_genfox_possible()

        instructions = (instructions or "").strip()[:MAX_INSTRUCTIONS]
        if instructions:
            # note interne, aucun courriel : trace durable, et second canal
            # de lecture pour le skill si le prompt a été tronqué au pont
            self.message_post(
                body=Markup(
                    "<p><b>Consignes de raffinage</b> — transmises à Gen"
                    " par %s :</p>"
                    "<div style=\"border-left:3px solid #29ABE2;"
                    "padding-left:.75em;margin:.25em 0;color:#444;\">%s</div>"
                ) % (self.env.user.name,
                     escape(instructions).replace("\n", Markup("<br/>"))),
                subtype_xmlid="mail.mt_note",
            )

        ICP = self.env["ir.config_parameter"].sudo()
        timeout = int(ICP.get_param("bf_process_genfox.bridge_timeout",
                                    DEFAULT_TIMEOUT))
        tenant = (ICP.get_param("bf_process_genfox.bridge_tenant")
                  or ICP.get_param("bf_meeting.bridge_tenant", "bf")
                  or "bf").strip()

        # capturés ici : le fil détaché survit à ce curseur et ne peut plus
        # relire la configuration
        socket_path = self.env["bf.ai.bridge"].socket_path()
        empreinte = self._genfox_empreinte_trace()
        process_id = self.id
        db_name = self.env.cr.dbname
        uid = self.env.user.id
        declencheur = self.env.user.login

        self.set_genfox_state(
            "queued", _("Lancement demandé par %s") % self.env.user.name)

        def _run():
            from odoo import api as _api, registry as _registry
            try:
                resp = transport.post(
                    socket_path, ENDPOINT,
                    {
                        "process_id": process_id,
                        "tenant": tenant,
                        "triggered_by": declencheur,
                        "user_notes": instructions,
                    },
                    timeout,
                )
                status = resp.get("status", "?")
                msg = resp.get("message", "")
            except Exception as exc:
                status, msg = "error", "%s: %s" % (type(exc).__name__, exc)

            with _registry(db_name).cursor() as new_cr:
                new_env = _api.Environment(new_cr, uid, {})
                rec = new_env["bf.process"].browse(process_id).exists()
                if not rec:
                    return
                # ⚠️ Le tracé est vérifié APRÈS la passe, pas seulement
                # documenté. Le skill n'a le droit de toucher qu'à la prose ;
                # s'il a déplacé un nœud, on veut le savoir par un contrôle,
                # pas par un client qui reçoit une carte fausse.
                bouge = rec._genfox_empreinte_trace() != empreinte
                if bouge:
                    status, msg = "error", _(
                        "Le tracé a changé pendant la passe : la carte a été"
                        " modifiée alors que seule la prose devait l'être."
                        " À vérifier avant de livrer quoi que ce soit.")
                if status == "ok" and not bouge:
                    if rec.genfox_state == "queued":
                        rec.set_genfox_state("done", msg)
                else:
                    rec.set_genfox_state("error", msg or status)
                corps = (
                    "<p><b>Raffinage Gen</b> — statut : <code>%s</code></p>"
                    % escape(status))
                if msg:
                    corps += "<p>%s</p>" % escape(msg)
                if bouge:
                    corps += Markup(
                        "<p style=\"color:#B54708;\"><b>⚠️ Le tracé ne"
                        " correspond plus à son empreinte d'avant la passe.</b>"
                        " Comparez avec la version précédente avant de"
                        " régénérer un document.</p>")
                rec.message_post(body=Markup(corps), message_type="comment")

        threading.Thread(target=_run, daemon=True).start()

        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "type": "info",
                "title": _("Raffinage lancé"),
                "message": _("Gen relit la carte et proposera sa prose."
                             " Le résultat arrivera au chatter."),
                "sticky": False,
            },
        }
