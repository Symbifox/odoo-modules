"""Un jeu tiré d'un sondage, sur l'écran public d'une salle d'attente.

🔴 L'écran est une page PUBLIQUE, lue en sudo. Tout ce que ce pont y envoie,
n'importe qui ayant le lien de l'écran le lit, bonne réponse comprise. D'où
trois gardes, au point où le sondage est choisi ET au point où il sort :

* un sondage ne joue que s'il est marqué « Jouable en salle d'attente » :
  l'adhésion est explicite, et non déduite du fait qu'il est noté ;
* un sondage de **certification**, restreint à des personnes, ou prêt pour une
  séance en direct ne joue jamais, même marqué : il publierait des réponses
  attendues ailleurs ;
* le sondage doit être lisible par la personne qui le relie à la salle : sans
  ça, un responsable de salle publierait par RPC un sondage restreint qu'il
  ne voit pas lui-même (`restrict_user_ids`) ;
* seul le texte part : question, choix, indices, explication, et le RANG de
  la manche dans le jeu (l'écran le rend pour ouvrir la manche). Aucune
  réponse de participant, aucune image, aucun identifiant d'enregistrement.

Quand le jeu se répond depuis le billet (`waiting_game.py`), les
opinions jouent aussi, et l'écran reçoit en plus des AGRÉGATS : la répartition
d'une opinion à partir de trois votes, le palmarès des billets présents.
"""

import unicodedata

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, ValidationError
from odoo.tools import is_html_empty
from odoo.tools.mail import html_to_inner_content

TYPES_JOUABLES = ("simple_choice", "multiple_choice")
# Les deux paires qui font d'une question à deux choix un « vrai ou faux ».
PAIRES_VRAI_FAUX = ({"vrai", "faux"}, {"true", "false"})
EXPLICATION_MAX = 400
# Plafonds d'affichage : une carte tient dans la zone média, même la zone
# basse d'un téléviseur. Au-delà, on coupe plutôt que de laisser la réponse
# sortir du cadre, et la charge utile reste bornée
# pour un écran qui la reçoit toutes les cinq secondes.
QUESTION_MAX = 200
CHOIX_MAX = 80
INDICE_MAX = 120
INDICES_MAX = 5
MANCHES_MAX = 60


def _borne(texte, plafond):
    texte = (texte or "").strip()
    return texte if len(texte) <= plafond else texte[:plafond - 1].rstrip() + "…"


def _intercaler(paires):
    """Les opinions réparties dans la suite plutôt qu'en bloc à la fin : chaque
    élément prend la place (rang + ½) / longueur de sa propre liste.
    """
    opinions = [p for p in paires if p[1]["genre"] == "opinion"]
    autres = [p for p in paires if p[1]["genre"] != "opinion"]
    if not opinions or not autres:
        return paires
    places = [((i + 0.5) / len(autres), 0, i) for i in range(len(autres))]
    places += [((i + 0.5) / len(opinions), 1, i) for i in range(len(opinions))]
    places.sort()
    return [(opinions if liste else autres)[i] for _place, liste, i in places]


def _normalise(texte):
    texte = unicodedata.normalize("NFKD", (texte or "").strip().lower())
    return "".join(c for c in texte if not unicodedata.combining(c)).rstrip(" .!")


class BfWaitingMedia(models.Model):
    _inherit = "bf.waiting.media"

    media_type = fields.Selection(
        selection_add=[("jeu", "Jeu-questionnaire")],
        ondelete={"jeu": "cascade"},
    )
    survey_id = fields.Many2one(
        "survey.survey",
        string="Sondage du jeu",
        ondelete="restrict",
        domain=[("certification", "=", False), ("waiting_room_playable", "=", True)],
        help="Les questions à choix de ce sondage dont une réponse est marquée "
             "correcte se jouent à l'écran. Elles s'y affichent en entier, bonne "
             "réponse comprise, pour quiconque voit l'écran.",
    )
    game_rounds = fields.Integer(
        string="Questions par passage", default=3,
        help="Combien de questions le jeu pose chaque fois qu'il revient dans la "
             "rotation. Au passage suivant, il reprend la suite.",
    )
    game_question_seconds = fields.Integer(
        string="Temps pour répondre (s)", default=15,
        help="Le compte à rebours de chaque question. Une devinette le partage "
             "entre ses indices, trois secondes au moins par indice.",
    )
    game_answer_seconds = fields.Integer(
        string="Réponse affichée (s)", default=8,
    )
    # Cochée d'office, y compris sur les jeux déjà posés : l'ajout de la colonne remplit les lignes existantes.
    game_phone_answers = fields.Boolean(
        string="Répondre depuis le billet", default=True,
        help="Les personnes qui ont leur billet sur leur téléphone y répondent "
             "aux questions pendant qu'elles sont à l'écran. Les sondages "
             "d'opinion jouent alors aussi. Les réponses deviennent, le "
             "lendemain, des participations anonymes du sondage. En mode "
             "billet, l'écran affiche le palmarès des billets présents. Sans "
             "effet si la salle n'ouvre pas l'inscription libre : personne "
             "n'aurait la page de son billet.",
    )

    _sql_constraints = [
        ("jeu_passage_borne", "check(game_rounds between 1 and 20)",
         "Un jeu pose de 1 à 20 questions par passage."),
        ("jeu_question_bornee", "check(game_question_seconds between 5 and 120)",
         "Le temps pour répondre va de 5 à 120 secondes."),
        ("jeu_reponse_bornee", "check(game_answer_seconds between 3 and 60)",
         "La réponse reste affichée de 3 à 60 secondes."),
    ]

    @api.constrains("media_type", "survey_id")
    def _check_jeu(self):
        for media in self.filtered(lambda m: m.media_type == "jeu"):
            if not media.survey_id:
                raise ValidationError(_("Un jeu demande un sondage."))
            # 🔴 L'accès d'abord, sous l'usager qui écrit (pas en sudo) : lire un
            # champ du sondage avant lèverait une AccessError brute à la place
            # de ce message, et un sondage restreint qu'il ne voit pas ne se
            # publie pas par lui.
            try:
                media.survey_id.with_env(self.env).check_access("read")
            except AccessError:
                raise ValidationError(_(
                    "Vous n'avez pas accès à ce sondage : vous ne pouvez pas le "
                    "relier à l'écran d'une salle.",
                )) from None
            sondage = media.survey_id.sudo()
            if not sondage.waiting_room_playable:
                raise ValidationError(_(
                    "« %s » n'est pas marqué « Jouable en salle d'attente ». Cochez la "
                    "case sur le sondage : ses bonnes réponses seront visibles de tous.",
                    sondage.title,
                ))
            if sondage.certification:
                raise ValidationError(_(
                    "« %s » est une certification. Ses bonnes réponses "
                    "s'afficheraient sur l'écran public de la salle.",
                    sondage.title,
                ))
            # Ce que la sortie fait taire, l'entrée le dit : sinon le jeu
            # s'enregistrerait puis n'apparaîtrait jamais, sans un mot.
            if sondage.restrict_user_ids or sondage.session_state in ("ready", "in_progress"):
                raise ValidationError(_(
                    "« %s » est réservé à des personnes ou prêt pour une séance en "
                    "direct : il ne jouerait pas sur l'écran de la salle.",
                    sondage.title,
                ))

    def _contenu_present(self):
        if self.media_type == "jeu":
            return bool(self.survey_id)
        return super()._contenu_present()

    def _src_public(self, token):
        # Un jeu n'a pas d'adresse : une adresse restée d'un autre type ne
        # doit pas le faire passer pour une page externe.
        if self.media_type == "jeu":
            return ""
        return super()._src_public(token)

    def _jeu_public(self):
        jeu = super()._jeu_public()
        if self.media_type != "jeu" or not self.survey_id:
            return jeu
        sondage = self.survey_id.sudo()
        if not self._sondage_publiable(sondage):
            return None
        manches = self._fenetre([m for _q, m in self._questions_jouees()])
        repondre = self._repond()
        return {
            # Le curseur de l'écran : deux jeux de même titre ne partagent pas
            # leur avancée. Le numéro d'un média sort déjà dans ses adresses.
            "cle": "jeu-%d" % self.id,
            "manches": manches,
            "par_passage": self.game_rounds,
            "question_s": self.game_question_seconds,
            "reponse_s": self.game_answer_seconds,
            "repondre": repondre,
            # 🔴 Jamais en étiquette libre : une étiquette peut y être un nom.
            "palmares": repondre and self.room_id.label_mode == "ticket",
            "mots": {
                "opinion": self.env._("Votre avis"),
                "repondre": self.env._("Répondez avec votre billet"),
                "merci": self.env._("Merci d'avoir répondu !"),
                "palmares": self.env._("Palmarès"),
                "bonnes": self.env._("bonnes réponses"),
            } if repondre else {},
        }

    def _repond(self):
        """Ce jeu se répond-il depuis le billet ?

        La case ne suffit pas : sans inscription libre, personne n'a la page de
        son billet (rien d'autre n'en donne l'adresse). L'écran inviterait alors
        à répondre sans que quiconque le puisse, et poserait des opinions sans
        votants. La salle regarde, comme d'office.
        """
        self.ensure_one()
        return bool(self.game_phone_answers and self.room_id.self_checkin)

    def _questions_jouees(self):
        """Les paires (question, manche) du jeu, dans l'ordre complet, AVANT la
        fenêtre horaire. Le rang `n` de chaque manche est sa place ici : c'est
        lui que l'écran rend pour ouvrir une manche.
        """
        self.ensure_one()
        sondage = self.survey_id.sudo()
        questions = sondage.question_and_page_ids.filtered(lambda q: not q.is_page)
        opinion = self._repond()
        paires = [(q, m) for q in questions for m in [self._manche(q, opinion=opinion)] if m]
        if opinion:
            paires = _intercaler(paires)
        for rang, (_q, manche) in enumerate(paires):
            manche["n"] = rang
        return paires

    def _fenetre(self, manches, quand=None):
        """Les MANCHES_MAX manches qui jouent cette heure-ci, à l'heure du LIEU.

        L'état public est relu toutes les 5 s : il ne porte jamais plus de
        MANCHES_MAX manches. Une banque plus longue tourne par fenêtres
        successives, une par heure : une personne
        qui attend ne voit pas revenir une question, et toute la banque passe
        à l'écran en quelques heures. Une fenêtre qui déborde la fin de la
        liste reprend au début.
        """
        if len(manches) <= MANCHES_MAX:
            return manches
        heure = self.room_id._maintenant(quand)
        depart = ((heure.toordinal() * 24 + heure.hour) * MANCHES_MAX) % len(manches)
        return (manches[depart:] + manches[:depart])[:MANCHES_MAX]

    @api.model
    def _sondage_publiable(self, sondage):
        """La garde, rejouée à la SORTIE : tout ce qui a changé sur le sondage
        après sa liaison (adhésion retirée, restriction, certification,
        séance en direct ouverte, archivage) fait taire le jeu.
        """
        return bool(
            sondage.active
            and sondage.waiting_room_playable
            and not sondage.certification
            and not sondage.restrict_user_ids
            # Un sondage prêt pour une séance en direct, ou en cours : la salle
            # en dévoilerait les réponses avant la séance.
            and sondage.session_state not in ("ready", "in_progress")
        )

    @api.model
    def _manche(self, question, opinion=False):
        """Une question du sondage, telle que l'écran la joue, ou None.

        Ne joue pas : une question ouverte, une matrice, une échelle (rien à
        révéler) ; un choix sans texte (une image seule, que l'écran ne reçoit
        pas) ; une question sans bonne réponse (un sondage d'opinion), SAUF si
        `opinion` : la salle y répond depuis ses billets, et c'est la
        répartition qui se révèle.
        """
        if question.question_type not in TYPES_JOUABLES:
            return None
        reponses = question.suggested_answer_ids.sorted(lambda r: (r.sequence, r.id))
        choix = [_borne(r.value, CHOIX_MAX) for r in reponses]
        if len(choix) < 2 or not all(choix):
            return None
        bonnes = [rang for rang, r in enumerate(reponses) if r.is_correct]
        if not bonnes and not opinion:
            return None
        indices = [_borne(ligne, INDICE_MAX)
                   for ligne in (question.waiting_hints or "").splitlines()
                   if ligne.strip()][:INDICES_MAX]
        if not bonnes:
            genre, indices = "opinion", []
        elif indices:
            genre = "devinette"
        elif len(choix) == 2 and {_normalise(c) for c in choix} in PAIRES_VRAI_FAUX:
            genre = "vrai_faux"
        else:
            genre = "quiz"
        explication = ""
        if not is_html_empty(question.description):
            explication = html_to_inner_content(question.description).strip()
            if len(explication) > EXPLICATION_MAX:
                explication = explication[:EXPLICATION_MAX - 1].rstrip() + "…"
        return {
            "genre": genre,
            "question": _borne(question.title, QUESTION_MAX),
            "choix": choix,
            "bonne": bonnes,
            "indices": indices,
            "explication": explication,
        }
