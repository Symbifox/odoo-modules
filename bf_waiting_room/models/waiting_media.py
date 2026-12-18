"""Ce que l'écran diffuse à côté de la file.

⚠️ Le module encadre un écran, il ne fournit aucun contenu. Le média posé ici
appartient à la salle : ses images, ses vidéos, ses pages. Rien n'est servi
depuis ailleurs, aucun catalogue n'est livré, aucune piste n'est proposée.

Ce n'est pas de la prudence, c'est la ligne de partage tracée par
`bf_music_licensing` : qui sert de la musique d'ambiance devient
*fournisseur de musique d'ambiance* au sens du tarif SOCAN 16 et du tarif
Ré:Sonne 3.A, avec sa propre exposition. Une salle qui diffuse son propre son
reste, elle, sous les tarifs d'établissement — et c'est à elle de les payer.
D'où la case `has_audio` et l'avis qu'elle allume : ce module ne paie pas les
redevances de personne, mais il refuse de laisser croire qu'il n'y en a pas.
"""

import re
from urllib.parse import unquote, urlsplit

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

TYPES_FICHIER = ("image", "video", "audio")

# 🔴 Les noms de paramètre qui portent un secret dans une adresse. L'adresse
# d'un média part TELLE QUELLE dans l'état public de l'écran : le bouton
# « Copier l'adresse du flux » de Jellyfin y met la clé d'API (`api_key=`,
# `ApiKey=`), Plex y met `X-Plex-Token=`, un lien signé S3 ou Azure y met sa
# signature. Collée dans une salle, l'adresse publierait la clé du serveur sur
# une page publique. On compare en minuscules, tirets et soulignés
# confondus : `X-Plex-Token`, `x_plex_token` et `xplextoken` sont un seul nom.
#
# ⚠️ Pas de `key` nu : trop d'adresses publiques l'emploient pour autre chose.
# Un lien de partage Nextcloud (`/s/<jeton>/download`) passe : son jeton est
# dans le CHEMIN, et ce lien est fait pour être public.
def _nom_normalise(nom):
    """`X-Plex-Token`, `x_plex_token`, `?api_key`, `%61pi_key` : un seul nom."""
    return re.sub(r"[^a-z0-9]", "", unquote(nom).lower())


PARAMETRES_SECRETS = frozenset(
    _nom_normalise(nom)
    for nom in (
        "api_key", "apikey", "x-plex-token", "x-emby-token", "x-mediabrowser-token",
        "x-emby-authorization", "token", "access_token", "auth_token", "authorization",
        "auth", "jwt", "access-key", "password", "passwd", "pwd", "secret",
        "client_secret", "sig", "signature", "x-amz-signature", "x-amz-credential",
        "x-amz-security-token", "x-goog-signature",
    )
)
# 🔴 Un fragment n'a pas de syntaxe imposée : `#?api_key=`, `#/video?api_key=`,
# `?a=1;api_key=` et `&amp;api_key=` (copié d'un courriel) portent tous la clé.
# `&amp;` n'a pas besoin d'être décodé : `&` et `;` y sont déjà des séparateurs.
# On découpe donc sur TOUT ce qui peut séparer deux paramètres
# (`parse_qsl` en laissait passer quatre formes).
SEPARATEURS_REQUETE = re.compile(r"[&;?#]")
# `/` ne sépare que dans le fragment (`#/video?api_key=`) : dans la requête, il
# refuserait à tort `?next=/auth/login`.
SEPARATEURS_FRAGMENT = re.compile(r"[&;?#/]")
# `https:///u:p@hôte`, `http:/u:p@hôte`, `http:u:p@hôte` : `urlsplit` n'y voit
# aucune autorité, le navigateur (WHATWG) y lit un usager et un mot de passe.
# On ramène donc les barres qui suivent le schéma à exactement deux.
SCHEMA_ET_BARRES = re.compile(r"^([A-Za-z][A-Za-z0-9+.-]*:)/*")
IDENTIFIANTS_IMBRIQUES = re.compile(r"://[^/?#@]*@")


def adresse_publiable(url):
    """Vrai si cette adresse peut s'afficher sur un écran public.

    Faux si elle porte un identifiant (`https://usager:motdepasse@hôte`) ou un
    paramètre secret, dans la requête OU dans le fragment (`#api_key=` se
    copie aussi bien que `?api_key=`).
    """
    if not url:
        return True
    texte = url.strip()
    # Le navigateur lit `\` comme `/` : `https:\\usager:mdp@hôte` porte des
    # identifiants que `urlsplit` ne voit pas.
    if "\\" in texte:
        return False
    if SCHEMA_ET_BARRES.match(texte) and not texte.lower().startswith(("data:", "blob:")):
        texte = SCHEMA_ET_BARRES.sub(r"\1//", texte, count=1)
    try:
        morceaux = urlsplit(texte)
    except ValueError:
        return False
    if "@" in (morceaux.netloc or ""):
        return False
    for partie, separateurs in ((morceaux.query, SEPARATEURS_REQUETE),
                                (morceaux.fragment, SEPARATEURS_FRAGMENT)):
        for paire in separateurs.split(partie or ""):
            nom, _egal, valeur = paire.partition("=")
            if nom and _nom_normalise(nom) in PARAMETRES_SECRETS:
                return False
            # Une adresse dans la valeur d'un paramètre (`?src=https://u:p@h/x`)
            # porte ses identifiants jusqu'à l'écran.
            if IDENTIFIANTS_IMBRIQUES.search(unquote(valeur)):
                return False
    return True


class BfWaitingMedia(models.Model):
    _name = "bf.waiting.media"
    _description = "Salle d'attente : média affiché"
    _order = "room_id, sequence, id"

    name = fields.Char(string="Titre", required=True, translate=False)
    sequence = fields.Integer(string="Séquence", default=10)
    active = fields.Boolean(string="Actif", default=True)
    room_id = fields.Many2one(
        "bf.waiting.room",
        string="Salle",
        required=True,
        index=True,
        ondelete="cascade",
    )

    media_type = fields.Selection(
        selection=[
            ("image", "Image"),
            ("video", "Vidéo"),
            ("texte", "Texte"),
            ("page", "Page externe"),
            ("audio", "Audio d'ambiance"),
        ],
        string="Type",
        default="image",
        required=True,
    )
    content = fields.Binary(
        string="Fichier",
        attachment=True,
        help="L'image, la vidéo ou la piste, telle que la salle la fournit.",
    )
    filename = fields.Char(string="Nom du fichier")
    url = fields.Char(
        string="Adresse",
        help="Pour une page externe, ou un fichier déjà hébergé par la salle (un lien "
             "de partage Nextcloud, par exemple). Elle s'affiche sur un écran public : "
             "une adresse qui porte une clé ou un jeton est refusée.",
    )
    text = fields.Text(
        string="Texte",
        translate=False,
        help="Quelques lignes affichées en grand. Un horaire, une consigne, un mot d'accueil.",
    )

    a_un_fichier = fields.Boolean(
        string="Porte un fichier", compute="_compute_a_un_fichier", store=True,
        help="Vrai quand le média porte un fichier téléversé plutôt qu'une adresse.",
    )
    adresse_refusee = fields.Boolean(
        string="Adresse refusée à l'écran", compute="_compute_adresse_refusee",
        help="L'adresse porte une clé ou un jeton : l'écran ne la reçoit pas, et ce "
             "média ne tourne pas. Posée avant la garde, elle n'avait jamais été refusée.",
    )
    duration_seconds = fields.Integer(
        string="Durée à l'écran (s)",
        default=10,
        help="Combien de temps ce média reste avant de céder la place au suivant. "
             "Une vidéo joue jusqu'au bout si elle dure plus longtemps.",
    )
    has_audio = fields.Boolean(
        string="Porte du son",
        help="À cocher dès que le média comporte du son. Le son diffusé dans un "
             "établissement au Canada engage des redevances SOCAN et Ré:Sonne, "
             "que ce module ne suit pas : c'est le rôle du module Licences musicales.",
    )
    date_start = fields.Datetime(string="Diffusé à partir de")
    date_stop = fields.Datetime(string="Diffusé jusqu'à")

    _sql_constraints = [
        (
            "duree_positive",
            "check(duration_seconds > 0)",
            "Un média reste à l'écran au moins une seconde.",
        ),
    ]

    @api.model_create_multi
    def create(self, vals_list):
        medias = super().create(vals_list)
        medias._forcer_son_des_pistes()
        return medias

    def write(self, vals):
        resultat = super().write(vals)
        if "media_type" in vals or "has_audio" in vals:
            self._forcer_son_des_pistes()
        return resultat

    def _forcer_son_des_pistes(self):
        """Une piste d'ambiance porte du son, quoi qu'on ait écrit.

        Lu sur le type FINAL de l'enregistrement, pas sur les valeurs reçues :
        `default_media_type` en contexte, `has_audio: 0` ou `None` par RPC
        passaient autour d'un test sur `vals`. C'est cette
        case qui allume l'avis des redevances.
        """
        pistes = self.filtered(lambda m: m.media_type == "audio" and not m.has_audio)
        if pistes:
            super(BfWaitingMedia, pistes).write({"has_audio": True})

    @api.depends("url")
    def _compute_adresse_refusee(self):
        for media in self:
            media.adresse_refusee = bool(media.url) and not adresse_publiable(media.url)

    @api.depends("content")
    def _compute_a_un_fichier(self):
        """🔴 Savoir SI un fichier existe sans le LIRE.

        L'état public interrogeait `m.content` à chaque sondage : sur un champ
        binaire adossé à une pièce jointe, cela va chercher le fichier au
        dépôt et le réencode en base64 — pour chaque média, toutes les cinq
        secondes, par écran. Trois vidéos de vingt mégaoctets faisaient soixante
        mégaoctets lus toutes les cinq secondes, sur une route publique.
        """
        for media in self.with_context(bin_size=True):
            media.a_un_fichier = bool(media.content)

    def _contenu_present(self):
        """Ce média a-t-il de quoi jouer ? Un module compagnon peut l'étendre."""
        self.ensure_one()
        return bool(self.content or self.url)

    def _jeu_public(self):
        """Le jeu que ce média fait jouer à l'écran, ou None.

        La salle ne connaît aucune source de questions : un module compagnon
        (`bf_waiting_room_survey`, qui les tire d'un sondage) surcharge ce
        crochet et rend :

            {"cle": str,   # facultative : le curseur de l'écran, propre à ce jeu
             "manches": [{"genre": "quiz" | "vrai_faux" | "devinette",
                          "question": str, "choix": [str], "bonne": [int],
                          "indices": [str], "explication": str}, ...],
             "par_passage": int, "question_s": int, "reponse_s": int}

        L'écran joue `par_passage` manches chaque fois que le média revient,
        et reprend la suite au passage suivant. Rien n'y désigne une personne :
        par défaut, personne ne répond, la salle regarde.

        ⚠️ La bonne réponse part avec la question. Sur un écran où personne ne
        répond, elle ne fuit vers personne ; quand le billet répond (voir le
        pont des sondages), elle ne part au téléphone qu'après la clôture.
        """
        self.ensure_one()
        return None

    def _src_public(self, token):
        """L'adresse que l'écran reçoit pour ce média, ou "" s'il ne doit rien recevoir.

        🔴 Une adresse non publiable n'est pas servie, même posée avant la garde
        (ou par une écriture qui la contourne) : la garde vaut au point où
        l'adresse SORT, pas seulement là où elle entre.
        """
        self.ensure_one()
        if self.a_un_fichier:
            return f"/attente/{token}/media/{self.id}"
        if self.url and adresse_publiable(self.url):
            return self.url
        return ""

    @api.constrains("url")
    def _check_adresse_publiable(self):
        for media in self:
            if media.url and not adresse_publiable(media.url):
                raise ValidationError(_(
                    "L'adresse de « %s » porte une clé, un jeton ou un mot de passe. "
                    "Elle s'afficherait telle quelle sur l'écran public de la salle. "
                    "Téléversez le fichier ou employez un lien de partage public.",
                    media.name,
                ))

    @api.constrains("media_type", "content", "url", "text")
    def _check_contenu(self):
        for media in self:
            if media.media_type in TYPES_FICHIER and not media._contenu_present():
                raise ValidationError(
                    _("Un média de type %(type)s demande un fichier ou une adresse.",
                      type=media.media_type)
                )
            if media.media_type == "page" and not media.url:
                raise ValidationError(_("Une page externe demande une adresse."))
            if media.media_type == "texte" and not (media.text or "").strip():
                raise ValidationError(_("Un média de type texte demande du texte."))

    @api.constrains("date_start", "date_stop")
    def _check_fenetre(self):
        for media in self:
            if media.date_start and media.date_stop and media.date_stop <= media.date_start:
                raise ValidationError(
                    _("La fin de diffusion précède son début.")
                )

    def _diffusable(self, maintenant=None):
        """Ce média a-t-il sa place à l'écran en ce moment ?

        Une fenêtre vide veut dire « toujours ». Une fenêtre à moitié posée
        veut dire ce qu'elle dit : depuis cette date, ou jusqu'à cette date.
        """
        self.ensure_one()
        maintenant = maintenant or fields.Datetime.now()
        if not self.active:
            return False
        if self.date_start and maintenant < self.date_start:
            return False
        if self.date_stop and maintenant > self.date_stop:
            return False
        return True
