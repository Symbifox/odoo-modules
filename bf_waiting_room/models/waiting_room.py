"""La salle : ce que l'écran montre, et d'où vient le chiffre qu'il annonce.

Trois règles de conception tiennent tout le module.

1. **L'écran est une surface publique.** Il ne porte que ce que la salle a
   décidé de rendre public, et par défaut ce sont des billets, pas des noms.
2. **Une estimation qu'on ne sait pas faire ne s'affiche pas.** Zéro minute est
   une réponse ; « je ne sais pas » en est une autre ; les confondre serait
   mentir avec deux décimales.
3. **Aucun média ne transite par ici.** Le module encadre un écran, il ne sert
   pas de musique. Voir le manifeste pour pourquoi ce n'est pas un détail.
"""

import math
import secrets
from datetime import timedelta

import pytz

from odoo import _, api, fields, models
from odoo.addons.base.models.res_partner import _tz_get
from odoo.exceptions import AccessError, ValidationError

# Sous ce nombre de personnes servies, une moyenne mesurée n'est pas une
# moyenne : c'est une anecdote. On préfère alors la durée déclarée, et on le
# dit à l'écran plutôt que de faire passer l'anecdote pour une mesure.
ECHANTILLON_MIN = 5

# La fenêtre sur laquelle on regarde en arrière. Trente jours, parce qu'une
# clinique change ses horaires à la saison et qu'un an de mesures ferait
# répondre le mois de mars à une question posée en septembre.
FENETRE_JOURS = 30

# L'estimation s'arrondit vers le haut, par tranche. Annoncer « 23 minutes »
# promet une précision que le calcul n'a pas.
TRANCHE_MINUTES = 5

# De la plus précise à la plus grossière. Sert à rendre la MOINS précise des
# sources employées dans une même estimation, jamais la plus flatteuse.
PRECISION = {
    "mesuree_motif": 4,
    "declaree_motif": 3,
    "mesuree_salle": 2,
    "declaree_salle": 1,
    "aucune": 0,
}


class BfWaitingRoom(models.Model):
    _name = "bf.waiting.room"
    _description = "Salle d'attente"
    # 🔴 `mail.thread` NE SUFFIT PAS. Une activité posée sur un modèle qui n'a
    # pas `mail.activity.mixin` fait tomber TOUT le tableau des activités de
    # l'addon OCA `mail_activity_board` (`is_mail_activity` est faux, et le
    # champ Reference lève à la lecture). Le mixin n'ajoute aucune colonne.
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "sequence, name"

    name = fields.Char(string="Nom", required=True, translate=False)
    sequence = fields.Integer(string="Séquence", default=10)
    active = fields.Boolean(string="Active", default=True)
    company_id = fields.Many2one(
        "res.company",
        string="Société",
        required=True,
        default=lambda self: self.env.company,
        index=True,
    )
    lang = fields.Selection(
        selection="_selection_langue",
        string="Langue de l'écran",
        default=lambda self: self._langue_par_defaut(),
        help="La langue dans laquelle l'écran s'adresse aux personnes qui attendent. "
             "Elle ne suit pas la langue de qui configure la salle.",
    )

    tz = fields.Selection(
        _tz_get,
        string="Fuseau de la salle",
        required=True,
        default=lambda self: self._fuseau_par_defaut(),
        help="L'heure de l'écran et l'heure à laquelle chaque passage est mesuré. "
             "C'est le fuseau du LIEU, pas celui de qui tient le comptoir.",
    )
    tz_warning = fields.Boolean(
        string="Fuseau non déclaré", compute="_compute_tz_warning", store=False,
    )

    station_ids = fields.One2many(
        "bf.waiting.station", "room_id", string="Postes de service",
    )
    service_ids = fields.One2many(
        "bf.waiting.service", "room_id", string="Motifs de visite",
    )
    hours_ids = fields.One2many(
        "bf.waiting.hours", "room_id", string="Heures d'ouverture",
    )
    entry_ids = fields.One2many("bf.waiting.entry", "room_id", string="Présences")
    media_ids = fields.One2many("bf.waiting.media", "room_id", string="Médias")

    # --- Ce que l'écran montre -------------------------------------------------

    label_mode = fields.Selection(
        selection=[
            ("ticket", "Un billet attribué par la salle"),
            ("libre", "Une étiquette saisie au comptoir"),
        ],
        string="Étiquette publique",
        default="ticket",
        required=True,
        tracking=True,
        help="Le billet est attribué par la salle et ne désigne personne. "
             "L'étiquette libre laisse le comptoir écrire ce qu'il veut, "
             "y compris un nom : c'est alors la salle qui répond de ce que "
             "son écran affiche.",
    )
    ticket_prefix = fields.Char(
        string="Préfixe des billets",
        default="A",
        help="La lettre qui ouvre le billet du jour. Le compteur repart à 1 chaque jour.",
    )
    ticket_day = fields.Date(string="Jour du compteur", readonly=True, copy=False)
    ticket_counter = fields.Integer(string="Compteur du jour", readonly=True, copy=False, default=0)

    show_estimate = fields.Boolean(
        string="Afficher l'attente estimée",
        default=True,
        help="Décochée, la salle montre la file et le média, sans annoncer de durée.",
    )
    next_labels = fields.Integer(
        string="Étiquettes annoncées",
        default=3,
        help="Combien d'étiquettes à venir l'écran montre sous celle qui est appelée.",
    )
    media_zone = fields.Selection(
        selection=[
            ("aucune", "Aucune : la file occupe tout l'écran"),
            ("cote", "À droite de la file"),
            ("bas", "Sous la file"),
        ],
        string="Zone média",
        default="cote",
        required=True,
    )
    message = fields.Char(
        string="Message de la salle",
        translate=False,
        help="Une ligne libre affichée en bas de l'écran. Les consignes du jour, une fermeture, un mot d'accueil.",
    )

    service_minutes_declared = fields.Float(
        string="Durée de service déclarée (min)",
        default=0.0,
        help="Ce que dure un passage, selon la salle. Sert tant qu'il n'y a pas "
             "assez de passages mesurés, et jamais après. À zéro, la salle "
             "n'annonce aucune durée avant d'avoir mesuré.",
    )
    stale_hours = fields.Integer(
        string="Présence oubliée après (h)",
        default=4,
        help="Au-delà de ce délai, une présence encore ouverte est comptée comme "
             "oubliée. Le module ne la ferme pas : il la compte, parce qu'elle "
             "gonfle l'attente annoncée à tout le monde tant qu'elle traîne.",
    )
    stat_keep_months = fields.Integer(
        string="Conservation des mesures (mois)",
        default=12,
        help="Au-delà, les mesures agrégées sont effacées elles aussi. Une ligne "
             "qui ne compte qu'un seul passage décrit ce passage-là : son motif, "
             "son attente, sa durée. Elle ne porte aucun nom, mais elle n'a pas "
             "à vivre éternellement pour autant.",
    )
    purge_after_days = fields.Integer(
        string="Purge des présences (jours)",
        default=7,
        help="Au-delà de ce délai, les présences terminées sont effacées. Leurs "
             "mesures agrégées leur survivent, sans nom ni identifiant, mais pas "
             "éternellement non plus : voir la conservation des mesures.",
    )

    # ⚠️ Pas de `groups=` sur ce champ. Une colonne protégée par `groups`
    # devient muette dans un domaine de `search`, même en sudo : le contrôleur
    # public, qui cherche la salle PAR son jeton, ne trouverait plus rien. La
    # protection passe donc par l'ACL et par la vue, jamais par le champ.
    self_checkin = fields.Boolean(
        string="Inscription libre",
        default=False,
        tracking=True,
        help="Ouvre une page publique où l'on prend son billet soi-même, sans "
             "passer par le comptoir. Livrée FERMÉE : tant que personne ne l'a "
             "décidé, aucune écriture publique n'est possible.",
    )
    chime_on_call = fields.Boolean(
        string="Carillon à l'appel",
        default=True,
        help="Un signal sonore court quand une étiquette est appelée. Ce n'est "
             "pas de la musique : aucune redevance n'est engagée.",
    )
    allow_sound = fields.Boolean(
        string="Son à l'écran",
        default=False,
        help="Laisse l'écran faire entendre le son des médias qui en portent : les "
             "vidéos marquées « Porte du son » et les pistes d'ambiance. Le son ne "
             "part qu'après un premier geste sur l'écran (le navigateur l'exige), "
             "seulement aux heures d'ouverture DÉCLARÉES (une salle sans plage reste "
             "muette), et il baisse pendant chaque appel. "
             "Diffuser du son dans un établissement au Canada engage des redevances "
             "SOCAN et Ré:Sonne.",
    )
    speak_on_call = fields.Boolean(
        string="Annonce vocale",
        default=False,
        help="L'écran prononce l'étiquette appelée, avec la voix du navigateur. "
             "Pour une salle où quelqu'un ne peut pas lire l'écran.",
    )
    alert_minutes = fields.Integer(
        string="Alerter au-delà de (min)",
        default=0,
        help="Au-delà de cette attente estimée, une activité est posée sur la "
             "salle. À zéro, personne n'est alerté.",
    )
    alert_user_id = fields.Many2one(
        "res.users",
        string="Personne alertée",
        help="Qui reçoit l'activité quand l'attente dépasse le seuil.",
    )
    alert_sent_on = fields.Date(
        string="Dernière alerte", readonly=True, copy=False,
        help="Une seule alerte par jour et par salle : une file qui déborde "
             "toute la journée ne doit pas produire vingt activités.",
    )

    access_token = fields.Char(
        string="Jeton de l'écran", readonly=True, copy=False, index=True,
    )
    # 🔴 Un jeton SÉPARÉ pour la page où l'on prend son billet. Le QR affiché
    # dans la salle se photographie du trottoir : s'il portait le jeton de
    # l'écran, quiconque le scanne emporterait la file entière, à distance et
    # pour toujours. Il ne donne maintenant que le droit de prendre un billet.
    checkin_token = fields.Char(
        string="Jeton de l'inscription", readonly=True, copy=False, index=True,
    )
    display_url = fields.Char(
        string="Adresse de l'écran", compute="_compute_display_url", store=False,
    )
    checkin_url = fields.Char(
        string="Adresse de l'inscription", compute="_compute_display_url", store=False,
    )

    # --- Ce que la salle mesure ------------------------------------------------

    waiting_count = fields.Integer(
        string="En attente", compute="_compute_etat_file", store=False,
    )
    serving_count = fields.Integer(
        string="En service", compute="_compute_etat_file", store=False,
    )
    station_open_count = fields.Integer(
        string="Postes ouverts", compute="_compute_etat_file", store=False,
    )
    stale_count = fields.Integer(
        string="Présences oubliées", compute="_compute_etat_file", store=False,
    )
    estimate_minutes = fields.Integer(
        string="Attente estimée (min)", compute="_compute_estimation", store=False,
    )
    estimate_source = fields.Selection(
        selection=[
            ("mesuree_motif", "Mesurée sur ce motif"),
            ("declaree_motif", "Durée déclarée du motif"),
            ("mesuree_salle", "Mesurée sur l'ensemble de la salle"),
            ("declaree_salle", "Durée déclarée par la salle"),
            ("aucune", "Aucune base : rien n'est annoncé"),
        ],
        string="Base de l'estimation",
        compute="_compute_estimation",
        store=False,
    )
    estimate_sample = fields.Integer(
        string="Passages mesurés", compute="_compute_estimation", store=False,
    )
    is_open = fields.Boolean(
        string="Ouverte en ce moment", compute="_compute_ouverture", store=False,
    )
    closing_label = fields.Char(
        string="Ferme à", compute="_compute_ouverture", store=False,
    )
    sound_without_hours = fields.Boolean(
        string="Son autorisé sans heures", compute="_compute_sound_without_hours",
    )
    media_refused = fields.Boolean(
        string="Un média a une adresse refusée", compute="_compute_media_refused",
    )
    audio_notice = fields.Boolean(
        string="Un média porte du son", compute="_compute_audio_notice", store=False,
    )

    _sql_constraints = [
        (
            "etiquettes_annoncees_positives",
            "check(next_labels >= 0)",
            "Le nombre d'étiquettes annoncées ne peut pas être négatif.",
        ),
        (
            "purge_positive",
            "check(purge_after_days >= 1)",
            "La purge des présences se compte en jours, au moins un.",
        ),
        (
            "conservation_positive",
            "check(stat_keep_months >= 1)",
            "La conservation des mesures se compte en mois, au moins un.",
        ),
    ]

    @api.model
    def _selection_langue(self):
        return list(self.env["res.lang"].get_installed())

    @api.model
    def _fuseau_par_defaut(self):
        """Le fuseau ne se devine pas : on prend le meilleur candidat, et on le dit.

        🔴 Sur une base neuve, personne n'a de fuseau et tout vaut UTC. Une
        salle laissée ainsi affiche une heure fausse et range ses mesures dans
        la mauvaise heure du jour — le même piège que celui trouvé dans le
        module des visites, où « samedi 13 h » devenait 9 h du matin.
        """
        return (
            self.env.user.tz
            or self.env.company.partner_id.tz
            or "UTC"
        )

    @api.depends("tz")
    def _compute_tz_warning(self):
        for salle in self:
            salle.tz_warning = salle.tz in (False, "UTC")

    def _maintenant(self, quand=None):
        """L'heure du LIEU, jamais celle de qui regarde.

        `fields.Datetime.context_timestamp` suit le fuseau de l'usager
        connecté : au comptoir c'est souvent le bon, depuis un cron ou une
        page publique ce ne l'est jamais.
        """
        self.ensure_one()
        quand = quand or fields.Datetime.now()
        zone = pytz.timezone(self.tz or "UTC")
        return pytz.utc.localize(quand).astimezone(zone)

    @api.model
    def _langue_par_defaut(self):
        return self._langue_installee(self.env.lang)

    @api.model
    def _langue_installee(self, code):
        """La langue demandée si elle est installée, sinon une qui l'est.

        🔴 Trouvé à l'essai : une langue absente du locataire fait lever
        `Invalid language code` à la PREMIÈRE lecture de `env.lang`, et la
        route d'état répond 400. La panne est vicieuse parce que la page, elle,
        continue de rendre : l'écran reste allumé sur un squelette et personne
        ne voit qu'il ne dit plus rien. Une langue peut aussi être désinstallée
        LONGTEMPS après le réglage de la salle, alors ce repli n'est pas une
        garde de création, il se rejoue à chaque affichage.
        """
        installees = [c for c, _nom in self.env["res.lang"].sudo().get_installed()]
        if code and code in installees:
            return code
        return "en_US"

    def _langue_ecran(self):
        self.ensure_one()
        return self._langue_installee(self.lang)

    @api.constrains("service_minutes_declared")
    def _check_duree_declaree(self):
        for salle in self:
            if salle.service_minutes_declared < 0:
                raise ValidationError(
                    _("Une durée de service ne peut pas être négative.")
                )

    # --- Jeton et adresse ------------------------------------------------------

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not vals.get("access_token"):
                vals["access_token"] = self._nouveau_jeton()
            if not vals.get("checkin_token"):
                vals["checkin_token"] = self._nouveau_jeton()
        return super().create(vals_list)

    @api.model
    def _nouveau_jeton(self):
        return secrets.token_urlsafe(24)

    def write(self, vals):
        """⚠️ Basculer en mode billet réétiquette les présences ouvertes.

        Sans ça, une salle qui a laissé taper des noms puis passe aux billets
        garde ses noms dans la file — et ils se mettent à voyager vers les
        pages à jeton, que ce mode-là autorise justement à servir l'étiquette
        appelée.
        """
        bascule = vals.get("label_mode") == "ticket"
        anciennes = {s.id: s.label_mode for s in self} if bascule else {}
        resultat = super().write(vals)
        if bascule:
            for salle in self:
                if anciennes.get(salle.id) == "ticket":
                    continue
                ouvertes = salle.entry_ids.filtered(
                    lambda e: e.state in ("waiting", "called", "serving")
                )
                for entree in ouvertes:
                    entree._rebaptiser(salle._prochain_billet())
        return resultat

    def action_regenerer_jeton(self):
        """Couper l'ancien lien. Les écrans déjà ouverts tombent, c'est le but.

        ⚠️ Le droit se vérifie ICI, pas seulement sur le bouton. Une méthode
        sans tiret bas est appelable par RPC : cachée de l'écran du comptoir,
        elle resterait à sa portée, et un appel suffirait à éteindre tous les
        écrans de l'entreprise.
        """
        self.ensure_one()
        if not self.env.user.has_group("bf_waiting_room.group_bf_waiting_manager"):
            raise AccessError(
                _("Seule la configuration des salles peut régénérer le lien d'un écran.")
            )
        self.write({"access_token": self._nouveau_jeton()})
        return True

    def action_regenerer_jeton_inscription(self):
        """Couper le QR sans toucher à l'écran, et l'inverse."""
        self.ensure_one()
        if not self.env.user.has_group("bf_waiting_room.group_bf_waiting_manager"):
            raise AccessError(
                _("Seule la configuration des salles peut régénérer le lien d'inscription.")
            )
        self.write({"checkin_token": self._nouveau_jeton()})
        return True

    @api.depends("access_token", "checkin_token")
    def _compute_display_url(self):
        base = self.env["ir.config_parameter"].sudo().get_param("web.base.url") or ""
        for salle in self:
            salle.display_url = (
                f"{base}/attente/{salle.access_token}" if salle.access_token else False
            )
            salle.checkin_url = (
                f"{base}/attente/inscription/{salle.checkin_token}"
                if salle.checkin_token else False
            )

    def action_ouvrir_affichage(self):
        """⚠️ Le droit se vérifie ICI aussi.

        La vue réserve `display_url` à la configuration, mais un bouton sans
        garde rend la même adresse à qui clique. La leçon avait été appliquée à
        la régénération du jeton et oubliée ici.
        """
        self.ensure_one()
        if not self.env.user.has_group("bf_waiting_room.group_bf_waiting_manager"):
            raise AccessError(
                _("Seule la configuration des salles ouvre le lien de l'écran.")
            )
        return {
            "type": "ir.actions.act_url",
            "url": self.display_url,
            "target": "new",
        }

    # --- L'état de la file -----------------------------------------------------

    @api.depends("entry_ids.state", "entry_ids.arrived_at", "station_ids.active")
    def _compute_etat_file(self):
        for salle in self:
            entrees = salle.entry_ids
            salle.waiting_count = len(entrees.filtered(lambda e: e.state == "waiting"))
            salle.serving_count = len(
                entrees.filtered(lambda e: e.state in ("called", "serving"))
            )
            salle.station_open_count = len(salle.station_ids.filtered("active"))
            salle.stale_count = len(salle._presences_oubliees())

    def _presences_oubliees(self):
        """Les présences encore ouvertes bien au-delà du raisonnable.

        Elles ne sont ni fermées ni écartées du calcul : les écarter en
        silence fausserait l'attente dans l'autre sens, et les fermer
        effacerait quelqu'un que personne n'a servi. On les compte.
        """
        self.ensure_one()
        limite = fields.Datetime.now() - timedelta(hours=max(1, self.stale_hours or 4))
        return self.entry_ids.filtered(
            lambda e: e.state in ("waiting", "called", "serving")
            and e.arrived_at
            and e.arrived_at < limite
        )

    def _postes_ouverts(self):
        """Combien de passages avancent en parallèle.

        Une salle qui n'a déclaré aucun poste en a quand même un : quelqu'un
        sert. Compter zéro ferait diviser par zéro, et surtout ferait annoncer
        une attente infinie à une salle qui fonctionne.
        """
        self.ensure_one()
        return max(1, len(self.station_ids.filtered("active")))

    # --- L'estimation ----------------------------------------------------------

    def _duree_service(self, service=None):
        """Ce que dure un passage, et d'où on le sait.

        Rend `(minutes, source, echantillon)`. La cascade va du plus précis au
        plus général, et chaque marche porte son nom :

        1. `mesuree_motif` — ce motif, à cette heure du jour, puis ce motif
           toutes heures confondues.
        2. `declaree_motif` — la durée que la salle a déclarée POUR CE MOTIF.
           Elle passe avant la moyenne mesurée de la salle : une déclaration
           qui vise le bon motif vaut mieux qu'une mesure qui mélange un
           renouvellement de trois minutes et une consultation de quarante.
        3. `mesuree_salle` — la salle entière, à cette heure, puis toutes
           heures confondues.
        4. `declaree_salle` — la durée déclarée de la salle.
        5. `aucune` — et alors rien ne s'affiche.
        """
        self.ensure_one()
        maintenant = self._maintenant()
        depuis = (maintenant - timedelta(days=FENETRE_JOURS)).date()
        Stat = self.env["bf.waiting.stat"]
        base = [("room_id", "=", self.id), ("day", ">=", depuis)]

        if service:
            mesure = self._moyenne_mesuree(
                Stat, base + [("service_id", "=", service.id)], maintenant.hour
            )
            if mesure:
                return mesure[0], "mesuree_motif", mesure[1]
            if service.service_minutes_declared > 0:
                return service.service_minutes_declared, "declaree_motif", 0

        mesure = self._moyenne_mesuree(Stat, base, maintenant.hour)
        if mesure:
            return mesure[0], "mesuree_salle", mesure[1]

        if self.service_minutes_declared > 0:
            servis = sum(Stat.search(base).mapped("served_count"))
            return self.service_minutes_declared, "declaree_salle", servis
        return None, "aucune", 0

    def _moyenne_mesuree(self, Stat, domaine, heure):
        """La moyenne d'abord à cette heure-ci, puis toutes heures confondues.

        Rend `(minutes, echantillon)` ou rien. Une salle ne tourne pas au même
        rythme à 8 h et à 16 h ; mais un échantillon mince à 8 h vaut moins
        qu'un échantillon épais sur la journée.
        """
        for filtre in ([("hour", "=", heure)], []):
            stats = Stat.search(domaine + filtre)
            servis = sum(stats.mapped("served_count"))
            if servis >= ECHANTILLON_MIN:
                return sum(stats.mapped("service_total")) / servis, servis
        return None

    def _duree_memo(self, memo, service):
        """La durée d'un motif, calculée une seule fois par estimation.

        ⚠️ Le mémo est LOCAL à un calcul, jamais un cache de modèle : une file
        d'attente change à la minute, et un cache qui survivrait à la
        transaction servirait une durée d'hier.
        """
        self.ensure_one()
        cle = service.id if service else 0
        if cle not in memo:
            memo[cle] = self._duree_service(service=service)
        return memo[cle]

    def _liberations(self, memo=None):
        """Dans combien de minutes chaque poste ouvert se libère.

        Un poste qui sert encore ne se libère pas tout de suite : il porte le
        reste du passage en cours, mesuré depuis son début et plafonné à zéro.
        Ignorer ce reste ferait annoncer « sans attente » à quelqu'un qui
        arrive pendant que les deux bureaux sont occupés.
        """
        self.ensure_one()
        postes = self._postes_ouverts()
        maintenant = fields.Datetime.now()
        memo = {} if memo is None else memo
        restes = []
        for entree in self.entry_ids.filtered(lambda e: e.state in ("called", "serving")):
            duree, _src, _n = self._duree_memo(memo, entree.service_id)
            if duree is None:
                continue
            ecoule = 0.0
            if entree.started_at:
                ecoule = max(0.0, (maintenant - entree.started_at).total_seconds() / 60.0)
            restes.append(max(0.0, duree - ecoule))
        restes.sort(reverse=True)
        restes = restes[:postes]
        return restes + [0.0] * (postes - len(restes))

    def _estimation(self, entrees_devant=None):
        """Combien de temps avant d'être servi, pour qui prend la file maintenant.

        On additionne la durée attendue de CHAQUE présence qui passe avant,
        chacune selon son motif, puis on divise par les postes ouverts. Compter
        « trois personnes fois la moyenne » donnerait la même réponse à une
        file de trois renouvellements et à une file de trois consultations.

        La source rendue est la MOINS précise de celles employées : une file
        où un seul motif retombe sur la moyenne de la salle n'est pas une
        estimation par motif, et l'écran n'a pas à le laisser croire.
        """
        self.ensure_one()
        if entrees_devant is None:
            entrees_devant = self.entry_ids.filtered(lambda e: e.state == "waiting")
        devant = len(entrees_devant)

        # Les postes se libèrent chacun à leur heure : ceux qui servent encore
        # portent le reste de leur passage, les autres sont libres tout de
        # suite. On distribue ensuite la file au poste qui se libère le plus
        # tôt, et l'attente est le moment où un poste se libère enfin.
        #
        # 🔴 Les formules courtes mentent toutes les deux. « devant × durée ÷
        # postes » fait attendre 15 minutes à qui a trois personnes devant lui
        # et deux bureaux, alors que le second bureau se libère à 10. Et
        # « arrondi vers le haut du nombre de tours » en annonçait 20. La file
        # ne se divise pas, elle se distribue.
        memo = {}
        liberations = self._liberations(memo=memo)
        source = None
        echantillon = 0
        for entree in entrees_devant.sorted(
            key=lambda e: (-int(e.priority or "0"), e.arrived_at or fields.Datetime.now(), e.id)
        ):
            duree, src, n = self._duree_memo(memo, entree.service_id)
            if duree is None:
                return {"minutes": None, "source": "aucune", "echantillon": 0,
                        "devant": devant}
            if source is None or PRECISION[src] < PRECISION[source]:
                source, echantillon = src, n
            premier = min(range(len(liberations)), key=lambda i: liberations[i])
            liberations[premier] += duree

        if source is None:
            # File vide : on sait quand même si la salle a de quoi répondre.
            _duree, source, echantillon = self._duree_memo(memo, None)
            if source == "aucune":
                return {"minutes": None, "source": source, "echantillon": 0,
                        "devant": 0}

        brut = min(liberations)
        tranches = math.ceil(brut / TRANCHE_MINUTES) if brut > 0 else 0
        return {
            "minutes": int(tranches * TRANCHE_MINUTES),
            "source": source,
            "echantillon": echantillon,
            "devant": devant,
        }

    @api.depends("entry_ids.state", "station_ids.active", "service_minutes_declared")
    def _compute_estimation(self):
        for salle in self:
            resultat = salle._estimation()
            salle.estimate_minutes = resultat["minutes"] or 0
            salle.estimate_source = resultat["source"]
            salle.estimate_sample = resultat["echantillon"]

    @api.depends("allow_sound", "hours_ids")
    def _compute_sound_without_hours(self):
        for salle in self:
            salle.sound_without_hours = bool(salle.allow_sound and not salle.hours_ids)

    @api.depends("media_ids.url")
    def _compute_media_refused(self):
        for salle in self:
            salle.media_refused = any(salle.media_ids.mapped("adresse_refusee"))

    @api.depends("media_ids.has_audio", "media_ids.active")
    def _compute_audio_notice(self):
        for salle in self:
            salle.audio_notice = bool(
                salle.media_ids.filtered(lambda m: m.active and m.has_audio)
            )

    def _son_a_l_ecran(self, quand=None):
        """L'écran a-t-il le droit de faire entendre du son en ce moment ?

        Il faut que la salle l'autorise ET qu'elle soit ouverte : une piste
        d'ambiance ne joue pas pour une salle vide, la nuit.

        🔴 Et que des heures soient DÉCLARÉES. Sans plage, `_ouverte()` rend
        vrai à toute heure (pour ne pas éteindre l'écran d'une salle d'avant
        les horaires) : le son aurait joué à 3 h du matin sur un téléviseur
        resté allumé. Le formulaire le dit.
        """
        self.ensure_one()
        return bool(self.allow_sound and self.hours_ids and self._ouverte(quand))

    # --- Les heures d'ouverture ------------------------------------------------

    def _ouverte(self, quand=None):
        """La salle est-elle ouverte à ce moment-là, heure du lieu ?

        Une salle qui n'a déclaré aucune plage est réputée toujours ouverte :
        c'est l'état d'avant, et personne ne doit voir son écran s'éteindre
        pour avoir ajouté un module.
        """
        self.ensure_one()
        if not self.hours_ids:
            return True
        local = self._maintenant(quand)
        heure = local.hour + local.minute / 60.0
        jour = str(local.weekday())
        return bool(self.hours_ids.filtered(
            lambda p: p.dayofweek == jour and p.hour_from <= heure < p.hour_to
        ))

    def _fermeture(self, quand=None):
        """L'heure de fermeture en cours, ou rien si la salle n'en déclare pas."""
        self.ensure_one()
        if not self.hours_ids:
            return None
        local = self._maintenant(quand)
        heure = local.hour + local.minute / 60.0
        jour = str(local.weekday())
        plages = self.hours_ids.filtered(
            lambda p: p.dayofweek == jour and p.hour_from <= heure < p.hour_to
        )
        if not plages:
            return None
        return max(plages.mapped("hour_to"))

    def _minutes_avant_fermeture(self, quand=None):
        """Combien de minutes avant que la porte ferme, ou rien."""
        self.ensure_one()
        fermeture = self._fermeture(quand)
        if fermeture is None:
            return None
        local = self._maintenant(quand)
        return int(round((fermeture - (local.hour + local.minute / 60.0)) * 60))

    @api.depends("hours_ids.dayofweek", "hours_ids.hour_from", "hours_ids.hour_to")
    def _compute_ouverture(self):
        for salle in self:
            salle.is_open = salle._ouverte()
            fermeture = salle._fermeture()
            if fermeture is None:
                salle.closing_label = False
            else:
                heures = int(fermeture)
                minutes = int(round((fermeture - heures) * 60))
                salle.closing_label = (
                    f"{heures} h {minutes:02d}" if minutes else f"{heures} h"
                )

    # --- Les billets -----------------------------------------------------------

    def _prochain_billet(self):
        """Le billet suivant, sérialisé en base.

        Deux comptoirs qui inscrivent en même temps tireraient le même numéro
        si le compteur vivait en mémoire. Le verrou de ligne coûte moins cher
        qu'une salle où deux personnes portent le A-07.
        """
        self.ensure_one()
        # Le SQL brut ne voit pas ce que l'ORM garde en main.
        self.env.flush_all()
        self.env.cr.execute(
            "SELECT ticket_counter, ticket_day FROM bf_waiting_room WHERE id = %s FOR UPDATE",
            (self.id,),
        )
        ligne = self.env.cr.fetchone() or (0, None)
        compteur, jour = (ligne[0] or 0), ligne[1]
        aujourdhui = self._maintenant().date()
        compteur = 1 if jour != aujourdhui else compteur + 1
        self.env.cr.execute(
            "UPDATE bf_waiting_room SET ticket_counter = %s, ticket_day = %s WHERE id = %s",
            (compteur, aujourdhui, self.id),
        )
        self.invalidate_recordset(["ticket_counter", "ticket_day"])
        return f"{(self.ticket_prefix or 'A').strip()}-{compteur:02d}"

    # --- Entretien -------------------------------------------------------------

    def action_clore_la_journee(self):
        """Solder ce qui reste ouvert, d'un geste et en le disant.

        Une présence oubliée compte dans le rang de tout le monde. Le module ne
        la ferme jamais tout seul — ce serait effacer quelqu'un que personne
        n'a servi — mais il faut bien un geste qui solde la journée, et c'est
        celui-ci : explicite, compté, et rendu.
        """
        self.ensure_one()
        ouvertes = self.entry_ids.filtered(
            lambda e: e.state in ("waiting", "called", "serving")
        )
        for entree in ouvertes:
            entree.action_partie()
        return len(ouvertes)

    @api.model
    def _cron_alerter_attente(self):
        """Poser une activité quand l'attente dépasse ce que la salle tolère.

        Une seule par jour et par salle : une file qui déborde tout l'après-midi
        ne doit pas produire vingt activités à la personne qui la tient déjà.
        """
        posees = 0
        # Même raison que la purge : un cron qui lit sous une règle de
        # société ne voit qu'une partie du locataire.
        for salle in self.sudo().search([("alert_minutes", ">", 0)]):
            if not salle.alert_user_id or not salle._ouverte():
                continue
            estimation = salle._estimation()
            if estimation["minutes"] is None or estimation["minutes"] < salle.alert_minutes:
                continue
            aujourdhui = salle._maintenant().date()
            if salle.alert_sent_on == aujourdhui:
                continue
            salle.activity_schedule(
                "mail.mail_activity_data_todo",
                # ⚠️ Pas le nom de la salle ici : Odoo préfixe déjà le sujet
                # avec le nom de l'enregistrement, et le courriel sortait en
                # « Clinique X : attente de 65 min dans Clinique X ».
                summary=_("Attente estimée de %(minutes)s min",
                          minutes=estimation["minutes"]),
                note=_("%(devant)s personnes attendent, %(postes)s poste(s) ouvert(s).",
                       devant=estimation["devant"], postes=salle._postes_ouverts()),
                user_id=salle.alert_user_id.id,
            )
            salle.alert_sent_on = aujourdhui
            posees += 1
        return posees

    @api.model
    def _cron_purger_presences(self):
        """Effacer les présences terminées passé le délai de la salle.

        Ce qui reste après, ce sont les mesures agrégées : elles ne portent le
        nom de personne et c'est d'elles que vit l'estimation.
        """
        efface = 0
        # 🔴 `active_test` exclut les archivées, et c'est justement là qu'on
        # envoie une salle qu'on ferme : sans ce domaine, ses présences closes
        # et ses mesures vivaient pour toujours, pendant que le module promet
        # le contraire.
        # 🔴 `sudo()` : sans lui, la règle de société borne le cron au
        # périmètre de son usager, et les présences des AUTRES sociétés du
        # locataire ne se purgent jamais. Le module promet le contraire.
        for salle in self.sudo().search([("active", "in", (True, False))]):
            limite = fields.Datetime.now() - timedelta(days=salle.purge_after_days or 7)
            vieilles = self.env["bf.waiting.entry"].search(
                [
                    ("room_id", "=", salle.id),
                    ("state", "in", ("done", "no_show", "left")),
                    ("arrived_at", "<", limite),
                ]
            )
            efface += len(vieilles)
            vieilles.unlink()

            # Les mesures aussi ont une fin. Une ligne à un seul passage décrit
            # ce passage : rien ne justifie de la garder au-delà de ce que la
            # salle a déclaré, et l'estimation ne regarde que trente jours.
            mois = salle.stat_keep_months or 12
            # ⚠️ `salle`, pas `self` : la méthode est `@api.model`, donc `self`
            # est un recordset VIDE et `_maintenant()` y tombe sur ensure_one.
            limite_stat = (salle._maintenant() - timedelta(days=30 * mois)).date()
            vieilles_mesures = self.env["bf.waiting.stat"].search([
                ("room_id", "=", salle.id), ("day", "<", limite_stat),
            ])
            efface += len(vieilles_mesures)
            vieilles_mesures.unlink()
        return efface
