"""The notice names the navigation links now: everyone reads it again.

⚠️ Why a migration at all. The version that forces a re-read moves only when a field of
``res.company`` is written (see ``ResCompany.write``). The standard notice lives in Python, in
``_default_notice``, so rewriting it changes what NEW readers see and leaves everyone who
already acknowledged the old text attesting to a text that no longer describes the processing.
Without this file the new paragraph would be posted and invisible, which is the failure mode
named in the privacy impact assessment before it was written.

What the new text adds: a paragraph of its own about the button that starts the navigation. On
Android the stop goes to the phone's own applications and nothing reaches a web service; on an
iPhone and on a computer, Apple Maps, Google Maps or Waze open, outside Canada, and receive the
stop's coordinate or its address when it has none, never the customer's name and never the
worker's own position. Nothing leaves before the tap.

Why it is not cosmetic. The flow has existed since the first version of the stop list and the
notice said nothing about it, while s. 8.1 of Quebec's Law 25 asks that the person be informed
beforehand of a technology that allows them to be located. A privacy impact assessment reads
it as a gap against s. 8.1, and the choice made keeps the links and names the flow: what was
missing was the information, not the minimisation.
"""
import logging

_logger = logging.getLogger(__name__)


def migrate(cr, version):
    cr.execute("""
        UPDATE res_company
           SET bf_route_notice_version = bf_route_notice_version + 1
         WHERE bf_route_position_mode = 'stops'
     RETURNING id, bf_route_notice IS NOT NULL AND bf_route_notice <> ''
    """)
    rows = cr.fetchall()
    if not rows:
        _logger.info("bf_route: no company reads positions, no notice version to bump")
        return
    custom = [company_id for company_id, has_own in rows if has_own]
    _logger.info("bf_route: notice version bumped for %s company(ies); everyone reads the "
                 "notice again before their next position is kept", len(rows))
    if custom:
        # ⚠️ A migration cannot rewrite someone else's words. A company that replaced the
        # standard notice now makes its people re-read ITS text, which may still say nothing
        # about where the navigation button sends the destination.
        _logger.warning(
            "bf_route: company(ies) %s use their own position notice. The version was bumped, "
            "so their people will read it again, but the text itself was NOT touched: review "
            "it against the navigation links (Apple Maps, Google Maps, Waze).",
            ", ".join(str(i) for i in custom))
