# Contact absences in the SIP phone (`bf_contact_absence_phone`)

The absence banner from the core module, in the browser phone, on the person
you are calling or who is calling you.

Nothing is blocked: calling someone on holiday is sometimes exactly what you
want, and it is often their mobile anyway.

## Where it sits, and why

On the phone's **launcher**, not on its panel. The launcher already holds the
state of the phone service (so it knows who is on the line), and it is the
launcher that decides whether to show the panel. The banner therefore survives
the panel being opened and closed.

## Why a separate module

The banner's template **inherits** the phone's template. An OWL template
inheritance cannot be conditional: if the inherited module is absent, the whole
asset bundle falls over. So the dependency decides the split, not a preference
of form.

## Technical notes

* ⚠️ The launcher component is **not exported** by its module: the patch picks
  it up from the `main_components` registry, where it registers itself as
  `{ Component: SoftphoneLauncher }`.
* No new server method: the launcher calls
  `bf.partner.absence.hint_for_thread`, the core module's single public entry
  point. What the banner shows is what that method returns for the person on
  the line.
* The banner follows `state.partnerId` of the phone service: it reloads when
  the person on the line changes, and disappears when there is nobody.

## Requirements

* `bf_contact_absence` (the core: absences, and the hint the banner shows)
* `bf_softphone` (the browser phone). ⚠️ `bf_softphone` is LGPL-3 but does not
  load without `bf_sms_archive`, which is published under the Business Source
  License 1.1.

## Languages

The source strings are **English** and `i18n/fr_CA.po` carries the French, like
the rest of the contact absences family. The banner's icon label, read aloud by
screen readers, is "Absence" in French: a noun, so that it agrees with nobody.

## Licence

Business Source License 1.1, see `LICENSE`. Production use for your own
internal operations is granted; providing it to third parties as a product or
service requires a separate agreement. Each version converts to
LGPL-3.0-or-later on its Change Date, stated in `LICENSE`.
