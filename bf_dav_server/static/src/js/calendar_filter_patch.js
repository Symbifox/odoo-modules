/** @odoo-module **/
// Part of bf_dav_server. See LICENSE file for full copyright and licensing details.
//
// The "Calendars" section of the Calendar app lists by default only the
// calendars that have a meeting in the period on screen. Here it always lists
// every calendar of the current user, in their own order and color, so one can
// be unchecked (or checked again) whatever the period shown.
//
// An ARCHIVED calendar is never listed, even when an event of the period on
// screen still points to it: archiving a calendar has to take it off the
// screen. Its events stay visible: for a dynamic section the core drops a
// record only when a filter of the same value exists and is unchecked
// (calendar_model.js:340-351), so taking the filter out of the list removes
// nothing. The assumed consequence is that those events can no longer be
// unchecked either.

import { patch } from "@web/core/utils/patch";
import { CalendarModel } from "@web/views/calendar/calendar_model";

const FIELD = "bf_dav_calendar_id";

patch(CalendarModel.prototype, {
    async loadDynamicFilterSection(data, fieldName, filterInfo, previousSection) {
        const section = await super.loadDynamicFilterSection(...arguments);
        if (fieldName !== FIELD || this.meta.resModel !== "calendar.event" || !section) {
            return section;
        }
        // The server is only asked about the values this section already holds;
        // an event with no calendar carries false, which is not an id.
        const candidates = section.filters
            .map((f) => f.value)
            .filter((value) => Number.isInteger(value));
        const previousFilters = previousSection ? previousSection.filters : [];
        let own;
        let archivedIds;
        let ownIds;
        try {
            const panel = await this.orm.call("bf.dav.calendar", "bf_panel_calendars", [
                candidates,
            ]);
            const mine = panel?.mine ?? [];
            archivedIds = new Set(panel?.archived_ids ?? []);
            ownIds = new Set(mine.map((cal) => cal.id));
            own = mine.map((cal) => {
                const filter =
                    section.filters.find((f) => f.value === cal.id) ||
                    this.makeFilterDynamic(
                        filterInfo,
                        previousFilters.find((f) => f.type === "dynamic" && f.value === cal.id),
                        fieldName,
                        {
                            id: cal.id,
                            [fieldName]: [cal.id, cal.display_name],
                            // The calendar's exact hex when a bridge gives it
                            // (bf_dav_server_color), else Odoo's index.
                            colorIndex: cal.color_hex || cal.odoo_color,
                        },
                        []
                    );
                filter.colorIndex = cal.color_hex || cal.odoo_color;
                return filter;
            });
        } catch (error) {
            // The panel keeps the list Odoo built on its own: the period's
            // calendars, archived ones included. Said out loud, because the
            // symptom reported is "the calendar I archived is still there".
            console.warn(
                "bf_dav_server: the Calendars panel falls back to Odoo's own list",
                error
            );
            return section;
        }
        const others = section.filters
            .filter((f) => !ownIds.has(f.value) && !archivedIds.has(f.value))
            .sort((a, b) => (a.value ? 0 : 1) - (b.value ? 0 : 1));
        section.filters = [...own, ...others];
        section.canCollapse = section.filters.length > 2;
        return section;
    },
});
