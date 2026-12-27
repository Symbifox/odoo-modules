# Documents: acknowledgement portal (`bf_document_portal`)

A portal page where the recipient of a distributed document (a policy, a
procedure, a client document from `project_knowledge_matrix`) reads it and
clicks **"I acknowledge receipt"**, with or without an account, instead of
someone recording it for them in the back office.

## Access

The recipient is not necessarily a portal user: internal policies go to
employees, client documents to contacts. The module follows Odoo's standard
portal pattern (the one invoices use):

* `project.document.distribution` inherits `portal.mixin` (access token);
* `/my/documents/<id>` opens for a logged-in recipient, or for anyone holding
  the tokenised link `?access_token=…`, with no login in that case;
* `/my/documents` lists the distributions addressed to the logged-in user, to
  their contact, or to their contact's company. Each link carries its token,
  so a portal user, who has no ORM rights on distributions, can open them.

No ORM right is granted to the portal group: the controller is the only door.
It checks access (login or token) and then reads with elevated rights; the
templates only receive whitelisted dictionaries, never the record.

## Who may acknowledge

The holder of the link (token), or the recipient themselves. **An employee who
can merely read the distribution cannot acknowledge for a colleague**:
acknowledging on someone's behalf is a back-office action, where it shows.
The acknowledgement form carries the token the request came with, never the
record's own: a colleague who opens the page through their read right gets no
token to replay. (The document group can still write distributions in the
back office; that is the visible way, and the portal adds nothing to it.)
Acknowledgement happens once (`pending` to `acknowledged`), stamps the date and
the recipient, and is logged in the chatter. An acknowledged, superseded or
recalled distribution no longer offers the button.

## What text is served

The **distributed version**, under its number: never "the document as it is
today". A body written in Odoo is rendered for that version
(`project_knowledge_matrix.report_document_version_body`): from its frozen
snapshot when it has one; without a snapshot, only while it is still the
released version and no other version is in preparation (the live body is
then its own). Otherwise the body is not served. An attached file is served
as is.

* A **recalled** distribution serves nothing: neither the body nor the file.
* The written body of a version still **in preparation** (draft, review,
  approved) is the live draft and is never served; its attached file, frozen,
  still is.

## Requirements

`project_knowledge_matrix`, `portal`.

## Languages

The module is written in French, the language of its recipients; there is
nothing to translate into `fr_CA`.

## Tests

```
odoo -d <db> -i bf_document_portal --test-enable --test-tags /bf_document_portal --stop-after-init
```

Written negative first: a colleague who reads the distribution does not
acknowledge for its recipient (through the real HTTP route), nor with a
token taken from the page, a recalled distribution serves nothing, a version
in preparation serves no body, and a released version without a snapshot does
not serve the next version's draft.

## History

### 18.0.1.1.0

Up to 18.0.1.0.2, any internal user allowed to read a distribution (the
document group reads every distribution of a document without a project) could
acknowledge it through the portal, and the acknowledgement was recorded in the
recipient's name. The portal also served the document's current body rather
than the distributed version, kept serving a recalled distribution, and its
list sent portal users back to `/my`. All fixed, with tests.

## Licence

LGPL-3, see `LICENSE`.
