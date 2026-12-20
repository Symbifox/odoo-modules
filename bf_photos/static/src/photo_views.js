/** @odoo-module **/
/* 18.0.9.0.0: the photo kanbans (Pipeline, the candidates' cards) and the form's status bar.
 *
 * - A card opens the photo viewer (every tool there), on the photos of its column, rather than
 *   the form; the form stays one click away (Details, in the viewer).
 * - A card dropped in another column moves the photo by move_to: any status to any other, the
 *   moves with a consequence confirmed first. On No, the card stays where it was.
 * - A click on the form's status bar does the same.
 *
 * 18.0.14.0.0: the Pipeline's columns are the person's steps (the server's group_expand); a step
 * left out that still holds photos keeps its column, its title saying so. */
import { onWillStart } from "@odoo/owl";
import { useService } from "@web/core/utils/hooks";
import { registry } from "@web/core/registry";
import { kanbanView } from "@web/views/kanban/kanban_view";
import { KanbanController } from "@web/views/kanban/kanban_controller";
import { KanbanHeader } from "@web/views/kanban/kanban_header";
import { KanbanRenderer } from "@web/views/kanban/kanban_renderer";
import { StatusBarField, statusBarField } from "@web/views/fields/statusbar/statusbar_field";
import { listView } from "@web/views/list/list_view";
import { ListController } from "@web/views/list/list_controller";
import { loadSteps, movePhotos, offLabel, photoSteps } from "./photo_actions";
import { openPhotoView, PhotoViewSwitcher } from "./view_switcher";

export class PhotoKanbanController extends KanbanController {
    static template = "bf_photos.KanbanView";
    static components = { ...KanbanController.components, PhotoViewSwitcher };

    setup() {
        super.setup();
        this.photoOrm = useService("orm");
        onWillStart(() => loadSteps(this.photoOrm));
    }

    get switcherCurrent() {
        // 18.0.11.0.0: the Pipeline is the kanban grouped by status
        return this.props.archInfo.defaultGroupBy?.[0] === "state" || this.model.root.groupBy?.[0] === "state"
            ? "pipeline" : "";
    }

    switchView(view) {
        return openPhotoView({ action: this.actionService, orm: this.photoOrm }, view, this.props.domain);
    }

    async openRecord(record, options = {}) {
        if (options.newWindow) {
            return super.openRecord(record, options); // Ctrl-click: the form, in a new tab
        }
        const root = this.model.root;
        const list = root.isGrouped
            ? root.groups.find((g) => g.list.records.includes(record))?.list
            : root;
        const ids = (list || root).records.map((r) => r.resId);
        await this.actionService.doAction({
            type: "ir.actions.client",
            tag: "bf_photos.candidates_mosaic",
            name: record.data.filename || "",
            params: { ids, open: record.resId },
        });
    }
}

export class PhotoKanbanHeader extends KanbanHeader {
    get groupName() {
        const name = super.groupName;
        const { groupByField, value } = this.group;
        return groupByField.name === "state" && photoSteps.off.includes(value) ? offLabel(name) : name;
    }
}

export class PhotoKanbanRenderer extends KanbanRenderer {
    static components = { ...KanbanRenderer.components, KanbanHeader: PhotoKanbanHeader };

    setup() {
        super.setup();
        this.orm = useService("orm");
        this.dialogService = useService("dialog");
    }

    async sortRecordDrop(dataRecordId, dataGroupId, params) {
        const list = this.props.list;
        const target = list.isGrouped && list.groups.find((g) => g.id === params.parent?.dataset.id);
        const source = list.isGrouped && list.groups.find((g) => g.id === dataGroupId);
        if (!target || !source || target === source || list.groupByField?.name !== "state") {
            return super.sortRecordDrop(...arguments);
        }
        const record = source.list.records.find((r) => r.id === dataRecordId);
        if (!record) {
            return; // a new rendering is on its way (see the parent)
        }
        params.parent?.classList.remove("o_kanban_hover");
        // the drop does not touch the DOM: returning without moving leaves the card in place
        const moved = await movePhotos({ orm: this.orm, dialog: this.dialogService }, [record.resId], target.value);
        if (moved) {
            await list.model.load();
        }
    }
}

export const photoKanbanView = {
    ...kanbanView,
    Controller: PhotoKanbanController,
    Renderer: PhotoKanbanRenderer,
};

registry.category("views").add("bf_photos_kanban", photoKanbanView);

// 18.0.11.0.0: the List, with the same view switcher as the mosaic and the Pipeline
export class PhotoListController extends ListController {
    static template = "bf_photos.ListView";
    static components = { ...ListController.components, PhotoViewSwitcher };

    setup() {
        super.setup();
        this.photoOrm = useService("orm");
    }

    switchView(view) {
        return openPhotoView({ action: this.actionService, orm: this.photoOrm }, view, this.props.domain);
    }
}

registry.category("views").add("bf_photos_list", { ...listView, Controller: PhotoListController });

export class PhotoStatusBarField extends StatusBarField {
    setup() {
        super.setup();
        this.orm = useService("orm");
        this.dialogService = useService("dialog");
    }

    async selectItem(item) {
        const { record } = this.props;
        if (record.isNew) {
            return super.selectItem(item);
        }
        if (!(await record.save())) {
            return; // the form has an error to fix first
        }
        if (await movePhotos({ orm: this.orm, dialog: this.dialogService }, [record.resId], item.value)) {
            await record.load();
        }
    }
}

registry.category("fields").add("bf_photo_statusbar", {
    ...statusBarField,
    component: PhotoStatusBarField,
});
