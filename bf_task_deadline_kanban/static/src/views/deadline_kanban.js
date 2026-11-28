/** @odoo-module */
/**
 * Task kanban grouped by deadline: a card dragged to another date column moves
 * the deadline of its task.
 *
 * Odoo refuses to move a record between groups of a date field
 * (`MOVABLE_RECORD_TYPES`), and where it does (CRM forecast) it writes the end
 * of the target column, the last second for a datetime: the task would lose
 * its time of day. Here the
 * server computes the new deadline (`bf_kanban_move_deadline`), under the
 * rights of the person, and the card goes back where it was when it refuses.
 */

import { patch } from "@web/core/utils/patch";
import {
    ProjectTaskKanbanDynamicGroupList,
    ProjectTaskKanbanModel,
} from "@project/views/project_task_kanban/project_task_kanban_model";
import { ProjectTaskKanbanRenderer } from "@project/views/project_task_kanban/project_task_kanban_renderer";

const CHAMP = "date_deadline";
// The granularities the server knows how to move (`bf_kanban_move_deadline`).
const GRANULARITES = ["day", "week", "month", "quarter", "year"];

function groupementEcheance(groupBy) {
    const [champ, granularite] = (groupBy?.[0] || "").split(":");
    if (champ !== CHAMP) {
        return false;
    }
    const grain = granularite || "month";
    return GRANULARITES.includes(grain) ? grain : false;
}

function borne(group) {
    // The "no deadline" column has no range.
    return group.range ? { from: group.range.from, to: group.range.to } : false;
}

patch(ProjectTaskKanbanRenderer.prototype, {
    isMovableField(field) {
        if (field.name === CHAMP) {
            return Boolean(groupementEcheance(this.props.list.groupBy));
        }
        return super.isMovableField(...arguments);
    },
});

patch(ProjectTaskKanbanModel.prototype, {
    async _webReadGroup(config, orderBy) {
        if (groupementEcheance(config.groupBy)) {
            // A copy: the context of the view itself stays as it was.
            config = {
                ...config,
                context: { ...config.context, bf_deadline_kanban: true },
            };
        }
        return super._webReadGroup(config, orderBy);
    },
});

patch(ProjectTaskKanbanDynamicGroupList.prototype, {
    async moveRecord(dataRecordId, dataGroupId, refId, targetGroupId) {
        const granularite = groupementEcheance(this.groupBy);
        if (!granularite || dataGroupId === targetGroupId) {
            return super.moveRecord(...arguments);
        }
        const sourceGroup = this.groups.find((g) => g.id === dataGroupId);
        const targetGroup = this.groups.find((g) => g.id === targetGroupId);
        const oldIndex = sourceGroup.list.records.findIndex((r) => r.id === dataRecordId);
        const record = sourceGroup.list.records[oldIndex];
        const refIndex = targetGroup.list.records.findIndex((r) => r.id === refId);
        const sourceList = sourceGroup.list;
        const mustReloadSourceList = sourceList.count > sourceList.offset + sourceList.limit;

        sourceGroup._removeRecords([record.id]);
        targetGroup._addRecord(record, refIndex + 1);
        try {
            await this.model.orm.call(
                this.resModel,
                "bf_kanban_move_deadline",
                [[record.resId], borne(sourceGroup), borne(targetGroup), granularite],
                { context: this.context }
            );
        } catch (e) {
            targetGroup._removeRecords([record.id]);
            sourceGroup._addRecord(record, oldIndex);
            throw e;
        }
        // The path of the core (`record.update(..., {save: true})`) ends in
        // this hook, which refreshes the progress bars of the columns.
        await this.model.hooks.onRecordSaved(record, {});
        const proms = [record.load()];
        if (mustReloadSourceList) {
            const { offset, limit, orderBy, domain } = sourceList;
            proms.push(sourceList._load(offset, limit, orderBy, domain));
        }
        return Promise.all(proms);
    },
});
