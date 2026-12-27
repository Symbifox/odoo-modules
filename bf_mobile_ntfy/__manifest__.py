{
    "name": "Symbifox Mobile ntfy accounts",
    "summary": "One read-only ntfy account per paired phone, so Symbifox Mobile "
               "receives its notifications without a third-party push app",
    # 18.0.1.0.0 : Symbifox Mobile devient son propre distributeur
    #   UnifiedPush quand le téléphone n'en a aucun. Chaque appareil apparié
    #   demande ici un compte ntfy à lui, en lecture seule sur un seul sujet,
    #   par l'intermédiaire de comptes (push-ntfy-provisioner) : Odoo n'a jamais
    #   le compte admin de ntfy. Le compte part avec l'appareil (déconnexion,
    #   archivage, suppression) et un cron quotidien retire les orphelins.
    "version": "18.0.1.0.0",
    "category": "Tools",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",
    "installable": True,
    "application": False,
    "depends": ["bf_sms_archive"],
    "external_dependencies": {"python": ["requests"]},
    "data": ["data/ir_cron.xml"],
}
