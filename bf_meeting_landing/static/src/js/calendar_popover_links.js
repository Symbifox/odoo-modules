/** @odoo-module **/
// Part of bf_meeting_landing. See LICENSE file for full copyright and licensing details.
//
// The meeting's pages, the meeting page first, above the video call and apart
// from it, on the popover of the Calendar app.
//
// The links are asked once, when the popover opens, and never with the grid:
// the meeting page's address draws a token, and a grid of two hundred events
// would draw two hundred. Not awaited: the popover opens at once.

import { onWillStart, useState } from "@odoo/owl";
import { patch } from "@web/core/utils/patch";
import { AttendeeCalendarCommonPopover } from "@calendar/views/attendee_calendar/common/attendee_calendar_common_popover";

patch(AttendeeCalendarCommonPopover.prototype, {
    setup() {
        super.setup(...arguments);
        this.bfLinks = useState({ items: [] });
        onWillStart(() => {
            this.bfLoadLinks();
        });
    },

    async bfLoadLinks() {
        const record = this.props.record;
        if (!record.id || !this.isEventDetailsVisible) {
            return;
        }
        try {
            const items = await this.orm.call("calendar.event", "bf_popover_links", [[record.id]]);
            this.bfLinks.items = Array.isArray(items) ? items : [];
        } catch (error) {
            console.warn("bf_meeting_landing: links not loaded for the popover", error);
        }
    },
});
