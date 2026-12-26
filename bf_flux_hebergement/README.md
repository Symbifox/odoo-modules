# RSS Feeds: exposure to our stack (`bf_flux_hebergement`)

Crosses every retained feed item with the software tracked in Hosting
(`hosting_management`) and the services actually running, then compares the
installed version with what the text says is affected.

- **The software named.** Name, Docker image, and the extra names declared on
  the software's "Watch" tab (what it embeds: nginx for Nginx Proxy Manager,
  postgresql for Odoo). Software marked "out of the watch" is never matched.
- **Neighbouring products.** Another product can carry our name in its own
  (NGINX Unit for nginx, ONLYOFFICE Workspace for ONLYOFFICE Docs) or ship it
  (Zimbra and its OnlyOffice package). Listed on the same tab, their names are
  removed from the text before ours is looked for: if ours is gone, the item
  is not about us; if it still appears elsewhere, the software is at most
  "possible", never "affected", and the detail line names the neighbour.
  A title that names only the neighbour ("NGINX Gateway Fabric
  Vulnerability") makes the item off-stack when the text only names one of our
  components (the nginx it embeds), never when it names our software itself.
- **The version.** Bounds read in the text ("before 6.1.14", "through 2.6.0",
  "fixed in", "jusqu'à") against each running service's installed version,
  branch by branch.
- **Five levels:** affected, possible (cannot tell), fixed, removed (no running
  service left), off-stack. The detail line says which versions on how many services.
- **The AI judge reads it.** Exposure is set before the AI judgement and sent
  with the item. Without an exposure, the judge does not assume the item hits
  our stack: the inventory does not list everything, and the list's own
  instructions prevail (Docker, for example).
- **Re-read at delivery.** A delivery category that uses the stack re-reads the
  exposure of what it sends.

- **Embedded components, by their own version.** A software found through
  an extra name (nginx inside the proxy, PostgreSQL under Odoo) is judged on
  the version of that component, read in the running container, not on the
  host software's version. Readings older than three days decide nothing,
  and a bound from another major branch is ignored (a psqlODBC advisory is not
  about PostgreSQL 15). The readings come from a collector you run on the
  Docker host (not shipped in this repository): it asks
  `hosting.service._flux_a_relever(host)` which containers to read, runs version
  commands only inside them, and hands `{service id: {name: version}}` to
  `hosting.service._flux_poser_composants()`. Without readings, a match made
  through an embedded component stays "possible".
- **Release notes are not advisories.** An item whose sources are all GitHub
  release feeds gets no version bounds: "upgrade to 34.0.6" there is news,
  not exposure.
- **An alert as soon as it affects us**, list by list (off by default): an
  affected item goes out right away, even when the list does not alert
  otherwise, only to alert recipients who manage Hosting, once per person and
  per item or CVE. The AI judge keeps a veto: set aside or scored under 50,
  nothing goes out (the item follows the list's threshold for the digest).
- **Fixed on our side.** A backported fix does not show in a version string
  (a proxy carrying nginx 1.31.9's fixes on an OpenResty that still reports
  1.31.8.1). A Hosting manager marks the item "Fixed on our side" with a
  reason. The decision holds for the CVE (the distributions' notices too),
  for every list and every re-read, until reopened, or until a service that
  was not exposed when it was taken becomes exposed. Neither the reason nor
  the person is sent to the AI judge.
- **A subject that counts**: "Threat Matrix: 1 affected, 5 possible (25
  items)", or "nothing affects us".
- **An update task in one click** from an affected or possible item, in the
  project set in the system parameter `bf_flux_hebergement.projet_taches_id`:
  the software and CVE in the name, the fixed version read in the advisory,
  the exposed services, the client when there is only one.
- **One line per CVE** heads each group with its most exposed notice, and does
  not merge in the per-client view.

Delivery blocks: threat matrix (urgency × exposure), named-stack table,
outdated versions and end of life. Starter categories: Threat Matrix (twice a
day), Stack bulletin, Per-client view (internal), What's new and end of life in
our stack. List template: Released versions of our stack, built from the GitHub
repositories of the software in service.

## Version bounds read from advisories (18.0.1.3.1)

The French wording of the Canadian Centre for Cyber Security bulletins, « Versions antérieures à la version X », is now read as an upper bound, so those advisories no longer stay "possible" for a fixed version. A bound written as a list (« aux versions A, B et C ») is never read from its first item alone: until the whole list is understood, the verdict stays "possible" rather than "fixed". This holds in English and in French, whether the list follows "before", "prior to", "fixed in" or "up to".

## Requirements

- `bf_flux_ia` and `hosting_management`, both in this repository (installs on
  its own once both are present).
- An update task needs the project id in the system parameter
  `bf_flux_hebergement.projet_taches_id`.

## Licence

Business Source License 1.1 (see `LICENSE`).
