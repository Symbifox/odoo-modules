# -*- coding: utf-8 -*-
"""Un créneau de langue.

Odoo stocke le contenu traduit d'un billet en jsonb, une clé par langue. Ce
modèle en tient l'état de production, pas le texte : qui traduit, où ça en est,
combien de mots, et le slug figé au moment de la publication.

⚠️ Le créneau ``en_US`` est ignoré par construction. Sur cette instance, c'est
le créneau source : le site n'en sert jamais le contenu et l'éditeur le
réécrit à chaque sauvegarde. Le signaler comme défaut ferait perdre du temps
à chaque passe.
"""

import hashlib
import re

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError

# Le créneau source, que le site ne sert pas. Voir l'entête du module.
IGNORED_SLOTS = ("en_US",)

# Un créneau prêt à sortir. « Traduite » ne suffit pas : c'est la relecture qui
# engage. « Publiée » compte aussi, sans quoi une entrée déjà sortie ne
# repasserait plus sa propre garde.
READY_STATES = ("reviewed", "published")

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")

# L'empreinte de STRUCTURE d'un créneau : ce qui change le fond d'un article,
# pas sa formulation. Les blocs (titres, paragraphes, listes, tableaux,
# images, citations), le texte des titres, les liens, les images et les
# nombres. Une coquille corrigée ne la change pas ; un paragraphe, un chiffre,
# un lien ou un intertitre de plus la changent.
#
# ⚠️ Pas une date de modification : WPML marque « à mettre à jour » sur la date
# et ses usagers s'en plaignent en masse (faux positifs à chaque retouche).
# Un bloc compte s'il porte du texte : l'éditeur d'Odoo sème des `<p><br></p>`
# (dans la quasi-totalité des billets), et ajouter une ligne vide n'est pas un
# changement de fond. Une image ou un tableau comptent toujours.
_TEXT_BLOCK_RE = re.compile(
    r"<(h[1-6]|p|li|blockquote|pre)\b[^>]*>(.*?)</\1>", re.IGNORECASE | re.DOTALL,
)
_SOLID_BLOCK_RE = re.compile(r"<(table|tr|img|figure)\b[^>]*>", re.IGNORECASE)
_HEADING_RE = re.compile(r"<(h[1-6])\b[^>]*>(.*?)</\1>", re.IGNORECASE | re.DOTALL)
# `href` et `src` seuls : pas `data-original-src` (un recadrage d'image le
# change sans rien changer au fond).
_HREF_RE = re.compile(
    r"""(?<![\w-])(?:href|src)\s*=\s*["']([^"']+)["']""", re.IGNORECASE,
)
_NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)*")


def text_from_html(html):
    """Extraire le texte lisible d'un fragment HTML."""
    if not html:
        return ""
    text = _TAG_RE.sub(" ", html)
    for entity, char in (
        ("&nbsp;", " "), ("&amp;", "&"), ("&lt;", "<"),
        ("&gt;", ">"), ("&quot;", '"'), ("&#39;", "'"),
    ):
        text = text.replace(entity, char)
    return _WS_RE.sub(" ", text).strip()


def structure_fingerprint(html):
    """L'empreinte de structure d'un fragment HTML. Vide pour un créneau vide.

    Les titres et les nombres se lisent pour eux-mêmes ; les liens se
    comparent sans leur ancre ni leur langue de chemin (« /fr/ », « /en/ ») :
    le créneau anglais d'un lien interne pointe ailleurs que le français, et
    ce n'est pas un changement de fond.
    """
    if not html or not text_from_html(html):
        return False
    blocs = [
        m.group(1).lower() for m in _TEXT_BLOCK_RE.finditer(html)
        if text_from_html(m.group(2))
    ] + [m.group(1).lower() for m in _SOLID_BLOCK_RE.finditer(html)]
    # Un titre vide (`<h2><br></h2>`, que l'éditeur sème et que la réparation
    # mécanique retire) n'est pas du fond : il ne compte pas.
    titres = [
        t for t in (
            text_from_html(m.group(2)).lower() for m in _HEADING_RE.finditer(html)
        ) if t
    ]
    liens = sorted(
        re.sub(r"^/[a-z]{2}(?:_[A-Z]{2})?/", "/", url.split("#")[0])
        for url in _HREF_RE.findall(html)
    )
    # Les nombres du texte seul : ceux des attributs (largeurs, identifiants)
    # bougent sans que le fond bouge.
    nombres = _NUMBER_RE.findall(text_from_html(html))
    brut = "\x1f".join([
        " ".join(blocs), "|".join(titres), "|".join(liens), " ".join(nombres),
    ])
    return hashlib.sha1(brut.encode("utf-8")).hexdigest()


def text_fingerprint(html):
    """L'empreinte du TEXTE lui-même, espaces normalisés. Sert à l'approbation :
    on approuve un texte, et « nous recommandons » devenu « nous déconseillons »
    ne change aucune structure. Une coquille la change aussi, et c'est assumé :
    le relecteur ré-approuve d'un clic."""
    texte = text_from_html(html)
    if not texte:
        return False
    return hashlib.sha1(texte.encode("utf-8")).hexdigest()


class EditorialVersion(models.Model):
    _name = "bf.editorial.version"
    _description = "Language slot"
    _order = "entry_id, is_source desc, id"

    entry_id = fields.Many2one(
        "bf.editorial.entry", string="Entry", required=True,
        ondelete="cascade", index=True,
    )
    lang_id = fields.Many2one(
        "res.lang", string="Language", required=True, ondelete="restrict",
    )
    lang_code = fields.Char(related="lang_id.code", store=True, readonly=True)
    is_source = fields.Boolean(
        string="Source language",
        help="The language the article is written in. The others are "
             "translations of it.",
    )
    state = fields.Selection(
        [
            ("todo", "To translate"),
            ("translated", "Translated"),
            ("reviewed", "Reviewed"),
            ("published", "Published"),
        ],
        string="State", default="todo", required=True,
    )
    translator_id = fields.Many2one("res.users", string="Translator")
    translated_date = fields.Date(string="Translated on")
    word_count = fields.Integer(string="Words", readonly=True)
    slug = fields.Char(
        string="Frozen slug", readonly=True,
        help="Captured at publication. A title change would otherwise "
             "break the link between visits and the article.",
    )
    qa_state = fields.Selection(
        [("todo", "To run"), ("clean", "Clean"), ("findings", "Findings")],
        string="QA", default="todo",
    )
    qa_findings = fields.Text(string="Findings", readonly=True)

    # --- version sœur ------------------------------------------------------
    structure_fingerprint = fields.Char(
        string="Structure fingerprint", readonly=True, copy=False,
        help="Fingerprint of this slot's structure, refreshed with the "
             "word count.",
    )
    text_fingerprint = fields.Char(
        string="Text fingerprint", readonly=True, copy=False,
        help="Fingerprint of this slot's text, refreshed with the word "
             "count. The reviewer's approval is checked against it.",
    )
    reviewed_fingerprint = fields.Char(
        string="Source at review", readonly=True, copy=False,
        help="Structure fingerprint of the source slot when this slot was "
             "reviewed. When the source moves on substance, this slot no "
             "longer counts as reviewed.",
    )
    source_changed = fields.Boolean(
        string="Source changed since review",
        compute="_compute_source_changed", store=True,
        help="The source slot changed on substance (a paragraph, a "
             "heading, a number, a link) after this slot was reviewed. A "
             "rewording does not count. The slot must be reviewed again.",
    )

    _sql_constraints = [
        (
            "lang_unique_per_entry",
            "UNIQUE(entry_id, lang_id)",
            "An entry can only carry one slot per language.",
        ),
    ]

    @api.constrains("is_source")
    def _check_single_source(self):
        for version in self.filtered("is_source"):
            others = self.search_count([
                ("entry_id", "=", version.entry_id.id),
                ("is_source", "=", True),
                ("id", "!=", version.id),
            ])
            if others:
                raise ValidationError(_(
                    "An entry can only have one source language."
                ))

    @api.depends(
        "is_source", "state", "reviewed_fingerprint",
        "entry_id.version_ids.is_source",
        "entry_id.version_ids.structure_fingerprint",
    )
    def _compute_source_changed(self):
        for version in self:
            if version.is_source or version.state != "reviewed":
                # Un créneau publié est sorti : son retard sur la source se
                # règle par une nouvelle relecture, pas par la garde.
                version.source_changed = False
                continue
            source = version.entry_id.version_ids.filtered("is_source")[:1]
            version.source_changed = bool(
                version.reviewed_fingerprint
                and source.structure_fingerprint
                and source.structure_fingerprint != version.reviewed_fingerprint
            )

    def _source_fingerprint(self):
        self.ensure_one()
        source = self.entry_id.version_ids.filtered("is_source")[:1]
        return source.structure_fingerprint or False

    @api.model_create_multi
    def create(self, vals_list):
        versions = super().create(vals_list)
        for version in versions.filtered(lambda v: v.state == "reviewed"):
            version.reviewed_fingerprint = version._source_fingerprint()
        return versions

    def write(self, vals):
        """Figer l'empreinte de la source au moment où le créneau est relu."""
        result = super().write(vals)
        if vals.get("state") == "reviewed":
            for version in self:
                version.reviewed_fingerprint = version._source_fingerprint()
        return result

    def action_mark_reviewed(self):
        """Relire de nouveau un créneau dont la source a changé."""
        self.write({"state": "reviewed"})
        return True

    def _post_content(self):
        """Le contenu du billet dans la langue de ce créneau.

        ⚠️ Lecture avec un contexte de langue EXPLICITE. Ne jamais écrire par
        cette voie : un ``write`` ORM dans un contexte étranger écrase le
        créneau source.
        """
        self.ensure_one()
        post = self.entry_id.post_id
        if not post or not self.lang_code:
            return ""
        record = post.with_context(lang=self.lang_code)
        return record.content or ""

    @api.model
    def _sync_from_post(self, entry):
        """Créer ou rafraîchir les créneaux à partir du billet lié."""
        if not entry.post_id:
            return self.browse()

        langs = entry.calendar_id._required_langs() if entry.calendar_id else None
        if not langs:
            langs = self.env["res.lang"].search([("active", "=", True)])
        langs = langs.filtered(lambda lang: lang.code not in IGNORED_SLOTS)

        # La langue source : celle du site du calendrier, sinon celle du site du
        # billet, sinon celle de la société. Sans source, les mots valent 0, et
        # l'approbation comme la dérogation ne se périmeraient jamais (cas d'un
        # calendrier sans site).
        default_lang = (
            entry.calendar_id.website_id.default_lang_id
            or entry.post_id.website_id.default_lang_id
            or self.env["res.lang"]._lang_get(
                (entry.company_id or self.env.company).partner_id.lang
                or self.env.lang or "en_US"
            )
        )

        result = self.browse()
        for lang in langs:
            version = self.search([
                ("entry_id", "=", entry.id), ("lang_id", "=", lang.id),
            ], limit=1)
            content = entry.post_id.with_context(lang=lang.code).content or ""
            words = len(text_from_html(content).split())
            values = {
                "word_count": words,
                "structure_fingerprint": structure_fingerprint(content),
                "text_fingerprint": text_fingerprint(content),
            }
            if not version:
                values.update({
                    "entry_id": entry.id,
                    "lang_id": lang.id,
                    "is_source": bool(default_lang and lang == default_lang),
                    "state": "published" if entry.post_id.is_published else "todo",
                })
                version = self.create(values)
            else:
                # N'écrire que ce qui change : une écriture identique relance
                # quand même le calcul de l'étape, et effacerait une étape
                # posée à la main à chaque enregistrement du billet.
                changes = {k: v for k, v in values.items() if version[k] != v}
                if changes:
                    version.write(changes)
            result |= version
        # Des créneaux sans source (nés avant qu'une langue source soit connue) :
        # désigner celui de la langue par défaut, sinon le premier.
        if result and not entry.version_ids.filtered("is_source"):
            source = result.filtered(lambda v: v.lang_id == default_lang)[:1] or result[:1]
            source.is_source = True
        return result

    def action_freeze_slug(self):
        """Figer le slug public de ce créneau."""
        for version in self:
            post = version.entry_id.post_id
            if not post:
                continue
            record = post.with_context(lang=version.lang_code)
            version.slug = record.website_url or False
        return True
