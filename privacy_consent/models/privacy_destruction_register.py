import hashlib
import json
import logging

from markupsafe import Markup

from odoo import api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

# 🔴 Les méthodes qui GARDENT l'enregistrement debout. Une entrée qui
# en désigne un sous l'une d'elles ne peut pas se dire « entière », dont l'aide
# du champ affirme que l'enregistrement visé n'existe plus.
_SURVIVING_METHODS = ("anonymize", "archive", "manual")

# Les méthodes qui affirment que l'enregistrement a DISPARU. « anonymize » et
# « archive » disent l'inverse : la ligne survit, neutralisée ou mise de côté.
_REMOVAL_METHODS = ("delete", "secure_wipe")


class PrivacyDestructionRegister(models.Model):
    """Registre de destruction immuable (Art. 3.2 LPRPSP).

    Chaque destruction de renseignements personnels est consignée ici.
    Les entrées ne peuvent être ni modifiées (sauf notes) ni supprimées.
    Le hash de vérification garantit l'intégrité de chaque entrée.
    """

    _name = "privacy.destruction.register"
    _description = "Destruction register"
    _inherit = ["privacy.framework.mixin"]
    _order = "destruction_date desc, id desc"
    _rec_name = "register_number"

    register_number = fields.Char(
        string="Register number",
        readonly=True,
        copy=False,
        index=True,
    )

    # Links
    destruction_request_id = fields.Many2one(
        comodel_name="privacy.destruction.request",
        string="Destruction request",
        ondelete="set null",
        index=True,
    )
    campaign_id = fields.Many2one(
        comodel_name="privacy.destruction.campaign",
        string="Campaign",
        ondelete="set null",
        index=True,
    )

    # Execution details
    destruction_date = fields.Datetime(
        string="Destruction date",
        required=True,
        readonly=True,
        default=fields.Datetime.now,
    )
    destroyed_by_id = fields.Many2one(
        comodel_name="res.users",
        string="Destroyed by",
        required=True,
        readonly=True,
        default=lambda self: self.env.user,
    )
    approved_by_id = fields.Many2one(
        comodel_name="res.users",
        string="Approved by",
        required=True,
        readonly=True,
        # The sealed entries are not rewritten: this says how to
        # read the ones written before the approval was recorded.
        help="For an entry written by a destruction request: the person who approved "
             "the request. Entries written before version 18.0.6.5.0 carry instead the "
             "account that executed it. For a campaign: the person who approved the "
             "campaign. For an automatic retention rule: the account under which the "
             "rule ran.",
    )

    # Destroyed record snapshot
    res_model = fields.Char(
        string="Model",
        readonly=True,
        help="Technical model of the destroyed record",
    )
    res_id = fields.Integer(
        string="Record ID",
        readonly=True,
    )
    res_name = fields.Char(
        string="Record name",
        readonly=True,
        help="Name displayed at the time of destruction",
    )
    document_description = fields.Text(
        string="Description of the destroyed data",
        required=True,
        readonly=True,
    )

    # PI metadata
    pi_categories = fields.Char(
        string="PI categories",
        readonly=True,
        help="Categories of personal information concerned",
    )
    subject_count = fields.Integer(
        string="Persons concerned",
        default=1,
        readonly=True,
    )

    # Method
    destruction_method = fields.Selection(
        selection=[
            ("anonymize", "Anonymization"),
            ("delete", "Deletion"),
            ("secure_wipe", "Secure erasure"),
            ("archive", "Archiving"),
            ("manual", "Manual"),
        ],
        string="Destruction method",
        required=True,
        readonly=True,
    )

    # Portée — ce que l'entrée affirme avoir détruit DANS l'enregistrement visé.
    #
    # ⚠ Sans ce champ, le registre n'a aucune place pour dire « j'ai détruit une
    # PARTIE de cet enregistrement », et trois ponts en production écrivent
    # pourtant exactement cela : un pont qui purge les fichiers d'un transfert en
    # laissant le transfert debout, un autre qui efface les événements d'un profil
    # en gardant le profil, un troisième qui efface la transcription brute d'une
    # rencontre en conservant le compte rendu. Leur triplet
    # res_model / res_id / méthode « Suppression » se lit « cet enregistrement a
    # été supprimé » alors que la description dit le contraire.
    #
    # La garde de `create()` ne peut donc pas se contenter du triplet : elle lit
    # la portée d'abord. Une destruction partielle DOIT le déclarer ici, et
    # nommer dans `res_field` ce qui est parti.
    destruction_scope = fields.Selection(
        selection=[
            ("full", "Entire record"),
            ("partial", "Part of the record"),
        ],
        string="Destruction scope",
        default="full",
        required=True,
        readonly=True,
        help=(
            "\"Entire record\" states that the record concerned no longer "
            "exists. \"Part of the record\" states that it remains, minus "
            "what the \"Destroyed elements\" field names."
        ),
    )
    res_field = fields.Char(
        string="Destroyed elements",
        readonly=True,
        help=(
            "What was destroyed inside the record when the scope is "
            "partial: technical field names, or a short description of "
            "the subset (\"uploaded files\", \"campaign events\"). Empty "
            "when the scope is \"Entire record\"."
        ),
    )

    # Legal
    legal_basis = fields.Text(
        string="Legal basis",
        required=True,
        readonly=True,
    )
    retention_calendar_id = fields.Many2one(
        comodel_name="privacy.retention.calendar",
        string="Retention rule",
        ondelete="set null",
        readonly=True,
    )

    # Certificate link
    certificate_number = fields.Char(
        string="Certificate no.",
        readonly=True,
    )

    # Integrity — chained SHA-256 (each hash includes the prior entry's hash)
    verification_hash = fields.Char(
        string="Verification hash",
        readonly=True,
        copy=False,
        help=(
            "Chained SHA-256: each entry includes the hash of the "
            "previous entry, which detects any later insertion or "
            "modification."
        ),
    )
    previous_hash = fields.Char(
        string="Previous hash",
        readonly=True,
        copy=False,
        help="SHA-256 hash of the previous entry (integrity chain)",
    )

    # Company
    company_id = fields.Many2one(
        comodel_name="res.company",
        string="Company",
        default=lambda self: self.env.company,
        readonly=True,
    )

    # Notes is the only editable field after creation
    notes = fields.Text(string="Notes")

    # === Immutability enforcement ===

    def write(self, vals):
        """Prevent modification of register entries (legal immutability).

        Only 'notes' can be updated after creation.
        Hash is computed in create() via direct super() call — no bypass flag needed.
        """
        allowed_fields = {"notes"}
        if set(vals.keys()) - allowed_fields:
            citation = self._register_immutability_citation()
            raise UserError(
                self.env._('The destruction register is immutable under %(citation)s. Only the notes can be modified.', citation=citation)
            )
        return super().write(vals)

    def unlink(self):
        """Prevent deletion of register entries (legal immutability)."""
        citation = self._register_immutability_citation()
        raise UserError(
            self.env._('Destruction register entries cannot be deleted. This is required by %(citation)s.', citation=citation)
        )

    def _register_immutability_citation(self):
        """Citation backing the register's immutability, sourced from the
        applicable framework (Loi 25 fallback keeps the historical wording)."""
        loi25_default = (
            "la politique de conservation et de destruction de l'organisation "
            "(art. 3.2 LPRPSP)"
        )
        framework = self[:1].get_framework() if self else False
        return (framework and framework.register_immutability_citation) or loi25_default

    @api.model_create_multi
    def create(self, vals_list):
        """Generate register number and chained verification hash on creation."""
        # 🔴 Une entrée ne se crée pas à la main. Le droit de création
        # du registre laissait une personne écrire, par l'interface ou par RPC, une entrée
        # scellée qui nommait comme approbateur quelqu'un qui n'avait rien approuvé. Seul
        # le code du serveur écrit au registre : l'exécution d'une demande, celle d'une
        # campagne et les règles de conservation des ponts, qui passent toutes par
        # `sudo()`. Un appel RPC ne l'a jamais.
        if not self.env.su:
            raise UserError(self.env._(
                "A destruction register entry is written by the execution of a "
                "destruction request, of a campaign or of a retention rule. It cannot be "
                "created by hand."))
        # Prevent callers from injecting a forged hash via create vals.
        for vals in vals_list:
            vals.pop("verification_hash", None)
            vals.pop("previous_hash", None)
            self._assert_destruction_really_happened(vals)
            self._assert_scope_tells_the_truth(vals)
            if not vals.get("register_number"):
                vals["register_number"] = self.env["ir.sequence"].next_by_code(
                    "privacy.destruction.register"
                ) or "REG-NEW"
        records = super().create(vals_list)
        for record in records:
            # Fetch prior entry's hash (company-scoped) to build the chain.
            prior = self.search(
                [
                    ("id", "<", record.id),
                    ("company_id", "=", record.company_id.id),
                    ("verification_hash", "!=", False),
                ],
                order="id desc",
                limit=1,
            )
            previous_hash = prior.verification_hash if prior else ""
            hash_val = record._compute_verification_hash(previous_hash=previous_hash)
            # Bypass the immutability override via direct super() to persist
            # the integrity fields. sudo() keeps company rules from filtering.
            super(PrivacyDestructionRegister, record.sudo()).write({
                "previous_hash": previous_hash,
                "verification_hash": hash_val,
            })
        return records

    @api.model
    def _assert_scope_tells_the_truth(self, vals):
        """Refuse une anonymisation qui s'inscrit comme si l'enregistrement avait disparu.

        🔴 `_assert_destruction_really_happened` se tait
        volontairement pour `anonymize`, au motif que c'est « une affirmation
        moins forte ». Elle l'est, mais l'entrée passait alors avec son défaut de
        portée, `full`, dont l'aide dit en propres termes « affirme que
        l'enregistrement visé n'existe plus » — pendant que l'enregistrement était
        toujours là, anonymisé en apparence seulement. L'entrée se contredisait
        elle-même et rien ne l'arrêtait.

        Deux règles, et elles valent quel que soit le chemin d'exécution, parce
        que cette garde vit sur `create()` comme sa jumelle :

        * une entrée « Anonymisation » qui désigne un enregistrement précis DOIT
          déclarer une portée partielle. L'enregistrement survit par définition :
          anonymiser, c'est le garder en retirant ce qui identifie ;
        * toute portée partielle DOIT nommer ce qui est parti dans `res_field`.
          Sans ce nom, « partie de l'enregistrement » ne dit rien de vérifiable.

        🔴 **Elle lit le MODÈLE, plus seulement l'identifiant**. La version d'avant rendait la main dès qu'il
        n'y avait pas de `res_id`, or l'entrée construite depuis une demande
        RETIRE `res_model` et `res_id` quand rien n'a été vidé : elle partait
        donc avec le défaut du champ, `full`. Une entrée qui nomme un modèle
        anonymisé doit déclarer sa portée partielle, qu'elle désigne un
        identifiant ou un ensemble : « anonymisation » et « l'enregistrement
        n'existe plus » ne peuvent pas être vrais ensemble.

        ⚠ Elle se tait quand l'entrée ne nomme AUCUN modèle, et c'est voulu :
        sans modèle, `destruction_scope` n'a pas de référent, et deux formes
        légitimes passent par là. La première est l'entrée d'une demande dont
        la cible avait déjà disparu avant l'exécution (branche « DÉJÀ ABSENT ») : l'enregistrement n'existe vraiment plus, donc
        `full` est vrai, et refuser ferait annuler par la levée une destruction
        qui a réussi. La seconde est l'entrée de lot historique. `bf_appointment`
        écrit déjà exactement la forme attendue (`anonymize` + `partial` +
        `res_field`), et `bf_securetransfer_privacy` aussi : la garde formalise
        une convention déjà en production, elle ne l'invente pas.
        """
        portee = vals.get("destruction_scope") or "full"
        if portee == "partial" and not vals.get("res_field"):
            raise UserError(
                self.env._('A partial destruction must name what was destroyed in "Destroyed elements": without that name, "Part of the record" asserts nothing verifiable.')
            )
        if vals.get("destruction_method") != "anonymize":
            return
        if not vals.get("res_model"):
            return
        if portee == "partial":
            return
        cible = vals.get("res_id") or "ensemble"
        _logger.error(
            "privacy_consent: refus d'inscrire une anonymisation de %s,%s en "
            "portée « enregistrement entier » — anonymiser garde "
            "l'enregistrement, la portée doit être partielle et nommer les "
            "champs vidés.",
            vals.get("res_model"), cible,
        )
        raise UserError(
            self.env._('The entry says "Anonymization" of "%(name)s" (%(model)s,%(id)s) with an "Entire record" scope, which asserts that the record no longer exists. Anonymizing KEEPS it: the entry must declare a "Part of the record" scope and name the cleared fields.', name=vals.get('res_name') or cible, model=vals.get('res_model'), id=cible)
        )

    @api.model
    def _assert_destruction_really_happened(self, vals):
        """Refuse une entrée qui affirme la disparition d'un enregistrement vivant.

        🔴 **Pourquoi cette garde vit ICI et pas seulement dans les exécuteurs.**
        `_execute_destruction` est surchargeable, et cinq ponts le surchargent
        déjà. Chacun ne protège la chaîne que tant qu'il relaie à `super()` : un
        pont chargé après les autres qui oublie le relais fait taire toutes les
        gardes en amont, en silence, et la campagne se remet à archiver en
        certifiant « Suppression ». Aucun essai qui ne charge qu'un pont à la
        fois ne le voit.

        La garde est donc posée sur une méthode DIFFÉRENTE, celle par laquelle
        toute certification doit passer quel que soit le chemin d'exécution.
        Un pont qui ne relaie pas casse la destruction ; il ne pourra pas en
        plus la faire certifier.

        ⚠ Elle se tait dans quatre cas, et chacun est une affirmation moins
        forte, pas une exception de complaisance :

        * portée « partielle » — l'entrée dit elle-même que l'enregistrement
          survit, et `res_field` nomme ce qui est parti ;
        * méthode qui n'affirme pas la disparition (`anonymize`, `archive`,
          `manual`) ;
        * pas de `res_id` — entrée de lot, il n'y a pas d'enregistrement
          précis à contredire ;
        * modèle absent du registre ORM — le module qui le portait a été
          désinstallé, on ne peut rien vérifier.
        """
        method = vals.get("destruction_method")
        res_model = vals.get("res_model")
        res_id = vals.get("res_id")
        if method not in _REMOVAL_METHODS:
            return
        if vals.get("destruction_scope") == "partial":
            return
        if not res_model or not res_id:
            return
        if res_model not in self.env:
            return
        # `active_test=False` : un enregistrement ARCHIVÉ est précisément le cas
        # qu'on cherche — sans ce contexte, `exists()` le voit et `search()` non,
        # et la garde passerait à côté du défaut qu'elle est là pour attraper.
        survivor = self.env[res_model].with_context(
            active_test=False
        ).sudo().browse(res_id).exists()
        if not survivor:
            return
        still_active = getattr(survivor, "active", None)
        _logger.error(
            "privacy_consent: refus d'inscrire au registre la destruction de "
            "%s,%s — l'enregistrement existe toujours (actif=%s). La "
            "destruction a été contournée, ou l'entrée devrait déclarer une "
            "portée partielle.",
            res_model, res_id, still_active,
        )
        raise UserError(
            self.env._('The record "%(name)s" (%(model)s,%(id)s) still exists: the register cannot attest its destruction.\n\nTwo possible causes.\n• The destruction was bypassed: a module that overrides "_execute_destruction" without calling super() disables the guards of the others.\n• The destruction is PARTIAL and does not say so. In that case the entry must carry a "Part of the record" scope and name the destroyed elements.', name=vals.get('res_name') or res_id, model=res_model, id=res_id)
        )

    def _compute_verification_hash(self, previous_hash=None):
        """Compute chained SHA-256 hash for tamper detection.

        Args:
            previous_hash: hash of the prior register entry; when None,
                uses self.previous_hash (useful for re-verification crons).
        """
        self.ensure_one()
        if previous_hash is None:
            previous_hash = self.previous_hash or ""
        data = {
            "id": self.id,
            "register_number": self.register_number,
            "destruction_date": str(self.destruction_date),
            "destroyed_by_id": self.destroyed_by_id.id,
            "approved_by_id": self.approved_by_id.id,
            "res_model": self.res_model or "",
            "res_id": self.res_id or 0,
            "res_name": self.res_name or "",
            "document_description": self.document_description or "",
            "pi_categories": self.pi_categories or "",
            "subject_count": self.subject_count,
            "destruction_method": self.destruction_method,
            "legal_basis": self.legal_basis or "",
            "certificate_number": self.certificate_number or "",
            "previous_hash": previous_hash,
        }
        # ⚠ Les clés de portée n'entrent dans l'empreinte QUE lorsqu'elles
        # portent autre chose que le défaut. C'est ce qui permet d'ajouter
        # `destruction_scope` / `res_field` à un registre déjà scellé sans
        # invalider une seule entrée : une entrée d'avant le champ est
        # « complète » et sans élément nommé, donc sa charge à hacher reste
        # identique au byte près, et la chaîne tient sans rescellement.
        #
        # La portée n'échappe pas pour autant au sceau : sur une entrée
        # partielle la clé EST présente, donc la basculer vers « complète »
        # après coup — ou l'inverse sur une entrée ancienne — casse l'empreinte
        # et le cron d'intégrité le voit.
        if self.destruction_scope and self.destruction_scope != "full":
            data["destruction_scope"] = self.destruction_scope
        if self.res_field:
            data["res_field"] = self.res_field
        content = json.dumps(data, sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(content.encode("utf-8")).hexdigest()

    @api.model
    def cron_verify_chain_integrity(self):
        """Recompute hashes and flag tampered entries via activity + log.

        Walks the register in ID order, confirms each entry's `previous_hash`
        matches the stored hash of the prior entry, and that the current
        `verification_hash` equals the deterministic recomputation.
        """
        # Travail planifié : contexte sans langue, donc la SOURCE (anglaise depuis 18.0.6.1.0)
        # pour le suivi, les activités et les journaux. On écrit dans la langue de la maison.
        langue = self.env["privacy.destruction.register"]._langue_du_registre()
        if self.env.lang != langue:
            return self.with_context(lang=langue).cron_verify_chain_integrity()
        entries = self.search([], order="company_id, id")
        broken = []
        prior_by_company = {}
        for entry in entries:
            prior_hash = prior_by_company.get(entry.company_id.id, "")
            if entry.previous_hash != prior_hash:
                broken.append((entry, "previous_hash mismatch"))
            expected = entry._compute_verification_hash(previous_hash=prior_hash)
            if entry.verification_hash != expected:
                broken.append((entry, "verification_hash mismatch"))
            prior_by_company[entry.company_id.id] = entry.verification_hash or ""
        for entry, reason in broken:
            _logger.error(
                "Register integrity failure on %s: %s",
                entry.register_number, reason,
            )
        self._privacy_alert_integrity([entry for entry, _reason in broken])
        return len(broken)

    # Where the alert remembers what it has already told (one fingerprint per company).
    _INTEGRITY_ALERT_KEY = "privacy_consent.register_integrity_alerted"
    # How many register numbers the alert spells out.
    _INTEGRITY_ALERT_NAMES = 10

    @api.model
    def _privacy_alert_integrity(self, broken_entries):
        """Tell, per company, the person in charge that the chain is broken.

        🔴 The alert named the FIRST broken entry and remembered itself
        by a message on that entry: a second break further down the chain told nobody, and
        the person read "1 entry" when there were several. It now names every broken entry
        (their number and the first register numbers), and it is sent again whenever the
        SET of broken entries changes. The memory is a fingerprint of that set, kept in a
        system parameter: nothing can be written on a sealed entry.

        It goes to the privacy officer of the entries' company; the
        administration account comes last, and only when a person reads it.
        """
        Param = self.env["ir.config_parameter"].sudo()
        try:
            memory = json.loads(Param.get_param(self._INTEGRITY_ALERT_KEY) or "{}")
        except ValueError:
            memory = {}
        by_company = {}
        for entry in broken_entries:
            by_company[entry.company_id.id] = by_company.get(
                entry.company_id.id, self.browse()) | entry
        told = {}
        Request = self.env["privacy.destruction.request"]
        for company_id, entries in by_company.items():
            entries = entries.sorted("id")
            key = str(company_id or 0)
            digest = hashlib.sha256(
                ",".join(str(i) for i in entries.ids).encode()).hexdigest()
            if memory.get(key) == digest:
                told[key] = digest
                continue
            user = Request._privacy_responsible_user(entries[:1]) or Request._privacy_person(
                self.env.ref("base.user_admin", raise_if_not_found=False))
            if not user:
                # Not remembered: told at the first run after a privacy officer is named.
                _logger.error(
                    "Register integrity failure and nobody to tell: name a privacy officer")
                continue
            if self._notify_integrity_failure(user, entries):
                told[key] = digest
        if told != memory:
            Param.set_param(
                self._INTEGRITY_ALERT_KEY, json.dumps(told, sort_keys=True) if told else False)

    def _notify_integrity_failure(self, user, entries):
        """Tell `user` which entries of the chain are broken. Returns the message sent.

        🔴 The alert was a task (`mail.activity`) on the register entry. The
        register carries no thread, and creating an activity always calls
        `message_subscribe` on its record: the creation raised, the daily job failed and
        the alert reached nobody (measured on a broken chain). The alert is now a
        notification linked to the first broken entry, which a record without a thread
        allows, and its body carries a link: the notification layout offers no button
        for a record without a thread.

        Empty when the notification failed (logged: the job must go on and report its
        count; the alert is then tried again at the next run).
        """
        Message = self.env["mail.message"].sudo()
        first = entries[:1]
        # In the language of the person who reads it, not the one of the register.
        env = self.with_context(lang=user.lang or self.env.lang).env
        numbers = [entry.register_number or str(entry.id) for entry in entries]
        named = ", ".join(numbers[:self._INTEGRITY_ALERT_NAMES])
        if len(numbers) > self._INTEGRITY_ALERT_NAMES:
            named = env._(
                "%(named)s and %(more)s more", named=named,
                more=len(numbers) - self._INTEGRITY_ALERT_NAMES)
        text = env._(
            "%(count)s entry(ies) of the destruction register no longer match their "
            "fingerprint: %(numbers)s. Urgent manual check required.",
            count=len(numbers), numbers=named)
        url = "%s/odoo/privacy.destruction.register/%s" % (first.get_base_url(), first.id)
        body = Markup('<p>%s</p><p><a href="%s">%s</a></p>') % (
            text, url, env._("Open entry %s", numbers[0]))
        try:
            with self.env.cr.savepoint():
                return env["mail.thread"].sudo().message_notify(
                    model="privacy.destruction.register",
                    res_id=first.id,
                    partner_ids=user.partner_id.ids,
                    subject=env._("Destruction register: integrity check failed"),
                    body=body,
                )
        except Exception:
            _logger.exception(
                "Register integrity failure on %s: user %s could not be notified",
                first.register_number, user.id)
            return Message

    def _compute_display_name(self):
        for record in self:
            record.display_name = record.register_number or f"Entrée #{record.id}"

    @api.model
    def _langue_du_registre(self):
        """La langue dans laquelle s'écrit ce qui entre au registre et au journal d'exécution.

        Le registre est une pièce de preuve scellée : son texte ne doit pas dépendre de la
        langue de la personne qui exécute. Avant la source anglaise (18.0.6.1.0), tout y
        sortait en français. Ordre : la langue de la société courante si elle est active (un
        locataire anglophone écrit son registre en anglais), sinon le français quand la base
        l'a, sinon la langue de l'environnement.
        """
        actives = [code for code, _nom in self.env["res.lang"].get_installed()]
        langue_societe = self.env.company.sudo().partner_id.lang
        if langue_societe in actives:
            return langue_societe
        for code in ("fr_CA", "fr_FR"):
            if code in actives:
                return code
        return self.env.lang or "en_US"

    @api.model
    def _env_appelant(self):
        """L'environnement dans la langue de la personne qui agit.

        Les méthodes épinglées sur `_langue_du_registre` écrivent le journal, le certificat et
        le registre dans la langue du registre ; l'épinglage garde la langue de l'appelant
        dans `privacy_caller_lang`. Une erreur montrée à la personne se lève dans SA langue.
        """
        langue = self.env.context.get("privacy_caller_lang")
        if langue and langue != self.env.lang:
            return self.env(context=dict(self.env.context, lang=langue))
        return self.env

    @api.model
    def create_from_destruction_request(self, request, consent_snapshot=None):
        """Create a register entry from an executed destruction request.

        Args:
            request: privacy.destruction.request record (executed state)
            consent_snapshot: ``(id, display_name)`` du consentement TEL QU'IL
                ÉTAIT avant l'exécution. ⚠ Obligatoire depuis que « Suppression »
                supprime vraiment : cette méthode est appelée APRÈS l'exécution,
                donc `request.consent_id` rend un recordset vide dès que le
                consentement a été détruit pour de bon, et l'entrée perdait
                silencieusement le nom de ce qu'elle certifiait. Sans instantané,
                on retombe sur le consentement encore lié — le comportement des
                méthodes qui, elles, le laissent debout.

        Returns:
            Created privacy.destruction.register record
        """
        # 🔴 "Approved by" received the CURRENT user: whoever was
        # executing, so the system account for every request executed by the scheduled
        # job. The approval now writes who approved and when on the request, and the
        # register reads it. The executor stays `executed_by_id`.
        # ⚠ No fallback to the current user: an entry that names the wrong approver is
        # sealed for good. `action_execute` refuses a request without an approver BEFORE
        # it destroys anything; this second refusal only guards a caller that skipped it.
        approved_by = request.approved_by_id
        if not approved_by:
            raise UserError(self._env_appelant()._(
                "Request %(num)s has no recorded approver: nothing can be entered in "
                "the register, which cannot be corrected.",
                num=request.certificate_number or request.id))

        framework = self._resolve_framework_for_request(request)
        vals = {
            "destruction_request_id": request.id,
            "destruction_date": request.executed_at or fields.Datetime.now(),
            "destroyed_by_id": request.executed_by_id.id or request.env.user.id,
            "approved_by_id": approved_by.id,
            "document_description": self._build_description_from_request(request),
            "destruction_method": request.destruction_method_used or "manual",
            "legal_basis": self._build_legal_basis_from_request(request),
            "certificate_number": request.certificate_number,
            "company_id": request.company_id.id or request.env.company.id,
            "framework_id": framework.id if framework else False,
        }

        # Add consent record info if present
        snapshot = consent_snapshot or ({
            "id": request.consent_id.id,
            "name": request.consent_id.display_name,
            "pi_categories": request.purpose_id.name or "",
        } if request.consent_id else None)
        if snapshot:
            vals.update({
                "res_model": "privacy.consent",
                "res_id": snapshot["id"],
                "res_name": snapshot["name"],
                "pi_categories": snapshot["pi_categories"],
            })
            # 🔴 Le nom se relit quand le consentement a SURVÉCU. Son
            # `display_name` est « <nom du sujet> - <finalité> », et l'instantané
            # a été pris AVANT l'exécution, pour le cas où le consentement est
            # supprimé pour de bon. Quand la même demande anonymise la fiche du
            # sujet, l'instantané scellerait donc au registre immuable le nom
            # qu'on vient d'effacer.
            vivant = self.env["privacy.consent"].browse(snapshot["id"]).exists()
            if vivant and vivant.display_name:
                vals["res_name"] = vivant.display_name
            # 🔴 Une anonymisation garde l'enregistrement : la portée est
            # partielle, et `res_field` nomme les champs vidés, relevés par
            # l'exécution elle-même. Si rien n'a été vidé (le consentement
            # refuse l'anonymisation, son sujet étant une clé obligatoire),
            # l'entrée ne DÉSIGNE plus le consentement comme sa cible : elle le
            # nomme dans sa description, sans affirmer l'avoir touché.
            if self._request_kept_its_consent(request):
                # 🔴 A right-to-erasure request destroys the person's
                # documents and KEEPS a consent that is still the proof for something.
                # The entry then attests the documents: naming the consent as its
                # target would seal the destruction of a record that is still there
                # (and the guard of `create` refuses it, which rolled the whole
                # execution back). The description names it as kept.
                # 🔴 Whatever the method. Under "anonymize" the entry kept the
                # NAME of the consent and its description read "Consentement : ...", as
                # if it had been reached.
                for key in ("res_model", "res_id", "res_name", "pi_categories"):
                    vals.pop(key, None)
            elif request.destruction_method_used in _SURVIVING_METHODS:
                champs = (getattr(request, "anonymized_fields", "") or "").strip()
                if champs:
                    vals["destruction_scope"] = "partial"
                    vals["res_field"] = champs
                else:
                    vals.pop("res_model", None)
                    vals.pop("res_id", None)

        # 🔴 La portée partielle que le lot 2
        # promet ne s'écrivait QUE depuis le consentement, dont l'anonymiseur
        # lève toujours : aucune demande n'en écrivait donc jamais une, et cinq
        # pièces jointes anonymisées s'inscrivaient en portée « entière ».
        # ⚠ Les champs des DOCUMENTS ne se posent que si l'entrée ne désigne
        # plus un enregistrement précis : les attribuer au consentement visé
        # dirait qu'on a vidé sur LUI ce qu'on a vidé sur les pièces jointes.
        if (request.destruction_method_used in _SURVIVING_METHODS
                and not vals.get("res_id")):
            champs_doc = (
                getattr(request, "document_anonymized_fields", "") or "").strip()
            if champs_doc:
                vals["destruction_scope"] = "partial"
                vals["res_field"] = champs_doc

        # Add partner subject count
        if request.partner_id:
            vals["subject_count"] = 1

        # Add classification info for document-type requests.
        # ⚠ On lit `destroyed_classification_ids`, JAMAIS `classification_ids` :
        # une destruction réussie archive la classification, donc le many2many des
        # cibles est vide au moment où le registre se construit (il est appelé
        # APRÈS l'exécution). Résultat historique : `pi_categories` restait vide
        # sur toute destruction documentaire réussie, et rempli seulement quand
        # elle avait échoué. Repli sur les cibles pour les demandes antérieures à
        # 18.0.4.10.0, qui n'ont pas le champ de résultat.
        destroyed = request.destroyed_classification_ids if hasattr(
            request, "destroyed_classification_ids"
        ) else request.browse()
        source = destroyed or (
            request.with_context(active_test=False).classification_ids
            if hasattr(request, "classification_ids") else request.browse()
        )
        if source:
            categories = set()
            for cls in source:
                categories.add(cls.pi_category)
            vals["pi_categories"] = ", ".join(sorted(c for c in categories if c))
            vals["subject_count"] = len(
                set(source.mapped("subject_partner_id").ids)
            ) or 1

        # Add retention calendar if present
        if hasattr(request, "retention_calendar_id") and request.retention_calendar_id:
            vals["retention_calendar_id"] = request.retention_calendar_id.id

        # `sudo()` : seul le code du serveur écrit au registre (voir `create`). L'exécutant
        # reste la personne : `sudo()` garde l'usager.
        return self.sudo().create(vals)

    @api.model
    def _request_kept_its_consent(self, request):
        """True when the execution left the request's consent in place, whatever the method.

        `consent_applied` is only filled by an operation that removed
        something from the consent, and a deleted consent leaves `consent_id` empty: a
        consent still there with nothing applied lost nothing. The sealed entry then says
        so, under "anonymize" as under "delete" (the method condition that
        stood here let an "anonymize" entry name the consent as if it had been reached).
        """
        return bool(request.consent_id.exists() and not request.consent_applied)

    def _build_description_from_request(self, request):
        """Build a description string from a destruction request."""
        parts = []
        if request.partner_id:
            parts.append(f"Sujet : {request.partner_id.name}")
        if self._request_kept_its_consent(request):
            # The consent is named as KEPT, with why.
            parts.append(self.env._(
                "Consent NOT destroyed: %(name)s. %(reason)s",
                name=request.consent_id.display_name,
                reason=(request.consent_refused_reason or "").strip()))
        elif request.consent_id:
            parts.append(f"Consentement : {request.consent_id.display_name}")
        if request.credentials_destroyed:
            parts.append(f"Identifiants détruits : {request.credentials_destroyed}")
        if request.nextcloud_folder_path:
            parts.append(f"Dossier Nextcloud : {request.nextcloud_folder_path}")
        if request.notes:
            parts.append(f"Notes : {request.notes}")
        return "; ".join(parts) if parts else "Destruction de données personnelles"

    def _resolve_framework_for_request(self, request):
        """Resolve the framework backing a destruction request:
        request.framework_id → consent's framework → company default → Loi 25."""
        framework = getattr(request, "framework_id", False)
        if not framework and request.consent_id:
            framework = request.consent_id.framework_id
        if not framework and request.company_id:
            framework = request.company_id.default_privacy_framework_id
        if not framework:
            framework = self.env.ref(
                "privacy_consent.framework_loi25", raise_if_not_found=False
            )
        return framework

    def _build_legal_basis_from_request(self, request):
        """Build legal basis text from a destruction request, sourcing the
        statutory citations from the applicable framework (Loi 25 fallback keeps
        the historical wording, so existing-entry hashes are unaffected)."""
        framework = self._resolve_framework_for_request(request)
        base = (framework and framework.destruction_basis_template) \
            or "Art. 23 LPRPSP (obligation de destruction)"
        parts = [base]
        if hasattr(request, "request_type") and request.request_type == "erasure_right":
            erasure = (framework and framework.erasure_basis_citation) \
                or ("Art. 28 LPRPSP et art. 40 du Code civil du Québec "
                    "(demande de la personne concernée)")
            parts.append(erasure)
        if request.policy_id:
            parts.append(f"Politique : {request.policy_id.display_name}")
        if hasattr(request, "retention_calendar_id") and request.retention_calendar_id:
            basis = request.retention_calendar_id.legal_basis
            if basis:
                parts.append(basis)
        return " | ".join(parts)
