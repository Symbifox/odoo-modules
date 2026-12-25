# Symbifox — Page de départ des applications

Odoo always opens an app on its first menu: Project on the list of projects, Contacts on the contact grid. This module lets you choose the screen each app opens on, and the view it opens in.

## What it does

| | |
|---|---|
| A start page | a menu of the app (at any depth) and, if needed, a view type (list, kanban, calendar…). Picking the app itself means "the page Odoo opens": use it to choose only the view, or to go back to Odoo's page over a company default |
| Company default | set by an administrator: *Settings → Users & Companies → App start pages* |
| A user's own choice | on a multi-record view (list, kanban, calendar…) reached from a menu, gear menu → **Open *App* here**; on that same page the entry becomes **Stop opening *App* here**. Not offered on a page opened from a button (it has breadcrumbs): such a page may carry a filter the menu does not |
| Reviewing your choices | *My Preferences → Choose the page each app opens on* |
| Order | the user's choice, otherwise the active company's default, otherwise Odoo |

Opening filters and groupings are not this module's business: Odoo already sets them, per user and per screen, with a favourite marked *default*.

## Where it applies

Everywhere an app is entered by a click: the app menu, the top bar, the phone drawer, the command palette, and the app opened by default at `/odoo`. A direct address (`/odoo/project`, a shared link) still opens what it names.

**An app tile keeps Odoo's link.** A middle-click (or Ctrl+click, new tab) on an app opens Odoo's own page. Odoo's menus are deliberately not rewritten (see below).

**On a phone, Odoo's mobile view wins.** An action that asks for kanban on small screens opens in kanban there, even if the start page says list. The chosen menu still applies. For the same reason, "Open here" picked on a phone stores the menu only, never the view.

**Menus that run a server action** (Project's "My Tasks"): the page shown is the action the server action returns, and nothing in it leads back to the menu. The menu service therefore remembers, for the session, which window action each server-action menu of the app returned, and the gear menu offers "Open here" on that action's pages, in any view and back through the breadcrumbs. The same holds for an app whose icon itself runs a server action (To-do, CRM): its Odoo page is offered once the app has been opened from its icon. When several menus run the same action (CRM's "My Pipeline" and "Configuration"), they lead to the same page: the gear menu recognises the choice already made, otherwise it offers the app itself, otherwise a menu with no sub-menus. Until that menu has been used in the session (a direct address, a reload), the page does not offer it; pick it in "My start pages" instead. No view type is stored, since the server action decides its own views.

## How it works

Odoo opens an app through `menuService.selectMenu(app)`, on the action of its first sub-menu. The module acts there and nowhere else.

**Odoo's menus are never rewritten.** Choosing on the server (`load_web_menus`) would serve a stale menu: the browser caches the menus under a hash that ignores the active company and these choices. And rewriting an app's `actionID` or `actionPath` breaks whatever finds an app by its action: sharing a receipt to Expenses (the share target looks for `actionPath === "expenses"`), or matching a direct address to its app.

The browser asks `bf.startpage.bf_resolve()` once per page load, in the active company, **without delaying start-up**: only opening an app waits for the answer, for 1.5 seconds at most. Late or failed, the app opens where Odoo opens it: a start page never keeps an app from opening.

A choice that no longer holds (a menu taken away from the user by their groups or by a module's blacklist, archived, an action deleted, a module uninstalled) is skipped without an error, and the next one in the order applies. A view type the action does not offer is ignored. Visibility is read from `load_menus`, i.e. what the web client shows the user.

## Access rights

| | Read | Write |
|---|---|---|
| Employee | their own choices | their own choices |
| Administrator | everything | everything, company defaults included |

An employee sees neither other people's choices nor the company defaults: their start page is computed on the server. An employee cannot turn one of their own rows into a company default or into someone else's choice.

## Languages

Labels and messages are written in English in the source; the French ships in `i18n/fr_CA.po`.

## Requirements

- Odoo 18.0 (Community or Enterprise)
- Module: `web`

## Installation

1. Copy the `bf_startpage` directory into your Odoo addons path.
2. Install the module:
   ```bash
   odoo -d YOUR_DATABASE -i bf_startpage --stop-after-init
   ```
3. Hard-refresh your browser (`Ctrl+Shift+R`).

## Changelog

- **18.0.1.0.1**: the gear menu also offers "Open here" on a page opened by a menu that runs a server action, such as Project's "My Tasks", or by the icon of an app that runs one, such as To-do and CRM.
- **18.0.1.0.0**: first release. A start page per app (menu and view type), a default per company, each user's choice on top, set from the gear menu and reviewed in My Preferences.

## Licence

LGPL-3, see `LICENSE`.
