# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
"""18.0.1.1.0: the receipt email answers an English-speaking donor in English.

The template belongs to ``donation_base`` and is ``noupdate``: a ``-u`` never
reloads it from data/mail_template.xml, so existing databases get the new
subject and body here. Only a template that still carries the French text this
module delivered (18.0.1.0.2 to 18.0.1.0.6) is replaced; a template the charity
rewrote by hand is left alone and said so in the log.

The comparison is made on the TEXT of the body, whitespace folded: Odoo stores
a sanitized body (``<t/>`` for ``<t></t>``, comments dropped), never the bytes
of the data file, so a raw comparison would take the delivered body for a
hand edit.
"""
import logging
import re
from pathlib import Path

from lxml import etree, html

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

XMLID = "donation_base.tax_receipt_email_template"
FR_SUBJECT = "{{ object.company_id.name }} — Reçu officiel {{ object.number or '' }}"
FR_TEXT = (
    "Bonjour Donateur, Merci sincèrement de votre don. Vous trouverez ci-joint "
    "votre reçu officiel aux fins de l'impôt sur le revenu no REÇU-AAAA-NNNNN, "
    "d'un montant admissible de 0,00 $, émis par l'organisme. --"
)


def _texte(corps):
    if not corps:
        return ""
    try:
        racine = html.fragment_fromstring(corps, create_parent="div")
    except (etree.ParserError, ValueError):
        return re.sub(r"\s+", " ", corps).strip()
    return re.sub(r"\s+", " ", racine.text_content()).strip()


def _livre():
    """Subject and body as data/mail_template.xml delivers them now."""
    chemin = Path(__file__).resolve().parents[2] / "data" / "mail_template.xml"
    rec = etree.parse(str(chemin)).find(f".//record[@id='{XMLID}']")
    champs = {f.get("name"): f for f in rec.iter("field")}
    corps = "".join(
        etree.tostring(n, method="html", encoding="unicode") for n in champs["body_html"]
    )
    return champs["subject"].text.strip(), corps


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    # The module's screens now have an English source and their French in
    # i18n/fr_CA.po. An upgrade never overwrites a translation already stored:
    # reload the catalogue, overwriting, for every installed language.
    langs = [code for code, _label in env["res.lang"].get_installed() if code != "en_US"]
    if langs:
        env["ir.module.module"]._load_module_terms(["bf_receipt_ca"], langs, overwrite=True)
    _bascule_du_courriel(env)


def _bascule_du_courriel(env):
    cr = env.cr
    tmpl = env.ref(XMLID, raise_if_not_found=False)
    if not tmpl:
        return
    cr.execute("SELECT subject, body_html FROM mail_template WHERE id = %s", [tmpl.id])
    sujets, corps_ = cr.fetchone()
    sujets, corps_ = sujets or {}, corps_ or {}
    sujet = sujets.get("en_US")
    # EVERY language key must still hold the shipped text. With en_US active, an
    # edit made from a fr_CA screen only writes the fr_CA key: comparing en_US
    # alone would take an edited template for an untouched one, and the UPDATE
    # below would then drop that edit.
    langues = set(sujets) | set(corps_)
    retouche = (
        not langues
        or any((sujets.get(k) or "").strip() != FR_SUBJECT for k in langues)
        or any(_texte(corps_.get(k)) != FR_TEXT for k in langues)
    )
    if retouche:
        _logger.warning(
            "bf_receipt_ca: receipt email template %s was edited by hand; "
            "left as is (no English branch). Subject: %r",
            tmpl.id, sujet,
        )
        return
    nouveau_sujet, nouveau_corps = _livre()
    # Written in the source language, then every other key dropped: the two
    # branches live in the source text, a per-language value would hide one.
    tmpl.with_context(lang="en_US").write(
        {"subject": nouveau_sujet, "body_html": nouveau_corps}
    )
    cr.execute(
        """UPDATE mail_template
              SET subject = jsonb_build_object('en_US', subject->'en_US'),
                  body_html = jsonb_build_object('en_US', body_html->'en_US')
            WHERE id = %s""",
        [tmpl.id],
    )
    tmpl.invalidate_recordset(["subject", "body_html"])
    _logger.info("bf_receipt_ca: receipt email template %s now answers in English too", tmpl.id)
