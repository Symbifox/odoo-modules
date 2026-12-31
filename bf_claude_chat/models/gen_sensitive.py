"""Verrou de Gen sur les modèles sensibles.

Un module déclare un modèle sensible par un simple attribut de classe, sans
dépendre de Gen :

    class MoodEntry(models.Model):
        _name = "health.mood.entry"
        _gen_scope = "bf_health.mood"          # la portée, partagée par ses modèles liés
        _gen_scope_label = _lt("Mood journal")  # le nom montré à la personne

**Ce que Gen lit, et par où.** Gen ne lit rien dans Odoo par lui-même : le pont
lance le CLI Claude, dont le serveur MCP appelle Odoo en XML-RPC sous la clé
d'opérateur de la personne (sinon sous l'identité partagée, administrateur).
Rien dans l'appel ne dit « c'est Gen ». Le verrou s'accroche donc au CANAL :

* ``ecran`` : requête portée par la session web de la personne (témoin), hors
  des routes d'API. Le bureau, la PWA. Rien ne change.
* ``api`` : ``/xmlrpc``, ``/jsonrpc``, ``/json/`` (jeton porteur), ou une requête
  dont l'usager ne vient pas de la session web (jeton d'appareil, ``with_user``).
  C'est par là que passe Gen.
* ``serveur`` : aucune requête (crons, coquille Odoo, essais) ou ``sudo``.

Sur le canal ``api``, sans ouverture, ``ir.rule`` ajoute un domaine FAUX aux
modèles de la portée (recherche vide, lecture par id refusée, ``read_group`` à
zéro, écriture refusée) et retire des modèles compagnons ce qui pointe vers eux.
Ces compagnons ont chacun une porte qui ne passe pas par le document :
l'activité assignée à la personne, le message dont elle est l'auteure. Les
conversations privées de Gen (celles qui ont pu lire une portée) s'y ferment
aussi en lecture, sauf au jeton qui ouvre toutes les portées qu'elles ont pu
lire.

À l'entrée de l'API externe (``garder_appel_externe``), un modèle sensible
n'accepte que les méthodes de lecture, jeton ou non : une méthode publique qui
écrit en ``sudo`` passerait à côté de toute règle.

**Une ouverture exige les TROIS** :

1. **L'instance** : le paramètre système ``bf_claude_chat.sensitive_open_scopes``
   nomme les portées que Gen peut lire sur cette instance (liste séparée par des
   virgules). Vide par défaut. Réservé aux administrateurs système.
2. **Le consentement de la personne** (``bf.gen.consent``), distinct, daté,
   attaché à une version du texte, donné à l'écran par la personne elle-même,
   retiré d'un geste par tous les canaux. Le retrait n'efface rien : il date.
3. **Un jeton de tour** : tiré au départ d'un tour de la personne, présenté dans
   le contexte de chaque appel du MCP (``bf_gen_grant``), valable tant que ce
   tour tourne, et seulement sous l'identité de la personne qui tient la
   conversation. 🔴 Sans lui, sous l'identité partagée (aucune clé d'opérateur),
   le consentement de l'administrateur ouvrirait ses propres fiches à
   n'importe quelle personne qui parle à Gen.

Le consentement et le jeton ouvrent la LECTURE, jamais l'écriture. Sans
consentement, rien ne s'ouvre, même dans une conversation lancée depuis une
fiche sensible : le nom de la fiche ne part pas au modèle non plus.

**Ses propres fiches seulement**. Ouverte, une portée ne rend que les fiches dont la personne qui lit
est TITULAIRE : le consentement de Sam n'ouvre jamais la carte d'urgence de
Bea, ni les fiches qu'un ado partage avec son parent, ni celles d'un enfant
tenues par l'autre parent. Le titulaire se déclare comme la portée, par un
attribut de classe facultatif :

    class EmergencyCard(models.Model):
        _gen_scope = "bf_health"
        _gen_owner_field = ("holder_user_id", "child_id.primary_parent_id")

``_gen_owner_field`` nomme un champ (ou un chemin) vers ``res.users``, ou un
tuple de chemins (l'un OU l'autre). Par défaut : ``create_uid``, l'auteur de
la fiche.

Les **compagnons** (activités, messages, pièces jointes, abonnés, valeurs
suivies, rendez-vous, notes programmées) d'un modèle sensible restent fermés à
l'API même avec le consentement : Gen lit les fiches de la personne, pas leur
fil. Un compagnon ne porte pas de titulaire lisible dans un domaine simple.

⚠️ Limites : le superutilisateur (``sudo``, ``odoo shell``, ``/web/become`` d'un
administrateur système, la base) n'est pas concerné par une règle. Sur une
instance où Gen a la coquille de l'hôte, il peut lire la base sans
passer par Odoo : le verrou n'y tient pas.
"""
import contextlib
import functools
import hashlib
import itertools
import logging
import secrets
import threading

from psycopg2.errors import UniqueViolation

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.http import request
from odoo.osv import expression

_logger = logging.getLogger(__name__)

CANAL_ECRAN = "ecran"
CANAL_API = "api"
CANAL_SERVEUR = "serveur"

#: Les routes de l'API externe d'Odoo 18.
PREFIXES_API = ("/xmlrpc", "/jsonrpc", "/json/")

#: Les modèles qui pointent vers un document par (modèle, id), et le champ qui
#: nomme le modèle. Chacun a une porte qui ne passe pas par le document. Même
#: liste que l'avis d'activation de Healthy Fox (``COMPAGNONS``).
COMPAGNONS = {
    "mail.activity": "res_model",
    "mail.message": "model",
    "ir.attachment": "res_model",
    "mail.followers": "res_model",
    # Une valeur suivie pointe par son message ET par son champ (comme l'avis
    # de Healthy Fox) : les deux chemins sont fermés.
    "mail.tracking.value": ("mail_message_id.model", "field_id.model"),
    "calendar.event": "res_model",
    "calendar.attendee": "event_id.res_model",
    "mail.scheduled.message": "model",
}

#: Les conversations de Gen, et le préfixe du chemin vers la conversation. Une
#: conversation privée a pu lire une portée : elle en porte le contenu. Elle
#: retient les portées qu'elle a pu lire (``gen_read_scopes``) : l'API externe
#: ne la rend que si le jeton présenté les ouvre TOUTES.
CONVERSATIONS = {
    "claude.chat.session": "",
    "claude.chat.message": "session_id.",
}

#: Ce que l'API externe peut appeler sur un modèle sensible : la lecture, rien
#: d'autre. Une méthode
#: publique qui écrit en ``sudo`` (« effacer », « créer le lien de la
#: gardienne ») passe à côté des règles : la règle du verrou ne la voit pas.
#:
#: ``get_views`` et ``get_view`` rendent la structure des écrans (arch, champs,
#: filtres favoris de l'appelant), aucune fiche : refusées, elles aveuglaient le
#: contrôle de péremption des vidéos sur les modules sensibles.
METHODES_DE_LECTURE = frozenset({
    "search", "search_read", "search_count", "search_fetch", "read", "fetch",
    "read_group", "web_read_group", "web_search_read", "web_read", "read_progress_bar",
    "fields_get", "get_views", "get_view", "name_search", "check_access_rights",
    "check_access", "has_access", "check_field_access_rights",
})

#: Le paramètre système de la porte d'instance.
PARAM_INSTANCE = "bf_claude_chat.sensitive_open_scopes"

#: Clé de contexte qui porte le jeton de tour.
CLE_JETON = "bf_gen_grant"

#: Un jeton ne vaut que si le fil du tour a donné signe de vie depuis.
#: Le fil écrit au moins toutes les 15 s (``ClaudeChatMessage.STALE_SECONDS``).
JETON_SIGNE_DE_VIE_SECONDES = 120

#: La version du texte de consentement. La changer redemande le consentement
#: à tout le monde (un consentement d'une autre version n'ouvre rien).
CONSENTEMENT_VERSION = "2026-11-30"

#: La marque de session de ``bf_impersonate`` (une incarnation en cours).
CLE_INCARNATION = "bf_impersonate"


#: La marque de fil d'un appel XML-RPC / JSON-RPC en cours, posée par
#: ``envelopper_execute`` : Odoo retire la requête de la pile pendant l'appel
#: (``borrow_request``), et ``request`` y est vide.
_FIL = threading.local()


@contextlib.contextmanager
def appel_api():
    """Le temps d'un appel par l'API externe : le canal est ``api``."""
    precedent = getattr(_FIL, "appel", None)
    _FIL.appel = object()
    try:
        yield
    finally:
        _FIL.appel = precedent


def _appel_courant():
    """Ce qui identifie l'appel en cours : la marque de fil, ou la requête."""
    marque = getattr(_FIL, "appel", None)
    if marque is not None:
        return marque
    return request._get_current_object() if request else None


def canal(env):
    """Par où passe l'appel : ``ecran``, ``api`` ou ``serveur``."""
    if env.su:
        return CANAL_SERVEUR
    if getattr(_FIL, "appel", None) is not None:
        return CANAL_API
    if not request:
        return CANAL_SERVEUR
    try:
        chemin = request.httprequest.path or ""
    except RuntimeError:
        return CANAL_SERVEUR
    if chemin.startswith(PREFIXES_API):
        return CANAL_API
    session = getattr(request, "session", None)
    uid_session = session.uid if session is not None else None
    if not uid_session or uid_session != env.uid:
        return CANAL_API
    return CANAL_ECRAN


def api_externe(env):
    """Vrai pour l'API externe d'Odoo seulement (XML-RPC, JSON-RPC, ``/json/``),
    celle du MCP de Gen et des scripts. Le téléphone (jeton d'appareil) passe
    par le canal ``api`` mais n'est pas l'API externe : c'est l'écran de la
    personne, qui y lit ses propres conversations."""
    if env.su:
        return False
    if getattr(_FIL, "appel", None) is not None:
        return True
    if not request:
        return False
    try:
        return (request.httprequest.path or "").startswith(PREFIXES_API)
    except RuntimeError:
        return False


def a_l_ecran_de_la_personne(env):
    """Vrai si l'appel vient du client web, sous la session de la personne
    elle-même, hors incarnation et hors superutilisateur."""
    if env.su or canal(env) != CANAL_ECRAN:
        return False
    try:
        chemin = request.httprequest.path or ""
    except RuntimeError:
        return False
    if not chemin.startswith("/web/"):
        return False
    session = getattr(request, "session", None)
    return bool(session is not None and session.uid == env.uid
                and not session.get(CLE_INCARNATION))


def portees_sensibles(env):
    """``{modèle: portée}`` des modèles qui se déclarent sensibles.

    Calculé une fois par registre (la clé suit le nombre de modèles, qui change
    quand un module s'installe dans le même registre)."""
    return _portees_du_registre(env.registry)


def _portees_du_registre(registre):
    cle = len(registre.models)
    memo = getattr(registre, "_bf_gen_portees", None)
    if memo is None or memo[0] != cle:
        portees = {}
        for nom, classe in registre.models.items():
            portee = getattr(classe, "_gen_scope", None)
            if portee and not classe._abstract:
                portees[nom] = portee
        memo = (cle, portees)
        registre._bf_gen_portees = memo
    return memo[1]


#: Le titulaire d'une fiche sensible, faute de ``_gen_owner_field`` : son auteur.
CHAMP_TITULAIRE = "create_uid"


def champs_titulaire(env, nom_modele):
    """Les chemins vers ``res.users`` qui nomment le titulaire d'une fiche de
    ``nom_modele`` (``_gen_owner_field``, ``create_uid`` par défaut)."""
    classe = env.registry.models.get(nom_modele)
    champ = getattr(classe, "_gen_owner_field", None) or CHAMP_TITULAIRE
    return (champ,) if isinstance(champ, str) else tuple(champ)


def domaine_titulaire(env, nom_modele, uid=None):
    """Les fiches de ``nom_modele`` dont ``uid`` (l'appelant) est titulaire."""
    uid = env.uid if uid is None else uid
    return expression.OR([[(champ, "=", uid)] for champ in champs_titulaire(env, nom_modele)])


def est_titulaire(env, nom_modele, res_id, uid):
    """Vrai si ``uid`` est titulaire de la fiche ``(nom_modele, res_id)``,
    une fiche d'un modèle sensible."""
    if nom_modele not in portees_sensibles(env) or not uid:
        return False
    try:
        rid = int(res_id)
    except (TypeError, ValueError):
        return False
    Modele = env[nom_modele].sudo().with_context(active_test=False)
    return bool(Modele.search_count([("id", "=", rid)] + domaine_titulaire(env, nom_modele, uid),
                                    limit=1))


def libelles_portees(env):
    """``{portée: libellé}``, dans la langue de l'appelant.

    Plusieurs modules déclarent la même portée (la carte d'urgence de la
    famille prend celle de Healthy Fox) : le libellé du module qui porte le nom
    de la portée l'emporte, puis le premier dans l'ordre des noms de modèles.
    Le texte du consentement (et son empreinte) ne dépend donc pas de l'ordre
    du registre."""
    trouves = {}
    for nom in sorted(portees_sensibles(env)):
        portee = portees_sensibles(env)[nom]
        classe = env.registry[nom]
        libelle = getattr(classe, "_gen_scope_label", None)
        if not libelle:
            continue
        rang = 0 if getattr(classe, "_original_module", None) == portee.split(".")[0] else 1
        if portee not in trouves or rang < trouves[portee][0]:
            trouves[portee] = (rang, str(libelle))
    return {portee: trouves[portee][1] if portee in trouves else portee
            for portee in set(portees_sensibles(env).values())}


def texte_consentement(env, portee):
    """Le texte auquel la personne consent, dans la langue de ``env``.

    Son empreinte est gardée avec le consentement : la preuve dit ce qui a été
    lu, pas seulement qu'une case a été cochée."""
    libelle = libelles_portees(env).get(portee, portee)
    return env._(
        "I allow Gen, the AI assistant of this instance, to read %(journal)s, only "
        "during my own conversations with it. Gen does not keep what it read in its "
        "memory. I can withdraw this permission at any time: from then on Gen reads "
        "nothing more, and what it already answered stays in my conversations.",
        journal=libelle)


def portees_instance(env):
    """Les portées que l'INSTANCE ouvre à Gen (première porte). Vide par défaut."""
    brut = env["ir.config_parameter"].sudo().get_param(PARAM_INSTANCE, "") or ""
    return frozenset(p.strip() for p in brut.split(",") if p.strip())


def empreinte(texte):
    return hashlib.sha256(texte.encode("utf-8")).hexdigest()


def portees_consenties(env, uid):
    """Les portées auxquelles ``uid`` consent en ce moment (version en vigueur,
    non retirées). En SQL : appelé DANS le calcul des règles."""
    if not uid:
        return frozenset()
    env["bf.gen.consent"].flush_model(["user_id", "scope", "version", "withdrawn_date"])
    env.cr.execute("""
        SELECT scope FROM bf_gen_consent
         WHERE user_id = %s AND version = %s AND withdrawn_date IS NULL
    """, [uid, CONSENTEMENT_VERSION])
    return frozenset(r[0] for r in env.cr.fetchall())


def _cle_memo(env):
    """Une entrée par appel, par usager et par jeton : un appel neuf relit
    toujours le consentement (le curseur d'essai vit plus longtemps qu'une
    requête)."""
    jeton = env.context.get(CLE_JETON)
    return ("bf_gen_ouvertes", id(_appel_courant()), env.uid,
            jeton if isinstance(jeton, str) else "")


def oublier(env):
    """Après un consentement donné ou retiré : on recalcule dans la transaction."""
    for cle in [c for c in env.cr.cache if isinstance(c, tuple) and c[:1] == ("bf_gen_ouvertes",)]:
        env.cr.cache.pop(cle, None)


def ouvertures(env):
    """Les portées que CET appel du canal API peut lire : celles du jeton de
    tour présenté, que la personne consent encore et que l'instance ouvre.

    🔴 Le jeton est OBLIGATOIRE : il prouve que l'appel sert un tour
    de la personne qui consent (``session.user_id = env.uid``). Sans lui, rien."""
    cle = _cle_memo(env)
    memo = env.cr.cache
    appel = _appel_courant()
    if cle in memo and memo[cle][0] is appel:
        return memo[cle][1]
    portees = frozenset()
    instance = portees_instance(env)
    jeton = env.context.get(CLE_JETON)
    if instance and isinstance(jeton, str) and 20 <= len(jeton) <= 200:
        env["claude.chat.message"].flush_model(
            ["gen_grant_hash", "gen_grant_scope", "state", "runner_heartbeat", "session_id"])
        env["claude.chat.session"].flush_model(["user_id"])
        env.cr.execute("""
            SELECT m.gen_grant_scope
              FROM claude_chat_message m
              JOIN claude_chat_session s ON s.id = m.session_id
             WHERE m.gen_grant_hash = %s
               AND m.state = 'pending'
               AND s.user_id = %s
               AND m.runner_heartbeat > (now() at time zone 'utc') - make_interval(secs => %s)
        """, [empreinte(jeton), env.uid, JETON_SIGNE_DE_VIE_SECONDES])
        accordees = set()
        for (texte,) in env.cr.fetchall():
            accordees.update(p.strip() for p in (texte or "").split(",") if p.strip())
        if accordees:
            portees = frozenset(accordees & portees_consenties(env, env.uid) & instance)
    # L'identité de l'appel accompagne la valeur : `id()` d'un objet libéré
    # peut resservir à l'appel suivant sur le même curseur.
    memo[cle] = (appel, portees)
    return portees


def domaine_verrou(env, nom_modele, mode):
    """Le domaine à AJOUTER aux règles de ``nom_modele``, ou ``None``."""
    portees = portees_sensibles(env)
    if not portees:
        return None
    if nom_modele not in portees and nom_modele not in COMPAGNONS \
            and nom_modele not in CONVERSATIONS:
        return None
    if canal(env) != CANAL_API:
        return None
    if nom_modele in COMPAGNONS and nom_modele not in portees:
        # Les compagnons restent fermés même avec le consentement : Gen lit les
        # fiches de la personne, pas leur fil (choix de conception).
        champs = COMPAGNONS[nom_modele]
        champs = champs if isinstance(champs, tuple) else (champs,)
        return [(champ, "not in", sorted(portees)) for champ in champs]
    # Le consentement et le jeton ouvrent la LECTURE, jamais l'écriture.
    ouvertes = ouvertures(env) if mode == "read" else frozenset()
    if nom_modele in portees:
        if portees[nom_modele] in ouvertes:
            # Ses propres fiches, jamais la portée entière.
            return domaine_titulaire(env, nom_modele)
        return list(expression.FALSE_DOMAIN)
    if nom_modele in CONVERSATIONS:
        if mode != "read" or not api_externe(env):
            return None
        prefixe = CONVERSATIONS[nom_modele]
        if not ouvertes:
            return [(prefixe + "gen_private", "=", False)]
        # Une conversation privée ne se rend que si le jeton ouvre TOUTES les
        # portées qu'elle a pu lire : son champ (trié, joint par des virgules)
        # doit être l'un des sous-ensembles des portées ouvertes. Vide : elle
        # n'a lu aucune portée, un jeton vivant de sa personne suffit.
        return ["|", (prefixe + "gen_private", "=", False),
                (prefixe + "gen_read_scopes", "in", [False] + sous_ensembles(ouvertes))]
    return None


def sous_ensembles(portees):
    """Chaque sous-ensemble non vide de ``portees``, trié et joint par des
    virgules : la forme sous laquelle une conversation retient ses portées."""
    triees = sorted(portees)
    return [",".join(c) for n in range(1, len(triees) + 1)
            for c in itertools.combinations(triees, n)]


def joindre_portees(portees):
    """La forme stockée de ``gen_read_scopes`` : triée, sans doublon, ou False."""
    propres = sorted({p.strip() for p in portees if p and p.strip()})
    return ",".join(propres) or False


def lire_portees(texte):
    return {p.strip() for p in (texte or "").split(",") if p.strip()}


def exiger_hors_api(env, message):
    if not env.su and canal(env) == CANAL_API:
        raise AccessError(message)


class _SurRegistre:
    """Un environnement réduit à son registre : ``portees_sensibles`` n'en lit
    pas plus, et le contrôle d'entrée RPC n'a pas encore d'environnement."""
    __slots__ = ("registry",)

    def __init__(self, registre):
        self.registry = registre


def garder_appel_externe(service, methode_rpc, params, registre=None, verifier=None):
    """À l'entrée de l'API externe (``envelopper_execute``) : sur un modèle
    sensible, seules les méthodes de ``METHODES_DE_LECTURE`` passent, qu'il y
    ait un jeton de tour ou non. Le reste est refusé AVANT tout appel, par une
    erreur d'accès qui ne nomme aucune fiche.

    🔴 Une méthode publique
    qui écrit en ``sudo`` passe à côté des règles d'accès, donc du verrou.
    L'assistant du lien de la gardienne publiait la carte d'urgence (santé
    comprise) ; ``action_effacer`` effaçait une personne suivie et ses fiches.

    L'identité est vérifiée AVANT le refus (``verifier``, le contrôle d'Odoo) :
    un appel sans identité valable n'apprend pas quels modèles sont sensibles
    ici. Sur le chemin permis, rien n'est vérifié deux fois : ``dispatch``
    d'Odoo s'en charge."""
    if service != "object" or methode_rpc not in ("execute", "execute_kw"):
        return
    if not isinstance(params, (list, tuple)) or len(params) < 5:
        return  # Odoo refuse lui-même un appel mal formé
    base, modele, methode = params[0], params[3], params[4]
    if not isinstance(modele, str) or not isinstance(methode, str):
        return  # idem : `env.get` ou `getattr` lèvent dans Odoo
    if methode in METHODES_DE_LECTURE:
        return
    if registre is None:
        from odoo.modules.registry import Registry
        registre = Registry(base)
    if modele not in portees_sensibles(_SurRegistre(registre)):
        return
    if verifier is None:
        from odoo.service import security
        verifier = security.check
    uid = int(params[1])
    verifier(base, uid, params[2])
    raise AccessError(message_lecture_seule(registre, uid))


def message_lecture_seule(registre, uid):
    """Le refus, dans la langue de la personne. Il ne nomme ni le modèle ni
    une fiche."""
    # En lecture seule : /jsonrpc tient déjà un curseur en lecture seule, et
    # Odoo refuse d'en ouvrir un en écriture à côté.
    with registre.cursor(readonly=True) as cr:
        env = api.Environment(cr, uid, {})
        env = env(context={"lang": env.user.sudo().lang or "en_US"})
        return env._(
            "Through the external API, a sensitive journal is read only: this call "
            "is refused.")


def _identite_deja_verifiee(base, uid, mdp):
    """À l'entrée d'``execute``, ``dispatch`` d'Odoo a déjà vérifié l'identité
    (``security.check``) : rien n'est vérifié deux fois."""


#: Le modèle qui dit que le module est installé sur la base appelée.
MODELE_TEMOIN = "bf.gen.consent"


def garder_execute(d_origine, registre_de=None):
    """L'``execute`` de l'API externe, gardé : la marque du canal ``api`` et la
    garde d'entrée, sur une base où le module est installé.

    🔴 Jusqu'en 1.48.0, la marque se posait dans un héritage du
    contrôleur RPC. Or une requête qu'Odoo ne rattache à aucune base (plusieurs
    bases, sans ``dbfilter`` qui en retienne une seule) passe par
    ``_serve_nodb``, dont le routage ne connaît que les modules ``server_wide``
    (``base``, ``web``) : l'héritage n'y était pas, le canal valait ``serveur``
    et le verrou s'ouvrait à un script muni d'une clé API.

    Ici, rien ne dépend du routage. ``/xmlrpc``, ``/xmlrpc/2`` et ``/jsonrpc``
    passent tous par ``odoo.service.model.dispatch``, qui vérifie l'identité
    (``security.check``, ce qui charge le registre, donc ce module), puis
    appelle ``execute`` par son nom global, relu à chaque appel. Le tout
    premier appel d'un processus est donc gardé, lui aussi.

    La garde se lève hors des bases où le module n'est pas installé : le
    processus est partagé entre les bases d'une instance, et un module qui se
    déclare sensible sans Gen ne doit pas y perdre ses écritures."""
    if registre_de is None:
        from odoo.modules.registry import Registry as registre_de

    @functools.wraps(d_origine)
    def execute(db, uid, obj, method, *args, **kw):
        registre = registre_de(db)
        if MODELE_TEMOIN not in registre:
            return d_origine(db, uid, obj, method, *args, **kw)
        garder_appel_externe("object", "execute", [db, uid, None, obj, method],
                             registre=registre, verifier=_identite_deja_verifiee)
        with appel_api():
            return d_origine(db, uid, obj, method, *args, **kw)

    execute._bf_gen_garde = d_origine
    return execute


def envelopper_execute():
    """Pose la garde sur ``odoo.service.model.execute``, une fois par processus."""
    from odoo.service import model as service_model
    if getattr(service_model.execute, "_bf_gen_garde", None) is None:
        service_model.execute = garder_execute(service_model.execute)


def preparer_tour(env, session, pending, payload):
    """Au départ d'un tour : conversation privée, jeton, et contexte de fiche.

    * La personne a un consentement que l'instance ouvre : un jeton part dans
      la charge (``gen_grant``), la conversation devient privée, et le pont
      lance ce tour SANS auto-mémoire.
    * La conversation est rattachée à une fiche sensible dont la portée n'est
      pas ouverte : le contexte de la fiche (nom, adresse) ne part pas.
    * Une conversation privée le dit au pont (``gen_private``), qui coupe
      l'auto-mémoire pour tous ses tours, même sans jeton : sa transcription
      porte ce qu'elle a lu. Elle retient les portées qu'elle a pu lire
      (``gen_read_scopes``).

    🔴 Le jeton voyage EN CLAIR dans la charge du tour, donc dans
    ``turn_payload`` du message en cours (réservé à l'administration système),
    le temps du tour : une reprise automatique en a besoin. La fin du tour
    vide ``turn_payload`` ; seule l'empreinte reste, et elle ne vaut plus rien
    une fois le tour fini.

    Appelé par les trois points de départ (bureau en flux, bureau sans flux,
    et `launch_background_turn`, que partagent le téléphone et « Envoyer vers
    Gen »), APRÈS la création du message en cours. Ne lève jamais : en cas
    d'échec, aucun jeton ne part, le contexte sensible non plus.
    """
    try:
        portees = portees_sensibles(env)
        if not portees:
            return
        session_su = session.sudo()
        portee_fiche = session_su.gen_scope
        consenties = portees_consenties(env, session_su.user_id.id)
        ouvrables = consenties & portees_instance(env)
        if (portee_fiche or consenties) and not session_su.gen_private:
            session_su.write({"gen_private": True})
        # Ce que la conversation a pu lire : la portée de sa fiche, plus celles
        # de chaque jeton émis pour ses tours. Écrit AVANT que le jeton parte.
        lues = lire_portees(session_su.gen_read_scopes)
        if portee_fiche:
            lues.add(portee_fiche)
        if ouvrables and pending:
            lues |= ouvrables
        if lues != lire_portees(session_su.gen_read_scopes):
            session_su.write({"gen_read_scopes": joindre_portees(lues)})
        if ouvrables and pending:
            jeton = secrets.token_urlsafe(32)
            pending.sudo().write({"gen_grant_hash": empreinte(jeton),
                                  "gen_grant_scope": ",".join(sorted(ouvrables))})
            payload["gen_grant"] = {"token": jeton, "scopes": sorted(ouvrables)}
        contexte = payload.get("context") or {}
        modele_ctx = contexte.get("model") if isinstance(contexte, dict) else None
        portee_ctx = portees.get(modele_ctx) or portee_fiche
        if portee_ctx and portee_ctx not in (ouvrables if pending else frozenset()):
            payload.pop("context", None)
        elif portee_ctx:
            # Portée ouverte : le nom ne part que d'une fiche dont la personne est
            # titulaire. La carte d'un autre membre du foyer,
            # ouverte à l'écran, ne se nomme pas au modèle.
            if modele_ctx in portees:
                fiche = (modele_ctx, contexte.get("res_id"))
            else:
                fiche = (session_su.res_model, session_su.res_id)
            if not est_titulaire(env, fiche[0], fiche[1], session_su.user_id.id):
                payload.pop("context", None)
        if session_su.gen_private:
            payload["gen_private"] = True
    except Exception:  # noqa: BLE001
        _logger.warning("Gen : préparation du verrou impossible", exc_info=True)
        payload.pop("gen_grant", None)
        if pending:
            try:
                pending.sudo().write({"gen_grant_hash": False, "gen_grant_scope": False})
            except Exception:  # noqa: BLE001
                pass
        contexte = payload.get("context") or {}
        if isinstance(contexte, dict) and contexte.get("model") in portees_sensibles(env):
            payload.pop("context", None)
        payload["gen_private"] = True


#: Une pièce jointe de Gen EN ATTENTE (téléversée, pas encore partie avec un
#: tour) : ``controllers/pieces.py``.
MODELE_PIECE = "claude.chat.message"


def domaine_pieces_en_attente(env):
    """À l'API externe, une pièce de
    Gen en attente (``res_model = claude.chat.message``, ``res_id = 0``) n'est
    lisible que par celle ou celui qui l'a créée, administrateurs compris. Odoo
    la laisse lire aux administrateurs système (``ir.attachment.check``) ; son
    texte, déjà lu, attend dans ``index_content``. ``None`` hors API externe :
    l'écran (l'auteur, l'administration) ne change pas."""
    if not api_externe(env):
        return None
    return ["|", "|", ("res_model", "!=", MODELE_PIECE), ("res_id", "!=", 0),
            ("create_uid", "=", env.uid)]


class IrRule(models.Model):
    _inherit = "ir.rule"

    @api.model
    def _compute_domain(self, model_name, mode="read"):
        domaine = super()._compute_domain(model_name, mode)
        verrou = domaine_verrou(self.env, model_name, mode)
        if verrou:
            domaine = expression.AND([domaine, verrou]) if domaine else verrou
        if model_name == "ir.attachment":
            pieces = domaine_pieces_en_attente(self.env)
            if pieces:
                domaine = expression.AND([domaine, pieces]) if domaine else pieces
        return domaine


class IrConfigParameter(models.Model):
    """🔴 La porte d'instance ne s'ouvre pas par l'API : un Gen qui parle sous
    l'identité partagée (un administrateur) l'ouvrirait lui-même. Elle se règle
    à l'écran, ou en coquille Odoo. La fermer (vider la liste) passe partout."""
    _inherit = "ir.config_parameter"

    def _bf_gen_garde_porte(self, cle, valeur=None):
        if cle != PARAM_INSTANCE or self.env.su or canal(self.env) != CANAL_API:
            return
        if valeur is not None and not str(valeur or "").strip():
            return  # refermer est toujours permis
        raise AccessError(_(
            "Which journals Gen may read on this instance is set on screen, not "
            "through the API."))

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            self._bf_gen_garde_porte(vals.get("key"), vals.get("value"))
        return super().create(vals_list)

    def write(self, vals):
        for rec in self:
            self._bf_gen_garde_porte(vals.get("key", rec.key), vals.get("value", rec.value))
        return super().write(vals)



class BfGenConsent(models.Model):
    """Le registre des consentements à Gen, un par personne et par portée.

    Comme le consentement à l'avis d'activation de Healthy Fox : une preuve
    datée (date, version, langue, empreinte du texte lu), que seule la personne
    lit, administrateurs compris. Le retrait pose une date et n'efface rien ;
    l'effacement est une procédure sur demande (superutilisateur)."""
    _name = "bf.gen.consent"
    _description = "Gen consent to a sensitive journal"
    _rec_name = "scope"
    _order = "given_date desc, id desc"

    user_id = fields.Many2one(
        "res.users", string="Person", required=True, readonly=True, index=True,
        default=lambda self: self.env.user, ondelete="cascade")
    scope = fields.Char(string="Journal", required=True, readonly=True)
    scope_label = fields.Char(string="What Gen may read", compute="_compute_scope_label")
    given_date = fields.Datetime(string="Given on", readonly=True, required=True,
                                 default=fields.Datetime.now)
    version = fields.Char(string="Text version", readonly=True, required=True,
                          default=CONSENTEMENT_VERSION)
    lang = fields.Char(string="Language", readonly=True)
    text_sha256 = fields.Char(string="Fingerprint of the text read", readonly=True)
    withdrawn_date = fields.Datetime(string="Withdrawn on", readonly=True, copy=False)
    active_consent = fields.Boolean(string="In force", compute="_compute_active_consent")

    def init(self):
        # Un seul consentement en vigueur par personne et par portée : un second
        # « oui » ne crée pas de doublon, et le retrait libère la place.
        self.env.cr.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS bf_gen_consent_un_en_vigueur
                ON bf_gen_consent (user_id, scope, version)
             WHERE withdrawn_date IS NULL
        """)

    @api.depends("scope")
    def _compute_scope_label(self):
        libelles = libelles_portees(self.env)
        for rec in self:
            rec.scope_label = libelles.get(rec.scope, rec.scope)

    @api.depends("version", "withdrawn_date")
    def _compute_active_consent(self):
        for rec in self:
            rec.active_consent = rec.version == CONSENTEMENT_VERSION and not rec.withdrawn_date

    @api.model
    def _scopes(self):
        return set(portees_sensibles(self.env).values())

    @api.model
    def _gen_instance_open(self, scope):
        """La première porte : l'instance ouvre-t-elle cette portée à Gen ?"""
        return scope in portees_instance(self.env)

    @api.model
    def _gen_consent_text(self, scope):
        return texte_consentement(self.env, scope)

    @api.model_create_multi
    def create(self, vals_list):
        # 🔴 À l'écran, par la personne, sous sa propre session : jamais par l'API
        # (Gen s'accorderait lui-même la lecture), jamais en superutilisateur,
        # jamais pendant une incarnation, jamais pour quelqu'un d'autre.
        if not a_l_ecran_de_la_personne(self.env) and not self._hors_requete():
            raise AccessError(_(
                "Consent to Gen is given on screen, by the person. It cannot be "
                "given through the API."))
        connues = self._scopes()
        instance = portees_instance(self.env)
        langue = self.env.lang or self.env.user.lang or "en_US"
        propres = []
        for vals in vals_list:
            portee = vals.get("scope")
            if portee not in connues:
                raise ValidationError(_("Unknown journal: %s", portee))
            if portee not in instance:
                raise UserError(_(
                    "Gen is closed to this journal on this instance. Your consent "
                    "cannot open it."))
            texte = texte_consentement(self.with_context(lang=langue).env, portee)
            # Tout est posé par le serveur : rien de ce qu'apporte l'appelant
            # (ni la date, ni la version, ni la personne) n'est cru.
            propres.append({
                "scope": portee, "user_id": self.env.uid,
                "given_date": fields.Datetime.now(), "version": CONSENTEMENT_VERSION,
                "lang": langue, "text_sha256": empreinte(texte), "withdrawn_date": False,
            })
        records = super().create(propres)
        oublier(self.env)
        return records

    @api.model
    def _hors_requete(self):
        """Code serveur sans requête (essais, coquille Odoo) sous l'uid de la
        personne : permis, jamais en superutilisateur. Une requête HTTP qui
        n'est pas l'écran de la personne n'entre jamais ici."""
        return not self.env.su and not request and getattr(_FIL, "appel", None) is None

    def write(self, vals):
        # Seul le retrait s'écrit, par tous les canaux (retirer ne peut que
        # refermer), et seulement par la personne elle-même ou le serveur.
        if self.env.su:
            res = super().write(vals)
            oublier(self.env)
            return res
        if set(vals) - {"withdrawn_date"} or not vals.get("withdrawn_date"):
            raise AccessError(_("A consent to Gen is withdrawn, never changed."))
        if any(rec.user_id.id != self.env.uid for rec in self):
            raise AccessError(_("Only the person withdraws their own consent."))
        a_retirer = self.filtered(lambda r: not r.withdrawn_date)
        res = super(BfGenConsent, a_retirer).write({"withdrawn_date": fields.Datetime.now()})
        oublier(self.env)
        return res

    def unlink(self):
        # La preuve ne s'efface pas d'un geste : le retrait la date.
        if not self.env.su:
            raise AccessError(_(
                "A consent to Gen is withdrawn, not deleted: the record keeps the "
                "proof of what was allowed and when."))
        res = super().unlink()
        oublier(self.env)
        return res

    @api.model
    def _gen_has_consent(self, scope, user=None):
        user = user or self.env.user
        return scope in portees_consenties(self.env, user.id)

    @api.model
    def _gen_set_consent(self, scope, given):
        """Donne ou retire le consentement de la personne courante."""
        en_vigueur = self.search([("user_id", "=", self.env.uid), ("scope", "=", scope),
                                  ("withdrawn_date", "=", False)])
        en_vigueur = en_vigueur.filtered("active_consent")
        if given and not en_vigueur:
            # Deux « oui » simultanés (deux onglets) : le second bute sur l'index
            # unique partiel. Le consentement est en vigueur, c'est ce qu'il
            # voulait : point de sauvegarde, et pas d'erreur 500 (comme
            # `action_accept` de l'avis d'activation de Healthy Fox).
            try:
                with self.env.cr.savepoint():
                    self.create({"scope": scope})
            except UniqueViolation:
                oublier(self.env)
        elif not given:
            # Les anciennes versions encore ouvertes se retirent aussi.
            self.search([("user_id", "=", self.env.uid), ("scope", "=", scope),
                         ("withdrawn_date", "=", False)]).write(
                {"withdrawn_date": fields.Datetime.now()})
        return bool(given)


envelopper_execute()
