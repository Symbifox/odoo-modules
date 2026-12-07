"""La carte de signature rétrécit sur un téléphone.

L'enveloppe de `bf_signature_card` portait `width: 520px; max-width: 100%`.
Dans la cellule d'un tableau (la mise en page du courriel), le pourcentage ne
compte pas dans le calcul des largeurs : les 520 px passaient dans la largeur
minimale de toute la carte du courriel, qui faisait 610 px sur un téléphone de
390 px. Cette version livre `width: 100%; max-width: 520px; overflow-wrap:
anywhere` (commentaire du record `bf_signature_card`) ; ce script remet en état
ce qu'un `-u` ne touche pas (le chargement des données se fait en
`install_mode` : réécrire le corps du gabarit n'y régénère personne). Même forme que `18.0.5.2.0/end-migration.py`, dont la docstring fait foi.

1. **Les traductions du corps de la carte** : une clé autre que `en_US` qui
   diffère de la source est une copie périmée (le catalogue livré a un
   `msgstr` vide) ; elle retombe sur la source.

2. **Les signatures stockées**, visées par leur CONTENU (l'ancienne
   déclaration, en toutes lettres) : `signature` et chaque valeur de
   `bf_signature_rendered`, par couple (personne, société), seulement pour
   une société qui garde la propagation (`bf_signature_auto_apply`). Pas de
   `force` : on n'écrit que ce qui change. Un gabarit maison qui porte encore
   l'ancienne déclaration n'est pas rendu : il est nommé au journal.

Les identités d'envoi (`bf.email.identity.signature_html`) sont des copies
d'usager : nommées au journal, jamais réécrites.

`end-` et non `post-`, et un corps qui ne lève JAMAIS : une étape `end` qui
lève ne se rejoue pas ; le journal nomme alors la passe à refaire.
"""

import logging

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

VERSION = "18.0.5.2.1"
# La déclaration exacte du gabarit livré jusqu'à la 18.0.5.2.0. Cherchée par
# strpos(), pas par LIKE : `%` et `_` y seraient des jokers.
ANCIENNE = "width: 520px; max-width: 100%"

GABARIT = "bf_signature_card"

RATTRAPAGE = """bf_multi_company_email: la passe de la 18.0.5.2.1 a LEVÉ, et \
elle ne se rejouera pas d'elle-même : la version du module est déjà \
consignée. Effet si rien n'est fait : des signatures stockées gardent leur \
largeur fixe de 520 px, et les courriels qui les portent débordent d'un \
téléphone. La passe peut être PARTIELLE ; la rejouer est sans danger. En \
shell Odoo (`odoo shell -d <base>`) :

    import importlib.util, odoo.addons.bf_multi_company_email as m, os
    chemin = os.path.join(os.path.dirname(m.__file__),
                          "migrations/18.0.5.2.1/end-migration.py")
    spec = importlib.util.spec_from_file_location("migration_carte_mobile", chemin)
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    mod._passe(env.cr); env.cr.commit()

Puis relire les COLONNES : `select id from res_users where \
strpos(signature::text, 'width: 520px; max-width: 100%') > 0 or \
strpos(bf_signature_rendered::text, 'width: 520px; max-width: 100%') > 0`."""


def _traductions(cr, env):
    template = env.ref(f"bf_multi_company_email.{GABARIT}", raise_if_not_found=False)
    if not template:
        return []
    cr.execute(
        """
        UPDATE mail_template t
           SET body_html = (
                 SELECT jsonb_object_agg(e.key, e.value)
                   FROM jsonb_each(t.body_html) e
                  WHERE e.key = 'en_US' OR e.value = t.body_html->'en_US')
         WHERE t.id = %s
           AND t.body_html ? 'en_US'
           AND EXISTS (SELECT 1 FROM jsonb_each(t.body_html) e
                        WHERE e.key <> 'en_US' AND e.value <> t.body_html->'en_US')
     RETURNING t.id
        """,
        (template.id,),
    )
    nettoyes = [row[0] for row in cr.fetchall()]
    env["mail.template"].invalidate_model(["body_html"])
    return nettoyes


def _porteurs(cr):
    """Personnes internes dont une signature stockée porte l'ancienne largeur."""
    cr.execute(
        """
        SELECT u.id
          FROM res_users u
         WHERE NOT u.share
           AND u.active
           AND (strpos(coalesce(u.signature::text, ''), %s) > 0
                OR strpos(coalesce(u.bf_signature_rendered::text, ''), %s) > 0)
         ORDER BY u.id
        """,
        (ANCIENNE, ANCIENNE),
    )
    return [row[0] for row in cr.fetchall()]


def _regenerer(env, users):
    """Le corps de `_bf_apply_company_signature`, par société qui propage."""
    ecrites, refusees, retouchees = set(), [], []
    for user in users:
        for company in (user.company_ids or user.company_id):
            if not company.bf_signature_auto_apply:
                continue
            target = user.sudo().with_context(
                allowed_company_ids=[company.id],
                bf_signature_regen=True,
            )
            stockee = target.bf_signature_rendered or ""
            maison = company == user.company_id and ANCIENNE in (user.signature or "")
            if ANCIENNE not in stockee and not maison:
                continue
            # Le refus se décide sur le GABARIT : un gabarit maison recopié de
            # l'ancienne carte rendrait de nouveau la largeur fixe.
            template = user._bf_signature_template(company)
            if template and ANCIENNE in (template.body_html or ""):
                refusees.append((user.id, company.id))
                continue
            rendered = user._bf_render_signature(company)
            if not rendered:
                continue
            if rendered != stockee:
                target.bf_signature_rendered = rendered
                ecrites.add(user.id)
            if company == user.company_id:
                if ANCIENNE not in (user.signature or ""):
                    # Signature principale sans l'ancienne largeur, réécrite
                    # parce que la copie par société la portait : on le DIT.
                    retouchees.append(user.id)
                target.write({"signature": rendered})
                ecrites.add(user.id)
    return sorted(ecrites), refusees, retouchees


def _passe(cr):
    env = api.Environment(cr, SUPERUSER_ID, {})

    nettoyes = _traductions(cr, env)
    _logger.info(
        "bf_multi_company_email: traduction périmée du corps de la carte "
        "ramenée à la source : %s.", nettoyes or "aucune")

    porteurs = _porteurs(cr)
    if porteurs:
        env.flush_all()
        ecrites, refusees, retouchees = _regenerer(env, env["res.users"].browse(porteurs))
        env.flush_all()
        _logger.info(
            "bf_multi_company_email: %s personne(s) portaient la largeur fixe "
            "de 520 px ; signatures réécrites en %s pour : %s.",
            len(porteurs), VERSION, ecrites or "aucune")
        if retouchees:
            _logger.warning(
                "bf_multi_company_email: signature principale réécrite sans "
                "qu'elle porte l'ancienne largeur (copie par société seule) "
                "pour : %s. Si l'une était saisie à la main, elle est "
                "remplacée par le gabarit.", retouchees)
        for uid, cid in refusees:
            _logger.warning(
                "bf_multi_company_email: le gabarit de la personne %s pour la "
                "société %s porte encore la largeur fixe de 520 px (gabarit "
                "maison, hors du module) : signature laissée telle quelle. Y "
                "mettre `width: 100%%; max-width: 520px`.", uid, cid)
    else:
        _logger.info(
            "bf_multi_company_email: aucune signature stockée ne porte la "
            "largeur fixe, rien à régénérer en %s.", VERSION)

    restantes = _porteurs(cr)
    if restantes:
        _logger.warning(
            "bf_multi_company_email: %s personne(s) portent ENCORE la largeur "
            "fixe après la passe %s : %s (propagation coupée, gabarit maison, "
            "ou rendu vide).", len(restantes), VERSION, restantes)

    cr.execute("SELECT to_regclass('bf_email_identity') IS NOT NULL")
    if cr.fetchone()[0]:
        cr.execute(
            "SELECT id FROM bf_email_identity "
            "WHERE strpos(coalesce(signature_html::text, ''), %s) > 0",
            (ANCIENNE,))
        identites = [row[0] for row in cr.fetchall()]
        if identites:
            _logger.warning(
                "bf_multi_company_email: %s identité(s) d'envoi portent leur "
                "propre copie de la signature à largeur fixe (copie d'usager, "
                "non réécrite) : %s. Le composeur la lit EN PREMIER.",
                len(identites), identites)


def migrate(cr, version):
    # Enveloppe volontaire : une étape `end` qui lève ne se rejoue jamais. Le
    # point de sauvegarde évite de laisser la transaction AVORTÉE.
    try:
        with cr.savepoint():
            _passe(cr)
    except Exception:
        api.Environment(cr, SUPERUSER_ID, {}).invalidate_all()
        _logger.warning(RATTRAPAGE, exc_info=True)
