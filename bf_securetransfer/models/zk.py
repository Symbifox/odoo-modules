"""« Message seul » à connaissance nulle.

Un message sans fichier est chiffré dans le navigateur de l'expéditeur
(AES-GCM 256, WebCrypto) ; la clé voyage dans l'ancre du lien (``/s/<jeton>#<clé>``),
que le navigateur n'envoie jamais au serveur. Odoo ne stocke que le chiffré.

Format du chiffré, identique côté navigateur (``static/src/js/st_zk_crypto.js``)
et côté serveur (``seal``) : ``v1.<iv>.<chiffré+étiquette>``, en base64url sans
remplissage ; l'iv fait 12 octets, la clé 32. Les données associées ``AAD`` lient
le chiffré à ce format : un chiffré d'une autre application ne s'ouvre pas ici.

``seal`` sert les messages que le SERVEUR compose et connaît déjà (la remise du
mot de passe d'un mandat, module pont) : la connaissance nulle y protège ce qui
est stocké, pas ce que le serveur sait. ``open_ciphertext`` ne sert qu'aux essais :
aucun chemin de production ne déchiffre un message.
"""
import base64
import re
import secrets

AAD = b"bf_securetransfer:zk:v1"
# 2 000 caractères au plus en clair (MAX_MESSAGE_LEN), jusqu'à 4 octets chacun en
# UTF-8, plus l'étiquette de 16 octets : 8 016 octets, 10 688 caractères base64url.
MAX_CIPHERTEXT_LEN = 12000
_CIPHERTEXT_RE = re.compile(r"\Av1\.[A-Za-z0-9_-]{16}\.[A-Za-z0-9_-]{22,}\Z")
_KEY_RE = re.compile(r"\A[A-Za-z0-9_-]{43}\Z")


def b64u(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def unb64u(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def valid_ciphertext(value):
    """Un chiffré bien formé (la forme seulement : le serveur ne peut pas, et ne
    doit pas, vérifier qu'il s'ouvre)."""
    return (
        isinstance(value, str)
        and len(value) <= MAX_CIPHERTEXT_LEN
        and bool(_CIPHERTEXT_RE.match(value))
    )


def valid_key(value):
    """Une clé AES-256 en base64url (43 caractères, 32 octets)."""
    if not isinstance(value, str) or not _KEY_RE.match(value):
        return False
    try:
        return len(unb64u(value)) == 32
    except (ValueError, TypeError):
        return False


def seal(plaintext):
    """``(chiffré, clé)`` d'un texte que le serveur compose lui-même.

    Import paresseux : ``cryptography`` est dans l'image des locataires qui
    portent pyHanko, mais rien d'autre dans ce module n'en a besoin."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    key = secrets.token_bytes(32)
    iv = secrets.token_bytes(12)
    sealed = AESGCM(key).encrypt(iv, plaintext.encode("utf-8"), AAD)
    return "v1.%s.%s" % (b64u(iv), b64u(sealed)), b64u(key)


def open_ciphertext(ciphertext, key):
    """Le texte d'un chiffré. ⚠ Pour les essais seulement."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    _version, iv, sealed = ciphertext.split(".")
    return AESGCM(unb64u(key)).decrypt(unb64u(iv), unb64u(sealed), AAD).decode("utf-8")


def add_key_to_links(text, token, key):
    """``text`` dont chaque lien ``/s/<token>`` porte l'ancre ``#<key>``, et le
    nombre de liens touchés. Un lien qui porte déjà une ancre est laissé tel quel."""
    pattern = re.compile(r"/s/%s(?![0-9A-Za-z#/])" % re.escape(token))
    return pattern.subn("/s/%s#%s" % (token, key), text or "")
