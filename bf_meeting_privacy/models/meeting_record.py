import logging
from datetime import datetime, time, timedelta

import pytz

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

# Les types de source qui signent une captation. Un compte rendu saisi à la
# main n'a jamais été enregistré, et le régime de l'enregistrement ne lui
# est pas opposable.
_RECORDED_SOURCES = ("audio", "talk_recording")
# L'accord qui couvre une rencontre captée est celui de la finalité
# `recording`. Un refus de l'une OU de l'autre de ces finalités, en vigueur le
# jour de la rencontre, s'affiche comme un refus.
_CONSENT_CODE = "recording"
_REFUSAL_CODES = ("recording", "transcription")


class MeetingRecord(models.Model):
    """Rattache le compte rendu au dossier Loi 25 : consentement à l'écran,
    purge réelle de la matière première, inscription au registre."""

    _inherit = "meeting.record"

    # ------------------------------------------------------------------
    # Consentement — l'indicateur, pas la police
    # ------------------------------------------------------------------

    privacy_is_recorded = fields.Boolean(
        string="Rencontre captée",
        compute="_compute_privacy_consent",
        help="Vrai lorsque la rencontre porte une transcription ou provient "
             "d'un enregistrement : c'est là que le régime du consentement "
             "à l'enregistrement s'applique.",
    )
    privacy_external_partner_ids = fields.Many2many(
        "res.partner",
        "bf_meeting_privacy_external_rel",
        "meeting_id",
        "partner_id",
        string="Participants externes",
        compute="_compute_privacy_consent",
        help="Participants qui ne sont pas des utilisateurs internes. Le "
             "consentement à l'enregistrement les concerne ; l'équipe, elle, "
             "relève du lien d'emploi et du mandat.",
    )
    privacy_missing_consent_partner_ids = fields.Many2many(
        "res.partner",
        "bf_meeting_privacy_missing_rel",
        "meeting_id",
        "partner_id",
        string="Sans consentement d'enregistrement",
        compute="_compute_privacy_consent",
    )
    privacy_refused_consent_partner_ids = fields.Many2many(
        "res.partner",
        "bf_meeting_privacy_refused_rel",
        "meeting_id",
        "partner_id",
        string="Refus en vigueur le jour de la rencontre",
        compute="_compute_privacy_consent",
    )
    privacy_consent_state = fields.Selection(
        [
            ("na", "Sans objet"),
            ("ok", "Couvert"),
            ("missing", "Consentement manquant"),
            ("refused", "Refus en vigueur"),
        ],
        string="Consentement à l'enregistrement",
        compute="_compute_privacy_consent",
        help="Indicateur de lecture, calculé à l'affichage sur le dossier de "
             "consentement tel qu'il était LE JOUR de la rencontre : un accord "
             "échu ou retiré depuis couvre toujours la rencontre, un accord "
             "donné après ne la couvre pas, et un refus en vigueur ce jour-là "
             "s'affiche comme un refus.",
    )
    privacy_raw_material_purged = fields.Boolean(
        string="Matière première purgée",
        compute="_compute_privacy_raw_material_purged",
        help="Vrai lorsque la transcription brute a été effacée du compte "
             "rendu alors que la rencontre provenait d'une captation.",
    )

    def _privacy_meeting_day(self):
        """Le début de la rencontre et la fin de son jour civil, en UTC.

        Le jour est celui de la société (sinon de l'organisateur de la
        rencontre d'agenda, sinon UTC) : un refus de vive voix consigné en fin
        d'après-midi appartient au jour de la rencontre, pas au lendemain du
        serveur.
        """
        self.ensure_one()
        debut = self.date or self.create_date or fields.Datetime.now()
        nom = (self.sudo().company_id.partner_id.tz
               or self.sudo().calendar_event_id.user_id.tz or "UTC")
        try:
            fuseau = pytz.timezone(nom)
        except pytz.UnknownTimeZoneError:
            fuseau = pytz.utc
        jour = pytz.utc.localize(debut).astimezone(fuseau).date()
        fin = fuseau.localize(datetime.combine(jour, time.max)).astimezone(pytz.utc)
        return debut, fin.replace(tzinfo=None)

    def _privacy_word_counts(self, consent, oui):
        """Ce mot compte-t-il pour CETTE rencontre, selon la société qui l'a
        reçu ? La règle de société tient dans cette seule méthode.

        Un ACCORD ne couvre que la société à qui il a été donné (ou aucune) :
        celui qu'une autre société de la base a reçu ne dit rien de nos
        rencontres. Un REFUS ou un retrait compte d'où qu'il vienne : la
        personne a dit non à l'enregistrement, et c'est aussi la règle du
        blocage dans `bf_calendar_privacy`.
        """
        self.ensure_one()
        if not oui:
            return True
        societe = self.sudo().company_id
        return not societe or not consent.company_id or consent.company_id == societe

    def _privacy_recording_state_on_the_day(self, partners):
        """Ce que le dossier de chaque personne disait LE JOUR de la rencontre.

        Rend ``{partner_id: "ok" | "refused" | "missing"}``. Pour chaque
        finalité, le dernier mot dit jusqu'à la fin du jour de la rencontre
        décide : un accord (encore en vigueur au DÉBUT de la rencontre), un
        refus ou un retrait. Ce qui s'est dit après ce jour ne change rien à
        ce jour-là : un accord échu ou retiré depuis couvre toujours la
        rencontre, et un accord donné après coup ne la couvre pas.

        Un refus de l'enregistrement ou de la transcription l'emporte ; sinon
        il faut un accord à l'enregistrement.

        ⚠️ Le socle ne sait dire que le dernier mot d'AUJOURD'HUI
        (`_privacy_latest_decisions`) : l'historique est donc relu ici. La
        date d'un refus ou d'un retrait est celle du socle
        (`_privacy_decision_date`), et les entrées LUES sont celles que lit le
        socle : une entrée archivée compte comme les
        autres (archiver n'efface pas un refus), une entrée annulée pour
        erreur n'est la parole de personne, et une demande échue sans réponse
        (« expired » sans `granted_at`) n'a jamais été un accord.
        """
        self.ensure_one()
        etats = dict.fromkeys(partners.ids, "missing")
        if not partners:
            return etats
        debut, fin_du_jour = self._privacy_meeting_day()
        domaine = [
            ("subject_partner_id", "in", partners.ids),
            ("purpose_id.code", "in", _REFUSAL_CODES),
            "|", ("status", "in", ("granted", "refused", "withdrawn")),
            "&", ("status", "=", "expired"), ("granted_at", "!=", False),
        ]
        # Les archivés sont NOMMÉS dans le domaine (un critère sur `active` lève le filtre
        # implicite) : aucun contexte n'est ajouté, donc rien ne se propage aux autres
        # lectures.
        domaine.append(("active", "in", (True, False)))
        Consent = self.env["privacy.consent"]
        if "voided_at" in Consent._fields:
            domaine.append(("voided_at", "=", False))
        # `sudo()` : les ACL de `privacy.consent` sont réservées aux groupes vie
        # privée. Sans lui, un usager « Rencontres » hors de ces groupes ne
        # peut plus OUVRIR un compte rendu : `web_read` charge tous les champs
        # de l'arch. Vérifié, pas déduit.
        consents = Consent.sudo().search(domaine)
        # Par personne et par finalité : le dernier mot dit ce jour-là au plus tard.
        dernier = {}
        for consent in consents:
            mots = []
            if consent.status == "refused":
                mots.append((consent._privacy_decision_date(), False))
            else:
                mots.append((consent.granted_at or consent.create_date, True))
                if consent.status == "withdrawn":
                    mots.append((consent._privacy_decision_date(), False))
            cle = (consent.subject_partner_id.id, consent.purpose_id.code)
            for quand, oui in mots:
                if not quand or quand > fin_du_jour:
                    continue
                if not self._privacy_word_counts(consent, oui):
                    continue
                en_vigueur = oui and (not consent.expires_at or consent.expires_at > debut)
                rang = (quand, consent.id, not oui)
                if cle not in dernier or rang > dernier[cle][0]:
                    dernier[cle] = (rang, oui, en_vigueur)
        for partner in partners:
            mots = {code: dernier.get((partner.id, code)) for code in _REFUSAL_CODES}
            if any(mot and not mot[1] for mot in mots.values()):
                etats[partner.id] = "refused"
            elif mots[_CONSENT_CODE] and mots[_CONSENT_CODE][2]:
                etats[partner.id] = "ok"
        return etats

    @api.depends("verbatim", "verbatim_html", "source_type", "date",
                 "attendance_ids.partner_id", "participant_ids")
    def _compute_privacy_consent(self):
        """Nomme les participants externes sans consentement d'enregistrement,
        et ceux dont un refus était en vigueur, LE JOUR de la rencontre.

        ⚠️ Champ NON stocké, donc invisible aux domaines de recherche : on ne
        peut pas filtrer une liste dessus. Délibéré : le dossier d'une
        personne se corrige (un consentement saisi en retard, une date
        rectifiée), et l'indicateur doit suivre.

        Avant la 18.0.1.3.0, la lecture se faisait sur l'accord d'AUJOURD'HUI
        (`has_recording_consent`) : un accord échu ou retiré depuis faisait
        afficher « manquant » sur toutes les rencontres passées de la personne,
        et un refus ne se distinguait pas d'une absence.
        """
        for record in self:
            recorded = bool(record.verbatim or record.verbatim_html) or (
                record.source_type in _RECORDED_SOURCES
            )
            record.privacy_is_recorded = recorded

            partners = record.attendance_ids.mapped("partner_id") | record.participant_ids
            external = partners.filtered(lambda p: not p._bf_privacy_is_internal())
            record.privacy_external_partner_ids = external

            etats = record._privacy_recording_state_on_the_day(external)
            refused = external.filtered(lambda p: etats[p.id] == "refused")
            missing = external.filtered(lambda p: etats[p.id] == "missing")
            record.privacy_refused_consent_partner_ids = refused
            record.privacy_missing_consent_partner_ids = missing

            if not recorded or not external:
                record.privacy_consent_state = "na"
            elif refused:
                record.privacy_consent_state = "refused"
            elif missing:
                record.privacy_consent_state = "missing"
            else:
                record.privacy_consent_state = "ok"

    @api.depends("verbatim", "verbatim_html", "speaking_segments_json", "source_type")
    def _compute_privacy_raw_material_purged(self):
        for record in self:
            record.privacy_raw_material_purged = (
                record.source_type in _RECORDED_SOURCES
                and not record.verbatim
                and not record.verbatim_html
                and not record.speaking_segments_json
            )

    # ------------------------------------------------------------------
    # Purge de la matière première
    # ------------------------------------------------------------------

    def action_privacy_purge_raw_material(self):
        """Bouton : purger la transcription brute de ces comptes rendus."""
        if not self.env.su and not self.env.user.has_group(
            "privacy_consent.group_privacy_officer"
        ):
            raise UserError(
                _("Seul le responsable de la vie privée peut purger une "
                  "transcription brute.")
            )
        purged = self.env["meeting.record"]
        for record in self:
            if record._privacy_purge_raw_material(
                reason=_("purge manuelle par le responsable de la vie privée")
            ):
                purged |= record
        if not purged:
            raise UserError(
                _("Aucune transcription brute à purger : ces comptes rendus "
                  "n'en portent plus.")
            )
        return True

    @api.model
    def _cron_privacy_purge_raw_material(self, limit=200):
        """Applique la règle RENC-002 aux comptes rendus échus.

        🔴 **Livré DÉSACTIVÉ.** Sur une base déjà remplie, la quasi-totalité
        des comptes rendus portent une transcription brute, dont certaines
        vieilles de plus d'un an : allumer ce cron effacerait des verbatims de
        façon irréversible dès que le premier atteint sa durée. C'est une décision du
        responsable de la vie privée, pas un effet de bord d'installation.

        ⚠️ La durée n'est pas écrite ici : elle est LUE sur la règle RENC-002.
        Changer la règle change le comportement, ce qui est le but d'un
        calendrier de conservation. Une durée en dur dans le code aurait fait
        mentir la règle affichée à l'écran.

        ⚠️ Ne vise que les comptes rendus TRANSMIS. La fin de la transcription
        brute est accomplie quand le compte rendu est rédigé et envoyé ;
        effacer la matière première d'un brouillon retirerait à quelqu'un le
        moyen de le finir.
        """
        calendar = self.env.ref(
            "bf_meeting_privacy.retention_meeting_raw_material",
            raise_if_not_found=False,
        )
        if not calendar:
            _logger.warning(
                "bf_meeting_privacy: règle RENC-002 introuvable, purge annulée"
            )
            return False
        days = calendar.total_retention_days
        if days <= 0:
            _logger.warning(
                "bf_meeting_privacy: RENC-002 est à %s jour(s) — purge annulée "
                "plutôt que d'effacer les transcriptions du jour même", days,
            )
            return False

        cutoff = fields.Datetime.now() - timedelta(days=days)
        due = self.search([
            ("date", "<=", fields.Datetime.to_string(cutoff)),
            ("source_type", "in", list(_RECORDED_SOURCES)),
            ("report_state", "=", "sent"),
            "|", "|", ("verbatim", "!=", False), ("verbatim_html", "!=", False),
            ("speaking_segments_json", "!=", False),
        ], limit=limit, order="date asc")

        purged = 0
        for record in due:
            if record._privacy_purge_raw_material(
                reason=_("règle de conservation RENC-002 (%s jours)", days)
            ):
                purged += 1
        if purged:
            _logger.info(
                "bf_meeting_privacy: %s transcription(s) brute(s) purgée(s) "
                "au titre de RENC-002", purged,
            )
        return purged

    def _privacy_purge_raw_material(self, reason=None):
        """Efface la transcription brute et consigne ce qui a disparu.

        Rend True quand quelque chose a été effacé, False quand il n'y avait
        rien à effacer. ⚠️ Rendre True dans le second cas ferait écrire au
        registre immuable une entrée pour une destruction qui n'a pas eu lieu.

        ⚠️ L'état est figé AVANT l'écriture. Après coup, plus rien ne
        distingue un compte rendu qu'on vient de purger d'un compte rendu qui
        n'a jamais porté de transcription. C'est le travers corrigé dans le
        certificat de destruction en 18.0.4.10.0, et repris tel quel de
        `bf_securetransfer_privacy`.

        ⚠️ Ce qui n'est PAS détruit : le fichier audio au bout de
        `source_nc_path`. Il vit sur Nextcloud, Odoo n'a pas la main dessus.
        Le chemin est donc CONSERVÉ — l'effacer retirerait le seul moyen
        d'aller supprimer le fichier — et l'entrée de registre le nomme comme
        matière encore détenue hors d'Odoo.
        """
        self.ensure_one()
        had_verbatim = bool(self.verbatim)
        had_html = bool(self.verbatim_html)
        # Les tours de parole (noms des locuteurs, début et fin de chaque
        # tour) viennent de l'enregistrement : matière première au même
        # titre que la transcription. Leur signature et
        # les statistiques qui en dérivent se vident avec eux.
        had_turns = bool(self.speaking_segments_json)
        if not (had_verbatim or had_html or had_turns):
            return False

        # On fige des longueurs, pas le contenu : le registre décrit ce qui a
        # disparu sans en garder une copie, ce qui reconstituerait le verbatim
        # dans un modèle qu'on ne peut plus ni modifier ni supprimer.
        chars = (len(self.verbatim or "") or len(self.verbatim_html or "")
                 or len(self.speaking_segments_json or ""))
        subject_count = len(self.attendance_ids.mapped("partner_id")
                            | self.participant_ids)
        nc_path = self.source_nc_path or ""
        source_file = self.source_filename or ""

        self.write({"verbatim": False, "verbatim_html": False,
                    "speaking_segments_json": False, "speaking_turns_sig": False})

        try:
            self._privacy_register_purge(
                chars=chars,
                had_verbatim=had_verbatim,
                had_html=had_html,
                had_turns=had_turns,
                subject_count=subject_count,
                nc_path=nc_path,
                source_file=source_file,
                reason=reason,
            )
        except Exception:  # noqa: BLE001 — consigner ne doit jamais annuler la purge
            _logger.exception(
                "bf_meeting_privacy: inscription au registre en échec pour "
                "le compte rendu %s (la purge, elle, a eu lieu)", self.name,
            )
        return True

    def _privacy_register_purge(self, chars=0, had_verbatim=False, had_html=False,
                                had_turns=False, subject_count=0, nc_path="", source_file="",
                                reason=None):
        """Écrit au registre immuable ce que la purge vient d'effacer."""
        self.ensure_one()
        Register = self.env["privacy.destruction.register"].sudo()
        user = self.env.user

        effaced = []
        if had_verbatim:
            effaced.append(_("transcription brute"))
        if had_html:
            effaced.append(_("transcription mise en forme"))
        if had_turns:
            effaced.append(_("tours de parole (locuteurs, début et fin)"))

        description = _(
            "Compte rendu « %(meeting)s » (%(date)s) — %(what)s effacée(s) "
            "du compte rendu, soit environ %(chars)s caractères.\n"
            "Le compte rendu lui-même — résumé, sujets, décisions, présences — "
            "est CONSERVÉ : il documente le mandat et relève de la règle "
            "RENC-001.",
            meeting=self.name or "",
            date=self.date and fields.Date.to_string(self.date.date()) or _("sans date"),
            what=" et ".join(effaced),
            chars=chars,
        )
        if reason:
            description += _("\nMotif : %s", reason)
        if nc_path or source_file:
            description += _(
                "\n⚠️ Matière encore détenue HORS d'Odoo, non visée par cette "
                "entrée : fichier « %(file)s » au chemin Nextcloud "
                "« %(path)s ». Sa destruction se fait sur le stockage, pas "
                "ici, et n'est pas certifiée par la présente.",
                file=source_file or _("(inconnu)"),
                path=nc_path or _("(non renseigné)"),
            )

        vals = {
            "destruction_date": fields.Datetime.now(),
            "destroyed_by_id": user.id,
            "approved_by_id": user.id,
            "res_model": self._name,
            "res_id": self.id,
            "res_name": self.name,
            "document_description": description,
            "pi_categories": _(
                "Propos tenus en rencontre, attribués à des personnes nommées "
                "(identification). Contenu non classifié : une transcription "
                "porte ce que les personnes ont choisi de dire."
            ),
            "subject_count": subject_count,
            # `delete` et non `secure_wipe` : on écrase un champ dans PostgreSQL.
            # Les blocs de la table, ses copies de sauvegarde et le journal
            # d'écriture gardent la valeur d'avant. Déclarer un effacement
            # sécurisé serait un surclaim.
            "destruction_method": "delete",
            # 🔴 Portée PARTIELLE — c'est TOUT l'objet de la règle RENC-002 :
            # la matière première s'en va, le compte rendu reste debout. Le
            # socle n'avait aucune place pour dire cela avant la 18.0.5.0.0, et
            # sa garde aurait pris cette entrée pour un faux positif : le
            # verbatim aurait été détruit et l'entrée perdue en silence, cet
            # appel étant enveloppé d'un try/except qui ne relève pas.
            "destruction_scope": "partial",
            "res_field": ", ".join(
                f for f in ("verbatim" if had_verbatim else "",
                            "verbatim_html" if had_html else "",
                            "speaking_segments_json, speaking_turns_sig, "
                            "speaking_stats_json" if had_turns else "") if f
            ),
            "legal_basis": _(
                "Art. 23 LPRPSP : le renseignement personnel est détruit "
                "lorsque la fin pour laquelle il a été recueilli est accomplie. "
                "La fin de la transcription brute est accomplie lorsque le "
                "compte rendu est rédigé et transmis."
            ),
            "company_id": self.company_id.id or self.env.company.id,
        }
        calendar = self.env.ref(
            "bf_meeting_privacy.retention_meeting_raw_material",
            raise_if_not_found=False,
        )
        if calendar:
            vals["retention_calendar_id"] = calendar.id
        return Register.create(vals)
