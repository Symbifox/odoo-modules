"""18.0.1.1.0 : corrections de la vérification des faits.

La banque est `noupdate` : une montée crée les questions NEUVES, mais ne touche
pas celles déjà livrées. Celles que la vérification a corrigées le sont ici,
une à une, et SEULEMENT si la base porte encore le texte livré : une salle qui
a réécrit ou retiré une question la garde telle quelle.
"""
import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)
MOD = "bf_waiting_room_survey"

# (identifiant, champ, (ancien fr, nouveau fr), (ancien en, nouveau en)) ;
# None : la langue ne change pas.
TEXTES = [
    ("q04", "title",
     ("Combien d'os compte le squelette d'un adulte ?", "Combien d'os compte habituellement le squelette d'un adulte ?"),
     ("How many bones are in an adult skeleton?", "How many bones does an adult skeleton usually have?")),
    ("v05", "title",
     ("Au niveau de la mer, l'eau bout à 100 °C.", "Au niveau de la mer, l'eau pure bout à environ 100\u00a0°C."),
     ("At sea level, water boils at 100 °C.", "At sea level, pure water boils at about 100 °C.")),
    ("d01", "waiting_hints",
     ("J'ai des aiguilles, mais je ne couds pas.\nJe reste accrochée au mur.\nJe vous donne l'heure.",
      "J'ai des aiguilles, mais je ne couds pas.\nOn m'accroche au mur.\nJe vous donne l'heure."),
     None),
    ("d03", "waiting_hints",
     ("Plus je sèche, plus je suis mouillée.\nOn me prend en sortant du bain.",
      "On me suspend souvent à un crochet.\nPlus je sèche, plus je suis mouillée.\nOn me prend en sortant du bain."),
     ("The more I dry, the wetter I get.\nYou reach for me after a bath.",
      "I often hang on a hook.\nThe more I dry, the wetter I get.\nYou reach for me after a bath.")),
    ("d01_r2", "value", None, ("A pine tree", "A fir tree")),
]
# Paragraphe d'explication (traduit terme à terme).
EXPLICATIONS = [
    ("q02",
     ("La reine Victoria l'a choisie en 1857, et elle l'est restée à la Confédération, en 1867.",
      ("La reine Victoria l'a choisie en 1857 comme capitale de la Province du Canada ; "
       "elle l'est restée à la Confédération, en 1867.")),
     ("Queen Victoria chose it in 1857, and it stayed the capital at Confederation in 1867.",
      ("Queen Victoria chose it in 1857 as capital of the Province of Canada, "
       "and it stayed the capital at Confederation in 1867."))),
]
# Ordre d'affichage des choix (12 quiz sur 15 avaient leur bonne réponse en B).
ORDRE = {
    "q02": [1, 3, 4, 2], "q03": [2, 1, 3, 4], "q06": [1, 3, 2, 4],
    "q10": [2, 1, 3, 4], "q12": [1, 3, 2, 4], "q14": [2, 1, 3, 4],
}


def _src(rec, champ):
    return rec.with_context(lang="en_US")[champ] or ""


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    if not env.ref(f"{MOD}.banque_jeux", raise_if_not_found=False):
        return
    langues = set(env["res.lang"].search([]).mapped("code"))
    faits = gardes = 0
    for xid, champ, fr, en in TEXTES:
        rec = env.ref(f"{MOD}.{xid}", raise_if_not_found=False)
        if not rec:
            continue
        if fr:
            if _src(rec, champ) != fr[0]:
                gardes += 1
                _logger.info("%s.%s : réécrit par la salle, gardé", xid, champ)
                continue
            rec.with_context(lang="en_US").write({champ: fr[1]})
            if "fr_CA" in langues and rec.with_context(lang="fr_CA")[champ] == fr[0]:
                rec.update_field_translations(champ, {"fr_CA": fr[1]})
        if en and "en_CA" in langues and rec.with_context(lang="en_CA")[champ] == en[0]:
            rec.update_field_translations(champ, {"en_CA": en[1]})
        faits += 1
    for xid, fr, en in EXPLICATIONS:
        rec = env.ref(f"{MOD}.{xid}", raise_if_not_found=False)
        if not rec:
            continue
        if _src(rec, "description") != f"<p>{fr[0]}</p>":
            gardes += 1
            _logger.info("%s.description : réécrite par la salle, gardée", xid)
            continue
        # Écrire la source efface la traduction du terme disparu : on la repose ensuite.
        rec.with_context(lang="en_US").write({"description": f"<p>{fr[1]}</p>"})
        if "en_CA" in langues:
            rec.update_field_translations("description", {"en_CA": {fr[1]: en[1]}})
        faits += 1
    for qid, ordre in ORDRE.items():
        choix = [env.ref(f"{MOD}.{qid}_r{rang}", raise_if_not_found=False) for rang in range(1, 5)]
        if not all(choix) or [c.sequence for c in choix] != [1, 2, 3, 4]:
            gardes += 1
            continue
        for position, rang in enumerate(ordre, start=1):
            choix[rang - 1].sequence = position
        faits += 1
    _logger.info("banque de la salle d'attente : %d correction(s) posée(s), %d gardée(s) telle(s) quelle(s)",
                 faits, gardes)
