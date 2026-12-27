"""18.0.6.5.0 : reprises du train « registre ».

Quatre reprises, toutes rejouables, aucune ne juge l'état des données du client (la
quatrième, « 2 bis », marque la finalité livrée « marketing ») :

1. La règle d'accès portail du registre nommait un champ disparu depuis 18.0.2.8.0
   (`involved_partner_ids`) : la donnée est en `noupdate`, le fichier corrigé n'atteignait
   donc jamais une base existante, et toute lecture du registre par un compte portail
   levait une erreur. On ne réécrit la règle QUE si elle nomme encore ce champ.
2. La preuve gardait l'identifiant de session du visiteur en clair. On le remplace par
   son empreinte (le champ n'entre pas dans l'empreinte de la preuve).
3. Six citations ou libellés du cadre « Loi 25 » livré ne correspondaient pas au texte de
   la loi. Chaque valeur n'est corrigée que si l'ancienne valeur LIVRÉE est encore en
   place : un texte que le client a réécrit est laissé tel quel.

Rien n'est envoyé, aucun cron n'est touché, aucun consentement n'est modifié. La forme
(exprès ou implicite) des accords déjà au registre reste vide : elle ne se reconstitue pas
après coup.
"""
import json
import logging

_logger = logging.getLogger(__name__)

ANCIEN_DOMAINE = "involved_partner_ids"
NOUVEAU_DOMAINE = "[('subject_partner_id', '=', user.partner_id.id)]"

CADRE = {
    "anonymization_citation": (
        "Règlement sur l'anonymisation des renseignements personnels (RLRQ, c. P-39.1, r. 0.1)",
        "Règlement sur l'anonymisation des renseignements personnels (RLRQ, c. A-2.1, r. 0.1)"),
    "erasure_basis_citation": (
        "Art. 28.1 LPRPSP (droit à l'effacement)",
        "Art. 28 LPRPSP et art. 40 du Code civil du Québec (demande de la personne concernée)"),
    "register_immutability_citation": (
        "l'article 3.2 de la Loi sur la protection des renseignements personnels dans le "
        "secteur privé (LPRPSP)",
        # La phrase d'accueil dit « immuable conformément à … » : la citation doit s'y lire.
        # L'art. 3.2 impose des politiques de conservation et de destruction ; c'est la
        # politique de l'organisation qui tient le registre immuable, pas l'article.
        "la politique de conservation et de destruction de l'organisation (art. 3.2 LPRPSP)"),
}

# identifiant XML -> {champ: (ancienne source, nouvelle source, anciennes traductions françaises,
#                             nouvelle traduction française)} ; champ non traduit : 2 valeurs.
BASES = {
    "lawful_basis_loi25_contract": {
        "description": (
            "Use necessary for the conclusion or performance of a contract.",
            "Use necessary to supply or deliver a product, or to provide a service, "
            "requested by the person concerned.",
            ("Utilisation nécessaire à la conclusion ou à l'exécution d'un contrat.",),
            "Utilisation nécessaire à la fourniture ou à la livraison d'un produit, ou à la "
            "prestation d'un service, demandé par la personne concernée."),
        "citation": ("Art. 12 LPRPSP", "Art. 12, al. 2, par. 4° LPRPSP"),
    },
    "lawful_basis_loi25_legal": {
        "description": (
            "Use provided for or authorized by law.",
            "Communication the Act allows without the person's consent, in the cases it "
            "lists, or processing required by another statute.",
            ("Utilisation prévue ou autorisée par la loi.",),
            "Communication que la Loi permet sans le consentement de la personne, dans les "
            "cas qu'elle énumère, ou traitement exigé par une autre loi."),
        "citation": (
            "Art. 18 LPRPSP",
            "Art. 18 LPRPSP (communication sans consentement) ; loi particulière applicable"),
    },
    "lawful_basis_loi25_legitimate": {
        "name": (
            "Consistent purposes / serious and legitimate interest",
            "Compatible purposes",
            ("Fins compatibles / intérêt sérieux et légitime",),
            "Fins compatibles"),
        "description": (
            "Use for purposes consistent with those for which the information was collected.",
            "Use for purposes compatible with those of the collection: a relevant and direct "
            "link is required. Commercial or philanthropic prospecting is never a compatible "
            "purpose.",
            ("Utilisation à des fins compatibles avec celles de la collecte.",),
            "Utilisation à des fins compatibles avec celles de la collecte : il faut un lien "
            "pertinent et direct. La prospection commerciale ou philanthropique n'est jamais "
            "une fin compatible."),
        "citation": ("Art. 12 LPRPSP", "Art. 12, al. 2, par. 1° LPRPSP"),
    },
}


def _id_xml(cr, nom, modele):
    cr.execute("SELECT res_id FROM ir_model_data WHERE module = 'privacy_consent' "
               "AND name = %s AND model = %s", (nom, modele))
    ligne = cr.fetchone()
    return ligne and ligne[0]


def _traduisible(cr, table, colonne, ident, ancien_en, nouveau_en, anciens_fr, nouveau_fr):
    """Corrige un champ traduisible (jsonb), langue par langue, là où l'ancien texte livré
    est encore en place. Rend le nombre de langues touchées."""
    cr.execute(f"SELECT {colonne} FROM {table} WHERE id = %s", (ident,))  # noqa: S608 (noms fixes)
    ligne = cr.fetchone()
    valeur = ligne and ligne[0]
    if not valeur:
        return 0
    if isinstance(valeur, str):
        valeur = json.loads(valeur)
    touchees = 0
    for langue, texte in list(valeur.items()):
        if texte == ancien_en:
            valeur[langue] = nouveau_en
            touchees += 1
        elif anciens_fr and langue.startswith("fr") and texte in anciens_fr:
            valeur[langue] = nouveau_fr
            touchees += 1
    if touchees:
        cr.execute(f"UPDATE {table} SET {colonne} = %s::jsonb WHERE id = %s",  # noqa: S608
                   (json.dumps(valeur), ident))
    return touchees


def migrate(cr, version):
    # 1. Règle d'accès portail périmée.
    regle = _id_xml(cr, "rule_consent_portal", "ir.rule")
    if regle:
        cr.execute("UPDATE ir_rule SET domain_force = %s WHERE id = %s "
                   "AND position(%s IN coalesce(domain_force, '')) > 0",
                   (NOUVEAU_DOMAINE, regle, ANCIEN_DOMAINE))
        _logger.info("privacy_consent 18.0.6.5.0 : règle portail du registre %s",
                     "corrigée" if cr.rowcount else "déjà saine, laissée telle quelle")

    # 2. Identifiant de session en clair -> empreinte (même calcul que `_session_fingerprint`).
    cr.execute("""
        UPDATE privacy_consent_evidence
           SET session_id = 'sha256:' || left(encode(sha256(convert_to(session_id, 'UTF8')), 'hex'), 40)
         WHERE session_id IS NOT NULL
           AND session_id <> ''
           AND left(session_id, 7) <> 'sha256:'
    """)
    _logger.info("privacy_consent 18.0.6.5.0 : %s identifiant(s) de session remplacé(s) par "
                 "leur empreinte", cr.rowcount)

    # 2 bis. La finalité livrée « marketing » EST le consentement aux messages commerciaux.
    # Le contexte « marketing » ne suffit pas à le dire : un témoignage le porte aussi.
    finalite = _id_xml(cr, "purpose_marketing", "privacy.purpose")
    if finalite:
        cr.execute("UPDATE privacy_purpose SET commercial_messages = TRUE "
                   "WHERE id = %s AND commercial_messages IS NOT TRUE", (finalite,))
        _logger.info("privacy_consent 18.0.6.5.0 : finalité « marketing » %s",
                     "marquée « messages commerciaux »" if cr.rowcount else "déjà marquée")

    # 3. Citations et libellés du cadre livré.
    cadre = _id_xml(cr, "framework_loi25", "privacy.framework")
    corrigees = 0
    if cadre:
        for champ, (ancien, nouveau) in CADRE.items():
            cr.execute(f"UPDATE privacy_framework SET {champ} = %s WHERE id = %s AND {champ} = %s",  # noqa: S608
                       (nouveau, cadre, ancien))
            corrigees += cr.rowcount
        # Aucun article ne porte « 7 ans », et aucun code ne lit ce champ.
        cr.execute("UPDATE privacy_framework SET default_retention_years = 0 "
                   "WHERE id = %s AND default_retention_years = 7", (cadre,))
        corrigees += cr.rowcount
        # Art. 3.5 : « avec diligence ». La source anglaise (« promptly ») est juste.
        corrigees += _traduisible(
            cr, "privacy_framework", "breach_notify_authority_label", cadre,
            None, None, ("dès que possible",), "avec diligence")
    for nom, champs in BASES.items():
        base = _id_xml(cr, nom, "privacy.lawful.basis")
        if not base:
            continue
        for champ, valeurs in champs.items():
            if len(valeurs) == 2:
                cr.execute(f"UPDATE privacy_lawful_basis SET {champ} = %s WHERE id = %s AND {champ} = %s",  # noqa: S608
                           (valeurs[1], base, valeurs[0]))
                corrigees += cr.rowcount
            else:
                corrigees += _traduisible(cr, "privacy_lawful_basis", champ, base, *valeurs)
    _logger.info("privacy_consent 18.0.6.5.0 : %s valeur(s) du cadre Loi 25 corrigée(s)", corrigees)
