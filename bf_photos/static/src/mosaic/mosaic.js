/** @odoo-module **/
/* Photos › To consider: a mosaic like Nextcloud Memories. Rows of equal height,
 * each photo as wide as its shape asks, by day of capture, then capture instant (newest first), a size
 * slider, a date scroller on the right, Keep / Set aside on hover or for a selection,
 * and a viewer with Nextcloud's large preview.
 *
 * 18.0.8.0.0: culling as in Photo Mechanic and Lightroom. Keyboard (P keep, X set aside,
 * 0-5 stars, 6-9 colour, ← →, B before/after, R crop, C compare), bursts stacked, a
 * before/after slider, a compare view of 2 to 4 photos, a crop drawn on the original
 * (rendered by the retouch, never in the browser), the quota of each day, the 🪄 queue,
 * and a map of the photos that carry a position.
 *
 * 18.0.9.0.0: the one photo viewer. Opened from every screen (form, Pipeline, cards) on the
 * photos it came from (`params.ids`, `params.open`); Move to… any status (moves with a
 * consequence confirmed first); 🪄 and crop on any photo not yet sent (it is kept first);
 * Download (D) and Select all (Ctrl+A).
 *
 * 18.0.11.0.0: every photo, whatever its status. A tab per status (with its count), a choice of
 * order (by date; Published first; the pipeline's order; by stars; by storage), a search, and the
 * same view switcher as the Pipeline and the List. The photos are read page by page as one
 * scrolls; the date rail is drawn from the counts of every day, loaded or not, and a jump to a
 * day not read yet reads up to it.
 *
 * 18.0.17.0.0: a jump far from what is read (years back in a large library) no longer reads every page
 * on the way: the photos read become a window that starts at the day asked, and the newer ones are
 * read as one scrolls up (Select all, the map and the viewer still reach every photo).
 *
 * 18.0.14.0.0: the person's steps (Steps…). A step left out has no tab, no place in Move to…,
 * and Keep, Mark as published and Back go past it; while it still holds photos, its tab stays,
 * with a word. */
import { Component, onMounted, onPatched, onWillStart, onWillUnmount, useRef, useState } from "@odoo/owl";
import { loadCSS, loadJS } from "@web/core/assets";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { user } from "@web/core/user";
import { _t } from "@web/core/l10n/translation";
import { formatDate } from "@web/core/l10n/dates";
import { escape } from "@web/core/utils/strings";
import { confirmKeep, downloadPhotos, loadSteps, movePhotos, offLabel, photoSteps, PhotoStepsDialog } from "../photo_actions";
import * as adjust from "../photo_adjust";
import { openPhotoView, photoShortcuts, PhotoViewSwitcher } from "../view_switcher";

const { DateTime } = luxon;
const KEY = "bfPhotosRowHeight";
const STACK_KEY = "bfPhotosStacks";
const SORT_KEY = "bfPhotosSort";
const GAP = 4;
const FIELDS = ["filename", "taken_on", "taken_at", "location", "state", "thumb_ratio", "write_date",
    "source_path", "nc_path", "enhance_requested", "enhance_error", "enhance_setting", "rating", "color",
    "latitude", "longitude", "located", "crop_x", "crop_y", "crop_w", "crop_h", "crop_ratio", "public_url",
    "describe_requested", "describe_error", "storage_id", ...Object.keys(adjust.RANGES).map((n) => `edit_${n}`)];
// Each tab and the states it shows.
const TABS = {
    to_consider: ["to_consider"],
    kept: ["kept"],
    prepared: ["prepared"],
    submitted: ["submitted"],
    published: ["published"],
    dismissed: ["dismissed"],
    declined: ["declined"],
    withdrawn: ["withdrawn"],
    all: ["to_consider", "kept", "prepared", "submitted", "published", "dismissed", "declined", "withdrawn"],
};
const TAB_ORDER = ["to_consider", "kept", "prepared", "submitted", "published", "dismissed", "declined", "withdrawn", "all"];
// shown only when they hold photos (or are the tab in view)
const RARE_TABS = ["declined", "withdrawn"];
// The orders of the mosaic; the first two group by status, so they need a tab of several.
const SORTS = ["date", "published", "pipeline", "rating", "source"];
const STATE_SORTS = ["published", "pipeline"];
// The field each order groups by: a change of it moves the photo to another group.
const SORT_FIELD = { published: "state", pipeline: "state", rating: "rating", source: "storage_id" };
// Photos read at a time; the next page as the end of the scroll comes near.
const PAGE = 300;
const LOAD_AHEAD_PX = 1500;
// 18.0.17.0.0: a day this many photos or fewer past what is read is read up to; farther, the
// photos read start again at it (a window), and the newer ones come back as one scrolls up.
const NEAR = 2 * PAGE;
const SEARCH_DELAY = 350;
// Photos picked by another screen (params.ids): whatever their state, they stay in view.
TABS.picked = TABS.all;
// 🪄 and crop: a photo not sent yet (it is kept first); one that went to a platform, never.
const RETOUCHABLE = ["to_consider", "dismissed", "kept", "prepared"];
const RETOUCHED = ["prepared", "submitted", "published", "declined", "withdrawn"];
const POLL_MS = 15000;
// Photos taken this close together are one burst (seconds).
const BURST_SECONDS = 3;
// Keys 6 to 9, as in Lightroom.
const COLOR_KEYS = { 6: "red", 7: "yellow", 8: "green", 9: "blue" };
const CROP_RATIOS = { free: 0, "3:2": 3 / 2, "4:5": 4 / 5, "1:1": 1, "16:9": 16 / 9 };
const CROP_MIN = 0.05;
// the live preview of "Adjust" is drawn at most this wide or high: the file is rendered from
// the original by the retouch, the preview only has to show what it will be
const ADJUST_MAX = 1600;
// The quota of a day: the stock agencies' advice is to keep 10 to 20 % of a shoot.
const QUOTA = [0.1, 0.2];
// OpenStreetMap's tiles, fetched by the viewer's browser (light use, with the credit).
const TILES = "https://tile.openstreetmap.org/{z}/{x}/{y}.png";
const TILES_CREDIT = '<a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">© OpenStreetMap</a>';
const LEAFLET = "/bf_photos/static/lib/leaflet/leaflet";
const CLUSTER_PX = 64;

export function justify(items, width, target) {
    /* Rows of equal height filling `width`; the last row keeps `target`. */
    const rows = [];
    let row = [];
    let sum = 0;
    for (const item of items) {
        const r = Math.min(Math.max(item.ratio || 1.5, 0.2), 6);
        row.push({ ...item, r });
        sum += r;
        const h = (width - GAP * (row.length - 1)) / sum;
        if (h <= target) {
            rows.push(row.map((x) => ({ ...x, w: Math.floor(x.r * h * 100) / 100, h: Math.round(h) })));
            row = [];
            sum = 0;
        }
    }
    if (row.length) {
        const h = Math.min(target, (width - GAP * (row.length - 1)) / sum);
        rows.push(row.map((x) => ({ ...x, w: Math.floor(x.r * h * 100) / 100, h: Math.round(h) })));
    }
    return rows;
}

export function bursts(recs, seconds = BURST_SECONDS) {
    /* Consecutive photos (in display order) taken within `seconds` of the previous one, as groups.
     * A photo without a capture instant is a group of its own. */
    const groups = [];
    let last = null;
    for (const rec of recs) {
        const t = rec.taken_at ? DateTime.fromSQL(rec.taken_at, { zone: "utc" }).toMillis() : null;
        if (t !== null && last !== null && groups.length && Math.abs(last - t) <= seconds * 1000) {
            groups[groups.length - 1].push(rec);
        } else {
            groups.push([rec]);
        }
        last = t;
    }
    return groups;
}

export function clamp01(v) {
    return Math.min(Math.max(v, 0), 1);
}

export function isFullBox(b) {
    return b.x < 0.002 && b.y < 0.002 && b.w > 0.996 && b.h > 0.996;
}

export function fitBox(box, ratio, aspect) {
    /* `box` (fractions) reshaped to `ratio` (width/height of the photo's pixels; 0 = free),
     * around its centre, inside the photo. `aspect` is the photo's width over its height. */
    if (!ratio) {
        return box;
    }
    const cx = box.x + box.w / 2;
    const cy = box.y + box.h / 2;
    let w = box.w;
    let h = (w * aspect) / ratio;
    if (h > 1) {
        h = 1;
        w = (h * ratio) / aspect;
    }
    if (w > 1) {
        w = 1;
        h = (w * aspect) / ratio;
    }
    return { x: clamp01(Math.min(cx - w / 2, 1 - w)), y: clamp01(Math.min(cy - h / 2, 1 - h)), w, h };
}

export class PhotoMosaic extends Component {
    static template = "bf_photos.PhotoMosaic";
    static props = ["*"];
    static components = { PhotoViewSwitcher };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");
        this.dialog = useService("dialog");
        const params = this.props.action?.params || {};
        this.picked = Array.isArray(params.ids) && params.ids.length ? params.ids : null;
        this.openFirst = this.picked ? params.open : null;
        // 18.0.11.0.0: what another view showed (its search), or the photos of one storage
        this.extraDomain = Array.isArray(params.domain) && params.domain.length ? params.domain : null;
        this.fromStorage = params.storage_id || null;
        this.loadToken = 0;
        this.cursor = { seg: 0, offset: 0 };
        this.cursorShift = 0;
        this.loadingNewer = null;
        this.anchor = null;
        this.stateOptions = [];
        this.steps = useState(photoSteps);
        this.scroller = useRef("scroller");
        this.rail = useRef("rail");
        this.mapRef = useRef("map");
        this.cropImg = useRef("cropImg");
        const sort = localStorage.getItem(SORT_KEY);
        this.state = useState({
            filter: this.picked ? "picked" : (TABS[params.filter] ? params.filter : null),
            mode: "grid",
            sort: SORTS.includes(sort) ? sort : "date",
            search: { text: "", stars: 0, color: "", located: "", storage: "" },
            counts: {},
            index: { segments: [], total: 0 },
            more: false,
            newer: false,
            storages: [],
            extraLabel: this.picked ? _t("The photos you opened") : this.fromStorage ? (params.storage_name || _t("One storage"))
                : this.extraDomain ? _t("The photos of the previous view") : "",
            records: [],
            selected: new Set(),
            width: 0,
            height: parseInt(localStorage.getItem(KEY), 10) || (window.innerWidth < 600 ? 150 : 200),
            stacks: localStorage.getItem(STACK_KEY) !== "0",
            openStacks: new Set(),
            viewer: -1,
            before: false,
            split: 50,
            crop: null,
            compare: null,
            help: false,
            stats: {},
            queue: { service: false, waiting: 0, failed: 0, stalled_minutes: 0 },
            ticks: [],
            bubble: null,
            now: 0,
            loading: true,
        });
        onWillStart(async () => {
            const [fieldsInfo, storages, pages] = await Promise.all([
                this.orm.call("bf.photo.contribution", "fields_get", [["state"]], { attributes: ["selection"] }),
                this.orm.searchRead("bf.photo.storage", [], ["name"], { context: { active_test: false } }),
                user.hasGroup("bf_photos.group_photo_pages"),
                this.loadCounts(),
                loadSteps(this.orm),
            ]);
            // 18.0.12.0.0: "Put on a page" for the photo pages group only
            this.canPages = pages;
            this.stateOptions = fieldsInfo.state.selection;
            this.state.storages = storages;
            if (!this.state.filter) {
                // the photos waiting for a choice first; when there are none, every photo
                this.state.filter = this.state.counts.to_consider ? "to_consider" : "all";
            }
            await this.load();
            if (params.mode === "map") {
                await this.setMode("map");
            }
            if (this.openFirst && this.state.records.some((r) => r.id === this.openFirst)) {
                this.revealInStack(this.openFirst);
                this.openViewer(this.openFirst);
            }
        });
        onMounted(() => {
            this.observer = new ResizeObserver((entries) => {
                const w = Math.round(entries[0].contentRect.width);
                if (w !== this.state.width) {
                    this.state.width = w;
                }
            });
            if (this.scroller.el) {
                this.observer.observe(this.scroller.el);
            }
            this.onKey = (ev) => this.keydown(ev);
            document.addEventListener("keydown", this.onKey);
            // a retouch asked with 🪄 is done outside Odoo: look again until it is
            this.poll = setInterval(() => {
                const pending = this.state.queue.service
                    && this.state.records.some((r) => r.enhance_requested || r.describe_requested);
                const busy = this.state.selected.size || this.state.loading || this.state.viewer >= 0
                    || this.state.crop || this.state.compare;
                if (pending && !busy) {
                    this.load(true);
                } else {
                    this.loadQueue();
                }
            }, POLL_MS);
        });
        onPatched(() => {
            this.measure();
            this.keepAnchor();
            if (this.scroller.el && this.observed !== this.scroller.el) {
                this.observer.observe(this.scroller.el);
                this.observed = this.scroller.el;
            }
        });
        onWillUnmount(() => {
            this.gone = true; // stops a map draw still waiting for its container
            this.observer?.disconnect();
            document.removeEventListener("keydown", this.onKey);
            clearInterval(this.poll);
            this.dropMap();
        });
    }

    // --- what is shown: tab, search, order, pages ------------------------------------
    baseDomain() {
        /* The search and what another screen asked for, without the tab: the tabs count within it. */
        const d = [...(this.extraDomain || [])];
        if (this.picked) {
            d.push(["id", "in", this.picked]);
        }
        if (this.fromStorage) {
            d.push(["storage_id", "=", this.fromStorage]);
        }
        const s = this.state.search;
        const q = s.text.trim();
        if (q) {
            d.push("|", "|", "|", "|", ["filename", "ilike", q], ["location", "ilike", q], ["keywords", "ilike", q],
                ["batch", "ilike", q], ["alt_text", "ilike", q]);
        }
        if (s.stars) {
            d.push(["rating", ">=", s.stars]);
        }
        if (s.color) {
            d.push(["color", "=", s.color]);
        }
        if (s.located) {
            d.push(["located", "=", s.located === "yes"]);
        }
        if (s.storage) {
            d.push(["storage_id", "=", s.storage === "none" ? false : parseInt(s.storage, 10)]);
        }
        return d;
    }

    domain() {
        return [["state", "in", TABS[this.state.filter] || TABS.all], ...this.baseDomain()];
    }

    get effectiveSort() {
        // grouping by status in a tab of one status would be one group: by date instead
        const several = (TABS[this.state.filter] || TABS.all).length > 1;
        return STATE_SORTS.includes(this.state.sort) && !several ? "date" : this.state.sort;
    }

    get sortOptions() {
        const several = (TABS[this.state.filter] || TABS.all).length > 1;
        return [
            ["date", _t("By date, every status")],
            ...(several ? [["published", _t("Published first")], ["pipeline", _t("In the pipeline's order")]] : []),
            ["rating", _t("Most stars first")],
            ["source", _t("By storage")],
        ];
    }

    async loadCounts() {
        // the answer of the last ask only: an older search's counts never overwrite a newer one's
        const token = (this.countToken = (this.countToken || 0) + 1);
        const counts = await this.orm.call("bf.photo.contribution", "tab_counts", [this.baseDomain()]);
        if (token === this.countToken) {
            this.state.counts = counts;
        }
    }

    get tabs() {
        const labels = Object.fromEntries(this.stateOptions.map((o) => [o[0], o[1]]));
        const counts = this.state.counts;
        const off = this.steps.off;
        const total = Object.values(counts).reduce((a, b) => a + b, 0);
        // a step left out shows only while it holds photos (or is the tab in view), with a word
        const shown = (t) => counts[t] || this.state.filter === t || (!RARE_TABS.includes(t) && !off.includes(t));
        return TAB_ORDER.filter(shown).map((t) => ({
            key: t,
            label: t === "all" ? _t("Everything") : off.includes(t) ? offLabel(labels[t] || t) : labels[t] || t,
            count: t === "all" ? total : counts[t] || 0,
        }));
    }

    get moveOptions() {
        // Move to… offers the person's steps only
        return this.stateOptions.filter((o) => !this.steps.off.includes(o[0]));
    }

    stepLabel(state) {
        return (this.stateOptions.find((o) => o[0] === state) || [])[1] || state;
    }

    get keepTitle() {
        return _t("Keep (P): to %s", this.stepLabel(this.steps.keep_to));
    }

    get backLabel() {
        return this.steps.back_to === "submitted" ? _t("Back to Sent") : _t("Back to %s", this.stepLabel(this.steps.back_to));
    }

    openSteps() {
        this.dialog.add(PhotoStepsDialog, {
            orm: this.orm,
            labels: Object.fromEntries(this.stateOptions),
            onSaved: async () => {
                // the List's filters and the form's status bar are read again from the server
                this.env.bus.trigger("CLEAR-CACHES");
                await this.loadCounts();
            },
        });
    }

    async readRange(from, size, token, index = this.state.index) {
        /* `size` photos in display order from `from` ({seg, offset}): segment after segment (an
        order's groups). {out, cursor}: the photos and where the next ones start; null when a
        newer load began meanwhile (another tab, another search, a jump). */
        const segments = index.segments;
        const out = [];
        let cursor = { ...from };
        while (out.length < size && cursor.seg < segments.length) {
            const seg = segments[cursor.seg];
            const want = size - out.length;
            const recs = await this.orm.searchRead("bf.photo.contribution", [...this.domain(), ...seg.domain], FIELDS,
                { order: index.order, limit: want, offset: cursor.offset });
            if (token !== this.loadToken) {
                return null;
            }
            for (const rec of recs) {
                rec._seg = seg.key;
                out.push(rec);
            }
            cursor = recs.length < want ? { seg: cursor.seg + 1, offset: 0 }
                : { seg: cursor.seg, offset: cursor.offset + recs.length };
        }
        return { out, cursor };
    }

    async fetchPage(size, token) {
        /* The next `size` photos in display order, after the last one read. */
        // a cursor of its own, given back only by a fetch still current: two fetches never
        // advance the same one (photos skipped)
        const shift0 = this.cursorShift; // photos that left the segment being read meanwhile (settle)
        const read = await this.readRange(this.cursor, size, token);
        if (!read) {
            return null;
        }
        const out = read.out;
        let cursor = read.cursor;
        const segments = this.state.index.segments;
        const shift = this.cursorShift - shift0;
        if (shift && cursor.seg === this.cursor.seg) {
            cursor = { seg: cursor.seg, offset: Math.max(cursor.offset - shift, 0) };
        }
        this.cursor = cursor;
        this.state.more = cursor.seg < segments.length;
        return out;
    }

    async loadMore() {
        /* The next page. Never alongside a (re)load nor another page: waits for them. */
        // a load may begin while waiting for another, or for a page: wait until none is running
        while (this.loadPromise || this.loadingMore) {
            if (this.loadPromise) {
                await this.loadPromise;
                continue;
            }
            // the page being read: done when it is of the current load; else (read for an older
            // one, thrown away) a page of this one is read after it
            const current = this.loadingMoreToken === this.loadToken;
            await this.loadingMore;
            if (current) {
                return;
            }
        }
        if (!this.state.more) {
            return;
        }
        const token = this.loadToken;
        this.loadingMoreToken = token;
        const mine = (this.loadingMore = (async () => {
            const recs = await this.fetchPage(PAGE, token);
            if (recs && token === this.loadToken) {
                const have = new Set(this.state.records.map((r) => r.id));
                this.state.records = [...this.state.records, ...recs.filter((r) => !have.has(r.id))];
                this.refreshStats();
                if (this.state.mode === "map") {
                    this.drawMap();
                }
            }
        })());
        try {
            await mine;
        } finally {
            if (this.loadingMore === mine) {
                this.loadingMore = null;
            }
        }
    }

    async readOn(done) {
        /* Pages until done() or the end; a reload meanwhile (another tab, a search) is waited
        for, then read on. Stops if a page brings nothing while more is announced. */
        for (;;) {
            if (this.loadPromise) {
                await this.loadPromise;
            }
            if (done() || !this.state.more) {
                return;
            }
            const token = this.loadToken;
            const before = this.state.records.length;
            await this.loadMore();
            if (token === this.loadToken && this.state.records.length === before && this.state.more) {
                return;
            }
        }
    }

    async loadAll() {
        /* Every photo of the tab: the newer ones above a window too (Select all, the map). */
        while (this.state.newer) {
            if (!(await this.loadNewer())) {
                break;
            }
        }
        return this.readOn(() => false);
    }

    hasSection(key) {
        return this.state.records.some((r) => `${r._seg}|${r.taken_on || ""}` === key);
    }

    async loadUntil(key) {
        /* Read pages until the section `key` (segment|day) is there. */
        const has = () => this.hasSection(key);
        await this.readOn(has);
        return has();
    }

    // --- window (18.0.17.0.0) ----------------------------------------------------
    // What is read is a run of photos in display order: from the top, or, after a far jump, from
    // the start of a day (`headKey`). Positions come from the index: the counts of every day.

    startOf(key, index = this.state.index) {
        /* Where the section `key` (segment|day) starts: {seg, offset, at} (`at` over every
        segment), or null when the index has no such section. */
        let at = 0;
        const segments = index.segments || [];
        for (let s = 0; s < segments.length; s++) {
            let offset = 0;
            for (const [day, count] of segments[s].days) {
                if (`${segments[s].key}|${day || ""}` === key) {
                    return { seg: s, offset, at };
                }
                offset += count;
                at += count;
            }
        }
        return null;
    }

    positionOf(cursor, index = this.state.index) {
        /* {seg, offset} as a position over every segment. */
        const segments = index.segments || [];
        let at = 0;
        for (let s = 0; s < Math.min(cursor.seg, segments.length); s++) {
            at += segments[s].count;
        }
        return at + (cursor.seg < segments.length ? cursor.offset : 0);
    }

    sectionsBefore(key, size, index) {
        /* The section to read from so that about `size` photos come before the section `key`
        (whole days, never fewer than one): its key, or null when `key` is not in the index. */
        const keys = [];
        for (const seg of index.segments || []) {
            for (const [day, count] of seg.days) {
                keys.push([`${seg.key}|${day || ""}`, count]);
            }
        }
        const at = keys.findIndex(([k]) => k === key);
        if (at < 0) {
            return null;
        }
        let i = at;
        let n = 0;
        while (i > 0 && (n < size || i === at)) {
            i -= 1;
            n += keys[i][1];
        }
        return keys[i][0];
    }

    get headKey() {
        const first = this.state.records[0];
        return first ? `${first._seg}|${first.taken_on || ""}` : null;
    }

    async settled() {
        /* No load, page or window move under way (they are waited for, one after the other). */
        while (this.loadPromise || this.loadingMore || this.loadingNewer) {
            await (this.loadPromise || this.loadingMore || this.loadingNewer);
        }
    }

    async openAt(key) {
        /* The photos read start again at the section `key`: a window from the start of that day.
        The ones after it come as one scrolls down, the newer ones as one scrolls up. */
        await this.settled();
        const pos = this.startOf(key);
        if (!pos) {
            return false;
        }
        const token = ++this.loadToken;
        const read = await this.readRange({ seg: pos.seg, offset: pos.offset }, PAGE, token);
        if (!read || token !== this.loadToken) {
            return false;
        }
        const viewedId = this.viewed?.id;
        this.cursor = read.cursor;
        this.state.more = read.cursor.seg < this.state.index.segments.length;
        this.state.records = read.out;
        this.state.newer = pos.at > 0 && read.out.length > 0;
        this.state.viewer = viewedId ? read.out.findIndex((r) => r.id === viewedId) : -1;
        const there = new Set(read.out.map((r) => r.id));
        this.state.selected = new Set([...this.state.selected].filter((id) => there.has(id)));
        this.refreshStats();
        return true;
    }

    loadNewer() {
        /* The photos just above the window (whole days, about a page), put back on top; the
        scroll stays on what was in view. True when photos came. */
        if (!this.state.newer || !this.state.records.length) {
            return Promise.resolve(false);
        }
        if (this.loadingNewer) {
            return this.loadingNewer;
        }
        const token = this.loadToken;
        const mine = (this.loadingNewer = (async () => {
            if (this.loadPromise) {
                await this.loadPromise;
            }
            if (token !== this.loadToken || !this.state.newer) {
                return false;
            }
            // the index read again: photos may have come or gone above the window since
            const index = await this.orm.call("bf.photo.contribution", "mosaic_index", [this.domain(), this.effectiveSort]);
            if (token !== this.loadToken) {
                return false;
            }
            const head = this.headKey;
            const end = this.startOf(head, index);
            const fromKey = end && this.sectionsBefore(head, PAGE, index);
            if (!end || !fromKey) {
                // the day on top is gone from the tab: read again, once this read is over (a
                // load waits for it in the map)
                return "reload";
            }
            const from = this.startOf(fromKey, index);
            // the day on top is read again whole (its photos above the first one shown, if any;
            // the ones already there are skipped)
            const headCount = (index.segments[end.seg].days.find(([d]) => `${index.segments[end.seg].key}|${d || ""}` === head) || [0, 0])[1];
            const read = await this.readRange({ seg: from.seg, offset: from.offset }, end.at - from.at + headCount, token, index);
            if (!read || token !== this.loadToken) {
                return false;
            }
            const have = new Set(this.state.records.map((r) => r.id));
            const add = read.out.filter((r) => !have.has(r.id));
            this.holdAnchor();
            this.state.records = [...add, ...this.state.records];
            if (this.state.viewer >= 0) {
                this.state.viewer += add.length;
            }
            this.state.newer = from.at > 0;
            this.refreshStats();
            if (this.state.mode === "map") {
                this.drawMap();
            }
            return add.length > 0 || !this.state.newer;
        })());
        return mine.finally(() => {
            if (this.loadingNewer === mine) {
                this.loadingNewer = null;
            }
        }).then((r) => (r === "reload" ? this.load(true).then(() => true) : r));
    }

    holdAnchor() {
        /* Before photos are put above: what is at the top of the view, and where. */
        const box = this.scroller.el;
        if (!box) {
            return;
        }
        for (const sec of box.querySelectorAll("section[data-key]")) {
            if (sec.offsetTop + sec.offsetHeight > box.scrollTop) {
                this.anchor = { key: sec.dataset.key, from: sec.offsetTop + sec.offsetHeight - box.scrollTop, bottom: true };
                return;
            }
        }
    }

    keepAnchor() {
        /* After the render: the section that was in view stays where it was on the screen (its
        bottom edge, which photos put above it in its own day do not move). */
        const anchor = this.anchor;
        this.anchor = null;
        const box = this.scroller.el;
        if (!anchor || !box) {
            return;
        }
        const sec = box.querySelector(`section[data-key="${CSS.escape(anchor.key)}"]`);
        if (sec) {
            box.scrollTop = sec.offsetTop + sec.offsetHeight - anchor.from;
        }
    }

    async reach(key) {
        /* Bring the section `key` among the photos read: read on to it when it is near the end
        of what is read, back up to it when near the top, else start the window at it. */
        if (this.hasSection(key)) {
            return true;
        }
        const target = this.startOf(key);
        if (!target) {
            return false;
        }
        const head = this.state.records.length ? this.startOf(this.headKey) : null;
        const end = this.positionOf(this.cursor);
        if (target.at >= end && target.at - end <= NEAR) {
            return this.loadUntil(key);
        }
        if (head && target.at < head.at && head.at - target.at <= NEAR) {
            while (!this.hasSection(key) && this.state.newer) {
                if (!(await this.loadNewer())) {
                    break;
                }
            }
            return this.hasSection(key);
        }
        return this.openAt(key);
    }

    async load(quiet = false) {
        /* (Re)load the index and the first page; a page asked meanwhile waits for it. */
        const mine = (this.loadPromise = this.reload(quiet));
        try {
            await mine;
        } finally {
            if (this.loadPromise === mine) {
                this.loadPromise = null;
            }
        }
        if (this.loadPromise === null && this.state.mode === "map") {
            // the map shows every photo: read on once the load is done (never inside it: the
            // pages wait for the load)
            await this.loadAll();
            this.drawMap();
        }
    }

    async reload(quiet) {
        this.state.loading = !quiet;
        const token = ++this.loadToken;
        // a quiet reload (the 🪄 queue, a regrouping) reads back as much as was shown, from the
        // same place: the top, or the day a window starts at (18.0.17.0.0)
        const keep = quiet ? Math.max(this.state.records.length, PAGE) : PAGE;
        const headKey = quiet && this.state.newer ? this.headKey : null;
        const [index] = await Promise.all([
            this.orm.call("bf.photo.contribution", "mosaic_index", [this.domain(), this.effectiveSort]),
            this.loadCounts(),
        ]);
        if (token !== this.loadToken) {
            return;
        }
        this.state.index = index;
        const start = headKey && this.startOf(headKey);
        this.cursor = start ? { seg: start.seg, offset: start.offset } : { seg: 0, offset: 0 };
        const records = await this.fetchPage(keep, token);
        if (!records) {
            return;
        }
        this.state.newer = Boolean(start && start.at > 0 && records.length);
        this.computeTicks();
        const viewedId = this.viewed?.id;
        const before = viewedId ? this.orderWith(viewedId) : [];
        this.state.records = records;
        if (viewedId) {
            // the photo in view left the tab (kept by 🪄, moved): the next one, as after P or X
            const there = new Set(records.map((r) => r.id));
            const at = before.indexOf(viewedId);
            const nextId = there.has(viewedId) ? viewedId
                : before.slice(at + 1).find((id) => there.has(id)) ?? before.slice(0, at).reverse().find((id) => there.has(id));
            this.state.viewer = nextId === undefined ? -1 : records.findIndex((r) => r.id === nextId);
        }
        this.state.selected = new Set();
        this.state.loading = false;
        const days = [...new Set(records.map((r) => r.taken_on).filter(Boolean))];
        const [stats] = await Promise.all([this.orm.call("bf.photo.contribution", "day_stats", [days]), this.loadQueue()]);
        this.state.stats = stats;
    }

    setSort(ev) {
        this.state.sort = ev.target.value;
        localStorage.setItem(SORT_KEY, this.state.sort);
        return this.reset();
    }

    async reset() {
        this.state.viewer = -1;
        this.state.openStacks = new Set();
        await this.load();
        if (this.scroller.el) {
            this.scroller.el.scrollTop = 0;
        }
    }

    onSearchInput(ev) {
        this.state.search.text = ev.target.value;
        clearTimeout(this.searchTimer);
        this.searchTimer = setTimeout(() => this.reset(), SEARCH_DELAY);
    }

    setSearch(key, value) {
        this.state.search[key] = value;
        return this.reset();
    }

    onStars(ev) {
        // in a template, parseInt is not reachable (Owl's scope): done here
        return this.setSearch("stars", parseInt(ev.target.value, 10) || 0);
    }

    get searching() {
        const s = this.state.search;
        return Boolean(s.text.trim() || s.stars || s.color || s.located || s.storage);
    }

    clearSearch() {
        Object.assign(this.state.search, { text: "", stars: 0, color: "", located: "", storage: "" });
        return this.reset();
    }

    clearExtra() {
        // back to every photo: the tabs, without what the previous screen asked for
        this.picked = null;
        this.extraDomain = null;
        this.fromStorage = null;
        this.state.extraLabel = "";
        if (this.state.filter === "picked") {
            this.state.filter = "all";
        }
        return this.reset();
    }

    switchView(view) {
        if (view === "mosaic" || view === "map") {
            return this.setMode(view === "map" ? "map" : "grid");
        }
        return openPhotoView({ action: this.action, orm: this.orm }, view, this.domain());
    }

    get emptyHelp() {
        if (this.searching || this.state.extraLabel) {
            return _t("No photo matches what you asked for. Clear the search to see them all.");
        }
        return {
            to_consider: _t("No photo is waiting for a choice. New photos of your storages arrive here."),
            kept: this.state.queue.service ? _t("No photo is waiting for its retouch.") : _t("No photo is kept."),
            prepared: _t("No photo is ready to upload."),
            submitted: _t("No photo is waiting for the platform's answer."),
            published: _t("No photo is published yet. Mark a sent photo Published once the platform accepted it."),
            dismissed: _t("No photo is set aside."),
        }[this.state.filter] || _t("No photo yet. Add a storage (Configuration › Storages) to have them proposed.");
    }

    async loadQueue() {
        this.state.queue = await this.orm.call("bf.photo.contribution", "enhance_queue", []);
    }

    async setFilter(filter) {
        this.state.filter = filter;
        await this.reset();
    }

    // what each tab lets you do (a photo's own state decides in Everything)
    canKeep(rec) {
        return rec ? ["to_consider", "dismissed"].includes(rec.state) : ["to_consider", "dismissed"].includes(this.state.filter);
    }
    canSetAside(rec) {
        return rec ? ["to_consider", "kept", "prepared"].includes(rec.state) : ["to_consider", "kept", "prepared"].includes(this.state.filter);
    }
    canEnhance(rec) {
        if (!this.state.queue.service) {
            return false; // no retouch service here: 🪄 and Adjust are not offered
        }
        return rec ? RETOUCHABLE.includes(rec.state) : RETOUCHABLE.includes(this.state.filter);
    }
    get goneTitle() {
        return _t("It went to a platform: the file there would no longer be the one here.");
    }
    canReconsider(rec) {
        return rec ? rec.state === "dismissed" : this.state.filter === "dismissed";
    }
    hasRetouch(rec) {
        return Boolean(rec && rec.nc_path && RETOUCHED.includes(rec.state));
    }

    statusLabel(rec) {
        // sent and published read the server's label, like the tabs: a bare "Published" in the
        // client takes another module's translation (Odoo 18 merges every module's terms)
        if (!this.state.queue.service) {
            // no retouch here: a request or failure left from when it ran means nothing now
            return (["submitted", "published"].includes(rec.state) && this.stateLabel(rec)) || "";
        }
        if (rec.enhance_requested) {
            return _t("🪄 Retouching…");
        }
        if (rec.describe_requested) {
            return _t("Gen is rewriting the texts…");
        }
        if (rec.describe_error) {
            return _t("⚠ Texts not rewritten");
        }
        if (rec.enhance_error) {
            return _t("⚠ Retouch failed");
        }
        return (["submitted", "published"].includes(rec.state) && this.stateLabel(rec)) || "";
    }

    statusClass(rec) {
        if (!this.state.queue.service) {
            return rec.state === "published" ? "text-bg-success" : "text-bg-secondary";
        }
        if (rec.enhance_requested || rec.describe_requested) {
            return "text-bg-info";
        }
        if (rec.enhance_error || rec.describe_error) {
            return "text-bg-warning";
        }
        return rec.state === "published" ? "text-bg-success" : "text-bg-secondary";
    }

    stateLabel(rec) {
        return (this.stateOptions.find((o) => o[0] === rec.state) || [])[1] || "";
    }

    stars(n) {
        return "★".repeat(n || 0);
    }

    async enhance(ids) {
        const confirmed = ids.length && (await confirmKeep(this.services, ids));
        if (!confirmed) {
            return;
        }
        return this.action.doAction("bf_photos.action_enhance_wizard", {
            additionalContext: { active_model: "bf.photo.contribution", active_ids: ids, bf_photos_confirmed: confirmed },
            onClose: () => this.load(),
        });
    }

    async retryFailed() {
        const n = await this.orm.call("bf.photo.contribution", "retry_failed_enhance", []);
        this.notification.add(_t("%s retouch(es) asked again.", n), { type: "info" });
        await this.load(true);
    }

    // --- layout ----------------------------------------------------------------
    get sections() {
        const width = (this.state.width || 1000) - 1;
        const byDay = new Map();
        for (const rec of this.state.records) {
            const key = `${rec._seg}|${rec.taken_on || ""}`;
            if (!byDay.has(key)) {
                byDay.set(key, []);
            }
            byDay.get(key).push(rec);
        }
        const segs = new Map(this.state.index.segments.map((sg) => [sg.key, sg]));
        const grouped = this.state.index.segments.length > 1 || this.effectiveSort !== "date";
        const sections = [];
        let lastSeg = null;
        for (const [key, recs] of byDay) {
            const day = recs[0].taken_on || "";
            const seg = recs[0]._seg;
            const head = grouped && seg !== lastSeg ? segs.get(seg) : null;
            lastSeg = seg;
            const dt = day ? DateTime.fromISO(day) : null;
            const items = [];
            for (const group of this.state.stacks ? bursts(recs) : recs.map((r) => [r])) {
                const lead = group[0];
                const open = group.length > 1 && this.state.openStacks.has(lead.id);
                for (const rec of open || group.length === 1 ? group : [lead]) {
                    items.push({
                        id: rec.id,
                        ratio: rec.thumb_ratio,
                        rec,
                        stack: group.length > 1 ? group.length : 0,
                        stackLead: lead.id,
                        stackOpen: open,
                        stackFirst: rec.id === lead.id,
                    });
                }
            }
            sections.push({
                key,
                day,
                segment: head ? { label: head.label, count: head.count } : null,
                label: dt ? formatDate(dt, { format: "cccc d LLLL yyyy" }) : _t("No date"),
                month: dt ? dt.toFormat("LLL yyyy") : "",
                dayOfMonth: dt ? String(dt.day) : "",
                ids: recs.map((r) => r.id),
                rows: justify(items, width, this.state.height),
                quota: this.quota(day),
            });
        }
        return sections;
    }

    get visibleIds() {
        return this.sections.flatMap((s) => s.rows.flat().map((i) => i.id));
    }

    quota(day) {
        const s = this.state.stats[day];
        if (!s || !s.seen) {
            return null;
        }
        const share = s.chosen / s.seen;
        const kept = _t("%(chosen)s of %(seen)s kept", { chosen: s.chosen, seen: s.seen });
        return {
            text: `${kept} · ${Math.round(share * 100)} %`,
            cls: share > QUOTA[1] ? "text-bg-warning" : share >= QUOTA[0] ? "text-bg-success" : "text-bg-light",
            title: _t("Aim for 10 to 20 % of a day's photos"),
        };
    }

    stackTitle(open) {
        return open ? _t("Fold the burst") : _t("Open the burst");
    }

    get queueTitle() {
        return this.state.queue.oldest ? _t("Oldest asked: %s UTC", this.state.queue.oldest) : "";
    }

    toggleStack(leadId) {
        const open = new Set(this.state.openStacks);
        open.has(leadId) ? open.delete(leadId) : open.add(leadId);
        this.state.openStacks = open;
    }

    toggleStacks() {
        this.state.stacks = !this.state.stacks;
        localStorage.setItem(STACK_KEY, this.state.stacks ? "1" : "0");
    }

    thumb(rec) {
        return `/web/image/bf.photo.contribution/${rec.id}/thumbnail?unique=${encodeURIComponent(rec.write_date)}`;
    }

    // --- size ----------------------------------------------------------------
    onSize(ev) {
        this.state.height = parseInt(ev.target.value, 10);
        localStorage.setItem(KEY, this.state.height);
    }

    // --- selection and actions -----------------------------------------------
    toggle(id) {
        const sel = new Set(this.state.selected);
        sel.has(id) ? sel.delete(id) : sel.add(id);
        this.state.selected = sel;
    }

    toggleDay(section) {
        const sel = new Set(this.state.selected);
        const all = section.ids.every((id) => sel.has(id));
        for (const id of section.ids) {
            all ? sel.delete(id) : sel.add(id);
        }
        this.state.selected = sel;
    }

    clickPhoto(id) {
        if (this.state.selected.size) {
            this.toggle(id);
        } else {
            this.openViewer(id);
        }
    }

    openViewer(id) {
        this.state.before = false;
        this.state.crop = null;
        this.state.viewer = this.state.records.findIndex((r) => r.id === id);
    }

    order() {
        return this.state.mode === "grid" ? this.visibleIds : this.state.records.map((r) => r.id);
    }

    orderWith(id) {
        /* The display order, or the records' order when `id` is not shown (in a folded burst). */
        const order = this.order();
        return order.includes(id) ? order : this.state.records.map((r) => r.id);
    }

    revealInStack(id) {
        /* Open the folded burst that hides `id`, so that the viewer steps from where it is. */
        const rec = this.state.records.find((r) => r.id === id);
        if (!rec || !this.state.stacks) {
            return;
        }
        const day = this.state.records.filter((r) => r._seg === rec._seg && (r.taken_on || "") === (rec.taken_on || ""));
        const group = bursts(day).find((g) => g.some((r) => r.id === id));
        if (group && group.length > 1) {
            this.state.openStacks = new Set([...this.state.openStacks, group[0].id]);
        }
    }

    get services() {
        return { orm: this.orm, dialog: this.dialog, notification: this.notification };
    }

    async apply(method, ids) {
        if (!ids.length) {
            return;
        }
        await this.orm.call("bf.photo.contribution", method, [ids]);
        // auto-advance, as after P or X in Photo Mechanic
        await this.settle(ids, true);
    }

    async settle(ids, advance = false) {
        /* `ids` were changed on the server: read them back. A photo whose new state is outside
         * the tab leaves the view (the viewer goes to the next one); the others stay, updated. */
        const fresh = await this.orm.read("bf.photo.contribution", ids, FIELDS);
        const byId = new Map(fresh.map((r) => [r.id, r]));
        const tab = TABS[this.state.filter] || TABS.all;
        const leaving = new Set(ids.filter((id) => !byId.has(id) || !tab.includes(byId.get(id).state)));
        const field = SORT_FIELD[this.effectiveSort];
        let regroup = false;
        for (const rec of this.state.records) {
            if (byId.has(rec.id)) {
                if (field && !leaving.has(rec.id) && JSON.stringify(rec[field]) !== JSON.stringify(byId.get(rec.id)[field])) {
                    regroup = true; // it belongs to another group now: the pages read next would skip one
                }
                Object.assign(rec, byId.get(rec.id));
            }
        }
        // the counts of the tabs, and the pages read next: the photos that left are no longer there
        const gone = this.state.records.filter(
            (r) => leaving.has(r.id) && r._seg === this.state.index.segments[this.cursor.seg]?.key).length;
        this.cursor = { ...this.cursor, offset: Math.max(this.cursor.offset - gone, 0) };
        this.cursorShift += gone; // a page being read meanwhile takes it off its own cursor too
        this.loadCounts();
        const viewed = this.viewed;
        if (leaving.size) {
            const order = viewed ? this.orderWith(viewed.id) : this.order();
            let nextId = null;
            if (viewed && leaving.has(viewed.id)) {
                const at = order.indexOf(viewed.id);
                nextId = order.slice(at + 1).find((id) => !leaving.has(id))
                    ?? order.slice(0, at).reverse().find((id) => !leaving.has(id)) ?? null;
            }
            this.state.records = this.state.records.filter((r) => !leaving.has(r.id));
            if (viewed && leaving.has(viewed.id)) {
                this.state.viewer = nextId === null ? -1 : this.state.records.findIndex((r) => r.id === nextId);
            } else if (viewed) {
                this.state.viewer = this.state.records.findIndex((r) => r.id === viewed.id);
            }
        } else if (advance && viewed && ids.includes(viewed.id)) {
            this.step(1);
        }
        this.state.selected = new Set([...this.state.selected].filter((id) => !leaving.has(id)));
        this.refreshStats();
        if (regroup) {
            await this.load(true);
        }
    }

    async moveTo(ids, target) {
        if (!target || !ids.length) {
            return;
        }
        if (await movePhotos(this.services, ids, target)) {
            await this.settle(ids);
        }
    }

    onMoveSelect(ids, ev) {
        const target = ev.target.value;
        ev.target.value = "";
        // a select that keeps the focus takes the next keys: a letter or an arrow would pick a
        // status and move the next photo without a word
        ev.target.blur();
        return this.moveTo(ids, target);
    }

    download(ids) {
        return downloadPhotos(this.services, ids);
    }

    putOnPage(ids) {
        /* The selected photos onto a shared page, new or existing (bf.photo.page.pick). */
        return this.action.doAction("bf_photos.action_page_pick", {
            additionalContext: { default_contribution_ids: [...ids] },
        });
    }

    unselectAll() {
        // in a template, `new Set()` reads `Set` on the component: it has to be done here
        this.state.selected = new Set();
    }

    async selectAll() {
        // every photo of the tab, the pages not read yet too
        await this.loadAll();
        this.state.selected = new Set(this.state.records.map((r) => r.id));
    }

    get allSelected() {
        return !this.state.more && !this.state.newer && this.state.records.length > 0
            && this.state.selected.size === this.state.records.length;
    }

    openForm(rec) {
        this.action.doAction({
            type: "ir.actions.act_window",
            res_model: "bf.photo.contribution",
            res_id: rec.id,
            views: [[false, "form"]],
        });
    }

    async refreshStats() {
        const days = [...new Set(this.state.records.map((r) => r.taken_on).filter(Boolean))];
        this.state.stats = await this.orm.call("bf.photo.contribution", "day_stats", [days]);
    }

    async keep(ids) {
        /* As the Keep button, through move_to: a photo with a retouched file is asked first.
         * To the next step the person uses (18.0.14.0.0). */
        if (ids.length && (await movePhotos(this.services, ids, this.steps.keep_to))) {
            await this.settle(ids, true);
        }
    }
    setAside(ids) {
        return this.apply("action_set_aside", ids);
    }
    reconsider(ids) {
        return this.apply("action_reconsider", ids);
    }

    canPublish(rec) {
        return Boolean(rec && ["submitted", ...this.steps.ready].includes(rec.state));
    }

    async setPublished(rec, published) {
        // the platform's answer, given by hand; the photo stays in view to give its page there
        let state = "published";
        if (published) {
            await this.orm.call("bf.photo.contribution", "action_mark_published", [[rec.id]]);
        } else if (this.steps.back_to === "submitted") {
            await this.orm.call("bf.photo.contribution", "action_unmark_published", [[rec.id]]);
            state = "submitted";
        } else {
            // Sent left out: back to the step before, out of Published (asked first: its RAW)
            state = this.steps.back_to;
            if (!(await movePhotos(this.services, [rec.id], state))) {
                return;
            }
        }
        if (TABS[this.state.filter].includes(state)) {
            rec.state = state;
        } else {
            const at = this.state.records.indexOf(rec);
            this.state.records = this.state.records.filter((r) => r.id !== rec.id);
            if (this.state.viewer >= 0) {
                this.state.viewer = this.state.records.length ? Math.min(at, this.state.records.length - 1) : -1;
            }
        }
        this.notification.add(published ? _t("Marked as published.") : state === "submitted"
            ? _t("Back to Sent · in review.") : _t("Back to %s.", this.stepLabel(state)), { type: "success" });
        this.refreshStats();
    }

    async savePublicUrl(rec, ev) {
        const url = ev.target.value.trim();
        if (url === (rec.public_url || "")) {
            return;
        }
        try {
            await this.orm.write("bf.photo.contribution", [rec.id], { public_url: url || false });
        } catch (e) {
            ev.target.value = rec.public_url || "";
            throw e;
        }
        rec.public_url = url || false;
        this.notification.add(_t("Page on the platform saved."), { type: "success" });
    }

    async rate(ids, rating) {
        if (!ids.length) {
            return;
        }
        await this.orm.write("bf.photo.contribution", ids, { rating });
        const touched = new Set(ids);
        for (const rec of this.state.records) {
            if (touched.has(rec.id)) {
                rec.rating = rating;
            }
        }
        if (this.effectiveSort === "rating" || this.state.search.stars) {
            // by stars, the photo now belongs to another group (or out of the search): read back
            await this.load(true);
        }
    }

    async label(ids, color) {
        if (!ids.length) {
            return;
        }
        const touched = new Set(ids);
        const recs = this.state.records.filter((r) => touched.has(r.id));
        // the same key again takes the label off, as in Lightroom
        const value = recs.every((r) => r.color === color) ? false : color;
        await this.orm.write("bf.photo.contribution", ids, { color: value });
        for (const rec of recs) {
            rec.color = value;
        }
    }

    get selectedIds() {
        return [...this.state.selected];
    }

    get selectedRecs() {
        return this.state.records.filter((r) => this.state.selected.has(r.id));
    }

    selCan(test) {
        /* Whether every selected photo allows `test` (canKeep, canSetAside…). */
        const recs = this.selectedRecs;
        return recs.length > 0 && recs.every((r) => this[test](r));
    }


    // --- keyboard ---------------------------------------------------------------
    keydown(ev) {
        const t = ev.target;
        if (t && (t.isContentEditable || ["TEXTAREA", "SELECT"].includes(t.tagName)
                || (t.tagName === "INPUT" && !["range", "checkbox", "button"].includes(t.type)))) {
            return;
        }
        if (document.querySelector(".modal")) {
            return; // the 🪄 dialog, or a confirmation, is open
        }
        if ((ev.ctrlKey || ev.metaKey) && !ev.altKey && (ev.key === "a" || ev.key === "A")
                && !this.viewed && !this.state.crop && !this.state.compare && this.state.records.length) {
            this.selectAll();
            ev.preventDefault();
            return;
        }
        if (ev.ctrlKey || ev.metaKey || ev.altKey) {
            return;
        }
        const key = ev.key;
        if (this.state.crop) {
            if (key === "Escape") {
                this.state.crop = null;
            } else if (key === "Enter" && t?.tagName !== "BUTTON") {
                this.saveAdjust();
            } else {
                return;
            }
            ev.preventDefault();
            return;
        }
        if (this.state.compare) {
            if (key === "Escape") {
                this.state.compare = null;
                ev.preventDefault();
            }
            return;
        }
        const viewed = this.viewed;
        const ids = viewed ? [viewed.id] : this.selectedIds;
        const recs = viewed ? [viewed] : this.state.records.filter((r) => this.state.selected.has(r.id));
        const all = (test) => recs.length && recs.every(test);
        let done = true;
        if (key === "Escape") {
            if (this.state.help) {
                this.state.help = false;
            } else if (viewed) {
                this.closeViewer();
            } else if (this.state.selected.size) {
                this.state.selected = new Set();
            } else {
                done = false;
            }
        } else if (key === "?") {
            this.state.help = !this.state.help;
        } else if (viewed && key === "ArrowLeft") {
            this.step(-1);
        } else if (viewed && key === "ArrowRight") {
            this.step(1);
        } else if ((key === "p" || key === "P") && all((r) => this.canKeep(r))) {
            this.keep(ids);
        } else if ((key === "x" || key === "X") && all((r) => this.canSetAside(r))) {
            this.setAside(ids);
        } else if ((key === "u" || key === "U") && all((r) => this.canReconsider(r))) {
            this.reconsider(ids);
        } else if ((key === "e" || key === "E") && all((r) => this.canEnhance(r))) {
            this.enhance(ids);
        } else if ((key === "d" || key === "D") && ids.length) {
            this.download(ids);
        } else if (/^[0-5]$/.test(key) && ids.length) {
            this.rate(ids, parseInt(key, 10));
        } else if (COLOR_KEYS[key] && ids.length) {
            this.label(ids, COLOR_KEYS[key]);
        } else if (viewed && (key === "b" || key === "B") && this.hasRetouch(viewed)) {
            this.state.before = !this.state.before;
        } else if (viewed && (key === "r" || key === "R") && this.canEnhance(viewed)) {
            this.startAdjust();
        } else if (!viewed && (key === "c" || key === "C") && this.canCompare) {
            this.openCompare();
        } else {
            done = false;
        }
        if (done) {
            ev.preventDefault();
        }
    }

    get shortcuts() {
        return photoShortcuts(this.state.queue.service);
    }

    // --- viewer ----------------------------------------------------------------
    get viewed() {
        return this.state.records[this.state.viewer];
    }

    large(rec) {
        // the retouched version once there is one; a new retouch changes write_date
        return `/bf_photos/preview/${rec.id}?unique=${encodeURIComponent(rec.write_date)}`;
    }

    original(rec) {
        return `/bf_photos/preview/${rec.id}?version=original&unique=${encodeURIComponent(rec.source_path || "")}`;
    }

    onLargeError(ev) {
        // no service account, or the file moved: the thumbnail rather than nothing
        this.fallback(ev, this.viewed);
    }

    fallback(ev, rec) {
        if (rec && !ev.target.src.includes("/web/image/")) {
            ev.target.src = this.thumb(rec);
        }
    }

    async step(delta) {
        // a photo inside a folded burst is not shown: step through the records instead
        let order = this.viewed ? this.orderWith(this.viewed.id) : this.order();
        if (delta > 0 && this.state.more && order.indexOf(this.viewed?.id) >= order.length - 1) {
            // the last photo read: the next page before going on (not back to the first)
            const id = this.viewed?.id;
            await this.loadMore();
            order = id ? this.orderWith(id) : this.order();
        }
        if (delta < 0 && this.state.newer && order.indexOf(this.viewed?.id) <= 0) {
            // the first photo of a window: the newer ones before going on (not round to the last)
            const id = this.viewed?.id;
            await this.loadNewer();
            order = id ? this.orderWith(id) : this.order();
        }
        const n = order.length;
        if (!n) {
            return;
        }
        const at = Math.max(order.indexOf(this.viewed?.id), 0);
        const id = order[(at + delta + n) % n];
        this.state.before = false;
        this.state.viewer = this.state.records.findIndex((r) => r.id === id);
    }

    closeViewer() {
        this.state.viewer = -1;
        this.state.before = false;
        this.state.crop = null;
    }

    async openOriginal(rec) {
        const action = await this.orm.call("bf.photo.contribution", "action_open_original", [[rec.id]]);
        this.action.doAction(action);
    }

    onSplit(ev) {
        this.state.split = parseInt(ev.target.value, 10);
    }

    // --- crop (drawn on the original, rendered by the retouch) ------------------
    startAdjust() {
        const rec = this.viewed;
        if (!rec) {
            return;
        }
        // the whole photo to start with: its corners are dragged in, as in Lightroom or
        // Google Photos; a new frame can still be drawn across the photo. The box is in the
        // frame turned and straightened as saved.
        const box = rec.crop_w ? { x: rec.crop_x, y: rec.crop_y, w: rec.crop_w, h: rec.crop_h }
            : { x: 0, y: 0, w: 1, h: 1 };
        // the sliders kept on the entry show only while they are the photo's setting: once a 🪄
        // setting took over, Adjust starts from neutral sliders (saving them would undo the 🪄)
        const kept = Object.fromEntries(Object.keys(adjust.RANGES).map((n) => [n, rec[`edit_${n}`]]));
        const edits = adjust.clean(rec.enhance_setting === "manual" ? kept
            : { rotate: kept.rotate, straighten: kept.straighten });
        this.state.before = false;
        this.adjustImg = null;
        this.adjustKey = null;
        this.state.crop = { box, ratio: rec.crop_ratio || "free", portrait: false, saving: false, edits, ready: false };
    }

    get cropRatios() {
        return Object.keys(CROP_RATIOS).map((k) => [k, k === "free" ? _t("Freeform") : k]);
    }

    get adjustSliders() {
        // name, label, step
        return [
            ["straighten", _t("Straighten"), 0.1],
            ["exposure", _t("Exposure"), 0.05],
            ["contrast", _t("Contrast"), 1],
            ["shadows", _t("Shadows"), 1],
            ["highlights", _t("Highlights"), 1],
            ["saturation", _t("Saturation"), 1],
            ["temperature", _t("Temperature"), 1],
            ["hue", _t("Hue"), 1],
        ].map(([name, label, step]) => ({ name, label, step, min: adjust.RANGES[name][0], max: adjust.RANGES[name][1] }));
    }

    cropAspect() {
        // the frame the box is drawn in: the photo turned and straightened, as the canvas
        const canvas = this.cropImg.el;
        return canvas && this.adjustKey && canvas.height ? canvas.width / canvas.height : 1.5;
    }

    onAdjustLoad(ev) {
        this.adjustImg = ev.target;
        this.adjustKey = null;
        this.drawAdjust();
        const c = this.state.crop;
        if (!c) {
            return;
        }
        // a shaped box kept on the entry: portrait or landscape is read from its pixels
        const r = CROP_RATIOS[c.ratio];
        if (r && r !== 1 && c.box) {
            const pixels = (c.box.w * this.cropAspect()) / c.box.h;
            c.portrait = Math.abs(pixels - 1 / r) < Math.abs(pixels - r);
        }
        c.ready = true;
    }

    onAdjustError() {
        // never the thumbnail: it is the retouch, already turned and cropped, and a frame
        // drawn on it would be applied to the original
        this.state.crop = null;
        this.notification.add(_t("The original could not be read: Adjust needs it. Try again in a moment."),
            { type: "danger" });
    }

    drawAdjust() {
        /* The live preview: the original turned, straightened (zoomed in as the retouch does),
         * then the tones on its pixels, with the arithmetic of photo_adjust. */
        const c = this.state.crop;
        const img = this.adjustImg;
        const canvas = this.cropImg.el;
        if (!c || !img || !canvas || !img.naturalWidth) {
            return;
        }
        const e = adjust.clean(c.edits);
        const key = `${img.currentSrc || img.src}|${e.rotate}|${e.straighten}`;
        if (this.adjustKey !== key) {
            const k = Math.min(1, ADJUST_MAX / Math.max(img.naturalWidth, img.naturalHeight));
            const iw = Math.round(img.naturalWidth * k);
            const ih = Math.round(img.naturalHeight * k);
            const [w, h] = adjust.turnedSize(iw, ih, e.rotate);
            canvas.width = w;
            canvas.height = h;
            const ctx = canvas.getContext("2d", { willReadFrequently: true });
            ctx.save();
            ctx.translate(w / 2, h / 2);
            ctx.rotate((e.straighten * Math.PI) / 180);
            const z = adjust.straightenZoom(w, h, e.straighten);
            ctx.scale(z, z);
            ctx.rotate((e.rotate * Math.PI) / 180);
            ctx.imageSmoothingQuality = "high";
            ctx.drawImage(img, -iw / 2, -ih / 2, iw, ih);
            ctx.restore();
            this.adjustBase = ctx.getImageData(0, 0, w, h);
            this.adjustKey = key;
        }
        const ctx = canvas.getContext("2d", { willReadFrequently: true });
        ctx.putImageData(adjust.hasTones(e) ? adjust.applyTones(this.adjustBase, e) : this.adjustBase, 0, 0);
    }

    scheduleAdjust() {
        if (!this.adjustFrame) {
            this.adjustFrame = requestAnimationFrame(() => {
                this.adjustFrame = null;
                this.drawAdjust();
            });
        }
    }

    onAdjustInput(name, ev) {
        const c = this.state.crop;
        c.edits = { ...c.edits, [name]: parseFloat(ev.target.value) };
        this.scheduleAdjust();
    }

    resetSlider(name) {
        const c = this.state.crop;
        c.edits = { ...c.edits, [name]: adjust.RANGES[name][2] };
        this.scheduleAdjust();
    }

    formatSlider(name) {
        const v = this.state.crop.edits[name];
        const text = name === "exposure" ? v.toFixed(2) : name === "straighten" ? v.toFixed(1) : String(Math.round(v));
        return v > 0 ? `+${text}` : text;
    }

    turnAdjust(quarters) {
        /* A quarter turn (1 clockwise, -1 anticlockwise): the crop box goes along, and a
         * shaped box keeps its shape, now the other way round. */
        this.releaseFocus();
        const c = this.state.crop;
        c.edits = { ...c.edits, rotate: adjust.clean({ rotate: c.edits.rotate + 90 * quarters }).rotate };
        c.box = adjust.turnBox(c.box || { x: 0, y: 0, w: 1, h: 1 }, quarters);
        if (c.ratio !== "free" && c.ratio !== "1:1") {
            c.portrait = !c.portrait;
        }
        this.drawAdjust();
    }

    resetAdjust() {
        this.releaseFocus();
        const c = this.state.crop;
        Object.assign(c, { edits: adjust.clean({}), box: { x: 0, y: 0, w: 1, h: 1 }, ratio: "free", portrait: false });
        this.drawAdjust();
    }

    ratioValue() {
        const c = this.state.crop;
        const r = CROP_RATIOS[c.ratio] || 0;
        return r && c.portrait ? 1 / r : r;
    }

    releaseFocus() {
        // a shape or turn button keeps no focus: Enter then saves, as before (Enter on a button
        // reached with Tab, Cancel or Reset, clicks it)
        if (document.activeElement?.tagName === "BUTTON") {
            document.activeElement.blur();
        }
    }

    setCropRatio(ratio) {
        this.releaseFocus();
        const c = this.state.crop;
        c.ratio = ratio;
        c.box = fitBox(c.box || { x: 0, y: 0, w: 1, h: 1 }, this.ratioValue(), this.cropAspect());
    }

    flipCrop() {
        this.releaseFocus();
        const c = this.state.crop;
        c.portrait = !c.portrait;
        if (c.box) {
            c.box = fitBox(c.box, this.ratioValue(), this.cropAspect());
        }
    }

    cropPoint(ev) {
        const r = this.cropImg.el.getBoundingClientRect();
        return { x: clamp01((ev.clientX - r.left) / r.width), y: clamp01((ev.clientY - r.top) / r.height) };
    }

    cropDown(ev) {
        const c = this.state.crop;
        if (!c || !this.cropImg.el) {
            return;
        }
        ev.preventDefault();
        ev.currentTarget.setPointerCapture(ev.pointerId);
        const p = this.cropPoint(ev);
        const b = c.box;
        const handle = ev.target.dataset?.handle;
        if (b && handle) {
            // a corner: the opposite one stays where it is
            this.dragCrop = { mode: "draw", x0: handle.includes("w") ? b.x + b.w : b.x,
                y0: handle.includes("n") ? b.y + b.h : b.y };
        } else if (b && !isFullBox(b) && p.x >= b.x && p.x <= b.x + b.w && p.y >= b.y && p.y <= b.y + b.h) {
            this.dragCrop = { mode: "move", dx: p.x - b.x, dy: p.y - b.y };
        } else {
            this.dragCrop = { mode: "draw", x0: p.x, y0: p.y };
        }
    }

    cropMove(ev) {
        const c = this.state.crop;
        const d = this.dragCrop;
        if (!c || !d) {
            return;
        }
        const p = this.cropPoint(ev);
        if (d.mode === "move") {
            const b = c.box;
            c.box = { ...b, x: clamp01(Math.min(p.x - d.dx, 1 - b.w)), y: clamp01(Math.min(p.y - d.dy, 1 - b.h)) };
            return;
        }
        let w = Math.abs(p.x - d.x0);
        let h = Math.abs(p.y - d.y0);
        const ratio = this.ratioValue();
        if (ratio) {
            h = (w * this.cropAspect()) / ratio;
        }
        const sx = p.x >= d.x0 ? 1 : -1;
        const sy = p.y >= d.y0 ? 1 : -1;
        // inside the photo, the shape kept
        const maxW = sx > 0 ? 1 - d.x0 : d.x0;
        const maxH = sy > 0 ? 1 - d.y0 : d.y0;
        if (w > maxW) {
            w = maxW;
            h = ratio ? (w * this.cropAspect()) / ratio : h;
        }
        if (h > maxH) {
            h = maxH;
            w = ratio ? (h * ratio) / this.cropAspect() : w;
        }
        c.box = { x: sx > 0 ? d.x0 : d.x0 - w, y: sy > 0 ? d.y0 : d.y0 - h, w, h };
    }

    cropUp() {
        this.dragCrop = null;
    }

    cropStyle() {
        const b = this.state.crop?.box;
        if (!b) {
            return "display: none;";
        }
        return `left: ${b.x * 100}%; top: ${b.y * 100}%; width: ${b.w * 100}%; height: ${b.h * 100}%;`;
    }

    get cropValid() {
        // the whole photo is no crop; a box too small is refused
        const b = this.state.crop?.box;
        return Boolean(b && (isFullBox(b) || (b.w >= CROP_MIN && b.h >= CROP_MIN)));
    }

    hasAdjust(rec) {
        return Boolean(rec.crop_w || Object.keys(adjust.RANGES).some((n) => rec[`edit_${n}`]));
    }

    async saveAdjust() {
        const c = this.state.crop;
        const rec = this.viewed;
        if (!c || !rec || c.saving || !c.ready || !this.cropValid) {
            return;
        }
        const confirmed = await confirmKeep(this.services, [rec.id]);
        if (!confirmed) {
            return;
        }
        c.saving = true;
        const box = isFullBox(c.box) ? false : c.box;
        const edits = adjust.clean(c.edits);
        try {
            await this.orm.call("bf.photo.contribution", "set_adjustments", [[rec.id], edits, box, c.ratio],
                { context: { bf_photos_confirmed: confirmed } });
        } catch (e) {
            c.saving = false;
            throw e;
        }
        Object.assign(rec, box ? { crop_x: box.x, crop_y: box.y, crop_w: box.w, crop_h: box.h, crop_ratio: c.ratio }
            : { crop_x: 0, crop_y: 0, crop_w: 0, crop_h: 0, crop_ratio: false });
        for (const [name, value] of Object.entries(edits)) {
            rec[`edit_${name}`] = value;
        }
        rec.enhance_requested = true;
        rec.enhance_error = false;
        this.state.crop = null;
        // a photo adjusted before it was kept is kept now: read it back (it may leave the tab)
        await this.settle([rec.id]);
        this.notification.add(_t("Saved: the photo is redone from the original within the minute. Its texts stay."),
            { type: "success" });
        this.loadQueue();
    }

    async askGen(rec) {
        await this.orm.call("bf.photo.contribution", "request_describe", [[rec.id]]);
        rec.describe_requested = true;
        this.notification.add(_t("Gen looks at the photo as it is now and rewrites its texts within the minute."),
            { type: "success" });
        this.loadQueue();
    }

    // --- compare ------------------------------------------------------------------
    get canCompare() {
        return this.state.selected.size >= 2 && this.state.selected.size <= 4;
    }

    openCompare() {
        if (this.canCompare) {
            this.state.compare = this.selectedIds;
        }
    }

    get compared() {
        const ids = this.state.compare || [];
        return ids.map((id) => this.state.records.find((r) => r.id === id)).filter(Boolean);
    }

    async compareApply(method, rec) {
        await (method === "action_keep" ? this.keep([rec.id]) : this.apply(method, [rec.id]));
        if (this.compared.length < 2) {
            this.state.compare = null;
        }
    }

    compareOpen(rec) {
        this.state.compare = null;
        this.openViewer(rec.id);
    }

    // --- map ------------------------------------------------------------------------
    async setMode(mode) {
        if (mode === this.state.mode) {
            return;
        }
        this.state.mode = mode;
        if (mode === "map") {
            // the map shows every photo of the tab that has a position, read or not yet
            await Promise.all([loadJS(`${LEAFLET}.js`), loadCSS(`${LEAFLET}.css`), this.loadAll()]);
            this.drawMap();
        } else {
            this.dropMap();
        }
    }

    get located() {
        return this.state.records.filter((r) => r.located);
    }

    dropMap() {
        if (this.map) {
            this.map.remove();
            this.map = null;
            this.fittedFor = null;
        }
    }

    drawMap() {
        const L = window.L;
        // the container is rendered with the mode: wait for it
        if (this.gone) {
            return;
        }
        if (!this.mapRef.el) {
            requestAnimationFrame(() => this.state.mode === "map" && this.drawMap());
            return;
        }
        if (!L) {
            return;
        }
        if (!this.map) {
            this.map = L.map(this.mapRef.el, { zoomControl: true });
            L.tileLayer(TILES, {
                maxZoom: 19,
                // The tile server sees the area shown, like any map; never a file or a pin.
                referrerPolicy: "strict-origin-when-cross-origin",
                attribution: TILES_CREDIT,
            }).addTo(this.map);
            this.map.attributionControl.setPrefix(false);
            this.pins = L.layerGroup().addTo(this.map);
            this.map.on("zoomend moveend", () => this.drawPins());
        }
        const pts = this.located;
        // fit once per tab: the queue polling reloads every few seconds and would undo a pan
        if (this.fittedFor === this.state.filter) {
            this.drawPins();
            return;
        }
        this.fittedFor = this.state.filter;
        if (pts.length) {
            this.map.fitBounds(L.latLngBounds(pts.map((r) => [r.latitude, r.longitude])), { padding: [40, 40], maxZoom: 15 });
        } else {
            this.map.setView([0, 0], 2);
        }
        this.drawPins();
    }

    drawPins() {
        const L = window.L;
        const map = this.map;
        if (!L || !map) {
            return;
        }
        this.pins.clearLayers();
        const zoom = map.getZoom();
        const cells = new Map();
        for (const rec of this.located) {
            const p = map.project([rec.latitude, rec.longitude], zoom);
            const key = `${Math.floor(p.x / CLUSTER_PX)}:${Math.floor(p.y / CLUSTER_PX)}`;
            if (!cells.has(key)) {
                cells.set(key, []);
            }
            cells.get(key).push(rec);
        }
        for (const recs of cells.values()) {
            const lead = recs[0];
            const lat = recs.reduce((s, r) => s + r.latitude, 0) / recs.length;
            const lon = recs.reduce((s, r) => s + r.longitude, 0) / recs.length;
            const count = recs.length > 1 ? `<span class="o_bf_pin_count">${recs.length}</span>` : "";
            const icon = L.divIcon({
                className: "o_bf_photo_pin",
                html: `<img src="${escape(this.thumb(lead))}" alt=""/>${count}`,
                iconSize: [52, 52],
                iconAnchor: [26, 26],
            });
            const title = recs.length > 1 ? _t("%s photos", recs.length) : lead.filename;
            const marker = L.marker([lat, lon], { icon, title, keyboard: true }).addTo(this.pins);
            marker.on("click", () => {
                if (recs.length > 1 && zoom < map.getMaxZoom()) {
                    map.fitBounds(L.latLngBounds(recs.map((r) => [r.latitude, r.longitude])), { padding: [60, 60], maxZoom: zoom + 3 });
                } else {
                    this.openViewer(lead.id);
                }
            });
        }
    }

    // --- date scroller ---------------------------------------------------------
    // 18.0.11.0.0: drawn from the counts of every day (mosaic_index), loaded or not: a page
    // read later does not move it, and a jump to a day not read yet reads up to it.
    computeTicks() {
        const segs = this.state.index.segments;
        const total = this.state.index.total || 1;
        const months = new Set();
        for (const seg of segs) {
            for (const [day] of seg.days) {
                if (day) {
                    months.add(day.slice(0, 7));
                }
            }
        }
        const oneMonth = months.size <= 1;
        const ticks = [];
        const at = new Map();
        let cum = 0;
        let last = null;
        // a label closer than this to the one above it is left out (the tick stays, and the bubble)
        let lastTop = -100;
        const room = (top) => {
            if (top - lastTop < 2.5) {
                return false;
            }
            lastTop = top;
            return true;
        };
        for (const seg of segs) {
            if (segs.length > 1 && seg.label) {
                const top = (100 * cum) / total;
                ticks.push({ top, label: room(top) ? seg.label : "", segment: true, key: null, title: seg.label });
                last = null;
            }
            for (const [day, count] of seg.days) {
                const dt = day ? DateTime.fromISO(day) : null;
                const mark = dt ? (oneMonth ? String(dt.day) : dt.toFormat("LLL yyyy")) : "";
                const key = `${seg.key}|${day || ""}`;
                at.set(key, { from: cum / total, to: (cum + count) / total });
                const title = (segs.length > 1 && seg.label ? `${seg.label} · ` : "")
                    + (dt ? formatDate(dt, { format: "cccc d LLLL yyyy" }) : _t("No date"));
                const tick = { top: (100 * cum) / total, label: "", key, title };
                if (mark && mark !== last) {
                    tick.label = room(tick.top) ? mark : "";
                    last = mark;
                }
                ticks.push(tick);
                cum += count;
            }
        }
        this.tickAt = at;
        this.state.ticks = ticks;
    }

    measure() {
        // the rail does not depend on what is rendered any more (see computeTicks)
    }

    onScroll() {
        const box = this.scroller.el;
        if (!box) {
            return;
        }
        // where we are: the section at the top of the view, and how far into it
        let current = null;
        for (const sec of box.querySelectorAll("section[data-key]")) {
            if (sec.offsetTop <= box.scrollTop + 8) {
                current = sec;
            } else {
                break;
            }
        }
        const span = current && this.tickAt?.get(current.dataset.key);
        if (span) {
            const into = Math.min(Math.max((box.scrollTop - current.offsetTop) / (current.offsetHeight || 1), 0), 1);
            this.state.now = 100 * (span.from + into * (span.to - span.from));
        } else {
            this.state.now = (100 * box.scrollTop) / (box.scrollHeight || 1);
        }
        if (this.state.more && box.scrollTop + box.clientHeight > box.scrollHeight - LOAD_AHEAD_PX) {
            this.loadMore();
        }
        if (this.state.newer && box.scrollTop < LOAD_AHEAD_PX) {
            this.loadNewer();
        }
    }

    railFraction(ev) {
        const r = this.rail.el.getBoundingClientRect();
        return Math.min(Math.max((ev.clientY - r.top) / r.height, 0), 1);
    }

    tickAtFraction(f) {
        let found = null;
        for (const t of this.state.ticks) {
            if (t.key && t.top <= f * 100 + 0.0001) {
                found = t;
            }
        }
        return found || this.state.ticks.find((t) => t.key) || null;
    }

    railMove(ev) {
        const found = this.tickAtFraction(this.railFraction(ev));
        const r = this.rail.el.getBoundingClientRect();
        this.state.bubble = found ? { label: found.title, top: ev.clientY - r.top } : null;
        if (this.dragging) {
            this.railJump(ev);
        }
    }

    railDown(ev) {
        this.dragging = true;
        this.rail.el.setPointerCapture(ev.pointerId);
        this.railMove(ev);
        this.railJump(ev);
    }

    railUp() {
        this.dragging = false;
        this.state.bubble = null;
    }

    railLeave() {
        if (!this.dragging) {
            this.state.bubble = null;
        }
    }

    async railJump(ev) {
        const tick = this.tickAtFraction(this.railFraction(ev));
        if (!tick) {
            return;
        }
        this.jumpTo = tick.key;
        if (this.jumping) {
            return; // the jump under way goes on to the last place asked
        }
        this.jumping = true;
        try {
            let key = null;
            while (this.jumpTo && this.jumpTo !== key) {
                key = this.jumpTo;
                const there = await this.reach(key);
                // the section once rendered (a window just opened may take a few frames)
                let sec = null;
                for (let i = 0; i < 60 && !sec && there; i++) {
                    await new Promise((resolve) => requestAnimationFrame(resolve));
                    sec = this.scroller.el?.querySelector(`section[data-key="${CSS.escape(key)}"]`);
                }
                if (sec) {
                    this.scroller.el.scrollTop = sec.offsetTop - 4;
                }
                // already at the top of a window, the scroll does not move: the newer ones now
                this.onScroll();
            }
        } finally {
            this.jumping = false;
        }
    }
}

registry.category("actions").add("bf_photos.candidates_mosaic", PhotoMosaic);
