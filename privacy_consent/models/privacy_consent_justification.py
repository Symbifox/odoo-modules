"""What a consent still justifies, and why its proof stays until then.

A consent is the proof that a processing was allowed. The retention policies proposed it for
destruction thirty days after its end, while the document made under it (a meeting record drawn
from a recording, for instance) stayed on file for years: the proof left before what it justified.

This file gives the bridges one place to say it. `_privacy_still_justifies()` returns what the
consent still justifies; the core knows no such document and returns nothing. The destruction
request reads it: a consent that still justifies something is not proposed for destruction, and a
request that targets it is refused at approval and at execution.

🔴 The rule is held at the LOWEST point, `unlink()`, on the consent and on its evidence. Held only
in the destruction request, it left four other paths open: a deletion by hand, the destruction
primitive called by a bridge, a document request that classifies the consent itself, and a
campaign. `unlink()` is where all of them end. The refusal is raised for everyone, `sudo()` and the
system account included: the destruction engine IS the `sudo()` path.

Nothing is stored and nothing is written on the consent: the answer is read when it is needed.
A stored flag would age, and a write on the consent would move its `write_date`, which the
creation job reads as a fallback trigger date.
"""
from odoo import fields, models

from .privacy_destruction_ops import ProofRetained


class PrivacyConsent(models.Model):
    _inherit = "privacy.consent"

    # The anonymizer of a consent always refuses (`_privacy_anonymize` raises: the person
    # concerned stays designated). No anonymization assessment can make it succeed, so the
    # primitive lets that refusal speak instead of asking for an assessment.
    _privacy_anonymize_always_refuses = True

    destruction_hold_reason = fields.Text(
        string="Proof still needed for",
        compute="_compute_destruction_hold_reason",
        help="What this consent still justifies. As long as this is not empty, the consent "
             "and its evidence cannot be deleted, by a destruction request, by a campaign "
             "or by hand, and the consent is not proposed for destruction.",
    )

    def _privacy_still_justifies(self):
        """What this consent still justifies, as the bridges declare it. Empty: nothing.

        A list of dicts, one per kind of record:
        ``{"model": "meeting.record", "count": 3, "label": "3 meeting record(s) ..."}``.
        A bridge appends to the list that ``super()`` returns and removes nothing from it.
        """
        self.ensure_one()
        return []

    def _privacy_justification_summary(self):
        """One line that names what this consent still justifies, or an empty string."""
        self.ensure_one()
        parts = []
        for item in self._privacy_still_justifies():
            if item and item.get("count"):
                parts.append(str(item.get("label") or item.get("model") or ""))
        return "; ".join(part for part in parts if part)

    def _compute_destruction_hold_reason(self):
        for consent in self:
            # `sudo()`: the documents a consent justifies live in other applications, whose
            # access rights are not those of the privacy groups.
            consent.destruction_hold_reason = consent.sudo()._privacy_justification_summary() or False

    def _privacy_refuse_while_it_justifies(self):
        """Raise when one of these consents is still the proof for something."""
        for consent in self:
            hold = consent.sudo()._privacy_justification_summary()
            if hold:
                raise ProofRetained(self.env._(
                    "Consent \"%(name)s\" is not deleted: it is still the proof for "
                    "%(what)s. The consent and its evidence stay until what they justify "
                    "is destroyed.",
                    name=consent.sudo().display_name, what=hold))

    def unlink(self):
        # 🔴 No exemption, neither for `sudo()` nor for the system account: see the header.
        self._privacy_refuse_while_it_justifies()
        return super().unlink()


class PrivacyConsentEvidence(models.Model):
    _inherit = "privacy.consent.evidence"

    def unlink(self):
        # The evidence of a consent that is kept is kept with it: a consent left without its
        # evidence proves nothing. Same rule, same absence of exemption.
        for evidence in self:
            consent = evidence.sudo().consent_id
            hold = consent._privacy_justification_summary() if consent else ""
            if hold:
                raise ProofRetained(self.env._(
                    "The evidence of consent \"%(name)s\" is not deleted: that consent is "
                    "still the proof for %(what)s. The consent and its evidence stay until "
                    "what they justify is destroyed.",
                    name=consent.display_name, what=hold))
        return super().unlink()
