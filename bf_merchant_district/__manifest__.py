# -*- coding: utf-8 -*-
{
    "name": "Merchant district",
    "summary": "The premises of a commercial district, who occupies them, the levy the city "
               "collects for the association, and the city's lists checked against the register",
    # 18.0.1.0.1: fr_CA.po traduit le nom et le résumé du module dans
    #   Apps (ir.module.module, identifiant base.module_bf_merchant_district).
    "version": "18.0.1.0.1",
    "category": "Services/Merchant district",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    # "Other proprietary" is the value Odoo's manifest schema offers to say BUSL-1.1: it has
    # no BUSL value. The LICENSE file governs, not this line.
    "license": "Other proprietary",
    "application": True,
    "installable": True,
    "description": """
Merchant district
=================

A merchants' association of a commercial street, in Quebec a *société de développement
commercial* (SDC), is not a voluntary association. Every business establishment in the
district is a member by law, one vote per establishment, and the city, not the
association, bills and collects the levy, then hands the association the money and the
list of who paid.

This module keeps what such an association has to know and nobody hands it: the
premises of the district, who occupies each of them and since when, which ones are
vacant, and the city's lists checked against that register.

Features
--------
* Districts, each with its company, its legal framework and the first day of its
  fiscal year (the levy is charged to whoever occupies the premises that day).
* Assessment units (the building on the city's roll): roll number, owner,
  non-residential value and total floor area of its premises.
* Premises: the unit inside the building, its floor and its floor area. A premises
  outlives its occupants.
* Occupations: who occupies the premises, under which trade name, in which commercial
  category, from when to when. Two occupations of one premises never overlap; a change
  of occupant closes the previous occupation the day before the new one starts.
* Vacancy and turnover: vacant premises and since when, vacancy rate, occupations
  started in the last twelve months, mix of commercial categories.
* Levy years: the by-law, the budget adopted by the assembly, the rates per floor,
  the floor and the ceiling. A simulation computes what each establishment occupied on
  the reference date would pay, and names every establishment whose data is missing
  instead of counting it as zero.
* City lists: the billing list and the list of payers, imported from CSV or XLSX with
  French or English headers, matched to the register by roll number, then by address.
  A match the module infers is labelled as such; an ambiguous line is left to a person.
* Gaps to work through: a city line matching no premises, an occupied premises the
  city did not bill, a name that differs, an amount off the simulation by more than the
  tolerance, a billed establishment that has not paid.

The module never bills anyone: the city does.
""",
    "depends": ["contacts", "mail"],
    "data": [
        "security/bf_merchant_district_security.xml",
        "security/ir.model.access.csv",
        "data/bf_merchant_category_data.xml",
        "views/district_views.xml",
        "views/building_views.xml",
        "views/premises_views.xml",
        "views/occupation_views.xml",
        "views/category_views.xml",
        "views/levy_views.xml",
        "views/city_list_views.xml",
        "wizard/occupation_change_views.xml",
        "views/bf_merchant_district_menus.xml",
    ],
}
