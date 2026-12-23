"""bf.email.rule.condition — one clause of a routing rule.

Outlook and Gmail both express a rule as *a set of clauses* plus *a set of
exceptions*. Before 18.0.9.11.0 ``bf.email.rule`` carried a single clause, held
in two Char fields on the rule itself; the migration turns each of those into
one row here, so no rule loses its meaning.

Evaluation is deliberately **not** a generic ``safe_eval`` over the record: the
catalogue below is the entire surface a clause can look at. Two escape hatches
(``partner_field`` and ``odoo_domain``) preserve what the old engine could do,
and they are the only two paths that reach ``safe_eval``.

🔴 18.0.11.41.5 (correctif de sécurité) : jusque-là, ces deux voies passaient
des objets ORM à ``safe_eval``, et tout usager interne pouvait écrire une
condition, ce qui lui donnait plus de droits qu'il n'en a. Trois gardes, chacune éprouvée seule par ``tests/test_regle_expression_securite.py`` :

1. l'expression ne voit plus que des VALEURS simples préparées d'avance
   (``_partner_values``, ``uid``) ; un domaine rendu est vérifié valeur par
   valeur puis cherché sous les droits du PROPRIÉTAIRE de la ligne, sans sudo ;
2. seul ``base.group_system`` crée, modifie ou copie une condition avancée
   (``create``/``write``, donc aussi les commandes x2many de la règle, la
   copie et ``load``), sauf les expressions que le module écrit lui-même
   (``CATALOGUE_EXPRESSIONS``) ;
3. une condition avancée dont l'auteur (création OU dernière modification)
   n'est pas administrateur n'est jamais évaluée : fausse, et un WARNING.

Two notes on what a clause can honestly see:

- ``raw_headers`` is filled by the IMAP ingestion path, and by the gateway
  projection when Odoo kept the original. A chatter row, or a gateway row
  without its original, has none until the IMAP mirror sees its copy: a
  header clause simply does not match it — it never raises. Same for ``body``: the engine reads ``body_text`` since. It
  used to read ``body_preview``, the first 300 characters, so a rule written on
  a word that appears in the second paragraph never fired, silently. The
  haystack is still capped below.
- Every text comparison caps the haystack at ``_MAX_HAYSTACK`` characters
  before a regex touches it. Python's ``re`` has no timeout, and a rule is
  user-authored: an unbounded pattern over a 2 MB body is a worker that never
  comes back.
"""

import ast
import logging
import re
import types

from odoo import SUPERUSER_ID, _, api, fields, models
from odoo.exceptions import AccessError, ValidationError
from odoo.tools.safe_eval import safe_eval

_logger = logging.getLogger(__name__)

# Longest string any operator will scan. Chosen well above a realistic subject
# or address list and a little above the stored body_preview.
_MAX_HAYSTACK = 20000

# ---------------------------------------------------------------------------
# Catalogue — (technical name, label, kind)
#
# ``kind`` decides which operators are offered and which value widget shows.
# The rule model, the quick-create recipes and the tests all read this list, so
# adding a matchable attribute is a one-line change here plus a getter below.
# ---------------------------------------------------------------------------
FIELD_CATALOGUE = [
    ("email_from", "Sender", "text"),
    ("email_to", "Recipients (To)", "text"),
    ("email_cc", "Carbon copy (Cc)", "text"),
    ("recipients", "Recipients (To or Cc)", "text"),
    ("subject", "Subject", "text"),
    ("body", "Message body", "text"),
    ("anywhere", "Anywhere (subject, body, addresses)", "text"),
    ("header", "Raw header", "header"),
    ("attachment_count", "Number of attachments", "number"),
    ("direction", "Direction", "direction"),
    ("category", "Category", "category"),
    ("priority", "Priority", "priority"),
    ("is_cc_to_me", "I am only in carbon copy", "bool"),
    ("is_to_me", "I am in \"To\"", "bool"),
    ("is_from_me", "Sent by me", "bool"),
    ("is_bulk", "Bulk mailing", "bool"),
    ("is_invitation", "Calendar invitation", "bool"),
    ("has_attachments", "Has attachments", "bool"),
    ("is_internal_sender", "Sender from my organization", "bool"),
    ("has_record", "Already linked to an Odoo record", "bool"),
    ("partner_field", "Contact field (advanced)", "expr"),
    ("odoo_domain", "Odoo domain (advanced)", "expr"),
]

FIELD_KIND = {name: kind for name, _label, kind in FIELD_CATALOGUE}

# Conditions « avancées » : leur valeur est une expression évaluée par safe_eval.
ADVANCED_FIELDS = frozenset(
    name for name, _label, kind in FIELD_CATALOGUE if kind == "expr")

# Les expressions avancées que le MODULE écrit lui-même : recettes
# « client_partner » et « vendor_partner » de ``RULE_RECIPES`` et
# ``data/bf_email_rule_default.xml``. Ce sont des constantes du code, pas une
# saisie : un employé peut donc toujours cocher ces recettes (assistant « règles
# courantes », semis du premier compte, copie de sa règle). Un essai vérifie
# que le catalogue n'en porte pas d'autre.
CATALOGUE_EXPRESSIONS = frozenset({
    ("partner_field", "(p.customer_rank or 0) > 0"),
    ("partner_field", "(p.supplier_rank or 0) > 0"),
})

# Les seuls champs du contact qu'une expression « Champ du contact » peut lire,
# copiés en VALEURS avant l'évaluation. Ce sont ceux que les conditions
# existantes lisent réellement (les deux recettes du catalogue) ;
# en ajouter un est un choix de sécurité, pas une commodité : jamais un champ
# relationnel, qui rendrait un recordset.
PARTNER_EXPRESSION_FIELDS = ("customer_rank", "supplier_rank")

_PLAIN_TYPES = (str, int, float, bool, type(None))


def _is_plain(value, depth=0):
    """Vrai si ``value`` n'est fait que de valeurs simples (listes comprises).

    Garde de sortie de safe_eval : un domaine qui porterait un objet (un
    recordset, une fonction) n'est jamais passé à ``search_count``.
    """
    if depth > 32:
        return False
    if isinstance(value, _PLAIN_TYPES):
        return True
    if isinstance(value, (list, tuple)):
        return all(_is_plain(v, depth + 1) for v in value)
    return False


def _needs_admin(field_name, value):
    """Une condition avancée hors catalogue : réservée à base.group_system."""
    return (field_name in ADVANCED_FIELDS
            and (field_name, value or "") not in CATALOGUE_EXPRESSIONS)

# Operators offered per kind. The form view hides the rest; ``_check_operator``
# refuses them server-side, because a view constraint is a suggestion.
OPERATORS_BY_KIND = {
    "text": [
        "contains", "not_contains", "contains_any", "not_contains_any",
        "equals", "not_equals", "starts_with", "ends_with",
        "regex", "not_regex", "is_set", "is_not_set",
    ],
    "header": [
        "contains", "not_contains", "regex", "not_regex",
        "is_set", "is_not_set",
    ],
    "number": ["num_eq", "num_ne", "num_gt", "num_lt"],
    "direction": ["equals", "not_equals"],
    "category": ["equals", "not_equals"],
    "priority": ["equals", "not_equals"],
    "bool": ["is_true", "is_false"],
    "expr": ["expr"],
}

# Operators that need no ``value`` — everything else does.
VALUELESS_OPERATORS = {"is_set", "is_not_set", "is_true", "is_false"}

# Kinds whose value lives in a typed Selection rather than in ``value``.
TYPED_VALUE_FIELD = {
    "direction": "value_direction",
    "category": "value_category",
    "priority": "value_priority",
}


def split_list(raw):
    """Split a ``contains_any`` value into needles.

    Commas, semicolons and newlines all separate; whitespace inside an entry is
    kept, so "facture pro forma, invoice" is two needles, not three.
    """
    if not raw:
        return []
    return [p.strip() for p in re.split(r"[,;\n]+", raw) if p.strip()]


class BfEmailRuleCondition(models.Model):
    _name = "bf.email.rule.condition"
    _description = "Email rule condition"
    _order = "sequence, id"

    # A clause belongs to a routing rule OR to an absence message, never to
    # both and never to neither. Two optional parents rather than two clause
    # models: the matching engine below is the same code either way, and a
    # second copy of it is a second place for the two to drift apart.
    rule_id = fields.Many2one(
        comodel_name="bf.email.rule",
        string="Rule",
        index=True,
        ondelete="cascade",
    )
    absence_reply_id = fields.Many2one(
        comodel_name="bf.email.absence.reply",
        string="Out-of-office message",
        index=True,
        ondelete="cascade",
    )

    # The Python constraint below only fires when one of the two parents is in
    # the values being written — and neither is, when somebody creates an
    # orphan clause. The database check is what makes it unbreakable.
    _sql_constraints = [
        (
            "one_parent",
            "CHECK ((rule_id IS NULL) <> (absence_reply_id IS NULL))",
            "A condition belongs either to a rule or to an out-of-office "
            "message — never both, never neither.",
        ),
    ]
    sequence = fields.Integer(string="Sequence", default=10)
    kind = fields.Selection(
        selection=[
            ("condition", "Condition"),
            ("exception", "Exception"),
        ],
        string="Role",
        required=True,
        default="condition",
        help="An exception that applies cancels the rule, whatever "
             "conditions are met.",
    )

    field_name = fields.Selection(
        selection=[(name, label) for name, label, _kind in FIELD_CATALOGUE],
        string="Attribute",
        required=True,
        default="email_from",
    )
    field_kind = fields.Selection(
        selection=[
            ("text", "Text"),
            ("header", "Header"),
            ("number", "Number"),
            ("direction", "Direction"),
            ("category", "Category"),
            ("priority", "Priority"),
            ("bool", "Yes / no"),
            ("expr", "Expression"),
        ],
        string="Type",
        compute="_compute_field_kind",
        store=True,
        help="Deduced from the chosen field. Used to show only the "
             "operators and input box that make sense.",
    )

    operator = fields.Selection(
        selection=[
            ("contains", "contains"),
            ("not_contains", "does not contain"),
            ("contains_any", "contains any of"),
            ("not_contains_any", "contains none of"),
            ("equals", "is exactly"),
            ("not_equals", "is not"),
            ("starts_with", "starts with"),
            ("ends_with", "ends with"),
            ("regex", "matches the regular expression"),
            ("not_regex", "does not match the regular expression"),
            ("is_set", "is set"),
            ("is_not_set", "is empty"),
            ("num_eq", "="),
            ("num_ne", "≠"),
            ("num_gt", ">"),
            ("num_lt", "<"),
            ("is_true", "is true"),
            ("is_false", "is false"),
            ("expr", "Python expression"),
        ],
        string="Operator",
        required=True,
        default="contains",
    )

    value = fields.Char(
        string="Value",
        help="For \"contains any of\", separate with commas, semicolons "
             "or line breaks.",
    )
    header_name = fields.Char(
        string="Header name",
        help="E.g.: List-Unsubscribe, Auto-Submitted, X-Spam-Flag. Left "
             "empty, the condition looks at the whole header block.",
    )
    value_direction = fields.Selection(
        selection=[("in", "Inbound"), ("out", "Outgoing")],
        string="Expected direction",
    )
    value_category = fields.Selection(
        selection=[
            ("client", "Client"),
            ("internal", "Internal"),
            ("vendor", "Vendor"),
            ("notification", "Notification"),
            ("monitoring", "Monitoring"),
            ("marketing", "Marketing"),
        ],
        string="Expected category",
    )
    value_priority = fields.Selection(
        selection=[
            ("0", "Normal"),
            ("1", "Low"),
            ("2", "High"),
            ("3", "Urgent"),
        ],
        string="Expected priority",
    )

    description = fields.Char(
        string="Summary",
        compute="_compute_description",
        help="Readable sentence rebuilt from the three fields.",
    )

    # ------------------------------------------------------------------
    # Garde : conditions avancées réservées aux administrateurs (41.5)
    # ------------------------------------------------------------------
    def _may_write_advanced(self):
        return self.env.su or self.env.user.has_group("base.group_system")

    def _refuse_advanced(self):
        raise AccessError(_(
            "Only an administrator can create, edit or copy an advanced "
            "condition (\"Contact field\" or \"Odoo domain\")."))

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        # Après super() : la ligne porte ses valeurs par défaut, y compris un
        # `default_field_name` passé par le contexte. Couvre aussi la copie
        # (`copy_data` → `create`), les commandes (0, 0, …) de la règle et
        # `load`. Lever ici annule la création avec la transaction.
        if not self._may_write_advanced():
            for rec in records:
                if _needs_admin(rec.field_name, rec.value):
                    self._refuse_advanced()
        return records

    def write(self, vals):
        # Avant super() : l'état AVANT (une condition avancée existante ne se
        # retouche pas, pas même sa séquence ou sa règle, commande (4, id)
        # comprise) et l'état APRÈS (on ne rend pas avancée une condition).
        if not self._may_write_advanced():
            for rec in self:
                after_field = vals.get("field_name", rec.field_name)
                after_value = vals.get("value", rec.value)
                if (_needs_admin(rec.field_name, rec.value)
                        or _needs_admin(after_field, after_value)):
                    self._refuse_advanced()
        return super().write(vals)

    # ------------------------------------------------------------------
    # Computes
    # ------------------------------------------------------------------
    @api.depends("field_name")
    def _compute_field_kind(self):
        for cond in self:
            cond.field_kind = FIELD_KIND.get(cond.field_name, "text")

    @api.depends(
        "field_name", "operator", "value", "header_name",
        "value_direction", "value_category", "value_priority",
    )
    def _compute_description(self):
        labels = dict(self._fields["field_name"]._description_selection(self.env))
        ops = dict(self._fields["operator"]._description_selection(self.env))
        for cond in self:
            subject = labels.get(cond.field_name, cond.field_name or "")
            if cond.field_name == "header" and cond.header_name:
                subject = _('%(field)s "%(header)s"', field=subject, header=cond.header_name)
            parts = [subject, ops.get(cond.operator, cond.operator or "")]
            if cond.operator not in VALUELESS_OPERATORS:
                parts.append(cond._display_value() or "…")
            cond.description = " ".join(p for p in parts if p)

    def _display_value(self):
        self.ensure_one()
        typed = TYPED_VALUE_FIELD.get(self.field_kind)
        if typed:
            field = self._fields[typed]
            selection = dict(field._description_selection(self.env))
            return selection.get(self[typed], self[typed] or "")
        return self.value or ""

    # ------------------------------------------------------------------
    # Validation
    # ------------------------------------------------------------------
    @api.onchange("field_name")
    def _onchange_field_name(self):
        """Snap the operator to one the new field actually supports."""
        for cond in self:
            allowed = OPERATORS_BY_KIND.get(
                FIELD_KIND.get(cond.field_name, "text"), [])
            if allowed and cond.operator not in allowed:
                cond.operator = allowed[0]

    @api.constrains("field_name", "operator")
    def _check_operator(self):
        for cond in self:
            allowed = OPERATORS_BY_KIND.get(cond.field_kind, [])
            if cond.operator not in allowed:
                raise ValidationError(_(
                    "Operator \"%(op)s\" does not apply to \"%(field)s\".",
                    op=cond.operator, field=cond.field_name,
                ))

    @api.constrains("operator", "value", "value_direction",
                    "value_category", "value_priority")
    def _check_value(self):
        for cond in self:
            if cond.operator in VALUELESS_OPERATORS:
                continue
            if not cond._display_value():
                raise ValidationError(_(
                    "Condition \"%s\" expects a value.",
                    cond.field_name,
                ))

    @api.constrains("operator", "value")
    def _check_regex(self):
        """A broken pattern must fail at save, not silently at 3 a.m."""
        for cond in self:
            if cond.operator not in ("regex", "not_regex") or not cond.value:
                continue
            try:
                re.compile(cond.value)
            except re.error as exc:
                raise ValidationError(_(
                    "Invalid regular expression: %s", exc,
                )) from exc

    @api.constrains("field_name", "value")
    def _check_expression(self):
        """Refuse an escape-hatch expression that will not parse."""
        for cond in self:
            if cond.field_kind != "expr" or not cond.value:
                continue
            try:
                ast.parse(cond.value, mode="eval")
            except SyntaxError as exc:
                raise ValidationError(_(
                    "Invalid Python expression: %s", exc,
                )) from exc

    # ------------------------------------------------------------------
    # Matching
    # ------------------------------------------------------------------
    def _match(self, record, ctx=None):
        """True when this clause holds for ``record`` (a bf.email).

        ``ctx`` carries what the engine resolved once per owner —
        ``self_addresses`` and ``self_domains``. It is optional so a clause
        stays testable on its own; the owner-dependent fields then resolve
        the addresses themselves.
        """
        self.ensure_one()
        ctx = ctx or {}
        try:
            kind = self.field_kind
            if kind == "bool":
                return self._match_bool(record, ctx)
            if kind == "number":
                return self._match_number(record)
            if kind in TYPED_VALUE_FIELD:
                return self._match_choice(record, kind)
            if kind == "expr":
                return self._match_expression(record)
            return self._match_text(record)
        except Exception:
            # A single broken clause must not stop the ingestion of a message.
            _logger.warning(
                "bf.email.rule.condition %s: évaluation impossible sur "
                "bf.email %s", self.id, record.id, exc_info=True,
            )
            return False

    # -- per-kind ------------------------------------------------------
    def _match_text(self, record):
        return self._apply_text_operator(self._haystack(record))

    def _match_number(self, record):
        actual = record.attachment_count or 0
        try:
            expected = int((self.value or "0").strip())
        except ValueError:
            return False
        return {
            "num_eq": actual == expected,
            "num_ne": actual != expected,
            "num_gt": actual > expected,
            "num_lt": actual < expected,
        }.get(self.operator, False)

    def _match_choice(self, record, kind):
        expected = self[TYPED_VALUE_FIELD[kind]]
        actual = {
            "direction": record.direction,
            "category": record.category,
            "priority": record.priority,
        }[kind]
        if self.operator == "equals":
            return actual == expected
        return actual != expected

    def _match_bool(self, record, ctx):
        actual = self._bool_value(record, ctx)
        return actual if self.operator == "is_true" else not actual

    def _match_expression(self, record):
        if not self._expression_is_trusted():
            # Défense si une telle ligne existe déjà (écrite avant 41.5, ou par
            # un chemin sudo) : jamais évaluée, et on le dit.
            _logger.warning(
                "bf.email.rule.condition %s : expression avancée écrite par un "
                "non-administrateur (création uid %s, modification uid %s), "
                "ignorée (traitée comme fausse).",
                self.id, self.sudo().create_uid.id, self.sudo().write_uid.id,
            )
            return False
        if self.field_name == "partner_field":
            partner = record.partner_id or record.author_id
            if not partner:
                return False
            values = self._partner_values(partner)
            return bool(safe_eval(self.value or "False", {
                "partner": values,
                "p": values,
            }))
        # odoo_domain : une liste est re-cherchée contre cette ligne, toute
        # autre valeur SIMPLE compte pour sa véracité (la sémantique de l'ancien
        # moteur). Aucun recordset dans le contexte : seulement `uid`, un entier.
        result = safe_eval(self.value or "False", {"uid": self.env.uid})
        if not _is_plain(result):
            _logger.warning(
                "bf.email.rule.condition %s : l'expression a rendu autre chose "
                "que des valeurs simples (%s), ignorée.",
                self.id, type(result).__name__,
            )
            return False
        if isinstance(result, list):
            # Sous les droits du propriétaire de la ligne, jamais en sudo :
            # le moteur tourne parfois en sudo (collecte), et un domaine sur
            # des champs reliés serait alors un oracle sur toute la base.
            owner = record.user_id
            rows = record.with_user(owner) if owner else record.sudo(False)
            return bool(rows.search_count(result + [("id", "=", record.id)]))
        return bool(result)

    def _partner_values(self, partner):
        """Les champs lisibles du contact, en valeurs simples, sans recordset."""
        partner.ensure_one()
        values = {name: partner[name] for name in PARTNER_EXPRESSION_FIELDS}
        if not _is_plain(list(values.values())):
            raise ValueError("champ de contact non scalaire")
        return types.SimpleNamespace(**values)

    def _expression_is_trusted(self):
        """Une expression avancée n'est évaluée que si un administrateur l'a
        écrite, à la création ET à la dernière modification, ou si c'est une
        expression du catalogue du module."""
        self.ensure_one()
        if (self.field_name, self.value or "") in CATALOGUE_EXPRESSIONS:
            return True
        cond = self.sudo()
        return all(
            author and (author.id == SUPERUSER_ID
                        or author.has_group("base.group_system"))
            for author in (cond.create_uid, cond.write_uid)
        )

    # -- helpers -------------------------------------------------------
    def _haystack(self, record):
        """The string this clause compares against, already length-capped."""
        self.ensure_one()
        name = self.field_name
        if name == "header":
            raw = self._header_haystack(record)
        elif name == "recipients":
            raw = " ".join(filter(None, [record.email_to, record.email_cc]))
        elif name == "anywhere":
            raw = " ".join(filter(None, [
                record.subject, record.body_text, record.email_from,
                record.email_to, record.email_cc,
            ]))
        elif name == "body":
            # : « Corps du message » lisait `body_preview`, c'est-à-dire
            # les 300 premiers caractères. Une règle écrite sur un mot qui
            # apparaît au deuxième paragraphe ne se déclenchait jamais, en
            # silence. Le plafond `_MAX_HAYSTACK` reste posé plus bas.
            raw = record.body_text or record.body_preview or ""
        else:
            raw = record[name] or ""
        return (raw or "")[:_MAX_HAYSTACK]

    def _header_haystack(self, record):
        """Values of ``header_name`` in ``raw_headers``, or the whole block.

        ``raw_headers`` is stored as ``Name: value`` lines, values still folded
        the way the sender wrote them — a continuation line starts with a space
        or a tab and belongs to the header above it.
        """
        # Choix délibéré : une condition sur
        # en-tête ne voit pas les courriels de la passerelle ni du chatter.
        # Ils n'avaient pas d'en-têtes jusque-là ; les leur rendre aurait fait
        # naître « Traité » (règle List-Unsubscribe) des courriels rangés sur
        # une fiche. Les signaux et les gardes du transfert les lisent, eux.
        if record.source in ("chatter", "gateway"):
            return ""
        blob = record.raw_headers or ""
        if not self.header_name:
            return blob
        wanted = self.header_name.strip().lower().rstrip(":")
        found = []
        current = None
        for line in blob.splitlines():
            if line[:1] in (" ", "\t"):
                if current is not None:
                    current.append(line.strip())
                continue
            if current is not None:
                found.append(" ".join(current))
                current = None
            name, sep, rest = line.partition(":")
            if sep and name.strip().lower() == wanted:
                current = [rest.strip()]
        if current is not None:
            found.append(" ".join(current))
        return "\n".join(found)

    def _bool_value(self, record, ctx):
        name = self.field_name
        if name == "has_record":
            return bool(record.res_model and record.res_id)
        if name == "is_internal_sender":
            domains = ctx.get("self_domains")
            if domains is None:
                domains = self._owner_domains(record)
            sender = (record.email_from or "").lower()
            match = re.search(r"@([^\s>,;]+)", sender)
            return bool(match) and match.group(1).strip(">") in domains
        # The remaining boolean fields are stored on bf.email under the very
        # same name — is_cc_to_me already means "in cc and NOT in to".
        return bool(record[name])

    def _owner_domains(self, record):
        """Domains the row's owner sends from. Fallback when ctx is absent."""
        owner = record.user_id or self.env.user
        addrs = record._get_self_addresses(user=owner)
        return {a.split("@", 1)[1] for a in addrs if "@" in a}

    def _apply_text_operator(self, haystack):
        op = self.operator
        if op == "is_set":
            return bool((haystack or "").strip())
        if op == "is_not_set":
            return not (haystack or "").strip()
        needle = self.value or ""
        low = (haystack or "").lower()
        if op == "contains":
            return needle.lower() in low
        if op == "not_contains":
            return needle.lower() not in low
        if op == "contains_any":
            return any(n.lower() in low for n in split_list(needle))
        if op == "not_contains_any":
            return not any(n.lower() in low for n in split_list(needle))
        if op == "equals":
            return low.strip() == needle.lower().strip()
        if op == "not_equals":
            return low.strip() != needle.lower().strip()
        if op == "starts_with":
            return low.strip().startswith(needle.lower())
        if op == "ends_with":
            return low.strip().endswith(needle.lower())
        if op == "regex":
            return bool(re.search(needle, haystack or "", re.IGNORECASE))
        if op == "not_regex":
            return not re.search(needle, haystack or "", re.IGNORECASE)
        return False
