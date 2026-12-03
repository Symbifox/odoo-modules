# -*- coding: utf-8 -*-
"""Le lien de retour depuis un billet vers son entrée éditoriale."""

from odoo import _, api, fields, models


class BlogPost(models.Model):
    _inherit = "blog.post"

    editorial_entry_ids = fields.One2many(
        "bf.editorial.entry", "post_id", string="Editorial entries",
    )
    editorial_entry_count = fields.Integer(
        string="Entries", compute="_compute_editorial_entry_count",
    )

    @api.depends("editorial_entry_ids")
    def _compute_editorial_entry_count(self):
        for post in self:
            post.editorial_entry_count = len(post.editorial_entry_ids)

    def action_open_editorial_entry(self):
        self.ensure_one()
        entry = self.editorial_entry_ids[:1]
        if entry:
            return {
                "type": "ir.actions.act_window",
                "res_model": "bf.editorial.entry",
                "res_id": entry.id,
                "view_mode": "form",
            }
        return {
            "type": "ir.actions.act_window",
            "name": _("New editorial entry"),
            "res_model": "bf.editorial.entry",
            "view_mode": "form",
            "context": {
                "default_post_id": self.id,
                "default_name": self.name,
                "default_kind": "blog",
            },
        }

    def write(self, vals):
        """Une écriture humaine sur le contenu invalide la QA.

        L'éditeur de site peut propager une chaîne d'une langue dans le créneau
        d'une autre. Une QA passée avant cette écriture ne dit donc plus rien
        de l'état actuel : on la remet à « à passer » plutôt que de la laisser
        afficher un vert périmé.
        """
        result = super().write(vals)
        # ⚠️ sudo (l'uid reste, pour la trace) : un éditeur du site sans groupe
        # éditorial ne lit pas les entrées, et la simple
        # lecture du lien levait une AccessError sur son bouton « Publier ».
        posts = self.sudo()
        if (vals.get("is_published") or vals.get("website_published")) and not \
                self.env.context.get("bf_editorial_publishing"):
            # Publié depuis le blogue, sans passer par l'atelier : l'atelier en
            # prend acte au lieu d'ignorer la sortie : sans quoi un article en
            # ligne passait encore pour « à publier ». Une date de
            # publication FUTURE est la planification native d'Odoo : le billet
            # n'est pas encore visible, le travail planifié le constatera.
            posts.filtered("is_published").mapped(
                "editorial_entry_ids"
            )._record_outside_publication_due()
        if "content" in vals:
            # Les mots et les empreintes de chaque créneau suivent le billet :
            # c'est d'eux que le chemin, l'approbation et la version sœur
            # tiennent leur état. Lecture seule du billet, jamais d'écriture.
            for entry in posts.mapped("editorial_entry_ids"):
                self.env["bf.editorial.version"].sudo()._sync_from_post(entry)
        if "content" in vals or "name" in vals:
            entries = posts.mapped("editorial_entry_ids").filtered(
                lambda e: e.qa_state != "todo"
            )
            if entries:
                entries.write({"qa_state": "todo"})
                for entry in entries:
                    entry.message_post(body=_(
                        "The post content has changed: the editorial QA "
                        "needs to be run again."
                    ))
        return result
