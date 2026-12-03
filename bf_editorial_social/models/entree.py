# -*- coding: utf-8 -*-
"""Ce que la diffusion ajoute à l'entrée éditoriale."""

import json
import re
from urllib.parse import urlparse

from markupsafe import Markup

from odoo import _, api, fields, models

# Où chaque réseau replie un texte long derrière « voir plus ». Mesuré sur le
# fil de LinkedIn (bureau, décembre 2026) : environ trois lignes, soit ~210
# caractères. Mastodon et Bluesky montrent tout le texte (leur plafond est
# celui du canal). C'est un ordre de grandeur, pas un contrat du réseau.
FOLD_CHARS = {"linkedin": 210}

_URL_CSS_RE = re.compile(r"url\(['\"]?([^'\")]+)['\"]?\)")


class EditorialEntry(models.Model):
    _inherit = "bf.editorial.entry"

    blurb_ids = fields.One2many("bf.editorial.blurb", "entry_id", string="Blurbs")
    social_post_ids = fields.One2many(
        "bf.social.post", "entry_id", string="Social posts",
    )
    social_post_count = fields.Integer(
        string="Publications", compute="_compute_social_post_count",
    )
    # Calcul SÉPARÉ du compteur : Odoo avertit à chaque chargement du registre
    # quand une même méthode calcule des champs de « store » différents.
    last_social_date = fields.Datetime(
        string="Last published", compute="_compute_last_social_date", store=True,
    )
    social_preview_html = fields.Html(
        string="Social preview", compute="_compute_social_preview",
        sanitize=False,
        help="Each blurb as its network will show it: the text up to the "
             "\"see more\" fold, then the link card (Open Graph image, "
             "title, domain).",
    )

    # --- aperçu des cartes sociales ---------------------------------------
    def _og_image_url(self, lang_code, base):
        """L'image Open Graph du billet, en adresse absolue. Sinon la
        couverture du billet, que le site sert à défaut."""
        self.ensure_one()
        billet = self.post_id.with_context(lang=lang_code) if self.post_id else None
        if not billet:
            return False
        url = getattr(billet, "website_meta_og_img", False) or False
        if not url:
            try:
                couverture = json.loads(billet.cover_properties or "{}")
            except ValueError:
                couverture = {}
            trouve = _URL_CSS_RE.search(couverture.get("background-image") or "")
            url = trouve.group(1) if trouve else False
        if url and url.startswith("//"):
            url = "https:" + url
        elif url and url.startswith("/") and base:
            url = base + url
        # Une image servie par un tiers ne se charge pas dans le backend : ce
        # serait annoncer l'adresse de qui relit à ce tiers.
        if url and base and urlparse(url).netloc != urlparse(base).netloc:
            return False
        return url

    def _og_title(self, lang_code):
        self.ensure_one()
        billet = self.post_id.with_context(lang=lang_code)
        return (getattr(billet, "website_meta_title", False) or billet.name or "")

    @api.depends("blurb_ids.body", "blurb_ids.hashtags", "blurb_ids.channel_id",
                 "post_id")
    @api.depends_context("lang")
    def _compute_social_preview(self):
        for entree in self:
            if not entree.blurb_ids:
                entree.social_preview_html = Markup(
                    '<p class="text-muted">%s</p>'
                ) % _("No blurb yet: write one in the Publishing tab.")
                continue
            cartes = [entree._preview_card(b) for b in entree.blurb_ids]
            entree.social_preview_html = Markup(
                '<div class="d-flex flex-wrap gap-3">%s</div>'
            ) % Markup("").join(cartes)

    def _preview_card(self, blurb):
        self.ensure_one()
        reseau = blurb.channel_id.network or ""
        code = blurb.lang_id.code or self.env.lang
        url = blurb.article_url or ""
        base = "{0.scheme}://{0.netloc}".format(urlparse(url)) if url else ""
        texte = blurb.body or ""
        if blurb.hashtags:
            texte = "%s\n%s" % (texte, blurb.hashtags)
        if url and blurb._link_goes_in_body():
            texte = "%s\n%s" % (texte, url)
        pli = FOLD_CHARS.get(reseau)
        replie = bool(pli and len(texte) > pli)
        visible = texte[:pli].rstrip() + "…" if replie else texte
        corps = Markup("<br/>").join(visible.split("\n"))
        if replie:
            corps += Markup(' <span class="text-muted">%s</span>') % _("see more")
        carte_lien = Markup("")
        if self.post_id and url:
            image = self._og_image_url(code, base)
            carte_lien = Markup(
                '<div class="border rounded mt-2 overflow-hidden">'
                '%s<div class="p-2"><div class="fw-bold small">%s</div>'
                '<div class="text-muted small">%s</div></div></div>'
            ) % (
                Markup('<img src="%s" alt="" class="img-fluid w-100" '
                       'style="max-height:160px;object-fit:cover"/>') % image
                if image else Markup(
                    '<div class="bg-light text-danger small p-2">%s</div>'
                ) % _("No Open Graph image: the card will show without a picture."),
                self._og_title(code),
                urlparse(url).netloc,
            )
        alerte = Markup("")
        if blurb.over_limit:
            alerte = Markup('<div class="text-danger small mt-1">%s</div>') % _(
                "%s characters too long for this network.",
                blurb.body_length - blurb.channel_id.body_limit,
            )
        return Markup(
            '<div class="card" style="width:22rem">'
            '<div class="card-header small"><strong>%s</strong> · %s · %s</div>'
            '<div class="card-body small">%s%s%s</div></div>'
        ) % (
            dict(blurb.channel_id._fields["network"]._description_selection(self.env)).get(reseau, reseau),
            blurb.channel_id.name, blurb.variant or "",
            corps, carte_lien, alerte,
        )

    @api.depends("social_post_ids.state")
    def _compute_social_post_count(self):
        for e in self:
            e.social_post_count = len(
                e.social_post_ids.filtered(lambda p: p.state == "sent"))

    @api.depends("social_post_ids.state", "social_post_ids.published_datetime")
    def _compute_last_social_date(self):
        for e in self:
            dates = e.social_post_ids.filtered(
                lambda p: p.state == "sent").mapped("published_datetime")
            e.last_social_date = max(dates) if dates else False

    def action_view_social_posts(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Publications"),
            "res_model": "bf.social.post",
            "view_mode": "list,form",
            "domain": [("entry_id", "=", self.id)],
            "context": {"default_entry_id": self.id},
        }
