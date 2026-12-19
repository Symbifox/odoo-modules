"""18.0.13.0.0: a photo kept from another server is copied into the household's Nextcloud.

A photo found on another server (a WebDAV or SFTP storage) is only read there. Once kept (or
moved further along), it is copied into the storage's copy folder of the household's Nextcloud,
with the folders it had on the server; from then on its source_path is that copy, and the viewer,
the downloads, the pages and the batches read it like any other photo.

The copy is written by the household's service account, after the cron's turn: a person's move
never waits for a transfer. It never overwrites: a file already at the destination with the same
content is taken as the copy (a copy whose end was not recorded), another file of the same name
leaves the photo's copy under a name of its own. It never changes nor deletes the photo on the
server. A copy that fails says why on the photo, and is tried again at the next runs.
"""
import logging
import posixpath
import time
import xml.etree.ElementTree as ET
from urllib.parse import quote

import requests

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

from . import photo_remote
from .bf_photo_contribution import CHOSEN_STATES, clean_filename
from .bf_photo_storage import clean_folder
from .photo_remote import REMOTE_KINDS, RemoteRefused

_logger = logging.getLogger(__name__)

# Photos copied per run, and seconds a run may spend: the cron worker is killed at limit_time_real.
COPY_PER_RUN = 50
COPY_SECONDS = 240
TIMEOUT = 60
PROPFIND_BODY = ('<?xml version="1.0"?><d:propfind xmlns:d="DAV:" xmlns:oc="http://owncloud.org/ns">'
                 "<d:prop><d:getcontentlength/><d:resourcetype/><oc:checksums/></d:prop></d:propfind>")


# Written by the scan and the copy only (as superuser): a photo tied by hand to another person's
# storage, or to a file outside its folder, would be read with that person's password.
SCAN_FIELDS = {"storage_id", "remote_path", "copy_requested", "copy_error"}


class CopyFailed(Exception):
    """The copy of one photo did not happen: its message is shown on the photo."""


def under(path, folder):
    """Is `path` a file under `folder` (both clean, absolute)?"""
    folder = (folder or "").rstrip("/")
    return bool(path) and path.startswith(folder + "/") and ".." not in path.split("/")


class BfPhotoContribution(models.Model):
    _inherit = "bf.photo.contribution"

    remote_path = fields.Char(
        string="Original on its storage", readonly=True, copy=False,
        help="Where the photo is on the other server its storage reads (WebDAV, SFTP). It is copied "
             "into the household's Nextcloud once kept; the one on the server is never changed.")
    copy_requested = fields.Datetime(
        string="Copy to Nextcloud asked on", readonly=True, copy=False, index=True,
        help="Kept from another server: the copy into the household's Nextcloud is on its way.")
    copy_error = fields.Char(
        string="Copy problem", readonly=True, copy=False,
        help="Why the copy into the household's Nextcloud did not happen yet. It is tried again.")

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            for vals in vals_list:
                if any(vals.get(f) for f in SCAN_FIELDS - {"storage_id"}) or (
                        vals.get("storage_id") and not self._own_script_storage(vals["storage_id"])):
                    raise AccessError(_("The storage of a photo, and where it is on its server, are set by the storage's checks."))
        return super().create(vals_list)

    def _own_script_storage(self, storage_id):
        """The server script that reads a folder by itself (kind script) ties the photos it creates
        to its storage: allowed for the caller's own script storage only."""
        storage = self.env["bf.photo.storage"].sudo().with_context(active_test=False).browse(storage_id).exists()
        return bool(storage) and storage.kind == "script" and storage.user_id == self.env.user

    def write(self, vals):
        if not self.env.su:
            if SCAN_FIELDS & set(vals):
                raise AccessError(_("The storage of a photo, and where it is on its server, are set by the storage's checks."))
            # the file id of a photo of another server is its place there: the scan's only
            if "source_fileid" in vals and any(r.storage_id.kind in REMOTE_KINDS for r in self.sudo()):
                raise AccessError(_("The storage of a photo, and where it is on its server, are set by the storage's checks."))
        res = super().write(vals)
        if {"state", "active"} & set(vals):
            self._request_copies()
        return res

    def _copy_allowed(self):
        """A photo read through its owner's own storage, from under the storage's folder."""
        storage = self.storage_id
        return (storage.kind in REMOTE_KINDS and self.user_id == storage.user_id
                and under(self.remote_path, storage.path))

    def _request_copies(self):
        """Kept photos of another server ask for their copy; the others no longer do."""
        recs = self.sudo().filtered(lambda r: r.remote_path and not r.source_path and r._copy_allowed())
        if not recs:
            return
        wanted = recs.filtered(lambda r: r.active and r.state in CHOSEN_STATES)
        dropped = recs - wanted
        if dropped.filtered("copy_requested"):
            dropped.filtered("copy_requested").write({"copy_requested": False, "copy_error": False})
        asked = wanted.filtered(lambda r: not r.copy_requested)
        if asked:
            asked.write({"copy_requested": fields.Datetime.now(), "copy_error": False})
            self._trigger_copies()

    def _trigger_copies(self):
        """Wake the copy cron up; without it (deleted by hand), the move to Kept still happens."""
        cron = self.env.ref("bf_photos.cron_copy_kept", raise_if_not_found=False)
        if cron:
            cron.sudo()._trigger()
        else:
            _logger.warning("bf_photos: the cron that copies kept photos is missing")

    def action_copy_now(self):
        """Try the copy again now (the button on a photo whose copy failed)."""
        # written as superuser below: the caller's right on the photos is checked first
        self.check_access("write")
        self._request_copies()
        self.sudo().filtered("copy_requested").write({"copy_requested": fields.Datetime.now()})
        self._trigger_copies()
        return True

    # --- the copy ------------------------------------------------------------------------------

    @api.model
    def _cron_copy_kept(self, limit=COPY_PER_RUN):
        recs = self.sudo().search([("copy_requested", "!=", False), ("active", "=", True)],
                                  order="copy_requested, id", limit=limit)
        orphans = recs.filtered(lambda r: r.storage_id.kind not in REMOTE_KINDS)
        if orphans:
            # without its storage the photo cannot be read any more: said, and no longer asked
            orphans.write({"copy_requested": False,
                           "copy_error": _("Its storage is gone: the photo cannot be read on its server.")})
        strays = (recs - orphans).filtered(lambda r: not r._copy_allowed())
        if strays:
            # never read with another person's password, nor outside the storage's folder
            strays.write({"copy_requested": False,
                          "copy_error": _("This photo is not under its storage's folder, or not its owner's: not copied.")})
            orphans |= strays
        t0 = time.monotonic()
        for storage in (recs - orphans).mapped("storage_id"):
            if time.monotonic() - t0 > COPY_SECONDS:
                break
            todo = recs.filtered(lambda r, s=storage: r.storage_id == s)
            try:
                session, dav = storage._copy_session()
            except Exception as e:  # noqa: BLE001 - one storage must not stop the others
                message = str(e) if isinstance(e, (RemoteRefused, UserError, CopyFailed)) else \
                    _("The server did not answer: %s", type(e).__name__)
                todo.write({"copy_error": message[:500], "copy_requested": fields.Datetime.now()})
                self.env.cr.commit()
                continue
            try:
                folders = set()
                for rec in todo:
                    if time.monotonic() - t0 > COPY_SECONDS:
                        break
                    rec._copy_one(storage, session, dav, folders)
                    self.env.cr.commit()
            finally:
                storage._close_session(session)

    def _copy_one(self, storage, session, dav, folders):
        """Copy this photo; its outcome is written on it, never raised: whatever one photo does,
        the others are copied (a photo failing for ever would otherwise stop every run)."""
        self.ensure_one()
        if self.source_path or self.storage_id != storage or not self.remote_path:
            self.write({"copy_requested": False, "copy_error": False})
            return
        if not self._copy_allowed():
            self.write({"copy_requested": False,
                        "copy_error": _("This photo is not under its storage's folder, or not its owner's: not copied.")})
            return
        # back in the queue before the transfer: a copy killed with its worker (a large file, a
        # slow server) waits its turn instead of coming first, and dying first, at every run
        self.write({"copy_requested": fields.Datetime.now()})
        self.flush_recordset(["copy_requested"])
        self.env.cr.commit()
        try:
            with self.env.cr.savepoint():
                dest = self._copy_destination(storage)
                dest = self._copy_put(storage, session, dav, dest, folders)
        except (CopyFailed, RemoteRefused, UserError) as e:
            self.write({"copy_error": str(e)[:500], "copy_requested": fields.Datetime.now()})
            return
        except Exception as e:  # noqa: BLE001 - a cut transfer, an odd answer: said on the photo
            _logger.info("bf_photos: copy of photo %s failed: %s", self.id, type(e).__name__)
            self.write({"copy_error": _("The transfer was cut (%s): tried again later.", type(e).__name__),
                        "copy_requested": fields.Datetime.now()})
            return
        self.write({"source_path": dest, "copy_requested": False, "copy_error": False})

    def _copy_destination(self, storage):
        """The household path the photo is copied to: the copy folder, then its folders under the
        storage's folder on the server."""
        from .bf_photo_page import PHOTO_EXT, clean_path  # bf_photo_page imports this module
        if not under(self.remote_path, storage.path):
            raise CopyFailed(_("This photo is not under its storage's folder, or not its owner's: not copied."))
        rel = self.remote_path[len(storage.path.rstrip("/")):]
        folder = clean_folder(storage.copy_folder + posixpath.dirname(rel))
        name = clean_filename(posixpath.basename(rel))
        if not (folder and name and storage.copy_folder and folder != "/"):
            raise CopyFailed(_("The photo's name or folder cannot be copied as it is: %s", self.remote_path))
        if not storage._under_copy_root(folder):
            raise CopyFailed(_("The copy folder %(f)s is not under %(root)s, where kept photos are copied: "
                               "choose another one on the storage.", f=storage.copy_folder, root=storage._copy_root()))
        dest = folder.rstrip("/") + "/" + name
        roots = self._copy_page().with_context(bf_photos_owner=self.user_id.id)._roots()
        if not clean_path(dest, roots, (*PHOTO_EXT, ".heif")):
            raise CopyFailed(_(
                "The copy folder %s is outside the folders the household's photos are read from: ask "
                "the person who administers the instance.", storage.copy_folder))
        return dest

    def _copy_page(self):
        return self.env["bf.photo.page"].sudo().with_context(bf_photos_owner=self.user_id.id)

    def _copy_url(self, dest):
        url, auth = self._copy_page()._nc_dav_url(dest)
        if not url:
            raise CopyFailed(_("The household's service account does not see %s: the copy waits.", dest))
        return url, auth

    def _copy_stat(self, url, auth):
        """(size, SHA-1 or False) of a file at the destination, or None when there is none."""
        r = requests.request("PROPFIND", url, auth=auth, headers={"Depth": "0"}, data=PROPFIND_BODY,
                             timeout=TIMEOUT, allow_redirects=False)
        if r.status_code == 404:
            return None
        if r.status_code != 207:
            raise CopyFailed(_("The household's Nextcloud refused to say what is at the destination (%s).",
                               r.status_code))
        root = ET.fromstring(r.content)
        if root.find(".//{DAV:}collection") is not None:
            raise CopyFailed(_("A folder of the same name is already at the destination."))
        length = root.findtext(".//{DAV:}getcontentlength") or ""
        from .bf_photo_storage import sha1_of  # noqa: PLC0415
        checksum = sha1_of(root.findtext(".//{http://owncloud.org/ns}checksum") or "")
        size = photo_remote.to_int(length)
        return (-1 if size is None else size), checksum

    def _copy_same(self, url, auth, stat):
        """Is the file at the destination this photo? By its checksum, else by reading it."""
        if not self.content_sha1:
            return False
        if stat[1]:
            return stat[1] == self.content_sha1
        if stat[0] < 0 or stat[0] > photo_remote.READ_MAX_BYTES:
            return False
        import hashlib  # noqa: PLC0415
        digest = hashlib.sha1()  # noqa: S324
        with requests.get(url, auth=auth, stream=True, timeout=TIMEOUT, allow_redirects=False) as r:
            if r.status_code != 200:
                return False
            for chunk in r.iter_content(photo_remote.CHUNK):
                digest.update(chunk)
        return digest.hexdigest() == self.content_sha1

    def _copy_folders(self, folder, auth, folders):
        """Make the destination's folders that are missing (MKCOL, from the top)."""
        parts = [p for p in folder.split("/") if p]
        for i in range(1, len(parts) + 1):
            path = "/" + "/".join(parts[:i])
            if path in folders:
                continue
            url, _auth = self._copy_page()._nc_dav_url(path)
            if not url:
                continue  # above what the service account sees: there already, as its share
            r = requests.request("MKCOL", url, auth=auth, timeout=TIMEOUT, allow_redirects=False)
            # 201 made, 405 already there; 409 the parent is missing (not seen by the account)
            if r.status_code not in (201, 405):
                raise CopyFailed(_("The household's Nextcloud refused to make the folder %(f)s (%(s)s).",
                                   f=path, s=r.status_code))
            folders.add(path)

    def _copy_put(self, storage, session, dav, dest, folders):
        """Write the photo at `dest` (or beside it under a name of its own); returns where it is."""
        url, auth = self._copy_url(dest)
        stat = self._copy_stat(url, auth)
        if stat is not None:
            if self._copy_same(url, auth, stat):
                return dest  # an earlier copy whose end was not recorded
            stem, ext = posixpath.splitext(dest)
            dest = f"{stem} ({(self.content_sha1 or str(self.id))[:8]}){ext}"
            url, auth = self._copy_url(dest)
            stat = self._copy_stat(url, auth)
            if stat is not None:
                if self._copy_same(url, auth, stat):
                    return dest
                raise CopyFailed(_("Other files already have this photo's name at the destination: %s", dest))
        size = storage._remote_size(session, dav, self.remote_path)
        if size is None:
            raise CopyFailed(_("The photo is no longer on the server at %s: was it moved?", self.remote_path))
        if size > photo_remote.READ_MAX_BYTES:
            raise CopyFailed(_("The photo is too large to be copied (%s MB): copy it by hand.", size // 1024 ** 2))
        self._copy_folders(posixpath.dirname(dest), auth, folders)
        chunks = photo_remote.within(storage._remote_chunks(session, dav, self.remote_path),
                                     photo_remote.COPY_TRANSFER_SECONDS)
        body = photo_remote.HashingReader(chunks, size)
        # If-None-Match: a file that appeared at the destination since it was looked at is never
        # overwritten. No OC-Checksum: Nextcloud keeps it without checking it, and a copy cut short
        # whose removal failed would later pass for the photo.
        headers = {"Content-Type": "application/octet-stream", "If-None-Match": "*"}
        # A cut upload leaves nothing: Nextcloud writes a .part and renames it once whole; a whole
        # one is found by the next run, hashed, and taken or set beside.
        r = requests.put(url, data=body, auth=auth, headers=headers, timeout=TIMEOUT, allow_redirects=False)
        if r.status_code == 412:
            raise CopyFailed(_("A file appeared at the destination during the copy: tried again later."))
        if r.status_code != 201:
            # nothing made (If-None-Match: never a file that was there replaced): nothing to undo
            raise CopyFailed(_("The household's Nextcloud refused the copy (%s).", r.status_code))
        if body.read_bytes != size or (self.content_sha1 and body.digest.hexdigest() != self.content_sha1):
            # the file changed on the server since it was read: this copy is not the photo kept
            self._copy_undo(url, auth, r.headers.get("ETag"))
            raise CopyFailed(_("The photo changed on the server since it was proposed: nothing copied."))
        return dest

    @staticmethod
    def _copy_undo(url, auth, etag):
        """Remove the copy this run made (201) and that is not the photo: only while it is still
        that file (If-Match on the ETag its creation returned). Without an ETag, it stays, and the
        next run sets the photo beside it."""
        if not etag:
            _logger.info("bf_photos: a copy that is not the photo stays at %s (no ETag)", url)
            return
        try:
            requests.request("DELETE", url, auth=auth, headers={"If-Match": etag}, timeout=TIMEOUT,
                             allow_redirects=False)
        except requests.RequestException:
            pass


class BfPhotoStorage(models.Model):
    _inherit = "bf.photo.storage"

    def _copy_session(self):
        """(session, dav) to read this storage's photos for their copy."""
        self.ensure_one()
        if self.kind == "webdav":
            dav, session = self._webdav_session()
            return session, dav
        if self.kind == "sftp":
            return self._sftp_session(), False
        raise CopyFailed(_("Only a photo of another server is copied."))

    def _remote_size(self, session, dav, path):
        """The size of a file on the storage's server, or None when it is not there."""
        if self.kind == "sftp":
            try:
                return session.stat(path).st_size
            except FileNotFoundError:
                return None
        r = session.request("PROPFIND", dav + quote(path), headers={"Depth": "0"},
                            data=PROPFIND_BODY, timeout=TIMEOUT, allow_redirects=False, stream=True)
        if r.status_code == 404:
            r.close()
            return None
        if r.status_code != 207:
            r.close()
            raise CopyFailed(_("The server refused to give the photo (%s).", r.status_code))
        body = photo_remote.bounded_body(self.env, r, 1024 ** 2)
        size = photo_remote.to_int(ET.fromstring(body).findtext(".//{DAV:}getcontentlength"))
        if size is None:
            raise CopyFailed(_("The server does not give the photo's size: it is not copied."))
        return size
