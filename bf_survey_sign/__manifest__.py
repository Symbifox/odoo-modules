{
    "name": "BF Survey Sign",
    # 18.0.1.0.0: a "Signature" question type for surveys, signed in the
    #   form itself with the bf_sign pad (draw, type in one of its three
    #   fonts, or upload an image).
    # 18.0.1.1.0: the status of a response also sees a signature image
    #   replaced after signing, a second mandatory signature missing from a
    #   sealed response, and a skipped one, and says "signed, not sealed" for
    #   a response submitted without a fingerprint. The fingerprint is keyed
    #   with the module's own random key, which a copy of the database keeps
    #   (the upgrade seals again with it the responses still intact under
    #   database.secret), and only the submission writes it, as superuser.
    #   A signature is stored without Odoo's resizing, and an image whose
    #   file cannot be read no longer reads as replaced (an attachment
    #   emptied still does). Outside superuser, nobody writes the trail of a
    #   signature, turns an answer into one or moves it, reopens a signed
    #   response, or changes who answered a sealed one; the printed response
    #   shows the signature only while it is the one given, under a warning
    #   that says what the status says.
    # 18.0.1.2.0: a choice or a matrix row that a signed response
    #   answered with is taken off its question instead of deleted, and a
    #   question answered in a signed response cannot be deleted: either
    #   would change the answers under the signature (two rows taken off a
    #   matrix used to empty the answers of the signed responses).
    "version": "18.0.1.2.0",
    "category": "Marketing/Surveys",
    "summary": "Signature question for surveys, signed in the form with the bf_sign pad",
    "description": """
Adds a "Signature" question type to Odoo surveys.

The respondent signs in a box on the survey page itself, with the same pad as
bf_sign: draw with the mouse or a finger, type a name rendered in one of three
handwriting fonts, or upload an image of a signature. The question can also ask
for the signer's name.

Each signature keeps its image, the time, the IP address and the browser, and
when the survey is first submitted a keyed fingerprint of the answers
(HMAC-SHA-256) is stored. The response then says whether its answers or a
signature image were changed after signing.
""",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",
    "depends": ["survey", "bf_sign"],
    "data": [
        "security/ir_rule.xml",
        "views/survey_question_views.xml",
        "views/survey_user_input_views.xml",
        "views/survey_templates.xml",
    ],
    "assets": {
        # The survey pages' own bundle, as bf_survey_allocation and
        # bf_survey_print do: from web.assets_frontend the import of
        # @survey/js/survey_form is unmet on every other public page.
        "survey.survey_assets": [
            "bf_survey_sign/static/src/js/survey_form_signature.js",
            "bf_survey_sign/static/src/scss/survey_signature.scss",
        ],
    },
    "post_init_hook": "post_init_hook",
    "uninstall_hook": "uninstall_hook",
    "installable": True,
    "application": False,
}
