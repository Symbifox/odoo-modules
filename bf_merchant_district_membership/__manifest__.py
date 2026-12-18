{
    "name": "Merchant district membership",
    "summary": "One membership and one vote per establishment of a merchant district, paid "
               "as the city's list of payers says.",
    # 18.0.1.0.2: fr_CA.po traduit le nom et le résumé du module dans
    #   Apps (ir.module.module, identifiant base.module_bf_merchant_district_membership).
    "version": "18.0.1.0.2",
    "category": "Membership",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",
    "depends": ["bf_merchant_district", "bf_membership_assembly"],
    "data": [
        "security/bf_merchant_district_membership_security.xml",
        "security/ir.model.access.csv",
        "views/district_views.xml",
        "views/levy_views.xml",
        "views/city_list_views.xml",
        "views/occupation_views.xml",
        "views/membership_views.xml",
        "views/voter_views.xml",
    ],
    "installable": True,
    "application": False,
}
