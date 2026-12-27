"""Listes d'écoute et radio d'équipe.

Une liste ne garde que des RÉFÉRENCES de pistes (voir `media_reference`), jamais
d'adresse. Chaque personne qui l'écoute la fait résoudre sous SES droits : ce
qu'elle ne peut pas ouvrir est sauté, et son titre ne lui est jamais montré.
C'est pourquoi la référence et le titre gardés au serveur ne se lisent qu'en
sudo (`groups="base.group_system"`) : le reste passe par `titre_pour_moi`.

Une radio est une liste où chaque personne qui y a accès PROPOSE des pistes
(plafond par personne) et vote ; l'ordre suit les votes, puis l'ancienneté. Le
propriétaire anime : « Piste suivante » retire celle du haut, qui sort de la
file (archivée). Pas de synchronisation à la seconde : chacun écoute chez soi.

Les mutations passent par des méthodes qui vérifient les droits, puis écrivent
en sudo : les règles ne donnent l'écriture qu'au propriétaire.
"""
import json

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

from .media_reference import MAX_REFERENCES

MAX_PISTES_PAR_LISTE = 200


def cle(ref):
    """La forme canonique d'une référence, pour reconnaître un doublon."""
    return json.dumps(ref, sort_keys=True, separators=(",", ":"))


class MediaPlaylist(models.Model):
    _name = "bf.media.playlist"
    _description = "Listening list"
    _order = "name, id"

    name = fields.Char(required=True)
    type_liste = fields.Selection(
        [("liste", "List"), ("radio", "Team radio")], string="Type", required=True, default="liste",
        help="A list is kept by its owner. On a team radio, everyone who has access proposes tracks "
             "and votes; the most liked play first.")
    owner_id = fields.Many2one(
        "res.users", "Owner", required=True, default=lambda self: self.env.user, ondelete="cascade",
        index=True, readonly=True)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company,
                                 readonly=True)
    partage_societe = fields.Boolean(
        "Everyone in the company", help="Every employee of the company can open it.")
    user_ids = fields.Many2many(
        "res.users", "bf_media_playlist_user_rel", "playlist_id", "user_id", "Shared with",
        domain=[("share", "=", False)])
    group_ids = fields.Many2many(
        "res.groups", "bf_media_playlist_group_rel", "playlist_id", "group_id", "Shared with groups")
    max_propositions = fields.Integer(
        "Proposals per person", default=5,
        help="On a team radio, how many tracks one person can have waiting at a time.")
    item_ids = fields.One2many("bf.media.playlist.item", "playlist_id", "Tracks")
    nb_pistes = fields.Integer("Tracks", compute="_compute_nb_pistes")
    est_proprietaire = fields.Boolean("I own it", compute="_compute_est_proprietaire")

    _sql_constraints = [
        ("max_propositions_positif", "CHECK(max_propositions > 0)",
         "A person must be able to propose at least one track."),
    ]

    @api.depends("item_ids")
    def _compute_nb_pistes(self):
        for liste in self:
            liste.nb_pistes = len(liste.item_ids)

    @api.depends_context("uid")
    @api.depends("owner_id")
    def _compute_est_proprietaire(self):
        for liste in self:
            liste.est_proprietaire = liste.owner_id == self.env.user

    # ------------------------------------------------------------------ droits

    def _pistes(self):
        """Les pistes actives, dans l'ordre de la base (votes, séquence, ancienneté), en sudo.

        🔴 Pas `item_ids` : le cache du one2many garde l'ordre de sa première lecture,
        et un vote ou un déplacement fait depuis ne le retrie pas.
        """
        return self.env["bf.media.playlist.item"].sudo().search([("playlist_id", "=", self.id)])

    def _peut_animer(self):
        return self.owner_id == self.env.user or self.env.user.has_group("base.group_system")

    def _verifier_animateur(self):
        self.check_access("read")
        if not self._peut_animer():
            raise AccessError(_("Only the owner of “%s” can do this.", self.name))

    # ------------------------------------------------------------------ écouter

    def pistes_pour_moi(self):
        """Les pistes de la liste que la personne peut ouvrir, résolues pour elle, dans l'ordre."""
        self.ensure_one()
        self.check_access("read")
        refs = [item.ref for item in self._pistes()]
        pistes = self.env["bf.media.player.reference"]._resoudre(refs[:MAX_REFERENCES]) if refs else []
        jouables = [p for p in pistes if p]
        return {"pistes": jouables, "sautees": len(refs) - len(jouables)}

    def action_ecouter(self):
        self.ensure_one()
        self.check_access("read")
        return {"type": "ir.actions.client", "tag": "bf_media_player_ecouter_liste",
                "params": {"playlist_id": self.id}}

    def _action_ajouter(self, quoi):
        self.ensure_one()
        self.check_access("read")
        return {"type": "ir.actions.client", "tag": "bf_media_player_ajouter_a_liste",
                "params": {"playlist_id": self.id, "quoi": quoi}}

    def action_ajouter_file(self):
        return self._action_ajouter("file")

    def action_ajouter_courante(self):
        return self._action_ajouter("courante")

    # ------------------------------------------------------------------ ajouter

    def ajouter_references(self, references):
        """Ajouter des pistes, vérifiées pour qui les ajoute. Rend `{ajoutees, refusees}`.

        Liste : le propriétaire seul. Radio : toute personne qui y a accès, dans la
        limite de ses propositions en attente. On n'ajoute qu'une piste qu'on peut
        soi-même écouter ; un doublon n'est pas ajouté deux fois.
        """
        self.ensure_one()
        self.check_access("read")
        if self.type_liste == "liste" and not self._peut_animer():
            raise AccessError(_("Only the owner of “%s” can add tracks to it.", self.name))
        if not isinstance(references, list):
            raise UserError(_("Expected a list of tracks."))
        references = references[:MAX_REFERENCES]
        pistes = self.env["bf.media.player.reference"]._resoudre(references) if references else []
        Item = self.env["bf.media.playlist.item"].sudo()
        presentes = {cle(item.ref) for item in self._pistes()}
        place = MAX_PISTES_PAR_LISTE - len(presentes)
        if self.type_liste == "radio":
            miennes = Item.search_count([("playlist_id", "=", self.id), ("proposer_id", "=", self.env.uid)])
            place = min(place, self.max_propositions - miennes)
        valeurs = []
        for piste in pistes:
            if not piste or cle(piste["ref"]) in presentes or len(valeurs) >= place:
                continue
            presentes.add(cle(piste["ref"]))
            valeurs.append({"playlist_id": self.id, "ref": piste["ref"], "titre": piste["titre"],
                            "proposer_id": self.env.uid})
        Item.create(valeurs)
        return {"ajoutees": len(valeurs), "refusees": len(references) - len(valeurs)}

    @api.model
    def creer_depuis_file(self, references, nom=None):
        """Une liste neuve, à soi, avec les pistes de sa file qu'on peut écouter."""
        nom = nom.strip()[:100] if isinstance(nom, str) and nom.strip() else _(
            "My list of %s", fields.Date.to_string(fields.Date.context_today(self)))
        liste = self.create({"name": nom})
        bilan = liste.ajouter_references(references)
        return dict(bilan, id=liste.id)

    # ------------------------------------------------------------------ radio

    def action_suivante(self):
        """Radio : la piste du haut a joué, elle sort de la file."""
        self.ensure_one()
        self._verifier_animateur()
        if self.type_liste != "radio":
            raise UserError(_("Only a team radio moves to the next track."))
        haut = self._pistes()[:1]
        haut.write({"active": False})
        return True


class MediaPlaylistItem(models.Model):
    _name = "bf.media.playlist.item"
    _description = "Track of a listening list"
    # Une liste suit l'ordre choisi par son propriétaire (personne n'y vote) ;
    # une radio suit les votes, puis l'ancienneté.
    _order = "nb_votes desc, sequence, id"

    playlist_id = fields.Many2one("bf.media.playlist", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="playlist_id.company_id", store=True)
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    # 🔴 Jamais lus par l'usager : un titre peut nommer une piste qu'il ne peut pas ouvrir.
    ref = fields.Json("Reference", groups="base.group_system")
    titre = fields.Char("Saved title", groups="base.group_system")
    titre_pour_moi = fields.Char("Track", compute="_compute_titre_pour_moi")
    jouable = fields.Boolean("Available to me", compute="_compute_titre_pour_moi")
    proposer_id = fields.Many2one("res.users", "Added by", readonly=True, ondelete="set null")
    vote_ids = fields.Many2many("res.users", "bf_media_playlist_vote_rel", "item_id", "user_id",
                                groups="base.group_system")
    nb_votes = fields.Integer("Votes", compute="_compute_nb_votes", store=True)
    a_vote = fields.Boolean("I like it", compute="_compute_a_vote")
    peut_retirer = fields.Boolean("I can remove it", compute="_compute_peut_retirer")

    @api.depends("vote_ids")
    def _compute_nb_votes(self):
        for item in self:
            item.nb_votes = len(item.sudo().vote_ids)

    @api.depends_context("uid")
    @api.depends("vote_ids")
    def _compute_a_vote(self):
        for item in self:
            item.a_vote = self.env.user in item.sudo().vote_ids

    @api.depends_context("uid")
    def _compute_peut_retirer(self):
        for item in self:
            item.peut_retirer = item.playlist_id._peut_animer() or item.proposer_id == self.env.user

    @api.depends_context("uid")
    def _compute_titre_pour_moi(self):
        """Le titre tel que la personne le résout ; pour une piste fermée, une mention, jamais son titre."""
        Ref = self.env["bf.media.player.reference"]
        items = list(self)
        for debut in range(0, len(items), MAX_REFERENCES):
            lot = items[debut:debut + MAX_REFERENCES]
            pistes = Ref._resoudre([item.sudo().ref for item in lot]) if self.env.user._is_internal() \
                else [None] * len(lot)
            for item, piste in zip(lot, pistes):
                item.jouable = bool(piste)
                item.titre_pour_moi = piste["titre"] if piste else _("Not available to you")

    def action_voter(self):
        """Radio : aimer une piste, ou ne plus l'aimer."""
        for item in self:
            item.playlist_id.check_access("read")
            if item.playlist_id.type_liste != "radio":
                raise UserError(_("Votes are only for team radios."))
            if self.env.user in item.sudo().vote_ids:
                item.sudo().vote_ids = [(3, self.env.uid)]
            else:
                item.sudo().vote_ids = [(4, self.env.uid)]
        return True

    def action_retirer(self):
        """Retirer une piste : le propriétaire de la liste, ou qui l'a proposée."""
        for item in self:
            item.playlist_id.check_access("read")
            if not item.peut_retirer:
                raise AccessError(_("Only the owner of the list, or the person who added it, can remove this track."))
        self.sudo().unlink()
        return True
