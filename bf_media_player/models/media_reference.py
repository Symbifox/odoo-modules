"""Une piste désignée par sa SOURCE, jamais par son adresse.

L'adresse qu'on joue est propre à la personne : celle d'une piste Jellyfin est
signée pour l'usager qui l'a cherchée, celle d'une pièce jointe peut porter un
jeton d'accès. On ne la donne donc à personne d'autre. On donne une référence
(`{"source": "piece", "id": 42}`), et chacun la résout pour soi, sous ses
propres droits : ce qu'on ne peut pas ouvrir ne se résout pas.

Chaque pont ajoute sa source en définissant `_resoudre_<source>(ref, cache)`,
qui rend `{"titre", "url", "ref"}` (la référence réécrite, sans clé de trop) ou
lève : droits, élément disparu, forme fausse. `cache` vit le temps d'une
résolution, pour qu'un pont ne refasse pas la même requête 200 fois.
"""
import json
import re

from odoo import _, api, models
from odoo.exceptions import AccessError, MissingError, UserError, ValidationError

MAX_REFERENCES = 200
MAX_OCTETS_REFERENCE = 1024
SOURCE = re.compile(r"^[a-z]{1,20}$")
TYPES_ECOUTABLES = ("audio/", "video/")
REFUS = (AccessError, MissingError, UserError, ValidationError)


def entier_positif(valeur):
    """Un identifiant d'enregistrement : un vrai entier, pas un booléen ni un texte."""
    return isinstance(valeur, int) and not isinstance(valeur, bool) and valeur > 0


class MediaPlayerReference(models.AbstractModel):
    _name = "bf.media.player.reference"
    _description = "Media player track reference"

    @api.model
    def _forme_valable(self, ref):
        if not isinstance(ref, dict) or not isinstance(ref.get("source"), str):
            return False
        if not SOURCE.match(ref["source"]):
            return False
        try:
            return len(json.dumps(ref)) <= MAX_OCTETS_REFERENCE
        except (TypeError, ValueError):
            return False

    @api.model
    def _resoudre(self, references):
        """Une entrée par référence, dans le même ordre : la piste, ou `None`."""
        if not self.env.user._is_internal():
            raise AccessError(_("The media player is for employees."))
        if not isinstance(references, list):
            raise ValidationError(_("Expected a list of tracks."))
        if len(references) > MAX_REFERENCES:
            raise ValidationError(_("At most %s tracks at a time.", MAX_REFERENCES))
        cache = {}
        resultats = []
        for ref in references:
            piste = None
            if self._forme_valable(ref):
                resoudre = getattr(self, f"_resoudre_{ref['source']}", None)
                if resoudre:
                    try:
                        piste = resoudre(ref, cache)
                    except REFUS:
                        piste = None
            if piste and isinstance(piste.get("url"), str) and self._forme_valable(piste.get("ref")):
                resultat = {
                    "titre": str(piste.get("titre") or "")[:200],
                    "url": piste["url"],
                    "ref": piste["ref"],
                }
                # Une source qui garde la position (un épisode) dit où reprendre.
                reprise = piste.get("reprise")
                if isinstance(reprise, (int, float)) and not isinstance(reprise, bool) and reprise > 0:
                    resultat["reprise"] = float(reprise)
                resultats.append(resultat)
            else:
                resultats.append(None)
        return resultats

    @api.model
    def _resoudre_piece(self, ref, cache):
        """Une pièce jointe que la personne peut lire, de type son ou vidéo."""
        identifiant = ref.get("id")
        if not entier_positif(identifiant):
            raise ValidationError(_("Invalid attachment."))
        piece = self.env["ir.attachment"].browse(identifiant).exists()
        if not piece:
            raise MissingError(_("This file no longer exists."))
        # 🔴 La garde des pièces jointes (droits sur la fiche liée), pas les
        # règles d'enregistrement seules : c'est elle que /web/content applique.
        piece.check("read")
        valeurs = piece.sudo().read(["name", "mimetype"])[0]
        if not (valeurs["mimetype"] or "").startswith(TYPES_ECOUTABLES):
            raise ValidationError(_("This file is not audio or video."))
        return {
            "titre": valeurs["name"] or "",
            "url": f"/web/content/{piece.id}",
            "ref": {"source": "piece", "id": piece.id},
        }

    @api.model
    def _resoudre_episode(self, ref, cache):
        """Un épisode de balado que la personne peut écouter, et où elle en était."""
        identifiant = ref.get("id")
        if not entier_positif(identifiant):
            raise ValidationError(_("Invalid episode."))
        episode = self.env["bf.media.podcast.episode"].browse(identifiant).exists()
        if not episode:
            raise MissingError(_("This episode no longer exists."))
        episode.check_access("read")
        piece = episode._piece()
        if not piece or not (piece.mimetype or "").startswith(TYPES_ECOUTABLES):
            raise ValidationError(_("This episode has no audio file."))
        position = self.env["bf.media.position"].search(
            [("episode_id", "=", episode.id), ("user_id", "=", self.env.uid)], limit=1)
        return {
            "titre": f"{episode.podcast_id.name} — {episode.name}",
            # L'adresse du champ, pas celle de la pièce : /web/content y vérifie le droit de lire l'épisode.
            "url": f"/web/content/bf.media.podcast.episode/{episode.id}/fichier",
            "ref": {"source": "episode", "id": episode.id},
            "reprise": position.position if position and not position.fini else 0,
        }
