/** @odoo-module **/
// Part of bf_dav_server. See LICENSE file for full copyright and licensing details.
//
// The calendar an event lives in, on the popover of the Calendar
// app, and the way to move it to another of one's calendars without opening
// the form. Only the organizer moves an event: the calendar is one field of the
// event, so moving someone else's meeting would take it out of THEIR calendar.
// The choices are the current user's live calendars (bf_panel_calendars, the
// same list as the Calendars panel), asked once when the popover opens, and
// only when the move is offered.

import { onWillStart, useState } from "@odoo/owl";
import { patch } from "@web/core/utils/patch";
import { AttendeeCalendarCommonPopover } from "@calendar/views/attendee_calendar/common/attendee_calendar_common_popover";

patch(AttendeeCalendarCommonPopover.prototype, {
    setup() {
        super.setup(...arguments);
        this.bfDav = useState({ choices: [] });
        // Not awaited: the popover opens at once, the select appears when the list is in.
        onWillStart(() => {
            this.bfDavLoad();
        });
    },

    async bfDavLoad() {
        if (!this.bfDavCanMove) {
            return;
        }
        try {
            const panel = await this.orm.call("bf.dav.calendar", "bf_panel_calendars", [[]]);
            const mine = panel?.mine ?? [];
            // Offered only when the event's calendar is one of them: a select that
            // showed another calendar as chosen would lie about where it lives.
            if (mine.some((cal) => cal.id === this.bfDavCalendar.id)) {
                this.bfDav.choices = mine;
            }
        } catch (error) {
            console.warn("bf_dav_server: calendars not loaded for the popover", error);
        }
    },

    /** ``{id, name}`` of the event's calendar, or null (field absent from the view, or empty). */
    get bfDavCalendar() {
        const raw = this.props.record.rawRecord.bf_dav_calendar_id;
        return Array.isArray(raw) && raw.length ? { id: raw[0], name: raw[1] } : null;
    },

    get bfDavCanMove() {
        return Boolean(
            this.bfDavCalendar && this.isEventEditable && this.isCurrentUserOrganizer &&
            this.isEventDetailsVisible
        );
    },

    async bfDavMove(ev) {
        const target = parseInt(ev.target.value, 10);
        if (!target || !this.bfDavCalendar || target === this.bfDavCalendar.id) {
            return;
        }
        // The server moves the whole series: one resource in calendar apps.
        try {
            await this.orm.call(this.props.model.resModel, "bf_dav_move_to", [
                [this.props.record.id],
                target,
            ]);
        } catch (error) {
            // Refused: the select goes back to where the event still is.
            ev.target.value = String(this.bfDavCalendar.id);
            throw error;
        }
        await this.props.model.load();
        this.props.close();
    },
});
