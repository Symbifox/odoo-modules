# Secure transfer: mailbox bridge (`bf_securetransfer_email`)

Lets the internal recipient of a secure transfer open it from their own email
record in Odoo, without the masked link ever being put back in clear.

## Why

Right after sending, a transfer's token is replaced by `jeton-masque` in the
transfer's tracking messages (whether or not a recipient code is required):
anyone able to read the transfer would otherwise have read it there. The
recipient's `bf.email` record is built from that same message (the IMAP copy
merges into it, same Message-Id), so the internal recipient could no longer
download from their own Odoo mailbox.

## What the bridge does

1. **At render time only.** On a record whose message belongs to a transfer,
   and for the one reader entitled to it, each masked link leads to
   `/securetransfer/courriel/<record>`. The stored body, a reply, a forward of the
   email and the `.eml` attachment stay masked: a relayed email never carries a
   link that opens anything.
2. **The route re-checks, logs, then redirects** to the real link. The public page
   then applies its own barriers (password, expiry, agreement). No token is copied
   into the database.

## Who is entitled

The owner of the record, an internal user, when their **Odoo login** is among the
transfer's recipients. **Never the sender**: they keep no full copy of the
recipient's link, and the receipt they get no longer carries it. The login,
because it is the one address the user cannot rewrite themselves: their
preferences email, their IMAP account's login and aliases, and the fields of their
contact can all be changed over RPC. A user whose login is not an email address
keeps the record masked.

* ⚠️ **Never `create_uid`.** A transfer created as superuser on behalf of someone
  else (a document request started for a colleague) carries the uid of whoever
  started it, not of whoever received the link.
* ⚠️ **Refused under impersonation** (`bf_impersonate`): the request is replayed
  in a rolled-back transaction there, so the log entry would be cancelled while
  the redirect still went out. Also refused for a transfer the public page would
  call unavailable. Every refusal is the same 404, so it does not tell whether a
  record or a transfer exists.
* ⚠️ **A cross-site navigation** (`Sec-Fetch-Site`, including the return from an
  SSO login) gets a one-button page and nothing is logged; the click from that
  page is same-origin.
* **The log keeps its vocabulary.** The opening is logged as `link_revealed`, with
  a note saying who opened it and from where. The log is append-only and its
  vocabulary lives in the base module: a `selection_add` from a bridge would make
  it impossible to uninstall.

## Requirements

`bf_securetransfer`, `bf_email_management`.

## Languages

The source strings are French: the module reads in French as shipped.

## Licence

Business Source License 1.1, see `LICENSE`.
