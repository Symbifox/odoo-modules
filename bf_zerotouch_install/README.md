# Symbifox — Blue Fox OS Zero-Touch Install (`bf_zerotouch_install`)

Install a **Blue Fox OS** workstation by typing one word: your organisation's
domain. This module serves the kickstart that the Blue Fox OS installer fetches
from its boot menu, rendered from the policy your Odoo already holds
([`bf_policy`](../bf_policy)). The person at the keyboard approves the install
on their phone; everything else — disk, language, keyboard, sign-in, apps —
comes from Odoo.

## How it works

1. At the installer's boot menu, someone picks *Install Blue Fox OS
   (zero-touch)* and types the organisation's domain.
2. The installer downloads `https://<domain>/blue-fox-install.ks` from this
   module. The kickstart is rendered from the company's policy record: OS
   image, locale, keyboard, timezone and identity-provider endpoints.
3. Its `%pre` step runs an **OIDC device flow**: a code and a QR code appear on
   screen, and the operator approves on a second device, so multi-factor
   authentication is preserved and no password is typed on the machine.
4. With that approval, the installer fetches the person's merged policy, enrols
   the machine (and, if enabled, escrows its disk passphrase) through
   `bf_policy`, then installs the image.
5. Its `%post` step applies the policy — hostname, locale, directory sign-in,
   root account, Flatpak apps — and leaves the session settings for the
   first-boot welcome agent.

The install never aborts because the network or the identity provider failed:
it falls back to the organisation's defaults and asks at the console for what
it could not decide. In particular, when the installer cannot confirm what is
already on the disk, it **does not partition by itself** — it asks, so a
machine that already carries another system is never wiped by accident.

## What is served

- `GET /blue-fox-install.ks` — public by design: the installer fetches it
  before any login can exist. It contains no secret, only the image reference,
  the policy URL and the public OIDC endpoints.
- The response embeds two scripts from `data/`: `bfos_provision.py` (the `%pre`
  device flow, enrolment, disk plan and escrow) and `bfos_apply.py` (the
  `%post` policy applier). Both are standard-library Python, since the
  installer environment has no extra packages.
- A company with no OCI image configured on its policy record has zero-touch
  disabled (HTTP 404). With several companies in one database, a request is
  routed by the host it arrives on, and an unknown host is refused.

## Template variables are checked

The organisation's values are written as-is into the `%pre` (the installer's
root shell), into kickstart commands and into the `%post`'s `tenant.json`. The
renderer checks them one by one (`_FORMES` in `controllers/main.py`) and answers
**500** when one leaves its form (a quote, `$(...)`, a space, a line break…): an
installation that does not start is better than code run as root. Odoo's log
names the refused variable. The display name (`TENANT_NAME`), the only free
text, is escaped as a JSON string and cannot contain `{{...}}`.

The record is also judged **when it is saved**, by the same function
(`_variables_refusees`, a single source of the forms): once an image is set,
saving a keyboard `'ca','cz (qwerty)'`, a timezone followed by a space, a domain
with a path or a name containing `{{X}}` is refused, naming the field. X layouts
are written `'ca','us'`, a variant in parentheses without spaces: `'ca(multix)'`.
The constraint only applies when those fields are written: an upgrade does not
revalidate existing records, which the renderer still guards.

## Image signature

The installer only pulls the image if its cosign signature verifies
(`armer_verification_image` in `data/bfos_provision.py`: key, `registries.d`,
`sigstoreSigned` + `matchRepository`). The rule accepts two keys (`keyPaths`, a
valid signature by either is enough): the publishing key
(`/etc/pki/bfos-cosign.pub`, replaced by `/run/install/repo/bfos-cosign.pub`
when the ISO carries one) and the offline backup key
(`/etc/pki/bfos-cosign-secours.pub`, always the embedded copy). An image pushed
under `:latest` but **not yet signed** therefore makes the installation fail in
Anaconda, on purpose: the installer never falls back to the unverified line when
the signature is missing.

So that the operator knows why, the `%pre` asks first, with the same judge:
`skopeo copy` under the installer's policy towards a closed destination
(`127.0.0.1:1`), which checks the signature without downloading a layer. A
missing signature and a present-but-refused one are told apart on the console,
repeated at the end of the `%pre` and left on screen for 20 seconds. On a
refusal, the `%pre` starts neither the device flow nor the enrolment (no machine
record, no escrowed passphrase for an installation that cannot complete). The
probe stops nothing: without skopeo, without network, on a signature read error
(5xx, 429) or without a clear answer, it notes it in the log
(`/tmp/bfos-provision-pre.log`, copied to the EFI partition) and the
installation goes on.

A second factor refused at enrolment (`bf_policy` with *MFA required to enrol a
machine*) is not a failure either: the console says so, and the installer goes
on with a standalone, unmanaged machine.

## Requirements

- Odoo 18.0 and [`bf_policy`](../bf_policy).
- A Blue Fox OS installer image whose boot menu offers the zero-touch entry.
  The OS image and installer are maintained separately and are not part of this
  repository; the files under `data/` mirror the installer scripts they ship.
- An OIDC provider supporting the device authorisation grant (built and tested
  against Authentik).

## Configuration

On the company's **Policy › Org Defaults** record, fill the *Zero-Touch* tab:
OCI image, secondary locale, installer keyboard layouts, device-authorisation
and token endpoints, and the public OIDC client id. The domain on that record
is the one people type at the boot menu.

## Licence

Business Source License 1.1 — see [LICENSE](LICENSE). Each version converts to
LGPL-3.0-or-later on its Change Date (2030-12-09 for this version), or on the
fourth anniversary of its first public distribution, whichever comes first.

## Changelog

- **18.0.4.2.0** — The image line comes from a file the `%pre` writes, and
  `bfos_provision.py` arms the installer's signature policy (two keys) before
  rewriting it without `--no-signature-verification`; a `%pre` probe says why an
  unsigned image cannot install. Template variables are checked at render time
  and when the record is saved. Secrets of the `%post --nochroot` only land in
  the installed system's root. A shared seat does not mint Nextcloud credentials
  for the operator. Pairs with `bf_policy` 18.0.2.15.1 (second factor at
  enrolment).
