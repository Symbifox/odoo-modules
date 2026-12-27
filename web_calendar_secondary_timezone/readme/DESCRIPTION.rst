This module adds a per-user **Secondary Timezone** to Odoo's calendar. When set,
the week and day views show a second timezone stacked underneath the primary
time in the left time gutter, with a day-rollover badge (``+1`` / ``-1``) when
the two zones fall on different calendar days.

It is useful for quoting coherent meeting times to people in another zone -- for
example operating from Auckland while quoting Montréal time, and the inverse.

The module is fully generic: no timezone is hardcoded. The render hook is
frontend-only and fails soft (any conversion error falls back to the stock
primary label). When no secondary timezone is configured, the calendar behaves
exactly like stock Odoo with zero added overhead.

Daylight Saving Time is handled correctly: the conversion is anchored to the
date currently displayed in the calendar (not to FullCalendar's epoch-based slot
marker), so the secondary offset reflects the real DST state of the viewed
week/day and updates as you navigate between periods. Note that the time gutter
is a single shared axis in week view, so on the rare week that straddles a DST
transition the gutter shows the offset for the anchor day of that week; day view
is always exact.
