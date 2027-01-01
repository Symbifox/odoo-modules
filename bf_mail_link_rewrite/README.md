# Tracked links in outgoing emails (`bf_mail_link_rewrite`)

Once an email is sent, its links are frozen in the recipient's mailbox. A
shared folder that moves, a booking page replaced by another tool, a document
sent by mistake: the email keeps pointing to the old place.

With this module, the links of outgoing emails become short links `/r/...` from
Odoo's Link Tracker. Each link of each email gets its own tracked link, so you
can:

- **change where it leads** after sending, for one email, or for every email
  that contains an address;
- **count the clicks**, per link and per email.

Redirections answer with a 302 that browsers do not cache (dependency
`bf_link_tracker_no_cache`): a change reaches people who already clicked.

## When links are tracked

Off by default. Four levels, the most precise choice wins:

1. **The message**: option *Links* in the full composer (*Default*, *Track
   links*, *Never track links*).
2. **The recipient**: field on the contact form (*Misc*). When one email goes
   to several addresses at once, a single *Never* wins.
3. **The project**: field in the project settings; applies to the project and
   its tasks.
4. **The general setting**: *Settings > Emails > Track links in outgoing
   emails*.

The quick chatter composer has no option: its messages follow levels 2 to 4.

## Links never tracked

A tracked link is stored in Odoo behind its code, readable by the sender of the
email and the administrators. A link that carries a secret is therefore never
tracked:

- **known token routes**: paths that carry a token or a key, derived from a
  sweep of the routes of every Odoo and Symbifox module (secure transfer
  `/s/...`, signature `/sign/...`, meeting page `/rencontre/...`, bookings
  `/appointment/b/...`, surveys `/survey/...`, satisfaction `/helpdesk/csat/...`,
  consents `/privacy/consent/...`, approvals, ratings, invitations, Nextcloud
  shares `/s/...` and `/index.php/s/...`, Nextcloud Talk conversations
  `/call/...` and `/index.php/call/...`, and about thirty more), on any site;
- **share links by host**: every link of `canva.link` and `we.tl` (WeTransfer);
- the path is compared **as the server routes it**: `%xx` decoded (`%2F`
  included, a double encoding too), `//` merged, `.` and `..` resolved,
  `;params` cut off a segment, `\` read as `/`, any case, with or without a
  language prefix (`/fr_CA/`, `/es_419/`): `/%73/abc`, `/x/../s/abc` or
  `/s;x=1/abc` are excluded like `/s/abc`;
- **anything that looks like a key**, in the path, the query or the fragment: a
  UUID, 16 hexadecimal characters or more, a run of 12 letters and digits or more
  that mixes case and digits like a random key, a run of 32 characters or more;
  ordinary links (blog slugs, `/guide/chapitre-x`, numeric ids,
  `/web#id=12&model=...`, YouTube videos) stay tracked;
- **secret parameter names**: token, signature, hash, password, key, code,
  session, ticket, credential... in any form (`access_token`, `accessToken`,
  `apikey`, `X-Amz-Signature`), after a `&` or a `;`; short names (`t`, `k`,
  `a`, `s`, `p`, `h`) only when their value looks like a key;
- addresses with a user or a password (`https://user:pass@host/`);
- links that act on the visit: unsubscribe, unfollow, sign up, password reset;
- `mailto:`, `tel:`, `sms:` and anchors;
- links that are already short links;
- mass mailings, which track their own links.

The codes of tracked links are 12 random characters (the core's short links have
3 or 4): they cannot be tried one after the other.

Only **our own emails** are tracked: messages and notifications written by an
internal user or by the system (templates). An incoming email relayed to a user
who gets notifications by email, or a message written by a portal user or a
contact, is never tracked.

Nor are **links written by someone else** in our emails, which would otherwise
leave under our own address (`/r/...`):

- links inside a **quoted message**: a `<blockquote>` (a reply that quotes an
  incoming email, nested quotes included), an element marked by Odoo as a quote
  (`data-o-mail-quote`), and the quote containers of Gmail (`gmail_quote`),
  Thunderbird (`moz-cite-prefix`) and Outlook (`divRplyFwdMsg`). Odoo marks
  the signature of a message the same way: links in a signature are not
  tracked either;
- links that an **incoming email of the same document** already contains (an
  email received from someone who is not an internal user), in its links or its
  text: quoted or pasted outside a quote, they stay as written. The whole
  address must match: `https://site/page` is not excluded because an incoming
  email contains `https://site/page/other`.

Links inside HTML comments, including Outlook conditional comments
(`<!--[if mso]>...<![endif]-->`), are not tracked: they leave as written.

## Changing a destination

*Discuss > Configuration > Links in sent emails > Tracked links* lists the
links of sent emails, with their clicks. *Change destination* on a line
changes that link of that email only. The sender of the email and
administrators can do it.

**The sender** is the internal user recorded on each link when the email
leaves: the user who created the message, or else an internal user of its
author (an email sent by a scheduled action, for example). It never changes
afterwards. The author shown on the message does not count: Odoo lets the
recipients of a message and the people who may edit its document change it.
An email sent by the system alone (OdooBot, a visitor on a public page) has no
sender: only administrators see and change its links.

*Change an address everywhere* (administrators) changes every tracked link that
leads to an address, in every sent email. Short links made by other means
(signatures, mass mailings) are not touched.

The new destination must be a complete `https://` address, without a user or a
password in it. This wizard is the only way to change a link of a sent email:
its destination, its code and the fields that tie it to its email and its
sender cannot be written directly, not even by an administrator or a user of
Email Marketing (who may write short links in Odoo), and no other code can be
added to it.

Every change is recorded twice:

- in the **journal**, *Discuss > Configuration > Links in sent emails > Journal
  of changed links*: one line per link changed, with the date, who made the
  change, the sender, the document, the short link, the former and the new
  address. Nobody can change or delete a line, administrators included. The
  sender of the email sees the lines of their own links, administrators see
  all;
- in a **log note** on the document of the email (the task, the ticket...): old
  address, new address, number of links, and its author and date. A change in
  every sent email leaves one note per document. The note notifies nobody.
  People who may edit the document can delete it: the journal is the trace
  that stays. An email without a document with a chatter (a password reset, for
  example) gets no note, only its journal lines.

## Who sees what

A tracked link from a sent email, its code and its clicks are visible to its
sender (as defined above, recorded when the email left) and to administrators
only. Other short links keep Odoo's access rules. The wizard that changes a
destination shows the current one only to who may change it. The journal is
visible to the sender of each link and to administrators.

**Clicks and personal information (Law 25).** As with every short link of Odoo,
a click records the date, the **IP address** and the **country** of the visitor.
Tell your recipients in your privacy policy, and keep in mind that a tracked
link in a personal email records when its recipient opened it.

## Uninstalling

Uninstalling keeps the tracked links: the links already in mailboxes keep
leading to their last destination (deleting them would make every one answer
*404*). They become ordinary short links: **every internal user can then read
them and their clicks**, as any other short link of Odoo, and their destination
can no longer be changed by their sender. Each gets a label of its own
(`<label> [mail link <id>]`), so that a mass mailing or a signature never reuses
them, and a short link made by hand for the same address is not refused. To
remove them, delete them in *Link Tracker* before or after uninstalling.

The journal of changed links is a table of this module: Odoo deletes it. Its
content is first saved in a CSV attachment,
`bf_mail_link_rewrite-journal-<date>.csv`, attached to no document and
readable by administrators only (*Settings > Technical > Attachments*). A cell
that a spreadsheet would read as a formula starts with `'`.

## Known limit: links of an email whose sending is cancelled

The tracked links of an email are created in the database transaction that
sends it. If that transaction is cancelled after a first copy left through
SMTP, its short links are cancelled with it, and the copies already delivered
answer *404*. This happens only when the sending fails in a way that cancels
the whole transaction, and Odoo then forgets the sending too:

- notifications sent right after a message (`send_after_commit`): a database
  error or a lost SMTP connection while sending a batch cancels the batch; the
  emails go back to the queue and leave again, with new links that work;
- the mail queue (scheduled action): Odoo commits after each email, so only an
  email with several copies (several recipients) can be caught between two
  copies;
- an email sent inside a user action (a template sent with *force send*) when
  that action fails afterwards: the email itself disappears from Odoo.

Creating the links in a separate transaction, committed before the email
leaves, would avoid it, but that transaction would wait on the locks of the
sending one (the message it points to is not committed yet): it is not done.

## Technical notes

- The rewrite runs in `ir.mail_server.build_email`, the last step before SMTP,
  and only for emails sent from `mail.mail`. The mail.mail is handed over by an
  internal header (`X-BF-Link-Rewrite-Mail-Id`) that `build_email` removes
  before building the message: it never reaches the recipient. The Message-Id
  is not used: it is not unique in Odoo. Modules that personalise the body
  (`_personalize_outgoing_body`, `_prepare_outgoing_list`) look for the
  original links and run before it.
- Only the `href` values of `<a>` tags change (not `data-href`, not an address
  quoted in a `title`, not a link in a comment nor in a quoted message): the
  rest of the email (layout,
  Outlook conditional comments, styles) reaches the recipient byte for byte. The
  scan stays linear on malformed HTML. The plain
  text part gets the same substitution, on whole URLs only.
- Trackers are created with a title, so Link Tracker never fetches the page
  over the network while the email is being sent.
- Each tracker carries its message (`bf_mail_message_id`) and its sender
  (`bf_mail_sender_user_id`), recorded at sending; the record rules rely on the
  sender only. The module's own writes (creation at sending, the wizard) run
  under sudo with a context key whose value is a Python object: a context sent
  by a client (JSON-RPC, XML-RPC) cannot hold it, and the key is ignored
  without sudo.
- Odoo's unicity rule
  (URL, campaign, medium, source, label) and `search_or_create` ignore these
  trackers, so a signature or a mass mailing never reuses the tracker of one
  email.
- A failure of the rewrite never blocks an email: it leaves with its links as
  written, and the error is logged.

## Requirements

- Odoo 18.0 Community: `mail`, `link_tracker`, `project`.
- `bf_link_tracker_no_cache` (this repository), so that a changed destination
  also reaches people who already clicked.

## Languages

The source is English; a French (`fr_CA`) translation ships in `i18n/`.

## Version history

- **18.0.1.0.0**: first release.

## Licence

BUSL-1.1, Change Date **2029-01-01**, Change Licence LGPL-3.0-or-later. Internal
use stays free; reselling or hosting it for a third party needs a written
agreement. See `LICENSE`.
