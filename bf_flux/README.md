# RSS Feeds (`bf_flux`)

RSS and Atom feeds, polled, de-duplicated and sorted by rules, then delivered
by department or by project, in Discuss and by email.

## The problem

A feed only keeps its latest items, and there is no public archive to catch up
from: whatever leaves the window between two polls is lost. And a keyword list
alone is not enough to sort a general feed. The terms that matter also show up
in quarterly earnings calls from issuers in the right industry.

## What it does

- **Each source is polled at its own pace.** Rate limiting (429), a temporary
  refusal (403, 408, 425), a 5xx and timeouts are transient and retried soon;
  any other 4xx, and content that is not a feed, is permanent. After six
  consecutive failures the source posts a warning and schedules an activity,
  once: "retried next time" must not last for weeks unnoticed.
- **Only `http(s)` links enter**, and full-text fetching refuses any address
  that resolves to a private, loopback, link-local or reserved network,
  redirects included: an item's link comes from outside.
- **An item enters once**, by its stable identifier (`dc:identifier`, then
  `guid`/`id`, then the normalised link), never by title. The same release
  received through two feeds is one item attached to both sources.
- **The working language wins.** When an item exists in two languages under the
  same identifier, the source's preferred language replaces the other, even when
  it arrives later.
- **Full text on demand**, for items a list has retained only. "Text language"
  records the language of what was actually fetched, not of what was requested.
- **A list sorts by rules, in order:** exclusions discard; one industry term is
  enough; a specialised issuer is enough on its own; a dual-line issuer is only
  noted when an industry term is already present. The reason is written on each
  retained item. Plain lines are matched case- and accent-insensitively; lines
  starting with `re:` are regular expressions, matched as written.
- **Subscriptions follow departments and projects.** Members are computed:
  employees of the departments (sub-departments included) and internal followers
  of the projects. Anyone can unsubscribe from a list without leaving their team.
- **Delivery in Discuss and by email.** One channel per list, kept in line with
  its members, and a daily or weekly email digest, or none.
  A person who joins a list's channel joins it muted (18.0.1.5.0): thousands of
  items a quarter would bury colleagues' conversations in the Discuss sidebar.
  Members already in place are not touched, and anyone can unmute.
- **Post an item to a project's thread** in one step.
- **A reader, "To read"**: one card per item (image, source, date, title,
  summary). Read state is per person. Opening an item — in Odoo, from Discuss
  or from the digest, all of which go through `/flux/lire/<id>`, which marks it
  read then redirects to the article — takes it off the list, as does "Mark as
  read" on one card or on a selection. The digest leaves out what the person
  already read.
- **Named subscribers**, besides departments and projects.
- **Watched topics.** A name to watch (your company, a brand, a client) keeps
  its own Google News search, one per language, polled every 30 minutes. The
  name is also looked for in everything the other sources bring in. Only the
  exact name retains an item, never a search result that lacks it, and only
  when published within seven days: a search also returns old articles. A
  search's first poll is a backlog, retained but neither delivered nor alerted.
- **Topics proposed from active clients**, one per client with an active
  project, searched only once validated: an ambiguous name watched without
  exclusions fills the list with namesakes.
- **Polling interval in minutes**, 15 at the least, which is the polling step.
  Watched topics' lists come first in the email digest.

- **Delivery categories.** Each person chooses, list by list, a category and a
  frequency: twice a day at two fixed hours in their own time zone, daily,
  weekly, or none. One email goes out per person and category, assembled from
  reusable blocks (header, greeting, summary, "read first", cards by group,
  titles only, footer). With no category, the "Simple digest" keeps the
  former subject and content. A twice-daily slot wakes the sender at the hour
  itself instead of waiting for the hourly run. An item retained by two lists
  of the same category is one card, unless the category groups by list.
- **One line per CVE.** In a category that asks for it, the vendor's advisory
  and the distributions' notices for the same CVE become one card, with "Also
  at: …" underneath. A notice citing more than three CVEs (a monthly bulletin)
  is never merged.
- **List templates.** A template carries sources (name, address, full text or
  not), terms, exclusions, watched topics with their nature, and the suggested
  category. "Create the list" builds it once; pressed again, it completes the
  existing list without duplicating anything. Sources already known in the
  company are reused. Starter templates: Mentions of us (your company's name),
  Tech news in French.

## What it does not do

- It does not judge relevance beyond rules. AI scoring belongs in a bridge
  module, so this one installs without a language model.
- It does not publish feeds: the Odoo blog already does.

## Extension points

- `bf.flux.retenue._flux_juger()`: judge what passed the rules (AI bridge).
- `bf.flux.sujet.description`: who a watched topic is and which namesakes to
  ignore, read by the AI bridge.
- `bf.flux.element._flux_nettoyer_texte()`: strip a site's page template.
- `bf.flux.categorie._flux_priorite_fusion()`: which notice heads a CVE group.
- `bf.flux.modele._flux_sources_calculees()`: sources computed by a template's
  generator rather than listed.

## Wizards are owner-scoped

Each wizard of this module carries a global record rule,
`[('create_uid', '=', user.id)]`, on read, write, create and unlink:

- `bf.flux.poser.projet`
- `bf.flux.apercu` (a category's preview, reserved to the flux managers; it
  can carry the stack's exposure)

A transient model is a real table, and Odoo 18 does not restrict it to its
creator on its own: without the rule, any internal user could read a
colleague's wizard until the autovacuum cron cleared it. The rule is global,
like core's own wizard rules, so administrators do not read others' wizard
rows either. (A file uploaded in a wizard before it is saved is stored as an
attachment with `res_id` 0: Odoo lets its uploader and system administrators
read it, whatever the rule.) Tests: `tests/test_wizard_owner.py`.
