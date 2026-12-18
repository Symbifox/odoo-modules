from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import format_date

from .guard import check_computed_not_written

ATTENDANCE = [
    ("absent", "Absent"),
    ("onsite", "On site"),
    ("remote", "Remote"),
    ("proxy", "By proxy"),
]
PRESENT = ("onsite", "remote")

# La liste elle-même : qui vote, en vertu de quelle adhésion, par quelle
# personne. Gelée à l'ouverture. L'assemblée d'une ligne, elle, ne change
# jamais, et le canal de l'avis ne change plus une fois l'avis donné.
STRUCTURE_FIELDS = {
    "assembly_id", "member_id", "membership_id", "in_grace",
    "representative_id", "notice_channel",
}
# Ce qui se constate à la porte et pendant l'assemblée. Gelé à la clôture.
ATTENDANCE_FIELDS = {"attendance", "proxy_holder_id", "note"}

# Ce que la liste calcule pour chaque ligne, comme pour une ligne bâtie depuis
# le registre : ni une saisie ni une valeur par défaut du contexte ne les
# fixent.
LIST_FIELDS = {"in_grace", "notice_channel"}
# La preuve de l'avis par courriel : posée par l'envoi, jamais saisie.
NOTICE_PROOF_FIELDS = {"notice_sent_at"}

# Ce qui se constate à la porte et se consigne au fil de l'assemblée à chaque
# changement : la présence, le mandataire, la personne qui vote.
TRACED_FIELDS = ("attendance", "proxy_holder_id", "representative_id")

# La clé de contexte de la liste bâtie depuis le registre. 🔴 Elle ne vaut
# qu'en superutilisateur, comme celle des transitions de l'assemblée : un
# client RPC la mettrait dans son contexte pour échapper au fil.
SYNC_KEY = "bf_assembly_voter_sync"


class AssemblyVoter(models.Model):
    """Une ligne de la liste des votants : un membre, une voix.

    🔴 Une organisation membre tient UNE ligne, quel que soit le nombre de ses
    délégués. C'est le membre qui a la voix ; la personne qui l'exerce est son
    délégué votant en fonction (`representative_id`). Compter une ligne par
    délégué donnerait à l'organisation autant de voix qu'elle nomme de
    personnes.

    Une organisation sans délégué votant en fonction garde sa ligne (elle est
    membre et elle a droit à l'avis), mais la ligne le signale : personne ne
    peut s'y dire présent tant qu'un délégué n'est pas nommé.
    """

    _name = "bf.membership.assembly.voter"
    _description = "Meeting voter"
    _order = "assembly_id, member_id, id"
    _rec_names_search = ["member_id.name", "representative_id.name", "member_id.member_number"]

    assembly_id = fields.Many2one(
        "bf.membership.assembly", string="Meeting", required=True,
        ondelete="cascade", index=True,
    )
    company_id = fields.Many2one(related="assembly_id.company_id", store=True, index=True)
    assembly_state = fields.Selection(related="assembly_id.state", string="Meeting "
                                                                          "status")
    member_id = fields.Many2one(
        "res.partner", string="Member", required=True, index=True, ondelete="restrict",
    )
    member_number = fields.Char(related="member_id.member_number", string="Member "
                                                                          "number")
    is_organization = fields.Boolean(related="member_id.is_company", string="Organization")
    street = fields.Char(related="member_id.street", string="Address")
    street2 = fields.Char(related="member_id.street2", string="Address "
                                                              "(continued)")
    city = fields.Char(related="member_id.city", string="City")
    zip = fields.Char(related="member_id.zip", string="Postal code")
    membership_id = fields.Many2one(
        "bf.membership", string="Membership", ondelete="restrict",
        help="The membership that covered the record date and gives the vote.",
    )
    in_grace = fields.Boolean(
        string="In grace period",
        help="Included because the meeting admits members in grace "
             "period: their membership had expired on the record date, "
             "within the grace period.",
    )
    representative_id = fields.Many2one(
        "res.partner", string="Person voting", ondelete="restrict",
        help="The member themselves, or, for an organization, its voting "
             "delegate in office.",
    )
    allowed_representative_ids = fields.Many2many(
        "res.partner", string="People allowed to vote",
        compute="_compute_allowed_representatives",
    )
    missing_representative = fields.Boolean(
        string="Without a voting delegate", compute="_compute_missing_representative", store=True,
    )
    notice_channel = fields.Selection(
        [("email", "Email"), ("post", "Post")], string="Notice by", readonly=True,
        help="Set when the meeting is convened: email if the member has "
             "consented to notices by email and has an address, post "
             "otherwise. It does not change afterwards, because it states "
             "how notice was given.",
    )
    notice_sent_at = fields.Datetime(
        string="Notice emailed on", readonly=True, copy=False,
        help="Set when the notice is sent, line by line: it is the proof "
             "that the notice was sent to this member, and when. It does "
             "not depend on the emails, which are deleted once sent, and "
             "it cannot be entered.",
    )
    attendance = fields.Selection(ATTENDANCE, string="Attendance", required=True, default="absent")
    proxy_holder_id = fields.Many2one(
        "bf.membership.assembly.voter", string="Proxy holder", index=True, ondelete="set null",
        help="The voter present who holds this member's written proxy.",
    )
    proxy_received_ids = fields.One2many(
        "bf.membership.assembly.voter", "proxy_holder_id", string="Proxies "
                                                                  "received",
    )
    proxy_received_count = fields.Integer(
        string="Proxies held", compute="_compute_proxy_received_count",
    )
    has_voice = fields.Boolean(
        string="Vote exercised", compute="_compute_has_voice", store=True,
        help="Attendance recorded, on site or remote, or proxy given to a "
             "proxy holder whose attendance is recorded.",
    )
    note = fields.Char(string="Note")

    _sql_constraints = [
        ("assembly_member_uniq", "unique(assembly_id, member_id)",
         "This member is already on the list of voters of this meeting."),
    ]

    # ------------------------------------------------------------------
    # Calculs
    # ------------------------------------------------------------------

    @api.depends("member_id", "representative_id")
    @api.depends_context("lang")
    def _compute_display_name(self):
        for rec in self:
            if rec.member_id.is_company and rec.representative_id:
                rec.display_name = _(
                    "%(person)s for %(org)s",
                    person=rec.representative_id.name or "", org=rec.member_id.name or "")
            else:
                rec.display_name = rec.member_id.name or ""

    @api.depends("member_id", "assembly_id.record_date", "assembly_id.date")
    def _compute_allowed_representatives(self):
        """Le membre lui-même, ou les délégués votants de l'organisation en
        fonction à la date de référence ou le jour de l'assemblée : un délégué
        remplacé entre les deux ne prive pas l'organisation de sa voix."""
        Partner = self.env["res.partner"]
        for rec in self:
            member = rec.member_id
            if not member:
                rec.allowed_representative_ids = Partner
                continue
            if not member.is_company:
                rec.allowed_representative_ids = member
                continue
            allowed = Partner
            assembly = rec.assembly_id
            days = [assembly.record_date, assembly._meeting_day() if assembly else False]
            for day in filter(None, days):
                allowed |= member._voting_representatives(day)
            rec.allowed_representative_ids = allowed

    @api.depends("member_id.is_company", "representative_id")
    def _compute_missing_representative(self):
        for rec in self:
            rec.missing_representative = bool(rec.member_id.is_company and not rec.representative_id)

    @api.depends("proxy_received_ids")
    def _compute_proxy_received_count(self):
        for rec in self:
            rec.proxy_received_count = len(rec.proxy_received_ids)

    @api.depends("attendance", "proxy_holder_id.attendance")
    def _compute_has_voice(self):
        for rec in self:
            rec.has_voice = rec.attendance in PRESENT or (
                rec.attendance == "proxy" and rec.proxy_holder_id.attendance in PRESENT)

    # ------------------------------------------------------------------
    # Contrôles
    # ------------------------------------------------------------------

    def _in_sync(self):
        """Vrai seulement quand la liste se bâtit depuis le registre : la clé
        ET le superutilisateur."""
        return bool(self.env.su and self.env.context.get(SYNC_KEY))

    @api.constrains("member_id", "membership_id")
    def _check_member_is_eligible(self):
        """🔴 Une ligne dit vrai : son adhésion est celle du membre, et le membre
        vote à la date de référence.

        La liste se bâtit depuis le registre, mais une ligne peut aussi se
        créer directement, par un appel RPC ou un import. Sans ce contrôle,
        une personne qui n'est pas membre entrerait à la liste en citant
        l'adhésion d'une autre. La liste bâtie depuis le registre n'est pas
        recontrôlée : ses lignes viennent du même calcul.
        """
        if self._in_sync():
            return
        for assembly in self.assembly_id:
            eligible = assembly._eligible_voters()
            for rec in self.filtered(lambda v, a=assembly: v.assembly_id == a):
                if not rec.membership_id:
                    raise ValidationError(_(
                        "The line for %s must cite the membership that "
                        "gives them their vote.",
                        rec.member_id.name))
                if rec.membership_id.partner_id != rec.member_id:
                    raise ValidationError(_(
                        "Membership “%(membership)s” is not that of "
                        "%(member)s: a vote comes from the member's own "
                        "membership.",
                        membership=rec.membership_id.display_name, member=rec.member_id.name))
                if rec.member_id not in eligible:
                    raise ValidationError(_(
                        "%(member)s does not vote on the record date of "
                        "%(day)s: no settled membership, in a voting "
                        "category, covers that day.",
                        member=rec.member_id.name, day=format_date(self.env, assembly.record_date)))

    @api.constrains("attendance", "representative_id")
    def _check_presence_has_a_person(self):
        """Une présence, et une procuration, demandent une personne qui vote.

        Une organisation sans délégué votant ne se dit ni présente ni
        représentée : personne n'a qualité pour signer sa procuration.
        """
        for rec in self:
            if rec.attendance in PRESENT + ("proxy",) and not rec.representative_id:
                raise ValidationError(_(
                    "%s has no voting delegate: appoint one before "
                    "recording the organization as present or represented.", rec.member_id.name))

    @api.constrains("representative_id", "member_id")
    def _check_representative(self):
        for rec in self:
            if not rec.representative_id:
                continue
            if not rec.member_id.is_company and rec.representative_id != rec.member_id:
                raise ValidationError(_(
                    "An individual member votes in person; to be "
                    "represented, they give a proxy."))
            if rec.member_id.is_company and rec.representative_id not in rec.allowed_representative_ids:
                raise ValidationError(_(
                    "%(person)s is not a voting delegate of %(org)s in "
                    "office on the record date or on the day of the "
                    "meeting.",
                    person=rec.representative_id.name, org=rec.member_id.name))

    @api.constrains("attendance", "proxy_holder_id", "representative_id")
    def _check_proxy(self):
        """Une procuration va à un votant présent, une seule fois, sans relais.

        🔴 Pas en chaîne. Si B porte la procuration de A, B ne peut pas à son
        tour donner la sienne : A serait représenté par quelqu'un qu'il n'a pas
        choisi, et la voix de A se déplacerait sans écrit. Le contrôle joue
        dans les deux sens : vers un mandataire qui a lui-même donné sa
        procuration, et depuis un votant qui porte déjà celles des autres.

        Les comptes passent par `search_count`, pas par le cache du One2many :
        on compte ce qui est écrit, y compris la ligne qu'on vient d'écrire.
        """
        for rec in self:
            assembly = rec.assembly_id
            held = self.search_count([("proxy_holder_id", "=", rec.id), ("attendance", "=", "proxy")])
            if held and rec.attendance not in PRESENT:
                raise ValidationError(_(
                    "%(name)s holds %(n)s proxy(ies): withdraw them "
                    "before recording an absence or a proxy on this line. "
                    "A proxy cannot be passed on in a chain.",
                    name=rec.display_name, n=held))
            if rec.attendance != "proxy":
                continue
            if not assembly.proxy_allowed:
                raise ValidationError(_(
                    "Proxies are not allowed at this meeting. If the "
                    "by-laws allow them, check “Proxies allowed” on the "
                    "meeting."))
            holder = rec.proxy_holder_id
            if not holder:
                raise ValidationError(_("A proxy names its proxy holder."))
            if holder == rec:
                raise ValidationError(_("A proxy cannot be given to oneself."))
            if holder.assembly_id != assembly:
                raise ValidationError(_("The proxy holder must be on the "
                                        "list of voters of the same "
                                        "meeting."))
            if holder.attendance == "proxy":
                raise ValidationError(_(
                    "%s has already given their own proxy: a proxy cannot "
                    "be passed on in a chain.", holder.display_name))
            if holder.attendance not in PRESENT:
                raise ValidationError(_(
                    "The attendance of %s is not recorded: the proxy "
                    "holder must be present, on site or remote.", holder.display_name))
        # 🔴 Le plafond se compte par PERSONNE qui porte les procurations, sur
        # toutes ses lignes : pour elle-même, et comme personne qui vote pour
        # une organisation. Il se recompte aussi quand la personne qui vote
        # d'une ligne change : la ligne emporte les procurations qu'elle porte.
        self.assembly_id._check_proxy_caps()

    # ------------------------------------------------------------------
    # Verrous
    # ------------------------------------------------------------------

    @api.model
    def _normalize_vals(self, vals):
        """Une ligne qui n'est pas « par procuration » n'a pas de mandataire."""
        if "attendance" in vals and vals["attendance"] != "proxy":
            vals["proxy_holder_id"] = False
        return vals

    def _check_lock(self, assemblies, keys):
        for assembly in assemblies:
            if keys & STRUCTURE_FIELDS and assembly.state not in ("draft", "convened"):
                raise UserError(_(
                    "The list of voters of “%s” has been frozen since the "
                    "meeting opened.", assembly.name))
            if keys & ATTENDANCE_FIELDS and assembly.state in ("closed", "cancelled"):
                raise UserError(_(
                    "Meeting “%s” is closed: attendance and proxies no "
                    "longer change.", assembly.name))

    @api.model_create_multi
    def create(self, vals_list):
        Assembly = self.env["bf.membership.assembly"]
        Partner = self.env["res.partner"]
        in_sync = self._in_sync()
        defaults = None
        eligible_by_assembly = {}
        for vals in vals_list:
            check_computed_not_written(self, vals)
            if not in_sync and LIST_FIELDS & vals.keys():
                raise UserError(_(
                    "Grace period and notice channel are computed as for "
                    "the list built from the register; they cannot be "
                    "entered."))
            if not in_sync and NOTICE_PROOF_FIELDS & vals.keys():
                raise UserError(_("The notice sending date is set on "
                                  "sending; it cannot be entered."))
            if not in_sync:
                # Écrite dans les valeurs, elle l'emporte sur une valeur par
                # défaut du contexte, que l'ORM ajouterait après ce contrôle.
                vals["notice_sent_at"] = False
            self._normalize_vals(vals)
            # Le gel se contrôle avant la création, sur l'assemblée où la ligne
            # aboutira, valeur par défaut du contexte comprise : les contraintes
            # de la ligne ne doivent pas refuser à sa place.
            if defaults is None and not (vals.get("assembly_id") and vals.get("member_id")):
                defaults = self.default_get(["assembly_id", "member_id"])
            assembly = Assembly.browse(vals.get("assembly_id") or (defaults or {}).get("assembly_id"))
            if assembly and assembly.state not in ("draft", "convened"):
                raise UserError(_(
                    "The list of voters of “%s” has been frozen since the "
                    "meeting opened.", assembly.name))
            if not in_sync and assembly:
                # 🔴 Une ligne ajoutée à la main reçoit la grâce et le canal que
                # la liste bâtie lui aurait donnés, écrits dans les valeurs : une
                # valeur par défaut du contexte, que l'ORM ajouterait APRÈS ce
                # contrôle, ne les fixe pas. La liste bâtie, elle, écrit en
                # superutilisateur, et `sudo()` retire déjà ces valeurs par
                # défaut du contexte.
                member = Partner.browse(vals.get("member_id") or (defaults or {}).get("member_id"))
                if assembly not in eligible_by_assembly:
                    eligible_by_assembly[assembly] = assembly._eligible_voters()
                vals["in_grace"] = eligible_by_assembly[assembly].get(member, (None, False))[1]
                vals["notice_channel"] = assembly._notice_channel_of(member)
        records = super().create(vals_list)
        if not in_sync:
            # Tout ajout fait à la main, hors de la liste bâtie depuis le
            # registre, se trace au fil de l'assemblée, au nom de la personne.
            for assembly in records.assembly_id:
                added = records.filtered(lambda v, a=assembly: v.assembly_id == a)
                assembly._message_log(body=_(
                    "Added by hand to the list of voters, outside the "
                    "list built from the register: %s.", ", ".join(added.mapped("display_name"))))
        return records

    def _check_same_member(self, vals):
        """Une ligne ne change pas de membre : elle se retire, et la ligne du
        bon membre s'ajoute, ce que le fil trace."""
        if "member_id" in vals and any(rec.member_id.id != vals["member_id"] for rec in self):
            raise UserError(_(
                "A voter line cannot change member: remove it and add the "
                "line for the right member."))

    def _check_same_assembly(self, vals):
        """🔴 Une ligne ne change pas d'assemblée.

        Le gel se lit sur l'assemblée de la ligne : déplacer une ligne d'une
        assemblée en brouillon vers une assemblée close ajouterait un votant à
        une liste gelée, en ne contrôlant que l'assemblée d'origine.
        """
        if "assembly_id" in vals and any(rec.assembly_id.id != vals["assembly_id"] for rec in self):
            raise UserError(_(
                "A voter line cannot move to another meeting. Build the "
                "other meeting's list from the register."))

    def write(self, vals):
        check_computed_not_written(self, vals)
        if not self._in_sync() and LIST_FIELDS & vals.keys():
            raise UserError(_(
                "Grace period and notice channel are computed as for the "
                "list built from the register; they cannot be entered."))
        if not self._in_sync() and NOTICE_PROOF_FIELDS & vals.keys():
            raise UserError(_("The notice sending date is set on sending; "
                              "it cannot be entered."))
        self._normalize_vals(vals)
        self._check_same_assembly(vals)
        self._check_same_member(vals)
        self._check_lock(self.assembly_id, set(vals))
        before = {}
        if set(TRACED_FIELDS) & vals.keys() and not self._in_sync():
            before = {rec.id: {name: rec[name] for name in TRACED_FIELDS} for rec in self}
        res = super().write(vals)
        if before:
            self._log_attendance(before)
        return res

    def _log_attendance(self, before):
        """Consigne au fil de l'assemblée chaque changement de présence, de
        mandataire ou de personne qui vote, au nom de la personne qui l'a fait.

        🔴 C'est ce qui fait le quorum et les voix : une présence notée puis
        retirée, une procuration déplacée d'un mandataire à un autre, un
        délégué remplacé ne doivent pas se faire sans laisser de trace.
        """
        def label(name, value):
            field = self._fields[name]
            if field.type == "selection":
                return dict(field._description_selection(self.env)).get(value, "")
            return value.display_name if value else _("(none)")

        for assembly in self.assembly_id:
            entries = []
            for rec in self.filtered(lambda v, a=assembly: v.assembly_id == a):
                changes = [
                    _("%(field)s: %(old)s → %(new)s",
                      field=self._fields[name]._description_string(self.env),
                      old=label(name, before[rec.id][name]), new=label(name, rec[name]))
                    for name in TRACED_FIELDS if before[rec.id][name] != rec[name]]
                if changes:
                    entries.append(_("%(member)s (%(changes)s)",
                                     member=rec.member_id.name, changes=", ".join(changes)))
            if entries:
                assembly._message_log(body=_(
                    "Attendance and proxies: %s.", " ; ".join(entries)))

    def unlink(self):
        for assembly in self.assembly_id:
            if assembly.state not in ("draft", "convened"):
                raise UserError(_(
                    "The list of voters of “%s” has been frozen since the "
                    "meeting opened.", assembly.name))
        holding = self.filtered(lambda v: v.proxy_received_ids - self)
        if holding:
            raise UserError(_(
                "%s holds proxies: withdraw them first.",
                ", ".join(holding.mapped("display_name"))))
        # Tout retrait fait à la main se trace au fil de l'assemblée, au nom de
        # la personne, comme l'ajout : une liste convoquée qui perd une ligne
        # sans trace perd un membre convoqué sans que personne ne le sache.
        # Les lignes que la liste bâtie retire sont dites par son propre message.
        removed = [] if self._in_sync() else [
            (assembly, ", ".join(self.filtered(lambda v, a=assembly: v.assembly_id == a).mapped("display_name")))
            for assembly in self.assembly_id]
        res = super().unlink()
        for assembly, names in removed:
            assembly._message_log(body=_(
                "Removed by hand from the list of voters, outside the "
                "list built from the register: %s.", names))
        return res
