# Symbifox — Préférences de la barre système

Lets each user **arrange the systray** (the notification-tray icons in the top-right of the Odoo backend) from a single gear menu: put each icon in the bar, in a **More** band, or hide it, and **drag** icons into the order they want. Icons that do not fit the screen move into More by themselves. Choices are saved **per user** on `res.users`, so they follow the user across browsers and devices.

It also empties what the tray piles up: a **Close all** button on the stack of pop-up notifications, and a **Mark all read** button in the messaging menu, which also stops listing the channels the user has muted.

On a busy database the systray can accumulate a dozen or more icons (timers, messaging, search, notes, file browsers, etc.). This module gives every user a personal, reversible way to keep only the icons they actually use — without uninstalling anything or affecting anyone else.

## License

LGPL-3 — see the repository [LICENSE](../LICENSE) and `__manifest__.py` for details.

## Features

### Three places for every icon (1.2)
- **In the bar**, **in the More band**, or **hidden**: one click per icon, in the gear menu.
- The **More** button appears only when the band holds something. The band unfolds under the bar and shows the **real** icons, not copies: their menus, badges and timers work as in the bar. A dot on the More button tells when an icon in the band has a badge lit.
- **Drag** a row of the gear menu to choose where its icon sits, left to right. The gear, the More button, the company switcher and the user menu stay on the right.
- **Move to More what does not fit** (on by default): when the bar is wider than the screen, the leftmost icons move into More, and come back when there is room again. This is what keeps the bar on a phone screen.

### Close all and Mark all read (1.2)
- As soon as two pop-up notifications are stacked (incoming email, calendar reminders, SMS, errors), a **Close all** button closes them all. Each one is closed through its own close function, so every module reacts as if it had been closed by hand.
- In the messaging menu, **Mark all read** marks every unread conversation as read, the inbox included, through Odoo's own mark-as-read path.
- A channel the user has **muted** no longer sits in the messaging menu list, unless it mentions the user. Odoo already left it out of the badge. In the Discuss app nothing is removed, so a muted channel stays reachable.

### Gear menu in the systray
- Adds a single sliders/gear icon to the systray.
- Clicking it opens the **"Bar icons"** list of the other systray icons.
- Choosing a place for an entry applies it immediately; the menu stays open so several can be changed in one go.
- The gear can never hide itself, so a user always has a way back.

### Generic — adapts to whatever is installed
- The checklist is built **dynamically** from the live systray registry, so it lists whatever icons exist on that database — no per-site configuration.
- Well-known entries get friendly labels; any other entry falls back to a humanized version of its registry key.

### Per-user persistence
- The set of hidden icons is stored as a JSON list on a new `res.users.bf_systray_hidden` field, so the choice **follows the user across browsers and devices**.
- A small `localStorage` mirror (keyed per user id) makes the navbar paint the correct set on first frame, before the authoritative server value returns.
- Defaults to **showing everything** — nothing is hidden until a user opts to, so installing the module changes nothing until each person curates their own tray.

## Languages (v18.0.1.1.0)

Labels and messages are written in English in the source; the French ships in `i18n/fr_CA.po`. Before this version they read in French for every user, including users set to English. The names of well-known systray icons are translatable too.

## Requirements

- Odoo 18.0 (Community or Enterprise)
- Modules: `web`, `mail`

## Installation

1. Copy the `bf_systray_prefs` directory into your Odoo addons path.

2. Install the module:
   ```bash
   odoo -d YOUR_DATABASE -i bf_systray_prefs --stop-after-init
   ```

3. Clear the asset cache and restart Odoo:
   ```bash
   psql -U YOUR_DB_USER -d YOUR_DATABASE \
     -c "DELETE FROM ir_attachment WHERE url LIKE '/web/assets/%'"
   systemctl restart odoo  # or docker restart your-odoo-container
   ```

4. Hard-refresh your browser (`Ctrl+Shift+R`).

5. Click the gear icon in the top-right systray and untick any icons you don't want.

## Configuration

No configuration required. The gear is available to all backend users, and each user manages their own visible set.

## Technical Notes

### How It Works
- A JS **service** (`bf_systray_prefs`) holds the reactive layout (hidden keys, More keys, order, automatic fit), seeds it from `localStorage`, then reconciles with the server via `res.users.bf_get_systray_layout` / `bf_set_systray_layout`. The 1.1 pair (`bf_get_systray_prefs`, `bf_set_systray_prefs`) still reads and writes the hidden list.
- The **automatic fit** measures each rendered icon between Odoo's own order markers and moves into More, from the left, what makes the bar wider than the room left by the app menu (the same reserve Odoo's `NavBar.adapt` keeps for its sections). Nothing it moves is saved: it is recomputed on every render and window resize.
- A **defensive patch** on the core `NavBar.systrayItems` getter filters out the user's hidden keys. The patch wraps `super.systrayItems` in a `try/catch` that falls back to the full list, so a bug here can never take down the systray, and the gear key is always preserved.
- The **gear component** reads the live systray registry to build its checklist, so it needs no static list of icons.

### Security
- `bf_get_systray_prefs` / `bf_set_systray_prefs` and `bf_get_systray_layout` / `bf_set_systray_layout` are `@api.model` methods that operate **only on `self.env.user`** (the authenticated session's own user) and touch **only** the `bf_systray_hidden` and `bf_systray_layout` fields via `sudo()`. There is no parameter selecting another user, so the pair cannot read or write anyone else's data.
- The stored value is parsed with `json.loads` inside a typed `try/except` (never `eval`), and writes are bounded (max 50 keys, 64 chars each) to prevent a client from bloating its own user row.

## File Structure

```
bf_systray_prefs/
├── __init__.py
├── __manifest__.py
├── README.md
├── i18n/                       # fr_CA catalogue (source strings in English)
├── models/
│   ├── __init__.py
│   └── res_users.py            # hidden list + layout fields, get/set RPC methods
├── tests/
│   └── test_systray_layout.py  # what the server keeps, bounds, per-user isolation
└── static/src/
    ├── prefs_service.js        # reactive per-user layout service (localStorage + RPC)
    ├── navbar_patch.js         # orders the bar, keeps More items out, automatic fit
    ├── systray_more.js         # the More button and its band of real icons
    ├── systray_gear.js         # gear systray component: places, drag to reorder
    ├── systray_gear.xml        # gear dropdown and More band templates
    ├── notification_close_all.js  # Close all on the pop-up notification stack
    ├── messaging_menu_patch.js # muted channels out of the list, Mark all read
    ├── messaging_menu_patch.xml
    └── systray_gear.scss       # gear, More band and Close all styles
```

## Changelog

### 18.0.1.2.0
- Every icon gets a place: in the bar, in the More band, or hidden; drag to reorder.
- Icons that do not fit the screen move into More by themselves (switchable).
- Close all on the stack of pop-up notifications; Mark all read in the messaging
  menu, where muted channels are no longer listed. Now depends on `mail`.

### 18.0.1.1.0
- Source strings in English, French in the fr_CA catalogue.

### 18.0.1.0.0
- Initial release: per-user systray show/hide via a gear menu, persisted on
  `res.users`, with a dynamic checklist built from the live systray registry.

## Credits

Authored and maintained by Les services de consultation Blue Fox, Inc. AI coding assistants were used as productivity tools during development.

## Support

For issues and feature requests, please contact Les services de consultation Blue Fox, Inc. or open an issue on the project repository.

---

<sub>Authored and maintained by Les services de consultation Blue Fox, Inc. AI coding assistants were used as productivity tools during development.</sub>
