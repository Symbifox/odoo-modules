{
    "name": "Blog Announcements",
    "summary": "Announce each new blog post once, by email, to consenting "
               "contacts and to the subscribers of a mailing list",
    "version": "18.0.1.0.0",
    "category": "Website/Website",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",
    "application": False,
    "installable": True,
    "description": """
Blog Announcements
==================

When a post of a configured blog goes live, it is announced once by email:

* to every contact holding a granted consent for a configured privacy purpose,
  with a link to that consent (to withdraw it);
* to the active subscribers of configured mailing lists, through a mass
  mailing (traces, opt-out, blacklist and unsubscribe link handled by Odoo),
  excluding the addresses already reached through a consent.

A post is announced when it becomes visible on the website: a post published
with a future date is announced at that date. The announcement is recorded on
the post, so unpublishing, republishing or editing it never sends it again.

The module does nothing until it is configured (see README).
""",
    "depends": ["website_blog", "mass_mailing", "privacy_consent"],
    "data": [
        "data/ir_cron.xml",
        "views/blog_post_views.xml",
    ],
    "post_init_hook": "post_init_hook",
    "uninstall_hook": "uninstall_hook",
}
