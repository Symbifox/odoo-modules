"""Download one's own photos: one file alone, or several as a .zip (18.0.9.0.0).

The file of each photo is the best version Nextcloud has: the retouched or sent one
(``nc_path``), else the original. Both are read from the household's Nextcloud with the
service account, within the folders a page may show, and passed on as they are,
metadata (location included) kept: the person downloads their own photos.

Nothing is held in memory nor written to disk: each file is relayed by chunks, and a
.zip is written as it goes (stored, not compressed: photos are compressed already).

The sizes are read first (one PROPFIND per folder), which gives three things:
* the route refuses more than one batch of ``download_plan`` (DOWNLOAD_MAX_BYTES): a
  request built by hand cannot hold a worker longer than a batch takes;
* each entry is written with its size known, so no entry needs Zip64;
* the exact length of the .zip is announced. A transfer cut short (Nextcloud stopping,
  the worker stopped at limit_time_real) is then a failed download in the browser, never
  a .zip that looks whole and is not.
"""
import io
import mimetypes
import posixpath
import zipfile

import requests
import urllib3
from werkzeug.exceptions import NotFound

from odoo import fields, http
from odoo.exceptions import AccessError
from odoo.http import Response, content_disposition, request

from ..models.bf_photo_contribution import DOWNLOAD_MAX_BYTES, DOWNLOAD_MAX_FILES

CHUNK = 1024 * 1024
TIMEOUT = 60
NOT_FOUND_NAME = "_not-found.txt"
# Unix permissions of each entry (rw-r--r--): without them, unzip and libarchive extract
# files nobody can open.
ENTRY_MODE = 0o644 << 16
# Sizes of the .zip's fixed parts, as zipfile writes them to a stream it cannot seek
# (STORED, no Zip64, no extra field, no comment).
LOCAL_HEADER = 30
DATA_DESCRIPTOR = 16
CENTRAL_HEADER = 46
END_RECORD = 22


class _Sink(io.RawIOBase):
    """What zipfile writes, handed out by pieces as the .zip goes."""

    def __init__(self):
        super().__init__()
        self._parts = []
        self._pos = 0

    def writable(self):
        return True

    def write(self, data):
        self._parts.append(bytes(data))
        self._pos += len(data)
        return len(data)

    def tell(self):
        return self._pos

    def take(self):
        data = b"".join(self._parts)
        self._parts = []
        return data


def _unique(name, seen):
    """`name`, or `name (2)`… when the .zip already holds a file of that name."""
    stem, ext = posixpath.splitext(name)
    candidate, n = name, 1
    while candidate.lower() in seen:
        n += 1
        candidate = f"{stem} ({n}){ext}"
    seen.add(candidate.lower())
    return candidate


def zip_length(entries):
    """Exact length of the .zip zipfile writes for `entries` [(name, size)] to a stream."""
    total = END_RECORD
    for name, size in entries:
        n = len(name.encode("utf-8"))
        total += LOCAL_HEADER + n + size + DATA_DESCRIPTOR + CENTRAL_HEADER + n
    return total


class _Cut(Exception):
    """The file did not come as announced: cut by Nextcloud, or no longer of its size."""


def _relay(url, auth, size):
    """The bytes of a file of `size` bytes, or None when Nextcloud does not serve it.

    The file must be exactly the size the plan read: one that changed since (the retouch
    rewrote it, a few minutes may pass before the last file of a .zip is read) raises _Cut,
    as does a transfer Nextcloud cuts. The response then ends short of its announced length,
    which the browser reports as a failed download.
    """
    try:
        r = requests.get(url, auth=auth, stream=True, timeout=TIMEOUT)
    except requests.RequestException:
        return None
    if r.status_code != 200 or r.headers.get("Content-Length", str(size)) != str(size):
        r.close()
        return None

    def body():
        sent = 0
        try:
            # raw bytes: a Content-Encoding must not change the count
            for chunk in r.raw.stream(CHUNK, decode_content=False):
                sent += len(chunk)
                if sent > size:
                    raise _Cut()
                yield chunk
        except (requests.RequestException, urllib3.exceptions.HTTPError) as e:
            raise _Cut() from e
        finally:
            r.close()
        if sent != size:
            raise _Cut()

    return body()


def _short_on_cut(chunks):
    """`chunks`, stopped quietly at a _Cut: the response ends short of its length."""
    try:
        yield from chunks
    except _Cut:
        return


class BfPhotosDownload(http.Controller):

    @http.route("/bf_photos/download", type="http", auth="user", methods=["GET"], sitemap=False)
    def download(self, ids="", part=None, of=None, **kw):
        env = request.env
        try:
            wanted = list(dict.fromkeys(int(x) for x in ids.split(",") if x.strip()))
        except ValueError as e:
            raise NotFound() from e
        if not wanted or len(wanted) > DOWNLOAD_MAX_FILES:
            raise NotFound()
        recs = env["bf.photo.contribution"].search([("id", "in", wanted)])  # record rules apply
        readable = set(recs.ids)
        recs = recs.browse([i for i in wanted if i in readable])  # the order of the selection
        try:
            found, missing = recs._download_files()  # reserved to the photo pages group
        except AccessError as e:
            raise NotFound() from e
        # one photo comes alone whatever its size; a .zip is one batch of download_plan at most
        if not found or len(wanted) > 1 and sum(f[2] for f in found) > DOWNLOAD_MAX_BYTES:
            raise NotFound()
        # Everything the body needs is read now: it is sent after the request's cursor is
        # closed, so it must not touch the database.
        Page = env["bf.photo.page"].sudo()
        _base, user, password = Page._nc()
        auth = (user, password)
        files = [(Page._nc_dav_url(path)[0], posixpath.basename(path), size) for _rec, path, size in found]
        if len(wanted) == 1:
            return self._one(files[0], auth)
        return self._zip(files, missing, auth, part, of)

    def _one(self, file, auth):
        url, name, size = file
        body = _relay(url, auth, size)
        if body is None:
            raise NotFound()
        return Response(_short_on_cut(body), direct_passthrough=True, headers=[
            ("Content-Type", mimetypes.guess_type(name)[0] or "application/octet-stream"),
            ("Content-Disposition", content_disposition(name)),
            ("Content-Length", str(size)),
            ("X-Content-Type-Options", "nosniff"),
            ("Cache-Control", "private, no-store"),
        ])

    def _zip(self, files, missing, auth, part, of):
        local = fields.Datetime.context_timestamp(request.env.user, fields.Datetime.now())
        name = f"Photos {local:%Y-%m-%d %H-%M}"
        if str(part or "").isdecimal() and str(of or "").isdecimal() and int(of) > 1:
            name += f" ({int(part)} of {int(of)})"
        when = local.timetuple()[:6]
        seen = set()
        entries = [(url, _unique(base, seen), size) for url, base, size in files]
        note = ("\n".join(missing) + "\n").encode() if missing else b""
        note_name = _unique(NOT_FOUND_NAME, seen) if note else None
        length = zip_length([(n, s) for _u, n, s in entries] + ([(note_name, len(note))] if note else []))

        def info(entry_name, size):
            zi = zipfile.ZipInfo(entry_name, date_time=when)
            zi.file_size = size  # known: zipfile needs no Zip64 for it
            zi.external_attr = ENTRY_MODE
            return zi

        def body():
            sink = _Sink()
            with zipfile.ZipFile(sink, "w", zipfile.ZIP_STORED, allowZip64=True) as zf:
                for url, entry_name, size in entries:
                    data = _relay(url, auth, size)
                    if data is None:
                        # announced, and now gone (moved, deleted): the transfer ends short, so
                        # the browser reports a failed download rather than a .zip missing a photo
                        return
                    with zf.open(info(entry_name, size), "w") as out:
                        for chunk in data:
                            out.write(chunk)
                            yield sink.take()
                    yield sink.take()
                if note:
                    with zf.open(info(note_name, len(note)), "w") as out:
                        out.write(note)
            yield sink.take()

        return Response(_short_on_cut(body()), direct_passthrough=True, headers=[
            ("Content-Type", "application/zip"),
            ("Content-Disposition", content_disposition(f"{name}.zip")),
            ("Content-Length", str(length)),
            ("X-Content-Type-Options", "nosniff"),
            ("Cache-Control", "private, no-store"),
        ])
