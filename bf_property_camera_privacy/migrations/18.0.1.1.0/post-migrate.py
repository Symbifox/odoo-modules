"""18.0.1.1.0 : l'avis et le résumé nomment les aires communes.

Ces textes sont en `noupdate` : une montée ne les réécrit pas. Ce script les
remplace par ceux du fichier de données, mais SEULEMENT là où ils sont encore,
en entier, ceux de la 18.0.1.0.0 (`textes_18_0_1_0_0.json`, comparés sans
balises ni blancs). Un texte retouché, même d'un mot, n'est pas touché : le
journal le dit, et c'est à l'organisation de l'ajuster. Un texte déjà neuf est
laissé, sans avertissement : le script se rejoue sans dommage.

Le résumé est traduit par termes. Il n'est réécrit que si CHAQUE langue est
encore celle de la 18.0.1.0.0 : la source (et le français) contre le texte
d'origine, l'anglais contre la traduction d'origine du catalogue. Il est alors
retraduit terme par terme depuis le catalogue du module, comme à une
installation neuve. Le rechargement des catalogues ne le ferait pas : sans
écraser, il garde une langue qui a déjà une valeur, et le terme neuf y
resterait en français.
"""
import json
import logging
import os
import re

from lxml import etree

from odoo import SUPERUSER_ID, api
from odoo.tools.misc import file_open, file_path
from odoo.tools.translate import PoFileReader, xml_translate

_logger = logging.getLogger(__name__)

DATA = "bf_property_camera_privacy/data/privacy_purpose_data.xml"
with open(os.path.join(os.path.dirname(__file__), "textes_18_0_1_0_0.json"),
          encoding="utf-8") as _f:
    OLD = json.load(_f)


def plain(html):
    text = re.sub(r"<[^>]+>", " ", html or "")
    for ent, ch in (("&#39;", "'"), ("&apos;", "'"), ("&amp;", "&"), ("&nbsp;", " ")):
        text = text.replace(ent, ch)
    return " ".join(text.split())


def new_values():
    tree = etree.parse(file_path(DATA))
    out = {}
    for rec in tree.iter("record"):
        for fld in rec.iter("field"):
            name = fld.get("name")
            if name in ("body_fr", "body_en", "plain_language_summary"):
                out[(rec.get("id"), name)] = (fld.text or "").strip()
    return out


def catalogue(lang):
    """Les termes traduits du module dans cette langue, ou None sans fichier."""
    for name in (lang, lang.split("_")[0]):
        try:
            with file_open("bf_property_camera_privacy/i18n/%s.po" % name, "rb") as f:
                return {e["src"]: e["value"] for e in PoFileReader(f) if e.get("value")}
        except FileNotFoundError:
            continue
    return None


def is_source_lang(lang):
    # La source (en_US) EST le français : le module est écrit en français.
    return lang == "en_US" or lang.startswith("fr")


def migrate_notice(env, new):
    notice = env.ref("bf_property_camera_privacy.notice_property_video_surveillance",
                     raise_if_not_found=False)
    if not notice:
        return
    rewritten = False
    for fname, old in (("body_fr", OLD["OLD_BODY_FR"]), ("body_en", OLD["OLD_BODY_EN"])):
        target = new[("notice_property_video_surveillance", fname)]
        current = plain(notice[fname])
        if current == plain(target):
            continue
        if current == old:
            notice.write({fname: target})
            rewritten = True
            _logger.info("Avis de vidéosurveillance : %s réécrit (aires communes).", fname)
        else:
            _logger.warning("Avis de vidéosurveillance : %s retouché ou vide, laissé tel "
                            "quel ; à ajuster pour nommer les aires communes.", fname)
    if rewritten and "current_version_id" in notice._fields and notice.current_version_id:
        _logger.warning("Avis de vidéosurveillance : sa version publiée (%s) garde l'ancien "
                        "texte ; créez-en une nouvelle pour servir le neuf.",
                        notice.current_version_id.display_name)


def migrate_summary(env, new):
    purpose = env.ref("bf_property_camera_privacy.purpose_property_video_surveillance",
                      raise_if_not_found=False)
    if not purpose:
        return
    cr = env.cr
    cr.execute("SELECT plain_language_summary FROM privacy_purpose WHERE id = %s",
               (purpose.id,))
    values = cr.fetchone()[0] or {}
    if not values:
        _logger.warning("Finalité de vidéosurveillance : résumé vide, laissé tel quel.")
        return
    summary = new[("purpose_property_video_surveillance", "plain_language_summary")]
    target, state = {}, set()
    for lang, value in values.items():
        if is_source_lang(lang):
            old, translated = OLD["OLD_SUMMARY_FR"], summary
        else:
            terms = catalogue(lang)
            if terms is None or not lang.startswith("en"):
                state.add("inconnu")
                continue
            old = OLD["OLD_SUMMARY_EN"]
            translated = xml_translate(lambda term: terms.get(term, term), summary)
        current = plain(value)
        target[lang] = translated
        state.add("ancien" if current == old else
                  "neuf" if current == plain(translated) else "retouché")
    if state == {"neuf"}:
        return
    if state != {"ancien"} and state != {"ancien", "neuf"}:
        _logger.warning("Finalité de vidéosurveillance : résumé retouché dans au moins une "
                        "langue (%s), laissé tel quel ; à ajuster pour nommer les aires "
                        "communes.", ", ".join(sorted(values)))
        return
    cr.execute("UPDATE privacy_purpose SET plain_language_summary = %s::jsonb, "
               "write_date = now() at time zone 'UTC', write_uid = %s WHERE id = %s",
               (json.dumps(target), SUPERUSER_ID, purpose.id))
    purpose.invalidate_recordset(["plain_language_summary"])
    _logger.info("Finalité de vidéosurveillance : résumé réécrit (%s).",
                 ", ".join(sorted(target)))


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    new = new_values()
    migrate_notice(env, new)
    migrate_summary(env, new)
