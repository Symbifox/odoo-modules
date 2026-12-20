/** @odoo-module **/
/* 18.0.9.0.0: the two gestures every photo screen shares (mosaic, viewer, pipeline, form, list).
 *
 * movePhotos: a photo goes from any status to any other. The server says what the move would
 * set off (a RAW no longer kept, a retouch done again); the person is asked first, and
 * nothing moves on No.
 *
 * downloadPhotos: each photo's best file (retouched, else the original), alone or as .zip files
 * the server cut to a size its worker can send. */
import { Component, reactive, useState } from "@odoo/owl";
import { ConfirmationDialog } from "@web/core/confirmation_dialog/confirmation_dialog";
import { Dialog } from "@web/core/dialog/dialog";
import { _t } from "@web/core/l10n/translation";
import { registry } from "@web/core/registry";
import { user } from "@web/core/user";

const MODEL = "bf.photo.contribution";

/* 18.0.14.0.0: the steps the person uses (photo_steps on the server), shared by the screens.
 * Every step until read: a screen that has not read them yet hides nothing. */
export const photoSteps = reactive({
    use: { kept: true, prepared: true, submitted: true, declined: true },
    off: [],
    held: {},
    counts: {},
    keep_to: "kept",
    send_to: "submitted",
    back_to: "submitted",
    ready: ["prepared"],
});

export async function loadSteps(orm) {
    Object.assign(photoSteps, await orm.call(MODEL, "photo_steps", []));
    return photoSteps;
}

/** A label of a step left out that still holds photos: with a word saying so. */
export function offLabel(label) {
    return _t("%s (not in your steps)", label);
}

// The steps a person may take out, in the order of the work (declined and withdrawn together).
const OPTIONAL_STEPS = ["kept", "prepared", "submitted", "declined"];

export class PhotoStepsDialog extends Component {
    static template = "bf_photos.StepsDialog";
    static components = { Dialog };
    static props = ["close", "orm", "labels", "onSaved"];

    setup() {
        this.state = useState({ use: { ...photoSteps.use }, saving: false });
    }

    get steps() {
        const labels = this.props.labels;
        const names = {
            kept: labels.kept,
            prepared: labels.prepared,
            submitted: labels.submitted,
            declined: _t("%(declined)s and %(withdrawn)s", { declined: labels.declined, withdrawn: labels.withdrawn }),
        };
        const held = photoSteps.counts;
        return OPTIONAL_STEPS.map((key) => ({
            key,
            label: names[key],
            // what a step taken out still holds stays shown: said here, before the Save
            held: key === "declined" ? (held.declined || 0) + (held.withdrawn || 0) : held[key] || 0,
        }));
    }

    async save() {
        this.state.saving = true;
        try {
            // the person's own preferences (SELF_WRITEABLE_FIELDS): nobody sets someone else's
            await this.props.orm.write("res.users", [user.userId], Object.fromEntries(
                OPTIONAL_STEPS.map((key) => [`bf_photo_step_${key}`, this.state.use[key]])));
            await loadSteps(this.props.orm);
        } finally {
            this.state.saving = false;
        }
        await this.props.onSaved();
        this.props.close();
    }
}

function ask(dialog, title, body, confirmLabel) {
    return new Promise((resolve) => {
        dialog.add(ConfirmationDialog, {
            title,
            body,
            confirmLabel,
            confirm: () => resolve(true),
            cancel: () => resolve(false),
        }, { onClose: () => resolve(false) });
    });
}

/** Move `ids` to `target`; true when they moved (or had nothing to do), false on No.
 * The server is told which consequences were said yes to: one that appeared since (the
 * retouch made the photo Ready meanwhile, another tab moved it) is asked again. */
export async function movePhotos({ orm, dialog }, ids, target) {
    if (!ids.length) {
        return false;
    }
    let confirmed = false;
    for (let tries = 0; tries < 3; tries++) {
        const res = await orm.call(MODEL, "move_to", [ids, target, confirmed]);
        if (!res.confirm) {
            return true;
        }
        if (!(await ask(dialog, _t("Move these photos?"), res.confirm.join("\n\n"), _t("Move them")))) {
            return false;
        }
        confirmed = res.confirm;
    }
    return false;
}

/** Before 🪄 or a crop: keeping some of `ids` first may redo a retouch; asked. The server
 * picks which photos it keeps. Returns false on No, else what was said yes to (the list of
 * warnings, to send back as `bf_photos_confirmed`: the server asks again if it differs). */
export async function confirmKeep({ orm, dialog }, ids) {
    const warnings = await orm.call(MODEL, "keep_warnings", [ids]);
    if (warnings.length
        && !(await ask(dialog, _t("Keep these photos?"), warnings.join("\n\n"), _t("Keep them")))) {
        return false;
    }
    return warnings;
}

class DownloadPartsDialog extends Component {
    static template = "bf_photos.DownloadParts";
    static components = { Dialog };
    static props = ["close", "title", "intro", "parts"];
}

export function formatBytes(n) {
    if (n >= 1024 ** 3) {
        return `${(n / 1024 ** 3).toFixed(1)} GB`;
    }
    if (n >= 1024 ** 2) {
        return `${Math.round(n / 1024 ** 2)} MB`;
    }
    return `${Math.max(1, Math.round(n / 1024))} KB`;
}

function fetchFile(url) {
    // an <a download> asks the browser to keep the page and save the answer
    const a = document.createElement("a");
    a.href = url;
    a.download = "";
    a.rel = "noopener";
    document.body.appendChild(a);
    a.click();
    a.remove();
}

/** Download the files of `ids`: one photo alone, several as one or more .zip files. */
export async function downloadPhotos({ orm, dialog, notification }, ids) {
    if (!ids.length) {
        return;
    }
    const plan = await orm.call(MODEL, "download_plan", [ids]);
    if (plan.missing.length) {
        notification.add(
            _t("%(count)s photo(s) not found in Nextcloud, left out: %(names)s", {
                count: plan.missing.length,
                names: plan.missing.slice(0, 5).join(", ") + (plan.missing.length > 5 ? "…" : ""),
            }),
            { type: "warning", sticky: plan.missing.length === ids.length }
        );
    }
    const n = plan.batches.length;
    if (!n) {
        return;
    }
    const url = (batch, i) => {
        const params = new URLSearchParams({ ids: batch.join(",") });
        if (n > 1) {
            params.set("part", i + 1);
            params.set("of", n);
        }
        return `/bf_photos/download?${params}`;
    };
    if (n === 1) {
        fetchFile(url(plan.batches[0], 0));
        notification.add(_t("Download started."), { type: "info" });
        return;
    }
    // Each part holds a server worker while it goes: they are fetched one at a time, by hand,
    // rather than all at once (a burst of parts would hold every worker of the server).
    dialog.add(DownloadPartsDialog, {
        title: _t("Download in %s parts", n),
        intro: _t("These %(count)s photos weigh %(size)s. Download the parts one after the other: start "
            + "the next one when the previous one is done.",
        { count: plan.batches.flat().length, size: formatBytes(plan.bytes) }),
        parts: plan.batches.map((batch, i) => ({
            url: url(batch, i),
            label: _t("Part %(part)s of %(parts)s · %(count)s photo(s) · %(size)s",
                { part: i + 1, parts: n, count: batch.length, size: formatBytes(plan.sizes[i]) }),
        })),
    });
}

// The form's Download button and the list's Download action end here.
registry.category("actions").add("bf_photos.download", async (env, action) => {
    await downloadPhotos(env.services, action.params?.ids || []);
});
