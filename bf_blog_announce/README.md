# Blog Announcements (`bf_blog_announce`)

Announces each new post of a blog **once**, by email, when it goes live on the
website.

## Who receives it

1. Every contact holding a **granted, unexpired consent** (`privacy.consent`)
   for the configured purpose. The email carries the link to that consent, so
   the person can withdraw it; sending it extends the link's validity, as
   every email carrying a consent link does.
2. The **internal copies** (configured partners), without an unsubscribe link.
3. The **active subscribers of the configured mailing lists**, through one
   mass mailing per post. Odoo handles the traces, the opt-outs, the blacklist
   and each subscriber's own unsubscribe link. Addresses already reached in
   1 or 2 are excluded, so nobody receives the post twice, and so are the
   people who withdrew or refused the consent (a list subscription never
   brings back someone who said no).

All emails use the same template (a `mail.template` on `blog.post`). Its body
receives the unsubscribe link in `ctx['unfollow_url']`, empty for the
internal copies:

```xml
<p t-if="ctx.get('unfollow_url')"><a t-att-href="ctx['unfollow_url']">Unsubscribe</a></p>
```

## When

A post is announced when it becomes visible: published **and** its publishing
date reached. Publishing wakes the cron up at that date (now, or later for a
scheduled post). A cron also runs every 15 minutes in case a wake-up was missed.

Emails are **queued**, never sent inside the publishing transaction: if the
transaction is rolled back, nothing has left.

The announcement is recorded on the post (*Announcement* group of the form),
and only the module can write it. Once recorded, unpublishing, republishing or
editing the post never sends it again. A copy of a post is a new post: it is
announced when it is published.

A post that goes live with a publishing date older than `fresh_days` (3 by
default) is recorded as *Too old to be announced* and never sent: a paused
configuration resumed, a blog added to the scope, an old post moved to an
announced blog or created back-dated.

## Configuration

System parameters, all without default. Nothing is sent until `blog_ids`
and `template_id` are set.

| Parameter | Meaning |
|---|---|
| `bf_blog_announce.blog_ids` | Blogs whose posts are announced (ids, comma separated) |
| `bf_blog_announce.website_ids` | Optional: restrict to these websites |
| `bf_blog_announce.template_id` | The email template (model `blog.post`) |
| `bf_blog_announce.purpose_id` | Privacy purpose whose granted consents receive the post |
| `bf_blog_announce.list_ids` | Mailing lists whose subscribers receive the post |
| `bf_blog_announce.copy_partner_ids` | Partners receiving an internal copy |
| `bf_blog_announce.lang` | Language of the email (default: the website's) |
| `bf_blog_announce.fresh_days` | Older posts going live are not announced (default 3) |

At installation, every post that was already announced is marked *Online
before announcements were managed here* and is never sent: posts online,
archived posts, and posts that were published once (Odoo posts a "published"
message on their blog). Drafts never published stay to be announced.

To switch from an older mechanism in one transaction (archive it, mark what
it announced, write the parameters), from an `odoo shell`:

```python
env["blog.post"]._bf_announce_activate(
    {"blog_ids": [2], "website_ids": [1], "template_id": 182, "purpose_id": 1,
     "list_ids": [7], "copy_partner_ids": [3], "lang": "fr_CA"},
    legacy_automation_ids=[4],
)
env.cr.commit()
```

Uninstalling the module gives back the automations archived this way.

## License

Business Source License 1.1, see `LICENSE`.
