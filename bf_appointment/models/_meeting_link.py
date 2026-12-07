"""Le lien de rencontre fourni par le demandeur (18.0.3.2.0).

Fichier sans modèle, comme `_crypto` et `_sms_text` : le contrôleur public, le
champ du formulaire et la réservation lisent le même contrôle, et l'importer ne
déplace aucune classe dans l'ordre de chargement des modèles.

🔴 Ce lien vient d'un formulaire PUBLIC et repart sous le bouton « Rejoindre la
réunion » de courriels à la marque de la maison, à l'adresse tapée puis aux
invités que cette personne confirme. Un hôte quelconque en ferait un relais
d'hameçonnage : seuls passent les hôtes d'un service de visioconférence connu
(`MEETING_LINK_HOSTS`), plus ceux que l'administrateur ajoute au paramètre
système `bf_appointment.meeting_link_hosts`. Le limiteur de débit du formulaire
ne suffit pas : il vit en mémoire par processus et tombe en changeant d'adresse.
"""
import re
from urllib.parse import urlsplit

_MEETING_LINK_RE = re.compile(r"^https://[^\s\x00-\x1f\x7f<>\"'`\\]+$", re.I)
_MEETING_LINK_MAX = 2000
_HOST_RE = re.compile(r"^(?=.{4,253}$)([a-z0-9-]{1,63}\.)+[a-z][a-z0-9-]{1,62}$", re.I)

#: Hôtes permis d'office. Un hôte vaut pour lui-même et pour ses sous-domaines
#: (`us02web.zoom.us`, `maboite.webex.com`), jamais pour un domaine qui le
#: contient (`zoom.us.pirate.example`) ni qui s'y termine (`pirate-zoom.us`).
#: ⚠️ Rien de plus large qu'un service de visio : `google.com` ou
#: `microsoft.com` en entier porteraient des redirections ouvertes.
MEETING_LINK_HOSTS = (
    # Microsoft Teams (travail, grand public, nouveau domaine, nuages gouvernementaux)
    "teams.microsoft.com", "teams.live.com", "teams.cloud.microsoft", "teams.microsoft.us",
    # Zoom
    "zoom.us", "zoom.com", "zoomgov.com",
    # Cisco Webex
    "webex.com",
    # Google Meet
    "meet.google.com",
    # GoTo Meeting
    "gotomeeting.com", "gotomeet.me", "meet.goto.com",
    # RingCentral
    "v.ringcentral.com", "meetings.ringcentral.com",
    # Whereby, Jitsi public
    "whereby.com", "meet.jit.si",
)
MEETING_LINK_HOSTS_PARAM = "bf_appointment.meeting_link_hosts"

#: Motifs de refus rendus par `meeting_link_problem`.
PROBLEME_FORME = "forme"
PROBLEME_HOTE = "hote"


def meeting_link_hosts(env):
    """Les hôtes permis : la liste d'office, plus ceux du paramètre système.

    Le paramètre porte des hôtes séparés par des virgules, des espaces ou des
    retours de ligne. Une entrée qui n'est pas un nom d'hôte complet (un joker,
    une adresse, un domaine de premier niveau seul) est ignorée : une faute de
    frappe ne doit pas ouvrir le champ à tout le monde.
    """
    brut = env["ir.config_parameter"].sudo().get_param(MEETING_LINK_HOSTS_PARAM) or ""
    ajouts = []
    for entree in re.split(r"[\s,;]+", brut):
        hote = entree.strip().lower().lstrip(".")
        if hote and _HOST_RE.match(hote) and hote not in ajouts:
            ajouts.append(hote)
    return MEETING_LINK_HOSTS + tuple(h for h in ajouts if h not in MEETING_LINK_HOSTS)


def _hote_permis(hote, hotes):
    hote = (hote or "").lower()
    return any(hote == permis or hote.endswith("." + permis) for permis in hotes)


def meeting_link_problem(value, hosts=MEETING_LINK_HOSTS):
    """Pourquoi la saisie ne peut pas servir de lien : `""` si elle le peut.

    `PROBLEME_FORME` : ce n'est pas une adresse `https` complète et propre.
    `PROBLEME_HOTE` : l'adresse est bien formée, mais son hôte n'est pas celui
    d'un service de visioconférence permis. Les deux se disent différemment à
    la personne : elle ne corrige pas une faute de frappe comme un fournisseur
    que nous ne reconnaissons pas.
    """
    value = (value or "").strip()
    if not value or len(value) > _MEETING_LINK_MAX:
        return PROBLEME_FORME
    if not value.isascii() or not _MEETING_LINK_RE.match(value):
        return PROBLEME_FORME
    try:
        parts = urlsplit(value)
        host = parts.hostname or ""
        parts.port  # noqa: B018 (lève sur un port hors bornes)
    except ValueError:
        return PROBLEME_FORME
    if parts.username or parts.password or "@" in parts.netloc:
        return PROBLEME_FORME
    if not _HOST_RE.match(host):
        return PROBLEME_FORME
    if not _hote_permis(host, hosts or ()):
        return PROBLEME_HOTE
    return ""


def clean_meeting_link(value, hosts=MEETING_LINK_HOSTS):
    """Le lien de rencontre saisi, tel qu'il peut servir, sinon False.

    `hosts` : les hôtes permis. Là où un environnement existe, passer
    `meeting_link_hosts(env)` pour compter ceux du paramètre système.
    """
    if meeting_link_problem(value, hosts):
        return False
    return (value or "").strip()
