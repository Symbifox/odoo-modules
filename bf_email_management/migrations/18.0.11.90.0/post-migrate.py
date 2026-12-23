"""18.0.11.90.0, étape `post` : protéger les retouches AVANT le catalogue.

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

MODULE = "bf_email_management"
# (fichier, identifiant, champ) -> français livré avant 18.0.11.90.0
LIVRES_FR = {('data/absence_cron.xml', 'ir_cron_absence_calendar', 'name'): 'Courriels : détecter les absences '
                                                                "à l'agenda",
 ('data/absence_cron.xml', 'ir_cron_absence_decline', 'name'): 'Courriels : refuser les '
                                                               'invitations pendant une absence',
 ('data/auto_link_orphans_cron.xml', 'ir_cron_auto_link_orphans', 'name'): 'Courriels : auto-lier '
                                                                           'les orphelins IMAP au '
                                                                           'dossier ouvert du '
                                                                           'contact',
 ('data/awaiting_reply_cron.xml', 'cron_bf_email_awaiting_reply', 'name'): 'Courriels : relances à '
                                                                           'faire',
 ('data/bf_dnd_cron.xml', 'ir_cron_bf_dnd_tick', 'name'): 'Ne pas déranger : reconnaître les '
                                                          'bascules',
 ('data/bf_email_depot_cron.xml', 'ir_cron_bf_email_depot', 'name'): 'Courriels : dépôt des avis '
                                                                     'dans la boîte',
 ('data/bf_email_entetes_cron.xml', 'ir_cron_rattraper_entetes', 'name'): 'Courriels : rattrapage '
                                                                          'des en-têtes',
 ('data/bf_email_held_cron.xml', 'ir_cron_bf_email_held_ingest', 'name'): 'Courriels : ajouter les '
                                                                          'anciens courriels '
                                                                          'retenus',
 ('data/bf_email_noise_cron.xml', 'ir_cron_bf_email_noise_weekly', 'name'): 'Courriels : activité '
                                                                            'hebdomadaire de revue '
                                                                            'du bruit',
 ('data/bf_email_writeback_pending_cron.xml', 'ir_cron_bf_email_writeback_pending', 'name'): 'Courriels '
                                                                                             ': '
                                                                                             'rangement '
                                                                                             'IMAP '
                                                                                             'différé '
                                                                                             '(Traité)',
 ('data/bf_onboarding.xml', 'bf_onb_step_accounts', 'button_text'): 'Voir les comptes',
 ('data/bf_onboarding.xml', 'bf_onb_step_accounts', 'description'): '[action:bf_email_management.bf_email_account_action] '
                                                                    'Connectez les boîtes courriel '
                                                                    'à surveiller (un compte par '
                                                                    'identité).',
 ('data/bf_onboarding.xml', 'bf_onb_step_accounts', 'done_text'): 'Comptes connectés',
 ('data/bf_onboarding.xml', 'bf_onb_step_accounts', 'title'): 'Ajouter vos comptes IMAP',
 ('data/bf_onboarding.xml', 'bf_onb_step_inbox', 'button_text'): 'Ouvrir la boîte',
 ('data/bf_onboarding.xml', 'bf_onb_step_inbox', 'description'): '[action:bf_email_management.bf_email_action] '
                                                                 'Validez que les courriels '
                                                                 'arrivent et sont classifiés '
                                                                 'correctement.',
 ('data/bf_onboarding.xml', 'bf_onb_step_inbox', 'done_text'): 'Flux validé',
 ('data/bf_onboarding.xml', 'bf_onb_step_inbox', 'title'): 'Inspecter la boîte BF',
 ('data/bf_onboarding.xml', 'bf_onb_step_rules', 'button_text'): 'Voir les règles',
 ('data/bf_onboarding.xml', 'bf_onb_step_rules', 'description'): '[action:bf_email_management.action_bf_email_rule] '
                                                                 'Routez les courriels entrants '
                                                                 'vers les bons projets et '
                                                                 'activités.',
 ('data/bf_onboarding.xml', 'bf_onb_step_rules', 'done_text'): 'Tri automatisé',
 ('data/bf_onboarding.xml', 'bf_onb_step_rules', 'title'): 'Définir les règles de tri',
 ('data/bf_onboarding.xml', 'bf_onb_step_settings', 'button_text'): 'Ouvrir Paramètres',
 ('data/bf_onboarding.xml', 'bf_onb_step_settings', 'description'): 'Réglez les options de '
                                                                    "calendrier, d'analyse de "
                                                                    'réponses et de purge '
                                                                    'automatique.',
 ('data/bf_onboarding.xml', 'bf_onb_step_settings', 'done_text'): 'Paramètres revus',
 ('data/bf_onboarding.xml', 'bf_onb_step_settings', 'title'): 'Configurer le module courriels',
 ('data/bf_onboarding.xml', 'bf_onboarding_panel', 'name'): 'Blue Fox — Gestion des courriels',
 ('data/calendar_reminder_cron.xml', 'ir_cron_bf_calendar_ntfy_push', 'name'): 'Rappels calendrier '
                                                                               ': pousser sur ntfy',
 ('data/calendar_reminder_cron.xml', 'ir_cron_bf_calendar_snooze_refire', 'name'): 'Rappels '
                                                                                   'calendrier : '
                                                                                   'reprendre les '
                                                                                   'snoozes échus',
 ('data/email_sync_cron.xml', 'ir_cron_sync_emails', 'name'): 'Courriels : synchronisation '
                                                              'incrémentale',
 ('data/email_sync_imap_cron.xml', 'ir_cron_sync_imap', 'name'): 'Courriels : ingestion IMAP '
                                                                 'directe',
 ('data/expected_reply_minutes_cron.xml', 'ir_cron_expected_reply_minutes', 'name'): 'Courriels : '
                                                                                     'recalcul du '
                                                                                     'temps de '
                                                                                     'réponse '
                                                                                     'attendu (par '
                                                                                     'contact, '
                                                                                     '30j)',
 ('data/forward_log_prune_cron.xml', 'ir_cron_forward_log_prune', 'name'): 'Courriels : purger le '
                                                                           'journal des '
                                                                           'réacheminements',
 ('data/imap_mirror_cron.xml', 'ir_cron_imap_mirror', 'name'): 'Courriels : miroir IMAP INBOX (et '
                                                               'réveil snooze)',
 ('data/imap_reconcile_cron.xml', 'ir_cron_imap_reconcile', 'name'): 'Courriels : réconciliation '
                                                                     'IMAP (rattrapage des trous)',
 ('data/imap_writeback_sweep_cron.xml', 'ir_cron_imap_writeback_sweep', 'name'): 'Courriels : '
                                                                                 'recopie IMAP des '
                                                                                 'traités '
                                                                                 '(balayage)',
 ('security/email_security.xml', 'group_email_admin', 'name'): 'Administrateur — tous les '
                                                               'courriels',
 ('security/email_security.xml', 'module_category_email', 'name'): 'Gestion des courriels'}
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
    # 🔴 Les DEUX côtés par le MÊME analyseur, HTML et tolérant : le français
    # livré est lu dans le fichier et rendu par `tostring(method="html")` (`<br>`,
    # `<t></t>`), qu'un analyseur XML refuse ; il retombait seul sur le texte brut, la
    # base passait par le XML, et deux corps identiques se disaient « retouchés ».
    try:
        from lxml import html as _html
        frag = _html.fragment_fromstring(f"<div>{texte}</div>", create_parent=False)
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
