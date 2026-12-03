{
    "name": "BF Survey Export - Signature",
    # 18.0.1.0.0: the PDFs of bf_survey_export print the Signature questions
    #   of bf_survey_sign: the box to sign on the blank questionnaire, the
    #   signature itself on a response, and a warning when the recorded
    #   answers or the signature changed after signing.
    # 18.0.1.0.1: follows bf_survey_sign 18.0.1.1.0, whose status now says
    #   "missing" in the cases this module already warned about, "altered"
    #   for an image replaced before the response was sealed, and "unsealed"
    #   for a response submitted without a fingerprint. The warning about
    #   changed answers is printed only when the answers themselves changed,
    #   not for an image replaced alone; an image whose file cannot be read
    #   is said to be missing, not changed. A response not submitted yet says
    #   so even when its image was replaced (read from its state, not from
    #   the status).
    "version": "18.0.1.0.1",
    "category": "Marketing/Surveys",
    "summary": "Print the signatures of bf_survey_sign in the PDFs of bf_survey_export",
    "description": """
Bridge between bf_survey_export and bf_survey_sign, installed on its own when
both are.

- **Export answers (PDF)**, on a response: a Signature question prints the
  signature image, the signer's name and the time of signing (UTC, then local
  time, as on a bf_sign certificate).
- **A warning at the top of that PDF** when the recorded answers no longer
  match the fingerprint taken when the response was signed and submitted,
  when the signature image is no longer the one given (it is then not
  printed), when a mandatory signature is missing, when the response was
  signed but not sealed at submission, when it is not submitted yet, and on a
  test response. The warning covers the recorded answers and the signature,
  not the wording of the questions and choices: a title or a choice reworded
  after signing is printed as it reads now, without a warning.
- **Export questions (PDF)**, on the survey: a Signature question prints a box
  to sign in, with the signer's name field when the question asks for it.

The IP address, the browser and the fingerprints stay in Odoo: they are not
printed.
""",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",
    "depends": ["bf_survey_export", "bf_survey_sign"],
    "data": [
        "report/survey_pdf_reports.xml",
    ],
    "installable": True,
    "application": False,
    "auto_install": True,
}
