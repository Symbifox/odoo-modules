"""Le registre des consentements : le dernier mot de la personne, un essai par défaut.

Chaque essai porte, entre crochets dans sa docstring, le numéro de la sonde du relecteur
(S01 à S44) ou du mutant survivant (Q2 à Q8) qu'il rend durable. Tous affirment le
comportement ATTENDU et rougissent PAR UNE ASSERTION quand la correction est retirée : un
refus attendu est capté, puis affirmé, pour qu'un défaut ne se lise jamais comme une
erreur d'exécution.

Les essais Odoo tournent en compte système, qui lève les gardes : tout ce qui éprouve une
garde passe par `with_user`. Rien n'est envoyé, rien ne sort du banc.
"""
import base64
import importlib.util
import json
import re
from datetime import timedelta
from unittest.mock import patch
from urllib.parse import urlencode

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import HttpCase, TransactionCase, tagged
from odoo.tools import mute_logger
from odoo.tools.misc import file_path

from ..controllers.portal import PrivacyPortal, _jeton_valide
from .test_registre_garde import (
    NAVIGATEUR_ESSAI, PAGE_DESABONNEMENT, PAGE_PREFERENCES, RegistreFixture,
    requete_simulee)

MOT_DE_PASSE = "controle-portail-loi25"


class RelectureFixture(RegistreFixture):

    def _build_controle(self):
        self._build_registre()
        self.env.company.partner_id.privacy_officer_partner_id = self.responsable.partner_id
        self.marketing = self.env["privacy.purpose"].create({
            "code": "PROMO_CONTROLE", "name": "Messages commerciaux (controle)",
            "context_scope": "marketing", "commercial_messages": True,
            "default_validity_days": 730, "plain_language_summary": "Infolettre.",
        })
        self.todo = self.env.ref("mail.mail_activity_data_todo")
        self.Blacklist = self.env["mail.blacklist"].with_context(active_test=False)
        self.Pref = self.env["privacy.contact.preference"]
        self.Evidence = self.env["privacy.consent.evidence"]
        self.public = self.env.ref("base.public_user")

    def _marketing(self, partner=None, **extra):
        vals = {
            "subject_partner_id": (partner or self.partner).id,
            "purpose_id": self.marketing.id, "status": "granted",
            "granted_at": self.maintenant - timedelta(days=30),
        }
        vals.update(extra)
        return self.Consent.create(vals)

    def _noire(self, email=None):
        return self.Blacklist.search([("email", "=", email or self.partner.email_normalized)])

    def _portail(self, login):
        return self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Portail %s" % login, "login": login, "email": login,
            "password": MOT_DE_PASSE,
            "groups_id": [(6, 0, [self.env.ref("base.group_portal").id])]})

    def _taches(self, consent, motif=None):
        taches = self.env["mail.activity"].search([
            ("res_model", "=", "privacy.consent"), ("res_id", "=", consent.id),
            ("activity_type_id", "=", self.todo.id)])
        if motif:
            taches = taches.filtered(lambda a: re.search(motif, a.summary or ""))
        return taches

    def _a_verifier(self, consent):
        return self._taches(consent, "check this consent|vérifier ce consentement")

    def _retraits(self, consent):
        return self.Evidence.search(
            [("consent_id", "=", consent.id), ("consent_action", "=", "withdraw")])

    def _refuse(self, appel, exceptions=(UserError, AccessError)):
        """Joue `appel` dans un point de reprise ; rend l'exception levée, ou None.

        Le refus se capte ici et s'AFFIRME dans l'essai : sans la correction, l'essai
        rougit par son assertion, pas par une erreur."""
        try:
            with self.env.cr.savepoint():
                appel()
                self.env.flush_all()
        except exceptions as exc:
            return exc
        return None


@tagged("post_install", "-at_install", "privacy_consent")
class TestRelectureRegistre(TransactionCase, RelectureFixture):
    """Les gardes du registre, les preuves, la forme, le mineur, les EFVP, la migration."""

    def setUp(self):
        super().setUp()
        self._build_controle()

    # ------------------------------------------------------------------ preuves

    def test_une_preuve_se_consigne_hors_compte_systeme(self):
        """[S20a, BLOQUANT] Une usagère, un gestionnaire et la responsable consignent une
        preuve, directement et par l'onglet « Preuves » de la fiche."""
        resultats = {}
        for usager in (self.usager, self.gestionnaire, self.responsable):
            consent = self._accorde()

            def directe(usager=usager, consent=consent):
                self.Evidence.with_user(usager).create({
                    "consent_id": consent.id, "evidence_type": "verbal_note",
                    "note": "Confirmé au téléphone."})

            def par_la_fiche(usager=usager, consent=consent):
                consent.with_user(usager).write({"evidence_ids": [(0, 0, {
                    "evidence_type": "pdf_signed", "note": "Formulaire papier numérisé.",
                    "attachment_file": base64.b64encode(b"%PDF-1.4 formulaire"),
                    "attachment_filename": "F-02.pdf"})]})

            for chemin, appel in (("create", directe), ("fiche", par_la_fiche)):
                refus = self._refuse(appel)
                resultats[(usager.name, chemin)] = "REFUSÉ : %s" % refus if refus else "ok"
            preuves = self.Evidence.search([("consent_id", "=", consent.id)])
            self.assertEqual(len(preuves), 2, "%s : %s" % (usager.name, resultats))
            for preuve in preuves:
                self.assertEqual(len(preuve.evidence_hash or ""), 64, "l'empreinte est posée")
                self.assertEqual(preuve.collected_by_user_id, usager)
        self.assertEqual(set(resultats.values()), {"ok"}, resultats)

    def test_une_preuve_versee_a_la_main_dit_qui_l_a_versee(self):
        """[S20c] Une usagère ne fait pas naître une preuve « par le lien public », au nom
        d'un autre compte, avec une empreinte et une signature de son choix."""
        consent = self._accorde()
        preuve = self.Evidence.with_user(self.usager).create({
            "consent_id": consent.id, "evidence_type": "consent_granted",
            "consent_action": "grant", "access_type": "portal_public",
            "collected_by_user_id": self.responsable.id, "note": "Accordé par la personne",
            "evidence_hash": "0" * 64, "digital_signature": "signature-forgee"}).sudo()
        self.assertEqual(preuve.collected_by_user_id, self.usager)
        self.assertEqual(preuve.access_type, "manual")
        self.assertNotEqual(preuve.evidence_hash, "0" * 64)
        self.assertFalse(preuve.digital_signature)
        systeme = self.Evidence.sudo().create({
            "consent_id": consent.id, "evidence_type": "consent_granted",
            "access_type": "portal_public", "collected_by_user_id": self.responsable.id})
        self.assertEqual((systeme.access_type, systeme.collected_by_user_id),
                         ("portal_public", self.responsable),
                         "le système (les routes du portail, les ponts) garde ses valeurs")

    def test_la_session_ne_se_garde_jamais_en_clair(self):
        """[S05] Un pont envoie l'identifiant de session tel quel : seule son empreinte
        est gardée, par la même formule que la route du portail et la migration."""
        consent = self._accorde()
        brut = "sid-brut-0123456789abcdef"
        attendu = self.Evidence._session_fingerprint(brut)
        for Preuve in (self.Evidence.sudo(), self.Evidence.with_user(self.usager)):
            preuve = Preuve.create({
                "consent_id": consent.id, "evidence_type": "portal_log",
                "consent_action": "grant", "session_id": brut}).sudo()
            self.assertEqual(preuve.session_id, attendu)
            self.assertNotIn(brut, preuve.session_id)
        deja = self.Evidence.sudo().create({
            "consent_id": consent.id, "evidence_type": "portal_log", "session_id": attendu})
        self.assertEqual(deja.session_id, attendu, "une empreinte n'est pas hachée deux fois")
        vide = self.Evidence.sudo().create({
            "consent_id": consent.id, "evidence_type": "portal_log", "session_id": False})
        self.assertFalse(vide.session_id)

    def test_le_fichier_d_une_preuve_ne_se_reecrit_pas_par_sa_piece_jointe(self):
        """[S19] Le fichier d'une preuve vit dans `ir.attachment` : ni réécrit, ni
        supprimé, ni doublé hors compte système."""
        preuve = self._preuve_signee(self._accorde())
        Piece = self.env["ir.attachment"]
        piece = Piece.sudo().search([
            ("res_model", "=", "privacy.consent.evidence"),
            ("res_field", "=", "attachment_file"), ("res_id", "=", preuve.id)])
        self.assertEqual(len(piece), 1, "prérequis : le fichier est une pièce jointe")
        faux = base64.b64encode(b"%PDF-1.4 FAUX certificat")
        for usager in (self.usager, self.gestionnaire, self.responsable):
            tentatives = {
                "réécrire le contenu": lambda u=usager: piece.with_user(u).write({"datas": faux}),
                "renommer": lambda u=usager: piece.with_user(u).write({"name": "autre.pdf"}),
                "détacher": lambda u=usager: piece.with_user(u).write(
                    {"res_model": "privacy.consent", "res_id": preuve.consent_id.id}),
                "supprimer": lambda u=usager: piece.with_user(u).unlink(),
                "doubler": lambda u=usager: Piece.with_user(u).create({
                    "name": "certificat.pdf", "datas": faux,
                    "res_model": "privacy.consent.evidence", "res_field": "attachment_file",
                    "res_id": preuve.id}),
            }
            for nom, appel in tentatives.items():
                self.assertIsInstance(self._refuse(appel), UserError,
                                      "%s, par %s" % (nom, usager.name))
        self.env.invalidate_all()
        contenu = base64.b64decode(preuve.with_context(bin_size=False).attachment_file or b"")
        self.assertIn(b"origine", contenu)
        self.assertEqual(Piece.sudo().search_count([
            ("res_model", "=", "privacy.consent.evidence"), ("res_id", "=", preuve.id),
            ("res_field", "=", "attachment_file")]), 1)
        # Une pièce jointe ordinaire reste libre, et le système garde son chemin.
        libre = Piece.with_user(self.usager).create({
            "name": "note.txt", "datas": base64.b64encode(b"note"),
            "res_model": "privacy.consent", "res_id": preuve.consent_id.id})
        libre.with_user(self.usager).write({"name": "note-2.txt"})
        # ... mais elle ne devient pas, après coup, le fichier d'une preuve.
        self.assertIsInstance(self._refuse(lambda: libre.with_user(self.usager).write({
            "res_model": "privacy.consent.evidence", "res_id": preuve.id,
            "res_field": "attachment_file"})), UserError)
        libre.with_user(self.usager).unlink()
        piece.sudo().write({"description": "anonymisation"})

    def _preuve_signee(self, consent):
        return self.Evidence.browse(self.Evidence.with_user(self.usager).create({
            "consent_id": consent.id, "evidence_type": "pdf_signed",
            "attachment_file": base64.b64encode(b"%PDF-1.4 certificat d'origine"),
            "attachment_filename": "certificat.pdf", "note": "Signé."}).id)

    def test_une_preuve_ne_part_pas_par_la_fiche_du_consentement(self):
        """[S44] Aucune commande de l'onglet « Preuves » ne retire ni ne réécrit."""
        consent = self._accorde()
        preuve = self._preuve_signee(consent)
        for commande in ([(2, preuve.id)], [(3, preuve.id)], [(5,)], [(6, 0, [])],
                         [(1, preuve.id, {"note": "Réécrite"})]):
            refus = self._refuse(
                lambda c=commande: consent.with_user(self.gestionnaire).write({"evidence_ids": c}),
                exceptions=Exception)
            self.assertTrue(refus, str(commande))
        self.env.invalidate_all()
        self.assertTrue(preuve.exists())
        self.assertEqual((preuve.note, preuve.consent_id), ("Signé.", consent))

    # ------------------------------------------------------------------ garde du registre

    def test_effacer_les_tuteurs_est_une_reecriture_sous_toutes_ses_formes(self):
        """[S01] `False` vidait « Donné par » d'un consentement accordé : la garde lisait
        « rien d'écrit ». Toute commande se juge sur l'ensemble qu'elle LAISSE."""
        tutrice = self.env["res.partner"].create(
            {"name": "Tutrice controle", "email": "tutrice-controle@example.invalid"})
        autre = self.env["res.partner"].create(
            {"name": "Autre controle", "email": "autre-controle@example.invalid"})
        consent = self._accorde(is_minor=True, given_by_partner_ids=[(6, 0, [tutrice.id])])
        reecritures = [
            False, [(5,)], [(6, 0, [])], [(3, tutrice.id)], [(6, 0, [autre.id])],
            [(4, autre.id)], [autre.id], [(6, 0, [tutrice.id, autre.id])],
            [(0, 0, {"name": "Née de la commande"})],
        ]
        for valeur in reecritures:
            refus = self._refuse(lambda v=valeur: consent.with_user(self.usager).write(
                {"given_by_partner_ids": v}))
            consent.invalidate_recordset()
            self.assertTrue(refus is not None and consent.given_by_partner_ids == tutrice,
                            "écrire %r : levé=%r, tuteurs=%s"
                            % (valeur, refus, consent.given_by_partner_ids.ids))
        for valeur in ([], [(6, 0, [tutrice.id])], [(4, tutrice.id)], [tutrice.id], tutrice):
            self.assertIsNone(
                self._refuse(lambda v=valeur: consent.with_user(self.usager).write(
                    {"given_by_partner_ids": v})),
                "écrire le même ensemble (%r) n'est pas une réécriture" % (valeur,))

    def test_la_minorite_est_un_fait_fige(self):
        """[Q2] « Est une personne mineure » décide de QUI répond : figé une fois décidé."""
        consent = self._accorde(is_minor=True)
        refus = self._refuse(lambda: consent.with_user(self.usager).write({"is_minor": False}))
        consent.invalidate_recordset()
        self.assertTrue(refus is not None and consent.is_minor,
                        "levé=%r, mineur=%s" % (refus, consent.is_minor))

    def test_la_copie_d_un_consentement_est_un_brouillon(self):
        """[S02, Q5] La copie d'un accord implicite rendait un accord EXPRÈS, accordé le
        même jour. Une copie ne porte ni la réponse, ni ses dates, ni sa forme."""
        self.purpose.requires_express_opt_in = False
        source = self.Consent._privacy_grant_implied(
            self.partner, self.purpose, informed_at=self.maintenant - timedelta(days=3))
        source.write({"status": "withdrawn", "withdrawn_at": self.maintenant,
                      "withdrawal_reason": "Mots de la personne"})
        self.assertEqual(source.consent_form, "implied")
        copie = source.with_user(self.usager).copy().sudo()
        self.assertEqual(copie.status, "draft")
        for champ in ("requested_at", "granted_at", "refused_at", "withdrawn_at",
                      "expires_at", "withdrawal_reason", "informed_at", "evidence_ids"):
            self.assertFalse(copie[champ], champ)
        self.assertFalse(copie.consent_form, "[Q5] la forme ne se recopie pas")
        self.assertTrue(copie.access_token and copie.access_token != source.access_token)
        # Le renouvellement d'un implicite repart sans forme : la réponse à venir la dira.
        implicite = self.Consent._privacy_grant_implied(
            self.env["res.partner"].create({"name": "Autre", "email": "copie-controle@example.invalid"}),
            self.purpose, informed_at=self.maintenant - timedelta(days=3))
        implicite.with_user(self.usager).action_renew()
        self.assertEqual(implicite.renewed_to_id.status, "draft")
        self.assertFalse(implicite.renewed_to_id.consent_form, "[Q5]")

    def test_un_consentement_consigne_a_la_main_le_dit_a_son_fil(self):
        """[S03] Le personnel consigne un papier signé, déjà décidé, avec ses dates : c'est
        permis, et le fil dit qui l'a consigné, à quel état et avec quelles dates."""
        cree = self.Consent.with_user(self.usager).create({
            "subject_partner_id": self.partner.id, "purpose_id": self.purpose.id,
            "status": "withdrawn", "granted_at": "2020-01-01 12:00:00",
            "withdrawn_at": "2020-02-01 12:00:00"}).sudo()
        self.assertEqual(cree.status, "withdrawn", "la possibilité est gardée")
        fil = " ".join(str(m.body) for m in cree.message_ids)
        self.assertIn(self.usager.name, fil)
        self.assertRegex(fil, "Withdrawn|Retiré")
        self.assertIn("2020", fil, "les dates saisies sont au fil")
        self.assertRegex(fil, "by hand|à la main")
        for temoin in (self._consent().with_user(self.usager).copy().sudo(),
                       self.Consent.with_user(self.usager).create({
                           "subject_partner_id": self.partner.id,
                           "purpose_id": self.purpose.id}).sudo(),
                       self._accorde()):
            self.assertNotRegex(" ".join(str(m.body) for m in temoin.message_ids),
                                "by hand|à la main",
                                "ni un brouillon, ni une écriture du système")

    def test_la_fusion_de_contacts_laisse_une_trace_au_fil(self):
        """[S04] La fusion déplace en SQL la personne concernée et les personnes qui ont
        donné le consentement : elle reste permise, et chaque fiche touchée le dit."""
        gestion = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Gestion contacts controle", "login": "contacts-controle@example.invalid",
            "email": "contacts-controle@example.invalid",
            "groups_id": [(6, 0, [self.env.ref("base.group_user").id,
                                  self.env.ref("base.group_partner_manager").id])]})
        a = self.env["res.partner"].create(
            {"name": "Personne A controle", "email": "meme-controle@example.invalid"})
        b = self.env["res.partner"].create(
            {"name": "Personne B controle", "email": "meme-controle@example.invalid"})
        sujet = self._accorde(subject_partner_id=a.id)
        donne = self._accorde(is_minor=True, given_by_partner_ids=[(6, 0, [a.id])])
        etranger = self._accorde()
        self.env.flush_all()
        avant = {c.id: len(c.message_ids) for c in (sujet, donne, etranger)}
        self.env["base.partner.merge.automatic.wizard"].with_user(gestion)._merge(
            [a.id, b.id], dst_partner=b.with_user(gestion))
        self.env.invalidate_all()
        self.assertEqual(sujet.subject_partner_id, b, "la fusion reste permise")
        self.assertEqual(donne.given_by_partner_ids, b)
        for consent, role in ((sujet, "person concerned|personne concernée"),
                              (donne, "gave this consent|donné ce consentement")):
            nouveaux = consent.message_ids[:len(consent.message_ids) - avant[consent.id]]
            fil = " ".join(str(m.body) for m in nouveaux)
            self.assertEqual(len(nouveaux), 1, fil)
            self.assertRegex(fil, role)
            for attendu in ("Personne A controle", str(a.id), "Personne B controle",
                            str(b.id), gestion.name):
                self.assertIn(attendu, fil)
        self.assertEqual(len(etranger.message_ids), avant[etranger.id],
                         "un consentement que la fusion ne touche pas ne reçoit rien")

    def test_archiver_un_refus_se_lit_au_fil_et_ne_le_leve_pas(self):
        """[S13] L'archivage d'un refus par la personne responsable est suivi, et le refus
        reste le dernier mot de la personne."""
        refus = self._refus()
        # Un enregistrement né dans la transaction n'est suivi qu'une fois ses crochets
        # d'avant-commit passés : sans cela, aucun suivi ne se mesure (et la sonde du
        # relecteur ne pouvait pas verdir).
        self.env.flush_all()
        self.env.cr.precommit.run()
        avant = len(refus.message_ids)
        refus.with_user(self.responsable).write({"active": False})
        self.env.flush_all()
        self.env.cr.precommit.run()
        refus.invalidate_recordset()
        self.assertEqual(len(refus.message_ids), avant + 1, "l'archivage est au fil")
        suivi = refus.message_ids[0].sudo().tracking_value_ids
        self.assertEqual(suivi.field_id.name, "active")
        self.assertEqual(self.Consent._privacy_standing_refusals(self.partner, self.purpose),
                         refus, "archiver un refus ne le lève pas")

    def test_une_demande_envoyee_ne_redevient_pas_brouillon(self):
        """[S21] Une demande envoyée, ou qui porte une preuve, remise en brouillon se
        supprimait, preuves comprises."""
        envoyee = self._consent(status="pending", requested_at=self.maintenant - timedelta(days=5))
        vue = self._consent(status="pending")
        self.Evidence.sudo().create({"consent_id": vue.id, "evidence_type": "portal_log",
                                     "consent_action": "view", "note": "Vue par la personne"})
        for demande in (envoyee, vue):
            for usager in (self.gestionnaire, self.responsable):
                for nom, appel in (
                        ("bouton", lambda d=demande, u=usager: d.with_user(u).action_reset_to_draft()),
                        ("écriture", lambda d=demande, u=usager: d.with_user(u).write({"status": "draft"}))):
                    refus = self._refuse(appel)
                    demande.invalidate_recordset()
                    self.assertTrue(isinstance(refus, UserError) and demande.status == "pending",
                                    "%s par %s : levé=%r, statut=%s"
                                    % (nom, usager.name, refus, demande.status))
            self.assertIsInstance(self._refuse(demande.action_reset_to_draft), UserError,
                                  "le bouton refuse aussi au compte système")
        # Un brouillon qui a déjà été envoyé (remis en brouillon avant cette version) ou
        # qui porte une preuve ne se supprime plus à la main.
        ancien = self._consent(requested_at=self.maintenant - timedelta(days=40))
        avec_preuve = self._consent()
        self.Evidence.sudo().create({"consent_id": avec_preuve.id, "evidence_type": "document"})
        for brouillon in (ancien, avec_preuve):
            refus = self._refuse(brouillon.with_user(self.gestionnaire).unlink)
            self.assertTrue(isinstance(refus, UserError) and brouillon.exists(), repr(refus))
        # Ce qui n'est jamais parti se corrige et se supprime encore.
        jamais = self._consent(status="pending")
        self.assertIsInstance(self._refuse(jamais.with_user(self.gestionnaire).unlink), UserError,
                              "en attente, elle se remet d'abord en brouillon")
        jamais.with_user(self.gestionnaire).action_reset_to_draft()
        self.assertEqual(jamais.status, "draft")
        jamais.with_user(self.gestionnaire).unlink()
        self.assertFalse(jamais.exists())

    def test_renouveler_reste_permis_a_une_usagere(self):
        """[S24] Les chemins sanctionnés tiennent sous une usagère ordinaire."""
        accorde = self._accorde()
        accorde.with_user(self.usager).action_renew()
        self.assertEqual(accorde.renewed_to_id.status, "draft")
        echu = self._accorde()
        echu.write({"status": "expired"})
        echu.with_user(self.usager).action_renew()
        self.assertEqual(echu.renewed_to_id.status, "draft")
        refus = self._refus()
        refus.with_user(self.usager).action_new_request_after_refusal()
        self.assertEqual(refus.renewed_to_id.status, "pending")
        self.assertEqual(refus.status, "refused")
        accorde.with_user(self.usager).write({"notes": "relu", "expiry_warning_for": False})

    def test_le_motif_d_un_retrait_et_le_lien_public_ne_se_reecrivent_pas(self):
        """[S33] Le motif d'un retrait (souvent les mots de la personne) se réécrivait, et
        une usagère choisissait le jeton du lien public et son échéance."""
        retire = self._accorde()
        retire.with_user(self.usager).write({
            "status": "withdrawn", "withdrawn_at": self.maintenant,
            "withdrawal_reason": "Je ne veux plus recevoir vos offres"})
        self.assertEqual(retire.withdrawal_reason, "Je ne veux plus recevoir vos offres",
                         "le motif s'écrit AVEC le retrait")
        jeton, echeance = retire.access_token, retire.access_token_expires_at
        loin = self.maintenant + timedelta(days=3650)
        for usager in (self.usager, self.gestionnaire):
            refus = self._refuse(lambda u=usager: retire.with_user(u).write(
                {"withdrawal_reason": "Erreur de saisie"}))
            self.assertIsInstance(refus, UserError, usager.name)
        for usager in (self.usager, self.gestionnaire, self.responsable):
            for vals in ({"access_token": "jeton-choisi-0123456789"},
                         {"access_token_expires_at": loin}, {"access_token": False}):
                refus = self._refuse(lambda u=usager, v=vals: retire.with_user(u).write(v))
                self.assertIsInstance(refus, UserError, "%s : %s" % (usager.name, vals))
        retire.invalidate_recordset()
        self.assertEqual((retire.withdrawal_reason, retire.access_token, retire.access_token_expires_at),
                         ("Je ne veux plus recevoir vos offres", jeton, echeance))
        # La même valeur n'est pas une réécriture ; la responsable corrige, et c'est consigné.
        retire.with_user(self.usager).write({
            "withdrawal_reason": "Je ne veux plus recevoir vos offres", "access_token": jeton})
        avant = len(retire.message_ids)
        retire.with_user(self.responsable).write({"withdrawal_reason": "Corrigé : demande écrite"})
        self.assertGreater(len(retire.message_ids), avant)
        # À la création non plus, une usagère ne choisit pas le lien public.
        cree = self.Consent.with_user(self.usager).create({
            "subject_partner_id": self.partner.id, "purpose_id": self.purpose.id,
            "access_token": "jeton-choisi-a-la-creation", "access_token_expires_at": loin}).sudo()
        self.assertNotEqual(cree.access_token, "jeton-choisi-a-la-creation")
        self.assertLess(cree.access_token_expires_at, self.maintenant + timedelta(days=120))
        # Le système prolonge et renouvelle le lien, y compris appelé par une usagère.
        retire.sudo().write({"access_token_expires_at": self.maintenant - timedelta(days=1)})
        retire.with_user(self.usager)._extend_access_token()
        self.assertGreater(retire.access_token_expires_at, self.maintenant)

    def test_une_finalite_qui_porte_des_consentements_ne_se_supprime_pas(self):
        """[S43] Supprimer la finalité vidait un fait figé de chaque consentement."""
        finalite = self.env["privacy.purpose"].create({
            "code": "SEULE_CONTROLE", "name": "Finalité sans avis (controle)",
            "plain_language_summary": "x"})
        consent = self.Consent.create({
            "subject_partner_id": self.partner.id, "purpose_id": finalite.id,
            "status": "granted", "granted_at": self.maintenant - timedelta(days=3)})
        self.env.flush_all()
        with mute_logger("odoo.sql_db"):
            refus = self._refuse(finalite.with_user(self.gestionnaire).unlink, exceptions=Exception)
        self.env.invalidate_all()
        self.assertTrue(refus is not None and finalite.exists() and consent.purpose_id == finalite,
                        "levé=%r, finalité du consentement=%s" % (refus, consent.purpose_id.ids))
        libre = self.env["privacy.purpose"].create({
            "code": "LIBRE_CONTROLE", "name": "Finalité sans consentement",
            "plain_language_summary": "x"})
        libre.with_user(self.gestionnaire).unlink()
        self.assertFalse(libre.exists(), "une finalité que rien ne cite se supprime encore")

    # ------------------------------------------------------------------ forme (B4)

    def test_un_implicite_exige_une_information_anterieure(self):
        """[S30] Un consentement déduit d'un avis sans date d'information, ou informé
        APRÈS l'accord, ne se consigne pas."""
        self.purpose.requires_express_opt_in = False
        autre = self.env["res.partner"].create(
            {"name": "Autre controle", "email": "implicite-controle@example.invalid"})
        for nom, partner, informe in (
                ("information vide", self.partner, False),
                ("informé après l'accord", autre, self.maintenant + timedelta(days=2))):
            refus = self._refuse(
                lambda p=partner, i=informe: self.Consent._privacy_grant_implied(
                    p, self.purpose, informed_at=i, granted_at=self.maintenant),
                exceptions=(ValidationError, UserError))
            consignes = self.Consent.search([
                ("subject_partner_id", "=", partner.id), ("purpose_id", "=", self.purpose.id)])
            self.assertTrue(isinstance(refus, ValidationError) and not consignes,
                            "%s : levé=%r, consigné=%s" % (nom, refus, consignes.mapped("status")))
        # La contrainte tient aussi hors de la fonction (un pont qui crée la fiche lui-même).
        for vals in ({"informed_at": False},
                     {"informed_at": self.maintenant, "granted_at": self.maintenant - timedelta(days=1)}):
            refus = self._refuse(lambda v=vals: self.Consent.create(dict({
                "subject_partner_id": autre.id, "purpose_id": self.purpose.id,
                "status": "granted", "consent_form": "implied", "collection_method": "notice",
                "granted_at": self.maintenant}, **v)), exceptions=(ValidationError,))
            self.assertIsInstance(refus, ValidationError, str(vals))
        # Informé AVANT : consigné.
        bon = self.Consent._privacy_grant_implied(
            autre, self.purpose, informed_at=self.maintenant - timedelta(hours=1),
            granted_at=self.maintenant)
        self.assertEqual((bon.status, bon.consent_form), ("granted", "implied"))
        # La règle vaut pour tout appel, même quand un accord est déjà en vigueur.
        for informe in (False, self.maintenant + timedelta(days=2)):
            rendu = []
            refus = self._refuse(
                lambda i=informe: rendu.append(self.Consent._privacy_grant_implied(
                    autre, self.purpose, informed_at=i, granted_at=self.maintenant)),
                exceptions=(ValidationError,))
            self.assertTrue(isinstance(refus, ValidationError) and not rendu,
                            "informé=%r : levé=%r, rendu=%r" % (informe, refus, rendu))

    def test_un_refus_sans_date_ne_revient_pas_par_une_note(self):
        """[S31] Sans `refused_at`, le « dernier mot » retombait sur `write_date` : une
        note saisie sur un vieux refus le faisait repasser devant un oui postérieur."""
        refus = self._refus(refused_at=False)
        retrait = self._accorde(purpose_id=self.marketing.id, notice_id=False)
        retrait.write({"status": "withdrawn"})
        self.env.flush_all()
        il_y_a_dix_jours = self.maintenant - timedelta(days=10)
        self.env.cr.execute(
            "UPDATE privacy_consent SET write_date = %s, create_date = %s, granted_at = %s, "
            "refused_at = NULL, withdrawn_at = NULL "
            "WHERE id IN %s", (il_y_a_dix_jours, il_y_a_dix_jours, il_y_a_dix_jours,
                               tuple((refus | retrait).ids)))
        (refus | retrait).invalidate_recordset()
        self._accorde(granted_at=self.maintenant - timedelta(days=5))
        self._marketing(granted_at=self.maintenant - timedelta(days=5))
        finalites = self.purpose | self.marketing
        self.assertFalse(self.Consent._privacy_standing_refusals(self.partner, finalites),
                         "témoin : les oui d'il y a 5 jours renversent les non d'il y a 10 jours")
        (refus | retrait).with_user(self.usager).write({"notes": "relu"})
        self.env.flush_all()
        (refus | retrait).invalidate_recordset()
        self.assertFalse(self.Consent._privacy_standing_refusals(self.partner, finalites),
                         "une note ne refait pas d'un vieux non le dernier mot")

    def test_un_implicite_ne_vaut_pas_pour_une_finalite_devenue_expresse(self):
        """[S32] La finalité passe à « exprès requis » après un accord implicite : il
        n'est plus rendu comme « en vigueur », et rien d'implicite ne se consigne."""
        self.purpose.requires_express_opt_in = False
        implicite = self.Consent._privacy_grant_implied(
            self.partner, self.purpose, informed_at=self.maintenant - timedelta(days=3))
        self.assertEqual(
            self.Consent._privacy_grant_implied(
                self.partner, self.purpose, informed_at=self.maintenant - timedelta(days=1)),
            implicite, "témoin : tant que la finalité l'accepte, il est en vigueur")
        self.purpose.with_user(self.gestionnaire).write({"requires_express_opt_in": True})
        rendu = []
        refus = self._refuse(
            lambda: rendu.append(self.Consent._privacy_grant_implied(
                self.partner, self.purpose, informed_at=self.maintenant - timedelta(days=1))),
            exceptions=(ValidationError,))
        self.assertTrue(isinstance(refus, ValidationError) and not rendu,
                        "levé=%r, rendu=%r" % (refus, rendu))
        # Un accord EXPRÈS en vigueur reste rendu tel quel.
        autre = self.env["res.partner"].create(
            {"name": "Exprès controle", "email": "expres-controle@example.invalid"})
        expres = self._accorde(subject_partner_id=autre.id)
        self.assertEqual(self.Consent._privacy_grant_implied(
            autre, self.purpose, informed_at=self.maintenant - timedelta(days=1)), expres)

    def test_le_silence_ne_passe_pas_par_dessus_un_non_dit_ailleurs(self):
        """[S23] La personne a dit non ailleurs que dans un consentement (liste noire des
        envois, ou préférence datée) : rien d'implicite ne se consigne pour une finalité
        de messages commerciaux."""
        self.marketing.requires_express_opt_in = False
        informe = self.maintenant - timedelta(days=1)

        def personne(nom):
            return self.env["res.partner"].create(
                {"name": nom, "email": "%s-controle@example.invalid" % nom})

        en_liste_noire, a_dit_non, fiche_nue, libre = (
            personne("noire"), personne("non"), personne("nue"), personne("libre"))
        self.env["mail.blacklist"]._add(en_liste_noire.email)
        self.Pref.with_context(skip_blacklist_sync=True).create({
            "partner_id": a_dit_non.id, "allow_marketing_email": False,
            "marketing_choice_at": self.maintenant})
        self.Pref.create({"partner_id": fiche_nue.id})
        for partner in (en_liste_noire, a_dit_non):
            deduit = self.Consent._privacy_grant_implied(partner, self.marketing, informed_at=informe)
            self.assertFalse(deduit, "%s : consigné %s" % (partner.name, deduit.mapped("status")))
            self.assertFalse(self.Consent.search([("subject_partner_id", "=", partner.id)]))
        for partner in (fiche_nue, libre):
            self.assertEqual(self.Consent._privacy_grant_implied(
                partner, self.marketing, informed_at=informe).status, "granted", partner.name)
        # Une finalité qui ne porte pas de messages commerciaux n'est pas concernée.
        self.purpose.requires_express_opt_in = False
        self.assertTrue(self.Consent._privacy_grant_implied(
            en_liste_noire, self.purpose, informed_at=informe))

    # ------------------------------------------------------------------ mineur (B5)

    def test_la_demande_d_un_mineur_sans_tuteur_ne_part_pas_a_l_enfant(self):
        """[S11a] Sans parent ni tuteur au dossier, le lien partait à l'enfant. Personne
        n'est écrit, et le personnel reçoit UNE tâche."""
        enfant = self.env["res.partner"].create({
            "name": "Enfant controle", "email": "enfant-controle@example.invalid",
            "is_minor_child": True})
        demande = self._consent(subject_partner_id=enfant.id, status="pending", is_minor=True)
        self.assertFalse(demande.given_by_partner_ids, "prérequis")
        self.assertFalse(demande._get_email_recipients(),
                         "destinataires : %s" % demande._get_email_recipients().mapped("name"))
        self.assertFalse(demande._get_email_recipient())
        self.assertEqual(demande._privacy_mail_partner_to(), "")
        Courriel = self.env["mail.mail"]
        avant = Courriel.search_count([])
        self.assertEqual(demande._send_consent_link_email(), [])
        self.assertEqual(demande._send_consent_link_email(), [])
        self.assertEqual(Courriel.search_count([]), avant, "rien n'est écrit à personne")
        taches = self._taches(demande, "Minor under 14|moins de 14 ans")
        self.assertEqual(len(taches), 1, "une tâche, et une seule tant qu'elle est ouverte")
        self.assertEqual(taches.user_id, self.responsable)
        self.assertIn("Enfant controle", taches.note)
        # Avec un parent au dossier : lui seul, et aucune tâche.
        parent = self.env["res.partner"].create(
            {"name": "Parent controle", "email": "parent-controle@example.invalid"})
        suivie = self._consent(subject_partner_id=enfant.id, status="pending", is_minor=True,
                               given_by_partner_ids=[(6, 0, [parent.id])])
        self.assertEqual(suivie._get_email_recipients(), parent)
        self.assertEqual(suivie._get_email_recipient(), parent)
        # Un adulte reçoit lui-même.
        self.assertEqual(self._consent(status="pending")._get_email_recipients(), self.partner)

    def test_un_compte_portail_ne_lit_pas_le_jeton_du_lien_public(self):
        """[S12] Le jeton est ce qui permet de répondre SANS se connecter : un compte
        portail (ici un mineur) le lisait par RPC sur son propre consentement."""
        portail = self._portail("lecteur-controle@example.invalid")
        portail.partner_id.is_minor_child = True
        demande = self._consent(subject_partner_id=portail.partner_id.id, status="pending",
                                is_minor=True, notes="NOTE-INTERNE-CONTROLE")
        Consent = self.Consent.with_user(portail)
        self.assertEqual(Consent.search([("id", "=", demande.id)]).status, "pending",
                         "prérequis : le compte lit SON consentement")
        lectures = {
            "lire le jeton": lambda: Consent.search_read([("id", "=", demande.id)], ["access_token"]),
            "lire l'échéance": lambda: Consent.browse(demande.id).read(["access_token_expires_at"]),
            "chercher par le jeton": lambda: Consent.search(
                [("access_token", "=like", demande.access_token[:4] + "%")]),
            "chercher dans les notes": lambda: Consent.search([("notes", "ilike", "NOTE-INTERNE")]),
            "construire le lien": lambda: Consent.browse(demande.id).get_portal_url(),
        }
        for nom, appel in lectures.items():
            self.assertIsInstance(self._refuse(appel), AccessError, nom)
        self.assertEqual(demande.with_user(self.usager).access_token, demande.access_token,
                         "le personnel lit encore le jeton")

    # ------------------------------------------------------------------ EFVP (B6)

    def _efvp_pret(self, **extra):
        vals = {"name": "Sauvegardes hors Québec (controle)", "trigger": "cross_border",
                "destination": "Ontario", "adequate_protection": "yes",
                "conclusion": "Protection adéquate.", "officer_consulted_on": fields.Date.today()}
        vals.update(extra)
        return self.env["privacy.impact.assessment"].with_user(self.gestionnaire).create(vals).sudo()

    def test_achever_une_evaluation_demande_le_droit_de_l_ecrire(self):
        """[S14] Une usagère qui n'a que la lecture achevait une évaluation."""
        efvp = self._efvp_pret()
        refus = self._refuse(efvp.with_user(self.usager).action_complete)
        efvp.invalidate_recordset()
        self.assertTrue(isinstance(refus, AccessError) and efvp.state == "draft"
                        and not efvp.completed_by,
                        "levé=%r, état=%s, achevée par %s" % (refus, efvp.state, efvp.completed_by.name))
        efvp.with_user(self.gestionnaire).action_complete()
        self.assertEqual((efvp.state, efvp.completed_by), ("done", self.gestionnaire))

    def test_une_evaluation_ne_nait_pas_achevee_par_le_contexte(self):
        """[S15] `default_state` dans le contexte ne passe pas par `vals` : l'évaluation
        naissait achevée, et la finalité n'était plus dite sans évaluation."""
        finalite = self.env["privacy.purpose"].create({
            "code": "EFVP_CONTROLE", "name": "Finalité hors territoire (controle)",
            "cross_border": True, "plain_language_summary": "x"})
        Efvp = self.env["privacy.impact.assessment"].with_user(self.gestionnaire)
        vals = {"name": "Née achevée (controle)", "trigger": "cross_border",
                "adequate_protection": "yes", "purpose_ids": [(6, 0, [finalite.id])]}
        for contexte in ({"default_state": "done"}, {"default_state": "superseded"},
                         {"default_was_completed": True},
                         {"default_completed_on": "2026-01-01"},
                         {"default_completed_by": self.gestionnaire.id}):
            refus = self._refuse(lambda c=contexte: Efvp.with_context(**c).create(dict(vals)))
            self.assertIsInstance(refus, UserError, str(contexte))
        self.assertFalse(self.env["privacy.impact.assessment"].search(
            [("name", "=", "Née achevée (controle)")]))
        finalite.invalidate_recordset()
        self.assertTrue(finalite.impact_assessment_missing)
        self.assertEqual(Efvp.create(dict(vals)).state, "draft", "elle naît en cours")

    def test_une_finalite_ne_se_rattache_pas_a_une_evaluation_par_son_cote(self):
        """[S16] Par le champ de la FINALITÉ, un gestionnaire rattachait une finalité à
        une évaluation achevée, dont les finalités sont figées."""
        efvp = self._efvp_pret()
        efvp.with_user(self.gestionnaire).action_complete()
        finalite = self.env["privacy.purpose"].create({
            "code": "EFVP_CONTROLE_2", "name": "Autre finalité hors territoire",
            "cross_border": True, "plain_language_summary": "x"})
        self.assertTrue(finalite.impact_assessment_missing, "prérequis")
        for usager in (self.gestionnaire, self.responsable):
            refus = self._refuse(lambda u=usager: finalite.with_user(u).write(
                {"impact_assessment_ids": [(4, efvp.id)]}))
            self.env.invalidate_all()
            self.assertTrue(isinstance(refus, UserError) and finalite.impact_assessment_missing
                            and not efvp.purpose_ids,
                            "%s : levé=%r, finalités couvertes=%s"
                            % (usager.name, refus, efvp.purpose_ids.mapped("code")))
        refus = self._refuse(lambda: self.env["privacy.purpose"].with_user(self.gestionnaire).create({
            "code": "EFVP_CONTROLE_3", "name": "Née rattachée", "cross_border": True,
            "plain_language_summary": "x", "impact_assessment_ids": [(4, efvp.id)]}))
        self.assertIsInstance(refus, UserError, "ni à la création")
        # Le reste de la finalité s'écrit, et le rattachement se fait par l'évaluation.
        finalite.with_user(self.gestionnaire).write({"cross_border_details": "Ontario", "impact_assessment_ids": []})
        brouillon = self._efvp_pret(name="En cours (controle)")
        brouillon.with_user(self.gestionnaire).write({"purpose_ids": [(4, finalite.id)]})
        self.assertEqual(finalite.impact_assessment_ids, brouillon)

    def test_les_evaluations_d_une_autre_societe_ne_se_lisent_pas(self):
        """[S17] Aucune règle de société sur `privacy.impact.assessment`."""
        societes = self.env["res.company"].search([], order="id", limit=2)
        if len(societes) < 2:
            self.skipTest("une seule société sur cette base")
        c1, c2 = societes
        usager = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Gestionnaire société 1 controle", "login": "societe1-controle@example.invalid",
            "email": "societe1-controle@example.invalid", "company_id": c1.id,
            "company_ids": [(6, 0, [c1.id])],
            "groups_id": [(6, 0, [self.env.ref("base.group_user").id,
                                  self.env.ref("privacy_consent.group_privacy_manager").id])]})
        Efvp = self.env["privacy.impact.assessment"]
        ailleurs = Efvp.create({"name": "Évaluation de l'autre société", "company_id": c2.id,
                                "risks": "Risque confidentiel"})
        ici = Efvp.create({"name": "Évaluation de sa société", "company_id": c1.id})
        vues = Efvp.with_user(usager).search([("id", "in", (ailleurs | ici).ids)])
        self.assertEqual(vues, ici, "lues : %s" % vues.mapped("name"))
        self.assertIsInstance(
            self._refuse(lambda: ailleurs.with_user(usager).write({"risks": "réécrit"})),
            AccessError)

    def test_la_delegation_ecrite_ne_s_efface_pas_par_une_usagere(self):
        """[S18] La date et l'écrit de la délégation (art. 3.1) se gardent comme la
        désignation : au gestionnaire de la vie privée."""
        usager = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Usagère contacts controle", "login": "delegation-controle@example.invalid",
            "email": "delegation-controle@example.invalid",
            "groups_id": [(6, 0, [self.env.ref("base.group_user").id,
                                  self.env.ref("base.group_partner_manager").id,
                                  self.env.ref("privacy_consent.group_privacy_user").id])]})
        org = self.env.company.partner_id
        org.write({"privacy_officer_delegation_date": "2026-01-15",
                   "privacy_officer_delegation_file": base64.b64encode(b"delegation signee"),
                   "privacy_officer_delegation_filename": "delegation.pdf"})
        for vals in ({"privacy_officer_delegation_date": False},
                     {"privacy_officer_delegation_date": "2020-01-01"},
                     {"privacy_officer_delegation_file": False},
                     {"privacy_officer_delegation_filename": "autre.pdf"}):
            refus = self._refuse(lambda v=vals: org.with_user(usager).write(v))
            org.invalidate_recordset()
            self.assertTrue(isinstance(refus, AccessError)
                            and org.privacy_officer_delegation_date
                            and org.privacy_officer_delegation_file
                            and org.privacy_officer_delegation_filename == "delegation.pdf",
                            "%s : levé=%r" % (vals, refus))
        org.with_user(usager).write({"comment": "Une note ordinaire"})
        gestion = self.gestionnaire
        gestion.groups_id = [(4, self.env.ref("base.group_partner_manager").id)]
        org.with_user(gestion).write({"privacy_officer_delegation_date": "2026-02-01"})
        self.assertEqual(fields.Date.to_string(org.privacy_officer_delegation_date), "2026-02-01")

    def test_une_evaluation_achevee_ne_se_reecrit_pas(self):
        """[Q7] « Protection constatée » décide si la communication peut avoir lieu :
        figée, comme le reste, une fois l'évaluation achevée."""
        efvp = self._efvp_pret()
        efvp.with_user(self.gestionnaire).action_complete()
        for vals in ({"adequate_protection": "no"}, {"destination": "Texas"},
                     {"conclusion": "Autre conclusion"}, {"agreement_date": "2026-01-01"}):
            refus = self._refuse(lambda v=vals: efvp.with_user(self.gestionnaire).write(v))
            efvp.invalidate_recordset()
            self.assertTrue(isinstance(refus, UserError) and efvp.adequate_protection == "yes"
                            and efvp.destination == "Ontario", "%s : levé=%r" % (vals, refus))

    def test_une_evaluation_achevee_une_fois_ne_se_supprime_plus(self):
        """[11] Rouverte, une évaluation redevenait « en cours », donc supprimable : la
        trace qu'elle avait été faite partait avec elle."""
        efvp = self._efvp_pret()
        self.assertFalse(efvp.was_completed)
        efvp.with_user(self.gestionnaire).action_complete()
        self.assertTrue(efvp.was_completed)
        efvp.with_user(self.responsable).action_reopen()
        self.assertEqual(efvp.state, "draft")
        self.assertTrue(efvp.was_completed, "la réouverture ne l'efface pas")
        for usager in (self.gestionnaire, self.responsable):
            for nom, appel in (
                    ("supprimer", lambda u=usager: efvp.with_user(u).unlink()),
                    ("effacer la marque", lambda u=usager: efvp.with_user(u).write({"was_completed": False})),
                    ("se dire achevée", lambda u=usager: efvp.with_user(u).write(
                        {"completed_on": "2026-01-01"}))):
                refus = self._refuse(appel)
                self.assertTrue(isinstance(refus, UserError) and efvp.exists(),
                                "%s par %s : levé=%r" % (nom, usager.name, refus))
        efvp.invalidate_recordset()
        self.assertTrue(efvp.was_completed)
        jamais = self._efvp_pret(name="Jamais achevée (controle)")
        jamais.with_user(self.responsable).unlink()
        self.assertFalse(jamais.exists(), "une évaluation jamais achevée se supprime encore")

    # ------------------------------------------------------------------ migration

    def _migration(self):
        chemin = file_path("privacy_consent/migrations/18.0.6.5.0/post-registre.py")
        spec = importlib.util.spec_from_file_location("post_registre_controle", chemin)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_la_migration_pose_la_meme_empreinte_de_session_que_le_code(self):
        """[Q8] La migration hache les identifiants de session en SQL : même formule, au
        caractère près, que `_session_fingerprint` (40 caractères, UTF-8)."""
        consent = self._accorde()
        bruts = ["sid-brut-migration", "sid-accentué-é-ç", "x" * 80]
        preuves = self.Evidence.sudo().create([
            {"consent_id": consent.id, "evidence_type": "portal_log"} for _sid in bruts])
        deja = self.Evidence.sudo().create({
            "consent_id": consent.id, "evidence_type": "portal_log",
            "session_id": "sha256:" + "a" * 40})
        vide = self.Evidence.sudo().create({"consent_id": consent.id, "evidence_type": "portal_log"})
        self.env.flush_all()
        for preuve, brut in zip(preuves, bruts):
            # L'état d'AVANT la migration : l'identifiant en clair, que `create` ne garde plus.
            self.env.cr.execute("UPDATE privacy_consent_evidence SET session_id = %s WHERE id = %s",
                                (brut, preuve.id))
        self.env.invalidate_all()
        migration = self._migration()
        migration.migrate(self.env.cr, "18.0.6.4.0")
        migration.migrate(self.env.cr, "18.0.6.4.0")
        self.env.invalidate_all()
        for preuve, brut in zip(preuves, bruts):
            self.assertEqual(preuve.session_id, self.Evidence._session_fingerprint(brut), brut)
            self.assertEqual(len(preuve.session_id), len("sha256:") + 40)
        self.assertEqual(deja.session_id, "sha256:" + "a" * 40, "rejouable")
        self.assertFalse(vide.session_id)

    def test_la_migration_se_rejoue_sur_une_base_modifiee(self):
        """[S29] Rejouée deux fois, sur des données que le client a réécrites, puis sans
        ses identifiants XML : elle ne lève pas et ne reprend que ce qui est d'origine."""
        migration = self._migration()
        cr = self.env.cr
        regle = self.env.ref("privacy_consent.rule_consent_portal")
        base = self.env.ref("privacy_consent.lawful_basis_loi25_contract")
        cadre = self.env.ref("privacy_consent.framework_loi25")
        self.env.flush_all()
        ancien_en, nouveau_en, anciens_fr, nouveau_fr = (
            migration.BASES["lawful_basis_loi25_contract"]["description"])
        cr.execute("UPDATE ir_rule SET domain_force = %s WHERE id = %s", (
            "['|', ('subject_partner_id', '=', user.partner_id.id), "
            "('involved_partner_ids', 'in', [user.partner_id.id])]", regle.id))
        cr.execute("UPDATE privacy_lawful_basis SET description = %s::jsonb, citation = %s WHERE id = %s", (
            json.dumps({"en_US": ancien_en, "fr_CA": "Texte réécrit par le client",
                        "fr_FR": anciens_fr[0]}), "Art. 12 LPRPSP", base.id))
        cr.execute("UPDATE privacy_framework SET erasure_basis_citation = %s, "
                   "default_retention_years = 7, anonymization_citation = %s WHERE id = %s",
                   ("Citation réécrite par le client", migration.CADRE["anonymization_citation"][0],
                    cadre.id))
        migration.migrate(cr, "18.0.6.4.0")
        migration.migrate(cr, "18.0.6.4.0")
        self.env.invalidate_all()
        cr.execute("SELECT domain_force FROM ir_rule WHERE id = %s", (regle.id,))
        self.assertEqual(cr.fetchone()[0], migration.NOUVEAU_DOMAINE)
        cr.execute("SELECT description, citation FROM privacy_lawful_basis WHERE id = %s", (base.id,))
        description, citation = cr.fetchone()
        self.assertEqual(description, {"en_US": nouveau_en, "fr_CA": "Texte réécrit par le client",
                                       "fr_FR": nouveau_fr})
        self.assertEqual(citation, "Art. 12, al. 2, par. 4° LPRPSP")
        cr.execute("SELECT erasure_basis_citation, default_retention_years, anonymization_citation "
                   "FROM privacy_framework WHERE id = %s", (cadre.id,))
        self.assertEqual(cr.fetchone(), ("Citation réécrite par le client", 0,
                                         migration.CADRE["anonymization_citation"][1]))
        cr.execute("UPDATE ir_rule SET domain_force = %s WHERE id = %s",
                   ("[('subject_partner_id', 'child_of', user.partner_id.id)]", regle.id))
        cr.execute("DELETE FROM ir_model_data WHERE module = 'privacy_consent' AND name IN "
                   "('framework_loi25', 'purpose_marketing', 'lawful_basis_loi25_legal')")
        migration.migrate(cr, "18.0.6.4.0")
        cr.execute("SELECT domain_force FROM ir_rule WHERE id = %s", (regle.id,))
        self.assertEqual(cr.fetchone()[0], "[('subject_partner_id', 'child_of', user.partner_id.id)]")

    # ------------------------------------------------------------------ traductions

    def test_les_textes_du_registre_sortent_en_francais(self):
        """Mesure ce qu'Odoo LIT du catalogue : un terme absent du gabarit reste anglais."""
        if not self.env["res.lang"].search([("code", "=", "fr_CA")]):
            self.skipTest("fr_CA n'est pas actif sur cette base")
        fr = self.env(context=dict(self.env.context, lang="fr_CA"))
        self.assertEqual(
            fr["privacy.impact.assessment"].fields_get(["was_completed"])["was_completed"]["string"],
            "A déjà été achevée")
        demande = self._consent(status="pending", requested_at=self.maintenant).with_env(fr)
        with self.assertRaises(UserError) as leve:
            demande.action_reset_to_draft()
        self.assertIn("ne peut pas revenir en brouillon", str(leve.exception))
        self.assertEqual(
            fr._("Commercial messages asked again: send a consent request"),
            "Messages commerciaux redemandés : envoyer une demande de consentement")
        self.assertIn("aucun parent ni tuteur", fr._("Minor under 14: nobody on file to answer for them"))


@tagged("post_install", "-at_install", "privacy_consent")
class TestRelectureGeste(TransactionCase, RelectureFixture):
    """« Par la personne » se juge sur le GESTE : la liste noire, les préférences."""

    def setUp(self):
        super().setUp()
        self._build_controle()

    # ------------------------------------------------------------------ le geste

    def test_la_liste_des_pages_ou_la_personne_se_desabonne(self):
        """[2, 6] Une seule liste, lue par un seul point : le chemin ENTIER de la requête."""
        from ..models import mail_blacklist
        Noire = self.env["mail.blacklist"]
        self.assertIsNone(Noire._privacy_person_request(), "hors requête : personne ne sait")
        oui = ["/mailing/7/unsubscribe", "/mailing/7/unsubscribe/", "/mailing/123456/unsubscribe_oneclick",
               "/mailing/confirm_unsubscribe", "/mailing/blocklist/add",
               "/mail/mailing/7/unsubscribe", "/my/privacy/preferences/save"]
        non = ["/mailing/7/unsubscribe/suite", "/x/mailing/7/unsubscribe", "/mailing/7/unsubscribex",
               "/mailing/x/unsubscribe", "/mailing/7/view", "/mailing/7/confirm_unsubscribe",
               "/mailing/blocklist/remove", "/mailing/list/update", "/my/privacy/preferences",
               "/my/privacy/consent/7/withdraw", "/cx/unsubscribe/abc",
               "/web/dataset/call_kw/mail.blacklist/create", "/jsonrpc", "/"]
        for page in oui:
            with requete_simulee(self.env, page):
                requete = Noire._privacy_person_request()
                self.assertIsNotNone(requete, page)
                self.assertEqual(requete.httprequest.path, page)
        for page in non:
            with requete_simulee(self.env, page):
                self.assertIsNone(Noire._privacy_person_request(), page)
        self.assertEqual(len(mail_blacklist.PERSON_UNSUBSCRIBE_PATHS), 6,
                         "une page ajoutée à la liste demande son essai ici")

    def test_hors_d_une_page_de_desabonnement_rien_n_est_retire(self):
        """[S06] Un autre module (un sondage) met l'adresse en liste noire sous `sudo()`
        dans une session publique : ce n'est pas un retrait de l'infolettre."""
        consent = self._marketing()
        with requete_simulee(self.env, "/cx/unsubscribe/jeton-du-sondage"):
            self._liste_noire_par(self.public)._add(self.partner.email)
        consent.invalidate_recordset()
        self.assertEqual(consent.status, "granted",
                         "motif %r, preuve %r" % (consent.withdrawal_reason,
                                                  self._retraits(consent).mapped("note")))
        self.assertFalse(self._retraits(consent))
        self.assertFalse(self.Pref.search([("partner_id", "=", self.partner.id)]),
                         "aucun choix n'est prêté à la personne")
        self.assertEqual(len(self._a_verifier(consent)), 1, "quelqu'un est avisé")
        self.assertTrue(self._noire().active, "la liste noire, elle, est bien posée")
        # Sans requête du tout (cron, action serveur), en session publique : pareil.
        autre = self.env["res.partner"].create(
            {"name": "Sans requête", "email": "sans-requete-controle@example.invalid"})
        accord = self._marketing(partner=autre)
        self._liste_noire_par(self.public)._add(autre.email)
        self.assertEqual(accord.status, "granted")
        self.assertEqual(len(self._a_verifier(accord)), 1)

    def test_un_compte_portail_ne_desabonne_que_lui_meme(self):
        """[S07] Un compte portail met l'adresse d'un tiers à son profil, puis dit « ne
        plus me contacter » : seuls SES consentements sont retirés."""
        victime = self._marketing()
        attaquant = self._portail("attaquant-controle@example.invalid")
        le_sien = self._marketing(partner=attaquant.partner_id)
        attaquant.partner_id.email = self.partner.email
        with requete_simulee(self.env, PAGE_PREFERENCES, session=attaquant):
            self.Pref.with_user(attaquant).sudo().create({
                "partner_id": attaquant.partner_id.id, "company_id": self.env.company.id,
                "allow_marketing_email": False, "do_not_contact": True,
                "marketing_choice_at": fields.Datetime.now()})
        (victime | le_sien).invalidate_recordset()
        self.assertEqual(victime.status, "granted",
                         "motif %r, preuve %r" % (victime.withdrawal_reason,
                                                  self._retraits(victime).mapped("note")))
        self.assertFalse(self._retraits(victime))
        self.assertFalse(self.Pref.search([("partner_id", "=", self.partner.id)]))
        tache = self._a_verifier(victime)
        self.assertEqual(len(tache), 1)
        self.assertIn(attaquant.name, tache.note, "la tâche nomme le compte qui a agi")
        self.assertEqual(le_sien.status, "withdrawn", "son propre accord, lui, est retiré")
        self.assertEqual(self._retraits(le_sien).access_type, "portal_authenticated")

    def test_un_compte_connecte_ne_retire_rien_a_une_adresse_qui_n_est_pas_la_sienne(self):
        """[2] Le lien d'un envoi fait à un tiers, ouvert dans une session connectée :
        la session ne parle que pour sa propre fiche."""
        consent = self._marketing()
        for session in (self._portail("tiers-controle@example.invalid"), self.usager):
            self._desabonne(self.partner.email, session=session)
            self._liste_noire_par(self.usager)._remove(self.partner.email)
            consent.invalidate_recordset()
            self.assertEqual(consent.status, "granted", session.name)
        self.assertEqual(len(self._a_verifier(consent)), 1)

    def test_la_personne_se_desabonne_apres_le_personnel(self):
        """[S22] L'adresse était déjà en liste noire (par le personnel) : `_add` ne change
        rien, et le désabonnement de la personne se perdait."""
        consent = self._marketing()
        self._liste_noire_par(self.usager)._add(self.partner.email)
        self.assertEqual(consent.status, "granted", "témoin : le personnel ne retire rien")
        self._desabonne(self.partner.email)
        consent.invalidate_recordset()
        self.assertEqual(consent.status, "withdrawn")
        self.assertEqual(len(self._retraits(consent)), 1)
        pref = self.Pref.search([("partner_id", "=", self.partner.id)])
        self.assertTrue(pref.marketing_choice_at and not pref.allow_marketing_email)
        # Déjà en liste noire, et hors d'une page de la personne : rien ne se rejoue.
        autre = self.env["res.partner"].create(
            {"name": "Rejeu", "email": "rejeu-controle@example.invalid"})
        accord = self._marketing(partner=autre)
        self._liste_noire_par(self.usager)._add(autre.email)
        self._liste_noire_par(self.public)._add(autre.email)
        self.assertEqual(accord.status, "granted")
        self.assertEqual(len(self._a_verifier(accord)), 1)

    def test_la_preuve_du_desabonnement_dit_d_ou_il_vient(self):
        """[S40] La preuve d'un retrait « par la personne » ne portait qu'une note."""
        consent = self._marketing()
        self._desabonne(self.partner.email)
        preuve = self._retraits(consent)
        self.assertEqual(len(preuve), 1)
        self.assertEqual(preuve.access_type, "email_link")
        self.assertEqual(preuve.ip_address, "198.51.100.7")
        self.assertEqual(preuve.user_agent, NAVIGATEUR_ESSAI,
                         "même un navigateur qu'Odoo ne reconnaît pas est gardé")
        self.assertEqual(preuve.accept_language, "fr-CA")
        self.assertEqual(preuve.request_method, "POST")
        self.assertEqual(preuve.session_id, self.Evidence._session_fingerprint("sid-essai-loi25"))
        self.assertEqual(json.loads(preuve.consent_snapshot)["status"], "withdrawn",
                         "la preuve porte le consentement tel que le retrait l'a laissé")
        self.assertIn(PAGE_DESABONNEMENT, preuve.note)
        self.assertEqual(preuve.collected_by_user_id, self.public)
        self.assertEqual(len(preuve.evidence_hash or ""), 64)

    def test_un_contact_archive_n_est_pas_oublie(self):
        """[S37] Les fiches se cherchent par adresse, archivées comprises."""
        consent = self._marketing()
        self.partner.active = False
        self._desabonne(self.partner.email)
        consent.invalidate_recordset()
        self.assertEqual(consent.status, "withdrawn", "une seule fiche, archivée : c'est elle")
        # Une fiche archivée à la même adresse compte pour une seconde fiche.
        vivant = self.env["res.partner"].create(
            {"name": "Vivant", "email": "partage-controle@example.invalid"})
        archive = self.env["res.partner"].create(
            {"name": "Archivé", "email": "partage-controle@example.invalid", "active": False})
        accord_vivant, accord_archive = self._marketing(partner=vivant), self._marketing(partner=archive)
        self._desabonne(vivant.email)
        for accord in (accord_vivant, accord_archive):
            self.assertEqual(accord.status, "granted")
            self.assertEqual(len(self._a_verifier(accord)), 1)
        # Et l'accord d'un contact archivé tient l'adresse hors de la liste noire.
        seul = self.env["res.partner"].create(
            {"name": "Seul", "email": "tenue-controle@example.invalid"})
        dormant = self.env["res.partner"].create(
            {"name": "Dormant", "email": "tenue-controle@example.invalid", "active": False})
        le_sien = self._marketing(partner=dormant)
        retire = self._marketing(partner=seul)
        retire.write({"status": "withdrawn", "withdrawn_at": self.maintenant})
        self.assertFalse(self._noire("tenue-controle@example.invalid"),
                         "l'accord du contact archivé (%s) tient l'adresse" % le_sien.status)

    # ------------------------------------------------------------------ préférences

    def test_l_assistant_de_retrait_ne_met_pas_en_liste_noire_malgre_l_autre_accord(self):
        """[S08] L'assistant écrivait « marketing : non » lui-même : l'adresse partait en
        liste noire alors que la tâche du retrait disait qu'elle n'y avait pas été mise."""
        finalite = self.env.ref("privacy_consent.purpose_marketing")
        finalite.commercial_messages = True
        c1 = self.Consent.create({"subject_partner_id": self.partner.id, "purpose_id": finalite.id,
                                  "status": "granted", "granted_at": self.maintenant - timedelta(days=30)})
        c2 = self._marketing()
        pref = self.Pref.create({"partner_id": self.partner.id, "allow_marketing_email": True})
        assistant = self.env["privacy.consent.withdraw.wizard"].with_user(self.usager).create({
            "consent_id": c1.id, "withdrawal_reason": "request"})
        self.assertTrue(assistant.update_preferences, "prérequis : la case est cochée par défaut")
        assistant.action_withdraw()
        self.assertEqual((c1.status, c2.status), ("withdrawn", "granted"))
        self.assertFalse(self._noire().filtered("active"),
                         "la tâche disait : %r" % [str(n) for n in self._taches(c1).mapped("note")])
        self.assertTrue(pref.allow_marketing_email, "la personne garde un accord commercial")
        self.assertRegex(" ".join(str(n) for n in self._taches(c1).mapped("note")).lower(),
                         "not put on|pas été mise")

    def test_apres_le_dernier_retrait_la_preference_dit_non(self):
        """[Q6] Quand le retrait met l'adresse en liste noire, le centre de préférences ne
        continue pas d'afficher « marketing : oui »."""
        pref = self.Pref.create({"partner_id": self.partner.id, "allow_marketing_email": True})
        consent = self._marketing()
        consent.with_user(self.usager).write({"status": "withdrawn", "withdrawn_at": self.maintenant})
        self.assertTrue(self._noire().active, "prérequis : le dernier accord retiré")
        pref.invalidate_recordset()
        self.assertFalse(pref.allow_marketing_email)
        self.assertTrue(pref.marketing_choice_at and pref.opt_out_date)

    def test_reinitialiser_les_preferences_ne_desabonne_personne(self):
        """[S25] « Réinitialiser » par le personnel n'est pas le mot de la personne : ni
        liste noire, ni date de choix."""
        pref = self.Pref.create({"partner_id": self.partner.id, "allow_marketing_email": True})
        consent = self._marketing()
        pref.with_user(self.usager).action_reset_preferences()
        self.assertFalse(self._noire().filtered("active"), "consentement %s" % consent.status)
        self.assertEqual(consent.status, "granted")
        self.assertFalse(self._a_verifier(consent))
        self.assertFalse(pref.marketing_choice_at, "la fiche redevient « aucun choix »")
        self.assertFalse(pref.allow_marketing_email)
        # Dans l'autre sens : une adresse en liste noire y reste.
        autre = self.env["res.partner"].create(
            {"name": "Désabonnée", "email": "reinit-controle@example.invalid"})
        fiche = self.Pref.create({"partner_id": autre.id, "do_not_contact": True})
        self.assertTrue(self._noire(autre.email_normalized).active, "prérequis")
        fiche.with_user(self.usager).action_reset_preferences()
        self.assertTrue(self._noire(autre.email_normalized).active)
        self.assertFalse(fiche.do_not_contact or fiche.marketing_choice_at)

    def _demande_de_consentement(self, consent):
        return self._taches(consent, "asked again|redemandés")

    def test_recocher_marketing_ne_leve_pas_la_liste_noire_sur_un_retrait(self):
        """[S26] La personne s'est désabonnée ; une usagère recoche « marketing » : une
        case n'est pas un consentement. La liste noire reste, une tâche le dit."""
        consent = self._marketing()
        self._desabonne(self.partner.email)
        pref = self.Pref.search([("partner_id", "=", self.partner.id)])
        self.assertEqual(consent.status, "withdrawn", "prérequis")
        pref.with_user(self.usager).write({"allow_marketing_email": True})
        self.assertTrue(self._noire().active, "la liste noire n'est pas levée")
        self.assertTrue(pref.allow_marketing_email and pref.marketing_choice_at, "le choix est daté")
        tache = self._demande_de_consentement(consent)
        self.assertEqual(len(tache), 1)
        self.assertEqual(tache.user_id, self.responsable)
        self.assertRegex(tache.note.lower(), "consent request|demande de consentement")
        self.assertRegex(tache.note.lower(), "not lifted|pas été levée")
        pref.with_user(self.usager).write({"allow_marketing_email": False})
        pref.with_user(self.usager).write({"allow_marketing_email": True})
        self.assertEqual(len(self._demande_de_consentement(consent)), 1, "une seule tâche ouverte")
        # Un refus qui tient vaut un retrait.
        autre = self.env["res.partner"].create(
            {"name": "A refusé", "email": "refus-commercial-controle@example.invalid"})
        refus = self.Consent.create({
            "subject_partner_id": autre.id, "purpose_id": self.marketing.id,
            "status": "refused", "refused_at": self.maintenant - timedelta(days=2)})
        self.env["mail.blacklist"]._add(autre.email)
        self.Pref.with_user(self.usager).create({"partner_id": autre.id, "allow_marketing_email": True})
        self.assertTrue(self._noire(autre.email_normalized).active)
        self.assertEqual(len(self._demande_de_consentement(refus)), 1)

    def test_un_nouvel_accord_permet_de_lever_la_liste_noire(self):
        """[4] Sans retrait ni refus qui tienne à l'adresse, recocher lève la liste noire."""
        pref = self.Pref.create({"partner_id": self.partner.id, "do_not_contact": True})
        self.assertTrue(self._noire().active, "prérequis")
        ancien = self._marketing(granted_at=self.maintenant - timedelta(days=60))
        ancien.write({"status": "withdrawn", "withdrawn_at": self.maintenant - timedelta(days=30)})
        pref.with_user(self.usager).write({"do_not_contact": False, "allow_marketing_email": True})
        self.assertTrue(self._noire().active, "témoin : le retrait tient")
        self._marketing(granted_at=self.maintenant - timedelta(days=1))
        pref.with_user(self.usager).write({"allow_marketing_email": False})
        pref.with_user(self.usager).write({"allow_marketing_email": True})
        self.assertFalse(self._noire().active, "le dernier mot est un oui : la case lève")

    def test_un_voisin_d_adresse_ne_leve_pas_la_liste_noire(self):
        """[S27] A s'est désabonnée ; B, qui partage l'adresse, coche « marketing » au
        centre de préférences : l'adresse sortait de la liste noire."""
        voisin = self._portail("voisin-controle@example.invalid")
        consent = self._marketing()
        self._desabonne(self.partner.email)
        self.assertEqual(consent.status, "withdrawn", "prérequis")
        voisin.partner_id.email = self.partner.email
        with requete_simulee(self.env, PAGE_PREFERENCES, session=voisin):
            self.Pref.with_user(voisin).sudo().create({
                "partner_id": voisin.partner_id.id, "company_id": self.env.company.id,
                "allow_marketing_email": True, "marketing_choice_at": fields.Datetime.now()})
        self.assertTrue(self._noire().active)
        tache = self._demande_de_consentement(consent)
        self.assertEqual(len(tache), 1)
        self.assertIn(voisin.partner_id.name, tache.note, "la tâche dit sur quelle fiche on a demandé")
        self.assertNotEqual(tache.create_uid, voisin, "pas créée par le compte portail")

    def test_la_fiche_de_preferences_ne_change_pas_de_contact(self):
        """[S28] Un compte portail écrit SA fiche : il la déplaçait sur un tiers."""
        attaquant = self._portail("deplace-controle@example.invalid")
        pref = self.Pref.with_user(attaquant).create({
            "partner_id": attaquant.partner_id.id, "company_id": self.env.company.id})
        for usager in (attaquant, self.usager, self.responsable):
            refus = self._refuse(lambda u=usager: pref.with_user(u).write({"partner_id": self.partner.id}))
            pref.invalidate_recordset()
            self.assertTrue(refus is not None and pref.sudo().partner_id == attaquant.partner_id,
                            "%s : levé=%r, fiche de %s" % (usager.name, refus, pref.sudo().partner_id.name))
        pref.with_user(attaquant).write({"partner_id": attaquant.partner_id.id, "allow_sms": True})
        self.assertTrue(pref.sudo().allow_sms, "réécrire le même contact n'est pas un déplacement")

    def test_un_non_redit_au_centre_remet_l_adresse_en_liste_noire(self):
        """[S34] Désabonnée, puis « réabonnée » par la page d'Odoo (qui lève la liste
        noire sans rien au registre) : le centre montre « marketing : non » ; l'enregistrer
        tel quel doit le rendre vrai."""
        consent = self._marketing()
        self._desabonne(self.partner.email)
        self._liste_noire_par(self.public)._remove(self.partner.email)
        pref = self.Pref.search([("partner_id", "=", self.partner.id)])
        self.assertFalse(pref.allow_marketing_email)
        self.assertFalse(self._noire().active, "témoin : l'adresse reçoit de nouveau")
        choix = pref.marketing_choice_at
        with requete_simulee(self.env, PAGE_PREFERENCES):
            pref.with_user(self.public).sudo().write({
                "allow_service_email": True, "allow_marketing_email": False, "allow_phone": False,
                "allow_sms": False, "do_not_contact": False})
        self.assertTrue(self._noire().active,
                        "consentement %s, fiche marketing=%s" % (consent.status, pref.allow_marketing_email))
        self.assertEqual(pref.marketing_choice_at, choix, "le choix n'a pas changé : sa date non plus")
        # Redire non quand l'adresse EST déjà en liste noire ne rejoue rien au registre.
        nouvel_accord = self._marketing()
        with requete_simulee(self.env, PAGE_PREFERENCES):
            pref.with_user(self.public).sudo().write({"allow_marketing_email": False})
        nouvel_accord.invalidate_recordset()
        self.assertEqual(nouvel_accord.status, "granted")
        # Une fiche sans choix daté reste sans effet, même réécrite à « non ».
        autre = self.env["res.partner"].create(
            {"name": "Nue", "email": "nue-controle@example.invalid"})
        nue = self.Pref.create({"partner_id": autre.id})
        nue.write({"allow_marketing_email": False, "do_not_contact": False})
        self.assertFalse(self._noire(autre.email_normalized))


@tagged("post_install", "-at_install", "privacy_consent")
class TestRelectureAnnulation(TransactionCase, RelectureFixture):
    """Le dernier mot d'une personne : une demande expirée sans réponse n'en est pas un
    (point B), et une entrée consignée par erreur s'annule, avec un motif (point A)."""

    MOTIF = "Refus consigné sur la mauvaise fiche (essai loi25)."

    def setUp(self):
        super().setUp()
        self._build_controle()
        self.purpose.requires_express_opt_in = False
        self.Assistant = self.env["privacy.consent.void.wizard"]

    def _annule(self, consent, par=None, motif=None):
        consent.with_user(par or self.gestionnaire)._privacy_void(motif or self.MOTIF)
        return consent

    def _dernier(self, partner=None, purpose=None):
        partner, purpose = partner or self.partner, purpose or self.purpose
        return self.Consent._privacy_latest_decisions(partner, purpose).get(
            (partner.id, purpose.id), self.Consent)

    def _refus_en_vigueur(self, purpose=None):
        return self.Consent._privacy_standing_refusals(self.partner, purpose or self.purpose)

    def _implicite(self):
        return self.Consent._privacy_grant_implied(
            self.partner, self.purpose, informed_at=self.maintenant - timedelta(days=3),
            notice_version=self.notice.current_version_id)

    def _taches_d_annulation(self, consent):
        return self._taches(consent, "Entry voided|Entrée annulée")

    def _notes_d_annulation(self, consent):
        return self.Evidence.search(
            [("consent_id", "=", consent.id), ("evidence_type", "=", "void_note")])

    # ------------------------------------------------------------------ point B

    def test_une_demande_expiree_sans_reponse_ne_leve_pas_le_refus(self):
        """[B] Refus, puis demande neuve, puis expiration sans réponse : le silence
        n'efface pas le non."""
        refus = self._consent(status="refused", refused_at=self.maintenant - timedelta(days=10))
        demande = self._consent(status="pending", requested_at=self.maintenant - timedelta(days=5))
        self.purpose.auto_expire_pending_days = 3
        self.Consent.cron_auto_expire_pending()
        self.assertEqual(demande.status, "expired", "prérequis : la demande a expiré sans réponse")
        self.assertFalse(demande.granted_at, "prérequis : elle n'a jamais été accordée")
        self.assertEqual(self._dernier(), refus, "le dernier mot reste le refus")
        self.assertEqual(self._refus_en_vigueur(), refus)
        avant = self.Consent.search_count([("subject_partner_id", "=", self.partner.id)])
        self.assertFalse(self._implicite(), "aucun consentement implicite par-dessus le refus")
        self.assertEqual(
            self.Consent.search_count([("subject_partner_id", "=", self.partner.id)]), avant)

    def test_un_accord_echu_n_est_ni_un_refus_ni_un_accord(self):
        """[B] Refus, puis accord, puis échéance : plus de refus en vigueur, et aucun
        accord en vigueur. L'accord échu a été donné : il reste le dernier mot."""
        self._consent(status="refused", refused_at=self.maintenant - timedelta(days=10))
        accord = self._consent(status="granted", granted_at=self.maintenant - timedelta(days=5),
                               expires_at=self.maintenant - timedelta(days=1))
        self.Consent.cron_mark_expired_consents()
        self.assertEqual(accord.status, "expired", "prérequis : l'accord est échu")
        self.assertTrue(accord.granted_at, "prérequis : il a bien été donné")
        self.assertEqual(self._dernier(), accord, "un oui devenu caduc reste le dernier mot")
        self.assertFalse(self._refus_en_vigueur(), "plus de refus en vigueur")
        self.assertFalse(self.Consent.search([
            ("subject_partner_id", "=", self.partner.id), ("purpose_id", "=", self.purpose.id),
            ("status", "=", "granted")]), "aucun accord en vigueur")
        neuf = self._implicite()
        self.assertTrue(neuf and neuf != accord,
                        "l'accord échu ne revit pas : un consentement neuf est consigné")

    # ------------------------------------------------------------------ point A : le dernier mot

    def test_annuler_un_refus_change_le_dernier_mot(self):
        """[A] Le refus annulé ne compte plus : la parole d'avant redevient la dernière,
        et sans elle il n'y a plus de mot du tout."""
        accord = self._accorde(granted_at=self.maintenant - timedelta(days=10))
        refus = self._consent(status="refused", refused_at=self.maintenant - timedelta(days=2))
        self.assertEqual(self._refus_en_vigueur(), refus, "prérequis : le refus est le dernier mot")
        self.assertFalse(self._implicite(), "prérequis")
        self._annule(refus)
        self.assertFalse(self._refus_en_vigueur(), "le refus annulé n'est plus en vigueur")
        self.assertEqual(self._dernier(), accord, "l'accord d'avant redevient le dernier mot")
        self.assertEqual(self._implicite(), accord)
        self._annule(accord, par=self.responsable)
        self.assertEqual(self.Consent._privacy_latest_decisions(self.partner, self.purpose), {},
                         "deux entrées annulées : la personne n'a rien dit")

    def test_archiver_ne_change_le_dernier_mot_dans_aucun_sens(self):
        """[A] `active` n'a plus aucun effet sur le dernier mot : un accord archivé plus
        récent qu'un refus reste le dernier mot, et un refus archivé tient."""
        self._consent(status="refused", refused_at=self.maintenant - timedelta(days=10))
        accord = self._accorde(granted_at=self.maintenant - timedelta(days=2))
        accord.active = False
        self.assertEqual(self._dernier(), accord, "l'accord archivé reste le dernier mot")
        self.assertFalse(self._refus_en_vigueur(), "le refus plus ancien ne revient pas")
        plus_tard = self._consent(status="refused", refused_at=self.maintenant - timedelta(days=1))
        plus_tard.active = False
        self.assertEqual(self._refus_en_vigueur(), plus_tard, "un refus archivé tient")

    # ------------------------------------------------------------------ point A : le geste

    def test_annuler_ne_change_ni_l_etat_ni_les_dates_ni_les_preuves(self):
        """[A] L'entrée reste lisible telle qu'elle fut ; elle gagne qui, quand, pourquoi,
        un message au fil et une preuve de type note qui porte le motif."""
        consent = self._marketing(requested_at=self.maintenant - timedelta(days=40))
        preuve = self.Evidence.create({
            "consent_id": consent.id, "evidence_type": "verbal_note", "note": "Dit au téléphone."})
        consent.write({"status": "withdrawn", "withdrawn_at": self.maintenant - timedelta(days=1)})
        faits = ("status", "requested_at", "granted_at", "refused_at", "withdrawn_at",
                 "expires_at", "active", "withdrawal_reason", "consent_form", "access_token")
        self.env.flush_all()
        avant = consent.read(faits)[0]
        preuves = {p.id: (p.evidence_hash, p.note, p.evidence_type)
                   for p in self.Evidence.search([("consent_id", "=", consent.id)])}
        self.assertIn(preuve.id, preuves)
        self._annule(consent)
        self.env.flush_all()
        consent.invalidate_recordset()
        self.assertEqual(consent.read(faits)[0], avant, "ni l'état ni les dates ne bougent")
        self.assertTrue(consent.voided_at)
        self.assertEqual(consent.voided_by_id, self.gestionnaire)
        self.assertEqual(consent.void_reason, self.MOTIF)
        apres = self.Evidence.search([("consent_id", "=", consent.id)])
        self.assertEqual({p.id: (p.evidence_hash, p.note, p.evidence_type)
                          for p in apres if p.id in preuves}, preuves, "les preuves ne bougent pas")
        note = self._notes_d_annulation(consent)
        self.assertEqual(apres.filtered(lambda p: p.id not in preuves), note)
        self.assertEqual(len(note), 1, "une preuve de type note")
        self.assertIn(self.MOTIF, note.note)
        self.assertEqual(note.collected_by_user_id, self.gestionnaire)
        self.assertEqual(note.access_type, "manual")
        self.assertEqual(len(note.evidence_hash or ""), 64)
        self.assertIn(self.MOTIF, "".join(consent.message_ids.mapped("body")), "un message au fil")
        self.assertIn(self.MOTIF, consent.void_summary)
        self.assertIn(self.gestionnaire.name, consent.void_summary)

    def test_seuls_la_responsable_et_le_gestionnaire_annulent(self):
        """[A] Une usagère ordinaire est refusée, par l'action comme par l'assistant ; le
        droit se juge sur l'usager, et `sudo()` n'ouvre pas la porte."""
        refus = self._consent(status="refused", refused_at=self.maintenant)
        essais = {
            "usagère, direct": lambda: refus.with_user(self.usager)._privacy_void(self.MOTIF),
            "usagère, bouton": lambda: refus.with_user(self.usager).action_void_for_error(),
            "usagère, assistant": lambda: self.Assistant.with_user(self.usager).create(
                {"consent_id": refus.id, "reason": self.MOTIF}).action_void(),
            "compte public en sudo": lambda: refus.with_user(self.public).sudo()._privacy_void(
                self.MOTIF),
        }
        for nom, appel in essais.items():
            refuse = self._refuse(appel)
            self.assertIsInstance(refuse, AccessError, "%s : %r" % (nom, refuse))
            refus.invalidate_recordset()
            self.assertFalse(refus.voided_at, nom)
        self.assertEqual(self._refus_en_vigueur(), refus, "le refus tient toujours")
        # Le gestionnaire, par le bouton et son assistant.
        action = refus.with_user(self.gestionnaire).action_void_for_error()
        self.assertEqual(action["res_model"], "privacy.consent.void.wizard")
        assistant = self.Assistant.with_user(self.gestionnaire).with_context(
            **action["context"]).create({"reason": self.MOTIF})
        self.assertEqual(assistant.consent_id, refus)
        assistant.action_void()
        self.assertEqual(refus.voided_by_id, self.gestionnaire)
        # La personne responsable, directement.
        autre = self._consent(status="refused", refused_at=self.maintenant)
        self._annule(autre, par=self.responsable)
        self.assertEqual(autre.voided_by_id, self.responsable)

    def test_un_gestionnaire_n_annule_pas_l_entree_d_une_autre_societe(self):
        """[A] Le droit d'écrire l'entrée se vérifie AVANT tout `sudo()` : la règle de
        société du registre tient."""
        ailleurs = self._consent(company_id=self.env["res.company"].create(
            {"name": "Société voisine (annulation loi25)"}).id)
        attendu = self._refuse(lambda: ailleurs.with_user(self.gestionnaire).check_access("write"))
        self.assertIsInstance(attendu, AccessError, "prérequis : la règle de société la ferme")
        refus = self._refuse(lambda: ailleurs.with_user(self.gestionnaire)._privacy_void(self.MOTIF))
        self.assertIsInstance(refus, AccessError)
        self.assertEqual(str(refus), str(attendu), "refusée par le contrôle d'accès, avant d'écrire")
        ailleurs.invalidate_recordset()
        self.assertFalse(ailleurs.voided_at)
        self.assertFalse(self._notes_d_annulation(ailleurs))
        # Témoin : la même entrée, dans sa société à lui, s'annule.
        ici = self._annule(self._consent())
        self.assertTrue(ici.voided_at)

    def test_le_motif_est_obligatoire(self):
        """[A] Sans motif, rien n'est annulé."""
        refus = self._consent(status="refused", refused_at=self.maintenant)
        for motif in ("", "   ", False):
            refuse = self._refuse(
                lambda motif=motif: refus.with_user(self.gestionnaire)._privacy_void(motif))
            self.assertIsInstance(refuse, UserError, repr(motif))
            self.assertNotIsInstance(refuse, AccessError, repr(motif))
        refus.invalidate_recordset()
        self.assertFalse(refus.voided_at)
        self.assertFalse(self._notes_d_annulation(refus))

    def test_une_entree_annulee_ne_s_annule_pas_deux_fois_et_ne_se_desannule_pas(self):
        """[A] Il faut une entrée neuve : ni seconde annulation, ni retour en arrière,
        ni champs d'annulation écrits à la main, la personne responsable comprise."""
        refus = self._annule(self._consent(status="refused", refused_at=self.maintenant))
        quand = refus.voided_at
        encore = self._refuse(
            lambda: refus.with_user(self.responsable)._privacy_void("Second motif."))
        self.assertIsInstance(encore, UserError, "une seconde annulation est refusée")
        self.assertNotIsInstance(encore, AccessError, "refusée parce que déjà annulée")
        self.assertEqual(refus.void_reason, self.MOTIF)
        self.assertEqual(len(self._notes_d_annulation(refus)), 1)
        for nom, valeurs in (
                ("désannuler", {"voided_at": False}),
                ("vider le motif", {"void_reason": False}),
                ("réécrire le motif", {"void_reason": "Autre histoire."}),
                ("changer l'auteur", {"voided_by_id": self.responsable.id}),
                ("tout effacer", {"voided_at": False, "voided_by_id": False, "void_reason": False})):
            for usager in (self.gestionnaire, self.responsable):
                refuse = self._refuse(
                    lambda valeurs=valeurs, usager=usager: refus.with_user(usager).write(valeurs))
                self.assertIsInstance(refuse, UserError, "%s par %s" % (nom, usager.name))
        refus.invalidate_recordset()
        self.assertEqual((refus.voided_at, refus.voided_by_id, refus.void_reason),
                         (quand, self.gestionnaire, self.MOTIF))
        self.assertFalse(self._refus_en_vigueur(), "et elle ne compte toujours pas")
        # Une entrée ne naît pas annulée de la main d'un usager.
        nee = self.Consent.with_user(self.responsable).create({
            "subject_partner_id": self.partner.id, "purpose_id": self.purpose.id,
            "notice_id": self.notice.id, "status": "refused", "refused_at": self.maintenant,
            "voided_at": self.maintenant, "voided_by_id": self.responsable.id,
            "void_reason": "Annulée à la naissance."})
        self.assertFalse(nee.voided_at or nee.voided_by_id or nee.void_reason)
        # Ni par un défaut du contexte, que l'ORM ajoute après la garde.
        nee = self.Consent.with_user(self.responsable).with_context(
            default_voided_at=self.maintenant, default_voided_by_id=self.responsable.id,
            default_void_reason="Annulée par défaut.").create({
                "subject_partner_id": self.partner.id, "purpose_id": self.purpose.id,
                "notice_id": self.notice.id, "status": "refused", "refused_at": self.maintenant})
        self.assertFalse(nee.voided_at or nee.voided_by_id or nee.void_reason)
        self.assertEqual(self._refus_en_vigueur(), nee, "ce refus compte bel et bien")
        # Et sa copie ne l'est pas non plus.
        self.assertFalse(refus.copy().voided_at)

    def test_une_entree_annulee_reste_telle_quelle(self):
        """[A] Plus rien ne se fait à partir d'une entrée annulée : ni geste de la fiche,
        ni changement d'état ou de fait, ni suppression."""
        brouillon = self._annule(self._consent())
        attente = self._annule(self._consent(status="pending"))
        accorde = self._annule(self._accorde())
        refuse = self._annule(self._consent(status="refused", refused_at=self.maintenant))
        message = str(self._refuse(
            lambda: brouillon.with_user(self.gestionnaire)._privacy_refuse_voided()))
        self.assertRegex(message, "voided for error|annulée pour erreur")
        Courriel = self.env["mail.mail"]
        compte = lambda: (self.Consent.with_context(active_test=False).search_count(
            [("subject_partner_id", "=", self.partner.id)]), Courriel.search_count([]))
        avant = compte()
        for consent, geste in (
                (brouillon, "action_send_request"),
                (attente, "action_send_portal_link"), (attente, "action_send_docuseal"),
                (attente, "action_send_libresign"), (attente, "action_grant"),
                (attente, "action_refuse"),
                (accorde, "action_withdraw"), (accorde, "action_renew"),
                (accorde, "action_send_portal_link"),
                (refuse, "action_new_request_after_refusal")):
            etat = consent.status
            refus = self._refuse(
                lambda: getattr(consent.with_user(self.gestionnaire), geste)())
            self.assertEqual(str(refus), message, "%s sur une entrée %s" % (geste, etat))
            consent.invalidate_recordset()
            self.assertEqual(consent.status, etat, geste)
        # La remise en brouillon est refusée aussi : la note d'annulation est une preuve,
        # et une demande qui porte une preuve ne redevient pas brouillon.
        refus = self._refuse(lambda: attente.with_user(self.gestionnaire).action_reset_to_draft())
        self.assertIsInstance(refus, UserError)
        attente.invalidate_recordset()
        self.assertEqual(attente.status, "pending")
        self.assertEqual(compte(), avant, "aucune entrée neuve, aucun courriel")
        # À la main : ni l'état, ni un fait, la personne responsable comprise.
        autre = self.env["res.partner"].create(
            {"name": "Autre fiche", "email": "autre-annulation@example.invalid"})
        for consent, valeurs in (
                (attente, {"status": "granted"}), (attente, {"status": "refused"}),
                (accorde, {"status": "withdrawn"}),
                (attente, {"subject_partner_id": autre.id}),
                (refuse, {"refused_at": self.maintenant - timedelta(days=3)}),
                (accorde, {"granted_at": self.maintenant - timedelta(days=3)})):
            for usager in (self.gestionnaire, self.responsable):
                refus = self._refuse(lambda: consent.with_user(usager).write(valeurs))
                self.assertEqual(str(refus), message, "%s par %s" % (valeurs, usager.name))
        # Et elle ne se supprime pas, même née brouillon et jamais envoyée.
        temoin = self._consent()
        self.assertIsNone(self._refuse(lambda: temoin.with_user(self.gestionnaire).unlink()),
                          "prérequis : un brouillon jamais envoyé se supprime")
        for usager in (self.gestionnaire, self.responsable):
            refus = self._refuse(lambda: brouillon.with_user(usager).unlink())
            self.assertIsInstance(refus, UserError, usager.name)
            self.assertRegex(str(refus), "voided for error is kept|annulée pour erreur se garde",
                             "le refus dit pourquoi : elle montre ce qui a été consigné")
        self.assertTrue(brouillon.exists())

    # ------------------------------------------------------------------ point A : les effets

    def test_annuler_un_retrait_ne_defait_rien_et_cree_une_tache(self):
        """[A] La liste noire, la préférence et la tâche du retrait restent : une tâche
        demande à qui annule de les revoir."""
        consent = self._marketing()
        consent.write({"status": "withdrawn"})
        self.assertTrue(self._noire().active, "prérequis : le retrait a mis l'adresse en liste noire")
        suivi = self._taches(consent)
        self.assertEqual(len(suivi), 1, "prérequis : la tâche de suivi du retrait")
        pref = self.Pref.search([("partner_id", "=", self.partner.id)])
        etat_pref = pref.read(["allow_marketing_email", "marketing_choice_at", "do_not_contact"])
        self._annule(consent)
        self.assertTrue(self._noire().active, "la liste noire n'est pas levée")
        self.assertEqual(
            self.Pref.search([("partner_id", "=", self.partner.id)]).read(
                ["allow_marketing_email", "marketing_choice_at", "do_not_contact"]), etat_pref)
        self.assertTrue(suivi.exists(), "la tâche du retrait reste")
        tache = self._taches_d_annulation(consent)
        self.assertEqual(len(tache), 1, self._taches(consent).mapped("summary"))
        self.assertEqual(tache.user_id, self.gestionnaire, "à la personne qui annule")
        self.assertEqual(tache.date_deadline, fields.Date.context_today(tache))
        self.assertIn(self.partner.display_name, tache.note)
        # Une entrée jamais répondue n'avait rien déclenché : pas de tâche.
        for jamais in (self._consent(), self._consent(status="pending")):
            self._annule(jamais)
            self.assertFalse(self._taches_d_annulation(jamais), jamais.status)
        # Le retrait annulé n'est plus un « non » en vigueur : recocher lève la liste noire.
        pref = (self.Pref.search([("partner_id", "=", self.partner.id)])
                or self.Pref.create({"partner_id": self.partner.id}))
        pref.with_user(self.usager).write({"allow_marketing_email": False})
        self.assertTrue(self._noire().active, "prérequis")
        pref.with_user(self.usager).write({"allow_marketing_email": True})
        self.assertFalse(self._noire().active,
                         "sans refus en vigueur, la personne se réabonne comme n'importe qui")

    def test_un_accord_annule_ne_tient_plus_pour_les_messages_commerciaux(self):
        """[A] Liste noire, désabonnement et pastille de la fiche sautent un accord annulé."""
        Finalite = self.env["privacy.purpose"]
        seme = Finalite.search([("code", "=", "marketing")], limit=1) or Finalite.create({
            "code": "marketing", "name": "Messages commerciaux", "commercial_messages": True,
            "plain_language_summary": "Infolettre."})
        pastille = self._marketing(purpose_id=seme.id)
        self.assertTrue(self.partner.has_marketing_consent, "prérequis")
        self.assertEqual(self.partner._privacy_commercial_consents_granted(), pastille)
        self._annule(pastille)
        self.assertFalse(self.partner.has_marketing_consent, "la pastille de la fiche")
        self.assertFalse(self.partner._privacy_commercial_consents_granted())
        # Un désabonnement ne « retire » pas une entrée annulée : elle reste telle quelle.
        self._desabonne(self.partner.email)
        pastille.invalidate_recordset()
        self.assertEqual(pastille.status, "granted")
        self.assertFalse(self._retraits(pastille))
        # Et elle ne tient plus l'adresse hors de la liste noire au retrait d'un autre.
        autre = self.env["res.partner"].create(
            {"name": "Abonnée", "email": "abonnee-annulation@example.invalid"})
        self._annule(self._marketing(partner=autre, purpose_id=seme.id))
        retire = self._marketing(partner=autre)
        retire.write({"status": "withdrawn"})
        self.assertTrue(self._noire(autre.email_normalized).active,
                        "l'accord annulé ne garde pas l'adresse abonnée")

    def test_les_taches_planifiees_sautent_une_entree_annulee(self):
        """[A] Échéance, avis d'échéance, expiration d'une demande et rappels : une
        entrée annulée reste comme elle était, et personne n'est relancé."""
        temoin_partner = self.env["res.partner"].create(
            {"name": "Témoin annulation", "email": "temoin-annulation@example.invalid"})
        hier = self.maintenant - timedelta(days=1)
        # Échéance d'un accord.
        echu = self._annule(self._accorde(expires_at=hier))
        temoin = self._accorde(subject_partner_id=temoin_partner.id, expires_at=hier)
        self.Consent.cron_mark_expired_consents()
        self.assertEqual(temoin.status, "expired", "prérequis : la tournée a tourné")
        self.assertEqual(echu.status, "granted", "une entrée annulée n'échoit pas")
        # Expiration d'une demande sans réponse.
        self.purpose.auto_expire_pending_days = 3
        vieille = self._annule(self._consent(
            status="pending", requested_at=self.maintenant - timedelta(days=10)))
        temoin = self._consent(status="pending", subject_partner_id=temoin_partner.id,
                               requested_at=self.maintenant - timedelta(days=10))
        self.Consent.cron_auto_expire_pending()
        self.assertEqual(temoin.status, "expired", "prérequis : la tournée a tourné")
        self.assertEqual(vieille.status, "pending")
        self.purpose.auto_expire_pending_days = 0
        # Avis d'échéance : ni pour une entrée annulée, ni tu par un successeur annulé.
        bientot = self.maintenant + timedelta(days=20)
        annulee = self._annule(self._accorde(expires_at=bientot))
        self._taches(annulee).unlink()
        ancien = self._accorde(subject_partner_id=temoin_partner.id, expires_at=bientot)
        successeur = self._accorde(subject_partner_id=temoin_partner.id)
        ancien.renewed_to_id = successeur
        self.Consent.cron_check_expiring_consents()
        self.assertFalse(self._taches(ancien), "prérequis : un successeur accordé prend la relève")
        self._annule(successeur)
        self.Consent.cron_check_expiring_consents()
        self.assertEqual(len(self._taches(ancien)), 1,
                         "un successeur annulé ne prend pas la relève : l'avis part")
        self.assertFalse(self._taches(annulee), "aucun avis d'échéance pour une entrée annulée")
        self.assertFalse(annulee.expiry_warning_for)
        # Rappels d'une demande.
        self.env["privacy.email.sequence"].create({
            "name": "Rappel d'essai (annulation)", "purpose_id": self.purpose.id, "sequence": 1,
            "days_after_previous": 1,
            "mail_template_id": self.env.ref("privacy_consent.mail_template_consent_reminder_1").id})
        relancee = self._annule(self._consent(
            status="pending", requested_at=self.maintenant - timedelta(days=5)))
        temoin = self._consent(status="pending", subject_partner_id=temoin_partner.id,
                               requested_at=self.maintenant - timedelta(days=5))
        envois = []

        def capter(mails, *a, **k):
            envois.extend(mails.mapped("email_to"))
            return True

        with patch.object(type(self.env["mail.mail"]), "send", autospec=True, side_effect=capter):
            self.Consent.cron_process_email_sequences()
        (relancee | temoin).invalidate_recordset()
        self.assertEqual(temoin.reminder_count, 1, "prérequis : la tournée a relancé le témoin")
        self.assertEqual(relancee.reminder_count, 0)
        self.assertIn(temoin_partner.email, " ".join(e or "" for e in envois), "prérequis")
        self.assertNotIn(self.partner.email, " ".join(e or "" for e in envois),
                         "personne n'est relancé pour une entrée annulée")

    def test_l_assistant_de_demande_ne_bute_pas_sur_une_entree_annulee(self):
        """[A] Il faut une entrée neuve : la demande annulée ne lui barre pas la route."""
        def demander():
            refus = self._refuse(lambda: self.env["privacy.consent.request.wizard"].create({
                "partner_ids": [(6, 0, [self.partner.id])], "notice_id": self.notice.id,
                "send_email": False}).action_create_requests())
            return refus, self.Consent.search([
                ("subject_partner_id", "=", self.partner.id), ("purpose_id", "=", self.purpose.id)])
        fausse = self._consent(status="pending")
        refus, entrees = demander()
        self.assertIsInstance(refus, UserError, "prérequis : une demande en cours barre la route")
        self.assertEqual(entrees, fausse, "prérequis")
        self._annule(fausse)
        refus, entrees = demander()
        self.assertIsNone(refus, "l'entrée annulée ne barre plus la route")
        neuve = entrees - fausse
        self.assertEqual(len(neuve), 1, "une entrée neuve est créée")
        self.assertFalse(neuve.voided_at)

    def test_les_compteurs_ne_comptent_pas_une_entree_annulee(self):
        """[A] Le tableau de bord (compteurs ET listes derrière) et l'état d'un projet."""
        Tableau = self.env["privacy.dashboard"]
        cles = ("pending_requests", "granted_consents", "refused_consents",
                "withdrawn_consents", "expired_consents", "expiring_30_days",
                "renewal_emails_pending")

        def lire():
            stats = Tableau._get_dashboard_stats()
            return {cle: stats[cle] for cle in cles}
        listes = lambda: {
            "pending_requests": Tableau.action_view_pending_requests(),
            "granted_consents": Tableau.action_view_granted(),
            "refused_consents": Tableau.action_view_refused(),
            "withdrawn_consents": Tableau.action_view_withdrawn(),
            "expired_consents": Tableau.action_view_expired(),
            "expiring_30_days": Tableau.action_view_expiring_30(),
            "renewal_emails_pending": Tableau.action_view_renewal_emails_pending()}
        avant = lire()
        entrees = (
            self._consent(status="pending")
            | self._accorde(expires_at=self.maintenant + timedelta(days=20))
            | self._consent(status="refused", refused_at=self.maintenant)
            | self._consent(status="withdrawn", granted_at=self.maintenant - timedelta(days=9),
                            withdrawn_at=self.maintenant)
            | self._consent(status="expired", granted_at=self.maintenant - timedelta(days=9),
                            expires_at=self.maintenant - timedelta(days=1)))
        self.assertEqual(lire(), {cle: avant[cle] + 1 for cle in cles},
                         "prérequis : chaque entrée compte une fois")
        for entree in entrees:
            self._annule(entree)
        self.assertEqual(lire(), avant, "une entrée annulée ne compte plus")
        for cle, action in listes().items():
            self.assertEqual(self.Consent.search_count(action["domain"]), avant[cle],
                             "la liste derrière « %s » dit le même nombre" % cle)
        # L'état d'un projet.
        projet = self.env["project.project"].create({"name": "Projet (annulation loi25)"})
        self._accorde(project_id=projet.id)
        fausse = self._consent(status="pending", project_id=projet.id)
        self.assertEqual(projet.consent_status, "pending", "prérequis")
        self._annule(fausse)
        self.assertEqual(projet.consent_status, "complete")
        self.assertEqual(projet.consent_count, 2, "l'entrée annulée reste listée")

    def test_le_certificat_d_une_entree_annulee_le_dit(self):
        """[A] Le certificat rendu pour une entrée annulée le dit en clair, avec le motif."""
        consent = self._accorde()
        preuve = self.Evidence.create({
            "consent_id": consent.id, "evidence_type": "consent_granted",
            "consent_action": "grant", "note": "Accordé au portail."})

        def certificat():
            html = self.env["ir.actions.report"]._render_qweb_html(
                "privacy_consent.action_report_consent_certificate", preuve.ids)[0]
            return html.decode("utf-8") if isinstance(html, bytes) else html
        self.assertNotIn("ANNULÉE POUR ERREUR", certificat(), "prérequis")
        self._annule(consent)
        rendu = certificat()
        self.assertIn("ENTRÉE ANNULÉE POUR ERREUR", rendu)
        self.assertIn("ENTRY VOIDED FOR ERROR", rendu)
        self.assertIn(self.MOTIF, rendu)
        self.assertIn(self.gestionnaire.name, rendu)

    def test_une_entree_annulee_quitte_le_portail(self):
        """[A] Le lien public se ferme, la page connectée aussi, et la liste de la
        personne ne la montre plus."""
        portail = self._portail("portail-annulation@example.invalid")
        consent = self._accorde(subject_partner_id=portail.partner_id.id)
        pages = PrivacyPortal()
        domaine = lambda: self.Consent.search(
            pages._get_consent_domain_for_partner(portail.partner_id))
        self.assertTrue(_jeton_valide(consent, consent.access_token), "prérequis")
        self.assertTrue(pages._can_access_consent(portail.partner_id, consent), "prérequis")
        self.assertEqual(domaine(), consent, "prérequis")
        self._annule(consent)
        self.assertFalse(_jeton_valide(consent, consent.access_token), "le lien public est fermé")
        self.assertFalse(pages._can_access_consent(portail.partner_id, consent))
        self.assertFalse(domaine(), "la liste de la personne ne la montre plus")
        # La case « messages commerciaux » du centre de préférences.
        accord = self._marketing(partner=portail.partner_id)
        with requete_simulee(self.env, "/my/privacy/preferences", session=portail):
            self.assertTrue(pages._marketing_currently_allowed(portail.partner_id), "prérequis")
            self._annule(accord)
            self.assertFalse(pages._marketing_currently_allowed(portail.partner_id))

    def test_les_textes_de_l_annulation_sortent_en_francais(self):
        """Mesure ce qu'Odoo LIT du catalogue, terme par terme."""
        if not self.env["res.lang"].search([("code", "=", "fr_CA")]):
            self.skipTest("fr_CA n'est pas actif sur cette base")
        fr = self.env(context=dict(self.env.context, lang="fr_CA"))
        libelles = fr["privacy.consent"].fields_get(
            ["voided_at", "voided_by_id", "void_reason", "void_summary"])
        self.assertEqual({nom: champ["string"] for nom, champ in libelles.items()}, {
            "voided_at": "Annulée le", "voided_by_id": "Annulée par",
            "void_reason": "Motif de l'annulation", "void_summary": "Annulée pour erreur"})
        refus = self._annule(self._consent(status="refused", refused_at=self.maintenant))
        resume = refus.with_env(fr).void_summary
        self.assertTrue(resume.startswith("Annulée pour erreur le "), resume)
        self.assertIn(" par %s : %s" % (self.gestionnaire.name, self.MOTIF), resume)
        self.assertEqual(
            dict(fr["privacy.consent.evidence"]._fields["evidence_type"]._description_selection(fr))[
                "void_note"], "Note d'annulation")
        self.assertEqual(
            fr._("Entry voided: review the mailing blacklist and the contact preferences of the person"),
            "Entrée annulée : revoir la liste noire et les préférences de la personne")
        with self.assertRaises(UserError) as leve:
            refus.with_env(fr).action_new_request_after_refusal()
        self.assertIn("annulée pour erreur", str(leve.exception))
        # Les vues, lues par le gestionnaire (le bouton lui est réservé).
        gestion = self.env(user=self.gestionnaire, context=dict(self.env.context, lang="fr_CA"))
        vue = gestion["privacy.consent"].get_view(
            self.env.ref("privacy_consent.privacy_consent_form_view").id, "form")["arch"]
        self.assertIn('string="Annuler pour erreur"', vue)
        self.assertIn("Elle ne compte plus comme la parole de la personne.", vue)
        recherche = gestion["privacy.consent"].get_view(
            self.env.ref("privacy_consent.privacy_consent_search_view").id, "search")["arch"]
        self.assertIn('string="Annulées"', recherche)
        assistant = gestion["privacy.consent.void.wizard"].get_view(
            self.env.ref("privacy_consent.privacy_consent_void_wizard_form").id, "form")["arch"]
        self.assertIn('string="Ne pas annuler"', assistant)
        self.assertIn("L'annulation ne se défait pas", assistant)


@tagged("post_install", "-at_install", "privacy_consent", "privacy_portal_http")
class TestRelectureRegistreHttp(HttpCase, RelectureFixture):
    """Les mêmes règles, par de vraies requêtes : le portail et la page d'envoi."""

    def setUp(self):
        super().setUp()
        self._build_controle()
        self.portail = self._portail("portail-controle-http@example.invalid")

    def _csrf(self, html):
        m = re.search(r'name="csrf_token"\s+value="([^"]+)"', html) or re.search(
            r'value="([^"]+)"\s+name="csrf_token"', html)
        self.assertTrue(m, "la page doit porter un jeton CSRF")
        return m.group(1)

    def _connecter(self):
        self.authenticate("portail-controle-http@example.invalid", MOT_DE_PASSE)

    def _case_marketing_cochee(self, page):
        return bool(re.search(
            r'name="allow_marketing_email"[^>]*checked|checked[^>]*name="allow_marketing_email"', page))

    # ------------------------------------------------------------------ préférences

    def test_une_fiche_nee_de_l_ancienne_page_montre_ce_qui_est_vrai(self):
        """[S09] La fiche créée par l'ANCIENNE page (marketing : non, sans date) empêchait
        de se désabonner au centre : la case, montrée décochée, ne « changeait » pas."""
        accord = self._marketing(partner=self.portail.partner_id)
        pref = self.Pref.create({"partner_id": self.portail.partner_id.id, "allow_sms": True})
        self.assertFalse(pref.marketing_choice_at or pref.allow_marketing_email, "prérequis")
        self._connecter()
        page = self.url_open("/my/privacy/preferences").text
        self.assertTrue(self._case_marketing_cochee(page), "la case montre l'accord en vigueur")
        self.assertRegex(page, r'name="allow_sms"[^>]*checked|checked[^>]*name="allow_sms"',
                         "le reste de la fiche est montré tel qu'il est")
        pref.invalidate_recordset()
        self.assertFalse(pref.marketing_choice_at or pref.allow_marketing_email,
                         "ouvrir la page n'écrit rien")
        # Enregistrer SANS toucher à la case : aucun choix, rien ne bouge.
        self.url_open("/my/privacy/preferences/save", data={
            "csrf_token": self._csrf(page), "allow_service_email": "on",
            "allow_marketing_email": "on", "allow_sms": "on"})
        pref.invalidate_recordset()
        accord.invalidate_recordset()
        self.assertFalse(pref.marketing_choice_at, "la case laissée telle quelle n'est pas un choix")
        self.assertEqual(accord.status, "granted")
        # Décocher : c'est le choix de la personne.
        self.url_open("/my/privacy/preferences/save", data={
            "csrf_token": self._csrf(page), "allow_service_email": "on"})
        pref.invalidate_recordset()
        accord.invalidate_recordset()
        self.assertEqual(accord.status, "withdrawn",
                         "liste noire %s" % self._noire(self.portail.partner_id.email_normalized).mapped("active"))
        self.assertTrue(pref.marketing_choice_at and not pref.allow_marketing_email)
        self.assertTrue(self._noire(self.portail.partner_id.email_normalized).active)
        preuve = self._retraits(accord)
        self.assertEqual(preuve.access_type, "portal_authenticated")
        self.assertTrue((preuve.session_id or "").startswith("sha256:"))
        self.assertTrue(preuve.ip_address and preuve.consent_snapshot)

    def test_un_compte_portail_ne_desabonne_pas_un_tiers(self):
        """[S07b] Le même constat que S07, par une vraie requête au centre de préférences."""
        consent = self._marketing()
        self.portail.partner_id.email = self.partner.email
        self._connecter()
        page = self.url_open("/my/privacy/preferences").text
        self.url_open("/my/privacy/preferences/save", data={
            "csrf_token": self._csrf(page), "allow_service_email": "on", "do_not_contact": "on"})
        consent.invalidate_recordset()
        self.assertEqual(consent.status, "granted",
                         "motif %r, preuve %r" % (consent.withdrawal_reason,
                                                  self._retraits(consent).mapped("note")))
        self.assertEqual(len(self._a_verifier(consent)), 1)
        self.assertTrue(self._noire().active, "le « ne plus me contacter » du compte est tenu")

    def test_le_centre_servi_sous_un_prefixe_de_langue_compte_aussi(self):
        """[2] Le site sert ses pages sous un préfixe de langue (`/en/...`) : le geste de
        la personne s'y reconnaît pareil (le chemin jugé est celui de la route servie)."""
        prefixe = self._prefixe_de_langue()
        accord = self._marketing(partner=self.portail.partner_id)
        self._connecter()
        page = self.url_open("/my/privacy/preferences").text
        self.assertTrue(self._case_marketing_cochee(page), "prérequis")
        reponse = self.url_open(f"/{prefixe}/my/privacy/preferences/save", data={
            "csrf_token": self._csrf(page), "allow_service_email": "on"})
        self.assertEqual(reponse.status_code, 200)
        accord.invalidate_recordset()
        self.assertEqual(accord.status, "withdrawn")
        preuve = self._retraits(accord)
        self.assertEqual(preuve.access_type, "portal_authenticated")
        self.assertIn("(/my/privacy/preferences/save)", preuve.note)

    def _prefixe_de_langue(self):
        """Le code d'URL d'une langue du site qui n'est pas sa langue par défaut."""
        if "website" not in self.env:
            self.skipTest("le site web n'est pas installé sur cette base")
        site = self.env["website"].search([], order="id", limit=1)
        autres = site.language_ids - site.default_lang_id
        if not autres:
            self.skipTest("le site n'a qu'une langue")
        return autres[0].url_code

    # ------------------------------------------------------------------ mineur

    def _mineur(self, **extra):
        self.portail.partner_id.is_minor_child = True
        tutrice = self.env["res.partner"].create(
            {"name": "Tutrice controle http", "email": "tutrice-http-controle@example.invalid"})
        vals = {"subject_partner_id": self.portail.partner_id.id, "is_minor": True,
                "given_by_partner_ids": [(6, 0, [tutrice.id])],
                "notice_version_id": self.version_courante.id}
        vals.update(extra)
        return self._consent(**vals)

    def test_un_mineur_ne_renouvelle_pas_seul(self):
        """[S10] Renouveler ACCORDE : la route connectée n'avait pas le contrôle."""
        retire = self._mineur(status="withdrawn", granted_at=self.maintenant - timedelta(days=20),
                              withdrawn_at=self.maintenant - timedelta(days=1))
        self._connecter()
        csrf = self._csrf(self.url_open("/my/privacy/preferences").text)
        reponse = self.url_open(f"/my/privacy/consent/{retire.id}/renew",
                                data={"csrf_token": csrf, "notice_read": "on"}, allow_redirects=False)
        retire.invalidate_recordset()
        self.assertFalse(retire.renewed_to_id, "nouveau consentement %s (%s)"
                         % (retire.renewed_to_id.id, retire.renewed_to_id.status))
        self.assertIn("guardian_required", reponse.headers.get("Location", ""))
        page = self.url_open(f"/my/privacy/consent/{retire.id}/renew", allow_redirects=False)
        self.assertIn("guardian_required", page.headers.get("Location", ""), "ni l'écran de confirmation")

    def test_un_mineur_ne_retire_pas_seul(self):
        """[Q3] Le contrôle du mineur sur la route connectée de RETRAIT."""
        accorde = self._mineur(status="granted", granted_at=self.maintenant - timedelta(days=3))
        self._connecter()
        csrf = self._csrf(self.url_open("/my/privacy/preferences").text)
        reponse = self.url_open(f"/my/privacy/consent/{accorde.id}/withdraw",
                                data={"csrf_token": csrf, "withdrawal_reason": "seul"},
                                allow_redirects=False)
        accorde.invalidate_recordset()
        self.assertEqual(accorde.status, "granted")
        self.assertFalse(self._retraits(accorde))
        self.assertIn("guardian_required", reponse.headers.get("Location", ""))

    def test_un_mineur_connecte_ne_repond_pas_par_le_lien_public(self):
        """[S11b] Le lien public (transféré, ou lu dans la boîte du parent), ouvert dans la
        session connectée du mineur : répondre, retirer, renouveler sont refusés."""
        demande = self._mineur(status="pending", requested_at=self.maintenant)
        accorde = self._mineur(status="granted", granted_at=self.maintenant - timedelta(days=3))
        echu = self._mineur(status="expired", granted_at=self.maintenant - timedelta(days=300))
        self._connecter()

        def url(consent):
            return f"/privacy/consent/{consent.id}/{consent.access_token}"

        csrf = self._csrf(self.url_open(url(demande)).text)
        tentatives = (
            (demande, "/respond", {"action": "grant"}, "pending"),
            (accorde, "/withdraw", {"withdrawal_reason": "seul"}, "granted"),
            (echu, "/renew", {"notice_read": "on"}, "expired"),
        )
        for consent, route, donnees, statut in tentatives:
            reponse = self.url_open(url(consent) + route, data=dict(donnees, csrf_token=csrf),
                                    allow_redirects=False)
            consent.invalidate_recordset()
            self.assertEqual(consent.status, statut, route)
            self.assertFalse(consent.renewed_to_id, route)
            self.assertIn("guardian_required", reponse.headers.get("Location", ""), route)
        self.assertFalse(self.Evidence.search([
            ("consent_id", "in", (demande | accorde | echu).ids),
            ("consent_action", "in", ("grant", "withdraw", "renew"))]))
        self.assertRegex(self.url_open(url(demande) + "?error=guardian_required").text,
                         "personne mineure|concerns a minor")
        # Sans session (le parent, par le lien du courriel) : la réponse passe.
        self.logout()
        csrf = self._csrf(self.url_open(url(demande)).text)
        self.url_open(url(demande) + "/respond", data={"csrf_token": csrf, "action": "grant"})
        demande.invalidate_recordset()
        self.assertEqual(demande.status, "granted")

    def test_la_preuve_d_un_retrait_connecte_porte_le_retrait(self):
        """[Q4] Route connectée de retrait : le retrait D'ABORD, la preuve ensuite."""
        accorde = self._marketing(partner=self.portail.partner_id)
        self._connecter()
        csrf = self._csrf(self.url_open("/my/privacy/preferences").text)
        self.url_open(f"/my/privacy/consent/{accorde.id}/withdraw",
                      data={"csrf_token": csrf, "withdrawal_reason": "Je ne veux plus"})
        accorde.invalidate_recordset()
        self.assertEqual(accorde.status, "withdrawn")
        preuve = self._retraits(accorde)
        self.assertEqual(len(preuve), 1)
        instantane = json.loads(preuve.consent_snapshot)
        self.assertEqual(instantane["status"], "withdrawn",
                         "la preuve porte le consentement tel que le retrait l'a laissé")

    # ------------------------------------------------------------------ page d'envoi

    def test_le_lien_de_desabonnement_d_un_envoi_retire_l_accord(self):
        """[2, S40] Le chemin réel : le lien au pied d'un envoi de masse, en visite
        publique. Le retrait a sa preuve, avec ce qui est su de la requête et son
        certificat signé."""
        if "mailing.mailing" not in self.env:
            self.skipTest("l'envoi de masse n'est pas installé sur cette base")
        consent = self._marketing()
        envoi = self.env["mailing.mailing"].create({
            "name": "Infolettre (controle)", "subject": "Infolettre (controle)",
            "mailing_model_id": self.env["ir.model"]._get_id("res.partner"),
            "body_html": "<p>Bonjour</p>"})
        parametres = urlencode({
            "document_id": self.partner.id, "email": self.partner.email,
            "hash_token": envoi._generate_mailing_recipient_token(self.partner.id, self.partner.email)})
        reponse = self.url_open(f"/mailing/{envoi.id}/unsubscribe?{parametres}")
        self.assertEqual(reponse.status_code, 200)
        self.env.invalidate_all()
        self.assertTrue(self._noire().active, "prérequis : la page d'Odoo a mis l'adresse en liste noire")
        self.assertEqual(consent.status, "withdrawn")
        preuve = self._retraits(consent)
        self.assertEqual(len(preuve), 1)
        self.assertEqual(preuve.access_type, "email_link")
        self.assertTrue(preuve.ip_address)
        self.assertTrue((preuve.session_id or "").startswith("sha256:"))
        self.assertEqual(json.loads(preuve.consent_snapshot)["status"], "withdrawn")
        self.assertIn(f"/mailing/{envoi.id}/unsubscribe", preuve.note)
        self.assertNotIn("hash_token", preuve.note, "le jeton de l'envoi n'entre pas dans la preuve")
        self.assertTrue(preuve.attachment_file and preuve.digital_signature,
                        "le certificat signé du retrait")
        pref = self.Pref.search([("partner_id", "=", self.partner.id)])
        self.assertTrue(pref.marketing_choice_at and not pref.allow_marketing_email)
        # Le même lien, servi sous un préfixe de langue du site.
        autre = self.env["res.partner"].create(
            {"name": "Lectrice anglophone", "email": "anglophone-controle@example.invalid"})
        accord = self._marketing(partner=autre)
        parametres = urlencode({
            "document_id": autre.id, "email": autre.email,
            "hash_token": envoi._generate_mailing_recipient_token(autre.id, autre.email)})
        prefixe = self._prefixe_de_langue()
        reponse = self.url_open(f"/{prefixe}/mailing/{envoi.id}/unsubscribe?{parametres}")
        self.assertEqual(reponse.status_code, 200)
        self.env.invalidate_all()
        self.assertEqual(accord.status, "withdrawn")
        self.assertIn(f"(/mailing/{envoi.id}/unsubscribe)", self._retraits(accord).note)

    # ------------------------------------------------------------------ annulation pour erreur

    def test_le_portail_ne_montre_plus_une_entree_annulee(self):
        """[A] Par de vraies requêtes : la liste, la page du consentement, le lien public
        et la case « messages commerciaux » du centre de préférences."""
        consent = self._accorde(subject_partner_id=self.portail.partner_id.id,
                                notice_version_id=self.version_courante.id)
        accord = self._marketing(partner=self.portail.partner_id)
        lien = f"/my/privacy/consent/{consent.id}"
        public = f"/privacy/consent/{consent.id}/{consent.access_token}"
        self._connecter()
        self.assertIn(lien, self.url_open("/my/privacy/consents").text, "prérequis")
        self.assertIn(f"{lien}/withdraw", self.url_open(lien).text, "prérequis")
        self.assertTrue(self._case_marketing_cochee(self.url_open("/my/privacy/preferences").text),
                        "prérequis")
        self.assertIn(f"{public}/withdraw", self.url_open(public).text, "prérequis")
        for entree in (consent, accord):
            entree.with_user(self.gestionnaire)._privacy_void("Consignée sur la mauvaise fiche.")
        self.env.flush_all()
        self.assertNotIn(lien, self.url_open("/my/privacy/consents").text)
        page = self.url_open(lien, allow_redirects=False)
        self.assertIn("/my/privacy/consents", page.headers.get("Location", ""),
                      "la page connectée renvoie à la liste")
        self.assertFalse(self._case_marketing_cochee(self.url_open("/my/privacy/preferences").text),
                         "un accord annulé n'est pas « en vigueur »")
        self.assertNotIn(f"{public}/withdraw", self.url_open(public).text,
                         "le lien public n'ouvre plus le consentement")
