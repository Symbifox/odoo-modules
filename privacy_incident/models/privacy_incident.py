import base64
import hashlib

from dateutil.relativedelta import relativedelta

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError

# Art. 8 du Règlement sur les incidents de confidentialité (chapitre A-2.1,
# r. 3.1) : conservation minimale de 5 ans à compter de la date, ou de la
# période, où l'organisation a pris connaissance de l'incident.
REGISTER_RETENTION_YEARS = 5


class PrivacyIncident(models.Model):
    """Incident de confidentialité et son inscription au registre (Loi 25).

    Deux textes commandent ce modèle :

    * la Loi sur la protection des renseignements personnels dans le secteur
      privé (chapitre P-39.1), art. 3.5 à 3.8 — définition de l'incident,
      mesures raisonnables, avis à la Commission d'accès à l'information et aux
      personnes concernées lorsqu'il y a risque qu'un préjudice sérieux soit
      causé, facteurs d'évaluation de ce risque, et obligation de tenir un
      registre;
    * le Règlement sur les incidents de confidentialité (chapitre A-2.1,
      r. 3.1) — dont l'article 7 énumère les huit éléments que le registre doit
      contenir, et l'article 8 la durée de conservation.

    Chaque champ marqué « Registre — art. 7, N° » correspond à un élément
    prescrit. Le reste sert la conduite de l'incident ou la production des avis
    (art. 3 et 5 du règlement) et n'est pas exigé au registre.

    Les notes internes et le fil de discussion ne sont jamais exposés au
    portail. C'est une séparation structurelle plutôt qu'une case à cocher :
    un texte de travail ne peut pas se retrouver devant le client par oubli.
    """

    _name = "privacy.incident"
    _description = "Confidentiality incident"
    _inherit = ["mail.thread", "mail.activity.mixin", "privacy.framework.mixin"]
    _order = "awareness_date desc, id desc"

    name = fields.Char(
        string="Number",
        readonly=True,
        copy=False,
        index=True,
        default="Nouveau",
    )
    title = fields.Char(
        string="Subject",
        required=True,
        tracking=True,
        help="What happened, in one line.",
    )
    active = fields.Boolean(default=True)
    company_id = fields.Many2one(
        comodel_name="res.company",
        string="Company",
        required=True,
        default=lambda self: self.env.company,
        index=True,
    )
    partner_id = fields.Many2one(
        comodel_name="res.partner",
        string="Organization concerned",
        tracking=True,
        index=True,
        help="Organization whose register carries this incident. It is "
             "also the portal anchor: an incident without an organization "
             "is visible to no client.",
    )
    state = fields.Selection(
        selection=[
            ("draft", "Reported"),
            ("assessment", "Risk assessment"),
            ("action", "Measures and notices"),
            ("closed", "Closed"),
        ],
        string="Status",
        required=True,
        default="draft",
        tracking=True,
    )

    # ------------------------------------------------------------------
    # Provenance de la déclaration
    # ------------------------------------------------------------------
    declared_by_portal = fields.Boolean(
        string="Reported from the portal",
        readonly=True,
        help="True if the incident was reported by the client themselves.",
    )
    declared_by_partner_id = fields.Many2one(
        comodel_name="res.partner",
        string="Reported by",
        readonly=True,
    )

    # ------------------------------------------------------------------
    # Provenance : l'avis d'un mandataire (art. 18.3 P-39.1)
    # Le mandataire avise d'une violation ; c'est ici, chez le responsable, qu'elle
    # devient (ou non) un incident. Les faits transmis restent séparés de l'évaluation.
    # ------------------------------------------------------------------
    declared_by_processor = fields.Boolean(
        string="Reported by a service provider",
        compute="_compute_declared_by_processor",
        store=True,
    )
    processor_partner_id = fields.Many2one(
        comodel_name="res.partner",
        string="Service provider",
        tracking=True,
        ondelete="restrict",
        help="The provider that holds the information on behalf of the "
             "organization and that gave the notice.",
    )
    processor_notice_ref = fields.Char(string="Notice reference", tracking=True)
    processor_notice_version = fields.Integer(string="Notice version", tracking=True)
    processor_notice_received_at = fields.Datetime(
        string="Notice received on",
        tracking=True,
        help="The moment the notice arrived. In principle, it is the "
             "register's date of awareness (s. 7, 4°), which starts the "
             "five-year retention period.",
    )
    processor_notice_sha256 = fields.Char(
        string="Notice fingerprint",
        tracking=True,
        help="The SHA-256 fingerprint of the PDF received, as "
             "communicated by the service provider.",
    )
    processor_notice_last_received_at = fields.Datetime(
        string="Last version received on",
        help="The moment the latest update of the notice arrived. The "
             "date of the first receipt no longer changes.",
    )
    processor_notice_locked = fields.Boolean(
        string="Provenance locked",
        readonly=True,
        copy=False,
        help="True for a record created from a notice received through "
             "the federation: its provenance changes only when an update "
             "from the service provider is received.",
    )
    processor_notice_pdf = fields.Binary(string="Notice received (PDF)", attachment=True)
    processor_notice_pdf_name = fields.Char(string="Notice file name")
    processor_notice_intact = fields.Boolean(
        string="PDF matches its fingerprint",
        compute="_compute_processor_notice_intact",
        help="Does the stored PDF still match the recorded fingerprint?",
    )
    processor_facts = fields.Text(
        string="Facts provided by the service provider",
        help="What the service provider observes that serves the "
             "assessment: encryption, data leaving, measures taken. Your "
             "own assessment is recorded in the \"Risk assessment\" tab.",
    )

    # ------------------------------------------------------------------
    # Nature de l'incident — art. 3.6 P-39.1
    # ------------------------------------------------------------------
    incident_type = fields.Selection(
        selection=[
            ("unauthorized_access", "Access not authorized by law"),
            ("unauthorized_use", "Use not authorized by law"),
            (
                "unauthorized_disclosure",
                "Disclosure not authorized by law",
            ),
            ("loss", "Loss or other breach of protection"),
        ],
        string="Nature of the incident",
        tracking=True,
        help="The four cases of section 3.6 of the Act respecting the "
             "protection of personal information in the private sector.",
    )

    # ------------------------------------------------------------------
    # Registre — art. 7, 2° : brève description des circonstances
    # ------------------------------------------------------------------
    circumstances = fields.Text(
        string="Circumstances",
        tracking=True,
        help="Brief description of the circumstances of the incident. "
             "Element prescribed for the register (s. 7, 2°).",
    )
    cause = fields.Text(
        string="Cause",
        help="The cause of the incident, if known. Required in the notice "
             "to the Commission (s. 3, 4°), not in the register.",
    )

    # ------------------------------------------------------------------
    # Registre — art. 7, 3° et 4° : chronologie
    # ------------------------------------------------------------------
    occurrence_date = fields.Date(
        string="Occurrence — start",
        tracking=True,
        help="Date the incident occurred, or start of the period.",
    )
    occurrence_date_end = fields.Date(
        string="Occurrence — end",
        tracking=True,
        help="Fill in only if the incident spanned a period.",
    )
    occurrence_is_approximate = fields.Boolean(
        string="Approximate occurrence period",
        help="The regulation accepts an approximation when the period is "
             "not known (s. 7, 3°).",
    )
    occurrence_date_note = fields.Text(
        string="Occurrence details",
        help="What the approximation is based on, or any useful timeline "
             "detail.",
    )
    awareness_date = fields.Date(
        string="Awareness — start",
        required=True,
        default=fields.Date.context_today,
        tracking=True,
        help="Date on which the organization became aware of the "
             "incident. It is the starting point of the 5-year retention "
             "in the register.",
    )
    awareness_date_end = fields.Date(
        string="Awareness — end",
        help="Fill in only if awareness occurred over a period (s. 7, 4°).",
    )

    # ------------------------------------------------------------------
    # Registre — art. 7, 1° : renseignements personnels visés
    # ------------------------------------------------------------------
    pi_description = fields.Text(
        string="Personal information involved",
        tracking=True,
        help="Description of the personal information affected by the "
             "incident. Element prescribed for the register (s. 7, 1°).",
    )
    pi_description_unknown = fields.Boolean(
        string="Information involved unknown",
        help="Check if the information involved is not known. The "
             "regulation then requires the reason justifying the "
             "impossibility of describing it.",
    )
    pi_unknown_reason = fields.Text(
        string="Reason justifying the impossibility",
        help="Why the information involved cannot be described (s. 7, 1°).",
    )
    pi_category = fields.Selection(
        selection=[
            ("identification", "Identification (name, SIN, email)"),
            ("medical", "Medical / health"),
            ("financial", "Financial"),
            ("biometric", "Biometric"),
            ("geolocation", "Geolocation"),
            ("criminal", "Criminal record"),
            ("opinion_political", "Political / union opinions"),
            ("ethnic_racial", "Ethnic / racial origin"),
            ("minor", "Information about a minor"),
            ("other", "Other"),
        ],
        string="Main category",
        index=True,
        help="Used for sorting and statistics. The register relies on the "
             "description in full, not on this category.",
    )

    # ------------------------------------------------------------------
    # Registre — art. 7, 5° : personnes concernées
    # ------------------------------------------------------------------
    subject_count = fields.Integer(
        string="Persons concerned",
        tracking=True,
        help="Number of persons concerned by the incident (s. 7, 5°).",
    )
    subject_count_is_estimate = fields.Boolean(
        string="Approximate number",
        help="Check if the number is not known and is an approximation.",
    )
    subject_count_quebec = fields.Integer(
        string="of whom residing in Québec",
        help="Required in the notice to the Commission (s. 3, 7°), not in "
             "the register.",
    )

    # ------------------------------------------------------------------
    # Registre — art. 7, 6° : évaluation du risque de préjudice sérieux
    # Les facteurs repris ici sont ceux de l'art. 3.7 P-39.1 et de
    # l'art. 7, 6° du règlement, qui ajoute les utilisations malveillantes.
    # ------------------------------------------------------------------
    sensitivity_level = fields.Selection(
        selection=[
            ("public", "Public"),
            ("internal", "Internal"),
            ("confidential", "Confidential"),
            ("highly_confidential", "Highly confidential"),
        ],
        string="Sensitivity of the information",
        default="confidential",
        tracking=True,
    )
    sensitivity_analysis = fields.Text(
        string="Analysis — sensitivity",
        help="First factor: the sensitivity of the information concerned.",
    )
    malicious_use_analysis = fields.Text(
        string="Analysis — possible malicious uses",
        help="Second factor, specific to the regulation: what an "
             "ill-intentioned third party could do with this information.",
    )
    consequences_analysis = fields.Text(
        string="Analysis — anticipated consequences",
        help="Third factor: the anticipated consequences of the use of "
             "the information.",
    )
    misuse_probability = fields.Selection(
        selection=[
            ("low", "Low"),
            ("medium", "Medium"),
            ("high", "High"),
        ],
        string="Likelihood of injurious use",
        tracking=True,
    )
    misuse_analysis = fields.Text(
        string="Analysis — likelihood of use",
        help="Fourth factor: the likelihood that the information will be "
             "used for injurious purposes.",
    )
    rprp_id = fields.Many2one(
        comodel_name="res.users",
        string="Privacy officer",
        tracking=True,
        help="Section 3.7 requires consulting the person in charge of the "
             "protection of personal information when assessing the risk.",
    )
    rprp_consultation_date = fields.Date(
        string="Date the privacy officer was consulted",
        tracking=True,
    )
    serious_harm_risk = fields.Selection(
        selection=[
            ("undetermined", "To be determined"),
            ("no", "No — no risk of serious injury"),
            ("yes", "Yes — risk of serious injury"),
        ],
        string="Risk of serious injury",
        required=True,
        default="undetermined",
        tracking=True,
        help="Conclusion of the assessment. It is what triggers, or not, "
             "the obligation to notify. The register records incidents in "
             "both cases.",
    )
    risk_rationale = fields.Text(
        string="Reasons for the conclusion",
        tracking=True,
        help="Description of the elements that lead to the conclusion "
             "that there is, or is not, a risk that serious injury will "
             "be caused. Element prescribed for the register (s. 7, 6°).",
    )

    # ------------------------------------------------------------------
    # Registre — art. 7, 7° : avis
    # ------------------------------------------------------------------
    cai_notified = fields.Boolean(
        string="Commission notified",
        tracking=True,
    )
    cai_notification_date = fields.Date(
        string="Date of the notice to the Commission",
        tracking=True,
        help="Element prescribed for the register when there is a risk of "
             "serious injury (s. 7, 7°).",
    )
    cai_last_update_date = fields.Date(
        string="Last update sent to the Commission",
        help="Section 4 of the regulation requires sending promptly any "
             "information in the notice that becomes known after the "
             "fact. A notice to the Commission is therefore not a "
             "one-time submission.",
    )
    subjects_notified = fields.Boolean(
        string="Persons concerned notified",
        tracking=True,
    )
    subjects_notification_date = fields.Date(
        string="Date of the notice to the persons concerned",
        tracking=True,
        help="Element prescribed for the register when there is a risk of "
             "serious injury (s. 7, 7°).",
    )
    suggested_measures_to_subjects = fields.Text(
        string="Measures suggested to the persons concerned",
        help="What the organization suggests the persons concerned do to "
             "reduce or mitigate the injury. Mandatory element of the "
             "notice to the person concerned (s. 5, 5°).",
    )
    contact_person_id = fields.Many2one(
        comodel_name="res.users",
        string="Contact person",
        default=lambda self: self.env.user,
        help="Person to contact, named in the notice to the Commission "
             "(s. 3, 2°) and in the notice to the persons concerned (s. "
             "5, 6°).",
    )
    contact_details = fields.Text(
        string="Contact details to publish",
        help="Contact details allowing the persons concerned to find out more.",
    )
    public_notice_given = fields.Boolean(
        string="Public notice given",
        tracking=True,
    )
    public_notice_date = fields.Date(string="Date of the public notice")
    public_notice_ground = fields.Selection(
        selection=[
            ("increased_harm", "Individual notice likely to cause "
                               "increased injury"),
            ("excessive_hardship", "Excessive hardship for the organization"),
            ("no_contact_info", "Contact details of the person concerned "
                                "unknown"),
            ("rapid_action", "To act quickly (individual notice still due)"),
        ],
        string="Ground for the public notice",
        help="The first three cases make the public notice mandatory (s. "
             "6, para. 2). The fourth is optional (para. 3) and does not "
             "exempt from the individual notice.",
    )
    public_notice_reason = fields.Text(
        string="Public notice details",
        help="The reason why a public notice was given. Element "
             "prescribed for the register (s. 7, 7°).",
    )
    other_notified_note = fields.Text(
        string="Other persons or bodies notified",
        help="Any person or body that could reduce the risk (s. 3.5, "
             "para. 2). Only the necessary information may be disclosed "
             "to them, and the person in charge of the protection of "
             "personal information must record the disclosure.",
    )
    foreign_authority_notified = fields.Boolean(
        string="Authority outside Québec notified",
        help="Required in the notice to the Commission where applicable "
             "(s. 3, 11°).",
    )
    foreign_authority_note = fields.Text(string="Authority outside Québec "
                                                "— details")
    notification_deferred_investigation = fields.Boolean(
        string="Notice deferred — investigation in progress",
        tracking=True,
        help="Section 3.5, third paragraph, allows a person concerned not "
             "to be notified for as long as doing so would hinder an "
             "investigation conducted by a body responsible for "
             "preventing, detecting or repressing crime.",
    )
    notification_deferral_note = fields.Text(string="Notice deferral — details")

    # ------------------------------------------------------------------
    # Registre — art. 7, 8° : mesures prises
    # ------------------------------------------------------------------
    measure_ids = fields.One2many(
        comodel_name="privacy.incident.measure",
        inverse_name="incident_id",
        string="Measures",
    )
    measure_count = fields.Integer(
        compute="_compute_measure_count",
        string="Number of measures",
    )

    # ------------------------------------------------------------------
    # Interne — jamais exposé au portail
    # ------------------------------------------------------------------
    internal_notes = fields.Text(
        string="Internal notes",
        help="Working notes. This field is never shown on the portal.",
        groups="base.group_user",  # ni lu par RPC depuis le portail
    )

    # ------------------------------------------------------------------
    # Calculs
    # ------------------------------------------------------------------
    register_retention_until = fields.Date(
        string="Kept in the register until",
        compute="_compute_register_retention_until",
        store=True,
        help="Minimum period of 5 years, calculated from when the "
             "incident became known (s. 8).",
    )
    days_since_awareness = fields.Integer(
        string="Days since awareness",
        compute="_compute_days_since_awareness",
        help="Tracking indicator only. The law requires notifying "
             "\"promptly\" and sets no deadline in days.",
    )
    notification_required = fields.Boolean(
        string="Notice required",
        compute="_compute_notification_required",
        help="True as soon as the assessment concludes that there is a "
             "risk of serious injury.",
    )
    # Stockés : ils servent de filtres de recherche, et un champ calculé non
    # stocké n'est pas interrogeable.
    register_gaps = fields.Char(
        string="Elements missing from the register",
        compute="_compute_register_gaps",
        store=True,
        help="What still prevents the entry from being complete within "
             "the meaning of section 7.",
    )
    register_complete = fields.Boolean(
        string="Entry complete",
        compute="_compute_register_gaps",
        store=True,
    )

    def _message_track(self, fields_iter, initial_values_dict):
        """Le suivi (« Accordé → Expiré ») s'écrit dans la langue de la maison.

        Le libellé d'une valeur suivie est FIGÉ au chatter dans la langue de l'environnement
        qui écrit. Un travail planifié (contexte sans langue) ou une page publique (langue du
        navigateur) l'auraient figé en anglais, la source depuis la bascule.
        """
        langue = self.env["privacy.destruction.register"].sudo()._langue_du_registre()
        if self.env.lang != langue:
            return super(PrivacyIncident, self.with_context(lang=langue))._message_track(
                fields_iter, initial_values_dict)
        return super()._message_track(fields_iter, initial_values_dict)

    @api.depends("awareness_date")
    def _compute_register_retention_until(self):
        for incident in self:
            if incident.awareness_date:
                incident.register_retention_until = (
                    incident.awareness_date
                    + relativedelta(years=REGISTER_RETENTION_YEARS)
                )
            else:
                incident.register_retention_until = False

    def _compute_days_since_awareness(self):
        today = fields.Date.context_today(self)
        for incident in self:
            if incident.awareness_date:
                incident.days_since_awareness = (today - incident.awareness_date).days
            else:
                incident.days_since_awareness = 0

    @api.depends("serious_harm_risk")
    def _compute_notification_required(self):
        for incident in self:
            incident.notification_required = incident.serious_harm_risk == "yes"

    @api.depends("measure_ids")
    def _compute_measure_count(self):
        for incident in self:
            incident.measure_count = len(incident.measure_ids)

    @api.depends(
        "pi_description",
        "pi_description_unknown",
        "pi_unknown_reason",
        "circumstances",
        "occurrence_date",
        "occurrence_is_approximate",
        "occurrence_date_note",
        "awareness_date",
        "subject_count",
        "subject_count_is_estimate",
        "risk_rationale",
        "serious_harm_risk",
        "cai_notification_date",
        "subjects_notification_date",
        "public_notice_given",
        "public_notice_date",
        "public_notice_reason",
        "measure_ids",
    )
    def _compute_register_gaps(self):
        """Les éléments de l'article 7 qui manquent encore à l'inscription.

        Volontairement un signal et non un blocage : la conduite d'un incident
        n'est pas linéaire, et refuser un enregistrement incomplet ferait
        surtout perdre l'information au moment où elle arrive. Le registre doit
        être « tenu à jour » (art. 8), ce qui suppose qu'il se remplit avec le
        temps.
        """
        for incident in self:
            gaps = []
            # 1° renseignements visés, ou la raison de l'impossibilité
            if not incident.pi_description and not (
                incident.pi_description_unknown and incident.pi_unknown_reason
            ):
                gaps.append("renseignements visés (1°)")
            # 2° circonstances
            if not incident.circumstances:
                gaps.append("circonstances (2°)")
            # 3° date ou période de survenance, approximation acceptée
            if not incident.occurrence_date and not incident.occurrence_date_note:
                gaps.append("survenance (3°)")
            # 4° prise de connaissance
            if not incident.awareness_date:
                gaps.append("prise de connaissance (4°)")
            # 5° nombre de personnes concernées, approximation acceptée
            if not incident.subject_count:
                gaps.append("personnes concernées (5°)")
            # 6° éléments menant à conclure, dans un sens comme dans l'autre
            if incident.serious_harm_risk == "undetermined":
                gaps.append("conclusion sur le préjudice sérieux (6°)")
            if not incident.risk_rationale:
                gaps.append("motifs de la conclusion (6°)")
            # 7° dates des avis, seulement s'il y a risque de préjudice sérieux
            if incident.serious_harm_risk == "yes":
                if not incident.cai_notification_date:
                    gaps.append("avis à la Commission (7°)")
                notified = incident.subjects_notification_date or (
                    incident.public_notice_given and incident.public_notice_date
                )
                if not notified and not incident.notification_deferred_investigation:
                    gaps.append("avis aux personnes concernées (7°)")
                if incident.public_notice_given and not incident.public_notice_reason:
                    gaps.append("raison de l'avis public (7°)")
            # 8° mesures prises
            if not incident.measure_ids:
                gaps.append("mesures prises (8°)")
            incident.register_gaps = ", ".join(gaps)
            incident.register_complete = not gaps

    @api.depends("name", "title")
    def _compute_display_name(self):
        for incident in self:
            if incident.name and incident.name != "Nouveau":
                incident.display_name = f"{incident.name} — {incident.title or ''}"
            else:
                incident.display_name = incident.title or "Nouveau"

    def _notify_get_recipients(self, message, msg_vals=False, **kwargs):
        """Ne notifier que les destinataires nommés du message et les abonnés de la fiche : un module
        de transfert (`mail_partner_forwarding`) ajoutait le « transfert » de chaque destinataire,
        notes internes comprises."""
        recipients = super()._notify_get_recipients(message, msg_vals, **kwargs)
        message_su = message.sudo()
        allowed = set(message_su.partner_ids.ids) | set(self.sudo().message_partner_ids.ids)
        # Copie et copie cachée de `mail_composer_cc_bcc`, sur le message ou passées par le compositeur.
        for fname in ("recipient_cc_ids", "recipient_bcc_ids"):
            if fname in message_su._fields:
                allowed |= set(message_su[fname].ids)
        if self.env.context.get("is_from_composer"):
            for key in ("partner_cc_ids", "partner_bcc_ids"):
                allowed |= set(getattr(self.env.context.get(key), "ids", None) or [])
        return [r for r in recipients if r.get("id") in allowed]

    @api.depends("processor_notice_pdf", "processor_notice_sha256")
    def _compute_processor_notice_intact(self):
        for incident in self:
            # Le client web lit les formulaires en `bin_size` : le champ rendrait « 44.07 Kb »,
            # pas les octets. L'empreinte se calcule toujours sur les octets.
            pdf = incident.with_context(bin_size=False).processor_notice_pdf
            incident.processor_notice_intact = bool(
                pdf and incident.processor_notice_sha256
                and self._processor_notice_digest(pdf) == incident.processor_notice_sha256)

    @api.depends("processor_partner_id", "processor_notice_ref")
    def _compute_declared_by_processor(self):
        for incident in self:
            incident.declared_by_processor = bool(incident.processor_partner_id or incident.processor_notice_ref)

    @api.model
    def _processor_notice_digest(self, pdf_b64):
        """L'empreinte se calcule sur les octets reçus, jamais sur ce qu'on en annonce."""
        return hashlib.sha256(base64.b64decode(pdf_b64)).hexdigest() if pdf_b64 else False

    @api.model
    def _processor_notice_pdf_vals(self, data):
        pdf = data.get("pdf")
        if not pdf:
            # Sans PDF (resté chez le mandataire), on ne garde pas l'ancien : la fiche montrerait
            # le PDF d'une version avec l'empreinte d'une autre.
            return {"processor_notice_pdf": False, "processor_notice_pdf_name": False,
                    "processor_notice_sha256": data.get("sha256") or False}
        pdf_b64 = base64.b64encode(pdf).decode() if isinstance(pdf, bytes) else pdf
        digest = self._processor_notice_digest(pdf_b64)
        if data.get("sha256") and data["sha256"] != digest:
            raise UserError(_("The announced fingerprint does not match "
                              "the PDF received."))
        return {"processor_notice_pdf": pdf_b64, "processor_notice_sha256": digest,
                "processor_notice_pdf_name": data.get("pdf_name") or "avis.pdf"}

    @api.model
    def _create_from_processor_notice(self, processor, data):
        """Une fiche « Déclaré » à partir de l'avis d'un mandataire.

        Les faits remplissent les éléments du registre ; l'évaluation du risque reste
        vide, parce qu'elle revient au responsable et à son RPRP (art. 3.7).
        """
        received = data.get("received_at") or fields.Datetime.now()
        vals = {
            "title": data.get("title") or _("Notice from %(who)s: %(ref)s", who=processor.name,
                                            ref=data.get("ref") or ""),
            # Le registre de la société elle-même : aucune organisation, donc aucun portail. Avec
            # la société comme organisation, la règle du portail montrait la fiche à tout usager
            # portail qui lui est rattaché.
            "partner_id": False,
            "processor_partner_id": processor.id,
            "processor_notice_ref": data.get("ref"),
            "processor_notice_version": data.get("version") or 1,
            "processor_notice_received_at": received,
            "processor_facts": data.get("facts"),
            "awareness_date": fields.Datetime.to_datetime(received).date(),
            "incident_type": data.get("nature") or False,
            "circumstances": data.get("circumstances"),
            "cause": data.get("cause"),
            "occurrence_date": data.get("occurred_from") or False,
            "occurrence_date_end": data.get("occurred_to") or False,
            "occurrence_is_approximate": bool(data.get("occurred_approximate")),
            "pi_description": data.get("pi_description"),
            "pi_description_unknown": bool(data.get("pi_unknown_reason")) and not data.get("pi_description"),
            "pi_unknown_reason": data.get("pi_unknown_reason"),
            "subject_count": data.get("subject_count") or 0,
            "subject_count_is_estimate": bool(data.get("subject_count_estimate")),
            "subject_count_quebec": data.get("subject_count_quebec") or 0,
            "processor_notice_locked": True,
        }
        vals.update(self._processor_notice_pdf_vals(data))
        return self.create(vals)

    def _apply_processor_update(self, data):
        """Une mise à jour de l'avis : la provenance suit, vos champs ne bougent pas.

        Une version qui n'est pas plus récente que la courante est ignorée : chaque version
        voyage seule, et rien ne garantit qu'elles arrivent dans l'ordre. Rend False alors.
        """
        self.ensure_one()
        version = data.get("version") or 0
        if version <= (self.processor_notice_version or 0):
            self.message_post(
                body=Markup(_("<p>Version <b>%(v)s</b> of the notice "
                              "received after version %(cur)s: it is kept "
                              "with the notice received, and the record "
                              "stays on the most recent version.</p>")) % {"v": version, "cur": self.processor_notice_version},
                message_type="comment", subtype_xmlid="mail.mt_note",
                author_id=self.env.ref("base.partner_root").id)
            return False
        vals = {
            "processor_notice_version": version,
            "processor_notice_last_received_at": data.get("received_at") or fields.Datetime.now(),
        }
        vals.update(self._processor_notice_pdf_vals(data))
        self.write(vals)
        if data.get("facts"):
            self.processor_facts = data["facts"]
        self.message_post(
            body=Markup(_("<p>The service provider has sent version "
                          "<b>%(v)s</b> of its notice. The facts provided "
                          "are up to date; your assessment and the "
                          "register elements have not been changed: "
                          "review them.</p>")) % {"v": data.get("version")},
            message_type="comment", subtype_xmlid="mail.mt_note",
            author_id=self.env.ref("base.partner_root").id)
        return True

    # ------------------------------------------------------------------
    # Surcharges
    # ------------------------------------------------------------------
    @api.model_create_multi
    def create(self, vals_list):
        vals_list = [dict(vals) for vals in vals_list]
        for vals in vals_list:
            if not self.env.su:
                vals["processor_notice_locked"] = False
            if vals.get("processor_notice_pdf"):
                vals["processor_notice_sha256"] = self._processor_notice_digest(vals["processor_notice_pdf"])
            if not vals.get("name") or vals["name"] == "Nouveau":
                vals["name"] = (
                    self.env["ir.sequence"].next_by_code(
                        "privacy.incident",
                        sequence_date=vals.get("awareness_date"),
                    )
                    or "Nouveau"
                )
        return super().create(vals_list)

    _PROCESSOR_FIELDS = (
        "processor_partner_id", "processor_notice_ref", "processor_notice_version",
        "processor_notice_received_at", "processor_notice_last_received_at",
        "processor_notice_sha256", "processor_notice_pdf", "processor_notice_pdf_name",
        "processor_facts",
    )

    def write(self, vals):
        if not self.env.su:
            if "processor_notice_locked" in vals:
                raise UserError(_("The provenance lock is set when a "
                                  "notice is received, not by hand."))
            # Une fiche née de la fédération : sa provenance ne bouge qu'à la réception d'une mise
            # à jour, qui tourne en superutilisateur.
            if any(f in vals for f in self._PROCESSOR_FIELDS) and self.filtered("processor_notice_locked"):
                raise UserError(_("The provenance of a notice received "
                                  "through the federation cannot be "
                                  "modified."))
            # Une fiche saisie à la main reste corrigeable, mais un PDF ne remplace pas en silence
            # celui dont l'empreinte est consignée : une autre version se déclare comme telle.
            if vals.get("processor_notice_pdf"):
                digest = self._processor_notice_digest(vals["processor_notice_pdf"])
                announced = vals.get("processor_notice_sha256")
                if announced and announced != digest:
                    raise UserError(_("The fingerprint entered does not "
                                      "match the PDF provided."))
                new_version = vals.get("processor_notice_version") or 0
                if any(i.processor_notice_sha256 and i.processor_notice_sha256 != digest
                       and new_version <= (i.processor_notice_version or 0) for i in self):
                    raise UserError(_("This PDF is not the one whose "
                                      "fingerprint is recorded. If it is "
                                      "an update of the notice, also "
                                      "enter its version."))
            if "processor_notice_pdf" in vals and not vals["processor_notice_pdf"] \
                    and self.filtered("processor_notice_pdf"):
                raise UserError(_("A recorded PDF cannot be erased: "
                                  "another version is recorded over it."))
            if "processor_notice_version" in vals and any(
                    (vals["processor_notice_version"] or 0) < (i.processor_notice_version or 0) for i in self):
                raise UserError(_("The version of a recorded notice "
                                  "cannot go down."))
            if "processor_notice_sha256" in vals and not vals["processor_notice_sha256"] \
                    and self.filtered("processor_notice_sha256"):
                raise UserError(_("A recorded fingerprint cannot be erased."))
            if not vals.get("processor_notice_pdf") and vals.get("processor_notice_sha256"):
                for incident in self.with_context(bin_size=False).filtered("processor_notice_pdf"):
                    if self._processor_notice_digest(incident.processor_notice_pdf) != vals["processor_notice_sha256"]:
                        raise UserError(_("The fingerprint entered does "
                                          "not match the recorded PDF."))
        if vals.get("processor_notice_pdf"):
            vals = dict(vals, processor_notice_sha256=self._processor_notice_digest(vals["processor_notice_pdf"]))
        return super().write(vals)

    # ------------------------------------------------------------------
    # Transitions
    # ------------------------------------------------------------------
    def action_start_assessment(self):
        self.write({"state": "assessment"})

    def action_start_actions(self):
        self.write({"state": "action"})

    def action_close(self):
        self.write({"state": "closed"})

    def action_reopen(self):
        self.write({"state": "assessment"})

    def action_view_measures(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Measures"),
            "res_model": "privacy.incident.measure",
            "view_mode": "list,form",
            "domain": [("incident_id", "=", self.id)],
            "context": {"default_incident_id": self.id},
        }
