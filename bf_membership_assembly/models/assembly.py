import math
from collections import defaultdict
from datetime import timedelta

import pytz
from markupsafe import Markup

from odoo import Command, _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import format_date, is_html_empty
from odoo.tools.misc import clean_context

from odoo.addons.bf_membership.models.membership import keep_trace

from .guard import check_computed_not_written
from .mail_compose_message import NOTICE_KEY
from .voter import SYNC_KEY

STATES = [
    ("draft", "Draft"),
    ("convened", "Convened"),
    ("open", "Open"),
    ("closed", "Closed"),
    ("cancelled", "Cancelled"),
]
KINDS = [
    ("annual", "Annual"),
    ("special", "Special"),
]
QUORUM_MODES = [
    ("majority", "A majority of voters"),
    ("count", "A number of voters"),
    ("percent", "A percentage of voters"),
]

# Ce qui ne bouge plus une fois l'avis parti. Changer la date de l'assemblée,
# sa nature ou la date de référence après la convocation, c'est convoquer une
# autre assemblée que celle que l'avis annonce : on la remet en brouillon et on
# convoque de nouveau, ce qui laisse la trace au fil.
FROZEN_FROM_CONVENED = {
    "company_id", "kind", "date", "notice_min_days", "notice_max_days",
    "notice_date", "record_date", "include_grace",
}
# Ce qui ne bouge plus une fois l'assemblée ouverte : la règle du quorum et
# celle des procurations se fixent avant que la présidence constate l'un et
# reçoive les autres.
FROZEN_FROM_OPEN = FROZEN_FROM_CONVENED | {
    "quorum_mode", "quorum_count", "quorum_percent",
    "proxy_allowed", "proxy_max_per_holder",
}
# Ce qui ne bouge plus une fois l'assemblée close : la présidence et le
# secrétariat d'assemblée certifient le procès-verbal et signent les
# résolutions inscrites au registre corporatif. Les changer après la clôture
# changerait qui a signé.
FROZEN_FROM_CLOSED = FROZEN_FROM_OPEN | {"chair_id", "secretary_id"}

# La clé de contexte des transitions d'état. 🔴 Elle ne vaut qu'en
# superutilisateur : un client RPC passe le contexte qu'il veut, mais il ne
# peut pas demander `sudo()`. Seules les méthodes de transition l'emploient,
# après avoir vérifié le droit d'écrire de la personne qui clique.
TRANSITION_KEY = "bf_assembly_transition"

# Le fuseau de repli quand ni la société ni la personne n'en ont un. Le module
# vise d'abord des organismes québécois ; Montréal est un alias de Toronto dans
# la base des fuseaux.
DEFAULT_TZ = "America/Toronto"


class MembershipAssembly(models.Model):
    """Une assemblée des membres : annuelle ou extraordinaire.

    Le module porte ce qui se conteste après coup : l'avis est-il parti dans
    les délais, qui avait le droit de voter, combien étaient là, qui portait
    quelle procuration, et ce qui a été adopté. Les valeurs d'office sont
    celles du Code civil (régime supplétif des personnes morales, que la partie
    III de la Loi sur les compagnies laisse s'appliquer) ; les règlements de
    l'organisme les remplacent presque toujours, d'où des champs et non des
    constantes.

    🔴 Les votants se lisent à la DATE DE RÉFÉRENCE, jamais aujourd'hui. Le
    statut de membre du socle (`member_status`) est calculé pour aujourd'hui et
    change chaque nuit ; une liste bâtie dessus changerait entre l'avis et
    l'assemblée sans que personne ne l'ait décidé.
    """

    _name = "bf.membership.assembly"
    _description = "Members' meeting"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "date desc, id desc"

    name = fields.Char(string="Meeting", required=True, tracking=True)
    kind = fields.Selection(KINDS, string="Type", required=True, default="annual", tracking=True)
    date = fields.Datetime(string="Date and time", required=True, tracking=True)
    date_label = fields.Char(string="Date (written out)", compute="_compute_date_label")
    location = fields.Char(string="Location", tracking=True)
    remote_url = fields.Char(
        string="Connection link", tracking=True,
        help="For a meeting held wholly or partly remotely. Part III of "
             "the Companies Act allows it (sections 89.2 to 89.4), "
             "provided the means used allow everyone to communicate with "
             "one another.",
    )
    company_id = fields.Many2one(
        "res.company", string="Company", required=True, index=True,
        default=lambda self: self.env.company, tracking=True,
    )
    state = fields.Selection(
        STATES, string="Status", required=True, default="draft",
        index=True, tracking=True, copy=False,
    )
    chair_id = fields.Many2one("res.partner", string="Chair of the meeting", tracking=True)
    secretary_id = fields.Many2one("res.partner", string="Secretary of "
                                                         "the meeting", tracking=True)

    # ------------------------------------------------------------------
    # L'avis
    # ------------------------------------------------------------------
    notice_min_days = fields.Integer(
        string="Minimum notice period (days)", default=10, tracking=True,
        help="C.C.Q. art. 346: at least 10 days before the meeting. A "
             "federal not-for-profit corporation (CNCA): at least 21 "
             "days. The organization's by-laws may provide otherwise.",
    )
    notice_max_days = fields.Integer(
        string="Maximum notice period (days)", default=45, tracking=True,
        help="C.C.Q. art. 346: at most 45 days before the meeting. A "
             "federal not-for-profit corporation (CNCA): at most 60 days, "
             "and 35 if the notice is sent by email; set 35 in that case.",
    )
    notice_date = fields.Date(
        string="Notice date", tracking=True, copy=False,
        help="Set by convening: the day the notice is sent. It cannot be "
             "entered, so that the notice period is counted from the "
             "actual sending day.",
    )
    notice_days = fields.Integer(string="Advance notice (days)", compute="_compute_notice_days")
    record_date = fields.Date(
        string="Record date", tracking=True, copy=False,
        help="Members in good standing on that day, in a voting category, "
             "make up the list of voters. CNCA: failing a date set by the "
             "board, it is the day before the notice is sent. In Québec, "
             "nothing requires setting one, but the list must be built "
             "before the notice: the record date states on which day.",
    )
    include_grace = fields.Boolean(
        string="Members in grace period vote", tracking=True,
        help="Unchecked by default: a member whose membership has expired "
             "is no longer in good standing, even during the grace "
             "period. Check it if the organization's by-laws provide "
             "otherwise.",
    )

    # ------------------------------------------------------------------
    # Quorum et procurations
    # ------------------------------------------------------------------
    quorum_mode = fields.Selection(
        QUORUM_MODES, string="Quorum", required=True, default="majority", tracking=True,
        help="By default, a majority of the voters (C.C.Q. art. 349, "
             "suppletive rules). By-laws often set a number (“15 members "
             "present”) or a percentage. The quorum counts voters "
             "present, on site or remote, and those represented by proxy.",
    )
    quorum_count = fields.Integer(string="Required number of voters", default=1, tracking=True)
    quorum_percent = fields.Float(
        string="Required percentage of voters", default=10.0, digits=(5, 2), tracking=True,
        help="At least this percentage of the voters on the list, rounded "
             "up to the next person.",
    )
    proxy_allowed = fields.Boolean(
        string="Proxies allowed", tracking=True,
        help="Unchecked by default. C.C.Q. art. 350: a member may be "
             "represented by written proxy, unless the by-laws exclude "
             "it. Many by-laws exclude it; check it only if yours allow "
             "it.",
    )
    proxy_max_per_holder = fields.Integer(
        string="Proxies per proxy holder (cap)", default=1, tracking=True,
        help="How many proxies the same person present can hold. Zero "
             "means no cap, not no proxies.",
    )

    # ------------------------------------------------------------------
    # Contenu
    # ------------------------------------------------------------------
    minutes = fields.Html(
        string="Minutes",
        help="Written during or after the meeting. They remain editable "
             "after closing: they are often approved at the next meeting.",
    )
    attachment_ids = fields.Many2many(
        "ir.attachment", "bf_membership_assembly_attachment_rel",
        "assembly_id", "attachment_id", string="Attached documents",
        help="Agenda, financial statements, draft by-law. They accompany "
             "the notice by email. C.C.Q. art. 347: the notice of the "
             "annual meeting is accompanied by the financial statements.",
    )
    voter_ids = fields.One2many("bf.membership.assembly.voter", "assembly_id", string="Voters")
    proposal_ids = fields.One2many("bf.membership.assembly.proposal", "assembly_id", string="Motions")

    # ------------------------------------------------------------------
    # Compteurs
    # ------------------------------------------------------------------
    voter_count = fields.Integer(string="Number of voters", compute="_compute_counts", store=True)
    present_count = fields.Integer(string="Attendees", compute="_compute_counts", store=True)
    remote_count = fields.Integer(string="Including remote", compute="_compute_counts", store=True)
    represented_count = fields.Integer(string="Proxies", compute="_compute_counts", store=True)
    voice_count = fields.Integer(
        string="Votes present or represented", compute="_compute_counts", store=True,
    )
    missing_representative_count = fields.Integer(
        string="Organizations without a delegate", compute="_compute_counts", store=True,
    )
    email_notice_count = fields.Integer(string="Notice by email", compute="_compute_counts", store=True)
    postal_notice_count = fields.Integer(string="Notice by post", compute="_compute_counts", store=True)
    quorum_required = fields.Integer(string="Required quorum", compute="_compute_counts", store=True)
    quorum_met = fields.Boolean(string="Quorum met", compute="_compute_counts", store=True)
    proposal_count = fields.Integer(string="Number of motions", compute="_compute_proposal_count")

    # ------------------------------------------------------------------
    # Calculs
    # ------------------------------------------------------------------

    def _tz(self):
        """Le fuseau de l'organisme : celui de la société, sinon de la personne.

        🔴 Une assemblée à 20 h 30 à Montréal tombe le LENDEMAIN en UTC, et
        c'est en UTC qu'Odoo range une date et heure. Compter le délai d'avis
        sur le jour UTC accepterait un avis de 9 jours pour 10.
        """
        self.ensure_one()
        return self.company_id.partner_id.tz or self.env.user.tz or DEFAULT_TZ

    def _local_datetime(self):
        self.ensure_one()
        if not self.date:
            return False
        try:
            tz = pytz.timezone(self._tz())
        except pytz.UnknownTimeZoneError:
            tz = pytz.timezone(DEFAULT_TZ)
        return pytz.utc.localize(self.date).astimezone(tz)

    def _meeting_day(self):
        """Le jour de l'assemblée, au fuseau de l'organisme."""
        self.ensure_one()
        local = self._local_datetime()
        return local.date() if local else False

    @api.depends("date", "company_id")
    @api.depends_context("lang")
    def _compute_date_label(self):
        for rec in self:
            local = rec._local_datetime()
            if not local:
                rec.date_label = ""
                continue
            rec.date_label = _(
                "%(day)s at %(time)s",
                day=format_date(rec.env, local.date(), date_format="EEEE d MMMM y"),
                time=local.strftime("%H:%M"),
            )

    @api.depends("date", "notice_date", "company_id")
    def _compute_notice_days(self):
        for rec in self:
            day = rec._meeting_day()
            rec.notice_days = (day - rec.notice_date).days if day and rec.notice_date else 0

    @api.depends(
        "voter_ids", "voter_ids.attendance", "voter_ids.has_voice",
        "voter_ids.notice_channel", "voter_ids.missing_representative",
        "quorum_mode", "quorum_count", "quorum_percent",
    )
    def _compute_counts(self):
        for rec in self:
            voters = rec.voter_ids
            present = voters.filtered(lambda v: v.attendance in ("onsite", "remote"))
            represented = voters.filtered(lambda v: v.attendance == "proxy" and v.has_voice)
            rec.voter_count = len(voters)
            rec.present_count = len(present)
            rec.remote_count = len(present.filtered(lambda v: v.attendance == "remote"))
            rec.represented_count = len(represented)
            rec.voice_count = len(voters.filtered("has_voice"))
            rec.missing_representative_count = len(voters.filtered("missing_representative"))
            rec.email_notice_count = len(voters.filtered(lambda v: v.notice_channel == "email"))
            rec.postal_notice_count = len(voters.filtered(lambda v: v.notice_channel == "post"))
            rec.quorum_required = rec._quorum_required(len(voters))
            rec.quorum_met = bool(voters) and rec.voice_count >= rec.quorum_required

    def _quorum_required(self, total):
        """Le nombre de voix qu'il faut, présentes ou représentées.

        La majorité, c'est PLUS de la moitié : 4 sur 8 ne la font pas, 5 oui.
        Le pourcentage s'arrondit à la personne supérieure, après un arrondi
        qui efface le bruit du calcul en virgule flottante (30 % de 10 donne
        3,0000000000000004, et la personne supérieure serait 4).
        """
        self.ensure_one()
        if self.quorum_mode == "count":
            return self.quorum_count
        if self.quorum_mode == "percent":
            return math.ceil(round(total * self.quorum_percent / 100.0, 6))
        return total // 2 + 1

    def _quorum_reached(self):
        """Le quorum, réévalué depuis les lignes de la liste plutôt que lu sur
        le compteur stocké : ce qui entre au registre corporatif se lit sur les
        présences elles-mêmes."""
        self.ensure_one()
        voters = self.voter_ids
        return bool(voters) and len(voters.filtered("has_voice")) >= self._quorum_required(len(voters))

    def _check_proxy_caps(self):
        """Aucune personne ne porte plus de procurations que le plafond, toutes
        ses lignes comprises (pour elle-même, et pour une organisation dont elle
        porte la voix).

        Les procurations se comptent par une recherche, pas par le cache du
        One2many : on compte ce qui est écrit, ligne qu'on vient d'écrire
        comprise.
        """
        Voter = self.env["bf.membership.assembly.voter"]
        for rec in self.filtered("proxy_max_per_holder"):
            proxies = Voter.search([("assembly_id", "=", rec.id), ("attendance", "=", "proxy")])
            counts = defaultdict(int)
            for proxy in proxies:
                person = proxy.proxy_holder_id.representative_id
                counts[person or proxy.proxy_holder_id] += 1
            for holder, held in counts.items():
                if held > rec.proxy_max_per_holder:
                    raise ValidationError(_(
                        "%(holder)s would hold %(n)s proxies; the cap is "
                        "%(cap)s per proxy holder, all of their lines "
                        "included.",
                        holder=holder.display_name, n=held, cap=rec.proxy_max_per_holder))

    def _compute_proposal_count(self):
        for rec in self:
            rec.proposal_count = len(rec.proposal_ids)

    # ------------------------------------------------------------------
    # Contrôles
    # ------------------------------------------------------------------

    @api.constrains("notice_min_days", "notice_max_days")
    def _check_notice_bounds(self):
        for rec in self:
            if rec.notice_min_days < 0 or rec.notice_max_days < rec.notice_min_days:
                raise ValidationError(_(
                    "The maximum notice period cannot be shorter than the "
                    "minimum, and no period can be negative."))

    @api.constrains("record_date", "date")
    def _check_record_date(self):
        for rec in self:
            day = rec._meeting_day()
            if rec.record_date and day and rec.record_date > day:
                raise ValidationError(_(
                    "The record date cannot be after the meeting: no vote "
                    "is held on a list drawn up after the fact."))

    @api.constrains("quorum_mode", "quorum_count", "quorum_percent")
    def _check_quorum(self):
        for rec in self:
            if rec.quorum_mode == "count" and rec.quorum_count < 1:
                raise ValidationError(_("A quorum by number requires at "
                                        "least one person."))
            if rec.quorum_mode == "percent" and not 0 < rec.quorum_percent <= 100:
                raise ValidationError(_("A quorum by percentage is "
                                        "between 0 and 100%."))

    @api.constrains("proxy_allowed", "proxy_max_per_holder")
    def _check_proxy_rules(self):
        """Les règles changent sous des procurations déjà reçues : on le dit."""
        for rec in self:
            if rec.proxy_max_per_holder < 0:
                raise ValidationError(_("The proxy cap cannot be negative."))
            proxies = rec.voter_ids.filtered(lambda v: v.attendance == "proxy")
            if proxies and not rec.proxy_allowed:
                raise ValidationError(_(
                    "%s proxy(ies) are already recorded: withdraw them "
                    "before disallowing proxies.", len(proxies)))
            # Par personne qui porte les procurations, comme le dit l'aide.
            rec._check_proxy_caps()

    # ------------------------------------------------------------------
    # Verrous
    # ------------------------------------------------------------------

    def _in_transition(self):
        """Vrai seulement dans une méthode de transition : la clé ET le
        superutilisateur. La clé seule vient peut-être d'un client RPC."""
        return bool(self.env.su and self.env.context.get(TRANSITION_KEY))

    def _keep_trace(self):
        """Le même enregistrement, sans les clés de contexte qui effaceraient sa
        trace, sauf quand le superutilisateur agit lui-même.

        🔴 `tracking_disable`, `mail_notrack` et `mail_create_nolog` font taire
        le suivi des champs et le message de création. Un client RPC les
        fournirait pour changer la date, le lieu ou la présidence d'une
        assemblée sans que le fil le dise. La garde porte sur la personne qui
        agit, pas sur `env.su` : les transitions écrivent en sudo et gardent
        le contexte de l'appel.
        """
        return keep_trace(self)

    def _transition(self, vals):
        """Écrit un changement d'état, avec ce qu'il emporte (la date de l'avis).

        🔴 Le droit d'écrire se vérifie ICI, dans le rôle de la personne qui
        clique, avant de passer en superutilisateur pour l'écriture elle-même :
        c'est le superutilisateur qui rend la clé de contexte valable, et il ne
        doit rien ouvrir à qui ne pouvait pas écrire l'assemblée.
        """
        self.check_access("write")
        return self.sudo().with_context(**{TRANSITION_KEY: True}).write(vals)

    @api.model_create_multi
    def create(self, vals_list):
        self = self._keep_trace()
        for vals in vals_list:
            check_computed_not_written(self, vals)
        records = super().create(vals_list)
        # Contrôlé sur ce qui a été créé, pas sur les valeurs reçues : un état
        # peut aussi venir d'une valeur par défaut passée dans le contexte.
        if not self._in_transition() and any(rec.state != "draft" for rec in records):
            raise UserError(_(
                "A meeting is created as a draft. It is then convened "
                "with its button, which checks the notice period and the "
                "attached documents."))
        if not self._in_transition() and any(rec.notice_date for rec in records):
            raise UserError(_(
                "The notice date is set by convening, on the day the "
                "notice is sent: it cannot be entered."))
        records._attach_documents()
        records._check_documents_readable()
        return records

    def _attach_documents(self):
        """Rattache à l'assemblée les documents qu'on vient d'y joindre.

        🔴 Une pièce jointe qui n'est rattachée à aucune fiche n'est lisible
        que par la personne qui l'a téléversée. Sans ce rattachement, l'agente
        qui ouvre une assemblée préparée par quelqu'un d'autre est refusée sur
        les états financiers, et c'est toute la fiche qui ne s'ouvre pas. Un
        essai joué en superutilisateur ne le voit pas.

        Seules les pièces encore orphelines ET téléversées par la personne qui
        écrit sont rattachées : ajouter l'identifiant de la pièce d'un autre à
        la liste ne doit pas permettre de se l'approprier.
        """
        for rec in self:
            orphans = rec.sudo().attachment_ids.filtered(
                lambda a: not a.res_id and a.create_uid.id == self.env.uid)
            if orphans:
                orphans.write({"res_model": rec._name, "res_id": rec.id})

    def _check_documents_readable(self):
        """🔴 Une pièce que la personne ne peut pas lire ne se joint pas.

        La pièce encore orpheline d'une autre personne n'est pas rattachée
        (voir `_attach_documents`), mais elle resterait à la liste, et l'avis
        par courriel l'enverrait aux membres. Le refus ne nomme pas la pièce.
        """
        if self.env.su:
            return
        pieces = self.attachment_ids
        # `_filter_attachment_access` applique la règle propre aux pièces : une
        # pièce orpheline ne se lit que par la personne qui l'a déposée.
        if pieces and self.env["ir.attachment"]._filter_attachment_access(pieces.ids) != pieces:
            raise UserError(_(
                "An attachment you cannot read cannot be attached to the "
                "meeting."))

    def _drop_withdrawn_recipients(self, composer):
        """Retire de l'envoi les membres qui ont retiré leur consentement aux
        avis par courriel, ou leur adresse, depuis la convocation.

        Leur avis part par la poste : la ligne passe à « Poste » tant que la
        liste le permet, et le fil le consigne.
        """
        lines = self.sudo().voter_ids.filtered(
            lambda v: v.member_id in composer.partner_ids and v.notice_channel == "email"
            and self._notice_channel_of(v.member_id) != "email")
        if not lines:
            return
        composer.partner_ids = composer.partner_ids - lines.member_id
        for assembly in lines.assembly_id:
            withdrawn = lines.filtered(lambda v, a=assembly: v.assembly_id == a)
            if assembly.state in ("draft", "convened"):
                withdrawn.with_context(**{SYNC_KEY: True}).write({"notice_channel": "post"})
            assembly._message_log(body=_(
                "Notice by post, not by email, for %s: consent to notices "
                "by email or the email address was withdrawn before "
                "sending.",
                ", ".join(withdrawn.member_id.mapped("name"))))

    def write(self, vals):
        """Gèle ce que l'avis, l'ouverture et la clôture ont fixé, et l'état lui-même.

        🔴 L'état ne s'écrit jamais directement, pas même par une personne
        responsable : il change par les méthodes de transition, qui font les
        contrôles (délai d'avis, documents joints, ordre des états). Sans ce
        verrou, ramener une assemblée close à « ouverte » rouvrirait ses
        propositions, et la ramener en brouillon permettrait de supprimer une
        assemblée tenue.

        Les transitions écrivent en superutilisateur avec `TRANSITION_KEY` :
        remettre une assemblée en brouillon efface la date de l'avis, ce que le
        gel interdirait sinon. La clé n'est pas lue hors du superutilisateur.
        """
        self = self._keep_trace()
        check_computed_not_written(self, vals)
        if not self._in_transition():
            if "notice_date" in vals and any(
                    rec.notice_date != fields.Date.to_date(vals["notice_date"]) for rec in self):
                raise UserError(_(
                    "The notice date is set by convening, on the day the "
                    "notice is sent: it cannot be entered."))
            if "state" in vals and any(rec.state != vals["state"] for rec in self):
                raise UserError(_(
                    "A meeting's status cannot be written: it changes "
                    "through its buttons (convene, open, close, cancel, "
                    "reset to draft), which run the checks."))
            for rec in self:
                if rec.state == "closed":
                    frozen = FROZEN_FROM_CLOSED & set(vals)
                elif rec.state == "open":
                    frozen = FROZEN_FROM_OPEN & set(vals)
                elif rec.state == "convened":
                    frozen = FROZEN_FROM_CONVENED & set(vals)
                else:
                    frozen = set()
                if frozen:
                    labels = ", ".join(sorted(
                        self._fields[f]._description_string(self.env) for f in frozen))
                    states = dict(self._fields["state"]._description_selection(self.env))
                    if rec.state == "closed":
                        raise UserError(_(
                            "Meeting “%(name)s” is closed: these fields "
                            "no longer change (%(fields)s). The minutes "
                            "and attached documents remain editable.",
                            name=rec.name, fields=labels))
                    raise UserError(_(
                        "Meeting “%(name)s” is %(state)s: these fields no "
                        "longer change (%(fields)s). To convene a "
                        "different meeting, reset it to draft and convene "
                        "it again.",
                        name=rec.name, state=states[rec.state].lower(), fields=labels))
        before = {}
        if {"minutes", "attachment_ids"} & vals.keys():
            before = {rec.id: (rec.minutes, rec.sudo().attachment_ids)
                      for rec in self if rec.state != "draft"}
        res = super().write(vals)
        if "attachment_ids" in vals:
            self._attach_documents()
            self._check_documents_readable()
        for rec in self.filtered(lambda a: a.id in before):
            rec._log_documents(*before[rec.id])
        return res

    def _log_documents(self, minutes_before, attachments_before):
        """Consigne au fil un changement du procès-verbal ou des documents joints.

        🔴 Ils restent modifiables après la clôture (le procès-verbal s'adopte
        souvent à l'assemblée suivante), et c'est ce qui les rend contestables :
        dès la convocation, chaque changement laisse sa trace, au nom de la
        personne, avec le nom de chaque pièce ajoutée ou retirée.
        """
        self.ensure_one()
        lines = []
        if (self.minutes or "") != (minutes_before or ""):
            lines.append(_("Minutes edited."))
        attachments = self.sudo().attachment_ids
        added, removed = attachments - attachments_before, attachments_before - attachments
        if added:
            lines.append(_("Attachment added: %s.", ", ".join(added.mapped("name"))))
        if removed:
            lines.append(_("Attachment removed: %s.", ", ".join(removed.mapped("name"))))
        if lines:
            self._message_log(body=" ".join(lines))

    def unlink(self):
        if any(rec.state not in ("draft", "cancelled") for rec in self):
            raise UserError(_(
                "A convened or held meeting cannot be deleted: cancel it, "
                "or keep it on record."))
        return super().unlink()

    # ------------------------------------------------------------------
    # La liste des votants
    # ------------------------------------------------------------------

    def _eligible_voters(self):
        """Les membres qui votent, à la date de référence.

        Rend {partenaire: (adhésion, en grâce)}.

        🔴 Ne passe PAS par `bf.membership._covers()`, qui exige l'état « en
        règle » AUJOURD'HUI. Une adhésion qui couvrait la date de référence et
        que la passe quotidienne a fait échoir depuis (état « échue ») compte
        bel et bien : sa personne était en règle ce jour-là.

        Une adhésion compte si elle a été acceptée et réglée (payée ou
        exemptée), si sa période couvre la date de référence, et si sa
        catégorie vote. La date du paiement, elle, n'est pas lue : le registre
        ne sait pas toujours quand l'argent est arrivé, et exclure un membre
        parce que sa trésorière a noté le chèque en retard le priverait de son
        vote sur une erreur de saisie.

        Un retrait daté au plus tard le jour de l'assemblée sort la personne de
        la liste : elle n'est plus membre quand on vote.
        """
        self.ensure_one()
        if not self.record_date:
            raise UserError(_(
                "Set the record date: it determines who votes. CNCA: "
                "failing a date set by the board, it is the day before "
                "the notice is sent."))
        day = self.record_date
        meeting_day = self._meeting_day()
        Membership = self.env["bf.membership"]
        memberships = Membership.search([
            ("company_id", "=", self.company_id.id),
            ("state", "in", ("active", "expired", "withdrawn")),
            ("payment_state", "in", ("paid", "exempt")),
            ("date_start", "<=", day),
        ])
        by_partner = defaultdict(lambda: Membership)
        for membership in memberships:
            by_partner[membership.partner_id] |= membership

        def still_member(m):
            if m.state != "withdrawn":
                return True
            return bool(m.withdrawal_date and meeting_day and m.withdrawal_date > meeting_day)

        eligible = {}
        for partner, mships in by_partner.items():
            covering = mships.filtered(
                lambda m: still_member(m) and (not m.date_end or m.date_end >= day))
            if covering:
                voting = covering.filtered(lambda m: m.type_id.voting)
                if voting:
                    eligible[partner] = (voting.sorted("date_start")[-1], False)
                # Une adhésion en cours dans une catégorie sans vote l'emporte
                # sur une grâce : la personne est membre, et elle ne vote pas.
                continue
            if not self.include_grace:
                continue
            last = mships.filtered(
                lambda m: m.state in ("active", "expired") and m.date_end and m.date_end < day
            ).sorted("date_end")[-1:]
            if not last or not last.type_id.voting:
                continue
            if day > last.date_end + timedelta(days=last.type_id.grace_days):
                continue
            withdrawn_after = partner.membership_ids.filtered(
                lambda m: m.company_id == self.company_id and m.state == "withdrawn"
                and m.withdrawal_date and m.withdrawal_date >= last.date_start)
            if withdrawn_after:
                continue
            eligible[partner] = (last, True)
        return eligible

    def _sync_voters(self):
        """Ajoute les nouveaux votants, retire ceux qui ne le sont plus.

        Une ligne déjà là garde ce qu'on y a saisi (présence, procuration,
        personne qui vote) : rebâtir la liste après avoir corrigé une adhésion
        ne doit pas effacer les procurations reçues.

        Les lignes viennent du calcul des votants admissibles : elles s'écrivent
        en superutilisateur avec `SYNC_KEY`, après le contrôle du droit de la
        personne, et ne sont ni recontrôlées une à une ni tracées comme un
        ajout à la main.
        """
        self.ensure_one()
        day = self.record_date
        eligible = self._eligible_voters()
        Voter = self.env["bf.membership.assembly.voter"]
        Voter.check_access("create")
        self.voter_ids.check_access("write")
        synced = Voter.sudo().with_context(**{SYNC_KEY: True})
        stale = self.voter_ids.filtered(lambda v: v.member_id not in eligible)
        holding = stale.filtered("proxy_received_ids")
        if holding:
            raise UserError(_(
                "%s no longer votes on the record date but holds proxies: "
                "withdraw them first.",
                ", ".join(holding.mapped("display_name"))))
        stale.check_access("unlink")
        removed = ", ".join(stale.member_id.mapped("name"))
        synced.browse(stale.ids).unlink()
        existing = {v.member_id: v for v in self.voter_ids}
        to_create = []
        for partner in sorted(eligible, key=lambda p: (p.name or "").lower()):
            membership, in_grace = eligible[partner]
            representative = partner._voting_representatives(day)[:1] if partner.is_company else partner
            line = existing.get(partner)
            if line:
                vals = {}
                if line.membership_id != membership:
                    vals["membership_id"] = membership.id
                if line.in_grace != in_grace:
                    vals["in_grace"] = in_grace
                if not line.representative_id and representative:
                    vals["representative_id"] = representative.id
                if vals:
                    synced.browse(line.id).write(vals)
                continue
            to_create.append({
                "assembly_id": self.id,
                "member_id": partner.id,
                "membership_id": membership.id,
                "in_grace": in_grace,
                "representative_id": representative.id or False,
            })
        added = synced.create(to_create)
        self._refresh_notice_channels()
        body = _(
            "List of voters built on the record date of %(day)s: %(n)s "
            "voter(s), including %(orgs)s organization(s) and %(missing)s "
            "without a voting delegate.",
            day=format_date(self.env, day), n=len(self.voter_ids),
            orgs=len(self.voter_ids.filtered("is_organization")),
            missing=len(self.voter_ids.filtered("missing_representative")))
        # Une liste rebâtie nomme qui elle retire et qui elle ajoute : après la
        # convocation, c'est un membre convoqué qui sort de la liste.
        if removed:
            body += " " + _("Removed from the list: %s.", removed)
        if added and self.state != "draft":
            body += " " + _("Added to the list: %s.", ", ".join(added.member_id.mapped("name")))
        self._message_log(body=body)

    def _refresh_notice_channels(self):
        """Courriel si le membre y a consenti et a une adresse ; la poste sinon.

        Pour une organisation membre, c'est l'organisation qui est convoquée :
        son consentement et son courriel comptent, pas ceux de son délégué.

        Une fois l'assemblée convoquée, une ligne qui a son canal le garde :
        il dit comment l'avis a été donné, et une liste rebâtie après la
        convocation ne le réécrit pas. Seule une ligne nouvelle reçoit le sien.
        """
        synced = self.voter_ids.sudo().with_context(**{SYNC_KEY: True})
        for voter in synced:
            if voter.notice_channel and self.state != "draft":
                continue
            channel = self._notice_channel_of(voter.member_id)
            if voter.notice_channel != channel:
                voter.notice_channel = channel

    @api.model
    def _notice_channel_of(self, member):
        """Le canal de l'avis d'un membre : le courriel s'il y a consenti et a
        une adresse, la poste sinon."""
        return "email" if member.notice_email_consent and member.email else "post"

    def action_build_voters(self):
        for rec in self:
            if rec.state not in ("draft", "convened"):
                raise UserError(_("The list of voters has been frozen "
                                  "since the meeting opened."))
            rec._sync_voters()
        return True

    # ------------------------------------------------------------------
    # La convocation
    # ------------------------------------------------------------------

    def _check_notice_delay(self, notice_date):
        self.ensure_one()
        day = self._meeting_day()
        days = (day - notice_date).days
        if days < self.notice_min_days:
            raise UserError(_(
                "A notice dated %(notice)s leaves only %(days)s day(s) "
                "before the meeting of %(day)s; at least %(min)s are "
                "required. Postpone the meeting.",
                notice=format_date(self.env, notice_date), days=days,
                day=format_date(self.env, day), min=self.notice_min_days))
        if days > self.notice_max_days:
            raise UserError(_(
                "A notice dated %(notice)s precedes the meeting of "
                "%(day)s by %(days)s days; at most %(max)s are allowed. A "
                "notice sent too early is no better than a late one: "
                "convene later.",
                notice=format_date(self.env, notice_date), days=days,
                day=format_date(self.env, day), max=self.notice_max_days))

    def action_convene(self):
        """Fixe l'avis et ouvre le compositeur. N'ENVOIE RIEN.

        🔴 Aucun courriel ne part d'ici. Le compositeur s'ouvre pré-rempli vers
        les membres qui ont consenti aux avis par courriel, avec les documents
        joints, et c'est la personne qui clique sur Envoyer. Une convocation
        envoyée par erreur à 800 membres ne se rattrape pas.

        La convocation est l'acte de donner l'avis, par courriel ou par la
        poste : l'état passe à « convoquée » ici, et la liste des avis à poster
        reste au bouton « Avis par la poste ».
        """
        self.ensure_one()
        if self.state != "draft":
            raise UserError(_("Only a draft meeting can be convened."))
        # 🔴 Le jour réel de l'envoi, jamais une date saisie : une date de l'avis
        # antidatée ferait passer le délai minimal à un avis parti trop tard.
        notice_date = fields.Date.context_today(self)
        self._check_notice_delay(notice_date)
        if self.kind == "annual" and not self.attachment_ids:
            raise UserError(_(
                "The notice of the annual meeting is accompanied by the "
                "financial statements (C.C.Q. art. 347). Attach them "
                "before convening."))
        self._sync_voters()
        if not self.voter_ids:
            raise UserError(_(
                "No member votes on the record date: there is no one to "
                "convene."))
        self._transition({
            "state": "convened",
            "notice_date": notice_date,
        })
        self._message_log(body=_(
            "Notice dated %(notice)s, %(days)s days before the meeting: "
            "%(email)s by email (to be sent from the composer), %(post)s "
            "by post.",
            notice=format_date(self.env, notice_date), days=self.notice_days,
            email=self.email_notice_count, post=self.postal_notice_count))
        if self.email_notice_count:
            return self.action_notice_email()
        return self.action_view_postal_notices()

    def action_notice_email(self):
        """Le compositeur, pré-rempli. C'est tout.

        🔴 `mail_post_autofollow` est forcé à faux : sinon chaque membre
        convoqué devient abonné de l'assemblée, et chaque note interne écrite
        ensuite sur le fil lui partirait par courriel.
        """
        self.ensure_one()
        if self.state != "convened":
            raise UserError(_("The notice by email is sent once the "
                              "meeting is convened."))
        partners = self.voter_ids.filtered(lambda v: v.notice_channel == "email").member_id
        if not partners:
            raise UserError(_("No member has consented to notices by email."))
        template = self.env.ref(
            "bf_membership_assembly.mail_template_assembly_notice", raise_if_not_found=False)
        return {
            "type": "ir.actions.act_window",
            "name": _("Notice of meeting"),
            "res_model": "mail.compose.message",
            "view_mode": "form",
            "views": [(False, "form")],
            "target": "new",
            "context": {
                "default_model": self._name,
                "default_res_ids": self.ids,
                "default_composition_mode": "comment",
                "default_template_id": template.id if template else False,
                "default_partner_ids": partners.ids,
                "default_attachment_ids": self.attachment_ids.ids,
                "mail_post_autofollow": False,
                NOTICE_KEY: True,
            },
        }

    def _send_notice_individually(self, composer):
        """Envoie l'avis membre par membre : un courriel par personne, à son seul nom.

        🔴 Aucun message partagé ne porte la liste des destinataires. Un
        message posté au fil avec ses destinataires se lit par chacun d'eux, y
        compris une personne employée sans le rôle Membres qui a été convoquée,
        et par un membre au portail : la liste entière des convoqués serait
        lisible. Ici, chaque courriel naît seul, avec la mise en page de l'avis,
        dans la langue de l'organisme, avec les pièces, et sans le pré-en-tête
        « Communication interne » (le sous-type du rendu est vide, comme pour un
        courriel de modèle). Le fil de l'assemblée reçoit une note de décompte
        qui ne nomme personne ; les destinataires se lisent, pour le rôle
        Membres, sur la liste des votants.
        """
        self.ensure_one()
        self.check_access("write")
        # 🔴 L'avis part d'une assemblée convoquée, et à ses seuls membres à aviser
        # par courriel : un compositeur relu ou un contexte forgé ne l'envoient ni
        # depuis un brouillon ni à une personne hors de la liste.
        if self.state != "convened":
            raise UserError(_("The notice by email is sent once the "
                              "meeting is convened."))
        recipients = composer.partner_ids
        email_lines = self.sudo().voter_ids.filtered(lambda v: v.notice_channel == "email")
        strangers = recipients - email_lines.member_id
        if strangers:
            raise UserError(_(
                "%s is not on the list of voters to be notified by email: "
                "the notice of meeting is not sent to them. Remove this "
                "person from the recipients.",
                ", ".join(strangers.mapped("display_name"))))
        # 🔴 Le contexte du compositeur porte ses valeurs par défaut, dont la liste
        # entière des destinataires : chaque courriel, et son message, les
        # reprendraient. Elles se retirent avant de créer quoi que ce soit.
        self = self.with_context(clean_context(self.env.context))
        # Un membre à aviser par courriel retiré du compositeur, et qui n'a pas
        # encore reçu l'avis de cette convocation, ne reçoit rien par courriel :
        # son avis passe à la poste, et le fil le nomme. Sinon sa ligne dirait
        # « Courriel » sans qu'aucun avis lui soit parti. Un membre déjà avisé
        # (un renvoi à une seule personne, par exemple) garde son canal et sa
        # date d'envoi.
        left_out = email_lines.filtered(lambda v: v.member_id not in recipients)
        already = left_out.filtered("notice_sent_at")
        missing = left_out - already
        if missing:
            missing.with_context(**{SYNC_KEY: True}).write({"notice_channel": "post"})
            self._message_log(body=_(
                "Notice by post, not by email, for %s: removed from the "
                "email recipients before sending.",
                ", ".join(missing.member_id.mapped("name"))))
        if not recipients:
            raise UserError(_("No member to notify by email."))
        template = self.env.ref("bf_membership_assembly.mail_template_assembly_notice", raise_if_not_found=False)
        layout = (template and template.email_layout_xmlid) or "mail.mail_notification_light"
        # Les pièces ajoutées dans le compositeur se rattachent à l'assemblée,
        # comme Odoo le fait pour un message posté : seulement celles de la
        # personne qui envoie.
        pieces = composer.attachment_ids
        added = pieces.sudo().filtered(
            lambda a: (a.res_model == composer._name or not a.res_id) and a.create_uid == self.env.user)
        if added:
            added.write({"res_model": self._name, "res_id": self.id})
        lang = self.company_id.partner_id.lang or self.env.lang
        model = self.env["ir.model"]._get(self._name).with_context(lang=lang)
        body = model.env["ir.qweb"]._render(layout, {
            "message": self.env["mail.message"].sudo().new({"body": composer.body, "record_name": self.display_name}),
            "subtype": self.env["mail.message.subtype"].sudo(),
            "model_description": model.display_name,
            "record": self,
            "record_name": False,
            "subtitles": False,
            "company": self.company_id,
            "email_add_signature": False,
            "signature": "",
            "website_url": "",
            "is_html_empty": is_html_empty,
        }, minimal_qcontext=True, raise_if_not_found=False) or composer.body
        body = self.env["mail.render.mixin"]._replace_local_links(body)
        mails = self.env["mail.mail"].sudo().create([{
            "subject": composer.subject,
            "body_html": body,
            "email_from": composer.email_from,
            "reply_to": composer.reply_to,
            "mail_server_id": composer.mail_server_id.id,
            "recipient_ids": [Command.set(partner.ids)],
            "attachment_ids": [Command.set(pieces.ids)],
            "model": self._name,
            "res_id": self.id,
            "auto_delete": template.auto_delete if template else True,
        } for partner in recipients])
        self.env.ref("mail.ir_cron_mail_scheduler_action").sudo()._trigger()
        # La preuve de l'envoi, ligne par ligne : elle reste quand les courriels,
        # une fois partis, s'effacent.
        sent_at = fields.Datetime.now()
        email_lines.filtered(lambda v: v.member_id in recipients).with_context(
            **{SYNC_KEY: True}).write({"notice_sent_at": sent_at})
        body = _(
            "Notice of meeting sent by email to %(n)s member(s), by "
            "%(who)s, one email per person. Each line of the list of "
            "voters carries the date its notice was sent.", n=len(mails), who=self.env.user.name)
        if already:
            # Un renvoi : le fil dit que les autres membres avaient déjà reçu
            # l'avis, et quand, sans les nommer.
            days = sorted({fields.Datetime.context_timestamp(self, d).date()
                           for d in already.mapped("notice_sent_at")})
            body += " " + _(
                "%(m)s other member(s), already notified by email "
                "(%(days)s), did not receive this resend and keep their "
                "sending date.",
                m=len(already), days=", ".join(format_date(self.env, d) for d in days))
        log = self._message_log(body=body)
        return mails, log

    def action_view_postal_notices(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Notice by post"),
            "res_model": "bf.membership.assembly.voter",
            "view_mode": "list",
            "views": [(self.env.ref("bf_membership_assembly.view_assembly_voter_postal_list").id, "list")],
            "domain": [("assembly_id", "=", self.id), ("notice_channel", "=", "post")],
            "context": {"create": False},
        }

    def action_view_voters(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Voters"),
            "res_model": "bf.membership.assembly.voter",
            "view_mode": "list",
            "domain": [("assembly_id", "=", self.id)],
            "context": {"create": False, "default_assembly_id": self.id},
        }

    def action_view_proposals(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Motions"),
            "res_model": "bf.membership.assembly.proposal",
            "view_mode": "list,form",
            "domain": [("assembly_id", "=", self.id)],
            "context": {"default_assembly_id": self.id},
        }

    # ------------------------------------------------------------------
    # Tenue
    # ------------------------------------------------------------------

    def action_open(self):
        """Ouvre l'assemblée et gèle la liste des votants.

        Le quorum n'empêche pas l'ouverture : c'est la présidence qui le
        constate, et une assemblée sans quorum s'ouvre pour s'ajourner. Le
        chiffre est versé au fil au moment de l'ouverture.
        """
        for rec in self:
            if rec.state != "convened":
                raise UserError(_("Only a convened meeting can be opened."))
            # Le plafond se recontrôle avant que la présidence constate le
            # quorum : les voix portées en trop le fausseraient.
            rec._check_proxy_caps()
            rec._transition({"state": "open"})
            rec._message_log(body=_(
                "Meeting opened. Votes present or represented: %(voices)s "
                "out of %(voters)s; required quorum: %(required)s "
                "(%(verdict)s).",
                voices=rec.voice_count, voters=rec.voter_count, required=rec.quorum_required,
                verdict=_("met") if rec.quorum_met else _("not met")))
        return True

    def action_close(self):
        for rec in self:
            if rec.state != "open":
                raise UserError(_("Only an open meeting can be closed."))
            # La garde des voix dans la salle joue à la saisie ; des présences
            # retirées ensuite la feraient mentir. Elle rejoue à la clôture.
            for proposal in rec.proposal_ids.filtered(lambda p: p.vote_mode == "show_of_hands"):
                counted = proposal.votes_for + proposal.votes_against + proposal.votes_abstain
                if counted > rec.voice_count:
                    raise UserError(_(
                        "“%(proposal)s” has %(counted)s votes for "
                        "%(voices)s voters present or represented. "
                        "Correct the attendance or the count before "
                        "closing.", proposal=proposal.name, counted=counted,
                        voices=rec.voice_count))
            rec._transition({"state": "closed"})
            lines = Markup("").join(
                Markup("<li>%s : %s</li>") % (p.name, p._result_label())
                for p in rec.proposal_ids)
            rec._message_log(body=Markup("<p>%s</p><ul>%s</ul>") % (
                _("Meeting closed. Motions and attendance no longer change."), lines))
        return True

    def action_cancel(self):
        for rec in self:
            if rec.state not in ("draft", "convened"):
                raise UserError(_("An open or closed meeting cannot be "
                                  "cancelled."))
            rec._transition({"state": "cancelled"})
        return True

    def action_reset_draft(self):
        """Revenir en brouillon efface la date de l'avis : on convoquera de nouveau.

        Les dates d'envoi de l'avis précédent s'effacent aussi des lignes : elles
        prouvaient l'avis d'une convocation qui n'a plus cours, et la prochaine
        convocation doit partir de nouveau à chacun. Le fil le consigne.
        """
        for rec in self:
            if rec.state not in ("convened", "cancelled"):
                raise UserError(_("Only a convened or cancelled meeting "
                                  "can be reset to draft."))
            rec._transition({
                "state": "draft",
                "notice_date": False,
            })
            sent = rec.sudo().voter_ids.filtered("notice_sent_at")
            if sent:
                sent.with_context(**{SYNC_KEY: True}).write({"notice_sent_at": False})
                rec._message_log(body=_(
                    "Reset to draft: the sending dates of the previous "
                    "notice have been cleared from %s line(s); the next "
                    "convening will send it again.",
                    len(sent)))
        return True
