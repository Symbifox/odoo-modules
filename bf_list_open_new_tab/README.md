# Open a List Row in a New Tab

In an Odoo 18 list view, a row always opens its record in the current tab. The
row is not a link: **Ctrl+click** opens the record in the same place as a plain
click, and **middle-click** does nothing.

This module gives list rows the behaviour of a link on the web.

## What it does

| Gesture | Effect |
|---|---|
| Click | unchanged: the record opens in the current tab |
| Ctrl+click (Cmd+click on Mac) | the record opens in a new tab, the list stays put |
| Middle-click (wheel) | same; Windows' auto-scroll does not start |
| Ctrl+Shift+click, Ctrl+Alt+click | unchanged: Odoo's own behaviour |

The current tab does not move: the list keeps its search, filters, grouping and
page.

The address opened is **the one Odoo pushes to the address bar** when the record
is opened with a plain click (`/odoo/action-12/45`, or
`/odoo/action-3/7/action-12/45` under a smart button): same action, same form
view. The new tab loads as after a page reload: its breadcrumb leads back to the
action's first view, and there is no pager.

When the user has access to several companies, the companies of the current tab
travel in the address (`?cids=1-3`): the company cookie is shared between tabs,
and another tab may have changed it in the meantime. In return the new tab
rewrites that cookie with those companies, so a reload in a third tab picks them
up (Odoo does the same when a tab is reloaded).

## Lists whose rows call a method

Some lists do not open the row's own record: `action="…" type="object"` on
`<list>` calls a method, which returns the window to open. **My Activities** is
one: a row opens the **related document** (the task, the contact…), not the
activity.

There, Ctrl+click and middle-click open in a new tab what the method would open.
The tab opens during the gesture (otherwise the browser may block it), then
receives its address once the server has answered. If the answer cannot be
reopened from an address (a dialog, no record), the tab closes again.

⚠️ This applies only to the methods listed in `METHODES_SANS_EFFET` (today
`mail.activity.action_open_document`), which are known to only read. An
arbitrary object button may write: calling it on Ctrl+click would apply its
effect on top of opening the tab. Every other list with `action=` keeps Odoo's
behaviour.

## Where the module does nothing

It leaves the click to Odoo wherever a row does not lead to a record that an
address can reopen:

- inline-editable lists (`editable=`);
- the **checked** row of a multi-edit list (`multi_edit=`), which Odoo switches
  to edit mode; unchecked rows open in a tab as anywhere else;
- sub-lists inside a form (order lines and the like);
- lists inside a dialog ("Search More…");
- lists embedded in a client action (dashboards);
- lists with `action=` whose method is not on the allow-list, and `no_open`;
- actions **without a form view** (Journal Items…): a plain click
  opens nothing there, so a tab would only show a copy of the list;
- actions **without an id** (built in code): their address would carry neither
  their context nor their view;
- views whose controller **overrides `openRecord`**: the click means something
  else there (Discuss for the chat history, the event attendees list, the email
  preview pane) and they keep it; likewise a renderer that overrides
  `onCellClicked` (the Apps list);
- rows built without a real record (negative id);
- sample data of an empty list;
- checkboxes, buttons, links, the drag handle and the "open" button of a row.
  A link inside a cell (email, URL) keeps the browser's native behaviour.

## What is left to the browser

The tab is opened with `window.open(…, "_blank", "noopener")` during the user's
gesture, so no popup blocker stops it. Whether it opens **in the background or
in the foreground** depends on the browser and its settings, as for a link.

On a phone there is neither Ctrl nor a middle button: the module changes
nothing there.

## Requirements

- Odoo 18.0
- `web` only. Pure web-client module: no model, no data, no Python dependency.

## Tests

23 hoot tests (`static/tests/list_open_new_tab.test.js`), run by
`tests/test_hoot.py`. That wrapper needs Chrome and `websocket-client`, and is
skipped without them: run `/web/tests?filter="@bf_list_open_new_tab/"` in a
browser instead. The main test compares the address opened by Ctrl+click with
the one a plain click then pushes on the same row.

## Licence

LGPL-3. © Les services de consultation Blue Fox, Inc.
