/** @odoo-module **/
// Copyright 2026 Les Services de consultation Blue Fox Inc.
// License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import { patch } from "@web/core/utils/patch";
import { session } from "@web/session";
import { user } from "@web/core/user";
import { CalendarCommonRenderer } from "@web/views/calendar/calendar_common/calendar_common_renderer";

const { DateTime } = luxon;

/**
 * Patch the calendar's FullCalendar option getter to inject a `slotLabelContent`
 * render hook that stacks a secondary timezone underneath the primary time.
 *
 * Design goals (see module README):
 *  - Zero overhead when unused: if the user has no secondary_tz, return the
 *    stock options untouched so the calendar behaves byte-for-byte like stock.
 *  - Fail soft: any conversion error renders the primary (stock) label only.
 */
patch(CalendarCommonRenderer.prototype, {
    get options() {
        const opts = super.options;

        const secondaryTz = session.web_calendar_secondary_tz;
        if (!secondaryTz) {
            // No secondary zone configured -> stock behaviour, no hook.
            return opts;
        }

        // Primary zone the gutter is already rendered in. Use FullCalendar's
        // actual axis zone (luxon's default zone, which the renderer passes as
        // `timeZone`) so our reconstructed wall time always matches the primary
        // labels. Falling back to `user.tz` / browser-local could drift from
        // what FC actually rendered (e.g. while travelling across zones).
        const primaryTz =
            luxon.Settings.defaultZone.name ||
            user.tz ||
            user.context?.tz ||
            DateTime.local().zoneName;

        return {
            ...opts,
            slotLabelContent: (arg) => {
                // Always-available primary span (also the fail-soft fallback).
                const primarySpan = document.createElement("span");
                primarySpan.className = "o_cal_sectz_primary";
                primarySpan.textContent = arg.text;

                try {
                    // GOTCHA 1 (the slot's wall time): Odoo's calendar passes
                    // `arg.date` as a REAL Date (FullCalendar does
                    // `dateEnv.toDate(marker)`), NOT a pseudo-UTC wall marker.
                    // So its UTC fields are the actual instant, and
                    // getUTCHours() is offset by the axis zone -- a 12h / AM-PM
                    // flip for zones like +12. Recover the slot's wall time by
                    // reading the instant back in the axis zone (primaryTz).
                    //
                    // GOTCHA 2 (DST): that marker is epoch-dated, so anchor the
                    // wall time to the currently-displayed date; the secondary
                    // offset then reflects the correct DST state for the viewed
                    // week/day (and updates as the user navigates).
                    const marker = DateTime.fromJSDate(
                        arg.date instanceof Date ? arg.date : new Date(arg.date)
                    ).setZone(primaryTz);
                    // `this.props.model.date` is a live luxon DateTime for the
                    // active calendar period; read it here (not captured) so it
                    // tracks navigation. Fall back to "now" if unavailable.
                    const ref = this.props.model?.date || DateTime.local();
                    const wall = DateTime.fromObject(
                        {
                            year: ref.year,
                            month: ref.month,
                            day: ref.day,
                            hour: marker.hour,
                            minute: marker.minute,
                        },
                        { zone: primaryTz }
                    );
                    const secondary = wall.setZone(secondaryTz);

                    // Day-rollover badge = difference of the two CALENDAR dates.
                    // Compare the dates only (zone-stripped): doing
                    // `secondary.startOf("day").diff(wall.startOf("day"))` is
                    // wrong because those two midnights live in different zones,
                    // so their instant difference carries the offset and rounds
                    // to the wrong integer. Rebuilding plain dates in a single
                    // zone yields a clean day delta (and survives month/year
                    // boundaries, e.g. 31 -> 1).
                    const wallDate = DateTime.fromObject({
                        year: wall.year,
                        month: wall.month,
                        day: wall.day,
                    });
                    const secDate = DateTime.fromObject({
                        year: secondary.year,
                        month: secondary.month,
                        day: secondary.day,
                    });
                    const dayDiff = Math.round(
                        secDate.diff(wallDate, "days").days
                    );
                    let label = secondary.toFormat("HH:mm");
                    if (dayDiff > 0) {
                        label += ` (+${dayDiff})`;
                    } else if (dayDiff < 0) {
                        label += ` (${dayDiff})`; // already negative
                    }

                    const secondarySpan = document.createElement("span");
                    secondarySpan.className = "o_cal_sectz_secondary";
                    secondarySpan.textContent = label;

                    const wrapper = document.createElement("div");
                    wrapper.className = "o_cal_sectz_wrapper";
                    wrapper.appendChild(primarySpan);
                    wrapper.appendChild(secondarySpan);
                    return { domNodes: [wrapper] };
                } catch {
                    // Fail soft: primary (stock) label only.
                    return { domNodes: [primarySpan] };
                }
            },
        };
    },
});
