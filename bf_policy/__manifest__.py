{
    "name": "Symbifox — Blue Fox OS Policy",
    "version": "18.0.2.15.1",
    "category": "Tools",
    "summary": "Group-policy plane for Blue Fox OS endpoints — single source of "
               "truth for zero-touch install + config + policies",
    "description": """
Symbifox — Blue Fox OS Policy (the Blue Fox OS GPO)
===================================================
Org-level defaults + per-user overrides that provision and govern Blue Fox OS
endpoints. Served as a merged, schema-validated JSON at /api/v1/policy/me to a
user authenticated with an Authentik OIDC bearer token.

Covers:
  - Authorization: who may provision a machine (menu-driven, not hardcoded).
  - Zero-touch install image: OCI image ref + locale/keymap/timezone + the OIDC
    device-flow endpoints baked into the anonymous /blue-fox-install.ks kickstart
    (rendered by bf_zerotouch_install from bf.policy.org — see _kickstart_vars).
  - Install block: locale, keymap, timezone, hostname, root, sssd/LDAP login.
  - Policies: offline login (sssd cache) + expiry, MFA required, auto-lock.
  - Session: accent, wallpaper, Nextcloud mounts, pinned PWAs, clock format
    (12 h / 24 h) and a second clock when the person's timezone differs from
    the org's.
  - Browser: extensions forced into Brave (ExtensionInstallForcelist), picked
    from a catalogue per org and per person. Symbifox's own extensions are
    served by this module as signed CRX3 packages with a public update manifest
    at /bf_policy/extensions/update.xml; store extensions (Bitwarden…) come
    from the Chrome Web Store.
  - User: the person's photo (employee record, else user avatar), so the
    machine's login screen shows their face.

The Anaconda %pre script consumes the install/policies blocks; the firstboot
welcome agent consumes the session block. Schema: static/schema/policy.v2.json.

Single source of truth: the per-tenant zero-touch config that used
to live in a separate bf.zerotouch.tenant model is folded into bf.policy.org, so
one Policy row fully describes a tenant — from the install image down to the
session PWAs. bf_zerotouch_install now only renders the kickstart from this row.

Multi-tenant: /api/v1/policy/me is routed to a bf.policy.org by the
request Host (the domain typed at the GRUB zero-touch entry). With a single org
row, that row is served regardless of host; with several, an unmatched host is
refused (404) rather than leaking another tenant's policy.

Re-synchronisation: a machine now gets an identity of its
own. During the install, while the operator's bearer is still in hand, the %pre
calls POST /api/v1/policy/enroll and stores the returned per-machine secret at
/etc/bluefox/machine.json (0600, root). A daily timer then re-fetches the policy
from GET /api/v1/policy/machine with that secret and rewrites the machine's
provisioning.json — so a policy edited in Odoo reaches machines that are already
installed, instead of only new ones. Odoo keeps the sha256 of the secret, never
the secret; revoking a machine (Policy > Machines) cuts it off at the next sync
and blocks any re-enrolment under the same identity.

Disk passphrase escrow: with "Escrow disk passphrase" on,
the installer draws the LUKS passphrase itself and deposits it during the same
authenticated window as the enrolment, instead of a human typing one nobody
records. It is stored encrypted with a key read from the environment or
odoo.conf — never from the database — so a stolen dump opens no disk. Reading it
back needs a dedicated group that system administration does NOT imply, and
every reveal is counted, timestamped and attributed on the machine record. Fails
closed: no key configured means the deposit is refused and the installer falls
back to a typed passphrase, because a machine installed with a generated
passphrase nobody holds is worse than either.

Access hardening (18.0.2.11.0): portal, archived and out-of-company users are
refused in every provisioning mode, and the check is replayed at each machine
sync; new orgs default to "group" (nobody until groups are chosen), existing
orgs keep their mode. The bearer maps to a user through ONE configurable claim
matched exactly against the login (several matches = refusal). A machine
enrolled for another user or org cannot be re-enrolled (409), and an escrowed
passphrase is never overwritten. A disk passphrase can only be read through the
counted Reveal button, by the person who pressed it, for five minutes. Service
methods are not callable over RPC. The LDAP bind password is only served to
orgs in sssd login mode.

Extension conformance (18.0.2.14.0): the policy already installs the browser
extensions an organisation enforces, and nothing could say whether a workstation
really carries them. A browser profile can now REPORT, and only that: the server
names the identifiers to check, the browser answers with one of four words for
each — present and enabled, present but disabled, absent, or not reported — and
the server drops on the way back anything that is not in the catalogue enforced
for that person. Whatever else is installed is never asked for and never stored.
Nothing is ever blocked, for anyone: the policy served to a workstation carries
ExtensionInstallForcelist only, no blocklist and no allowlist, and an
administrator installs whatever they want. Reporting is opt-in, turned on by a
gesture in the companion browser extension, and turning it off deletes the
profile and everything it carried. The two report methods are the only writers:
nobody holds create or write on either model, so a forged call cannot file a
profile under a colleague's name.

Shared seats (18.0.2.12.0): a machine can belong to a seat profile instead of a
person — a lab where many people log in, or a machine lent to one borrower at a
time. The installer authenticates as usual and passes the profile code; the
machine is enrolled for the profile, named from the profile's counter, and
receives no one's personal settings. The policy lists who may open a session
(the profile's directory groups, plus the borrowers written on the machine),
and a shared seat is refused unless the org uses the directory login (sssd).
Archiving the profile stops serving its machines at their next sync.

Second factor at enrolment and tenant services (18.0.2.15.1): with
"MFA required to enrol a machine" on, /me and /enroll refuse (403 « second
factor required ») a token whose amr claim lacks "mfa", before any machine
record or escrow is written; the installer then installs a standalone,
unmanaged machine. Session logins stay password-only. Each machine records the
amr it was enrolled with. The policy now serves services.{nextcloud,
vaultwarden, authentik, odoo}.url (https only, "" otherwise) and org.name, so
a machine stops reaching the publisher's own services when it belongs to
another organisation. Auto-lock is bounded to 0-1440 minutes, 0 = not enforced.

Departure of the person: lock or wipe (18.0.2.15.1). Revoking a
machine never touched a byte on its disk, and its cached password stayed valid
offline for `offline_max_days`. A machine record now carries an ORDER: either
purge the credential cache (the offline window closes at once, the disk is
untouched — on a shared machine the order can be narrowed to the one person
leaving, at the cost of only invalidating their cache instead of closing the
window), or destroy the LUKS keyslots and reboot
(once rebooted, the volume no longer opens with any known passphrase, and no
sector was rewritten). An order in flight changes what /api/v1/policy/machine returns: the answer is
then a payload of its own, schema `bf-policy/order-v1`, carrying ONLY the order
— whether the person is still authorized or not. The `bf-policy/v2` policy
never carries `departure.order`: it used to, as an additive key, and that was
wrong twice over. The order landed in a world-readable policy-public.json (0644)
where the person being locked out could read that a wipe was on its way, and an
agent that does not know the block simply IGNORED it, exiting 0 with a green
unit, while the record read "order delivered to the machine" forever. With a
schema of its own, that agent falls on "off-schema answer", writes nothing,
keeps its policy, and SAYS SO. The consequence is accepted: a machine carrying
an order gets no policy update while the order is in flight. The report comes
back on POST /api/v1/policy/departure-done. The order carries its own target
(`seat_only`, `target_login`), because on a shared machine the person leaving is
not necessarily the one it was enrolled for.

"Delivered" is not "delivered to an agent that can read it". The machine
announces what it can do at every sync, in the `X-BFOS-Capabilities` HTTP
header (`departure` = it knows how to read an order payload and act on it); the
record keeps the last announcement, and the confirmation screen REFUSES to post
an order on a machine whose last sync did not announce it. There is one way out,
a checkbox that says what it costs ("Poser quand meme, j'assume"), because the day
the image is not yet everywhere is exactly the day someone needs to lock a
machine.

How an order can be posted, and how it cannot. The `wipe_*` fields are behind
the same kind of `groups=` as the escrowed passphrase, so a dedicated right —
which system administration does NOT imply — is needed to write any of them;
`write` refuses them outside the confirmation screen (context key AND superuser
mode, because a context travels over RPC), refuses archiving a record that
carries an unconfirmed order, and refuses rewriting its UUID or hostname while
one is in flight — rewriting the UUID would make the machine refuse that order
forever, which cancels a wipe without holding the right to cancel it. The screen
asks for the hostname to be retyped and shows the machine UUID and the
organisation next to it, because hostnames are not unique. The author, the time
and the reason stay on the record, and the reason is NOT served to the machine:
it would end up in a world-readable policy-public.json.

Where that separation stops, said plainly rather than implied. A `groups=` hides
reading and writing a column; it hides neither `search` nor `read_group`. A
system administrator without the guardian right can therefore find WHICH
machines carry an order, group them by state, and reconstruct `wipe_order_id`
with a prefix oracle in `=like` — guessing it rather than reading it. And the
guardian right is a dead role without `base.group_system`, because the model
itself is only granted to system administration: the separation works one way
only. An administrator is not a guardian; a guardian is necessarily an
administrator.

And one thing Python cannot refuse: `org_id` and `user_id` carry
`ondelete="cascade"`, so deleting a `res.users` or a `bf.policy.org` row removes
the machine record — with its order, its author, its reason and its thread — at
the PostgreSQL level, before any override is consulted. Deleting the machine
record itself IS refused while an order is in flight; deleting what it points at
is not. Archive a person who leaves, do not delete them. A test documents the
real behaviour so nobody reads the opposite here.

⚠️ The order travels BEFORE the revocation, never after: a revoked machine gets
a 401 and asks for nothing more, so an order posted afterwards would never be
delivered. The Revoke button therefore REFUSES a machine carrying an undelivered
order, and it is a confirmed WIPE — not a lock — that archives the record: a
locked machine has an intact disk and must keep receiving its policy.

The machine reports back with one of three words: `done`, `failed` (it tried
and will retry at the next sync) or `refused` (its own guard refused to act —
most often an order that does not name THIS machine). A refusal is not a
failure: it leaves the order posted, counts in its own column, and reads as
waiting for a person, instead of looking like a machine that is simply offline.

And a `done` is not always a wipe. When the machine left one of ITS OWN
encrypted volumes intact — an /etc/crypttab entry the removable-media belt
excluded — it still reports `done`, but its detail starts with `INCOMPLET`;
reporting `failed` would fail every endpoint carrying an external encrypted
backup disk declared in crypttab. Odoo records that on `wipe_incomplete`, keeps
the escrowed passphrase (flagging it for removal would have a guardian drop the
key of a perfectly readable volume — the untreated one, holding the keyslot of
the person who is leaving, who knows its passphrase), says so on the record with
a banner and a ribbon of its own, lets a new order be posted once the record
is reactivated, and gives it a
filter and a column: an incomplete wipe that cannot be seen is a wipe everyone
believes was done.

What this does not promise. A machine that never comes back online is never
wiped, and neither is one whose agent does not know how to read an order; that
is true of every fleet suite, including those that sell it as a guarantee. This
is why the screen refuses to post an order until the machine has said it can. A confirmed wipe is the MACHINE'S WORD: nothing proves the keyslots
are gone, so the escrowed passphrase is only flagged for removal and a person
has to press "Constater le disque et retirer le sequestre" after looking at
the disk. A report that arrives
out of order is refused with a 409 but recorded on the record and in its log,
because a disk destroyed while the order was being cancelled must not vanish
without a trace. An exact REPLAY of the last closed report is the one exception:
it is answered 200, so that an acknowledgement lost to a dropped Wi-Fi does not
leave the machine powered on for ever — and with it the window in which the wipe
is still reversible, the master key being in the kernel for as long as the
volume is open. At-rest encryption remains the real answer; the wipe is one
belt more.
    """,
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",  # Business Source License 1.1, see LICENSE
    # mail: bf.policy.machine inherits mail.thread for ONE reason: a refused
    # departure report (order cancelled while the machine was wiping) leaves an
    # internal note on the record instead of being dropped.
    "depends": ["base", "web", "mail"],
    "data": [
        # Groups BEFORE the ACLs: ir.model.access.csv references one.
        "security/bf_policy_groups.xml",
        "security/ir.model.access.csv",
        "security/bf_policy_rules.xml",
        "data/bf_policy_extension_data.xml",
        "views/bf_policy_views.xml",
        "views/bf_policy_conformance_views.xml",
        "views/bf_policy_menus.xml",
    ],
    "auto_install": False,
    "installable": True,
    "application": True,
}
