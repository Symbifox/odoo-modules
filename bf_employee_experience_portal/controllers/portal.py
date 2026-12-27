"""Page /my/benefits : la vue de la personne sur ses avantages.

Même patron d'étanchéité que bf_cx_portal et bf_meeting_portal : lectures en
sudo, toujours bornées à la fiche employé de l'utilisateur connecté, et des
dictionnaires en liste blanche pour les gabarits. Le domaine, pas l'ACL, est
ce qui borne : le registre d'usage touche la santé.
"""
import logging

from odoo import fields, http
from odoo.exceptions import UserError, ValidationError
from odoo.http import request
from odoo.tools import format_amount, format_date

from odoo.addons.portal.controllers.portal import CustomerPortal

_logger = logging.getLogger(__name__)

MAX_TEXT = 2000
MAX_AMOUNT = 100000.0
USAGE_LIMIT = 100
KNOWN_MESSAGES = {
    "claim_sent": ("success", "Demande envoyée. Vous la verrez ci-dessous jusqu'à sa réponse."),
    "usage_sent": ("success", "Usage déclaré. Il attend la confirmation de l'administration."),
    "invalid": ("warning", "Cet avantage n'est pas ouvert pour vous à cette date."),
    "bad_input": ("warning", "Vérifiez la date, la quantité et le montant."),
    "save": ("danger", "L'enregistrement a échoué. Réessayez, ou écrivez à l'administration."),
}


def _employee():
    """La fiche employé de l'utilisateur connecté dans la société courante."""
    return request.env["hr.employee"].sudo().search([
        ("user_id", "=", request.env.uid),
        ("company_id", "in", request.env.user.company_ids.ids),
    ], limit=1)


def _open_entitlements(employee, day):
    return request.env["bf.ex.entitlement"].sudo().search([
        ("employee_id", "=", employee.id),
        ("date_start", "<=", day),
        "|", ("date_end", "=", False), ("date_end", ">=", day),
    ])


def _float(value, default=None):
    try:
        return float((value or "").replace(",", ".")) if value not in (None, "") else default
    except (TypeError, ValueError):
        return None


class PortalEmployeeExperience(CustomerPortal):

    def _prepare_home_portal_values(self, counters):
        values = super()._prepare_home_portal_values(counters)
        if "ex_benefit_count" in counters:
            try:
                employee = _employee()
                today = fields.Date.context_today(request.env.user)
                values["ex_benefit_count"] = (
                    len(_open_entitlements(employee, today)) if employee else 0
                )
            except Exception:  # noqa: BLE001 - l'accueil du portail ne casse jamais
                _logger.exception("bf_employee_experience_portal: compteur d'accueil")
                values["ex_benefit_count"] = 0
        return values

    # ------------------------------------------------------------------ liste blanche

    def _labels(self, model, field):
        return dict(request.env[model]._fields[field]._description_selection(request.env))

    def _date(self, value):
        return format_date(request.env, value, date_format="d MMMM y") if value else ""

    def _money(self, amount, currency):
        return format_amount(request.env, amount or 0.0, currency)

    def _page_values(self, employee, message=""):
        today = fields.Date.context_today(request.env.user)
        rights = _open_entitlements(employee, today)
        held = rights.benefit_id
        category = self._labels("bf.ex.benefit", "category")
        claim_state = self._labels("bf.ex.claim", "state")
        currency = employee.company_id.currency_id

        catalogue = request.env["bf.ex.benefit"].sudo().search([
            ("company_id", "=", employee.company_id.id),
        ])
        claims = request.env["bf.ex.claim"].sudo().search(
            [("employee_id", "=", employee.id)], order="date_request desc, id desc", limit=50,
        )
        usages = request.env["bf.ex.usage"].sudo().search(
            [("employee_id", "=", employee.id)], order="date desc, id desc", limit=USAGE_LIMIT,
        )
        kind, text = KNOWN_MESSAGES.get(message, ("", ""))
        return {
            "employee_name": employee.name,
            "rights": [{
                "id": r.benefit_id.id,
                "name": r.benefit_id.name,
                "category": category.get(r.benefit_id.category, ""),
                "since": self._date(r.date_start),
                "until": self._date(r.date_end),
                "approval": r.benefit_id.approval_required,
            } for r in rights],
            "others": [{
                "name": b.name,
                "category": category.get(b.category, ""),
                "rule": " ou ".join(b.rule_ids.mapped("criteria_summary")),
            } for b in catalogue - held],
            "claims": [{
                "benefit": c.benefit_id.name,
                "date": self._date(c.date_request),
                "state": claim_state.get(c.state, c.state),
                "key": c.state,
                "amount": self._money(c.amount, currency) if c.amount else "",
                "refusal": (c.refusal_reason or "") if c.state == "refused" else "",
            } for c in claims],
            "usages": [{
                "benefit": u.benefit_id.name,
                "date": self._date(u.date),
                "quantity": ("%g" % u.quantity).replace(".", ","),
                "amount": self._money(u.amount, currency) if u.amount else "",
                "pending": u.state == "draft",
            } for u in usages],
            "claimable": [
                {"id": b.id, "name": b.name} for b in held.filtered("approval_required")
            ],
            "declarable": [
                {"id": b.id, "name": b.name} for b in held.filtered(lambda b: not b.approval_required)
            ],
            "today": fields.Date.to_string(today),
            "message_kind": kind,
            "message_text": text,
        }

    # ------------------------------------------------------------------ pages

    @http.route(["/my/benefits"], type="http", auth="user", website=True)
    def portal_my_benefits(self, **kw):
        values = self._prepare_portal_layout_values()
        values.update({"page_name": "ex_benefits", "default_url": "/my/benefits"})
        employee = _employee()
        if not employee:
            values["no_employee"] = True
            return request.render("bf_employee_experience_portal.portal_my_benefits", values)
        values.update(self._page_values(employee, kw.get("msg") or ""))
        return request.render("bf_employee_experience_portal.portal_my_benefits", values)

    @http.route(["/my/benefits/statement"], type="http", auth="user", website=True)
    def portal_my_benefits_statement(self, **kw):
        employee = _employee()
        if not employee:
            return request.redirect("/my/benefits")
        pdf, _type = request.env["ir.actions.report"].sudo()._render_qweb_pdf(
            "bf_employee_experience.action_report_statement", [employee.id],
        )
        return request.make_response(pdf, headers=[
            ("Content-Type", "application/pdf"),
            ("Content-Length", len(pdf)),
            ("Content-Disposition", 'inline; filename="releve-avantages.pdf"'),
        ])

    # ------------------------------------------------------------------ écritures

    def _held_benefit(self, employee, benefit_id, day):
        """L'avantage demandé, s'il est ouvert pour cette personne ce jour-là.
        Sinon un enregistrement vide : un identifiant hors de ses droits se
        comporte comme un identifiant qui n'existe pas."""
        try:
            benefit_id = int(benefit_id)
        except (TypeError, ValueError):
            return request.env["bf.ex.benefit"]
        return _open_entitlements(employee, day).benefit_id.filtered(lambda b: b.id == benefit_id)

    @http.route(["/my/benefits/claim"], type="http", auth="user", methods=["POST"], website=True)
    def portal_my_benefits_claim(self, **post):
        employee = _employee()
        if not employee:
            return request.redirect("/my/benefits")
        today = fields.Date.context_today(request.env.user)
        benefit = self._held_benefit(employee, post.get("benefit_id"), today)
        if not benefit or not benefit.approval_required:
            return request.redirect("/my/benefits?msg=invalid")
        quantity = _float(post.get("quantity"), 1.0)
        amount = _float(post.get("amount"), 0.0)
        if quantity is None or amount is None or quantity <= 0 or not 0 <= amount <= MAX_AMOUNT:
            return request.redirect("/my/benefits?msg=bad_input")
        try:
            claim = request.env["bf.ex.claim"].sudo().create({
                "employee_id": employee.id,
                "benefit_id": benefit.id,
                "date_request": today,
                "quantity": quantity,
                "amount": amount,
                "motivation": (post.get("motivation") or "").strip()[:MAX_TEXT],
            })
            claim.action_submit()
        except (UserError, ValidationError):
            return request.redirect("/my/benefits?msg=invalid")
        except Exception:  # noqa: BLE001
            _logger.exception("bf_employee_experience_portal: demande")
            return request.redirect("/my/benefits?msg=save")
        return request.redirect("/my/benefits?msg=claim_sent")

    @http.route(["/my/benefits/usage"], type="http", auth="user", methods=["POST"], website=True)
    def portal_my_benefits_usage(self, **post):
        employee = _employee()
        if not employee:
            return request.redirect("/my/benefits")
        today = fields.Date.context_today(request.env.user)
        try:
            day = fields.Date.to_date(post.get("date")) or today
        except ValueError:
            return request.redirect("/my/benefits?msg=bad_input")
        quantity = _float(post.get("quantity"), 1.0)
        amount = _float(post.get("amount"), 0.0)
        if (day > today or quantity is None or amount is None or quantity <= 0
                or not 0 <= amount <= MAX_AMOUNT):
            return request.redirect("/my/benefits?msg=bad_input")
        benefit = self._held_benefit(employee, post.get("benefit_id"), day)
        if not benefit or benefit.approval_required:
            return request.redirect("/my/benefits?msg=invalid")
        try:
            request.env["bf.ex.usage"].sudo().create({
                "employee_id": employee.id,
                "benefit_id": benefit.id,
                "date": day,
                "quantity": quantity,
                "amount": amount,
                "source": "portal",
                "state": "draft",
                "note": (post.get("note") or "").strip()[:MAX_TEXT],
            })
        except (UserError, ValidationError):
            return request.redirect("/my/benefits?msg=bad_input")
        except Exception:  # noqa: BLE001
            _logger.exception("bf_employee_experience_portal: usage")
            return request.redirect("/my/benefits?msg=save")
        return request.redirect("/my/benefits?msg=usage_sent")
