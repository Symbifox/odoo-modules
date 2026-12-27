"""Balados internes.

Un balado a une audience (toute la société, des groupes, des personnes), un
responsable, et des épisodes : chacun est un fichier son téléversé sur
l'épisode. Un épisode s'écoute par sa référence `{"source": "episode", "id"}`,
résolue sous les droits de qui écoute (les règles du balado), comme toute piste.

🔴 Loi 25. La position d'écoute est une donnée personnelle : elle est gardée au
serveur pour reprendre sur un autre poste, mais une règle GLOBALE la réserve à
la personne (l'administration ne la lit pas non plus par l'interface), et la
personne l'efface quand elle veut. Un responsable ne voit qui a TERMINÉ un
épisode que si le balado le déclare (`suivi_ecoute`) ET que la personne y a
consenti ; retirer son consentement le retire de la vue aussitôt. Rien par défaut.
"""
import mimetypes

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, ValidationError
from odoo.tools import html_escape

from .media_reference import TYPES_ECOUTABLES, entier_positif

# Une position plus courte que ceci ne vaut pas la peine d'être reprise ; plus près
# de la fin que cela, l'épisode est terminé.
REPRISE_MIN_S = 5
FIN_A_MOINS_DE_S = 15


class MediaPodcast(models.Model):
    _name = "bf.media.podcast"
    _description = "Internal podcast"
    _order = "name, id"

    name = fields.Char(required=True)
    description = fields.Text()
    active = fields.Boolean(default=True)
    owner_id = fields.Many2one(
        "res.users", "Host", required=True, default=lambda self: self.env.user, ondelete="cascade",
        index=True, readonly=True)
    company_id = fields.Many2one("res.company", required=True, default=lambda self: self.env.company,
                                 readonly=True)
    partage_societe = fields.Boolean("Everyone in the company", default=True)
    user_ids = fields.Many2many(
        "res.users", "bf_media_podcast_user_rel", "podcast_id", "user_id", "Listeners",
        domain=[("share", "=", False)])
    group_ids = fields.Many2many(
        "res.groups", "bf_media_podcast_group_rel", "podcast_id", "group_id", "Listener groups")
    suivi_ecoute = fields.Boolean(
        "Follow who finished each episode",
        help="The host sees who finished each episode, ONLY for the people who consent to it on "
             "the podcast. Nobody is followed by default, and consent can be withdrawn at any time.")
    episode_ids = fields.One2many("bf.media.podcast.episode", "podcast_id", "Episodes")
    nb_episodes = fields.Integer("Episodes", compute="_compute_nb_episodes")
    est_proprietaire = fields.Boolean("I host it", compute="_compute_est_proprietaire")
    mon_consentement = fields.Boolean("I let the host see which episodes I finished",
                                      compute="_compute_mon_consentement")
    suivi_html = fields.Html("Who finished (with consent)", compute="_compute_suivi_html", sanitize=False)

    @api.depends("episode_ids")
    def _compute_nb_episodes(self):
        for balado in self:
            balado.nb_episodes = len(balado.episode_ids)

    @api.depends_context("uid")
    @api.depends("owner_id")
    def _compute_est_proprietaire(self):
        for balado in self:
            balado.est_proprietaire = balado.owner_id == self.env.user

    @api.depends_context("uid")
    def _compute_mon_consentement(self):
        Consentement = self.env["bf.media.podcast.consentement"]
        miens = Consentement.search([("podcast_id", "in", self.ids), ("user_id", "=", self.env.uid)])
        for balado in self:
            balado.mon_consentement = balado in miens.podcast_id

    # Des boutons, pas un champ inverse : écrire le balado est réservé à son responsable,
    # et l'accord ne touche que l'enregistrement de consentement de la personne.
    def action_consentir(self):
        self.ensure_one()
        self.check_access("read")
        Consentement = self.env["bf.media.podcast.consentement"]
        if not Consentement.search([("podcast_id", "=", self.id), ("user_id", "=", self.env.uid)]):
            Consentement.create({"podcast_id": self.id})
        return True

    def action_retirer_consentement(self):
        self.ensure_one()
        self.env["bf.media.podcast.consentement"].search(
            [("podcast_id", "=", self.id), ("user_id", "=", self.env.uid)]).unlink()
        return True

    @api.depends_context("uid")
    @api.depends("suivi_ecoute", "episode_ids")
    def _compute_suivi_html(self):
        for balado in self:
            if not (balado.suivi_ecoute and balado._peut_animer()):
                balado.suivi_html = False
                continue
            consentants = self.env["bf.media.podcast.consentement"].sudo().search(
                [("podcast_id", "=", balado.id)]).user_id
            lignes = []
            for episode in balado.episode_ids:
                finis = self.env["bf.media.position"].sudo().search([
                    ("episode_id", "=", episode.id), ("fini", "=", True), ("user_id", "in", consentants.ids)])
                noms = ", ".join(html_escape(n) for n in sorted(finis.user_id.mapped("name"))) or "—"
                lignes.append(f"<li><b>{html_escape(episode.name)}</b> : {noms}</li>")
            balado.suivi_html = "<ul>%s</ul>" % "".join(lignes) if lignes else False

    @api.constrains("suivi_ecoute")
    def _verifier_consentements(self):
        # Ne plus suivre efface les consentements : les reprendre exigera un nouvel accord.
        for balado in self.filtered(lambda b: not b.suivi_ecoute):
            self.env["bf.media.podcast.consentement"].sudo().search([("podcast_id", "=", balado.id)]).unlink()

    def _peut_animer(self):
        return self.owner_id == self.env.user or self.env.user.has_group("base.group_system")

    def action_ecouter_suite(self):
        """Les épisodes pas encore terminés, du plus ancien au plus récent."""
        self.ensure_one()
        self.check_access("read")
        finis = self.env["bf.media.position"].search(
            [("episode_id.podcast_id", "=", self.id), ("fini", "=", True)]).episode_id
        a_ecouter = (self.episode_ids - finis).sorted(lambda e: (e.date_publication, e.id))
        return a_ecouter._action_ecouter()

    def action_effacer_ma_progression(self):
        self.ensure_one()
        self.check_access("read")
        self.env["bf.media.position"].search([("episode_id.podcast_id", "=", self.id)]).unlink()
        return {"type": "ir.actions.client", "tag": "soft_reload"}


class MediaPodcastEpisode(models.Model):
    _name = "bf.media.podcast.episode"
    _description = "Podcast episode"
    _order = "date_publication desc, id desc"

    podcast_id = fields.Many2one("bf.media.podcast", required=True, ondelete="cascade", index=True)
    company_id = fields.Many2one(related="podcast_id.company_id", store=True)
    name = fields.Char(required=True)
    description = fields.Text()
    date_publication = fields.Datetime("Published on", default=fields.Datetime.now, required=True)
    fichier = fields.Binary("Audio file", attachment=True, required=True)
    fichier_nom = fields.Char("File name")
    ma_progression = fields.Char("My progress", compute="_compute_ma_progression")

    @api.depends_context("uid")
    def _compute_ma_progression(self):
        positions = self.env["bf.media.position"].search([("episode_id", "in", self.ids)])
        par_episode = {p.episode_id.id: p for p in positions}
        for episode in self:
            p = par_episode.get(episode.id)
            if not p:
                episode.ma_progression = False
            elif p.fini:
                episode.ma_progression = _("Finished")
            else:
                minutes, secondes = divmod(int(p.position), 60)
                episode.ma_progression = _("Stopped at %(m)s:%(s)02d", m=minutes, s=secondes)

    @api.constrains("fichier", "fichier_nom")
    def _verifier_fichier(self):
        for episode in self:
            type_ = mimetypes.guess_type(episode.fichier_nom or "")[0] or ""
            if not type_.startswith(TYPES_ECOUTABLES):
                raise ValidationError(_("An episode is an audio or video file (MP3, OGG, M4A, WAV…)."))

    def _piece(self):
        return self.env["ir.attachment"].sudo().search([
            ("res_model", "=", self._name), ("res_field", "=", "fichier"), ("res_id", "=", self.id)], limit=1)

    def _poser_type_du_fichier(self):
        """Le type de la pièce suit le NOM du fichier : un champ binaire nomme sa pièce
        « fichier », et le navigateur doit recevoir un type son."""
        for episode in self:
            type_ = mimetypes.guess_type(episode.fichier_nom or "")[0]
            piece = episode._piece()
            if piece and type_ and piece.mimetype != type_:
                piece.mimetype = type_

    @api.model_create_multi
    def create(self, vals_list):
        episodes = super().create(vals_list)
        episodes._poser_type_du_fichier()
        return episodes

    def write(self, vals):
        resultat = super().write(vals)
        if "fichier" in vals or "fichier_nom" in vals:
            self._poser_type_du_fichier()
        return resultat

    def _action_ecouter(self):
        return {"type": "ir.actions.client", "tag": "bf_media_player_ecouter_references",
                "params": {"references": [{"source": "episode", "id": e.id} for e in self]}}

    def action_ecouter(self):
        self.check_access("read")
        return self._action_ecouter()


class MediaPosition(models.Model):
    """Où en est UNE personne dans UN épisode. Elle seule la lit (règle globale)."""
    _name = "bf.media.position"
    _description = "Listening position"
    _order = "write_date desc, id desc"

    user_id = fields.Many2one("res.users", required=True, default=lambda self: self.env.user,
                              ondelete="cascade", index=True, readonly=True)
    episode_id = fields.Many2one("bf.media.podcast.episode", required=True, ondelete="cascade", index=True,
                                 readonly=True)
    podcast_id = fields.Many2one(related="episode_id.podcast_id", string="Podcast")
    position = fields.Float("Position (s)", readonly=True)
    duree = fields.Float("Length (s)", readonly=True)
    fini = fields.Boolean("Finished", readonly=True)
    arret = fields.Char("Stopped at", compute="_compute_arret")

    _sql_constraints = [
        ("une_par_personne", "UNIQUE(user_id, episode_id)", "One position per person and episode."),
    ]

    @api.depends("position", "fini")
    def _compute_arret(self):
        for p in self:
            minutes, secondes = divmod(int(p.position), 60)
            p.arret = False if p.fini else f"{minutes}:{secondes:02d}"

    @api.model
    def garder(self, ref, position, duree, fini=False):
        """Garder où la personne en est. Rien pour une piste qui n'est pas un épisode."""
        if not isinstance(ref, dict) or ref.get("source") != "episode" or not entier_positif(ref.get("id")):
            return False
        episode = self.env["bf.media.podcast.episode"].browse(ref["id"]).exists()
        if not episode:
            return False
        episode.check_access("read")
        position = float(position) if isinstance(position, (int, float)) and position >= 0 else 0.0
        duree = float(duree) if isinstance(duree, (int, float)) and duree > 0 else 0.0
        fini = bool(fini) or bool(duree and position >= duree - FIN_A_MOINS_DE_S)
        if not fini and position < REPRISE_MIN_S:
            return False
        valeurs = {"position": 0.0 if fini else position, "duree": duree, "fini": fini}
        existante = self.search([("episode_id", "=", episode.id), ("user_id", "=", self.env.uid)], limit=1)
        if existante:
            # Un épisode terminé le reste : réécouter le début ne l'efface pas.
            if existante.fini and not fini:
                return True
            existante.sudo().write(valeurs)
        else:
            self.sudo().create(dict(valeurs, episode_id=episode.id, user_id=self.env.uid))
        return True

    def unlink(self):
        if not self.env.su and any(p.user_id != self.env.user for p in self):
            raise AccessError(_("A listening position is erased only by the person it belongs to."))
        return super().unlink()


class MediaPodcastConsentement(models.Model):
    """L'accord d'UNE personne pour qu'un responsable voie les épisodes qu'elle a terminés."""
    _name = "bf.media.podcast.consentement"
    _description = "Consent to listening follow-up"

    user_id = fields.Many2one("res.users", required=True, default=lambda self: self.env.user,
                              ondelete="cascade", index=True, readonly=True)
    podcast_id = fields.Many2one("bf.media.podcast", required=True, ondelete="cascade", index=True)

    _sql_constraints = [
        ("un_par_personne", "UNIQUE(user_id, podcast_id)", "One consent per person and podcast."),
    ]

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            # Toujours pour soi, sur un balado qu'on peut lire et qui déclare le suivi.
            vals["user_id"] = self.env.uid
            balado = self.env["bf.media.podcast"].browse(vals.get("podcast_id")).exists()
            if not balado:
                raise ValidationError(_("Unknown podcast."))
            balado.check_access("read")
            if not balado.suivi_ecoute:
                raise ValidationError(_("This podcast does not follow its listeners."))
        return super().create(vals_list)
