from odoo import SUPERUSER_ID, _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import email_normalize


class ResPartner(models.Model):
    _inherit = "res.partner"

    # Minor / Guardian relationship
    is_minor_child = fields.Boolean(
        string="Minor",
        help="Check if this contact is a minor (under 14 years of age). "
             "Consents will be addressed to the legal guardians.",
    )
    legal_guardian_ids = fields.Many2many(
        comodel_name="res.partner",
        relation="res_partner_legal_guardian_rel",
        column1="child_id",
        column2="guardian_id",
        string="Legal guardians",
        help="Parents or tutors of the minor",
    )
    minor_child_ids = fields.Many2many(
        comodel_name="res.partner",
        relation="res_partner_legal_guardian_rel",
        column1="guardian_id",
        column2="child_id",
        string="Dependent children",
    )

    # Consent records
    consent_ids = fields.One2many(
        comodel_name="privacy.consent",
        inverse_name="subject_partner_id",
        string="Consent records",
    )
    consent_count = fields.Integer(
        compute="_compute_consent_stats",
        string="Number of consents",
    )

    # Preferences
    preference_id = fields.Many2one(
        comodel_name="privacy.contact.preference",
        string="Privacy preferences",
        compute="_compute_preference_id",
        inverse="_inverse_preference_id",
        help="The contact's privacy and communication preferences",
    )

    # Consent badges (computed)
    has_marketing_consent = fields.Boolean(
        compute="_compute_consent_badges",
        string="Marketing consent",
        help="Has an active consent granted for marketing purposes",
    )
    has_recording_consent = fields.Boolean(
        compute="_compute_consent_badges",
        string="Recording consent",
        help="Has an active consent granted for recording purposes",
    )
    has_reference_consent = fields.Boolean(
        compute="_compute_consent_badges",
        string="Reference consent",
        help="Has an active consent granted to be used as a reference",
    )

    # Quick access to DNC status
    do_not_contact = fields.Boolean(
        compute="_compute_do_not_contact",
        string="Do Not Contact",
        help="Main \"Do Not Contact\" flag from the preferences",
    )

    # Responsable de la protection des renseignements personnels de l'organisation
    # (art. 3.1 P-39.1). Stocké ici une fois : la société le reprend par son partenaire.
    privacy_officer_partner_id = fields.Many2one(
        comodel_name="res.partner",
        string="Privacy officer",
        tracking=True,
        copy=False,
        ondelete="restrict",
        groups="privacy_consent.group_privacy_user",
        help="The person who exercises the function of person in charge "
             "of the protection of personal information for this "
             "organization: by default the person exercising the highest "
             "authority, or the person to whom that function was "
             "delegated in writing (s. 3.1).",
    )
    privacy_officer_email = fields.Char(
        string="Designated receiving address",
        tracking=True,
        copy=False,
        groups="privacy_consent.group_privacy_user",
        help="The address where this organization agrees to receive "
             "notices concerning its personal information, for example a "
             "mandatary's breach notice. A document is presumed received "
             "there as soon as it becomes accessible at that address "
             "(C-1.1, s. 31). Without it, no notice is sent: the address "
             "is never guessed.",
    )
    privacy_officer_public_url = fields.Char(
        string="Published contact information",
        tracking=True,
        copy=False,
        groups="privacy_consent.group_privacy_user",
        help="The page of the organization's website where the title and "
             "contact information of its person in charge of the "
             "protection of personal information are published (s. 3.1).",
    )

    # Art. 3.1 : la personne ayant la plus haute autorité exerce la fonction ; elle peut
    # la déléguer PAR ÉCRIT. La date et l'écrit se gardent ici. Ils
    # sont dans `_PRIVACY_OFFICER_FIELDS` : une usagère les effaçait.
    privacy_officer_delegation_date = fields.Date(
        string="Delegated in writing on",
        tracking=True,
        copy=False,
        groups="privacy_consent.group_privacy_user",
        help="The person with the highest authority in the organization holds the "
             "function of person in charge of the protection of personal information, "
             "and may delegate it in writing (s. 3.1). Leave empty when that person "
             "holds the function themself.",
    )
    privacy_officer_delegation_file = fields.Binary(
        string="Written delegation",
        attachment=True,
        copy=False,
        groups="privacy_consent.group_privacy_user",
    )
    privacy_officer_delegation_filename = fields.Char(
        string="Delegation file name",
        copy=False,
        groups="privacy_consent.group_privacy_user",
    )

    _PRIVACY_OFFICER_FIELDS = ("privacy_officer_partner_id", "privacy_officer_email",
                               "privacy_officer_public_url", "privacy_officer_delegation_date",
                               "privacy_officer_delegation_file", "privacy_officer_delegation_filename")

    def _privacy_officer_change(self, vals):
        """Les champs de désignation dont `vals` change vraiment la valeur.

        Le formulaire d'Odoo 18 envoie tous ses champs à la création, `False` compris, et une
        fusion de contacts réécrit ce qui ne bouge pas : seule une vraie différence compte.
        """
        changes = []
        for name in self._PRIVACY_OFFICER_FIELDS:
            if name not in vals:
                continue
            new = vals[name] or False
            for partner in self.sudo():
                old = partner[name].id if name == "privacy_officer_partner_id" else partner[name]
                if (old or False) != new:
                    changes.append(name)
                    break
        return changes

    def _privacy_officer_guard(self):
        if not self.env.user.has_group("privacy_consent.group_privacy_manager"):
            raise AccessError(_("Designating the person in charge of the "
                                "protection of personal information "
                                "requires the Privacy Manager role."))

    def write(self, vals):
        # Lire la désignation suffit au rôle d'utilisateur ; la changer décide où partent des
        # avis légaux et qui peut en accuser réception : c'est au gestionnaire de le faire.
        if not self.env.su and any(f in vals for f in self._PRIVACY_OFFICER_FIELDS) \
                and self._privacy_officer_change(vals):
            self._privacy_officer_guard()
        return super().write(vals)

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su and any(vals.get(f) for vals in vals_list for f in self._PRIVACY_OFFICER_FIELDS):
            self._privacy_officer_guard()
        partners = super().create(vals_list)
        # `default_privacy_officer_*` du contexte et `ir.default` ne passent pas par `vals` :
        # on juge le résultat.
        if not self.env.su and any(p[f] for p in partners.sudo() for f in self._PRIVACY_OFFICER_FIELDS):
            self._privacy_officer_guard()
        return partners

    @api.constrains("privacy_officer_email")
    def _check_privacy_officer_email(self):
        for partner in self.sudo():
            if partner.privacy_officer_email and not email_normalize(partner.privacy_officer_email):
                raise ValidationError(_(
                    "The designated receiving address \"%s\" is not a "
                    "valid email address.",
                    partner.privacy_officer_email))

    def _privacy_officer_address(self):
        """Le responsable de cette organisation et l'adresse où l'aviser.

        Rend (contact, adresse). Seule l'adresse désignée, saisie par un gestionnaire de la vie
        privée, compte : ni le courriel général de l'organisation, ni celui de la fiche contact
        du responsable, que tout gestionnaire de contacts peut modifier. Un avis légal ne part
        pas à une adresse devinée.

        Lue sur l'enregistrement LUI-MÊME, jamais sur sa société mère : un gestionnaire de
        contacts qui rattache le client A sous le client B ne doit pas dérouter les avis de A.
        """
        self.ensure_one()
        org = self.sudo()
        return org.privacy_officer_partner_id, email_normalize(org.privacy_officer_email or "") or ""

    @api.depends("consent_ids")
    def _compute_consent_stats(self):
        for partner in self:
            partner.consent_count = len(partner.consent_ids)

    def _compute_preference_id(self):
        Preference = self.env["privacy.contact.preference"]
        for partner in self:
            preference = Preference.search([
                ("partner_id", "=", partner.id),
                ("company_id", "=", self.env.company.id),
            ], limit=1)
            partner.preference_id = preference.id if preference else False

    def _inverse_preference_id(self):
        # Allow setting preference via this field
        pass

    @api.depends("consent_ids", "consent_ids.status", "consent_ids.purpose_id",
                 "consent_ids.voided_at")
    def _compute_consent_badges(self):
        for partner in self:
            active_consents = partner.consent_ids.filtered(
                lambda c: c.status == "granted" and not c.voided_at
            )
            # Check for marketing consent
            partner.has_marketing_consent = any(
                c.purpose_id.code == "marketing" for c in active_consents
            )
            # Check for recording consent
            partner.has_recording_consent = any(
                c.purpose_id.code == "recording" for c in active_consents
            )
            # Check for reference consent
            partner.has_reference_consent = any(
                c.purpose_id.code == "reference" for c in active_consents
            )

    def _compute_do_not_contact(self):
        Preference = self.env["privacy.contact.preference"]
        for partner in self:
            preference = Preference.search([
                ("partner_id", "=", partner.id),
                ("company_id", "=", self.env.company.id),
            ], limit=1)
            partner.do_not_contact = preference.do_not_contact if preference else False

    def _privacy_commercial_consents_granted(self):
        """The consents to commercial messages still granted to these contacts."""
        return self.env["privacy.consent"].sudo().search([
            ("subject_partner_id", "in", self.ids),
            ("status", "=", "granted"),
            ("voided_at", "=", False),
            ("purpose_id.commercial_messages", "=", True),
        ])

    def _privacy_withdraw_marketing_consents(self, request_obj=None):
        """Withdraw in the register the consents to commercial messages still granted to
        these contacts: they unsubscribed themselves (`request_obj`: the HTTP request of
        that gesture, which the proof then describes). Returns the consents withdrawn.
        """
        consents = self._privacy_commercial_consents_granted()
        now = fields.Datetime.now()
        for consent in consents:
            reason = self.env._(
                "Unsubscribed by the person: the address was put on the mailing blacklist.")
            consent.write({
                "status": "withdrawn",
                "withdrawn_at": now,
                "withdrawal_reason": reason,
            })
            self.env["privacy.consent.evidence"].sudo()._privacy_record_unsubscribe(
                consent, reason, now, request_obj)
        return consents

    def _privacy_flag_blacklisted_marketing_consents(self, blacklist_entry=None, shared=False):
        """Staff or the system put the address of these contacts on the mailing blacklist
        (a request by phone, repeated bounces): nobody knows that the person withdrew.
        The register is left as it is; whoever keeps it gets ONE to-do on each consent to
        commercial messages still granted, to withdraw it if the person asked.
        Returns the consents flagged.
        """
        consents = self._privacy_commercial_consents_granted()
        Consent = consents.browse()
        todo = self.env.ref("mail.mail_activity_data_todo", raise_if_not_found=False)
        flagged = Consent
        for consent in consents:
            summary = self.env._("Address on the mailing blacklist: check this consent")
            if todo and self.env["mail.activity"].sudo().search_count([
                    ("res_model", "=", "privacy.consent"), ("res_id", "=", consent.id),
                    ("activity_type_id", "=", todo.id), ("summary", "=", summary)], limit=1):
                continue
            user = consent._expiry_warning_user()
            if not user:
                continue
            if shared:
                note = self.env._(
                    "Someone unsubscribed the address of %(person)s from the mailings, and "
                    "several contacts share that address (archived ones included): nobody "
                    "knows which of them asked. This consent is still "
                    "granted in the register. If this person asked, withdraw it.",
                    person=consent.subject_partner_id.display_name)
            else:
                note = self.env._(
                    "The address of %(person)s was put on the mailing blacklist by "
                    "%(user)s. This consent to commercial messages is still granted in the "
                    "register. If the person asked to stop receiving them, withdraw it.",
                    person=consent.subject_partner_id.display_name,
                    user=self.env.user.display_name)
            # From an unsubscribe page the session is public: the to-do is created by the
            # system, not by "Public user".
            record = consent.with_user(SUPERUSER_ID) if self.env.user.share else consent
            record.activity_schedule(
                "mail.mail_activity_data_todo", summary=summary, note=note, user_id=user.id)
            flagged |= consent
        return flagged

    def action_view_consents(self):
        """Open consent records for this partner."""
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Consents - %s", self.name),
            "res_model": "privacy.consent",
            "views": [[False, "list"], [False, "form"]],
            "domain": [("subject_partner_id", "=", self.id)],
            "context": {"default_subject_partner_id": self.id},
        }

    def action_view_preferences(self):
        """Open or create privacy preferences."""
        self.ensure_one()
        Preference = self.env["privacy.contact.preference"]
        preference = Preference.search([
            ("partner_id", "=", self.id),
            ("company_id", "=", self.env.company.id),
        ], limit=1)

        if preference:
            return {
                "type": "ir.actions.act_window",
                "name": self.env._("Preferences - %s", self.name),
                "res_model": "privacy.contact.preference",
                "view_mode": "form",
                "res_id": preference.id,
            }
        else:
            return {
                "type": "ir.actions.act_window",
                "name": self.env._("Preferences - %s", self.name),
                "res_model": "privacy.contact.preference",
                "view_mode": "form",
                "context": {"default_partner_id": self.id},
            }

    def action_request_consent(self):
        """Open wizard to request consent.

        If opened from a minor's form: the subject is the minor child,
        and the emails will be sent to all legal guardians automatically.
        If opened from a guardian's form: include all minor children as
        subjects so consent can be requested for each child.
        """
        self.ensure_one()
        subject_ids = [self.id]
        if not self.is_minor_child and self.minor_child_ids:
            # Guardian: include all minor children as subjects
            subject_ids = self.minor_child_ids.ids
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Request consent"),
            "res_model": "privacy.consent.request.wizard",
            "view_mode": "form",
            "target": "new",
            "context": {"default_partner_ids": [(6, 0, subject_ids)]},
        }

    # === Ce qu'une fiche de contact perd quand on l'anonymise ===
    #
    # `name` est REMPLACÉ, pas vidé : il est obligatoire chez Odoo. Les champs
    # ci-dessous sont vidés quand ils existent sur le locataire.
    # ⚠ La seconde ligne a été ajoutée après coup : ces quatre champs
    # identifient DIRECTEMENT, et trois d'entre eux survivaient à l'effacement
    # de la rue, de la ville et du code postal. `company_registry` porte le NEQ
    # au Québec (les numéros vivent hors du champ `vat`), les deux coordonnées
    # géographiques pointent le domicile à sept décimales, et `barcode` sert de
    # clé d'identification aux lecteurs. Ils sont vidés QUAND ils existent : un
    # locataire sans `barcode` n'en porte pas le champ.
    _PRIVACY_ANONYMIZE_CLEARED = (
        "email", "phone", "mobile", "street", "street2", "city", "zip",
        "vat", "website", "function", "title", "comment", "ref", "image_1920",
        "company_registry", "partner_latitude", "partner_longitude", "barcode",
    )

    def _privacy_anonymize(self):
        """Retire de la fiche ce qui identifie la personne, ou refuse et le dit.

        🔴 Avant ce lot, « anonymiser » un contact l'ARCHIVAIT, point : la fiche
        restait en base avec son nom, son courriel et son téléphone,
        consultable en cochant « Archivé », pendant que le registre scellait une
        anonymisation. `res.partner` porte `active` et pas `notes`, donc c'était
        le cas le plus courant du défaut.

        ⚠ **Refus sur une fiche qui porte des pièces comptables** (règle retenue). Les factures se conservent six ans et portent
        le nom du client : anonymiser la fiche les rendrait au nom d'une
        « Personne anonymisée », ce qui est une décision comptable et juridique,
        pas un geste d'exécution. La demande consigne le refus et la décision
        remonte à une personne.

        ⚠ **Refus sur une fiche qui porte un compte usager** (règle retenue, archivés compris). Sans lui, anonymiser la fiche d'un
        employé renommait son compte « Personne anonymisée » et archivait la
        fiche sans retirer un seul accès : le compte gardait ses groupes, ses
        jetons et son historique. Retirer un accès est une décision, pas un
        geste d'exécution.

        ⚠ **Ce qui reste, et que l'entrée de registre ne prétend donc pas avoir
        détruit** : le fil de discussion (`mail.message`), les comptes bancaires
        (`res.partner.bank`), et les enregistrements liés qui portent leur propre
        copie. Le registre nomme exactement les champs partis, donc l'entrée ne
        surclaime pas. Les ponts les prendront un modèle à la fois.
        """
        self.ensure_one()
        retenues = self._privacy_accounting_holds()
        if retenues:
            raise UserError(_(
                "\"%(nom)s\" has %(n)s accounting document(s) that name "
                "it. Anonymization is refused: these documents are kept "
                "and would remain in the name of an \"Anonymized "
                "person\". The decision belongs to a person; it is not "
                "automatic.",
                nom=self.display_name, n=retenues,
            ))
        comptes = self._privacy_user_account_holds()
        if comptes:
            raise UserError(_(
                "\"%(nom)s\" has %(n)s user account(s). Anonymization is "
                "refused: emptying the record would rename the account "
                "\"Anonymized person\" and archive the record without "
                "removing a single access. Removing the account, its "
                "groups and its tokens is a decision that belongs to a "
                "person.",
                nom=self.display_name, n=comptes,
            ))
        vals = {"name": _("Anonymized person (personal information erased "
                          "on %s)", fields.Date.today())}
        # 🔴 **On ne nomme au registre que ce qui portait VRAIMENT une valeur**
        #. La version d'avant écrivait `False` sur les 17
        # champs présents et rendait les clés de `vals` : une fiche qui ne
        # portait qu'un nom et un courriel faisait attester DIX-NEUF éléments
        # détruits pour deux réels. C'est le surclaim que toute cette tâche
        # combat, et le lot avait déjà retiré `active` de la liste pour
        # exactement ce motif.
        # ⚠ L'écriture, elle, porte sur TOUS les champs présents : écrire
        # `False` sur un champ déjà vide ne coûte rien, et un champ « faux mais
        # renseigné » (une chaîne vide, un 0.0 de latitude) part quand même.
        # Ce qui est mesuré pour le registre, c'est la valeur d'AVANT.
        vides = []
        for champ in self._PRIVACY_ANONYMIZE_CLEARED:
            if champ in self._fields:
                if self[champ]:
                    vides.append(champ)
                vals[champ] = False
        if "active" in self._fields:
            vals["active"] = False
        self.sudo().write(vals)
        # ⚠ `active` ne figure PAS dans la liste rendue, alors qu'il est bien
        # écrit. Le registre reprend cette liste dans « Éléments détruits » :
        # y nommer `active` présenterait l'archivage comme un effacement, et
        # l'archivage ne retire rien. La fiche archivée se lit dans son état,
        # pas dans une attestation de destruction.
        # ⚠ `name` est toujours nommé : il est obligatoire, donc il portait une
        # valeur, et il vient d'être remplacé. La liste n'est donc jamais vide,
        # et la primitive ne lève pas sur une fiche qui ne portait qu'un nom.
        return ["name"] + sorted(vides)

    def _privacy_accounting_holds(self):
        """Nombre de pièces comptables COMPTABILISÉES qui nomment cette fiche.

        Lu sur `account.move` plutôt que sur une règle de conservation : c'est la
        pièce rendue au client qui porte son nom, et c'est elle qui se conserve.
        Rend 0 quand la comptabilité n'est pas installée chez le locataire.

        🔴 **Trois canaux, un seul état**. La
        version d'avant ne comptait que `partner_id` et retenait tout état hors
        brouillon :

        * une fiche « Adresse de livraison » n'est nommée que par
          `partner_shipping_id` : elle rendait 0, s'anonymisait, et des pièces
          conservées six ans imprimaient « Personne anonymisée » en adresse de
          livraison, exactement le dommage que la règle retenue voulait
          empêcher ;
        * une personne portée seulement par une LIGNE d'écriture
          (`account.move.line.partner_id`, le cas des ventilations analytiques et
          des écritures de salaire) passait aussi ;
        * à l'inverse, une facture ANNULÉE suffisait à refuser l'effacement :
          `state != "draft"` englobe `cancel`. Une pièce annulée n'est pas une
          facture émise, et un faux refus empêche une personne d'exercer son
          droit. On retient donc `posted` SEULEMENT.

        La règle est écrite ici : la règle écrite ici est « compte une
        pièce comptabilisée qui NOMME la personne, par l'un des trois canaux ».
        """
        self.ensure_one()
        if "account.move" not in self.env:
            return 0
        Move = self.env["account.move"].sudo()
        domaine = [("state", "=", "posted")]
        canaux = [("partner_id", "=", self.id)]
        if "partner_shipping_id" in Move._fields:
            canaux.append(("partner_shipping_id", "=", self.id))
        if "line_ids" in Move._fields and "account.move.line" in self.env:
            canaux.append(("line_ids.partner_id", "=", self.id))
        # Une seule recherche, donc une pièce nommée par deux canaux ne compte
        # qu'une fois : le nombre paraît dans le message de refus.
        domaine += ["|"] * (len(canaux) - 1) + canaux
        return Move.search_count(domaine)

    def _privacy_user_account_holds(self):
        """Nombre de comptes usager portés par cette fiche, ARCHIVÉS COMPRIS.

        ⚠ `active_test=False` est voulu : un compte archivé garde ses groupes,
        ses jetons d'API et son historique, et se rouvre d'un clic. Une
        autre forme envisagée offrait « refuser seulement si le compte est
        actif » ; on a tranché le refus simple, pour que la règle se dise
        au registre en une phrase.
        """
        self.ensure_one()
        return self.env["res.users"].sudo().with_context(
            active_test=False).search_count([("partner_id", "=", self.id)])
