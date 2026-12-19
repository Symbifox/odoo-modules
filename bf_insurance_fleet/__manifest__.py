{
    "name": "Insurance coverage: fleet",
    # 18.0.1.0.1: fr_CA.po traduit le nom et le résumé du module dans
    #   Apps (ir.module.module, identifiant base.module_bf_insurance_fleet).
    "version": "18.0.1.0.1",
    "category": "Human Resources/Fleet",
    "summary": "Which automobile policy covers each vehicle, and the vehicles "
    "on the road that none covers",
    "description": """
Insurance coverage: fleet
=========================

Bridge between Insurance coverage and Fleet. Install it where both are
installed.

- An automobile policy lists the vehicles it covers, or covers the whole fleet.
- Each vehicle shows whether a policy in force covers it, and until when.
- A vehicle on the road that no policy covers gets an activity for the person
  in charge of insurance, closed as soon as a policy covers it.
""",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",  # Business Source License 1.1, see LICENSE
    "depends": ["bf_insurance", "fleet"],
    "data": [
        "data/bf_insurance_fleet_data.xml",
        "views/views.xml",
    ],
    "installable": True,
    "auto_install": False,
}
