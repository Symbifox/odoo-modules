# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
"""Wording of the official donation receipt, in French and in English.

These strings are deliberately NOT translatable (no ``_()``, and the report
templates carry ``t-translation="off"``). The receipt is a tax document: its
French page must read the same whatever languages the database has installed,
and the English page is a version of that French receipt, never a substitute
for it. Quebec's Charter of the French Language (s. 57) requires receipts in
French; a version in another language may accompany it as long as the French
version is available on terms at least as favourable. Hence: the French page
always comes first, and an English-speaking donor also gets an English page.
"""

CRA_URL_FR = "canada.ca/organismesdebienfaisance"
CRA_URL_EN = "canada.ca/charities-giving"

RECEIPT_LABELS = {
    "fr": {
        "title": "Reçu officiel",
        "subtitle": "aux fins de l'impôt sur le revenu",
        "cancelled": "*** REÇU ANNULÉ ***",
        "registration": "N° d'enregistrement (ARC) : ",
        "receipt_no": "Reçu n°",
        "issue_date": "Date de délivrance",
        "place_of_issue": "Lieu de délivrance",
        "donation_year": "Année du don",
        "donation_date": "Date du don",
        "received_from": "Reçu de",
        "total": "Montant total du don reçu",
        "fmv": "Juste valeur marchande du bien",
        "advantage": "Valeur de l'avantage",
        "eligible": "Montant admissible du don aux fins de l'impôt",
        "property": "Description du bien : ",
        "appraiser": "Évaluateur : ",
        "signature": "Signature autorisée",
        "agency": "Agence du revenu du Canada — ",
        "footer": (
            "Reçu officiel délivré par un organisme de bienfaisance enregistré. "
            "Un organisme enregistré auprès de l'ARC est reconnu au Québec. "
            "Aucun bien ni service n'a été fourni en contrepartie de ce don, "
            "sauf indication contraire ci-dessus."
        ),
        "version_note": "",
    },
    "en": {
        "title": "Official receipt",
        "subtitle": "for income tax purposes",
        "cancelled": "*** RECEIPT CANCELLED ***",
        "registration": "Registration number (CRA): ",
        "receipt_no": "Receipt no.",
        "issue_date": "Date issued",
        "place_of_issue": "Place issued",
        "donation_year": "Year of donation",
        "donation_date": "Date of donation",
        "received_from": "Received from",
        "total": "Total amount of donation received",
        "fmv": "Fair market value of the property",
        "advantage": "Value of the advantage",
        "eligible": "Eligible amount of gift for tax purposes",
        "property": "Description of the property: ",
        "appraiser": "Appraiser: ",
        "signature": "Authorized signature",
        "agency": "Canada Revenue Agency — ",
        "footer": (
            "Official receipt issued by a registered charity. A charity "
            "registered with the CRA is recognized in Québec. No goods or "
            "services were provided in return for this donation, unless "
            "stated above."
        ),
        "version_note": (
            "English version of official receipt %s. The French version is "
            "on the first page of this document."
        ),
    },
}
