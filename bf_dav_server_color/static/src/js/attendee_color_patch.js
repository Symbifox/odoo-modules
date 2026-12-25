/** @odoo-module **/
/**
 * In Odoo's Calendar app, an event wears the color bf_color resolves
 * for it (its calendar's hex), not the color of its first attendee.
 *
 * Odoo's attendee model sets the color from the attendees AFTER the record is
 * normalized, which undoes bf_color's own patch. Same gesture as the one of
 * calendar_nextcloud_sync, here so that it holds without that module.
 */
import { AttendeeCalendarModel } from "@calendar/views/attendee_calendar/attendee_calendar_model";
import { patch } from "@web/core/utils/patch";

const HEX = /^#[0-9a-f]{6}$/i;

patch(AttendeeCalendarModel.prototype, {
    async updateAttendeeData(data) {
        await super.updateAttendeeData(data);
        for (const record of Object.values(data.records)) {
            const color = record.rawRecord.color_resolved;
            if (typeof color === "string" && HEX.test(color)) {
                record.colorIndex = color;
            }
        }
    },
});
