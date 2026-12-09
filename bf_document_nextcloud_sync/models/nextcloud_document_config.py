import ipaddress
import logging
import os
import posixpath
import secrets
import string
from datetime import datetime, timedelta
from urllib.parse import quote as url_quote
from urllib.parse import unquote as url_unquote
from urllib.parse import urlparse
from xml.etree import ElementTree

from defusedxml import ElementTree as SafeET

import requests

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

_logger = logging.getLogger(__name__)

try:
    from cryptography.fernet import Fernet, InvalidToken
except ImportError:
    raise ImportError(
        "The 'cryptography' package is required for bf_document_nextcloud_sync. "
        "Install it with: pip install cryptography"
    )

# DAV XML namespaces
DAV_NS = "DAV:"
OC_NS = "http://owncloud.org/ns"
NC_NS = "http://nextcloud.org/ns"

# Default share expiration in days
DEFAULT_SHARE_EXPIRY_DAYS = 30

# Maximum PROPFIND results to process
MAX_PROPFIND_ENTRIES = 500


def _clean_etag(raw):
    """The bare ETag value: the weak marker dropped, THEN the quotes.

    🔴 `.strip('"')` alone turns the weak ETag `W/"abc"` into `W/"abc`:
    stable from one run to the next, so no false positive, but that truncated
    form is what gets written in the registry and read out loud in the to-do
   .
    """
    value = (raw or "").strip()
    if value[:2].upper() == "W/":
        value = value[2:].lstrip()
    return value.strip('"')


def _is_private_ip(hostname):
    """Check if hostname resolves to a private/link-local IP (SSRF protection)."""
    try:
        addr = ipaddress.ip_address(hostname)
        return addr.is_private or addr.is_loopback or addr.is_link_local
    except ValueError:
        # Not an IP literal, hostname will be resolved by requests
        # We can't fully prevent DNS rebinding here, but we block obvious cases
        return False


def _validate_nc_url(url):
    """Validate that a Nextcloud URL is safe (HTTPS, no private IPs)."""
    if not url:
        return
    parsed = urlparse(url)
    if parsed.scheme != "https":
        raise ValidationError(
            _("The Nextcloud URL must use HTTPS. URL given: %s") % url
        )
    if not parsed.hostname:
        raise ValidationError(_("The Nextcloud URL is invalid: no hostname."))
    if _is_private_ip(parsed.hostname):
        raise ValidationError(
            _(
                "The Nextcloud URL cannot point to a private or local IP "
                "address: %s"
            )
            % parsed.hostname
        )


def _sanitize_nc_path(path):
    """Sanitize a Nextcloud file path against traversal attacks.

    🔴 A path that would DECODE is refused, it is not decoded.

    This function used to url-decode first, so that `%2e%2e` was caught as
    `..`. But every WebDAV/OCS helper calls it again on the path it has just
    validated, so the decoding happened twice: a value passed the check under
    one form and reached Nextcloud under another (`%252e%252e` in the browser,
    a plain `%2e%2e` through `project_document.nc_file_path`, whose constraint
    validates the undecoded value against the project folder). Those calls
    speak with the configuration's service account, so the project folder was
    the only boundary, and it was escapable. Found by the adversarial review of
    bf_nextcloud_browser 18.0.4.1.0.

    Refusing instead of decoding makes the function idempotent, which is what
    its callers assume. The price: a real Nextcloud name carrying a percent
    escape cannot be addressed from Odoo, and says so. It could not be
    addressed before either, it just failed silently on another file. Checked
    before the change: no stored path on the databases in use carried such an
    escape.
    """
    if not path:
        return path
    if url_unquote(path) != path:
        raise ValidationError(
            _("The path contains a %%XX sequence and is not supported: %s")
            % path
        )
    # Reject null bytes and control characters
    if "\x00" in path or any(ord(c) < 32 for c in path):
        raise ValidationError(
            _("The path contains invalid characters: %s") % repr(path)
        )
    # Normalize and reject traversal
    normalized = posixpath.normpath(path)
    if ".." in normalized.split("/"):
        raise ValidationError(
            _("The path cannot contain '..': %s") % path
        )
    # Ensure path starts with /
    if not normalized.startswith("/"):
        normalized = "/" + normalized
    return normalized


def _validate_path_under_prefix(path, prefix):
    """Ensure path is under the allowed prefix directory.

    Uses an exact-or-separator boundary so that prefix '/Blue Fox' does NOT
    also match a sibling like '/Blue Fox2'.
    """
    if not prefix:
        return
    norm_path = posixpath.normpath(path)
    norm_prefix = posixpath.normpath(prefix)
    if norm_prefix == "/":
        return
    if norm_path != norm_prefix and not norm_path.startswith(norm_prefix + "/"):
        raise ValidationError(
            _(
                "The path '%s' is outside the allowed folder '%s'."
            )
            % (path, prefix)
        )


class NextcloudDocumentConfig(models.Model):
    """Configuration for Nextcloud document storage integration."""

    _name = "nextcloud.document.config"
    _description = "Nextcloud document sync configuration"
    _order = "sequence, name"

    name = fields.Char(
        string="Name",
        required=True,
        help="Name of this Nextcloud configuration",
    )
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one(
        "res.company",
        string="Company",
        required=True,
        default=lambda self: self.env.company,
    )

    # Nextcloud WebDAV configuration
    nextcloud_base_url = fields.Char(
        string="Nextcloud URL",
        required=True,
        help="Base URL of the Nextcloud instance (e.g. "
             "https://nextcloud.example.com)",
    )
    webdav_path = fields.Char(
        string="WebDAV path",
        required=True,
        default="/remote.php/dav/files/",
        help="Base WebDAV path (e.g. /remote.php/dav/files/)",
    )
    nextcloud_user = fields.Char(
        string="Nextcloud user",
        required=True,
        help="User name for WebDAV authentication",
    )
    nextcloud_app_password = fields.Char(
        string="App password",
        compute="_compute_app_password",
        inverse="_inverse_app_password",
        store=False,
        groups="base.group_system",
        help="Nextcloud app password for WebDAV authentication",
    )
    nextcloud_app_password_encrypted = fields.Char(
        string="Password (encrypted)",
        groups="base.group_system",
    )

    # TLS configuration
    allow_insecure = fields.Boolean(
        string="Allow insecure connection",
        default=False,
        groups="base.group_system",
        help="WARNING: disables TLS verification. Use only in "
             "development/testing.",
    )
    ca_bundle_path = fields.Char(
        string="CA certificate path",
        groups="base.group_system",
        help="Path to a custom CA bundle (optional)",
    )

    # Share defaults
    default_share_expiry_days = fields.Integer(
        string="Share expiry (days)",
        default=DEFAULT_SHARE_EXPIRY_DAYS,
        help="Default duration of public share links, in days",
    )
    share_password_enabled = fields.Boolean(
        string="Password on shares",
        default=True,
        help="Generate a random password for public share links",
    )

    # Statistics
    last_sync = fields.Datetime(
        string="Last sync",
        readonly=True,
    )
    last_sync_status = fields.Selection(
        [
            ("success", "Success"),
            ("error", "Error"),
            ("partial", "Partial"),
        ],
        string="Last sync status",
        readonly=True,
    )
    last_sync_message = fields.Text(
        string="Last sync message",
        readonly=True,
    )

    # === Constraints ===

    @api.constrains("nextcloud_base_url")
    def _check_nextcloud_url(self):
        for record in self:
            _validate_nc_url(record.nextcloud_base_url)

    @api.constrains("default_share_expiry_days")
    def _check_share_expiry(self):
        for record in self:
            if record.default_share_expiry_days < 1:
                raise ValidationError(
                    _("Share expiry must be at least 1 day.")
                )

    # === Encryption Methods ===

    def _get_encryption_key(self):
        """Get encryption key from environment or odoo.conf, NOT from database.

        Security: storing the key in ir.config_parameter alongside the
        encrypted data provides no real protection if the DB is compromised.
        The key should be in the environment or odoo.conf.
        """
        # Priority 1: environment variable
        key = os.environ.get("NC_DOC_SYNC_FERNET_KEY")
        if key:
            return key.encode()

        # Priority 2: odoo.conf
        try:
            from odoo.tools import config
            key = config.get("nc_doc_sync_fernet_key")
            if key:
                return key.encode()
        except Exception:
            pass

        _logger.error(
            "No Fernet key configured for bf_document_nextcloud_sync. "
            "Set NC_DOC_SYNC_FERNET_KEY env var or "
            "nc_doc_sync_fernet_key in odoo.conf."
        )
        return None

    def _encrypt_value(self, value):
        """Encrypt a string value using Fernet symmetric encryption."""
        if not value:
            return False
        key = self._get_encryption_key()
        if not key:
            raise UserError(
                _("Encryption key missing. Set NC_DOC_SYNC_FERNET_KEY in "
                  "the environment or nc_doc_sync_fernet_key in odoo.conf.")
            )
        try:
            f = Fernet(key)
            return f.encrypt(value.encode()).decode()
        except Exception as e:
            _logger.error("Encryption failed: %s", type(e).__name__)
            raise UserError(
                _("Encryption failed. Check the encryption key.")
            ) from e

    def _decrypt_value(self, encrypted_value):
        """Decrypt a Fernet-encrypted value."""
        if not encrypted_value:
            return False
        key = self._get_encryption_key()
        if not key:
            _logger.error("Cannot decrypt: no Fernet key configured")
            return False
        try:
            f = Fernet(key)
            return f.decrypt(encrypted_value.encode()).decode()
        except InvalidToken:
            _logger.error("Decryption failed: key mismatch or corrupted data")
            return False
        except Exception as e:
            _logger.error("Decryption failed: %s", type(e).__name__)
            return False

    # === Computed Fields ===

    @api.depends("nextcloud_app_password_encrypted")
    def _compute_app_password(self):
        for record in self:
            record.nextcloud_app_password = record._decrypt_value(
                record.nextcloud_app_password_encrypted
            )

    def _inverse_app_password(self):
        for record in self:
            if record.nextcloud_app_password:
                record.nextcloud_app_password_encrypted = record._encrypt_value(
                    record.nextcloud_app_password
                )
            else:
                record.nextcloud_app_password_encrypted = False

    # === URL Helpers ===

    @property
    def webdav_url(self):
        """Return full WebDAV URL for this configuration."""
        base = self.nextcloud_base_url.rstrip("/")
        path = self.webdav_path
        if not path.startswith("/"):
            path = "/" + path
        # Append username if path ends with files/
        if path.rstrip("/").endswith("/files"):
            path = path.rstrip("/") + "/" + self.nextcloud_user + "/"
        return base + path

    @property
    def _tls_verify(self):
        """Return TLS verification setting for requests."""
        if self.allow_insecure:
            _logger.warning(
                "TLS verification disabled for config %s — insecure!", self.name
            )
            return False
        if self.ca_bundle_path:
            return self.ca_bundle_path
        return True

    def _get_auth(self):
        """Return (user, password) tuple for HTTP auth."""
        password = self._decrypt_value(self.nextcloud_app_password_encrypted)
        if not password:
            raise UserError(
                _("No password set for '%s'.") % self.name
            )
        return (self.nextcloud_user, password)

    # === WebDAV Methods ===

    def _webdav_propfind(self, path, depth="1", props=None, limit=None):
        """Execute a PROPFIND request on the given WebDAV path.

        Returns a list of dicts with file metadata. `limit` caps how many
        entries are kept, MAX_PROPFIND_ENTRIES by default; a caller that has
        to tell a whole listing from a cut one asks for more than its own cap
        (see `_webdav_folder_children`).
        """
        self.ensure_one()
        path = _sanitize_nc_path(path)

        if props is None:
            props = [
                "d:getlastmodified",
                "d:getcontentlength",
                "d:getcontenttype",
                "d:resourcetype",
                "d:getetag",
                "oc:fileid",
                "oc:size",
            ]

        prop_xml = "".join(f"<{p}/>" for p in props)
        body = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<d:propfind xmlns:d="DAV:" xmlns:oc="http://owncloud.org/ns" '
            'xmlns:nc="http://nextcloud.org/ns">'
            f"<d:prop>{prop_xml}</d:prop>"
            "</d:propfind>"
        )

        url = self.webdav_url.rstrip("/") + url_quote(path)

        try:
            resp = requests.request(
                "PROPFIND",
                url,
                data=body.encode("utf-8"),
                headers={
                    "Content-Type": "application/xml; charset=utf-8",
                    "Depth": str(depth),
                },
                auth=self._get_auth(),
                timeout=30,
                verify=self._tls_verify,
            )
        except requests.ConnectionError:
            raise UserError(
                _("Cannot reach %s. Check the URL and the network.")
                % self.nextcloud_base_url
            )
        except requests.Timeout:
            raise UserError(
                _("Connection to %s timed out (30s).") % self.nextcloud_base_url
            )

        if resp.status_code == 401:
            raise UserError(
                _("Authentication refused. Check the user and the password.")
            )
        if resp.status_code not in (207, 200):
            _logger.error(
                "PROPFIND %s returned %s", path, resp.status_code
            )
            raise UserError(
                _("WebDAV PROPFIND error: HTTP %s") % resp.status_code
            )

        return self._parse_propfind_response(resp.text, path, limit=limit)

    @staticmethod
    def _propfind_prop(response):
        """The <prop> of the propstat that carries a 200 status.

        🔴 A WebDAV response holds ONE propstat per status: a server
        answers the properties it could not read (`getcontentlength` and
        `getcontenttype` on a collection) in a second propstat with a 404.
        Reading only the FIRST one makes a folder look like a file WITHOUT an
        ETag as soon as the server orders them the other way round, and the
        change check then skips that document in silence.

        Falls back to the first propstat when no status says 200, so a server
        that omits the status is still read.
        """
        propstats = response.findall(f"{{{DAV_NS}}}propstat")
        if not propstats:
            return None
        chosen = propstats[0]
        for propstat in propstats:
            status_el = propstat.find(f"{{{DAV_NS}}}status")
            status = (status_el.text or "") if status_el is not None else ""
            if "200" in status.split():
                chosen = propstat
                break
        return chosen.find(f"{{{DAV_NS}}}prop")

    def _parse_propfind_response(self, xml_text, base_path, limit=None):
        """Parse a PROPFIND multistatus response into a list of file dicts."""
        results = []
        cap = limit or MAX_PROPFIND_ENTRIES
        try:
            root = SafeET.fromstring(xml_text)
        except (ElementTree.ParseError, SafeET.DTDForbidden,
                SafeET.EntitiesForbidden, SafeET.ExternalReferenceForbidden) as e:
            _logger.error("Failed to parse PROPFIND XML: %s", e)
            return results

        for response in root.findall(f"{{{DAV_NS}}}response"):
            href_el = response.find(f"{{{DAV_NS}}}href")
            if href_el is None or href_el.text is None:
                continue

            href = href_el.text
            prop = self._propfind_prop(response)
            if prop is None:
                continue

            # Determine if collection (directory)
            resourcetype = prop.find(f"{{{DAV_NS}}}resourcetype")
            is_dir = False
            if resourcetype is not None:
                is_dir = resourcetype.find(f"{{{DAV_NS}}}collection") is not None

            # Extract properties
            entry = {
                "href": href,
                "is_dir": is_dir,
                "name": url_unquote(posixpath.basename(href.rstrip("/"))),
            }

            lastmod = prop.find(f"{{{DAV_NS}}}getlastmodified")
            if lastmod is not None and lastmod.text:
                entry["last_modified"] = lastmod.text

            size_el = prop.find(f"{{{OC_NS}}}size")
            if size_el is None:
                size_el = prop.find(f"{{{DAV_NS}}}getcontentlength")
            if size_el is not None and size_el.text:
                try:
                    entry["size"] = int(size_el.text)
                except ValueError:
                    entry["size"] = 0
            else:
                entry["size"] = 0

            content_type = prop.find(f"{{{DAV_NS}}}getcontenttype")
            if content_type is not None and content_type.text:
                entry["content_type"] = content_type.text

            etag = prop.find(f"{{{DAV_NS}}}getetag")
            if etag is not None and etag.text:
                entry["etag"] = _clean_etag(etag.text)

            fileid = prop.find(f"{{{OC_NS}}}fileid")
            if fileid is not None and fileid.text:
                try:
                    entry["file_id"] = int(fileid.text)
                except ValueError:
                    pass

            results.append(entry)

            if len(results) >= cap:
                _logger.warning(
                    "PROPFIND results truncated at %d entries for %s",
                    cap,
                    base_path,
                )
                break

        return results

    def _webdav_folder_children(self, path):
        """Direct children of a folder: returns (children, truncated).

        🔴 The ETag of a FOLDER moves on ANY move in the tree — an outgoing
        server-side copy, a share, a deposit next door. Comparing that ETag
        announces a change where not one byte of the content moved (
        six module decks copied to a partner folder opened six draft versions
        and six to-dos while the four files of each folder had not been touched
        for weeks). What this returns is the CONTENT: one PROPFIND `depth=1`,
        then the name, the size, the ETag and the kind of each direct child.

        `truncated` says the folder holds more CHILDREN than
        MAX_PROPFIND_ENTRIES. The list is then a cut of the folder, which
        would flip from one run to the next on its own: the caller must
        conclude nothing from it, neither change nor quiet.

        🔴 The collection itself is always part of a depth=1 answer, so a
        cap counted on ENTRIES declared a folder of MAX_PROPFIND_ENTRIES - 1
        children cut. What is asked for is the collection, the
        cap's worth of children, and one child MORE: that last entry is what
        makes `truncated` true only when the folder really holds more than the
        cap.
        """
        self.ensure_one()
        clean = _sanitize_nc_path(path)
        entries = self._webdav_propfind(
            clean, depth="1", limit=MAX_PROPFIND_ENTRIES + 2)

        # The href of a PROPFIND carries the WebDAV prefix of the service
        # account (/remote.php/dav/files/<user>). Strip it to get back to a
        # Nextcloud path comparable to `clean`, so that the collection itself
        # (always part of a depth=1 answer) is recognised by its path and not
        # by its position or its base name — a child folder may bear the name
        # of its parent.
        prefix = urlparse(self.webdav_url).path.rstrip("/")
        wanted = posixpath.normpath(clean)
        children = []
        for entry in entries:
            href = url_unquote(entry.get("href") or "")
            if prefix and href.startswith(prefix):
                href = href[len(prefix):]
            if not href.startswith("/"):
                href = "/" + href
            nc_path = posixpath.normpath(href)
            if nc_path == wanted:
                continue  # the collection itself
            if posixpath.dirname(nc_path) != wanted:
                # Not a direct child: a server that answered deeper than asked.
                _logger.warning(
                    "PROPFIND depth=1 on %s returned %s, which is not a direct "
                    "child; ignored", clean, nc_path,
                )
                continue
            children.append({
                "name": posixpath.basename(nc_path),
                "size": entry.get("size") or 0,
                "etag": entry.get("etag") or "",
                "dir": bool(entry.get("is_dir")),
            })
        children.sort(key=lambda c: c["name"])
        return children, len(children) > MAX_PROPFIND_ENTRIES

    def _webdav_get(self, path):
        """Download a file from Nextcloud via WebDAV GET.

        Returns the response content (bytes).
        """
        self.ensure_one()
        path = _sanitize_nc_path(path)
        url = self.webdav_url.rstrip("/") + url_quote(path)

        try:
            resp = requests.get(
                url,
                auth=self._get_auth(),
                timeout=60,
                verify=self._tls_verify,
            )
        except requests.RequestException as e:
            # Chained (``from e``): callers classify a network failure by
            # ``error.__cause__``, never by the translated message.
            raise UserError(
                _("Error while downloading: %s") % str(e)
            ) from e

        if resp.status_code == 404:
            raise UserError(
                _("File not found on Nextcloud: %s") % path
            )
        if resp.status_code != 200:
            raise UserError(
                _("WebDAV GET error: HTTP %s") % resp.status_code
            )
        return resp.content

    def _webdav_put(self, path, content, content_type="application/octet-stream"):
        """Upload a file to Nextcloud via WebDAV PUT.

        Args:
            path: Destination path on Nextcloud
            content: File content (bytes)
            content_type: MIME type

        Returns the HTTP response.
        """
        self.ensure_one()
        path = _sanitize_nc_path(path)
        url = self.webdav_url.rstrip("/") + url_quote(path)

        try:
            resp = requests.put(
                url,
                data=content,
                headers={"Content-Type": content_type},
                auth=self._get_auth(),
                timeout=120,
                verify=self._tls_verify,
            )
        except requests.RequestException as e:
            raise UserError(
                _("Error while uploading: %s") % str(e)
            )

        if resp.status_code not in (200, 201, 204):
            raise UserError(
                _("WebDAV PUT error: HTTP %s") % resp.status_code
            )
        return resp

    def _webdav_mkcol(self, path):
        """Create a directory on Nextcloud via WebDAV MKCOL."""
        self.ensure_one()
        path = _sanitize_nc_path(path)
        url = self.webdav_url.rstrip("/") + url_quote(path) + "/"

        try:
            resp = requests.request(
                "MKCOL",
                url,
                auth=self._get_auth(),
                timeout=30,
                verify=self._tls_verify,
            )
        except requests.RequestException as e:
            raise UserError(
                _("Error while creating the folder: %s") % str(e)
            )

        # 405 = already exists, that's fine
        if resp.status_code not in (200, 201, 204, 405):
            raise UserError(
                _("WebDAV MKCOL error: HTTP %s") % resp.status_code
            )
        return resp

    # === OCS Share API ===

    def _ocs_create_share(self, path, share_type=3, permissions=1,
                          expire_date=None, password=None):
        """Create a public share link via OCS API.

        Args:
            path: File path on Nextcloud
            share_type: 3 = public link (default)
            permissions: 1 = read-only (default)
            expire_date: Expiration date string (YYYY-MM-DD)
            password: Optional password for the share

        Returns dict with share info (url, token, id).
        """
        self.ensure_one()
        path = _sanitize_nc_path(path)

        # Apply defaults from config
        if expire_date is None:
            expire_dt = datetime.now() + timedelta(
                days=self.default_share_expiry_days
            )
            expire_date = expire_dt.strftime("%Y-%m-%d")

        if password is None and self.share_password_enabled:
            # Generate a random password
            alphabet = string.ascii_letters + string.digits
            password = "".join(secrets.choice(alphabet) for _ in range(16))

        url = (
            self.nextcloud_base_url.rstrip("/")
            + "/ocs/v2.php/apps/files_sharing/api/v1/shares"
        )

        data = {
            "path": path,
            "shareType": share_type,
            "permissions": permissions,
        }
        if expire_date:
            data["expireDate"] = expire_date
        if password:
            data["password"] = password

        try:
            resp = requests.post(
                url,
                data=data,
                headers={"OCS-APIRequest": "true"},
                auth=self._get_auth(),
                timeout=30,
                verify=self._tls_verify,
            )
        except requests.RequestException as e:
            raise UserError(
                _("OCS error while creating the share: %s") % str(e)
            )

        if resp.status_code not in (200, 201):
            _logger.error("OCS share creation failed: %s %s", resp.status_code, resp.text[:200])
            raise UserError(
                _("OCS error creating the share: HTTP %s") % resp.status_code
            )

        # Parse OCS XML response
        try:
            root = SafeET.fromstring(resp.text)
            data_el = root.find(".//data")
            result = {}
            if data_el is not None:
                url_el = data_el.find("url")
                if url_el is not None and url_el.text:
                    result["url"] = url_el.text
                token_el = data_el.find("token")
                if token_el is not None and token_el.text:
                    result["token"] = token_el.text
                id_el = data_el.find("id")
                if id_el is not None and id_el.text:
                    result["share_id"] = int(id_el.text)
            if password:
                result["password"] = password
            if expire_date:
                result["expire_date"] = expire_date
            return result
        except (ElementTree.ParseError, SafeET.DTDForbidden,
                SafeET.EntitiesForbidden, SafeET.ExternalReferenceForbidden) as e:
            _logger.error("Failed to parse OCS response: %s", e)
            raise UserError(
                _("Cannot read the OCS response for the share.")
            )

    # === Actions ===

    def action_test_connection(self):
        """Test connection to Nextcloud WebDAV endpoint."""
        self.ensure_one()

        try:
            results = self._webdav_propfind("/", depth="0")
            msg = _("Connection succeeded. Nextcloud server reachable.")
            self.write({
                "last_sync": fields.Datetime.now(),
                "last_sync_status": "success",
                "last_sync_message": msg,
            })
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "title": _("Connection test"),
                    "message": msg,
                    "type": "success",
                    "sticky": False,
                },
            }
        except UserError as e:
            msg = str(e)
            self.write({
                "last_sync": fields.Datetime.now(),
                "last_sync_status": "error",
                "last_sync_message": msg,
            })
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "title": _("Connection test"),
                    "message": msg,
                    "type": "danger",
                    "sticky": True,
                },
            }
