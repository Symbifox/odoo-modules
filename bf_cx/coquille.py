"""Retirer la coquille d'un courriel de la famille bf_cx.

Jusqu'en 18.0.1.13.2 (bf_cx) et dans les ponts (bf_cx_appointment,
bf_cx_hosting, bf_cx_meeting, bf_cx_sign), chaque courriel dessinait sa
propre coquille : fond #F8FAFC, carte de 600 px, en-tête `brand_dark` au logo
`/brand/logo/<id>` et au titre, filet `brand_primary`, pied au nom de la
société et bandeau double du bas. Il ne garde plus que son CONTENU, et la mise
en page commune (`bf_onboarding_base.bf_mail_layout`, que bluefox_branding
remplace par la sienne) l'habille à l'envoi.

`retirer_coquille` fait ce découpage sur un corps, une langue à la fois. Le
même outil a produit la nouvelle source des fichiers de données et des
catalogues, et sert aux migrations sur les valeurs stockées : une retouche
locale du contenu, gardée sous la coquille, survit au découpage.

* Le titre de l'en-tête devient un titre `<h2>` en tête du corps.
* Le contenu (la cellule sous le filet) est gardé tel quel, à son
  indentation : seul le fond du bouton change, `brand_primary` (l'accent
  brut, 2,6:1 sous du blanc pour l'accent par défaut) cède à `button_color`, l'accent assombri
  juste assez pour porter du texte blanc (`res.company._brand_primary_on_white`
  de bluefox_branding), à défaut `brand_dark`.
* Le pied ne garde que ce qui est propre au gabarit : le lien de
  désabonnement, en petit texte gris sous le contenu. Le nom de la société
  part, la mise en page commune le porte.
* Les `t-set` de couleur et de société que plus rien ne lit partent.

Pur Python, sans Odoo : les migrations des ponts l'importent.
"""
import re

DEBUT = re.compile(r'<table role="presentation"[^>]*background-color:\s*#F8FAFC;?[^>]*>')
BALISE_TABLE = re.compile(r'<table\b|</table>')
BALISE_TD = re.compile(r'<td\b|</td>')
TITRE = re.compile(r'<td align="right"[^>]*font-size:\s*22px[^>]*>\s*(.*?)\s*</td>', re.S)
# La cellule de contenu : `padding:24px` suivi de la police, contrairement à
# la cellule extérieure (`align="center" style="padding:24px;"`).
CONTENU = re.compile(r'<td style="padding:\s*24px;\s*font-family:[^"]*">')
PIED = re.compile(r'<td style="padding:\s*16px 24px 20px 24px;[^"]*">\s*<p\b[^>]*>(.*?)</p>\s*</td>', re.S)
NOM_SOCIETE = re.compile(
    r'<t t-if="company\.name">\s*<t t-out="company\.name"\s*(?:/>|>\s*</t>)\s*(?:<br\s*/?>)?\s*</t>\s*',
    re.S)
BOUTON = re.compile(r'background-color:\s*\{\{\s*brand_primary\s*\}\}(;\s*color:\s*#FFFFFF)', re.I)
BORDURE = re.compile(
    r'(?<![\w-])border-(left|right|top|bottom):\s*(\d+px)\s+solid\s+(#[0-9A-Fa-f]{3,8}|\{\{[^}]*\}\})\s*(?=;|"|\')')
TSET = r'<t t-set="{}" t-value="[^"]*"\s*(?:/>|>\s*</t>)\n?'
TSET_BRAND_DARK = re.compile(TSET.format("brand_dark"))

TITRE_H2 = '<h2 style="font-size:22px;font-weight:400;margin:0 0 16px 0;">{}</h2>'
PIED_P = '<p style="font-size:12px; color:#6B7280; margin:24px 0 0 0;">'
BUTTON_COLOR = (
    '<t t-set="button_color" t-value="(company and company.report_brand_primary'
    " and hasattr(company, '_brand_primary_on_white')"
    ' and company._brand_primary_on_white()) or brand_dark"/>\n'
)
RETRAIT = " " * 24

# Ce qui ne peut venir que de l'ancienne coquille : une langue qui en porte
# une trace et qu'on ne sait pas découper refuse le gabarit entier.
TRACES = ('/brand/logo/', 'width="600"')


def porte_la_coquille(corps):
    return any(trace in (corps or "") for trace in TRACES)


def _fin(corps, debut, balises, ouvrante):
    """Position juste après la balise qui ferme celle ouverte à `debut`."""
    profondeur = 0
    for m in balises.finditer(corps, debut):
        profondeur += 1 if m.group(0) == ouvrante else -1
        if profondeur == 0:
            return m.end()
    return None


def retirer_coquille(corps):
    """Le corps sans sa coquille, ou None si un repère manque.

    None aussi pour un corps sans coquille (déjà découpé, ou refait à la
    main) : l'appelant le laisse tel quel.
    """
    corps = corps or ""
    debut = DEBUT.search(corps)
    if not debut:
        return None
    fin = _fin(corps, debut.start(), BALISE_TABLE, "<table")
    if fin is None:
        return None
    # Le bandeau double du bas est une seconde table DANS la cellule
    # extérieure : il part avec elle.
    coquille = corps[debut.start():fin]
    titre = TITRE.search(coquille)
    contenu = CONTENU.search(coquille)
    if not (titre and contenu) or titre.start() > contenu.start():
        return None
    fin_contenu = _fin(coquille, contenu.start(), BALISE_TD, "<td")
    if fin_contenu is None:
        return None
    interieur = coquille[contenu.end():fin_contenu - len("</td>")]
    interieur = interieur.strip("\n").rstrip()
    interieur = BORDURE.sub(
        r'border-\1-width:\2; border-\1-style:solid; border-\1-color:\3', interieur)
    interieur = BOUTON.sub(r'background-color:{{ button_color }}\1', interieur)

    morceaux = [RETRAIT + TITRE_H2.format(titre.group(1).strip()), interieur]
    pied = PIED.search(coquille, fin_contenu)
    if pied:
        reste = NOM_SOCIETE.sub("", pied.group(1), count=1).strip()
        if reste:
            morceaux.append(RETRAIT + PIED_P + "\n" + RETRAIT + "    " + reste
                            + "\n" + RETRAIT + "</p>")
    elif "company.name" in coquille[fin_contenu:]:
        return None

    entete = corps[:debut.start()]
    nouveau = "\n".join(morceaux)
    if "button_color" in nouveau and "button_color" not in entete:
        m = TSET_BRAND_DARK.search(entete)
        if not m:
            return None
        entete = entete[:m.end()] + BUTTON_COLOR + entete[m.end():]
    for nom in ("brand_primary", "brand_dark", "company"):
        tset = re.compile(TSET.format(nom))
        sans = tset.sub("", entete, count=1)
        if not re.search(r'\b%s\b' % nom, sans + nouveau):
            entete = sans
    return entete + nouveau + "\n" + corps[fin:].lstrip("\n")


MISE_EN_PAGE = "bf_onboarding_base.bf_mail_layout"


class PrealableManquant(RuntimeError):
    """Ce que le découpage exige manque : la montée doit échouer."""


def exiger_mise_en_page(cr, module, version):
    """Lève si la mise en page commune manque à la base.

    À appeler en `pre-migrate` : Odoo valide chaque module (`commit`) AVANT
    d'inscrire sa version, et c'est le module suivant qui valide cette
    inscription ; les `end-migrate` jouent après tout le graphe. Une erreur
    levée en `end-` laisserait donc la version inscrite et le découpage ne
    rejouerait jamais. Levée en `pre-`, la montée du module échoue et il
    reste « à mettre à jour ».
    """
    nom_module, nom = MISE_EN_PAGE.split(".")
    cr.execute("SELECT 1 FROM ir_model_data WHERE module = %s AND name = %s"
               " AND model = 'ir.ui.view'", [nom_module, nom])
    if not cr.fetchone():
        raise PrealableManquant(
            "%s %s : la mise en page %s manque (bf_onboarding_base 18.0.2.1.1 ou plus "
            "requis, monté avant ou dans la même passe). Sans elle, les courriels "
            "découpés partiraient nus : montée refusée, rien n'est inscrit."
            % (module, version, MISE_EN_PAGE))


def convertir_gabarits(cr, module, xmlids, journal):
    """Découper les gabarits STOCKÉS d'un module (migration ; gabarits noupdate).

    Pour chaque gabarit, chaque langue stockée :

    * porte une trace de l'ancienne coquille (`/brand/logo/`, `width="600"`) :
      elle est découpée par `retirer_coquille`, qui garde le contenu, donc une
      retouche locale du texte ;
    * n'en porte pas (déjà découpée, ou refaite à la main sans coquille) :
      laissée telle quelle.

    Tout ou rien par gabarit : une langue à coquille qu'on ne sait pas
    découper laisse le gabarit entier intact (corps et mise en page), pour ne
    jamais livrer une langue habillée deux fois. La mise en page commune n'est
    posée que si une langue au moins vient d'être découpée : un gabarit sans
    aucune coquille, refait à la main, garde la sienne. Rejouée, la
    migration ne trouve plus de coquille et ne touche à rien.

    Rend {xmlid: "converti" | "refuse" | "sans coquille" | "absent"}.
    """
    import json

    bilan = {}
    for xmlid in xmlids:
        cr.execute(
            "SELECT t.id, t.body_html, t.email_layout_xmlid FROM mail_template t"
            " JOIN ir_model_data d ON d.model = 'mail.template' AND d.res_id = t.id"
            " WHERE d.module = %s AND d.name = %s", [module, xmlid])
        ligne = cr.fetchone()
        if not ligne:
            bilan[xmlid] = "absent"
            continue
        template_id, valeurs, ancienne = ligne
        valeurs = valeurs or {}
        nouvelles, refusees, intactes = {}, [], []
        for lang, corps in valeurs.items():
            if not porte_la_coquille(corps):
                intactes.append(lang)
                continue
            nouveau = retirer_coquille(corps)
            if nouveau is None or porte_la_coquille(nouveau):
                refusees.append(lang)
            else:
                nouvelles[lang] = nouveau
        if refusees:
            journal.warning(
                "%s : repères introuvables dans %s (%s), gabarit laissé tel quel,"
                " sans mise en page commune", module, xmlid, ", ".join(sorted(refusees)))
            bilan[xmlid] = "refuse"
            continue
        if not nouvelles:
            journal.info("%s : %s sans coquille (%s), laissé tel quel",
                         module, xmlid, ", ".join(sorted(intactes)) or "aucune langue")
            bilan[xmlid] = "sans coquille"
            continue
        cr.execute(
            "UPDATE mail_template SET body_html = %s::jsonb, email_layout_xmlid = %s"
            " WHERE id = %s", [json.dumps(dict(valeurs, **nouvelles)), MISE_EN_PAGE, template_id])
        journal.info(
            "%s : coquille retirée de %s (%s)%s%s", module, xmlid, ", ".join(sorted(nouvelles)),
            " ; déjà sans coquille : %s" % ", ".join(sorted(intactes)) if intactes else "",
            " ; mise en page %s remplacée" % ancienne if ancienne and ancienne != MISE_EN_PAGE else "")
        bilan[xmlid] = "converti"
    return bilan
