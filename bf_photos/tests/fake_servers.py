"""Servers the tests of 18.0.13.0.0 read and write: a WebDAV server (another Nextcloud, or the
household's), and an SFTP server when paramiko is there. In memory, on 127.0.0.1, one per test
class; every request they receive is kept, to tell what was sent and what was not."""
import base64
import hashlib
import io
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote, unquote, urlsplit
from xml.sax.saxutils import escape


class DavHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):  # quiet
        pass

    @property
    def dav(self):
        return self.server.dav

    def _auth_ok(self):
        header = self.headers.get("Authorization", "")
        expected = "Basic " + base64.b64encode(f"{self.dav.user}:{self.dav.password}".encode()).decode()
        return header == expected

    def _path(self):
        path = unquote(urlsplit(self.path).path)
        prefix = self.dav.prefix
        if not (path == prefix or path.startswith(prefix + "/")):
            return None
        return "/" + path[len(prefix):].strip("/") if path != prefix else "/"

    def _send(self, status, body=b"", ctype="application/xml; charset=utf-8", headers=None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if body and self.command != "HEAD":
            self.wfile.write(body)

    def _body(self):
        length = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(length) if length else b""

    def _handle(self):
        body = self._body()
        path = self._path()
        ok = self._auth_ok()
        self.dav.log.append({"method": self.command, "path": path, "auth": ok,
                             "authorization": self.headers.get("Authorization", ""), "headers": dict(self.headers)})
        if path is not None and path in self.dav.redirects:
            return self._send(302, headers={"Location": self.dav.redirects[path]})
        if not ok:
            return self._send(401, headers={"WWW-Authenticate": 'Basic realm="dav"'})
        if path is None:
            return self._send(404)
        return getattr(self, "do_dav_" + self.command)(path, body)

    do_PROPFIND = do_GET = do_PUT = do_MKCOL = do_DELETE = do_HEAD = _handle

    def do_dav_PROPFIND(self, path, body):
        files, folders = self.dav.files, self.dav.folders
        depth = self.headers.get("Depth", "infinity")
        if path in files:
            entries = [path]
        elif path in folders:
            entries = [path]
            if depth != "0":
                prefix = path.rstrip("/") + "/"
                for p in sorted(set(files) | folders):
                    if p.startswith(prefix) and p != path and ("/" not in p[len(prefix):] or depth == "infinity"):
                        entries.append(p)
        else:
            return self._send(404)
        out = ['<?xml version="1.0"?><d:multistatus xmlns:d="DAV:" xmlns:oc="http://owncloud.org/ns" '
               'xmlns:nc="http://nextcloud.org/ns">']
        for p in entries:
            href = quote(self.dav.prefix + p + ("/" if p in folders and p != "/" else ""))
            props = []
            if p in folders:
                props.append("<d:resourcetype><d:collection/></d:resourcetype>")
            else:
                props.append("<d:resourcetype/>")
                length = "\u00b2" if p in self.dav.odd_length else len(files[p])
                props.append(f"<d:getcontentlength>{length}</d:getcontentlength>")
            if self.dav.nextcloud:
                props.append(f"<oc:fileid>{self.dav.fileid(p)}</oc:fileid>")
                if p in self.dav.checksums:
                    props.append(f"<oc:checksums><oc:checksum>{escape(self.dav.checksums[p])}</oc:checksum></oc:checksums>")
            out.append(f"<d:response><d:href>{escape(href)}</d:href><d:propstat><d:prop>{''.join(props)}"
                       "</d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response>")
        for extra in self.dav.extra_hrefs:
            out.append(f"<d:response><d:href>{escape(extra)}</d:href><d:propstat><d:prop><d:resourcetype/>"
                       "<d:getcontentlength>3</d:getcontentlength></d:prop></d:propstat></d:response>")
        out.append("</d:multistatus>")
        return self._send(207, "".join(out).encode())

    def do_dav_GET(self, path, body):
        if path in self.dav.fail_get:
            return self._send(503)  # a server that refuses for a while
        if path not in self.dav.files:
            return self._send(404)
        return self._send(200, self.dav.files[path], ctype="image/jpeg")

    do_dav_HEAD = do_dav_GET

    def do_dav_PUT(self, path, body):
        parent = path.rsplit("/", 1)[0] or "/"
        if parent not in self.dav.folders:
            return self._send(409)
        if self.dav.refuse_put:
            return self._send(507)
        if len(body) < int(self.headers.get("Content-Length") or 0):
            return None  # an upload cut short: like Nextcloud (a .part), nothing is written
        existed = path in self.dav.files
        if existed and self.headers.get("If-None-Match") == "*":
            return self._send(412)
        if self.dav.appear_on_put and path == self.dav.appear_on_put[0]:
            self.dav.files[path] = self.dav.appear_on_put[1]
            return self._send(412 if self.headers.get("If-None-Match") == "*" else 204)
        self.dav.files[path] = body
        checksum = self.headers.get("OC-Checksum")
        if checksum:
            self.dav.checksums[path] = checksum
        etag = self.dav.etag(path)
        if self.dav.replace_after_put and path == self.dav.replace_after_put[0]:
            # another writer replaces the file right after this upload: its ETag is no longer ours
            self.dav.files[path] = self.dav.replace_after_put[1]
        return self._send(204 if existed else 201, headers={"ETag": etag})

    def do_dav_MKCOL(self, path, body):
        if path in self.dav.folders or path in self.dav.files:
            return self._send(405)
        parent = path.rsplit("/", 1)[0] or "/"
        if parent not in self.dav.folders:
            return self._send(409)
        self.dav.folders.add(path)
        return self._send(201)

    def do_dav_DELETE(self, path, body):
        if_match = self.headers.get("If-Match")
        if path in self.dav.files and if_match and if_match != self.dav.etag(path):
            return self._send(412)
        if path in self.dav.files:
            del self.dav.files[path]
            self.dav.checksums.pop(path, None)
            return self._send(204)
        return self._send(404)


class QuietServer(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        pass  # a client that hangs up (a connection refused before it spoke): nothing to print


class FakeDav:
    """A WebDAV server in memory: `files` {path: bytes}, `folders` {path}. `nextcloud` adds file
    ids and checksums to the listing, as another Nextcloud does."""

    def __init__(self, user, password, prefix, nextcloud=True, port=0):
        self.user, self.password, self.prefix, self.nextcloud = user, password, prefix.rstrip("/"), nextcloud
        self.files, self.folders, self.checksums, self.redirects = {}, {"/"}, {}, {}
        self.extra_hrefs = []
        self.refuse_put = False
        self.appear_on_put = None  # (path, bytes): another writer gets there first
        self.replace_after_put = None  # (path, bytes): another writer comes right after
        self.odd_length = set()  # paths whose getcontentlength is not a number
        self.fail_get = set()  # paths a GET is refused for (503)
        self.log = []
        self._ids = {}
        self.server = QuietServer(("127.0.0.1", port), DavHandler)
        self.server.dav = self
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def base(self):
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    @property
    def url(self):
        return self.base + self.prefix

    def fileid(self, path):
        return self._ids.setdefault(path, str(1000 + len(self._ids)))

    def etag(self, path):
        return '"' + hashlib.sha1(self.files[path]).hexdigest()[:16] + '"'  # noqa: S324

    def put(self, path, data, checksum=False):
        parts = path.strip("/").split("/")
        for i in range(1, len(parts)):
            self.folders.add("/" + "/".join(parts[:i]))
        self.files[path] = data
        if checksum:
            self.checksums[path] = "SHA1:" + hashlib.sha1(data).hexdigest()  # noqa: S324

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


# --- SFTP --------------------------------------------------------------------------------------

def make_sftp_server(paramiko, files, user, password, public_key=None, port=0, odd=None):
    """An SFTP server in memory on 127.0.0.1: (port, host key, attempts, stop). `attempts` lists
    every authentication the server received, password included, to prove what was not sent."""
    host_key = paramiko.Ed25519Key.from_private_key(io.StringIO(HOST_KEY))
    attempts = []

    class Server(paramiko.ServerInterface):
        def check_auth_password(self, username, pw):
            attempts.append(("password", username, pw))
            return paramiko.AUTH_SUCCESSFUL if (username, pw) == (user, password) else paramiko.AUTH_FAILED

        def check_auth_publickey(self, username, key):
            attempts.append(("publickey", username, key.get_base64()))
            if public_key and username == user and key.get_base64() == public_key:
                return paramiko.AUTH_SUCCESSFUL
            return paramiko.AUTH_FAILED

        def get_allowed_auths(self, username):
            return "password,publickey"

        def check_channel_request(self, kind, chanid):
            return paramiko.OPEN_SUCCEEDED if kind == "session" else paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED

    class Handle(paramiko.SFTPHandle):
        def stat(self):
            return self._attr

    class Sftp(paramiko.SFTPServerInterface):
        def _attr(self, path):
            import stat as st  # noqa: PLC0415
            attr = paramiko.SFTPAttributes()
            attr.filename = path.rsplit("/", 1)[-1]
            if path in files:
                attr.st_mode = st.S_IFREG | 0o644
                attr.st_size = len(files[path])
            elif path == "/" or any(p.startswith(path.rstrip("/") + "/") for p in files):
                attr.st_mode = st.S_IFDIR | 0o755
                attr.st_size = 0
            elif path in links:
                attr.st_mode = st.S_IFLNK | 0o777
                attr.st_size = 0
            else:
                return None
            return attr

        def list_folder(self, path):
            path = path.rstrip("/") or "/"
            prefix = path.rstrip("/") + "/"
            names = sorted({p[len(prefix):].split("/")[0] for p in list(files) + list(links) if p.startswith(prefix)})
            if not names and path != "/" and self._attr(path) is None:
                return paramiko.SFTP_NO_SUCH_FILE
            out = [self._attr(prefix + n) for n in names]
            for raw in (odd or {}).get(path, ()):  # a name that is not UTF-8
                import stat as st  # noqa: PLC0415
                attr = paramiko.SFTPAttributes()
                attr.filename, attr.st_mode, attr.st_size = raw, st.S_IFREG | 0o644, 3
                out.append(attr)
            return out

        def stat(self, path):
            return self._attr(path) or paramiko.SFTP_NO_SUCH_FILE

        lstat = stat

        def open(self, path, flags, attr):
            import os  # noqa: PLC0415
            if flags & (os.O_WRONLY | os.O_RDWR):
                return paramiko.SFTP_PERMISSION_DENIED  # read only: nothing is ever written there
            if path not in files:
                return paramiko.SFTP_NO_SUCH_FILE
            handle = Handle(flags)
            handle.readfile = io.BytesIO(files[path])
            handle._attr = self._attr(path)
            return handle

    links = {}
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", port))
    listener.listen(20)
    stopping = threading.Event()
    transports = []

    def serve():
        while not stopping.is_set():
            try:
                conn, _addr = listener.accept()
            except OSError:
                return
            t = paramiko.Transport(conn)
            transports.append(t)
            t.add_server_key(host_key)
            t.set_subsystem_handler("sftp", paramiko.SFTPServer, Sftp)
            try:
                t.start_server(server=Server())
            except Exception:  # noqa: BLE001 - a client that went away
                continue

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()

    def stop():
        stopping.set()
        listener.close()
        for t in transports:
            t.close()

    return listener.getsockname()[1], host_key, attempts, links, stop


# Throwaway Ed25519 keys, made for these tests only: the server's, a client's, and a client's
# protected by the passphrase "phrase-of-test".
HOST_KEY = """-----BEGIN OPENSSH PRIVATE KEY-----
b3BlbnNzaC1rZXktdjEAAAAABG5vbmUAAAAEbm9uZQAAAAAAAAABAAAAMwAAAAtzc2gtZW
QyNTUxOQAAACBlLer0u6HyY1xZPb4u+xP3ZedI+YMrpLyZ8sd+Rokq7AAAAJgaPa4zGj2u
MwAAAAtzc2gtZWQyNTUxOQAAACBlLer0u6HyY1xZPb4u+xP3ZedI+YMrpLyZ8sd+Rokq7A
AAAEBCBIDK2RHC7hZTLqQLjiL41gCNn4KhKuTAhoNHji4zQ2Ut6vS7ofJjXFk9vi77E/dl
50j5gyukvJnyx35GiSrsAAAAEWhvc3RAZXhhbXBsZS50ZXN0AQIDBA==
-----END OPENSSH PRIVATE KEY-----
"""
HOST_FINGERPRINT = "SHA256:cfeRWp2/Fbb70JqmbzphIY6Wnr82oVPo0+Wo3T6tahE"
CLIENT_KEY = """-----BEGIN OPENSSH PRIVATE KEY-----
b3BlbnNzaC1rZXktdjEAAAAABG5vbmUAAAAEbm9uZQAAAAAAAAABAAAAMwAAAAtzc2gtZW
QyNTUxOQAAACCRbwtW7c+P1y3WPon/pigb5nZnmRrO21b205Le2VINygAAAJjZWAok2VgK
JAAAAAtzc2gtZWQyNTUxOQAAACCRbwtW7c+P1y3WPon/pigb5nZnmRrO21b205Le2VINyg
AAAEA6gHdG0cZft6XnBldXHttOWUSsIaraWfJM0KXuM1bhjZFvC1btz4/XLdY+if+mKBvm
dmeZGs7bVvbTkt7ZUg3KAAAAE2NsaWVudEBleGFtcGxlLnRlc3QBAg==
-----END OPENSSH PRIVATE KEY-----
"""
CLIENT_PUBLIC = "AAAAC3NzaC1lZDI1NTE5AAAAIJFvC1btz4/XLdY+if+mKBvmdmeZGs7bVvbTkt7ZUg3K"
LOCKED_KEY = """-----BEGIN OPENSSH PRIVATE KEY-----
b3BlbnNzaC1rZXktdjEAAAAACmFlczI1Ni1jdHIAAAAGYmNyeXB0AAAAGAAAABDj72b+WX
R6Sm1TxP+oGB02AAAAGAAAAAEAAAAzAAAAC3NzaC1lZDI1NTE5AAAAIPTFyant4QsNCSEW
mBzAxE5LBCbMsAjM/VIVu3OLP4yvAAAAoCk3say2x2UieTpVdXcIFijGfmnSTUyup+p9GN
Y4cV9X6wgA0pW9hwPBTsSvfJkk9eQbm9w9FUard7jKnvC54G5vTR+NU2Ndx3wIhkQoPNSi
HKXIqsbLPN1ElsYjL/00/wgu0lD8cuHn9d16KlW0vhJ4T2MuY4yrXa2LNbZDt6lBu1pWE9
oR9uS0q3G7t1ohRZBJrF62CxYTtjLfV+fGQyE=
-----END OPENSSH PRIVATE KEY-----
"""
LOCKED_PUBLIC = "AAAAC3NzaC1lZDI1NTE5AAAAIPTFyant4QsNCSEWmBzAxE5LBCbMsAjM/VIVu3OLP4yv"
