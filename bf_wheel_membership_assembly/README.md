# Prize Wheel: Attendance at an Assembly (`bf_wheel_membership_assembly`)

The bridge between the prize wheel (`bf_wheel`) and the members' assembly
(`bf_membership_assembly`). It installs itself when both are present.

A wheel that draws among the people present by QR code can name an assembly that
is convened or open. A member signed in to their account who scans the wheel's
code is then marked **on site** on the voter list, in addition to joining the
wheel. The projected screen adds the number of **voting members** and the state
of the **quorum** to the attendance count.

## Who counts at the assembly

Only a **signed-in** person who is **the person who votes** on a line of the list
is marked present: the member themself, or the voting delegate of a member
organisation. One person can carry several lines (their own, and the one of the
organisation they represent): all of them are marked.

A person without an account, or whose account is not on the list, counts for the
draw only. A name given at the door does not prove membership. The phone says
so, and invites a member to sign in.

## What the QR code does not touch

- A line already **on site** or **remote**: it is already present.
- A **proxy**: it is a written act that the door does not undo. The person who
  gave it and wants to vote themself goes to the secretariat, and their phone
  tells them so.
- An assembly that is **draft, closed or cancelled**: the list is not convened
  yet, or no longer changes.

Every attendance noted by the code is logged on the assembly's chatter, in the
name of the person who scanned. 🔴 Before the *Confirmer ma présence* button, the
page announces that it also records attendance **on site** at the assembly: a
link passed around in the chat of a hybrid assembly must not record someone
following remotely as "in the room" without their knowing.

## Linking an assembly

Linking an assembly to a wheel requires the right to **write** that assembly. The
check runs on what is written, after the creation, so a default value from the
context does not bypass it. The assembly must also belong to the wheel's
company: the wheel then writes the voter list in `sudo`. A wheel that already
has sign-ins does not change assembly; empty the attendance list first.

## Removal

When the facilitator removes a sign-in from the wheel, the attendance that **this
code** had recorded goes back to « Absence », and the assembly's chatter says so.
An attendance recorded by the secretariat, or corrected since (remote), does not
move. A voter who already holds proxies cannot become absent again (the list
would refuse it): they leave the wheel, their attendance stays, and the
assembly's chatter flags it to the secretariat. A bulk removal therefore does
not fail on them.

A person still signed in, and in play, on **another** wheel of the same assembly
stays on site, and that other sign-in now carries their attendance: removing it
in turn undoes it.

🔴 *Remettre* (restore) records again **only what the removal had undone**. A
person who left, whom the secretariat set back to absent, does not return to the
quorum through *Retirer* then *Remettre*.

Removing and restoring are **facilitator** actions (any internal user): they
change the voter list without rights on the members. This is deliberate, and
bounded to the lines the QR code recorded itself; each action is logged on the
assembly's chatter.

⚠️ Self check-in to a quorum has real consequences. The QR code is projected in
the room; a shared photo would let an absent member claim to be present. The
secretariat keeps the list: every attendance that came from the code is logged
as such and can be removed from the wheel.

## Requirements

- `bf_wheel` 18.0.1.3.0 or later (the attendance QR code).
- `bf_membership_assembly`.

## Languages

The interface is written in French. `i18n/en_CA.po` provides English.

## Licence

Business Source License 1.1. Change Date: on 2030-12-02 this version converts to
LGPL-3.0-or-later. Internal use stays free; reselling or hosting it for a third
party needs a written agreement. See `LICENSE`.
