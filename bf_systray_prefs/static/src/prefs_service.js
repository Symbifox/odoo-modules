/** @odoo-module **/
import { registry } from "@web/core/registry";
import { reactive } from "@odoo/owl";
import { user } from "@web/core/user";

// Per-browser, per-uid cache so the navbar paints the right set on first frame,
// before the authoritative server value comes back.
const cacheKey = () => `bf_systray_hidden_${user.userId}`;
const layoutKey = () => `bf_systray_layout_${user.userId}`;

// Where an icon lives: in the bar, in the More band, or nowhere.
export const PLACES = ["bar", "more", "hidden"];

function readCache(key, fallback) {
    try {
        const value = JSON.parse(localStorage.getItem(key) || "null");
        return value ?? fallback;
    } catch {
        return fallback;
    }
}

function writeCache(key, value) {
    try {
        localStorage.setItem(key, JSON.stringify(value));
    } catch {
        // storage unavailable — server stays the source of truth
    }
}

const asKeys = (value) => (Array.isArray(value) ? value.map(String) : []);

export const bfSystrayPrefsService = {
    dependencies: ["orm"],
    start(env, { orm }) {
        const cached = readCache(layoutKey(), {});
        const state = reactive({
            hidden: asKeys(readCache(cacheKey(), [])),
            more: asKeys(cached.more),
            order: asKeys(cached.order),
            auto: cached.auto !== false,
            // Keys moved to More by the automatic fit, not by the user. Never saved.
            overflow: [],
        });

        orm.call("res.users", "bf_get_systray_layout", [])
            .then((layout) => {
                state.hidden = asKeys(layout && layout.hidden);
                state.more = asKeys(layout && layout.more);
                state.order = asKeys(layout && layout.order);
                state.auto = !layout || layout.auto !== false;
                cache();
            })
            .catch(() => {
                // never block the navbar on a failed fetch; keep cached/empty
            });

        function cache() {
            writeCache(cacheKey(), state.hidden);
            writeCache(layoutKey(), { more: state.more, order: state.order, auto: state.auto });
        }

        async function save() {
            cache();
            try {
                await orm.call("res.users", "bf_set_systray_layout", [
                    {
                        hidden: state.hidden,
                        more: state.more,
                        order: state.order,
                        auto: state.auto,
                    },
                ]);
            } catch {
                // local state already applied; will resync on next change
            }
        }

        function placeOf(key) {
            if (state.hidden.includes(key)) {
                return "hidden";
            }
            return state.more.includes(key) ? "more" : "bar";
        }

        return {
            state,
            isHidden: (key) => state.hidden.includes(key),
            placeOf,
            // Kept for callers of 1.1: hide (true) or show in the bar (false).
            async toggle(key, hidden) {
                return this.setPlace(key, hidden ? "hidden" : "bar");
            },
            async setPlace(key, place) {
                if (!PLACES.includes(place) || placeOf(key) === place) {
                    return;
                }
                state.hidden = state.hidden.filter((k) => k !== key);
                state.more = state.more.filter((k) => k !== key);
                if (place === "hidden") {
                    state.hidden = [...state.hidden, key];
                } else if (place === "more") {
                    state.more = [...state.more, key];
                }
                await save();
            },
            async setOrder(keys) {
                state.order = asKeys(keys);
                await save();
            },
            async setAuto(auto) {
                state.auto = Boolean(auto);
                if (!state.auto) {
                    state.overflow = [];
                }
                await save();
            },
            setOverflow(keys) {
                const next = asKeys(keys);
                if (next.join("\n") !== state.overflow.join("\n")) {
                    state.overflow = next;
                }
            },
        };
    },
};

registry.category("services").add("bf_systray_prefs", bfSystrayPrefsService);
