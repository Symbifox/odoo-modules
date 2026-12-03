"""18.0.1.1.0, étape `post` : protéger les retouches AVANT le catalogue.

Odoo charge le catalogue du module juste APRÈS `post`, avant `end` : une valeur
`noupdate` retouchée à la main qui n'a pas de clé dans une langue installée (retouche
faite dans une interface anglaise, ou colonne qui devient traduisible) y recevrait le
français LIVRÉ, qui la masquerait. On y recopie la retouche ici; le catalogue ne
remplace jamais une clé existante d'un enregistrement `noupdate`.

L'anglais livré n'est pas une retouche : un enregistrement supprimé chez un locataire
est recréé par la montée depuis le fichier de données, déjà en anglais.
"""

import logging
import re

from lxml import etree

from odoo import SUPERUSER_ID, api
from odoo.tools import SQL, file_open

_logger = logging.getLogger(__name__)

MODULE = "privacy_breach_notice"
# (fichier, identifiant, champ) -> français livré avant 18.0.1.1.0
LIVRES_FR = {('data/mail_template.xml', 'mail_template_breach_notice', 'body_html'): '<t t-set="_wlf" '
                                                                         't-value="object.company_id._fields"></t>\n'
                                                                         '<t t-set="brand_dark" '
                                                                         't-value="(\'report_brand_dark\' '
                                                                         'in _wlf and '
                                                                         'object.company_id.report_brand_dark) '
                                                                         'or \'#212529\'"></t>\n'
                                                                         '<div '
                                                                         'style="font-family:\'Lexend\',\'Segoe '
                                                                         "UI',Arial,sans-serif; "
                                                                         'font-size:14px; '
                                                                         'color:#111827; '
                                                                         'line-height:22px;">\n'
                                                                         '<p style="margin:0 0 4px '
                                                                         '0; font-size:12px; '
                                                                         'font-weight:600; '
                                                                         'letter-spacing:0.6px; '
                                                                         'text-transform:uppercase; '
                                                                         'color:#6B7280;">Avis de '
                                                                         'violation de la '
                                                                         'confidentialité</p>\n'
                                                                         '<h1 '
                                                                         'style="font-size:22px; '
                                                                         'font-weight:500; '
                                                                         'margin:0 0 12px 0;"><t '
                                                                         't-out="object.display_name"></t> '
                                                                         '· <t '
                                                                         't-out="dict(object._fields[\'stage\'].selection).get(object.stage)"></t></h1>\n'
                                                                         '<p>Bonjour<t '
                                                                         't-if="object.officer_partner_id"> '
                                                                         '<t '
                                                                         't-out="object.officer_partner_id.name"></t></t>,</p>\n'
                                                                         '<p>\n'
                                                                         '    À titre de '
                                                                         'mandataire de <b '
                                                                         't-out="object.responsible_id.name"></b>, '
                                                                         '<t '
                                                                         't-out="object.company_id.name"></t>\n'
                                                                         "    vous transmet l'avis "
                                                                         'ci-joint, comme le '
                                                                         "prévoit l'article 18.3 "
                                                                         'de la Loi sur la '
                                                                         'protection des\n'
                                                                         '    renseignements '
                                                                         'personnels dans le '
                                                                         'secteur privé. Il vous '
                                                                         "parvient à l'adresse "
                                                                         'désignée pour\n'
                                                                         '    recevoir ces avis.\n'
                                                                         '</p>\n'
                                                                         '<p>\n'
                                                                         "    L'avis porte les "
                                                                         'faits que nous '
                                                                         "constatons. L'évaluation "
                                                                         'du risque de préjudice '
                                                                         "sérieux, l'avis à la\n"
                                                                         "    Commission d'accès à "
                                                                         "l'information et "
                                                                         "l'inscription à votre "
                                                                         'registre vous '
                                                                         'reviennent.\n'
                                                                         '</p>\n'
                                                                         '<p style="margin:20px '
                                                                         '0;">\n'
                                                                         '    <a '
                                                                         't-att-href="object._ack_url()" '
                                                                         't-attf-style="display:inline-block; '
                                                                         'padding:10px 18px; '
                                                                         'background-color:#{brand_dark}; '
                                                                         'color:#ffffff; '
                                                                         'text-decoration:none; '
                                                                         'border-radius:6px;">Lire '
                                                                         "l'avis et accuser "
                                                                         'réception</a>\n'
                                                                         '</p>\n'
                                                                         '<p '
                                                                         'style="font-size:12px; '
                                                                         'color:#6B7280;">\n'
                                                                         '    Empreinte SHA-256 du '
                                                                         'PDF joint : <code '
                                                                         't-out="object.content_sha256"></code><br>\n'
                                                                         '    Pour toute question '
                                                                         ': <t '
                                                                         't-out="object.contact_user_id.name"></t>, '
                                                                         '<t '
                                                                         't-out="object.contact_user_id.email"></t>.\n'
                                                                         '</p>\n'
                                                                         '</div>',
 ('data/mail_template.xml', 'mail_template_breach_notice', 'name'): 'Vie privée : avis de '
                                                                    'violation au responsable',
 ('data/mail_template.xml', 'mail_template_breach_notice', 'subject'): 'Avis de violation de la '
                                                                       'confidentialité {{ '
                                                                       'object.display_name }} : '
                                                                       '{{ '
                                                                       'object.responsible_id.name '
                                                                       '}}'}
# Langues dont la clé, si l'en_US lui est égal, est la sortie d'un ancien crochet (pas une retouche).
CROCHET = []
# Anciennes formes LIVRÉES connues (avant, après) : ramenées à l'actuelle avant de comparer.
ANCIENNES = []


def _canon(texte):
    """La meme chaine, serialisee canoniquement.

    🔴 Un corps de courriel EN BASE n'est pas le texte du fichier : Odoo y range
    `<t/>` la ou `tostring(method="html")` rend `<t></t>`, et l'ecriture retire les
    commentaires XML. Comparer deux textes bruts faisait donc passer un corps livre
    pour une retouche, et le corps restait francais en `en_US` apres une montee
    propre. On compare deux formes canoniques.

    L'espacement est normalise : il n'a pas de sens en HTML, et le garder faisait
    dependre la garde de l'indentation du fichier.
    """
    try:
        frag = etree.fromstring(f"<racine>{texte}</racine>")
    except Exception:  # noqa: BLE001
        return re.sub(r"\s+", " ", texte).strip()
    for c in frag.xpath("//comment()"):
        c.getparent().remove(c)
    out = (frag.text or "") + "".join(etree.tostring(n, encoding="unicode") for n in frag)
    return re.sub(r"\s+", " ", out).strip()


def _n(texte):
    for avant, apres in ANCIENNES:
        texte = texte.replace(avant, apres)
    return texte


def _porteur(rec):
    """L'enregistrement qui stocke la valeur : un travail planifié, son action."""
    return rec.ir_actions_server_id if rec._name == "ir.cron" else rec


def _forme(rec, champ, valeur):
    """La valeur telle qu'Odoo la range. 🔴 Un champ HTML est ASSAINI à l'écriture : le corps
    d'un gabarit de courriel en base n'est jamais égal au texte brut du fichier de données, et la
    comparaison brute le prenait pour une retouche (corps laissés
    en français en en_US, puis recopiés dans les autres langues)."""
    try:
        return str(rec._fields[champ].convert_to_column(valeur, rec) or "").strip()
    except Exception:  # noqa: BLE001
        return valeur


def _contenu(noeud):
    """Le contenu d'un <field> comme Odoo le charge : un champ `type="html"` est la sérialisation
    HTML de ses enfants, sinon le texte."""
    if noeud is None:
        return ""
    if noeud.get("type") == "html":
        return "".join(etree.tostring(n, method="html", encoding="unicode") for n in noeud)
    return noeud.text or ""


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {})
    langues = [code for code, _nom in env["res.lang"].get_installed() if code != "en_US"]
    arbres = {}
    for (fichier, xmlid, champ), francais in LIVRES_FR.items():
        rec = env.ref(f"{MODULE}.{xmlid}", raise_if_not_found=False)
        if not rec:
            continue
        if fichier not in arbres:
            with file_open(f"{MODULE}/{fichier}", "rb") as f:
                arbres[fichier] = etree.parse(f)
        noeud = arbres[fichier].find(f".//record[@id='{xmlid}']/field[@name='{champ}']")
        anglais = _contenu(noeud).strip()
        porteur = _porteur(rec)
        porteur.flush_recordset([champ])  # la base, pas un tampon de l'ORM
        cr.execute(SQL("SELECT %s FROM %s WHERE id = %s", SQL.identifier(champ),
                       SQL.identifier(porteur._table), porteur.id))
        brut = (cr.fetchone() or [None])[0]
        valeurs = brut if isinstance(brut, dict) else {"en_US": brut}
        retouche = (valeurs.get("en_US") or "").strip()
        if not retouche or _n(_canon(retouche)) in {_n(_canon(x)) for x in (francais, anglais, _forme(rec, champ, francais),
                                                          _forme(rec, champ, anglais))}:
            continue
        if any((valeurs.get(l) or "").strip() == retouche for l in CROCHET):
            continue  # sortie d'un ancien crochet, pas une retouche
        manquantes = [lang for lang in langues if lang not in valeurs]
        if manquantes:
            _logger.warning("%s : %s.%s retouché, recopié en %s", MODULE, xmlid, champ, manquantes)
            if callable(porteur._fields[champ].translate):
                # Champ traduit terme à terme : update_field_translations attend des termes, pas une
                # valeur entière (TypeError) ; on recopie la retouche telle quelle par SQL.
                for lang in manquantes:
                    cr.execute(SQL("UPDATE %s SET %s = %s || jsonb_build_object(%s, %s->>'en_US') WHERE id = %s",
                                   SQL.identifier(porteur._table), SQL.identifier(champ), SQL.identifier(champ),
                                   lang, SQL.identifier(champ), porteur.id))
                porteur.invalidate_recordset([champ])
            else:
                porteur.update_field_translations(champ, {lang: valeurs["en_US"] for lang in manquantes})
