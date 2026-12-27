"""The meeting records a recording consent still justifies.

A consent to be recorded or transcribed is the proof that the capture was allowed. The meeting
record drawn from that capture stays on file with the project (rule RENC-001, years), while the
retention policies proposed the consent and its evidence for destruction thirty days after its
end. This bridge tells `privacy_consent` that the proof is still needed: as long as a meeting
record made from a capture, with this person, during the consent, exists.

Reading only. Nothing here purges, archives or reschedules anything.
"""
from datetime import timedelta

from odoo import models

from .meeting_record import _RECORDED_SOURCES


class PrivacyConsent(models.Model):
    _inherit = "privacy.consent"

    # The purposes under which a meeting is captured.
    _BF_MEETING_CAPTURE_PURPOSES = ("recording", "recording_audio", "transcription")
    # A consent is often answered at the meeting itself, a few minutes after its planned start:
    # a meeting that started within this delay before the grant counts as made under it.
    _BF_MEETING_GRANT_SLACK_HOURS = 24

    def _bf_meeting_justified_domain(self):
        """The meeting records made under this consent, or None when it covers no capture."""
        self.ensure_one()
        if self.purpose_id.code not in self._BF_MEETING_CAPTURE_PURPOSES:
            return None
        partner = self.subject_partner_id
        if not partner:
            return None
        # A consent that was never given justified nothing.
        if not self.granted_at and self.status not in ("granted", "expired", "withdrawn"):
            return None
        domain = [
            "|", ("attendance_ids.partner_id", "=", partner.id),
            ("participant_ids", "in", partner.ids),
            # The same reading as `privacy_is_recorded`: drawn from a recording, or still
            # carrying a transcript.
            "|", "|", ("source_type", "in", list(_RECORDED_SOURCES)),
            ("verbatim", "!=", False), ("verbatim_html", "!=", False),
        ]
        # ⚠ A window with NO bound on a side that has no date, and it
        # stays so on purpose.
        #   - no `granted_at` (a consent recorded as given, without its date): every
        #     earlier meeting counts;
        #   - no `withdrawn_at` and no `expires_at` (a consent still in force, or one
        #     withdrawn without a date): every later meeting counts, including the ones
        #     held after the withdrawal.
        # The consent is then kept for meetings it did not cover. Keeping a proof too long
        # is the careful side: the other error destroys the proof of a recording that is
        # still on file. `test_consentement_justifie` pins the three cases.
        if self.granted_at:
            start = self.granted_at - timedelta(hours=self._BF_MEETING_GRANT_SLACK_HOURS)
            domain.append(("date", ">=", start))
        ends = [moment for moment in (self.withdrawn_at, self.expires_at) if moment]
        if ends:
            domain.append(("date", "<=", min(ends)))
        if self.company_id:
            domain.append(("company_id", "in", [self.company_id.id, False]))
        return domain

    def _privacy_still_justifies(self):
        justified = super()._privacy_still_justifies()
        domain = self._bf_meeting_justified_domain()
        if domain is None:
            return justified
        # Archived records count: an archived meeting record still exists.
        count = self.env["meeting.record"].sudo().with_context(active_test=False).search_count(domain)
        if count:
            justified.append({
                "model": "meeting.record",
                "count": count,
                # In French like every string of this bridge: its source language is French,
                # and its catalogues translate it.
                "label": self.env._(
                    "%(count)s compte(s) rendu(s) de rencontre tiré(s) d'une captation "
                    "faite sous ce consentement", count=count),
            })
        return justified
