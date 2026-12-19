"""18.0.13.0.0: storages on another server, and what reads them.

Two kinds join the household's own Nextcloud:

* WebDAV: a folder on another server, most often another Nextcloud (a relative's, a club's), read
  with a user name and an app password. Another Nextcloud gives its file ids, checksums and photo
  metadata in the listing; any other WebDAV server gives names and sizes only.
* SFTP: a folder on a server reached over SSH. Its key is checked against a fingerprint the person
  confirmed, BEFORE the password or the key is sent; an unknown key is never trusted by itself.

Nothing here writes to those servers: a photo is only read there. Once it is kept, it is copied
into the household's Nextcloud (bf.photo.contribution._cron_copy_kept), where the viewer, the
downloads, the pages and the batches read it like any other.

A server is reached from Odoo's own network: an address that is not a public one (loopback,
link-local, private, shared 100.64.0.0/10, reserved…) is refused unless the person who administers
the instance allows it (PRIVATE_PARAM). The address is checked when the name is resolved AND on
the socket actually connected (guarded_session, sftp_open): a name that resolves elsewhere the
second time is still refused. Redirections are never followed, so a server cannot send the
credentials, or the request, elsewhere.
"""
import base64
import hashlib
import hmac
import io
import ipaddress
import logging
import re
import socket
import stat
import time
from datetime import datetime, timezone

import requests
from PIL import Image, ImageOps
from urllib3.connection import HTTPConnection, HTTPSConnection
from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool

_logger = logging.getLogger(__name__)

REMOTE_KINDS = ("webdav", "sftp")
# "1": servers on private networks (a NAS at home, the container next door) may be read.
PRIVATE_PARAM = "bf_photos.remote_private_allowed"
# Where kept photos are copied in the household's Nextcloud, under a folder per storage.
COPY_ROOT_PARAM = "bf_photos.copy_root"
DEFAULT_COPY_ROOT = "/Photos/Imported"
CONNECT_TIMEOUT = 20
READ_TIMEOUT = 60
# A file read whole on another server (its SHA-1, its preview, its EXIF), up to this size.
READ_MAX_BYTES = 200 * 1024 ** 2
# Past this size, the SHA-1 is computed but no preview is made (the image would sit in memory).
THUMB_MAX_BYTES = 60 * 1024 ** 2
CHUNK = 1024 * 1024
# A whole transfer, at most (the socket's own timeout bounds each read, not their sum): a photo read
# for its proposal, and one copied into the household's Nextcloud.
READ_SECONDS = 180
COPY_TRANSFER_SECONDS = 600
# A preview is made up to this many pixels (Odoo's own limit for an image): a small file can
# hold a huge picture that would fill the memory once decoded.
THUMB_MAX_PIXELS = 50_000_000
# A folder tree read over SFTP or a plain WebDAV server, one folder at a time: at most this many
# folders and entries per check, so a storage pointed at "/" cannot run for ever.
MAX_FOLDERS = 5000
# one answer of another server (a folder's listing, Depth 1), at most
LIST_MAX_BYTES = 64 * 1024 ** 2
MAX_ENTRIES = 200000


class RemoteRefused(Exception):
    """A server that may not be reached, or that refused: the message is shown on the storage."""


def private_allowed(env):
    return (env["ir.config_parameter"].sudo().get_param(PRIVATE_PARAM) or "").strip() in ("1", "True", "true")


def within(chunks, seconds):
    """`chunks`, stopped with a TimeoutError once the transfer takes more than `seconds`."""
    end = time.monotonic() + seconds
    try:
        for chunk in chunks:
            if time.monotonic() > end:
                raise TimeoutError(f"transfer longer than {seconds} s")
            yield chunk
    finally:
        close = getattr(chunks, "close", None)
        if close:
            close()


def to_int(text):
    """A size as a server wrote it, or None: digits only (« ² » is a digit to str.isdigit)."""
    text = (text or "").strip()
    return int(text) if re.fullmatch(r"[0-9]{1,18}", text) else None


# IPv6 ranges that reach IPv4 or local networks although Python may call them global: NAT64
# (64:ff9b::/96 and the local 64:ff9b:1::/48), IPv4-compatible (::/96), site-local (fec0::/10)
NOT_PUBLIC_V6 = tuple(ipaddress.ip_network(n) for n in ("64:ff9b::/96", "64:ff9b:1::/48", "::/96", "fec0::/10"))


def public_address(addr):
    """Is `addr` an address of the public Internet (not loopback, private, shared, reserved…)?"""
    ip = ipaddress.ip_address(addr.split("%")[0])
    if ip.version == 6:
        if ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        elif any(ip in net for net in NOT_PUBLIC_V6):
            return False
    return ip.is_global and not ip.is_multicast


def refuse_private(env, host):
    raise RemoteRefused(env._(
        "The server %s is on a private network: reading it must be allowed by the person "
        "who administers this instance.", host))


def check_host(env, host, port):
    """The addresses `host` resolves to, once checked. Refuses a host that is not on the public
    Internet unless PRIVATE_PARAM allows it."""
    host = (host or "").strip()
    if not host:
        raise RemoteRefused(env._("The server's address is missing."))
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError) as e:
        raise RemoteRefused(env._("The server %s cannot be found.", host)) from e
    addresses = []
    for info in infos:
        addr = info[4][0]
        if addr not in addresses:
            addresses.append(addr)
    if not private_allowed(env):
        for addr in addresses:
            if not public_address(addr):
                refuse_private(env, host)
    return addresses


def check_peer(env, sock, host):
    """The socket is connected where it may be: checked on the address really reached, after the
    name was resolved again by whoever opened it (a name may answer otherwise the second time)."""
    if private_allowed(env):
        return
    try:
        peer = sock.getpeername()[0]
    except OSError as e:
        raise RemoteRefused(env._("The server %s cannot be found.", host)) from e
    if not public_address(peer):
        sock.close()
        refuse_private(env, host)


def guarded_session(env):
    """A requests session whose every connection is checked on the address it reached, before
    anything (TLS included) is sent; no proxy of the environment, no redirection followed."""
    def connection(base):
        class Guarded(base):
            def _new_conn(self):
                sock = super()._new_conn()
                check_peer(env, sock, self.host)
                return sock
        return Guarded

    def pool(base, conn_base):
        return type("Guarded" + base.__name__, (base,), {"ConnectionCls": connection(conn_base)})

    class Adapter(requests.adapters.HTTPAdapter):
        def init_poolmanager(self, *args, **kwargs):
            super().init_poolmanager(*args, **kwargs)
            self.poolmanager.pool_classes_by_scheme = {
                "http": pool(HTTPConnectionPool, HTTPConnection),
                "https": pool(HTTPSConnectionPool, HTTPSConnection)}

    session = requests.Session()
    session.trust_env = False  # no proxy of the environment sees the password
    # (no max_redirects = 0: requests then fails on any 30x even when it is not followed)
    session.mount("http://", Adapter())
    session.mount("https://", Adapter())
    return session


def fingerprint(key_bytes):
    """The SHA-256 fingerprint of a server key, as ssh-keygen -l shows it: SHA256:…"""
    digest = base64.b64encode(hashlib.sha256(key_bytes).digest()).decode().rstrip("=")
    return "SHA256:" + digest


def clean_fingerprint(value):
    """A fingerprint as pasted (with or without SHA256:, its bit count, host and type around it),
    or False when there is none."""
    for word in (value or "").replace("\n", " ").split():
        word = word.strip().rstrip("=")
        if word.upper().startswith("SHA256:"):
            word = word[7:]
        if len(word) == 43 and all(c.isalnum() or c in "+/" for c in word):
            return "SHA256:" + word
    return False


def same_fingerprint(seen, confirmed):
    return bool(seen and confirmed) and hmac.compare_digest(seen.encode(), confirmed.encode())


def _ratio(value):
    try:
        return float(value[0]) / float(value[1]) if isinstance(value, tuple) else float(value)
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def _degrees(dms, ref):
    if not dms or len(dms) != 3:
        return None
    parts = [_ratio(v) for v in dms]
    if any(p is None for p in parts):
        return None
    value = parts[0] + parts[1] / 60 + parts[2] / 3600
    return -value if (ref or "").strip().upper() in ("S", "W") else value


def exif_of(img):
    """(capture time as an epoch of the camera's wall clock, as Nextcloud gives it, or "";
    (latitude, longitude, altitude) or None) read in the image's EXIF."""
    try:
        exif = img.getexif()
    except Exception:  # noqa: BLE001 - a broken EXIF block: no time, no place
        return "", None
    epoch = ""
    raw = exif.get_ifd(0x8769).get(36867) or exif.get(306)
    if isinstance(raw, bytes):
        raw = raw.decode("ascii", "ignore")
    if raw:
        try:
            local = datetime.strptime(raw.strip("\x00 ")[:19], "%Y:%m:%d %H:%M:%S")
            # the camera's wall clock, read as if it were UTC: what Nextcloud does (see taken_from)
            epoch = str(int(local.replace(tzinfo=timezone.utc).timestamp()))
        except ValueError:
            epoch = ""
    gps = exif.get_ifd(0x8825)
    lat, lon = _degrees(gps.get(2), gps.get(1)), _degrees(gps.get(4), gps.get(3))
    if lat is None or lon is None or not (-90 <= lat <= 90 and -180 <= lon <= 180) or (lat == 0 and lon == 0):
        return epoch, None
    alt = _ratio(gps.get(6)) or 0.0
    if gps.get(5) in (1, b"\x01"):
        alt = -alt
    return epoch, (round(lat, 7), round(lon, 7), round(alt, 1))


def read_photo(chunks, size):
    """{sha1, thumbnail (base64 JPEG of 256 px, or False), exif, gps} of a file read as `chunks`.

    The SHA-1 covers the whole file; the preview and the EXIF are made only up to THUMB_MAX_BYTES,
    and from the bytes alone: the file is never written to disk.
    """
    digest = hashlib.sha1()  # noqa: S324 - an identity, the one Nextcloud's clients use
    keep = size <= THUMB_MAX_BYTES
    buf = io.BytesIO() if keep else None
    total = 0
    for chunk in chunks:
        total += len(chunk)
        if total > READ_MAX_BYTES:
            return {"sha1": False, "thumbnail": False, "exif": "", "gps": None}
        digest.update(chunk)
        if buf is not None:
            if total > THUMB_MAX_BYTES:
                buf = None
            else:
                buf.write(chunk)
    info = {"sha1": digest.hexdigest(), "thumbnail": False, "exif": "", "gps": None}
    if buf is None:
        return info
    try:
        img = Image.open(io.BytesIO(buf.getvalue()))  # reads the header only
        info["exif"], info["gps"] = exif_of(img)
        if img.width * img.height > THUMB_MAX_PIXELS:
            return info  # known by its SHA-1, without a preview
        img = ImageOps.exif_transpose(img)
        img.thumbnail((256, 256))
        out = io.BytesIO()
        img.convert("RGB").save(out, "JPEG", quality=85)  # without the EXIF: no position in it
        info["thumbnail"] = base64.b64encode(out.getvalue())
    except Exception:  # noqa: BLE001 - HEIC without its codec, a damaged file: no preview, still known
        pass
    return info


class HashingReader:
    """A file-like body for an upload: reads `chunks`, hashes them, and tells its length so the
    upload carries a Content-Length (Nextcloud under PHP-FPM may store an empty file for a
    chunked upload)."""

    def __init__(self, chunks, size):
        self._chunks = iter(chunks)
        self._size = size
        self._pending = b""
        self.digest = hashlib.sha1()  # noqa: S324
        self.read_bytes = 0

    def __len__(self):
        return self._size

    def read(self, n=-1):
        while n < 0 or len(self._pending) < n:
            chunk = next(self._chunks, None)
            if chunk is None:
                break
            self.digest.update(chunk)
            self.read_bytes += len(chunk)
            self._pending += chunk
        if n < 0:
            data, self._pending = self._pending, b""
        else:
            data, self._pending = self._pending[:n], self._pending[n:]
        return data


# --- SFTP ------------------------------------------------------------------------------------

def bounded_body(env, response, limit):
    """The body of a streamed answer of another server, refused past `limit` bytes (decompressed):
    a server cannot fill the memory of Odoo with one listing."""
    try:
        try:
            announced = int(response.headers.get("Content-Length") or 0)
        except ValueError:
            announced = 0
        out = bytearray()
        if announced <= limit:
            for chunk in response.iter_content(CHUNK):
                out += chunk
                if len(out) > limit:
                    break
        if announced > limit or len(out) > limit:
            raise RemoteRefused(env._(
                "The server's answer is larger than %s MB: choose a narrower folder.", max(1, limit // 1024 ** 2)))
        return bytes(out)
    finally:
        response.close()


def paramiko_module(env):
    """paramiko, imported only when an SFTP storage is used: the module runs without it."""
    try:
        import paramiko  # noqa: PLC0415 - optional: only SFTP storages need it
    except ImportError as e:
        raise RemoteRefused(env._(
            "SFTP needs the Python package paramiko on the server, which this instance does not "
            "have: ask the person who administers it.")) from e
    return paramiko


KEY_RE = re.compile(r"-----BEGIN ([A-Z0-9 ]+)-----(.*?)-----END \1-----", re.S)
PEM_HEADERS_RE = re.compile(r"\s*Proc-Type:\s*4,ENCRYPTED\s*DEK-Info:\s*([A-Z0-9-]+),([0-9A-Fa-f]+)")


def clean_private_key(text):
    """A private key as it was pasted, with its lines put back: typed in a masked one-line field,
    its line breaks are dropped (Chrome) or made spaces (Firefox)."""
    m = KEY_RE.search(text or "")
    if not m:
        return (text or "").strip()
    kind, body, headers = m.group(1), m.group(2), ""
    h = PEM_HEADERS_RE.match(body)
    if h:  # an encrypted PEM key: its two header lines, then a blank line
        cipher = h.group(1)
        iv_len = 16 if "DES" in cipher else 32  # the IV in hex: DES 8 bytes, AES 16
        headers = f"Proc-Type: 4,ENCRYPTED\nDEK-Info: {cipher},{h.group(2)[:iv_len]}\n\n"
        body = body[h.start(2) + iv_len:]
    b64 = "".join(body.split())
    lines = "\n".join(b64[i:i + 64] for i in range(0, len(b64), 64))
    return f"-----BEGIN {kind}-----\n{headers}{lines}\n-----END {kind}-----\n"


def load_private_key(env, paramiko, text, passphrase):
    """A paramiko key from the text of an OpenSSH or PEM private key."""
    text = clean_private_key(text)
    errors = []
    for cls_name in ("Ed25519Key", "ECDSAKey", "RSAKey"):
        cls = getattr(paramiko, cls_name, None)
        if cls is None:
            continue
        try:
            return cls.from_private_key(io.StringIO(text), password=passphrase or None)
        except paramiko.PasswordRequiredException as e:
            raise RemoteRefused(env._("The private key is protected: give its passphrase as the password.")) from e
        except (paramiko.SSHException, ValueError, IndexError) as e:
            errors.append(e)
    raise RemoteRefused(env._("The private key could not be read (OpenSSH or PEM, Ed25519, ECDSA or RSA)."))


def sftp_open(env, host, port, user, password, key_text, confirmed):
    """(SFTP client, its transport), once the server's key matches the confirmed fingerprint.

    The key is read and checked before anything is sent: a server whose key is unknown, or other
    than the one confirmed, receives neither the password nor the key.
    """
    paramiko = paramiko_module(env)
    addresses = check_host(env, host, port)
    try:
        sock = socket.create_connection((addresses[0], port), timeout=CONNECT_TIMEOUT)
    except OSError as e:
        raise RemoteRefused(env._("The server %(host)s does not answer on port %(port)s.", host=host, port=port)) from e
    check_peer(env, sock, host)
    transport = paramiko.Transport(sock)
    try:
        transport.banner_timeout = CONNECT_TIMEOUT
        transport.auth_timeout = CONNECT_TIMEOUT
        try:
            transport.start_client(timeout=CONNECT_TIMEOUT)
        except (paramiko.SSHException, OSError, EOFError) as e:
            raise RemoteRefused(env._("The server %s does not speak SSH.", host)) from e
        seen = fingerprint(transport.get_remote_server_key().asbytes())
        if not confirmed:
            raise RemoteRefused(env._(
                "The server's key is not confirmed yet. It presented %s: check it with the person who "
                "runs the server, then paste it in Server key.", seen))
        if not same_fingerprint(seen, confirmed):
            raise RemoteRefused(env._(
                "The server presented the key %(seen)s, not the one confirmed (%(confirmed)s): nothing "
                "was sent to it. If the server was reinstalled, check the new key before pasting it.",
                seen=seen, confirmed=confirmed))
        try:
            if key_text:
                transport.auth_publickey(user, load_private_key(env, paramiko, key_text, password))
            else:
                transport.auth_password(user, password or "")
        except paramiko.AuthenticationException as e:
            raise RemoteRefused(env._("The server refused the user name, the password or the key.")) from e
        except (paramiko.SSHException, OSError, EOFError) as e:
            raise RemoteRefused(env._("The server closed the connection while logging in.")) from e
        client = paramiko.SFTPClient.from_transport(transport)
        client.get_channel().settimeout(READ_TIMEOUT)
        return client, transport
    except BaseException:
        transport.close()
        raise


class TooManyEntries(Exception):
    """A folder of more entries than a check reads."""


def sftp_listdir(client, folder, limit=None):
    """client.listdir_attr, except that a name which is not UTF-8 leaves its entry out instead of
    failing the whole folder (paramiko decodes names strictly; such a file cannot be opened by
    its name anyway)."""
    from paramiko import SFTPAttributes  # noqa: PLC0415 - paramiko is optional
    from paramiko.sftp import CMD_CLOSE, CMD_HANDLE, CMD_NAME, CMD_OPENDIR, CMD_READDIR, SFTPError  # noqa: PLC0415
    t, msg = client._request(CMD_OPENDIR, client._adjust_cwd(folder))
    if t != CMD_HANDLE:
        raise SFTPError("Expected handle")
    handle = msg.get_binary()
    entries, odd = [], 0
    try:
        while True:
            try:
                t, msg = client._request(CMD_READDIR, handle)
            except EOFError:
                break
            if t != CMD_NAME:
                raise SFTPError("Expected name response")
            for _i in range(msg.get_int()):
                raw, longname = msg.get_string(), msg.get_string()
                try:
                    name = raw.decode("utf-8")
                except UnicodeDecodeError:
                    name = None
                attr = SFTPAttributes._from_msg(msg, name or "", longname.decode("utf-8", "replace"))
                if name is None:
                    odd += 1
                elif name not in (".", ".."):
                    entries.append(attr)
                    if limit is not None and len(entries) > limit:
                        raise TooManyEntries(folder)  # read by pieces: never the whole folder
    finally:
        client._request(CMD_CLOSE, handle)
    if odd:
        _logger.info("bf_photos: %s entries of %s left out: their names are not UTF-8", odd, folder)
    return entries


def sftp_walk(env, client, root):
    """Every file under `root` on an SFTP server: [{path, fileid, sha1, size, exif, gps, ratio}].
    Links are not followed (a link to a parent would loop)."""
    files, todo, folders = [], [root.rstrip("/") or "/"], 0
    while todo:
        folder = todo.pop()
        folders += 1
        if folders > MAX_FOLDERS or len(files) > MAX_ENTRIES:
            raise RemoteRefused(env._(
                "More than %(folders)s folders or %(entries)s files under this folder: choose a "
                "narrower one.", folders=MAX_FOLDERS, entries=MAX_ENTRIES))
        try:
            entries = sftp_listdir(client, folder, limit=MAX_ENTRIES - len(files))
        except TooManyEntries as e:
            raise RemoteRefused(env._(
                "More than %(folders)s folders or %(entries)s files under this folder: choose a "
                "narrower one.", folders=MAX_FOLDERS, entries=MAX_ENTRIES)) from e
        except FileNotFoundError as e:
            raise RemoteRefused(env._("This folder is not on the server: %s", folder)) from e
        except PermissionError as e:
            raise RemoteRefused(env._("The server refuses to list this folder: %s", folder)) from e
        except OSError as e:
            raise RemoteRefused(env._("The server could not list %s.", folder)) from e
        for attr in entries:
            name = attr.filename
            if name in (".", "..") or "/" in name:
                continue
            path = (folder.rstrip("/") or "") + "/" + name
            mode = attr.st_mode or 0
            if stat.S_ISLNK(mode):
                continue
            if stat.S_ISDIR(mode):
                todo.append(path)
            elif stat.S_ISREG(mode):
                files.append({"path": path, "fileid": path, "sha1": False, "size": attr.st_size or 0,
                              "exif": "", "gps": None, "ratio": 0.0})
    return files


def sftp_chunks(client, path):
    try:
        with client.open(path, "rb") as fh:
            fh.prefetch()
            while True:
                chunk = fh.read(CHUNK)
                if not chunk:
                    return
                yield chunk
    except OSError:
        raise
    except Exception as e:  # noqa: BLE001 - paramiko.SSHException: the connection was lost
        raise OSError(f"SFTP {type(e).__name__}") from e
