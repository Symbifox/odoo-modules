{
    'name': 'Banque d\'heures',
    # 18.0.1.17.1: source passée à l'anglais (le français vit dans fr_CA.po) ; courriels, classeur et PDF dans la langue du lecteur ; l'étape d'accueil « Configurer » ouvre la liste des banques.
    # 18.0.1.17.2: l'enveloppe des courriels échappe ce qu'elle lit sur la société (nom, courriel, téléphone, site, couleurs).
    # 18.0.1.17.3: le site et les liens légaux n'entrent dans les courriels que s'ils sont http(s), les couleurs que si elles sont hexadécimales.
    # 18.0.1.18.1: les courriels (gabarit « Hour bank: report », et l'enveloppe du rapport planifié, de l'assistant et de l'alerte de palier) ne dessinent plus leur propre coquille : bf_onboarding_base.bf_mail_layout les habille. La migration (end-) découpe le gabarit en base, toutes langues ; le catalogue suit.
    # 18.0.1.18.2: l'onglet « À facturer » du classeur liste les heures que les crédits ne couvrent pas encore, les plus anciennes couvertes d'abord (comme l'assistant de facture, brouillons en moins), et non plus celles d'avant la première facture. Le solde cumulatif de chaque ligne et le solde restant de l'en-tête (PDF, portail) sont arrondis à 2 décimales et n'affichent plus « −0,00 ».
    # 18.0.1.19.0: plusieurs banques par client : nom modifiable, et un lien facture → banque
    #   (`account.move.hour_bank_id`) posé seul quand une seule banque du client la compterait, par « Générer la
    #   facture », ou à la main ; une facture liée ne crédite que sa banque. Conditions de paiement
    #   sur la banque, reprises par l'assistant. Liste : nom, mode de facturation, solde en couleur ;
    #   filtres et regroupement par mode. Une note de crédit retire les heures de la facture qu'elle
    #   extourne. Paliers « Heures non facturées » et « % du budget » mesurés sur le reste non couvert
    #   (premier entré, premier couvert). Totaux des sommaires et solde arrondis, sans « −0,00 ».
    # 18.0.1.20.0: le taux horaire vit sur la fiche du client (`res.partner.bf_hourly_rate`),
    #   et nulle part ailleurs. La banque le montre et l'écrit là ; une ligne de facture
    #   neuve sur un produit d'heures le propose au lieu du prix catalogue (une facture
    #   directe ignore les listes de prix d'Odoo). La migration verse le taux des banques
    #   sur les fiches. Les devis suivent avec le module pont `bf_hour_bank_sale`.
    'version': '18.0.1.20.0',
    'category': 'Services/Project',
    'summary': 'Suivi automatisé des banques d\'heures client',
    'description': """
Banque d'heures
===============

Suivi automatisé des banques d'heures pour les clients en mode forfaitaire.

Fonctionnalités:
-----------------
* Configuration par client (projets, produits de facturation)
* Calcul automatique du solde (débits feuilles de temps, crédits factures)
* Génération de rapports PDF et Excel
* Envoi par courriel avec pièces jointes
* Facture brouillon générée depuis la banque (heures non couvertes ou tranche prépayée)
* Sommaire par projet et synthèse mensuelle
    """,
    'author': 'Les services de consultation Blue Fox, Inc.',
    'website': 'https://symbifox.com',
    'license': 'Other proprietary',
    'depends': ['project', 'account', 'hr_timesheet', 'mail', 'portal', 'bf_onboarding_base'],
    'external_dependencies': {
        'python': ['openpyxl'],
    },
    'data': [
        # Security first
        'security/hour_bank_security.xml',
        'security/ir.model.access.csv',
        'security/bf_wizard_owner_rules.xml',
        # Reports
        'report/hour_bank_paperformat.xml',
        'report/hour_bank_report_templates.xml',
        # Data
        'data/hour_bank_mail_template.xml',
        'data/hour_bank_cron.xml',
        'data/bf_onboarding.xml',
        # Wizards
        'wizard/hour_bank_send_wizard_views.xml',
        'wizard/hour_bank_invoice_wizard_views.xml',
        # Views
        'views/hour_bank_client_views.xml',
        'views/hour_bank_threshold_views.xml',
        'views/hour_bank_portal_templates.xml',
        'views/menu_views.xml',
        'views/account_move_views.xml',
        'views/res_partner_views.xml',
    ],
    'installable': True,
    'application': True,
    'auto_install': False,
}
