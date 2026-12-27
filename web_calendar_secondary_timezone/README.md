# Calendar secondary timezone gutter (`web_calendar_secondary_timezone`)

Adds a per-user **Secondary Timezone** to Odoo's calendar. When it is set, the
week and day views show a second timezone stacked under the primary time in the
left time gutter, with a day-rollover badge (`+1` / `-1`) when the two zones fall
on different calendar days.

It helps quote coherent meeting times to people in another zone, for example
working from Auckland while quoting Montréal time, and the reverse.

## Behaviour

* Fully generic: no timezone is hardcoded.
* The render hook is frontend-only and fails soft: any conversion error falls
  back to the stock primary label. With no secondary timezone set, the calendar
  behaves exactly like stock Odoo.
* Daylight saving time is handled: the conversion is anchored to the date shown
  in the calendar (not to FullCalendar's epoch-based slot marker), so the offset
  reflects the real DST state of the viewed week or day. The week view shares one
  gutter, so on the rare week that straddles a DST change it shows the offset of
  that week's anchor day; the day view is always exact.
* The month view has no time gutter and is unaffected.

## Usage

1. Open your preferences (avatar, top right → *My Profile* / *Preferences*).
2. Set **Timezone** to your primary zone and **Secondary Timezone** to the zone to
   stack underneath.
3. Open **Calendar** in **Week** or **Day** view. Each gutter slot now shows both:

   ```
   09:00
   17:00 (-1)
   ```

4. Clear **Secondary Timezone** to return to the stock gutter.

## Requirements

`web`.

## Languages

The source strings are English; `i18n/fr_CA.po` carries the French.

## Licence

AGPL-3, see `LICENSE`.
