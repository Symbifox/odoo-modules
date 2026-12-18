"""Répondre au jeu depuis son billet.

Le fil : l'écran OUVRE une manche quand il pose une question ; un billet de la
même salle y répond tant qu'elle est ouverte ; à la révélation, l'écran lit la
répartition d'une opinion ; à la fin du passage, le palmarès.

🔴 Ce qui ne sort jamais :

* la bonne réponse vers un téléphone avant la fin de la manche ;
* la répartition d'une opinion sous SEUIL_REPARTITION votes : à un ou deux
  votes, la salle devine qui a répondu quoi ;
* un palmarès dans une salle en étiquette libre, où une étiquette peut être
  un nom ; et, même en mode billet, l'étiquette d'une visite close (une salle
  passée aux billets dans la journée garde ses étiquettes libres d'avant).

🔴 Ce qui ne reste pas : le lien entre un billet et ses réponses. Il ne vit
que le jour même, pour le score et le palmarès. Dès le lendemain (au premier
jeu de la salle, ou par la tâche planifiée), chaque réponse devient une
participation ANONYME du sondage, à elle seule : une participation qui
regrouperait les réponses d'un billet dirait, par l'ensemble de ses questions,
quand la personne était là. Créées en lot dans un ordre
tiré au hasard, datées du repli, puis le lien est effacé.

🔴 Une manche se ferme à SON heure, jamais parce qu'un autre écran pose une
autre question : deux écrans d'une salle ne sont pas synchronisés, et se
fermaient mutuellement leurs manches. Et le serveur ne laisse aucune
marge après la fin : l'écran attend la fermeture côté serveur pour révéler,
sinon on répondait encore après avoir vu la réponse.
"""

import random
from collections import Counter, defaultdict
from datetime import datetime, timedelta

import logging

from psycopg2 import IntegrityError

from odoo import api, fields, models

_logger = logging.getLogger(__name__)

SEUIL_REPARTITION = 3
# Après sa fin, une manche reste lisible du billet qui y a répondu.
RESULTAT_S = 30
PALMARES_MAX = 5
ETATS_REPONDANTS = ("waiting", "called")
ETATS_PRESENTS = ("waiting", "called", "serving")


class BfWaitingGameRound(models.Model):
    _name = "bf.waiting.game.round"
    _description = "Manche ouverte d'un jeu de salle d'attente"
    _order = "opened_at desc, id desc"

    room_id = fields.Many2one("bf.waiting.room", string="Salle", required=True, ondelete="cascade", index=True)
    media_id = fields.Many2one("bf.waiting.media", string="Jeu", required=True, ondelete="cascade")
    question_id = fields.Many2one("survey.question", string="Question", required=True, ondelete="cascade")
    rank = fields.Integer(string="Rang dans le jeu", required=True)
    opened_at = fields.Datetime(string="Ouverte à", required=True)
    closes_at = fields.Datetime(string="Close à", required=True, index=True)
    day = fields.Date(string="Jour de la salle", required=True, index=True)
    answer_ids = fields.One2many("bf.waiting.game.answer", "round_id", string="Réponses")

    def _choix(self):
        self.ensure_one()
        return self.question_id.suggested_answer_ids.sorted(lambda r: (r.sequence, r.id))

    def _ouverte(self, maintenant=None):
        # ⚠️ Strict, comme la recherche des manches ouvertes (`closes_at >
        # maintenant`) : l'heure d'Odoo est tronquée à la seconde, et une
        # manche fermée « maintenant » restait sinon ouverte jusqu'à la
        # seconde suivante.
        self.ensure_one()
        return (maintenant or fields.Datetime.now()) < self.closes_at

    def _votes(self):
        """Le nombre de votes par choix, dans l'ordre des choix."""
        self.ensure_one()
        compte = defaultdict(int)
        for reponse in self.answer_ids:
            compte[reponse.answer_id.id] += 1
        return [compte[choix.id] for choix in self._choix()]

    def _repartition(self):
        """Les pourcentages, ou None sous le seuil."""
        votes = self._votes()
        total = sum(votes)
        if total < SEUIL_REPARTITION:
            return None
        return [round(100 * v / total) for v in votes]

    def _resultat_ecran(self):
        """Ce que l'écran montre à la révélation : rien de plus qu'un agrégat."""
        self.ensure_one()
        if any(self._choix().mapped("is_correct")):
            return {}
        repartition = self._repartition()
        if repartition is not None:
            return {"repartition": repartition}
        return {"merci": bool(self.answer_ids)}

    def _repondre(self, entree, rang):
        """Enregistrer la réponse d'un billet. Rend None, ou la raison du refus.

        Une réponse par billet, par QUESTION et par jour : une question qui
        revient au passage suivant, ou deux manches de la même question ouvertes
        par deux écrans, ne rapportent pas deux fois.
        """
        self.ensure_one()
        if entree.room_id != self.room_id:
            # Même refus qu'une manche inconnue : un billet n'apprend rien des
            # manches des autres salles.
            return "manche"
        if entree.state not in ETATS_REPONDANTS:
            return "close"
        if not self.media_id._repond():
            return "fermee"
        if not self._ouverte():
            return "fermee"
        choix = self._choix()
        if not isinstance(rang, int) or isinstance(rang, bool) or not 0 <= rang < len(choix):
            return "choix"
        Reponse = self.env["bf.waiting.game.answer"].sudo()
        if Reponse.search_count([("entry_id", "=", entree.id), ("question_id", "=", self.question_id.id),
                                 ("day", "=", self.day)]):
            return "deja"
        try:
            with self.env.cr.savepoint():
                Reponse.create({
                    "round_id": self.id,
                    "room_id": self.room_id.id,
                    "question_id": self.question_id.id,
                    "day": self.day,
                    "entry_id": entree.id,
                    "answer_id": choix[rang].id,
                    "is_correct": choix[rang].is_correct,
                    "scored": any(choix.mapped("is_correct")),
                })
        except IntegrityError:
            # Deux appuis presque simultanés : le second voit la contrainte.
            return "deja"
        return None


class BfWaitingGameAnswer(models.Model):
    _name = "bf.waiting.game.answer"
    _description = "Réponse du jour à un jeu de salle d'attente"

    round_id = fields.Many2one("bf.waiting.game.round", string="Manche", required=True, ondelete="cascade",
                               index=True)
    # ⚠️ `set null`, pas `cascade` : un billet purgé avant le repli ne doit pas
    # emporter ses réponses ; elles deviennent des participations isolées.
    entry_id = fields.Many2one("bf.waiting.entry", string="Présence", ondelete="set null", index=True)
    answer_id = fields.Many2one("survey.question.answer", string="Choix", required=True, ondelete="cascade")
    is_correct = fields.Boolean(string="Bonne réponse")
    # La question avait une bonne réponse (une opinion ne compte pas au score).
    scored = fields.Boolean(string="Compte au score")
    # Écrits à la création, pas `related` : la contrainte ci-dessous doit les
    # voir dans l'INSERT même.
    room_id = fields.Many2one("bf.waiting.room", string="Salle", required=True, ondelete="cascade", index=True)
    question_id = fields.Many2one("survey.question", string="Question", required=True, ondelete="cascade")
    day = fields.Date(string="Jour de la salle", required=True, index=True)

    _sql_constraints = [
        ("une_reponse_par_question", "unique(entry_id, question_id, day)",
         "Un billet répond une seule fois à une question dans la journée."),
    ]


class BfWaitingRoom(models.Model):
    _inherit = "bf.waiting.room"

    def _palmares(self):
        """Les meilleurs billets PRÉSENTS, aujourd'hui, dans cette salle."""
        self.ensure_one()
        if self.label_mode != "ticket":
            return []
        jour = self._maintenant().date()
        points = defaultdict(int)
        for reponse in self.env["bf.waiting.game.answer"].sudo().search([
            ("room_id", "=", self.id), ("day", "=", jour), ("is_correct", "=", True),
            ("entry_id", "!=", False), ("round_id.closes_at", "<=", fields.Datetime.now()),
        ]):
            points[reponse.entry_id] += 1
        presents = [e for e in points if e.state in ETATS_PRESENTS and e.room_id == self]
        presents.sort(key=lambda e: (-points[e], e.arrived_at or fields.Datetime.now(), e.id))
        return [{"etiquette": e.label, "points": points[e]} for e in presents[:PALMARES_MAX]]

    def _replier_jeux(self):
        """Les réponses d'avant aujourd'hui deviennent des participations anonymes.

        UNE participation par réponse, créées dans un ordre tiré au hasard : ni
        leur identifiant, ni leur date, ni l'ensemble de leurs questions ne
        disent qui est arrivé quand. Les manches des jours passés partent avec.

        🔴 Une opinion votée par moins de SEUIL_REPARTITION billets dans la
        journée ne va PAS dans Sondages : une ou deux réponses se rattachent à
        leur billet en croisant le journal du serveur et les présences. Même seuil
        que l'écran.
        """
        Reponse = self.env["bf.waiting.game.answer"].sudo()
        Manche = self.env["bf.waiting.game.round"].sudo()
        hasard = random.SystemRandom()
        for salle in self.sudo():
            jour = salle._maintenant().date()
            vieilles = Reponse.search([("room_id", "=", salle.id), ("day", "<", jour)])
            votes = Counter((r.question_id.id, r.day) for r in vieilles if not r.scored)
            gardees = [r for r in vieilles
                       if r.scored or votes[(r.question_id.id, r.day)] >= SEUIL_REPARTITION]
            valeurs = [{
                "survey_id": r.question_id.survey_id.id,
                "state": "done",
                # Sans ça, `create` y range tout le sondage : 250 questions
                # « posées » pour une seule réponse.
                "predefined_question_ids": [(6, 0, r.question_id.ids)],
                "user_input_line_ids": [(0, 0, {
                    "question_id": r.question_id.id,
                    "answer_type": "suggestion",
                    "suggested_answer_id": r.answer_id.id,
                })],
            } for r in gardees]
            hasard.shuffle(valeurs)
            if valeurs:
                self.env["survey.user_input"].sudo().with_context(
                    mail_create_nolog=True, tracking_disable=True).create(valeurs)
            vieilles.unlink()
            Manche.search([("room_id", "=", salle.id), ("day", "<", jour)]).unlink()

    @api.model
    def _cron_replier_jeux(self):
        salles = self.env["bf.waiting.game.answer"].sudo().search([]).room_id
        salles |= self.env["bf.waiting.game.round"].sudo().search([]).room_id
        salles._replier_jeux()


def reste_ms(manche):
    """Le temps restant, mesuré sur l'heure NON tronquée : l'heure d'Odoo l'est
    à la seconde, et le téléphone croyait avoir jusqu'à une seconde de plus
    que le serveur."""
    return max(0, int((manche.closes_at - datetime.utcnow()).total_seconds() * 1000))


def duree_manche(media, manche):
    """La durée de la question, calculée comme l'écran la joue."""
    question = max(media.game_question_seconds or 15, 3)
    indices = len(manche.get("indices") or []) if manche.get("genre") == "devinette" else 0
    if indices:
        return max(question / indices, 3) * indices
    return question


def ouvrir_manche(media, rang, question_vue=None):
    """L'écran pose la manche `rang` du jeu : une manche ouverte de la même
    question est reprise (deux écrans dans la pièce), sinon une manche est
    créée. Les autres manches ouvertes ne sont PAS fermées.

    Rend une manche vide si le jeu ne se répond pas, ou si la question à ce
    rang n'est plus celle que l'écran affiche (le sondage a changé entre deux
    lectures de l'état).
    """
    Manche = media.env["bf.waiting.game.round"].sudo()
    if (media.media_type != "jeu" or not media.survey_id or not media._repond()
            or not media._diffusable() or not media._sondage_publiable(media.survey_id.sudo())):
        return Manche
    paires = media._questions_jouees()
    if not isinstance(rang, int) or isinstance(rang, bool) or not 0 <= rang < len(paires):
        return Manche
    question, manche = paires[rang]
    if question_vue is not None and question_vue != manche["question"]:
        return Manche
    salle = media.room_id
    # 🔴 Une ÉCRITURE sur la ligne de la salle, pas un simple `FOR UPDATE` :
    # Odoo lit en REPEATABLE READ, et le second écran, une fois le verrou
    # obtenu, ne voyait pas la manche créée par le premier (sa photo de la
    # base est plus ancienne) : trois manches de la même question, prouvé à
    # l'essai. Écrire une ligne qu'une autre transaction a modifiée depuis la
    # photo lève une erreur de sérialisation ; Odoo rejoue alors la requête,
    # qui voit la manche et la reprend.
    media.env.cr.execute("UPDATE bf_waiting_room SET write_date = write_date WHERE id = %s", [salle.id])
    maintenant = fields.Datetime.now()
    # La même question, ouverte OU close depuis moins d'une manche entière :
    # on la rend telle quelle. Un écran en retard qui pose une question qu'un
    # autre écran vient de révéler ne rouvre pas une manche où l'on répondrait
    # en ayant vu la réponse. Close, elle ne prend
    # plus de réponse, et l'écran révèle à son heure.
    recul = timedelta(seconds=duree_manche(media, manche) + (media.game_answer_seconds or 8))
    meme = Manche.search([("room_id", "=", salle.id), ("closes_at", ">", maintenant - recul),
                          ("media_id", "=", media.id), ("question_id", "=", question.id)], limit=1)
    if meme:
        return meme
    # Le repli ne doit jamais empêcher le jeu : une erreur s'y journalise.
    try:
        with media.env.cr.savepoint():
            salle._replier_jeux()
    except Exception:  # noqa: BLE001
        _logger.exception("Salle %s : repli des réponses du jeu en échec", salle.id)
    return Manche.create({
        "room_id": salle.id,
        "media_id": media.id,
        "question_id": question.id,
        "rank": rang,
        "opened_at": maintenant,
        "closes_at": maintenant + timedelta(seconds=duree_manche(media, manche)),
        "day": salle._maintenant().date(),
    })



def etat_billet(entree):
    """Ce que le billet voit du jeu : la manche ouverte la plus récente de sa
    salle, ou le résultat de la dernière à laquelle IL a répondu, et son score
    du jour. `jeu` dit si la salle a un jeu qui se répond : sans, le téléphone
    sonde lentement.

    🔴 Ni la bonne réponse ni l'explication tant que la manche est ouverte. Une
    visite close ne reçoit plus rien.
    """
    env = entree.env
    salle = entree.room_id
    etat = {"manche": None, "score": "", "jeu": False, "fin": entree.state not in ETATS_PRESENTS}
    if etat["fin"]:
        return etat
    etat["jeu"] = any(m.media_type == "jeu" and m._diffusable() and m._repond() for m in salle.media_ids)
    jour = salle._maintenant().date()
    maintenant = fields.Datetime.now()
    miennes = env["bf.waiting.game.answer"].sudo().search([("entry_id", "=", entree.id), ("day", "=", jour)])
    # 🔴 Seules les manches CLOSES comptent au score : la réponse à la manche
    # ouverte faisait monter le score (ou non) trois secondes plus tard, et le
    # téléphone lisait le verdict avant la fin, donc la bonne réponse d'un vrai
    # ou faux, qu'un second billet pouvait jouer.
    comptees = miennes.filtered(lambda r: r.scored and r.round_id.closes_at <= maintenant)
    if comptees:
        etat["score"] = env._("Score : %(bonnes)s sur %(jouees)s",
                              bonnes=len(comptees.filtered("is_correct")), jouees=len(comptees))
    Manche = env["bf.waiting.game.round"].sudo()
    manche = Manche.search([("room_id", "=", salle.id), ("day", "=", jour), ("closes_at", ">", maintenant)],
                           limit=1)
    if not manche:
        # La dernière manche close à laquelle ce billet a répondu, si elle est récente.
        recente = miennes.filtered(lambda r: r.round_id.closes_at > maintenant - timedelta(seconds=RESULTAT_S))
        manche = recente.round_id.sorted(lambda m: (m.closes_at, m.id), reverse=True)[:1]
    if not manche:
        return etat
    ouverte = manche._ouverte(maintenant)
    mienne = miennes.filtered(lambda r: r.question_id == manche.question_id)[:1]
    lang = env.context.get("lang")
    choix = manche._choix().with_context(lang=lang)
    rendu = manche.media_id._manche(manche.question_id.with_context(lang=lang), opinion=True) or {}
    bonnes = [rang for rang, c in enumerate(choix) if c.is_correct]
    corps = {
        "id": manche.id,
        "genre": rendu.get("genre", "quiz"),
        "question": rendu.get("question", ""),
        "choix": rendu.get("choix", []),
        "ouverte": ouverte,
        "reste_ms": reste_ms(manche) if ouverte else 0,
        "repondu": (list(choix).index(mienne.answer_id) if mienne and mienne.answer_id in choix else None),
    }
    if not ouverte:
        corps["bonne"] = bonnes
        corps["explication"] = rendu.get("explication", "")
        if bonnes:
            corps["juste"] = bool(mienne.is_correct)
        else:
            corps["repartition"] = manche._repartition()
    etat["manche"] = corps
    return etat
