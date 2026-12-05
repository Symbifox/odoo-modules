"""Calendar event button: create a Nextcloud Talk room and store its URL.

Server-side button mirroring core's `set_discuss_videocall_location`. Reads
the per-instance NC config from `ir.config_parameter`, POSTs to the Spreed
OCS API to create a public conversation, then writes the resulting URL into
`videocall_location`. Because the URL does not contain the Discuss route,
`videocall_source` computes to `'custom'` and the value persists.

Two entry points, because the button has to work before the event exists:

- `create_nc_talk_room` is what the calendar form actually calls. It takes a
  room name rather than a recordset, so the quick-create popover can use it
  on an unsaved event; the JS then writes the URL into the in-memory record
  (see `static/src/js/nc_talk_form_controller.js`).
- `action_set_nc_talk_videocall_location` stays as the plain server button, so
  the feature degrades to its old behaviour if the assets bundle fails to load.
"""

import logging
import re

import requests

from odoo import _, api, exceptions, models

_logger = logging.getLogger(__name__)

_SPREED_ROOM_ENDPOINT = "/ocs/v2.php/apps/spreed/api/v4/room"
_TIMEOUT = 15
# Spreed room types: 1=one-to-one, 2=group, 3=public, 4=changelog, 5=formerly-one-to-one
_ROOM_TYPE_PUBLIC = 3


def _http_error_message(status_code, body):
    """Turn a Spreed HTTP failure into something a user can act on.

    The raw OCS payload for an auth failure is `{"ocs":{"meta":{"status":
    "failure","statuscode":401,...}}}`, which tells the person clicking the
    button nothing about what to do. Nextcloud answers 401 both for a wrong
    password and for a revoked app password, and app passwords are the only
    credential that works when the service account has 2FA — so the actionable
    advice is the same in either case: issue a new one and paste it in.
    """
    if status_code == 401:
        return _(
            "Nextcloud refused the service account (HTTP 401). The app "
            "password is wrong, expired or revoked. Create a new app password "
            "for this account in Nextcloud (Settings → Security → Create new "
            "app password) and paste it under Settings → Calendar → "
            "Nextcloud Talk."
        )
    if status_code == 403:
        return _(
            "Nextcloud accepted the service account but refused the action "
            "(HTTP 403). Check that the account is allowed to create "
            "conversations in Talk."
        )
    if status_code == 404:
        return _(
            "Nextcloud has no Talk API at this address (HTTP 404). Check the "
            "URL under Settings → Calendar → Nextcloud Talk, and that the "
            "Talk app is enabled."
        )
    return _(
        "Nextcloud Talk refused the request (HTTP %(code)s): %(body)s"
    ) % {"code": status_code, "body": body[:300]}


def create_talk_room(nc_url, nc_user, password, room_name):
    """Create a public Talk conversation. Returns (token, full_url).

    Raises UserError on HTTP / OCS failure with a message safe to show users.
    """
    nc_url = (nc_url or "").rstrip("/")
    endpoint = f"{nc_url}{_SPREED_ROOM_ENDPOINT}"
    headers = {
        "OCS-APIRequest": "true",
        "Accept": "application/json",
    }
    payload = {
        "roomType": _ROOM_TYPE_PUBLIC,
        "roomName": (room_name or "Odoo meeting")[:200],
    }
    try:
        resp = requests.post(
            endpoint,
            auth=(nc_user, password),
            headers=headers,
            data=payload,
            timeout=_TIMEOUT,
        )
    except requests.RequestException as exc:
        raise exceptions.UserError(_(
            "Could not reach Nextcloud Talk at %(url)s: %(err)s"
        ) % {"url": nc_url, "err": exc}) from exc

    if resp.status_code >= 400:
        raise exceptions.UserError(_http_error_message(resp.status_code, resp.text))

    try:
        data = resp.json()["ocs"]["data"]
    except (ValueError, KeyError) as exc:
        raise exceptions.UserError(_(
            "Unexpected Nextcloud Talk response: %(body)s"
        ) % {"body": resp.text[:300]}) from exc

    token = data.get("token")
    if not token:
        raise exceptions.UserError(_(
            "Nextcloud Talk created no token. Raw data: %(data)s"
        ) % {"data": data})
    return token, f"{nc_url}/call/{token}"


def moderator_accounts(raw, organizer_login):
    """Nextcloud accounts to make moderators of a room created for `organizer_login`.

    `raw` is the `bf_calendar_nc_talk.moderators` parameter: entries separated
    by commas, semicolons or line breaks, each one either

    * `nc_account` — moderator of every room created on this database;
    * `odoo_login=nc_account` — moderator only of rooms whose organizer is
      `odoo_login`, so two hosts on one database do not end up moderating
      each other's meetings.

    Same syntax as `bf_appointment.nc_talk_moderators`, on purpose: a tenant
    that runs both modules writes the same line twice. Never split on spaces:
    a Nextcloud user id may contain one.
    """
    organizer = (organizer_login or "").strip().lower()
    accounts = []
    for entry in re.split(r"[,;\n]", raw or ""):
        entry = entry.strip()
        if not entry:
            continue
        if "=" in entry:
            odoo_login, _sep, nc_account = entry.partition("=")
            if not organizer or odoo_login.strip().lower() != organizer:
                continue
            entry = nc_account.strip()
        if entry and entry not in accounts:
            accounts.append(entry)
    return accounts


def grant_talk_moderation(nc_url, nc_user, password, token, accounts):
    """Add each account to the room, then promote it to moderator.

    Without this, the only participant of a new room is the service account
    that created it: the host has to come in through the public link like a
    guest, with no moderation rights, no notification, and the room shows up
    nowhere in their Talk list.

    Room creation takes no participants, adding one does not return its
    `attendeeId`, and promotion only accepts that id. So: one add per account,
    ONE read of the participant list, then one promotion per account found.

    Never raises. A room without its moderator is still a usable room, and a
    meeting must not fail to get one because Nextcloud hiccupped; failures
    are logged as warnings. The first network failure (timeout, refused
    connection) ends the pass: Nextcloud is not answering, and every further
    call would make the person clicking wait another `_TIMEOUT` for nothing.
    Returns the accounts actually promoted.
    """
    base = "%s%s/%s" % ((nc_url or "").rstrip("/"), _SPREED_ROOM_ENDPOINT, token)
    headers = {"OCS-APIRequest": "true", "Accept": "application/json"}
    auth = (nc_user, password)
    service = (nc_user or "").lower()
    wanted = [a for a in accounts if a.lower() != service]  # it already owns the room
    if not wanted:
        return []
    promoted = []
    try:
        added = []
        for account in wanted:
            resp = requests.post(
                base + "/participants", auth=auth, headers=headers,
                data={"newParticipant": account, "source": "users"},
                timeout=_TIMEOUT,
            )
            if resp.status_code >= 400:
                _logger.warning(
                    "bf_calendar_nc_talk: Nextcloud refused to add %s to room %s (%s %s)",
                    account, token, resp.status_code, resp.text[:200])
                continue
            added.append(account)
        if not added:
            return []
        resp = requests.get(
            base + "/participants", auth=auth, headers=headers, timeout=_TIMEOUT)
        if resp.status_code >= 400:
            _logger.warning(
                "bf_calendar_nc_talk: cannot list participants of room %s (%s)",
                token, resp.status_code)
            return []
        # Nextcloud answers with the canonical user id, whose case may differ
        # from the parameter's; only `users` actors are accounts.
        attendees = {
            (p.get("actorId") or "").lower(): p.get("attendeeId")
            for p in resp.json()["ocs"]["data"]
            if p.get("actorType") == "users"
        }
        for account in added:
            attendee_id = attendees.get(account.lower())
            if not attendee_id:
                _logger.warning(
                    "bf_calendar_nc_talk: %s added to room %s but not found among "
                    "its participants, not promoted", account, token)
                continue
            resp = requests.post(
                base + "/moderators", auth=auth, headers=headers,
                data={"attendeeId": attendee_id}, timeout=_TIMEOUT,
            )
            if resp.status_code >= 400:
                _logger.warning(
                    "bf_calendar_nc_talk: promotion of %s refused on room %s (%s %s)",
                    account, token, resp.status_code, resp.text[:200])
                continue
            promoted.append(account)
    except requests.RequestException as exc:
        _logger.warning(
            "bf_calendar_nc_talk: Nextcloud stopped answering while seating the "
            "moderators of room %s (%s); %s promoted",
            token, type(exc).__name__, promoted or "none")
    except Exception:  # noqa: BLE001 — never blocking, see docstring
        _logger.exception(
            "bf_calendar_nc_talk: unexpected answer while seating the moderators "
            "of room %s; %s promoted", token, promoted or "none")
    return promoted


class CalendarEvent(models.Model):
    _inherit = "calendar.event"

    @api.model
    def _get_nc_talk_settings(self):
        """Return (url, user, password), raising if the bridge is unconfigured.

        The Nextcloud account is held in `nc_user`, never `user`: `_()` infers
        the language by reading the caller's frame locals and does `int()` on
        anything it finds under the name `user`. A local called `user` holding
        an account name turns every translated message in this method into
        `ValueError: invalid literal for int()`, which is exactly what the
        unconfigured-instance error used to raise instead of explaining itself.
        """
        params = self.env["ir.config_parameter"].sudo()
        nc_url = params.get_param("bf_calendar_nc_talk.url", "").strip()
        nc_user = params.get_param("bf_calendar_nc_talk.user", "").strip()
        password = params.get_param("bf_calendar_nc_talk.password", "")
        if not (nc_url and nc_user and password):
            raise exceptions.UserError(_(
                "Nextcloud Talk is not configured. Set the URL, service "
                "account and app password under Settings → Calendar → "
                "Nextcloud Talk."
            ))
        return nc_url, nc_user, password

    @api.model
    def create_nc_talk_room(self, room_name=None, organizer_id=None):
        """Create a Talk room and return its URL, without touching a record.

        Called over RPC by the calendar form controller, including from the
        quick-create popover where no event has been written yet. No leading
        underscore means any client can call it, so it is gated on internal
        users: the room it creates is public and costs a real object on the
        Nextcloud side.
        """
        if not self.env.user._is_internal():
            raise exceptions.AccessError(_(
                "Only internal users can create Nextcloud Talk rooms."
            ))
        return self._create_nc_talk_room(room_name, self._nc_talk_organizer(organizer_id))

    @api.model
    def _nc_talk_organizer(self, organizer_id):
        """The event's organizer as sent by the form, or the clicking user.

        The form sends the `user_id` it is editing, so a room created on a
        colleague's event seats the colleague's moderators, as the server
        button does. Only an active internal user is accepted; anything else
        (missing, archived, portal, garbage) falls back to the caller. This
        opens nothing new: an internal user can already set any organizer on
        an event and use the server button.
        """
        if organizer_id and isinstance(organizer_id, int) and not isinstance(organizer_id, bool):
            organizer = self.env["res.users"].sudo().browse(organizer_id).exists()
            if organizer and organizer.active and organizer._is_internal():
                return organizer
        return self.env.user

    @api.model
    def _create_nc_talk_room(self, room_name, organizer):
        """Create the room, then seat its human moderators.

        `organizer` decides which `odoo_login=nc_account` entries of
        `bf_calendar_nc_talk.moderators` apply: the event's organizer, on both
        the form path and the server-button path. Kept private so the only
        say an RPC caller has is the validated organizer above.
        """
        nc_url, nc_user, password = self._get_nc_talk_settings()
        token, room_url = create_talk_room(
            # Lu dans Nextcloud, par un lecteur inconnu : anglais pour tous.
            nc_url, nc_user, password, room_name=room_name or "Odoo meeting",
        )
        raw = self.env["ir.config_parameter"].sudo().get_param(
            "bf_calendar_nc_talk.moderators", "")
        promoted = grant_talk_moderation(
            nc_url, nc_user, password, token,
            moderator_accounts(raw, organizer.login if organizer else ""),
        )
        _logger.info(
            "bf_calendar_nc_talk: created Talk room %s for %r (user %s), moderators %s",
            token, room_name, self.env.user.login, promoted or "none",
        )
        return room_url

    def action_set_nc_talk_videocall_location(self):
        """Server-side fallback: create the room and write it on a saved event.

        Normally never reached — the form controller intercepts the button and
        calls `create_nc_talk_room` instead. It stays so the button still does
        something if the JS asset does not load.
        """
        self.ensure_one()
        if not self.id:
            raise exceptions.UserError(_(
                "Save the event before creating a Nextcloud Talk room."
            ))
        if not self.env.user._is_internal():
            raise exceptions.AccessError(_(
                "Only internal users can create Nextcloud Talk rooms."
            ))
        self.videocall_location = self._create_nc_talk_room(
            # Lu dans Nextcloud, par un lecteur inconnu : anglais pour tous.
            self.name or "Odoo meeting", self.user_id or self.env.user,
        )
        return True
