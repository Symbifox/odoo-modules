"""Un nouvel épisode de balado se publie au babillard.

La carte est une publication « Musique » qui porte la RÉFÉRENCE de l'épisode :
« Écouter » le résout pour qui lit, et reprend là où la personne s'était
arrêtée. L'audience de la carte est celle du balado (toute la société, ou ses
groupes). Elle n'est publiée que si l'hôte du balado est de la rédaction du
babillard ; sinon elle attend en brouillon que la rédaction la publie. Un balado partagé à des personnes seulement ne publie rien : le
babillard n'a pas d'audience « personnes », et on ne l'élargit pas.
"""
from odoo import api, fields, models


class MediaPodcast(models.Model):
    _inherit = "bf.media.podcast"

    publier_babillard = fields.Boolean(
        "Announce new episodes on the noticeboard", default=True,
        help="Each new episode becomes a Music post, for the same audience as the podcast "
             "(the whole company, or its groups).")


class MediaPodcastEpisode(models.Model):
    _inherit = "bf.media.podcast.episode"

    @api.model_create_multi
    def create(self, vals_list):
        episodes = super().create(vals_list)
        episodes._annoncer_au_babillard()
        return episodes

    def _annoncer_au_babillard(self):
        Post = self.env["bf.babillard.post"]
        for episode in self:
            balado = episode.podcast_id
            if not balado.publier_babillard or not (balado.partage_societe or balado.group_ids):
                continue
            # Publier au babillard est le droit de la rédaction : l'épisode d'un
            # hôte qui ne l'a pas arrive en brouillon, et la rédaction décide.
            redacteur = balado.owner_id.has_group("bf_babillard.group_babillard_redacteur")
            Post._depuis_source(self._name, episode.id, {
                "state": "publie" if redacteur else "brouillon",
                "name": f"{balado.name} : {episode.name}"[:200],
                "type_publication": "musique",
                "piste_ref": {"source": "episode", "id": episode.id},
                "piste_titre": episode.name,
                "company_id": balado.company_id.id,
                "audience": "tous" if balado.partage_societe else "groupes",
                "group_ids": [(6, 0, [] if balado.partage_societe else balado.group_ids.ids)],
            })
