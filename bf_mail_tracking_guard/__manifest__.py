# -*- coding: utf-8 -*-
{
    "name": "Garde RPC de mail_tracking",
    "summary": "Ferme au RPC les trois méthodes publiques de mail_tracking "
               "qui écrivent en sudo (send_email, smtp_error, event_create)",
    "description": """
Surcouche mince du module OCA mail_tracking : ses trois
méthodes publiques `ir.mail_server.send_email`, `mail.tracking.email.smtp_error`
et `mail.tracking.email.event_create` écrivaient en sudo et restaient appelables
par RPC — un en-tête « X-Odoo-MailTracking-ID » forgé suffisait à poser
`email_bounced` sur des partenaires arbitraires. Les appels légitimes sont tous
en processus (l'envoi lui-même, et le contrôleur public à jeton), jamais par
call_kw : `@api.private` ne retire donc rien à personne.

À retirer le jour où le correctif est accepté en amont (PR OCA).
""",
    "version": "18.0.1.0.0",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "AGPL-3",
    "category": "Hidden",
    "depends": ["mail_tracking"],
    "auto_install": True,
    "installable": True,
}
