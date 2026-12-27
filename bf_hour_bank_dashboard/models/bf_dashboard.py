"""The "Hour bank" card on the dashboard.

Same bridge pattern as bf_subscription_dashboard: extend `get_dashboard_data`
with one more key, patch the OWL component for the click handlers, and splice
the card into the "Modules" row of the template.

What the card counts, and why it counts it that way:

* **Alerts (30 d)** — `hour.bank.threshold.event` rows. This is the module's
  own record of what actually fired, not a re-derivation of it.
* **Watched banks** — a bank counts as watched only when it has BOTH a mode
  other than `disabled` AND at least one active threshold line. A mode with no
  line never fires; counting it as watched would hide the very case the card
  exists to surface.
* **No threshold** — the rest. `threshold_mode` defaults to `disabled`, so an
  hour-bank agreement can carry the art. 7.3 notice obligation with nothing
  behind it. That number is the gap, and it opens the list on click.

No balance is computed here on purpose: `hour.bank.client.current_balance` is
a non-stored compute that re-runs a full report query per bank, and bf_home
already carries the balance reading.

Who sees the card: whoever may read the hour-bank models (in practice the
Project user and manager groups). Up to 18.0.1.0.5 the counts were read in
sudo with no guard, so any internal user saw them, which bf_home forbids its
own collectors. The reads now go through the reader's rights, and a reader
without them gets no card at all: not a broken one.
"""
import logging

from dateutil.relativedelta import relativedelta

from odoo import _, api, fields, models
from odoo.exceptions import AccessError

_logger = logging.getLogger(__name__)


# ⚠️ AbstractModel, not Model. The base dashboard model is abstract, and Odoo
# RAISES a TypeError while building the registry as soon as a models.Model
# extends an abstract model (_build_model_check_base): the whole instance fails
# to start. This bridge's class has to follow the base's, not habit.
class BfDashboard(models.AbstractModel):
    _inherit = 'bf.dashboard'

    @api.model
    def get_dashboard_data(self):
        """Add the hour-bank section, following the base's absent/broken contract.

        Since bf_dashboard 18.0.1.1.0, a section that BROKE is named in
        ``data["failed"]`` so its tile can say so, instead of sitting under a
        spinner that reads the same as a module simply not installed.

        The savepoint is what makes "a broken collector never costs the page"
        true: an exception raised inside a query leaves the transaction
        aborted, and every bridge chained after this one would then fail in
        turn. Taken here rather than through the base's ``_safe()`` on purpose —
        importing a symbol across modules would make this bridge fail to import
        against an older bf_dashboard, which breaks the whole registry instead
        of one tile.
        """
        data = super().get_dashboard_data()
        failed = data.setdefault('failed', {})
        if not self._hour_bank_readable():
            # Not for this reader: no key at all, so the card does not render,
            # and nothing in the payload says how many banks exist.
            data.pop('hour_bank', None)
            return data
        try:
            with self.env.cr.savepoint():
                data['hour_bank'] = self._get_hour_bank_summary()
        except AccessError:
            # Past the guard all the same (a company outside the reader's
            # rights, say): not for this reader, which is not a breakdown.
            # Same reading as bf_home's _safe(), and at debug level, since it
            # repeats on every load.
            _logger.debug("bf_hour_bank_dashboard: out of uid %s's rights",
                          self.env.uid)
            data.pop('hour_bank', None)
        except Exception:  # noqa: BLE001 - a broken tile never costs the page
            _logger.exception("bf_hour_bank_dashboard: collector failed")
            data['hour_bank'], failed['hour_bank'] = None, True
        return data

    # ------------------------------------------------------------------
    # Access
    # ------------------------------------------------------------------

    #: What the card reads. Each must be readable by the caller.
    _HOUR_BANK_MODELS = (
        'hour.bank.client',
        'hour.bank.threshold.line',
        'hour.bank.threshold.event',
    )

    @api.model
    def _hour_bank_readable(self):
        """True when the caller holds the read right on every model the card reads.

        Written here rather than borrowed from bf_home's ``may_read``: importing
        a symbol across modules would make this bridge fail to import against a
        bf_home that does not carry it, which breaks the whole registry instead
        of one tile. Record rules are not the question (an ORM read applies
        them by itself); the ACL is what raises.
        """
        if self.env.su:
            return True
        return all(
            name in self.env and self.env[name].has_access('read')
            for name in self._HOUR_BANK_MODELS
        )

    @api.model
    def _check_hour_bank_readable(self):
        if not self._hour_bank_readable():
            raise AccessError(_("You are not allowed to read hour banks."))

    # ------------------------------------------------------------------
    # Data
    # ------------------------------------------------------------------

    @api.model
    def _hour_bank_unset(self):
        """Active banks of the current company that no active threshold watches.

        Read with the caller's rights, never in sudo: the record rules of
        bf_hour_bank are what decide which banks a reader may count.
        """
        banks = self.env['hour.bank.client'].search([
            ('active', '=', True),
            ('company_id', '=', self.env.company.id),
        ])
        unwatched = banks.filtered(
            lambda b: b.threshold_mode == 'disabled'
            or not b.threshold_line_ids.filtered('active')
        )
        return banks, unwatched

    @api.model
    def _get_hour_bank_summary(self):
        Event = self.env['hour.bank.threshold.event']
        company = self.env.company
        since = fields.Datetime.now() - relativedelta(days=30)
        alerts_30 = Event.search_count([
            ('bank_id.company_id', '=', company.id),
            ('fired_date', '>=', fields.Datetime.to_string(since)),
        ])
        last = Event.search(
            [('bank_id.company_id', '=', company.id)],
            order='fired_date desc', limit=1,
        )
        last_alert = False
        if last.fired_date:
            # Shown as a plain date, so it has to be the reader's date and not UTC's.
            last_alert = str(fields.Datetime.context_timestamp(self, last.fired_date).date())

        banks, unwatched = self._hour_bank_unset()
        return {
            'alerts_30': alerts_30,
            'last_alert': last_alert,
            'banks_total': len(banks),
            'banks_monitored': len(banks) - len(unwatched),
            'banks_unset': len(unwatched),
        }

    # ------------------------------------------------------------------
    # Navigation
    # ------------------------------------------------------------------

    @api.model
    def action_open_hour_bank_alerts(self):
        self._check_hour_bank_readable()
        return {
            'type': 'ir.actions.act_window',
            'name': _("Threshold alerts"),
            'res_model': 'hour.bank.threshold.event',
            'view_mode': 'list,form',
            'domain': [('bank_id.company_id', '=', self.env.company.id)],
        }

    @api.model
    def action_open_hour_banks_unset(self):
        # Resolved to ids here rather than expressed as a domain: "no active
        # threshold line" is a Python filter on a one2many, which a search
        # domain cannot say. The ids are computed with the caller's rights, so
        # they never name a bank the caller could not open anyway.
        self._check_hour_bank_readable()
        _banks, unwatched = self._hour_bank_unset()
        return {
            'type': 'ir.actions.act_window',
            'name': _("Banks with no threshold"),
            'res_model': 'hour.bank.client',
            'view_mode': 'list,form',
            'domain': [('id', 'in', unwatched.ids)],
        }
