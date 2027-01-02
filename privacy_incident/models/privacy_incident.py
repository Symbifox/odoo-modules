import base64
import hashlib

from dateutil.relativedelta import relativedelta

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import format_date

# Art. 8 du Règlement sur les incidents de confidentialité (chapitre A-2.1,
# r. 3.1) : conservation minimale de 5 ans à compter de la date, ou de la
# période, où l'organisation a pris connaissance de l'incident.
REGISTER_RETENTION_YEARS = 5

# Art. 6, al. 2 du même règlement : les trois circonstances où l'avis public TIENT LIEU de
# l'avis à la personne (« Malgré le premier alinéa, l'avis […] est donné au moyen d'un avis
# public »). Le quatrième motif de la fiche est celui de l'al. 3 (« afin d'agir rapidement ») :
# l'organisation « demeure toutefois tenue de transmettre, avec diligence, un avis à la
# personne concernée ». Il n'est donc pas ici.
PUBLIC_NOTICE_REPLACING_GROUNDS = ("increased_harm", "excessive_hardship", "no_contact_info")

# Une entrée close, ou inscrite par erreur, ne se réécrit plus librement.
FROZEN_STATES = ("closed", "mistake")

# La personne responsable de la protection des renseignements personnels, dans ce module :
# le rôle « Privacy officer » du socle.
OFFICER_GROUP = "privacy_consent.group_privacy_officer"


def _filled(text):
    """Un texte exigé : des espaces ne sont pas un contenu."""
    return bool((text or "").strip())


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
        tracking=True,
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
        tracking=True,
    )
    # `restrict` : supprimer la fiche de l'organisation viderait le lien, et l'entrée tomberait
    # au registre de la société elle-même en gardant le NEQ d'un tiers. Le refus lisible est
    # dans `res.partner.unlink` ; la contrainte de la base est le filet.
    partner_id = fields.Many2one(
        comodel_name="res.partner",
        string="Organization concerned",
        tracking=True,
        index=True,
        ondelete="restrict",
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
            ("mistake", "Recorded by mistake"),
        ],
        string="Status",
        required=True,
        default="draft",
        tracking=True,
    )
    # « Inscrite par erreur » : la sortie d'une entrée créée par erreur, d'un doublon du
    # portail ou d'un essai. L'entrée ne disparaît pas : elle reste au registre et à sa copie
    # avec cette mention, son motif, qui l'a posée et quand. Voir `write`.
    mistake_reason = fields.Text(
        string="Reason it was recorded by mistake",
        copy=False,
        tracking=True,
        help="Why this entry should not have been recorded: created by "
             "mistake, duplicate, test. Required to mark the entry, and "
             "printed with it in the copy of the register.",
    )
    mistake_marked_by_id = fields.Many2one(
        comodel_name="res.users",
        string="Marked as recorded by mistake by",
        readonly=True,
        copy=False,
        tracking=True,
    )
    mistake_marked_on = fields.Datetime(
        string="Marked as recorded by mistake on",
        readonly=True,
        copy=False,
        tracking=True,
    )
    # Avis à la Commission, art. 3, 1° du règlement : « le nom de l'organisation ayant fait
    # l'objet de l'incident et, le cas échéant, le numéro d'entreprise du Québec ». Proposé
    # depuis le numéro de registre de la fiche de l'organisation, corrigeable ici.
    organization_neq = fields.Char(
        string="Québec enterprise number (NEQ)",
        compute="_compute_organization_neq",
        store=True,
        readonly=False,
        tracking=True,
        help="The Québec enterprise number of the organization, where it "
             "has one. Named in the notice to the Commission (s. 3, 1°). "
             "Proposed from the registry number on the organization's "
             "record: check it.",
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
        tracking=True,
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
        tracking=True,
        help="The regulation accepts an approximation when the period is "
             "not known (s. 7, 3°).",
    )
    occurrence_date_note = fields.Text(
        string="Occurrence details",
        tracking=True,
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
        tracking=True,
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
        tracking=True,
        help="Check if the information involved is not known. The "
             "regulation then requires the reason justifying the "
             "impossibility of describing it.",
    )
    pi_unknown_reason = fields.Text(
        string="Reason justifying the impossibility",
        tracking=True,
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
        tracking=True,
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
        tracking=True,
        help="Check if the number is not known and is an approximation.",
    )
    subject_count_quebec = fields.Integer(
        string="of whom residing in Québec",
        tracking=True,
        help="Required in the notice to the Commission (s. 3, 7°), not in "
             "the register.",
    )
    # Un entier vide et zéro se lisent pareil : sans cette case, l'avis à la Commission
    # imprimerait « 0 » résident du Québec que personne n'a saisi.
    subject_count_quebec_confirmed = fields.Boolean(
        string="Number residing in Québec confirmed",
        tracking=True,
        copy=False,
        help="Check once the number of persons residing in Québec has been "
             "entered, zero included: an empty number and zero look the "
             "same. The notice to the Commission is not produced until "
             "then (s. 3, 7°).",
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
        tracking=True,
    )
    malicious_use_analysis = fields.Text(
        string="Analysis — possible malicious uses",
        help="Second factor, specific to the regulation: what an "
             "ill-intentioned third party could do with this information.",
        tracking=True,
    )
    consequences_analysis = fields.Text(
        string="Analysis — anticipated consequences",
        help="Third factor: the anticipated consequences of the use of "
             "the information.",
        tracking=True,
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
        tracking=True,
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
        tracking=True,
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
    subjects_notification_measures = fields.Text(
        string="Measures to notify the persons concerned",
        help="The measures the organization has taken or intends to take "
             "to notify the persons whose personal information is "
             "concerned by the incident. Element of the notice to the "
             "Commission (s. 3, 9°).",
        tracking=True,
    )
    subjects_notification_timeframe = fields.Char(
        string="Planned time frame to notify the persons",
        help="If the persons concerned have not been notified yet, the "
             "time frame planned to do so. Element of the notice to the "
             "Commission (s. 3, 9°).",
        tracking=True,
    )
    suggested_measures_to_subjects = fields.Text(
        string="Measures suggested to the persons concerned",
        help="What the organization suggests the persons concerned do to "
             "reduce or mitigate the injury. Mandatory element of the "
             "notice to the person concerned (s. 5, 5°).",
        tracking=True,
    )
    contact_person_id = fields.Many2one(
        comodel_name="res.users",
        string="Contact person",
        default=lambda self: self.env.user,
        help="Person to contact, named in the notice to the Commission "
             "(s. 3, 2°) and in the notice to the persons concerned (s. "
             "5, 6°).",
        tracking=True,
    )
    contact_details = fields.Text(
        string="Contact details to publish",
        help="Contact details allowing the persons concerned to find out more.",
        tracking=True,
    )
    public_notice_given = fields.Boolean(
        string="Public notice given",
        tracking=True,
    )
    public_notice_date = fields.Date(string="Date of the public notice", tracking=True)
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
        tracking=True,
        help="The first three cases make the public notice mandatory (s. "
             "6, para. 2). The fourth is optional (para. 3) and does not "
             "exempt from the individual notice.",
    )
    public_notice_reason = fields.Text(
        string="Public notice details",
        tracking=True,
        help="The reason why a public notice was given. Element "
             "prescribed for the register (s. 7, 7°).",
    )
    other_notified_note = fields.Text(
        string="Other persons or bodies notified",
        help="Any person or body that could reduce the risk (s. 3.5, "
             "para. 2). Only the necessary information may be disclosed "
             "to them, and the person in charge of the protection of "
             "personal information must record the disclosure.",
        tracking=True,
    )
    foreign_authority_notified = fields.Boolean(
        string="Authority outside Québec notified",
        help="Required in the notice to the Commission where applicable "
             "(s. 3, 11°).",
        tracking=True,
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
    notification_deferral_note = fields.Text(string="Notice deferral — details", tracking=True)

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
    # La date que la garde APPLIQUE : jamais stockée, relue à chaque affichage.
    register_kept_until = fields.Date(
        string="Deletion and archiving refused until",
        compute="_compute_register_kept_until",
        help="The later of two dates: five years after the incident became "
             "known (s. 8 of the Regulation respecting confidentiality "
             "incidents), and five years after the entry was recorded (a "
             "rule of this register, so that correcting a date never "
             "releases an entry).",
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

    @api.depends("partner_id", "company_id")
    def _compute_organization_neq(self):
        for incident in self:
            organization = incident.partner_id or incident.company_id.partner_id
            incident.organization_neq = organization.sudo().company_registry or False

    @api.model
    def _register_retention_end(self, awareness_date, awareness_date_end=False):
        """Le dernier jour où l'entrée doit encore être au registre.

        Art. 8 du règlement : cinq ans « après la date ou la période au cours de laquelle
        l'organisation a pris connaissance de l'incident ». Quand la prise de connaissance
        s'étend sur une période, le délai court de sa fin : c'est la lecture qui ne peut pas
        faire tomber une entrée trop tôt.
        """
        start = fields.Date.to_date(awareness_date)
        end = fields.Date.to_date(awareness_date_end)
        anchor = max(filter(None, [start, end]), default=False)
        return anchor and anchor + relativedelta(years=REGISTER_RETENTION_YEARS)

    @api.depends("awareness_date", "awareness_date_end")
    def _compute_register_retention_until(self):
        for incident in self:
            incident.register_retention_until = self._register_retention_end(
                incident.awareness_date, incident.awareness_date_end)

    def _register_officer_acts(self):
        """La personne responsable de la protection des renseignements personnels agit-elle ?

        Jugé sur le COMPTE (`env.user`), jamais sur le mode ni sur le contexte : un `sudo()`
        garde le compte de qui l'appelle et ne lui prête pas le rôle. Le compte système
        (tâche planifiée, console) n'a pas le rôle non plus : ces gestes sont ceux d'une
        personne.
        """
        return self.env.user.has_group(OFFICER_GROUP)

    @api.model
    def _register_today(self):
        """« Aujourd'hui » pour la garde de conservation : le jour UTC, celui du serveur.

        Le fuseau du contexte ne se lit PAS ici : c'est l'appelant qui le pose, et un fuseau
        en avance (`Pacific/Kiritimati`, UTC+14) avancerait le terme d'un jour.
        """
        return fields.Datetime.now().date()

    def _register_kept_until(self, awareness_date=None, awareness_date_end=None):
        """Le dernier jour où la garde retient l'entrée : la plus tardive de deux dates.

        * La conservation du règlement : cinq ans après la prise de connaissance (art. 8).
        * Cinq ans après l'INSCRIPTION de l'entrée au registre. C'est une règle de ce registre,
          pas du règlement, et c'est elle qui tient la garde : la date de prise de connaissance
          se corrige (un fait qu'on peut avoir mal saisi), alors que `create_date` ne s'écrit
          pas par l'ORM, pour personne. Sans ce plancher, reculer la prise de connaissance
          libérerait l'entrée. Il ne raccourcit jamais la conservation du règlement : il ne
          fait que s'y ajouter.

        Les deux arguments servent à juger une écriture AVANT de la faire : la date que
        l'entrée porterait avec ces valeurs (None = la valeur de la fiche).
        """
        self.ensure_one()
        legal = self._register_retention_end(
            self.awareness_date if awareness_date is None else awareness_date,
            self.awareness_date_end if awareness_date_end is None else awareness_date_end)
        # Le jour UTC de l'inscription, comme « aujourd'hui » dans `_register_today` : les
        # deux bornes se comparent dans le même fuseau, qui n'est celui de personne. Une
        # fiche pas encore insérée est inscrite maintenant.
        recorded = ((self.create_date or fields.Datetime.now()).date()
                    + relativedelta(years=REGISTER_RETENTION_YEARS))
        return max(filter(None, [legal, recorded]), default=False)

    def _register_kept_by(self):
        """Laquelle des deux règles tient l'entrée : « regulation » ou « register »."""
        self.ensure_one()
        legal = self._register_retention_end(self.awareness_date, self.awareness_date_end)
        until = self._register_kept_until()
        return "regulation" if legal and until and legal >= until else "register"

    @api.depends("awareness_date", "awareness_date_end")
    def _compute_register_kept_until(self):
        for incident in self:
            incident.register_kept_until = incident._register_kept_until()

    def _register_entries_still_kept(self):
        """Les entrées que le registre retient encore (voir `_register_kept_until`).

        Jugé sur les dates de la fiche, relues ici : la colonne stockée ne fait pas foi pour
        une garde (une ligne écrite avant ce calcul la porterait périmée). « Aujourd'hui »
        est le jour UTC (`_register_today`) : le dernier jour retenu compte encore partout.
        """
        today = self._register_today()
        kept = self.browse()
        for incident in self:
            until = incident._register_kept_until()
            if not until or until >= today:
                kept |= incident
        return kept

    def _register_retention_refusal(self, message):
        """Le refus de la garde de conservation, dans la langue de la personne."""
        self.ensure_one()
        until = self._register_kept_until()
        return UserError(message % {
            "entry": self.display_name,
            "date": until and format_date(self.env, until) or "?",
        })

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
        "public_notice_ground",
        "public_notice_reason",
        "notification_deferred_investigation",
        "measure_ids",
        "measure_ids.state",
        "measure_ids.name",
    )
    def _compute_register_gaps(self):
        """Les éléments de l'article 7 qui manquent encore à l'inscription.

        Un signal pendant la conduite de l'incident : elle n'est pas linéaire, et refuser un
        enregistrement incomplet ferait surtout perdre l'information au moment où elle
        arrive. Le registre doit être « tenu à jour » (art. 8), ce qui suppose qu'il se
        remplit avec le temps. La clôture, elle, exige une entrée complète : voir
        `_check_register_complete_to_close`, qui lit la même liste.

        Le témoin stocké s'écrit dans la langue de la maison, comme le suivi du fil : une
        seule valeur pour tous les lecteurs.
        """
        langue = self.env["privacy.destruction.register"].sudo()._langue_du_registre()
        for incident in self.with_context(lang=langue):
            gaps = [label for _key, label in incident._register_missing_elements()]
            incident.register_gaps = ", ".join(gaps)
            incident.register_complete = not gaps

    def _register_missing_elements(self):
        """Les éléments prescrits par l'article 7 du règlement qui manquent à CETTE entrée.

        Rend une liste de (clé, libellé) dans la langue de l'environnement. La liste suit
        le texte de l'article 7, paragraphe par paragraphe :

        1° la description des renseignements visés ou, si elle n'est pas connue, la raison
           justifiant l'impossibilité de la fournir ;
        2° une brève description des circonstances ;
        3° la date ou la période de l'incident, ou une approximation ;
        4° la date ou la période de la prise de connaissance ;
        5° le nombre de personnes concernées, ou une approximation ;
        6° les éléments qui amènent à conclure qu'il existe ou non un risque qu'un
           préjudice sérieux soit causé (donc une conclusion, et ses motifs) ;
        7° s'il y a un tel risque : les dates de transmission des avis à la Commission et
           aux personnes concernées, et la mention des avis publics avec leur raison ;
        8° une brève description des mesures PRISES : une mesure seulement prévue n'en est
           pas une, il en faut au moins une faite.

        Un texte exigé ne se satisfait pas d'espaces (`_filled`).
        """
        self.ensure_one()
        incident = self
        gaps = []
        # 1° renseignements visés, ou la raison de l'impossibilité
        if not _filled(incident.pi_description) and not (
            incident.pi_description_unknown and _filled(incident.pi_unknown_reason)
        ):
            gaps.append(("pi", self.env._("information involved (1°)")))
        # 2° circonstances
        if not _filled(incident.circumstances):
            gaps.append(("circumstances", self.env._("circumstances (2°)")))
        # 3° date ou période de survenance, approximation acceptée
        if not incident.occurrence_date and not _filled(incident.occurrence_date_note):
            gaps.append(("occurrence", self.env._("occurrence (3°)")))
        # 4° prise de connaissance
        if not incident.awareness_date:
            gaps.append(("awareness", self.env._("awareness (4°)")))
        # 5° nombre de personnes concernées, approximation acceptée : un nombre, donc plus
        # que zéro (la case « approximatif » dit que c'en est une).
        if incident.subject_count <= 0:
            gaps.append(("subject_count", self.env._("persons concerned (5°)")))
        # 6° éléments menant à conclure, dans un sens comme dans l'autre
        if incident.serious_harm_risk == "undetermined":
            gaps.append(("risk_conclusion", self.env._("conclusion on serious injury (6°)")))
        if not _filled(incident.risk_rationale):
            gaps.append(("risk_rationale", self.env._("reasons for the conclusion (6°)")))
        # 7° dates des avis, seulement s'il y a risque de préjudice sérieux
        if incident.serious_harm_risk == "yes":
            if not incident.cai_notification_date:
                gaps.append(("cai_date", self.env._("notice to the Commission (7°)")))
            if not incident._subjects_notice_date():
                if incident.notification_deferred_investigation:
                    # Loi, art. 3.5, al. 3 : la personne « n'a pas à être avisée TANT QUE »
                    # cela entraverait une enquête. L'avis est différé, pas levé.
                    label = self.env._(
                        "notice to the persons concerned (7°): deferred while it would "
                        "hinder an investigation, it remains due")
                elif incident.public_notice_given and incident.public_notice_date:
                    # Règlement, art. 6, al. 3 : l'avis public donné pour agir rapidement
                    # ne dispense pas de l'avis à la personne.
                    label = self.env._(
                        "notice to the persons concerned (7°): this public notice does "
                        "not replace it")
                else:
                    label = self.env._("notice to the persons concerned (7°)")
                gaps.append(("subjects_date", label))
            # « la raison pour laquelle ils l'ont été » : le motif choisi, ou le texte libre.
            if incident.public_notice_given and not (
                    incident.public_notice_ground or _filled(incident.public_notice_reason)):
                gaps.append(("public_notice_reason", self.env._("reason for the public notice (7°)")))
        # 8° mesures prises
        if not incident._measures_taken():
            if incident.measure_ids:
                label = self.env._("measures taken (8°): none of the measures recorded is done")
            else:
                label = self.env._("measures taken (8°)")
            gaps.append(("measures", label))
        return gaps

    def _subjects_notice_date(self):
        """La date qui vaut avis aux personnes concernées, ou False (règlement, art. 6).

        * L'avis transmis à la personne (al. 1) : sa date.
        * Un avis public donné dans une des trois circonstances de l'al. 2 tient lieu de
          l'avis à la personne : sa date vaut.
        * Un avis public donné « afin d'agir rapidement » (al. 3), ou sans motif choisi, ne
          vaut pas : l'organisation « demeure toutefois tenue de transmettre, avec
          diligence, un avis à la personne concernée ». Seule la date de cet avis vaut.

        Le report pendant une enquête (Loi, art. 3.5, al. 3) ne donne aucune date : il se lit
        dans `_register_missing_elements`.
        """
        self.ensure_one()
        if self.subjects_notification_date:
            return self.subjects_notification_date
        if (self.public_notice_given and self.public_notice_date
                and self.public_notice_ground in PUBLIC_NOTICE_REPLACING_GROUNDS):
            return self.public_notice_date
        return False

    def _measures_taken(self):
        """Les mesures FAITES (art. 7, 8° : « mesures prises »), nommées autrement que d'espaces."""
        self.ensure_one()
        return self.measure_ids.filtered(lambda m: m.state == "done" and _filled(m.name))

    def _register_gap_keys(self):
        self.ensure_one()
        return {key for key, _label in self._register_missing_elements()}

    def _check_register_complete_to_close(self):
        """Une entrée ne se clôt que complète au sens de l'article 7 du règlement.

        Le message nomme ce qui manque, dans la langue de la personne.
        """
        for incident in self:
            missing = [label for _key, label in incident._register_missing_elements()]
            if missing:
                raise UserError(self.env._(
                    "%(entry)s cannot be closed: its register entry is "
                    "incomplete within the meaning of section 7 of the "
                    "Regulation respecting confidentiality incidents. Still "
                    "missing: %(missing)s.",
                    entry=incident.display_name, missing=", ".join(missing)))

    # ------------------------------------------------------------------
    # Ce que les avis doivent contenir (art. 3 et 5 du règlement)
    # ------------------------------------------------------------------
    def _notice_contact_coordinates(self):
        """Les coordonnées de la personne à contacter, telles que la fiche les porte."""
        self.ensure_one()
        contact = self.contact_person_id.sudo().partner_id
        # L'adresse seule : un courriel saisi « Nom <adresse> » s'imprimerait tel quel.
        return [c for c in (contact.email_normalized or contact.email,
                            contact.phone or contact.mobile) if c]

    def _notice_harm_reducing_measures(self):
        """Les mesures qui diminuent le risque de préjudice (art. 5, 4°).

        L'avis à la personne porte les mesures prises ou envisagées « afin de diminuer les
        risques qu'un préjudice soit causé ». Celles qui visent à éviter de nouveaux
        incidents sont demandées à l'avis à la Commission (art. 3, 10°), pas ici.
        """
        self.ensure_one()
        return self.measure_ids.filtered(lambda m: m.measure_type in ("containment", "mitigation"))

    def _cai_notice_missing_elements(self):
        """Ce qui manque pour que l'avis à la Commission porte le contenu de l'article 3.

        Les éléments que le texte assortit d'un « le cas échéant » ou d'un « si elle est
        connue » ne sont pas exigés : le numéro d'entreprise (1°), la cause (4°), l'avis à
        une autorité hors Québec (11°).

        2° « le nom et les coordonnées de la personne à contacter au sein de l'organisation
        relativement à l'incident » : un nom ET des coordonnées, celles de sa fiche ou, à
        défaut, celles que la fiche de l'incident donne à publier.

        7° « le nombre de personnes concernées par l'incident et, parmi celles-ci, le nombre
        de personnes qui résident au Québec ou, s'ils ne sont pas connus, une approximation
        de ces nombres » : le second nombre est un entier, où le vide et zéro se lisent
        pareil. Il ne compte que CONFIRMÉ, et ne dépasse pas le premier.
        """
        self.ensure_one()
        incident = self
        missing = []
        if incident.serious_harm_risk != "yes":
            missing.append(("risk", self.env._(
                "the conclusion that there is a risk of serious injury (the notice is "
                "given only in that case)")))
        if not incident.contact_person_id or not (
                incident._notice_contact_coordinates() or _filled(incident.contact_details)):
            missing.append(("contact", self.env._("the contact person and their contact details (2°)")))
        if not _filled(incident.pi_description) and not (
                incident.pi_description_unknown and _filled(incident.pi_unknown_reason)):
            missing.append(("pi", self.env._(
                "the personal information involved, or the reason it cannot be described (3°)")))
        if not _filled(incident.circumstances):
            missing.append(("circumstances", self.env._("the circumstances (4°)")))
        if not incident.occurrence_date and not _filled(incident.occurrence_date_note):
            missing.append(("occurrence", self.env._(
                "the date or period of the incident, or an approximation (5°)")))
        if not incident.awareness_date:
            missing.append(("awareness", self.env._("the date of awareness (6°)")))
        if incident.subject_count <= 0:
            missing.append(("subject_count", self.env._(
                "the number of persons concerned, or an approximation (7°)")))
        if not incident.subject_count_quebec_confirmed:
            missing.append(("subject_count_quebec", self.env._(
                "the number of persons concerned who reside in Québec, or an approximation "
                "(7°): enter it, zero included, and check that it is confirmed")))
        elif not 0 <= incident.subject_count_quebec <= max(incident.subject_count, 0):
            missing.append(("subject_count_quebec_range", self.env._(
                "a number of persons residing in Québec that does not exceed the number of "
                "persons concerned (7°)")))
        if not _filled(incident.risk_rationale):
            missing.append(("risk_rationale", self.env._(
                "the elements that lead to conclude there is a risk of serious injury (8°)")))
        if not _filled(incident.subjects_notification_measures):
            missing.append(("notify_measures", self.env._(
                "the measures taken or planned to notify the persons concerned (9°)")))
        if not incident._subjects_notice_date() and not _filled(incident.subjects_notification_timeframe):
            missing.append(("notify_when", self.env._(
                "the date the persons were notified, or the planned time frame (9°)")))
        if not incident.measure_ids:
            missing.append(("measures", self.env._("the measures taken or planned (10°)")))
        elif incident.measure_ids.filtered(lambda m: not m.date_done and not m.date_planned):
            missing.append(("measure_dates", self.env._(
                "for each measure, the date it was taken or its planned deadline (10°)")))
        return missing

    def _subject_notice_missing_elements(self):
        """Ce qui manque pour que l'avis aux personnes porte le contenu de l'article 5."""
        self.ensure_one()
        incident = self
        missing = []
        if incident.serious_harm_risk != "yes":
            missing.append(("risk", self.env._(
                "the conclusion that there is a risk of serious injury (the notice is "
                "given only in that case)")))
        if not _filled(incident.pi_description) and not (
                incident.pi_description_unknown and _filled(incident.pi_unknown_reason)):
            missing.append(("pi", self.env._(
                "the personal information involved, or the reason it cannot be described (1°)")))
        if not _filled(incident.circumstances):
            missing.append(("circumstances", self.env._("the circumstances (2°)")))
        if not incident.occurrence_date and not _filled(incident.occurrence_date_note):
            missing.append(("occurrence", self.env._(
                "the date or period of the incident, or an approximation (3°)")))
        if not incident._notice_harm_reducing_measures():
            missing.append(("measures", self.env._(
                "the measures taken or planned to reduce the risk of injury (4°)")))
        if not _filled(incident.suggested_measures_to_subjects):
            missing.append(("suggested", self.env._(
                "the measures suggested to the person concerned (5°)")))
        if not _filled(incident.contact_details):
            missing.append(("contact", self.env._(
                "the contact details to find out more (6°)")))
        return missing

    def _check_notice_ready(self, kind):
        """Refuser de produire un avis qui ne porte pas le contenu prescrit."""
        for incident in self:
            if incident.state == "mistake":
                raise UserError(self.env._(
                    "No notice is produced from %(entry)s: the entry is marked as "
                    "recorded by mistake.", entry=incident.display_name))
            if kind == "cai":
                missing = incident._cai_notice_missing_elements()
                message = self.env._(
                    "The notice to the Commission d'accès à l'information for "
                    "%(entry)s cannot be produced: section 3 of the Regulation "
                    "respecting confidentiality incidents prescribes its "
                    "content. Still missing: %(missing)s.")
            else:
                missing = incident._subject_notice_missing_elements()
                message = self.env._(
                    "The notice to the persons concerned for %(entry)s cannot "
                    "be produced: section 5 of the Regulation respecting "
                    "confidentiality incidents prescribes its content. Still "
                    "missing: %(missing)s.")
            if missing:
                raise UserError(message % {
                    "entry": incident.display_name,
                    "missing": "; ".join(label for _key, label in missing)})

    # Ce que les documents affichent : composé ici pour être traduit, comme l'avis du mandataire.
    def _report_period_text(self, start, end, approximate=False):
        self.ensure_one()
        if not start:
            return False
        text = format_date(self.env, start)
        if end and end != start:
            text = self.env._("%(start)s to %(end)s", start=text, end=format_date(self.env, end))
        if approximate:
            text = self.env._("%s (approximate)", text)
        return text

    def _report_occurrence_text(self):
        self.ensure_one()
        return "\n".join(filter(None, [
            self._report_period_text(self.occurrence_date, self.occurrence_date_end,
                                     self.occurrence_is_approximate),
            self.occurrence_date_note]))

    def _report_awareness_text(self):
        self.ensure_one()
        return self._report_period_text(self.awareness_date, self.awareness_date_end)

    def _report_subject_count_text(self):
        self.ensure_one()
        if self.subject_count <= 0:
            return False
        if self.subject_count_is_estimate:
            return self.env._("%s (approximate)", self.subject_count)
        return str(self.subject_count)

    def _report_subject_count_quebec_text(self):
        """Le nombre de résidents du Québec : rien tant qu'il n'est pas confirmé, zéro compris.

        La case « approximatif » vaut pour les deux nombres : l'art. 3, 7° parle d'« une
        approximation de ces nombres ».
        """
        self.ensure_one()
        if not self.subject_count_quebec_confirmed or self.subject_count_quebec < 0:
            return False
        if self.subject_count_is_estimate:
            return self.env._("%s (approximate)", self.subject_count_quebec)
        return str(self.subject_count_quebec)

    def _report_retention_text(self):
        """« Conservation au registre jusqu'au » : la date que la garde applique, et la règle qui joue."""
        self.ensure_one()
        until = self._register_kept_until()
        if not until:
            return False
        if self._register_kept_by() == "regulation":
            return self.env._(
                "%s (five years after the incident became known: s. 8 of the Regulation "
                "respecting confidentiality incidents)", format_date(self.env, until))
        return self.env._(
            "%s (five years after the entry was recorded: a rule of this register, which "
            "adds to the five years of s. 8 of the Regulation)", format_date(self.env, until))

    def _report_mistake_text(self):
        """La mention d'une entrée inscrite par erreur : qui l'a posée, et quand."""
        self.ensure_one()
        if self.state != "mistake":
            return False
        marked_on = self.mistake_marked_on and format_date(
            self.env, fields.Datetime.context_timestamp(self, self.mistake_marked_on).date())
        return self.env._(
            "Marked as recorded by mistake by %(who)s on %(when)s",
            who=self.mistake_marked_by_id.sudo().name or "?", when=marked_on or "?")

    def _report_selection_label(self, field_name):
        self.ensure_one()
        return dict(self._fields[field_name]._description_selection(self.env)).get(self[field_name])

    def _report_public_notice_text(self):
        """Art. 7, 7° : la mention des avis publics et leur raison. « Aucun » se dit aussi."""
        self.ensure_one()
        if not self.public_notice_given:
            return self.env._("No public notice was given.")
        return "\n".join(filter(None, [
            self.env._("Public notice given on %s",
                       self._report_period_text(self.public_notice_date, False) or "?"),
            self._report_selection_label("public_notice_ground"),
            self.public_notice_reason]))

    def _report_no_notice_text(self):
        """Art. 7, 7° ne vaut que s'il y a risque de préjudice sérieux : le dire quand la
        conclusion est « non » ; rien tant qu'elle n'est pas tirée."""
        self.ensure_one()
        if self.serious_harm_risk == "no":
            return self.env._("Not applicable: the assessment concludes that there "
                              "is no risk of serious injury.")
        return False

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
        incidents = super().create(vals_list)
        # Jugé sur le résultat : un état « clos » peut venir d'un défaut du contexte
        # (`default_state`), que `vals` ne montre pas.
        incidents.filtered(lambda i: i.state == "closed")._check_register_complete_to_close()
        # Même raison pour une entrée qui naîtrait archivée (`default_active`) : elle ne
        # paraîtrait jamais au registre.
        hidden = incidents.filtered(lambda i: not i.active)._register_entries_still_kept()
        if hidden:
            raise hidden[0]._register_retention_refusal(self.env._(
                "%(entry)s cannot be created archived: it stays in the "
                "register until %(date)s, at least five years after the "
                "incident became known (s. 8 of the Regulation respecting "
                "confidentiality incidents) and at least five years after the "
                "entry was recorded (a rule of this register)."))
        # Une entrée ne naît pas « inscrite par erreur » : la mention se pose sur une entrée
        # qui existe, par la personne responsable (voir `write`). Jugé sur le résultat.
        born_marked = incidents.filtered(
            lambda i: i.state == "mistake" or i.mistake_reason
            or i.mistake_marked_by_id or i.mistake_marked_on)
        if born_marked:
            raise UserError(self.env._(
                "%(entry)s cannot be created as recorded by mistake: the mark "
                "is put on an entry that exists, by the person in charge of "
                "the protection of personal information, with its reason.",
                entry=born_marked[0].display_name))
        # Les nombres d'un avis reçu d'un mandataire se gardent tels qu'ils sont arrivés :
        # refuser ici ferait échouer la réception. L'avis à la Commission, lui, les refuse.
        incidents.filtered(lambda i: not i.processor_notice_locked)._check_subject_counts()
        return incidents

    def copy(self, default=None):
        # Une copie serait une entrée de plus au registre, retenue cinq ans, pour un incident
        # qui n'a pas eu lieu deux fois.
        raise UserError(self.env._(
            "An entry of the confidentiality incident register is not "
            "duplicated: each incident is recorded once, with its own facts. "
            "Record a new incident instead."))

    def _check_subject_counts(self, count=None, quebec=None):
        """Des nombres de personnes qui se tiennent : jamais négatifs, et pas plus de
        résidents du Québec que de personnes concernées.

        Les deux arguments servent à juger une écriture AVANT de la faire (None = la valeur
        de la fiche).
        """
        for incident in self:
            total = incident.subject_count if count is None else (count or 0)
            in_quebec = incident.subject_count_quebec if quebec is None else (quebec or 0)
            if total < 0 or in_quebec < 0:
                raise UserError(self.env._(
                    "%(entry)s: a number of persons cannot be negative.",
                    entry=incident.display_name))
            if in_quebec > total:
                raise UserError(self.env._(
                    "%(entry)s: the number of persons residing in Québec "
                    "(%(quebec)s) cannot exceed the number of persons concerned "
                    "(%(count)s). Enter the number of persons concerned first.",
                    entry=incident.display_name, quebec=in_quebec, count=total))

    def _register_house(self):
        """Ce recordset dans la langue de la maison : celle des notes que le registre écrit au fil."""
        return self.with_context(
            lang=self.env["privacy.destruction.register"].sudo()._langue_du_registre())

    # Ce qui dit À QUEL registre l'entrée appartient.
    _REGISTER_ANCHOR_FIELDS = ("company_id", "partner_id")
    # Qui a posé la mention « inscrite par erreur », et quand : écrit par le registre.
    _MISTAKE_STAMP_FIELDS = ("mistake_marked_by_id", "mistake_marked_on")

    _PROCESSOR_FIELDS = (
        "processor_partner_id", "processor_notice_ref", "processor_notice_version",
        "processor_notice_received_at", "processor_notice_last_received_at",
        "processor_notice_sha256", "processor_notice_pdf", "processor_notice_pdf_name",
        "processor_facts",
    )

    def write(self, vals):
        # Conservation (art. 8 du règlement) : pour tous, superutilisateur compris. La durée
        # ne dépend pas de qui écrit.
        if "active" in vals and not vals["active"]:
            kept = self.filtered("active")._register_entries_still_kept()
            if kept:
                # Archivée, l'entrée sort des listes où le registre se consulte : ce serait la
                # faire disparaître sans le mot. (La copie ENTIÈRE du registre, elle, porte
                # aussi les archivées : voir `action_print_register_copy`.)
                raise kept[0]._register_retention_refusal(self.env._(
                    "%(entry)s is kept in the register until %(date)s: at "
                    "least five years after the incident became known (s. 8 of "
                    "the Regulation respecting confidentiality incidents), and "
                    "at least five years after the entry was recorded (a rule "
                    "of this register). It cannot be archived before then: an "
                    "archived entry no longer appears in the lists where the "
                    "register is consulted."))
        officer = self._register_officer_acts()

        # --- « Inscrite par erreur » : posée, motivée et levée par la seule personne
        # responsable. Jugé sur le PASSAGE, lu avant l'écriture.
        if any(f in vals for f in self._MISTAKE_STAMP_FIELDS):
            raise UserError(self.env._(
                "Who marked an entry as recorded by mistake, and when, is "
                "written by the register, not by hand."))
        mistaken = self.filtered(lambda i: i.state == "mistake")
        marking = (self - mistaken) if vals.get("state") == "mistake" else self.browse()
        unmarking = mistaken if "state" in vals and vals["state"] != "mistake" else self.browse()
        if (marking or unmarking or "mistake_reason" in vals) and not officer:
            raise UserError(self.env._(
                "Only the person in charge of the protection of personal "
                "information marks an entry as recorded by mistake, writes "
                "its reason, or lifts the mark."))
        if marking:
            reasons = [vals["mistake_reason"]] if "mistake_reason" in vals else marking.mapped("mistake_reason")
            if not all(_filled(reason) for reason in reasons):
                raise UserError(self.env._(
                    "%(entry)s cannot be marked as recorded by mistake "
                    "without its reason: say why this entry should not have "
                    "been recorded.", entry=marking[0].display_name))
        staying_mistaken = mistaken - unmarking
        if staying_mistaken:
            if "mistake_reason" in vals and not _filled(vals["mistake_reason"]):
                raise UserError(self.env._(
                    "The reason of %(entry)s, recorded by mistake, cannot be "
                    "erased: it is what the copy of the register shows for "
                    "this entry.", entry=staying_mistaken[0].display_name))
            # La provenance d'un avis reçu suit sa propre règle, plus bas : une mise à jour
            # du mandataire doit pouvoir arriver sur une entrée marquée.
            if not officer and any(f not in self._PROCESSOR_FIELDS and f != "processor_notice_locked"
                                   for f in vals):
                raise UserError(self.env._(
                    "%(entry)s is marked as recorded by mistake: it is no "
                    "longer changed, except by the person in charge of the "
                    "protection of personal information.",
                    entry=staying_mistaken[0].display_name))
        if unmarking:
            # La mention levée, son motif et sa signature partent avec elle ; le suivi du
            # fil les garde.
            vals = dict(vals, mistake_marked_by_id=False, mistake_marked_on=False)
            vals.setdefault("mistake_reason", False)

        # --- À quel registre l'entrée appartient : passé l'étape « Déclaré », la société et
        # l'organisation ne se changent plus que par la personne responsable. Revenir à
        # « Déclaré » pour le faire quand même lui est réservé aussi.
        if not officer:
            if vals.get("state") == "draft" and self.filtered(lambda i: i.state != "draft"):
                raise UserError(self.env._(
                    "%(entry)s does not go back to the \"Reported\" step, "
                    "except by the person in charge of the protection of "
                    "personal information.",
                    entry=self.filtered(lambda i: i.state != "draft")[0].display_name))
            anchors = [f for f in self._REGISTER_ANCHOR_FIELDS if f in vals]
            for incident in self.filtered(lambda i: i.state != "draft"):
                if any(incident[f].id != (getattr(vals[f], "id", vals[f]) or False) for f in anchors):
                    raise UserError(self.env._(
                        "%(entry)s is past the \"Reported\" step: its company "
                        "and the organization whose register carries it are "
                        "changed only by the person in charge of the "
                        "protection of personal information.",
                        entry=incident.display_name))
            # La date de prise de connaissance reste corrigeable : la reculer ne libère pas
            # une entrée que le plancher d'inscription retient (`_register_kept_until`). Mais
            # une correction qui AVANCE le terme appliqué (une entrée ancienne dont on efface
            # la fin de période, par exemple) est réservée à la personne responsable.
            if "awareness_date" in vals or "awareness_date_end" in vals:
                for incident in self:
                    before = incident._register_kept_until()
                    after = incident._register_kept_until(
                        vals.get("awareness_date"), vals.get("awareness_date_end"))
                    if before and after and after < before:
                        raise UserError(self.env._(
                            "%(entry)s: this correction would bring forward "
                            "the date until which the register keeps the "
                            "entry, from %(before)s to %(after)s. Only the "
                            "person in charge of the protection of personal "
                            "information makes it.",
                            entry=incident.display_name,
                            before=format_date(self.env, before), after=format_date(self.env, after)))

        if "subject_count" in vals or "subject_count_quebec" in vals:
            self._check_subject_counts(vals.get("subject_count"), vals.get("subject_count_quebec"))

        # La clôture se juge sur le PASSAGE à « clos », lu avant l'écriture : réécrire une
        # entrée déjà close ne rejoue pas le contrôle entier. Mais une écriture qui lui
        # RETIRE un élément est refusée (jugé après l'écriture, sur ce qui manque de plus).
        closing = self.filtered(lambda i: i.state != "closed") if vals.get("state") == "closed" else self.browse()
        staying_closed = (self.filtered(lambda i: i.state == "closed")
                          if vals.get("state", "closed") == "closed" else self.browse())
        gaps_before = {incident.id: incident._register_gap_keys() for incident in staying_closed}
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
        res = super().write(vals)
        # Après l'écriture : la même écriture peut apporter le dernier élément manquant.
        closing._check_register_complete_to_close()
        staying_closed._check_closed_entry_not_emptied(gaps_before)
        if marking:
            # Qui et quand : écrits ici, sur les seules entrées qui viennent d'être marquées.
            super(PrivacyIncident, marking).write({
                "mistake_marked_by_id": self.env.uid, "mistake_marked_on": fields.Datetime.now()})
            house = self._register_house()
            for incident in marking:
                incident._message_log(body=Markup("<p>%s</p><p>%s</p>") % (
                    house.env._(
                        "Entry marked as recorded by mistake. It stays in the "
                        "register and in its copy, with this mention and its "
                        "reason:"),
                    incident.mistake_reason))
        if unmarking:
            house = self._register_house()
            for incident in unmarking:
                incident._message_log(body=Markup("<p>%s</p>") % house.env._(
                    "The mention \"recorded by mistake\" was lifted: the entry "
                    "is an entry of the register like the others again."))
        return res

    def _check_closed_entry_not_emptied(self, gaps_before):
        """Une entrée close ne perd pas un élément du registre : il faut la rouvrir.

        `gaps_before` : par identifiant, les clés qui manquaient AVANT l'écriture. Une entrée
        close qui était déjà incomplète (close avant le contrôle de clôture) se complète
        librement ; seule une lacune de PLUS est refusée.
        """
        for incident in self:
            lost = [label for key, label in incident._register_missing_elements()
                    if key not in gaps_before.get(incident.id, set())]
            if lost:
                raise UserError(self.env._(
                    "%(entry)s is closed: this change would leave its register "
                    "entry incomplete within the meaning of section 7 of the "
                    "Regulation respecting confidentiality incidents (%(missing)s). "
                    "Reopen the entry to work on it.",
                    entry=incident.display_name, missing=", ".join(lost)))

    def unlink(self):
        # Art. 8 du règlement : conservation minimale de cinq ans. Pour tous, superutilisateur
        # compris : une demande de destruction exécutée en sudo ne doit pas passer non plus.
        kept = self._register_entries_still_kept()
        if kept:
            raise kept[0]._register_retention_refusal(self.env._(
                "%(entry)s is kept in the register until %(date)s. An entry of "
                "the confidentiality incident register is kept for at least "
                "five years after the organization became aware of the "
                "incident (s. 8 of the Regulation respecting confidentiality "
                "incidents). This register also keeps it at least five years "
                "after it was recorded, so that correcting a date never "
                "releases an entry. It cannot be deleted before then."))
        return super().unlink()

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

    def action_mark_mistake(self):
        """« Inscrite par erreur » : le motif se saisit d'abord, sur la fiche."""
        self.write({"state": "mistake"})

    def action_unmark_mistake(self):
        """Lever la mention : l'entrée reprend à l'évaluation, comme une entrée rouverte."""
        self.write({"state": "assessment"})

    @api.model
    def action_print_register_copy(self):
        """La copie entière du registre de la société courante, entrées archivées comprises.

        Art. 3.8 de la Loi : une copie du registre est transmise à la Commission sur demande.
        Rien n'est envoyé d'ici : le document se remet par les moyens de l'organisation.
        """
        entries = self.with_context(active_test=False).search([("company_id", "=", self.env.company.id)])
        if not entries:
            raise UserError(self.env._(
                "The confidentiality incident register of %s has no entry: "
                "there is nothing to copy.", self.env.company.name))
        return self.env.ref("privacy_incident.action_report_incident_register").report_action(entries)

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
