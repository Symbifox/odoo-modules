{
    "name": "Insurance coverage",
    # 18.0.1.2.1: fr_CA.po traduit le nom et le résumé du module dans
    #   Apps (ir.module.module, identifiant base.module_bf_insurance).
    # 18.0.1.2.2: le bouton qui démarre une sous-traitance devient « Start work »
    #   (« Démarrer ») : il partageait le msgid « Start » (« Début ») des dates.
    #   Les filtres des sinistres deviennent « Open claims » / « Closed claims »
    #   (« Sinistres ouverts / fermés ») : ils partageaient « Closed » avec l'état
    #   d'un contrat.
    "version": "18.0.1.2.2",
    "category": "Productivity",
    "summary": "The company's insurance policies and bonds with their expiry, "
    "renewal reminders, retroactive-date gaps, endorsements and claims, "
    "checked against what its line of business usually requires",
    "description": """
Insurance coverage
==================

A small business holds a handful of policies, each with its own insurer, broker,
limits and expiry date, usually in a folder nobody opens until a client asks for
a certificate or a policy has already lapsed. This module keeps them as records.

- **Policies and bonds**: insurer, broker, number, period, premium, limits per
  occurrence and in the aggregate, deductibles. A licence bond (for instance the
  one a contractor's licence requires) is tracked like a policy.
- **Renewal reminders**: an activity for the person in charge a set number of
  days before the end of the period (90 by default), and the policy shows as
  expired the day after.
- **Renewal chain**: renewing copies the policy, its coverages and endorsements
  into a draft linked to the previous one.
- **Claims-made policies**: the retroactive date is kept, and the module warns
  when a renewal moves it forward, leaves a gap between two periods, or switches
  to an occurrence policy without extended reporting.
- **Endorsements**: additional insured, primary and non-contributory, waiver of
  subrogation.
- **Claims**: losses reported under a policy, kept in a restricted group because
  a claim often names an injured person, and summed up for the renewal meeting
  with the broker.
- **Line of business**: four starter profiles (construction, professional
  services, retail and food service, non-profit) propose the coverages each one
  usually needs. The company picks its own, and the overview shows what is in
  force, expiring or missing. Everything that differs by sector is data, not
  code.
""",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",  # Business Source License 1.1, see LICENSE
    "depends": ["mail"],
    "data": [
        "security/bf_insurance_security.xml",
        "security/ir.model.access.csv",
        "data/bf_insurance_sector_data.xml",
        "data/bf_insurance_coverage_type_data.xml",
        "data/bf_insurance_requirement_data.xml",
        "data/ir_sequence_data.xml",
        "data/ir_cron_data.xml",
        "views/coverage_type_views.xml",
        "views/sector_views.xml",
        "views/policy_views.xml",
        "views/claim_views.xml",
        "views/requirement_views.xml",
        "views/certificate_views.xml",
        "views/certificate_issued_views.xml",
        "views/subcontract_views.xml",
        "views/res_partner_views.xml",
        "views/company_setup_views.xml",
        "views/menus.xml",
    ],
    "installable": True,
    "application": True,
}
