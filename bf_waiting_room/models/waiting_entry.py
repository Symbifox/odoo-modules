"""Une présence dans la file.

Volontairement pauvre : une étiquette, une salle, des horodatages. Pas de
dossier, pas de motif, pas de diagnostic, pas de lien vers une personne. Un
module qui alimente la file depuis ailleurs pose sa référence dans
`external_model` et `external_ref` et garde le sens chez lui — l'écran, lui,
n'a jamais à savoir ce qu'il affiche.

Les horodatages ne sont pas décoratifs : ce sont eux, et non le suivi du
chatter, qui portent la mesure. Un état qui change sans écrire sa date ne
laisse rien sur quoi calculer.
"""

import secrets

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

ETATS_OUVERTS = ("waiting", "called", "serving")
ETATS_CLOS = ("done", "no_show", "left")
# Ce que seuls les gestes du comptoir et le module écrivent (voir `write`).
# Les heures et la mesure ne se posent pas non plus à la création : le jeton
# et l'origine, si (l'entrée d'un pont).
CHAMPS_MESURE = frozenset({"called_at", "started_at", "ended_at", "recall_count", "stat_folded"})
CHAMPS_SYSTEME = CHAMPS_MESURE | {"access_token", "external_model", "external_ref"}


class BfWaitingEntry(models.Model):
    _name = "bf.waiting.entry"
    _description = "Salle d'attente : présence"
    # L'urgence passe devant, puis l'ordre d'arrivée. C'est l'ordre de la file
    # ET l'ordre d'affichage : deux listes différentes se contrediraient.
    _order = "priority desc, arrived_at, id"
    # Le comptoir lit une présence par son étiquette (« A-29 ») : sans ce nom, la
    # colonne « Présence en cours » d'un poste affichait « bf.waiting.entry,25 ».
    _rec_name = "label"

    room_id = fields.Many2one(
        "bf.waiting.room",
        string="Salle",
        required=True,
        index=True,
        ondelete="cascade",
    )
    station_id = fields.Many2one(
        "bf.waiting.station",
        string="Poste",
        index=True,
        ondelete="set null",
        domain="[('room_id', '=', room_id)]",
    )
    service_id = fields.Many2one(
        "bf.waiting.service",
        string="Motif",
        index=True,
        ondelete="restrict",
        domain="[('room_id', '=', room_id)]",
        help="Ce que la personne vient faire. C'est lui qui donne la bonne "
             "durée : sans motif, la salle ne connaît qu'une moyenne pour tout.",
    )
    label = fields.Char(
        string="Étiquette",
        required=True,
        translate=False,
        help="Ce que l'écran affiche. En mode billet, la salle l'attribue et "
             "personne ne peut la changer : c'est ce qui permet de dire qu'un "
             "billet ne désigne personne.",
    )
    label_libre = fields.Boolean(
        string="Étiquette saisissable", compute="_compute_label_libre", store=False,
        help="Vrai seulement dans une salle en étiquette libre. Sert à verrouiller "
             "le champ à l'écran ailleurs.",
    )
    state = fields.Selection(
        selection=[
            ("waiting", "En attente"),
            ("called", "Appelée"),
            ("serving", "En service"),
            ("done", "Terminée"),
            ("no_show", "Absente"),
            ("left", "Partie"),
        ],
        string="État",
        default="waiting",
        required=True,
        index=True,
    )
    priority = fields.Selection(
        selection=[("0", "Ordinaire"), ("1", "Prioritaire")],
        string="Priorité",
        default="0",
        required=True,
    )

    arrived_at = fields.Datetime(
        string="Arrivée", required=True, default=fields.Datetime.now, index=True,
    )
    called_at = fields.Datetime(string="Appel", readonly=True, copy=False)
    started_at = fields.Datetime(string="Début du service", readonly=True, copy=False)
    ended_at = fields.Datetime(string="Fin", readonly=True, copy=False)

    waited_minutes = fields.Float(
        string="Attente (min)", compute="_compute_durees", store=True,
    )
    service_minutes = fields.Float(
        string="Service (min)", compute="_compute_durees", store=True,
    )
    position = fields.Integer(
        string="Rang dans la file", compute="_compute_position", store=False,
    )
    estimate_minutes = fields.Integer(
        string="Attente estimée (min)", compute="_compute_estimation", store=False,
    )

    source = fields.Selection(
        selection=[
            ("comptoir", "Comptoir"),
            ("libre", "Inscription libre"),
            ("pont", "Module tiers"),
        ],
        string="Origine",
        default="comptoir",
        required=True,
    )
    external_model = fields.Char(string="Modèle d'origine", readonly=True, copy=False)
    external_ref = fields.Char(string="Référence d'origine", readonly=True, copy=False, index=True)

    access_token = fields.Char(
        string="Jeton du billet", readonly=True, copy=False, index=True,
        help="Ouvre la page où la personne suit son rang depuis son téléphone.",
    )
    recall_count = fields.Integer(
        string="Remises en file", default=0, readonly=True, copy=False,
        help="Combien de fois cette présence a été rappelée après une absence.",
    )

    # Une présence ne se replie qu'une fois dans les mesures. Sans ce drapeau,
    # un bouton cliqué deux fois compterait deux passages.
    stat_folded = fields.Boolean(string="Mesure versée", default=False, readonly=True, copy=False)

    company_id = fields.Many2one(
        related="room_id.company_id", store=True, index=True, string="Société",
    )

    def write(self, vals):
        """⚠️ On ne renomme pas un billet, et on ne réécrit pas une mesure.

        Le verrou de vue empêche la préposée de taper un nom ; il n'empêche ni
        un appel RPC, ni une importation, ni un module tiers. La garde est donc
        ici, et c'est elle qui permet à la page à jeton de servir l'étiquette
        appelée sans servir le nom de quelqu'un.
        """
        # ⚠️ La salle VISÉE, pas celle d'avant : `write({"room_id": <salle à
        # billets>, "label": "..."})` en un seul appel contournait la garde.
        # 🔴 Pas de clé de contexte pour lever cette garde : le contexte d'un
        # appel RPC est fourni par le CLIENT. Un `write` avec la bonne clé
        # serait passé, et c'est exactement l'acteur que la garde vise. Le
        # module rebaptise en appelant `super()` directement.
        # 🔴 Les heures d'appel, de début et de fin, le compte des rappels, la
        # mesure versée, le jeton et l'origine ne s'écrivent que par les gestes
        # du comptoir (`_ecrire_geste`) ou par le module en sudo. L'ACL donne
        # l'écriture au comptoir : sans cette garde, un appel RPC antidatait
        # `started_at` avant « Terminer », ou remettait `stat_folded` à faux,
        # et faussait l'attente affichée à l'écran public.
        if not self.env.su and CHAMPS_SYSTEME.intersection(vals):
            raise AccessError(_("Ces champs s'écrivent par les boutons du comptoir, pas à la main."))
        if "label" in vals:
            cible = self.env["bf.waiting.room"].browse(vals["room_id"]) if vals.get("room_id") else None
            en_billet = self.filtered(
                lambda e: (cible or e.room_id).label_mode == "ticket"
            )
            if en_billet:
                raise UserError(
                    _("Cette salle attribue ses billets : l'étiquette ne se change pas.")
                )
        resultat = super().write(vals)
        # Une présence qui ENTRE dans une salle à billets reçoit un billet :
        # sinon une étiquette libre — donc peut-être un nom — se mettrait à
        # voyager vers les pages à jeton de cette salle-là.
        if vals.get("room_id"):
            for entree in self:
                if entree.room_id.label_mode == "ticket":
                    super(BfWaitingEntry, entree).write(
                        {"label": entree.room_id._prochain_billet()}
                    )
        return resultat

    def _ecrire_geste(self, vals):
        """Écrire un geste du comptoir : les droits de l'usager d'abord (ACL et
        règles de société), puis l'écriture en sudo, qui passe la garde des
        champs système. Atteignable par le code du module, pas par RPC."""
        self.check_access("write")
        return self.sudo().write(vals)

    def _rebaptiser(self, etiquette):
        """Poser un billet en contournant la garde, par le MODÈLE et pas par le contexte.

        C'est le seul chemin autorisé à changer une étiquette dans une salle à
        billets : il n'est atteignable que depuis le code du module, jamais
        depuis un appel RPC.
        """
        self.ensure_one()
        return super(BfWaitingEntry, self.sudo()).write({"label": etiquette})

    @api.constrains("station_id", "state")
    def _check_poste_unique(self):
        for entree in self:
            if entree.state not in ("called", "serving") or not entree.station_id:
                continue
            autre = self.search(
                [
                    ("id", "!=", entree.id),
                    ("station_id", "=", entree.station_id.id),
                    ("state", "in", ("called", "serving")),
                ],
                limit=1,
            )
            if autre:
                raise ValidationError(
                    _("Le poste %(poste)s sert déjà %(etiquette)s.",
                      poste=entree.station_id.name, etiquette=autre.label)
                )

    @api.constrains("service_id", "room_id")
    def _check_motif_de_la_salle(self):
        for entree in self:
            if entree.service_id and entree.service_id.room_id != entree.room_id:
                raise ValidationError(
                    _("Le motif choisi appartient à une autre salle.")
                )

    @api.constrains("station_id", "room_id")
    def _check_poste_de_la_salle(self):
        for entree in self:
            if entree.station_id and entree.station_id.room_id != entree.room_id:
                raise ValidationError(
                    _("Le poste choisi appartient à une autre salle.")
                )

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            # 🔴 Sinon `create({"started_at": <il y a 3 h>})` puis « Terminer »
            # contournait la garde de `write` et faussait l'attente affichée.
            if not self.env.su and CHAMPS_MESURE.intersection(vals):
                raise AccessError(_("Ces champs s'écrivent par les boutons du comptoir, pas à la main."))
            vals.setdefault("access_token", secrets.token_urlsafe(18))
            salle = self.env["bf.waiting.room"].browse(vals.get("room_id"))
            if not salle.exists():
                continue
            # 🔴 En mode billet, l'étiquette n'est PAS négociable : la salle
            # l'attribue, quoi qu'on demande. C'est la seule chose qui rende
            # vraie la phrase « un billet ne désigne personne » — un verrou de
            # vue n'arrête ni un appel RPC, ni une importation.
            if salle.label_mode == "ticket":
                vals["label"] = salle._prochain_billet()
                continue
            if vals.get("label"):
                continue
            # Une étiquette manquante donne toujours un billet, quelle que soit
            # l'origine : un pont tiers ou un champ laissé vide tombait sinon
            # sur l'erreur brute d'un champ obligatoire.
            vals["label"] = salle._prochain_billet()
        return super().create(vals_list)

    @api.depends("room_id.label_mode")
    def _compute_label_libre(self):
        for entree in self:
            entree.label_libre = entree.room_id.label_mode == "libre"

    @api.depends("arrived_at", "called_at", "started_at", "ended_at")
    def _compute_durees(self):
        for entree in self:
            entree.waited_minutes = _minutes(entree.arrived_at, entree.called_at)
            entree.service_minutes = _minutes(entree.started_at, entree.ended_at)

    @api.depends("room_id.entry_ids.state", "room_id.entry_ids.arrived_at",
                 "room_id.entry_ids.priority", "state")
    def _compute_position(self):
        for entree in self:
            if entree.state != "waiting":
                entree.position = 0
                continue
            entree.position = len(entree._devant()) + 1

    @api.depends("room_id.entry_ids.state", "state")
    def _compute_estimation(self):
        for entree in self:
            if entree.state != "waiting":
                entree.estimate_minutes = 0
                continue
            devant = entree._devant()
            recordset = self.browse([e.id for e in devant])
            resultat = entree.room_id._estimation(entrees_devant=recordset)
            entree.estimate_minutes = resultat["minutes"] or 0

    def _devant(self):
        """Les présences qui passent avant celle-ci, au sens de l'ordre de la file."""
        self.ensure_one()
        file = self.room_id.entry_ids.filtered(lambda e: e.state == "waiting").sorted(
            key=lambda e: (
                -int(e.priority or "0"),
                e.arrived_at or fields.Datetime.now(),
                e.id,
            )
        )
        devant = []
        for autre in file:
            if autre.id == self.id:
                break
            devant.append(autre)
        return devant

    # --- Les gestes du comptoir ------------------------------------------------

    def action_appeler(self):
        """Appeler la présence, et écrire l'heure de l'appel.

        C'est cette date-là qui fait l'attente mesurée. Changer l'état sans
        l'écrire donnerait une salle qui a l'air de fonctionner et qui ne
        mesure rien.
        """
        for entree in self:
            if entree.state not in ("waiting", "called"):
                raise UserError(
                    _("Seule une présence en attente peut être appelée.")
                )
            entree._ecrire_geste({
                "state": "called",
                "called_at": entree.called_at or fields.Datetime.now(),
            })
        return True

    def action_commencer(self):
        for entree in self:
            if entree.state not in ("waiting", "called"):
                raise UserError(_("Cette présence n'est plus en attente."))
            maintenant = fields.Datetime.now()
            entree._ecrire_geste({
                "state": "serving",
                "called_at": entree.called_at or maintenant,
                "started_at": entree.started_at or maintenant,
            })
        return True

    def action_terminer(self):
        for entree in self:
            if entree.state in ETATS_CLOS:
                raise UserError(_("Cette présence est déjà close."))
            maintenant = fields.Datetime.now()
            entree._ecrire_geste({
                "state": "done",
                "called_at": entree.called_at or maintenant,
                "started_at": entree.started_at or maintenant,
                "ended_at": maintenant,
            })
            entree._replier_mesure()
        return True

    def action_absente(self):
        return self._clore("no_show")

    def action_partie(self):
        return self._clore("left")

    def action_remettre_en_file(self):
        """Rappeler quelqu'un qu'on avait donné pour absent.

        Une salle rappelle souvent une fois avant d'abandonner. La présence
        reprend sa place à son heure d'ARRIVÉE, pas à l'heure du rappel : elle
        a vraiment attendu tout ce temps, et la mesure doit le dire.

        ⚠️ La mesure déjà repliée est DÉPLIÉE. Sans ça, la personne serait
        comptée une fois comme partie, puis une seconde fois comme servie, et
        le taux d'abandon de la salle grossirait à chaque rappel.
        """
        for entree in self:
            if entree.state not in ("called", "no_show", "left"):
                raise UserError(
                    _("Seule une présence appelée, absente ou partie se remet en file.")
                )
            entree._deplier_mesure()
            # 🔴 La salle a pu basculer en mode billet pendant que cette
            # présence était close : sans ce rebaptême, un nom saisi du temps
            # de l'étiquette libre revient dans la file, et repart vers toutes
            # les pages à jeton de la salle — que ce mode-là autorise à servir
            # l'étiquette appelée.
            if entree.room_id.label_mode == "ticket" and entree.label:
                entree._rebaptiser(entree.room_id._prochain_billet())
            entree._ecrire_geste({
                "state": "waiting",
                "called_at": False,
                "started_at": False,
                "ended_at": False,
                "station_id": False,
                "recall_count": entree.recall_count + 1,
            })
        return True

    def _clore(self, etat):
        for entree in self:
            if entree.state in ETATS_CLOS:
                raise UserError(_("Cette présence est déjà close."))
            entree._ecrire_geste({"state": etat, "ended_at": fields.Datetime.now()})
            entree._replier_mesure()
        return True

    def _deplier_mesure(self):
        """Retirer des mesures une présence qui revient dans la file."""
        self.ensure_one()
        if not self.stat_folded:
            return False
        self.env["bf.waiting.stat"].sudo()._deplier(self)
        self.sudo().stat_folded = False
        return True

    def _replier_mesure(self):
        """Verser la mesure, une seule fois, en sudo.

        La mesure est un artéfact du système, pas une donnée que le comptoir
        tient : il la produit en travaillant, il n'a pas à pouvoir la réécrire.
        D'où le sudo ici, et la garde des champs système dans `write`.
        """
        self.ensure_one()
        if self.stat_folded:
            return False
        self.env["bf.waiting.stat"].sudo()._replier(self)
        self.sudo().stat_folded = True
        return True


def _minutes(debut, fin):
    if not debut or not fin:
        return 0.0
    return max(0.0, (fin - debut).total_seconds() / 60.0)
