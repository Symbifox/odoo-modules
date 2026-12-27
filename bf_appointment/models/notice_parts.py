"""Les parties d'un avis scellé.

Une version d'avis (`privacy.notice.version`) n'a qu'un corps, scellé par une
empreinte. Le texte de l'invitation et celui de la page de refus ne sont donc
pas écrits dans le module : ils sont des PARTIES de ce corps, marquées par une
classe et une langue, et on les en extrait au moment de les montrer. La preuve
nomme la version, et la version rend le texte montré.

    <section class="bf-notice-invitation" lang="fr"> ... </section>
    <section class="bf-notice-invitation" lang="en"> ... </section>
    <section class="bf-notice-refusal" lang="fr"> ... </section>
    <section class="bf-notice-refusal" lang="en"> ... </section>

Tout le reste du corps est l'avis complet. `section`, `class` et `lang`
passent l'assainissement du champ (mesuré sur le banc le 2026-12-25) ; un
attribut `data-*` ne le passe pas, d'où la classe.

⚠️ Ce fichier est le jumeau de `bf_calendar_privacy/models/notice_parts.py`
(aucun des deux modules ne dépend de l'autre, et `privacy_consent`, sa vraie
place, est un module distinct). Les deux se changent ensemble.
"""

import re

from lxml import html as lxml_html
from markupsafe import Markup, escape

PART_INVITATION = "invitation"
PART_REFUSAL = "refusal"
PART_CLASSES = {
    PART_INVITATION: "bf-notice-invitation",
    PART_REFUSAL: "bf-notice-refusal",
}
# L'enveloppe du bloc dans un courriel est une <section> que l'envoi retrouve
# par une expression simple : le texte qu'on y met ne doit pas en contenir.
_SECTION_TAG = re.compile(r"<(/?)section\b", re.IGNORECASE)


def short_lang(lang):
    """`fr_CA`, `fr-CA`, `FR` : `fr`."""
    return re.split(r"[_-]", (lang or "").strip().lower())[0]


def notice_part(body, part, lang):
    """Le HTML intérieur d'une partie de l'avis, dans la langue demandée.

    Rend ``(html, langue)`` ou ``(False, False)``. Sans partie dans la langue
    demandée, la première partie trouvée sert : une personne informée dans
    l'autre langue vaut mieux qu'une personne qui ne l'est pas.
    """
    css = PART_CLASSES.get(part)
    if not body or not css:
        return False, False
    try:
        root = lxml_html.fragment_fromstring(str(body), create_parent="div")
    except Exception:  # un corps que lxml ne lit pas n'a pas de partie
        return False, False
    found = [
        el for el in root.iter()
        if isinstance(el.tag, str) and css in (el.get("class") or "").split()
    ]
    if not found:
        return False, False
    wanted = short_lang(lang)
    chosen = next((el for el in found if short_lang(el.get("lang")) == wanted), found[0])
    inner = str(escape(chosen.text or "")) + "".join(
        lxml_html.tostring(child, encoding="unicode") for child in chosen
    )
    inner = _SECTION_TAG.sub(r"<\1div", inner).strip()
    if not inner:
        return False, False
    return Markup(inner), short_lang(chosen.get("lang")) or wanted


def notice_has_parts(body, parts=(PART_INVITATION, PART_REFUSAL)):
    """Le corps porte-t-il toutes ces parties (dans une langue au moins) ?"""
    return all(notice_part(body, part, "")[0] for part in parts)
