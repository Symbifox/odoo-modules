"""Le registre ne se réécrit pas, et un retrait a un effet.

Audit Loi 25 du 2026-12-25 :
* A4 : tout usager Vie privée réécrivait un consentement ou une preuve, et un consentement
  expiré se remettait en brouillon puis s'accordait sans la personne ;
* A2 : un retrait n'écrivait que son statut, alors que la page promet l'arrêt du traitement ;
* A11 : la synchronisation entre préférences et liste noire ne s'exécutait jamais, et la
  réparer telle quelle aurait désabonné quiconque avait seulement OUVERT ses préférences ;
* A18 : le compte d'administration passait devant les vrais responsables.

Les essais Odoo tournent en compte système, qui lève les gardes : tout ce qui éprouve une
garde passe donc par `with_user`.
"""
import base64
import json
import re
from contextlib import contextmanager
from datetime import timedelta
from unittest.mock import Mock, patch

from werkzeug.test import EnvironBuilder

from odoo import fields, http
from odoo.exceptions import AccessError, UserError
from odoo.tests import HttpCase, TransactionCase, tagged
from odoo.tools.misc import DotDict

from .test_refusal_closes_link import RefusalFixture

#: Une page d'envoi de masse où la personne se désabonne elle-même, et la page du centre
#: de préférences : deux des chemins de `PERSON_UNSUBSCRIBE_PATHS`.
PAGE_DESABONNEMENT = "/mailing/7/unsubscribe"
PAGE_PREFERENCES = "/my/privacy/preferences/save"
NAVIGATEUR_ESSAI = "Essai-loi25/1.0"


@contextmanager
def requete_simulee(env, page, session=None, ip="198.51.100.7"):
    """Le code appelé dans ce bloc tourne « dans » une requête HTTP arrivée à `page`.

    `session` : le compte connecté, ou rien pour une visite publique. La requête est
    posée sur la pile d'Odoo (`odoo.http.request` la rend), avec la requête telle qu'Odoo
    l'enveloppe en production (`http.HTTPRequest`) : chemin, adresse, navigateur et
    en-têtes s'y lisent pareil. Le navigateur n'est PAS un navigateur connu, comme le
    client de courriel qui poste un désabonnement en un clic. Le certificat PDF n'est pas
    produit ici (il demande un vrai serveur) : les essais HTTP de
    `TestRelectureRegistreHttp` l'éprouvent.
    """
    constructeur = EnvironBuilder(
        path=page, method="POST", base_url="http://127.0.0.1:8069",
        headers={"User-Agent": NAVIGATEUR_ESSAI, "Accept-Language": "fr-CA"},
        environ_base={"REMOTE_ADDR": ip})
    usager = session or env.ref("base.public_user")
    env_requete = env(user=usager)
    fausse = Mock(
        httprequest=http.HTTPRequest(constructeur.get_environ()),
        type="http", params={}, is_frontend=False, website=None,
        session=DotDict(http.get_default_session(), uid=session.id if session else None,
                        sid="sid-essai-loi25", context={"lang": ""}),
        db=env.registry.db_name, env=env_requete, registry=env.registry, cr=env.cr,
        uid=env_requete.uid, context=env_requete.context,
    )
    Preuve = type(env["privacy.consent.evidence"])
    http._request_stack.push(fausse)
    try:
        with patch.object(Preuve, "_generate_signed_certificate", lambda self: None):
            yield fausse
    finally:
        http._request_stack.pop()


class RegistreFixture(RefusalFixture):

    def _build_registre(self):
        self._build_fixture()
        Users = self.env["res.users"].with_context(no_reset_password=True)
        groupe = self.env.ref
        self.usager = Users.create({
            "name": "Usagère Vie privée loi25", "login": "usagere-loi25@example.invalid",
            "email": "usagere-loi25@example.invalid",
            "groups_id": [(6, 0, [groupe("base.group_user").id,
                                  groupe("privacy_consent.group_privacy_user").id])],
        })
        self.gestionnaire = Users.create({
            "name": "Gestionnaire Vie privée loi25", "login": "gestion-loi25@example.invalid",
            "email": "gestion-loi25@example.invalid",
            "groups_id": [(6, 0, [groupe("base.group_user").id,
                                  groupe("privacy_consent.group_privacy_manager").id])],
        })
        self.responsable = Users.create({
            "name": "Responsable Vie privée loi25", "login": "rprp-loi25@example.invalid",
            "email": "rprp-loi25@example.invalid",
            "groups_id": [(6, 0, [groupe("base.group_user").id,
                                  groupe("privacy_consent.group_privacy_officer").id])],
        })
        self.maintenant = fields.Datetime.now().replace(microsecond=0)

    def _consent(self, **extra):
        vals = {
            "subject_partner_id": self.partner.id,
            "purpose_id": self.purpose.id,
            "notice_id": self.notice.id,
        }
        vals.update(extra)
        return self.Consent.create(vals)

    def _accorde(self, **extra):
        vals = {"status": "granted", "granted_at": self.maintenant - timedelta(days=10)}
        vals.update(extra)
        return self._consent(**vals)

    def _liste_noire_par(self, usager):
        """La liste noire telle que l'appelle un module quelconque : en compte système,
        pour la session de `usager`. Hors d'une page où la personne se désabonne, ce
        n'est PAS le geste de la personne."""
        return self.env["mail.blacklist"].with_user(usager).sudo()

    def _desabonne(self, email, session=None, page=PAGE_DESABONNEMENT):
        """La personne se désabonne elle-même : la mise en liste noire arrive par une des
        pages de `PERSON_UNSUBSCRIBE_PATHS`, en visite publique ou sous `session`."""
        usager = session or self.env.ref("base.public_user")
        with requete_simulee(self.env, page, session=session):
            return self._liste_noire_par(usager)._add(email)


@tagged("post_install", "-at_install", "privacy_consent")
class TestRegistreNeSeReecritPas(TransactionCase, RegistreFixture):

    def setUp(self):
        super().setUp()
        self._build_registre()

    # --- les changements de statut -------------------------------------------------------

    def test_un_expire_ne_redevient_pas_brouillon(self):
        consent = self._accorde()
        consent.write({"status": "expired"})
        with self.assertRaises(UserError):
            consent.with_user(self.usager).write({"status": "draft"})
        with self.assertRaises(UserError):
            consent.with_user(self.responsable).write({"status": "draft"})
        self.assertEqual(consent.status, "expired")

    def test_remise_en_brouillon_refusee_pour_un_expire(self):
        consent = self._accorde()
        consent.write({"status": "expired"})
        with self.assertRaises(UserError):
            consent.action_reset_to_draft()
        self.assertEqual(consent.status, "expired",
                         "même le compte système passe par un renouvellement")

    def test_un_expire_ne_se_reaccorde_pas_a_la_main(self):
        consent = self._accorde()
        consent.write({"status": "expired"})
        with self.assertRaises(UserError):
            consent.with_user(self.usager).write(
                {"status": "granted", "granted_at": self.maintenant})
        self.assertEqual(consent.status, "expired")

    def test_un_retire_ne_se_reaccorde_pas_a_la_main(self):
        consent = self._accorde()
        consent.write({"status": "withdrawn", "withdrawn_at": self.maintenant})
        for usager in (self.usager, self.gestionnaire, self.responsable):
            with self.assertRaises(UserError):
                consent.with_user(usager).write({"status": "granted"})
        self.assertEqual(consent.status, "withdrawn")

    def test_un_refus_ne_change_plus_de_statut(self):
        consent = self._consent(status="refused", refused_at=self.maintenant)
        for cible in ("draft", "pending", "granted", "expired", "withdrawn"):
            with self.assertRaises(UserError, msg=cible):
                consent.with_user(self.responsable).write({"status": cible})
        self.assertEqual(consent.status, "refused")

    def test_un_accorde_ne_recule_pas(self):
        consent = self._accorde()
        for cible in ("draft", "pending", "refused"):
            with self.assertRaises(UserError, msg=cible):
                consent.with_user(self.usager).write({"status": cible})
        self.assertEqual(consent.status, "granted")

    def test_les_gestes_permis_restent_permis(self):
        brouillon = self._consent()
        brouillon.with_user(self.usager).write({"status": "pending", "requested_at": self.maintenant})
        brouillon.with_user(self.usager).action_grant()
        self.assertEqual(brouillon.status, "granted")
        refuse = self._consent(status="pending")
        refuse.with_user(self.usager).action_refuse()
        self.assertEqual(refuse.status, "refused")
        retire = self._accorde()
        retire.with_user(self.usager).write({
            "status": "withdrawn", "withdrawn_at": self.maintenant,
            "withdrawal_reason": "Demande au téléphone"})
        self.assertEqual(retire.status, "withdrawn")
        self.assertEqual(retire.withdrawn_at, self.maintenant)

    def test_le_systeme_garde_ses_chemins(self):
        """Le lien du portail, les ponts et les tournées écrivent en compte système."""
        consent = self._accorde()
        consent.write({"status": "expired"})
        consent.sudo().write({"status": "granted", "granted_at": self.maintenant})
        self.assertEqual(consent.status, "granted")

    def test_une_cle_de_contexte_ne_leve_rien(self):
        consent = self._accorde()
        consent.write({"status": "expired"})
        contexte = {"skip_blacklist_sync": True, "privacy_bypass": True, "force": True,
                    "mail_notrack": True, "tracking_disable": True, "install_mode": True}
        with self.assertRaises(UserError):
            consent.with_user(self.usager).with_context(**contexte).write({"status": "draft"})
        with self.assertRaises(UserError):
            consent.with_user(self.usager).with_context(**contexte).write(
                {"granted_at": self.maintenant})

    def test_la_tournee_expire_meme_sous_un_usager_nomme(self):
        consent = self._accorde(expires_at=self.maintenant - timedelta(days=1))
        self.Consent.with_user(self.usager).cron_mark_expired_consents()
        self.assertEqual(consent.status, "expired")

    # --- les faits ------------------------------------------------------------------------

    def test_les_faits_d_un_accord_ne_se_reecrivent_pas(self):
        consent = self._accorde()
        autre = self.partner.copy({"email": "autre-registre@example.invalid"})
        tentatives = [
            {"granted_at": self.maintenant},
            {"expires_at": self.maintenant + timedelta(days=3000)},
            {"expires_at": False},
            {"subject_partner_id": autre.id},
            {"collection_method": "signature"},
            {"consent_form": "implied"},
            {"given_by_partner_ids": [(4, autre.id)]},
            {"notice_version_id": self.version_perimee.id},
        ]
        for vals in tentatives:
            with self.assertRaises(UserError, msg=str(vals)):
                consent.with_user(self.usager).write(vals)
            with self.assertRaises(UserError, msg=str(vals)):
                consent.with_user(self.gestionnaire).write(vals)
        self.assertEqual(consent.granted_at, self.maintenant - timedelta(days=10))
        self.assertEqual(consent.subject_partner_id, self.partner)

    def test_ecrire_la_meme_valeur_n_est_pas_une_reecriture(self):
        consent = self._accorde()
        consent.with_user(self.usager).write({
            "granted_at": fields.Datetime.to_string(consent.granted_at),
            "subject_partner_id": self.partner.id,
            "collection_method": consent.collection_method,
            "consent_form": "express",
            "notes": "Relu avec la cliente.",
        })
        self.assertEqual(consent.notes, "Relu avec la cliente.")

    def test_ce_qui_n_est_pas_un_fait_reste_modifiable(self):
        consent = self._accorde()
        consent.with_user(self.usager).write({"notes": "Note de suivi", "project_id": False})
        self.assertEqual(consent.notes, "Note de suivi")

    def test_un_brouillon_se_corrige_librement(self):
        consent = self._consent()
        autre = self.partner.copy({"email": "autre-brouillon@example.invalid"})
        consent.with_user(self.usager).write(
            {"subject_partner_id": autre.id, "collection_method": "verbal"})
        self.assertEqual(consent.subject_partner_id, autre)

    def test_la_personne_responsable_corrige_et_la_correction_est_consignee(self):
        consent = self._accorde()
        signe_le = self.maintenant - timedelta(days=40)
        avant = len(consent.message_ids)
        consent.with_user(self.responsable).write({"granted_at": signe_le})
        self.assertEqual(consent.granted_at, signe_le)
        nouveaux = consent.message_ids[:len(consent.message_ids) - avant]
        self.assertTrue(
            any(self.responsable.name in (m.body or "") for m in nouveaux),
            "la correction nomme qui l'a faite au fil de la fiche")

    def test_le_retrait_date_le_retrait_sans_etre_une_reecriture(self):
        consent = self._accorde()
        consent.with_user(self.usager).write(
            {"status": "withdrawn", "withdrawn_at": self.maintenant})
        with self.assertRaises(UserError):
            consent.with_user(self.usager).write(
                {"withdrawn_at": self.maintenant - timedelta(days=5)})

    # --- archiver, supprimer --------------------------------------------------------------

    def test_archiver_un_refus_est_reserve_a_la_personne_responsable(self):
        refus = self._consent(status="refused", refused_at=self.maintenant)
        with self.assertRaises(UserError):
            refus.with_user(self.usager).write({"active": False})
        with self.assertRaises(UserError):
            refus.with_user(self.gestionnaire).write({"active": False})
        self.assertTrue(refus.active)
        refus.with_user(self.responsable).write({"active": False})
        self.assertFalse(refus.active)
        with self.assertRaises(UserError):
            refus.with_user(self.usager).write({"active": True})

    def test_un_brouillon_s_archive_librement(self):
        consent = self._consent()
        consent.with_user(self.usager).write({"active": False})
        self.assertFalse(consent.active)

    def test_seul_un_brouillon_se_supprime_a_la_main(self):
        accord = self._accorde()
        envoye = self._consent(status="pending", requested_at=self.maintenant)
        en_attente = self._consent(status="pending")
        for consent in (accord, envoye, en_attente):
            with self.assertRaises(UserError):
                consent.with_user(self.gestionnaire).unlink()
            with self.assertRaises(UserError):
                consent.with_user(self.responsable).unlink()
            self.assertTrue(consent.exists())
        brouillon = self._consent()
        brouillon.with_user(self.gestionnaire).unlink()
        self.assertFalse(brouillon.exists())

    def test_la_destruction_garde_son_chemin(self):
        accord = self._accorde()
        accord.sudo().unlink()
        self.assertFalse(accord.exists())

    # --- la preuve ------------------------------------------------------------------------

    def _preuve(self, consent, **extra):
        vals = {
            "consent_id": consent.id,
            "evidence_type": "pdf_signed",
            "note": "Formulaire signé le 2025-12-17.",
            "collected_at": self.maintenant - timedelta(days=10),
        }
        vals.update(extra)
        # Le chemin réel d'une preuve versée à la main : une usagère ordinaire, pas le
        # compte système (qui levait la garde et masquait le défaut).
        Preuve = self.env["privacy.consent.evidence"]
        return Preuve.browse(Preuve.with_user(self.usager).create(vals).id)

    def test_une_preuve_ne_se_reecrit_pas(self):
        preuve = self._preuve(self._accorde())
        empreinte = preuve.evidence_hash
        tentatives = [
            {"note": "Formulaire signé le 2026-02-01."},
            {"collected_at": self.maintenant},
            {"evidence_type": "document"},
            {"ip_address": "203.0.113.9"},
            {"consent_id": self._accorde().id},
            {"evidence_hash": "0" * 64},
        ]
        for usager in (self.usager, self.gestionnaire, self.responsable):
            for vals in tentatives:
                with self.assertRaises(UserError, msg=str(vals)):
                    preuve.with_user(usager).write(vals)
        with self.assertRaises(UserError):
            preuve.with_user(self.responsable).with_context(
                privacy_bypass=True, force=True, install_mode=True,
                tracking_disable=True).write({"note": "Réécrite sous une clé de contexte."})
        self.assertEqual(preuve.note, "Formulaire signé le 2025-12-17.")
        self.assertEqual(preuve.evidence_hash, empreinte)

    def test_ecrire_la_meme_note_n_est_pas_une_reecriture(self):
        preuve = self._preuve(self._accorde())
        preuve.with_user(self.usager).write({"note": "Formulaire signé le 2025-12-17."})

    def test_joindre_le_formulaire_retrouve_puis_plus_rien(self):
        preuve = self._preuve(self._accorde())
        empreinte = preuve.evidence_hash
        pdf = base64.b64encode(b"%PDF-1.4 formulaire retrouve")
        preuve.with_user(self.usager).write(
            {"attachment_file": pdf, "attachment_filename": "F-02.pdf"})
        self.assertEqual(preuve.attachment_filename, "F-02.pdf")
        self.assertEqual(preuve.evidence_hash, empreinte, "le fichier n'entre pas dans l'empreinte")
        with self.assertRaises(UserError):
            preuve.with_user(self.usager).write(
                {"attachment_file": base64.b64encode(b"%PDF-1.4 un autre")})
        with self.assertRaises(UserError):
            preuve.with_user(self.responsable).write({"attachment_filename": "autre.pdf"})
        with self.assertRaises(UserError):
            preuve.with_user(self.responsable).write({"attachment_file": False})

    def test_une_preuve_ne_se_supprime_pas_a_la_main(self):
        preuve = self._preuve(self._accorde())
        for usager in (self.gestionnaire, self.responsable):
            with self.assertRaises(UserError):
                preuve.with_user(usager).unlink()
        self.assertTrue(preuve.exists())
        preuve.sudo().unlink()
        self.assertFalse(preuve.exists())

    def test_l_empreinte_de_session_ne_garde_pas_l_identifiant(self):
        Evidence = self.env["privacy.consent.evidence"]
        empreinte = Evidence._session_fingerprint("identifiant-de-session-brut")
        self.assertTrue(empreinte.startswith("sha256:"))
        self.assertNotIn("identifiant-de-session-brut", empreinte)
        self.assertEqual(Evidence._session_fingerprint(empreinte), empreinte, "rejouable")
        self.assertFalse(Evidence._session_fingerprint(None))

    # --- le compte portail lit les siens, et eux seuls (A14) ------------------------------

    def test_un_compte_portail_lit_ses_consentements_et_pas_ceux_d_autrui(self):
        """La règle d'accès en base nommait un champ disparu : toute lecture levait."""
        portail = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Portail registre loi25", "login": "portail-reg-loi25@example.invalid",
            "email": "portail-reg-loi25@example.invalid",
            "groups_id": [(6, 0, [self.env.ref("base.group_portal").id])]})
        sien = self._accorde(subject_partner_id=portail.partner_id.id, notes="Note du personnel")
        autre = self._accorde()
        vus = self.Consent.with_user(portail).search([("id", "in", (sien | autre).ids)])
        self.assertEqual(vus, sien)
        self.assertEqual(vus.status, "granted")
        with self.assertRaises(AccessError):
            vus.read(["notes"])
        with self.assertRaises(AccessError):
            autre.with_user(portail).read(["status"])
        self.assertEqual(sien.with_user(self.usager).notes, "Note du personnel")

    # --- qui est avisé (A18) --------------------------------------------------------------

    def test_le_compte_d_administration_passe_apres_les_vrais_membres(self):
        admin = self.env.ref("base.user_admin")
        groupe = self.env.ref("privacy_consent.group_privacy_officer")
        self.assertIn(admin, groupe.users, "prérequis : la donnée de sécurité l'y inscrit")
        self.assertLess(admin.id, self.responsable.id, "prérequis : il serait le premier par numéro")
        self.env.company.partner_id.privacy_officer_partner_id = False
        public = self.env.ref("base.public_user")
        consent = self.Consent.browse(
            self.Consent.with_user(public).sudo().create({
                "subject_partner_id": self.partner.id, "purpose_id": self.purpose.id,
                "notice_id": self.notice.id, "status": "granted"}).id)
        membres = (groupe.users - admin).filtered(lambda u: u.active and not u.share).sorted("id")
        self.assertEqual(consent._expiry_warning_user(), membres[0])
        self.assertNotEqual(consent._expiry_warning_user(), admin)


@tagged("post_install", "-at_install", "privacy_consent")
class TestRetraitQuiPorte(TransactionCase, RegistreFixture):

    def setUp(self):
        super().setUp()
        self._build_registre()
        self.env.company.partner_id.privacy_officer_partner_id = self.responsable.partner_id
        self.marketing = self.env["privacy.purpose"].create({
            "code": "PROMO_loi25", "name": "Messages commerciaux d'essai",
            "context_scope": "marketing", "commercial_messages": True,
            "default_validity_days": 730,
            "plain_language_summary": "Infolettre.",
        })
        self.todo = self.env.ref("mail.mail_activity_data_todo")
        self.Blacklist = self.env["mail.blacklist"].with_context(active_test=False)

    def _activites(self, consent):
        return self.env["mail.activity"].search([
            ("res_model", "=", "privacy.consent"), ("res_id", "=", consent.id),
            ("activity_type_id", "=", self.todo.id)])

    def _marketing(self, partner=None, **extra):
        vals = {
            "subject_partner_id": (partner or self.partner).id,
            "purpose_id": self.marketing.id, "status": "granted",
            "granted_at": self.maintenant - timedelta(days=30),
        }
        vals.update(extra)
        return self.Consent.create(vals)

    def test_un_retrait_cree_une_tache_pour_quelqu_un_qui_peut_agir(self):
        consent = self.Consent.browse(self.Consent.with_user(self.usager).sudo().create({
            "subject_partner_id": self.partner.id, "purpose_id": self.purpose.id,
            "notice_id": self.notice.id, "status": "granted"}).id)
        self.assertFalse(self._activites(consent))
        consent.write({"status": "withdrawn", "withdrawn_at": self.maintenant})
        activite = self._activites(consent)
        self.assertEqual(len(activite), 1)
        self.assertEqual(activite.user_id, self.usager, "l'autrice, qui peut lire la fiche")
        self.assertIn(self.partner.name, activite.note)

    def test_un_retrait_par_le_compte_public_va_a_la_personne_responsable(self):
        public = self.env.ref("base.public_user")
        consent = self.Consent.browse(self.Consent.with_user(public).sudo().create({
            "subject_partner_id": self.partner.id, "purpose_id": self.purpose.id,
            "notice_id": self.notice.id, "status": "granted"}).id)
        consent.write({"status": "withdrawn", "withdrawn_at": self.maintenant})
        activite = self._activites(consent)
        self.assertEqual(len(activite), 1)
        self.assertEqual(activite.user_id, self.responsable)
        self.assertNotEqual(activite.user_id, self.env.ref("base.user_root"))

    def test_un_pont_remplace_le_seul_effet_liste_noire(self):
        """Un pont surcharge `_privacy_withdrawal_blacklist_effects` : son texte entre dans
        la tâche du retrait, et la liste noire n'est pas touchée."""
        from unittest.mock import patch
        consent = self._marketing()
        Classe = type(self.env["privacy.consent"])
        with patch.object(Classe, "_privacy_withdrawal_blacklist_effects",
                          lambda record: ["EFFET-DU-PONT"]):
            consent.write({"status": "withdrawn", "withdrawn_at": self.maintenant})
        self.assertFalse(self.Blacklist.search([("email", "=", self.partner.email_normalized)]),
                         "le pont a remplacé le seul effet liste noire")
        self.assertIn("EFFET-DU-PONT", self._activites(consent).note)

    def test_la_tache_d_un_retrait_public_n_est_pas_creee_par_le_compte_public(self):
        public = self.env.ref("base.public_user")
        consent = self.Consent.create({
            "subject_partner_id": self.partner.id, "purpose_id": self.purpose.id,
            "notice_id": self.notice.id, "status": "granted"})
        consent.with_user(public).sudo().write(
            {"status": "withdrawn", "withdrawn_at": self.maintenant})
        activite = self._activites(consent)
        self.assertEqual(len(activite), 1)
        self.assertNotEqual(activite.create_uid, public)
        self.assertEqual(activite.user_id, self.responsable)

    def test_ni_un_refus_ni_une_expiration_ne_creent_cette_tache(self):
        refuse = self.Consent.create({
            "subject_partner_id": self.partner.id, "purpose_id": self.purpose.id,
            "notice_id": self.notice.id, "status": "pending"})
        refuse.action_refuse()
        echu = self.Consent.create({
            "subject_partner_id": self.partner.id, "purpose_id": self.purpose.id,
            "notice_id": self.notice.id, "status": "granted"})
        echu.write({"status": "expired"})
        self.assertFalse(self._activites(refuse))
        self.assertFalse(self._activites(echu))

    def test_reecrire_retire_ne_recree_pas_la_tache(self):
        consent = self.Consent.create({
            "subject_partner_id": self.partner.id, "purpose_id": self.purpose.id,
            "notice_id": self.notice.id, "status": "granted"})
        consent.write({"status": "withdrawn", "withdrawn_at": self.maintenant})
        consent.write({"status": "withdrawn"})
        self.assertEqual(len(self._activites(consent)), 1)

    def test_retirer_un_accord_marketing_met_l_adresse_en_liste_noire(self):
        consent = self._marketing()
        self.assertFalse(self.Blacklist.search([("email", "=", self.partner.email_normalized)]))
        consent.write({"status": "withdrawn", "withdrawn_at": self.maintenant})
        entree = self.Blacklist.search([("email", "=", self.partner.email_normalized)])
        self.assertTrue(entree and entree.active, "l'outil d'envoi lit cette liste")
        self.assertRegex(self._activites(consent).note.lower(), "added to the mailing|ajoutée à la liste",
                         "la tâche dit ce qui a été fait tout seul")

    def test_un_autre_accord_marketing_tient_l_adresse_hors_de_la_liste_noire(self):
        """La liste noire est globale : elle ferait taire ce que la personne accepte encore,
        et le registre retirerait alors l'autre accord à sa place."""
        infolettre = self._marketing()
        invitations = self._marketing(purpose_id=self.env["privacy.purpose"].create({
            "code": "PROMO_loi25_B", "name": "Invitations d'essai",
            "context_scope": "marketing", "commercial_messages": True,
            "default_validity_days": 730,
            "plain_language_summary": "Invitations.",
        }).id)
        infolettre.write({"status": "withdrawn", "withdrawn_at": self.maintenant})
        self.assertFalse(self.Blacklist.search([("email", "=", self.partner.email_normalized)]))
        self.assertEqual(invitations.status, "granted", "la personne n'a retiré que l'infolettre")
        note = self._activites(infolettre).note.lower()
        self.assertRegex(note, "not put on|pas été mise", "la tâche dit qu'il reste un geste à faire")
        invitations.write({"status": "withdrawn", "withdrawn_at": self.maintenant})
        self.assertTrue(self.Blacklist.search([("email", "=", self.partner.email_normalized)]).active,
                        "au dernier accord retiré, l'adresse ne reçoit plus rien")

    def test_un_temoignage_n_est_pas_un_message_commercial(self):
        """Le contexte « marketing » ne suffit pas : retirer l'accord d'un témoignage ne
        désabonne pas la personne des envois, et un désabonnement ne le retire pas."""
        temoignage = self.env["privacy.purpose"].create({
            "code": "TEMOIGNAGE_loi25", "name": "Témoignage d'essai",
            "context_scope": "marketing", "default_validity_days": 730,
            "plain_language_summary": "Publication d'un témoignage.",
        })
        self.assertFalse(temoignage.commercial_messages, "prérequis : la case est décochée par défaut")
        accord = self._marketing(purpose_id=temoignage.id)
        self._desabonne(self.partner.email)
        self.assertEqual(accord.status, "granted", "un désabonnement ne retire pas un témoignage")
        self._liste_noire_par(self.usager)._remove(self.partner.email)
        accord.write({"status": "withdrawn", "withdrawn_at": self.maintenant})
        self.assertFalse(self.Blacklist.search([("email", "=", self.partner.email_normalized)]).active)
        self.assertNotRegex(self._activites(accord).note.lower(), "blacklist|liste noire",
                            "la tâche ne prétend à aucun effet sur les envois")

    def test_retirer_un_autre_accord_ne_touche_pas_la_liste_noire(self):
        consent = self.Consent.create({
            "subject_partner_id": self.partner.id, "purpose_id": self.purpose.id,
            "notice_id": self.notice.id, "status": "granted"})
        consent.write({"status": "withdrawn", "withdrawn_at": self.maintenant})
        self.assertFalse(self.Blacklist.search([("email", "=", self.partner.email_normalized)]))

    def test_un_desabonnement_retire_l_accord_au_registre(self):
        consent = self._marketing()
        autre = self.Consent.create({
            "subject_partner_id": self.partner.id, "purpose_id": self.purpose.id,
            "notice_id": self.notice.id, "status": "granted"})
        self._desabonne(self.partner.email)
        self.assertEqual(consent.status, "withdrawn")
        self.assertTrue(consent.withdrawn_at)
        preuve = consent.evidence_ids.filtered(
            lambda e: e.evidence_type == "consent_withdrawn")
        self.assertEqual(len(preuve), 1, "le retrait a sa preuve")
        # La preuve dit d'où vient le geste, pas seulement qu'il a eu lieu.
        self.assertEqual(preuve.access_type, "email_link")
        self.assertEqual(preuve.ip_address, "198.51.100.7")
        self.assertIn(PAGE_DESABONNEMENT, preuve.note)
        self.assertEqual(json.loads(preuve.consent_snapshot)["status"], "withdrawn")
        self.assertEqual(autre.status, "granted", "seuls les messages commerciaux sont visés")
        pref = self.env["privacy.contact.preference"].search([("partner_id", "=", self.partner.id)])
        self.assertEqual(len(pref), 1)
        self.assertFalse(pref.allow_marketing_email)
        self.assertTrue(pref.marketing_choice_at, "un désabonnement est un choix, daté")
        self.assertEqual(len(self._activites(consent)), 1)

    def _voisin(self):
        """Un second contact à la MÊME adresse que `self.partner`."""
        return self.env["res.partner"].create({
            "name": "Voisine d'adresse loi25", "email": self.partner.email})

    def test_un_desabonnement_a_une_adresse_partagee_ne_retire_personne(self):
        """Deux personnes, une adresse, chacune son accord : personne ne sait laquelle s'est
        désabonnée. Rien n'est retiré, chaque accord est à vérifier."""
        public = self.env.ref("base.public_user")
        le_mien, le_sien = self._marketing(), self._marketing(partner=self._voisin())
        self._desabonne(self.partner.email)
        for consent in (le_mien, le_sien):
            self.assertEqual(consent.status, "granted")
            a_verifier = self._a_verifier(consent)
            self.assertEqual(len(a_verifier), 1)
            self.assertEqual(a_verifier.user_id, self.responsable)
            self.assertNotEqual(a_verifier.create_uid, public)
            self.assertRegex(a_verifier.note.lower(),
                             "share that address|partagent cette adresse")

    def test_un_voisin_d_adresse_meme_sans_accord_empeche_le_retrait(self):
        """Une société et son contact à la même adresse, un seul détient un accord : en
        visite publique, rien ne dit LEQUEL des deux s'est désabonné. Rien n'est retiré,
        l'accord est à vérifier (règle : une adresse, UNE fiche)."""
        voisin = self._voisin()
        consent = self._marketing()
        self._desabonne(self.partner.email)
        self.assertEqual(consent.status, "granted")
        self.assertEqual(len(self._a_verifier(consent)), 1)
        self.assertFalse(self.env["privacy.contact.preference"].search(
            [("partner_id", "in", (self.partner | voisin).ids)]),
            "aucun choix n'est prêté à l'une ou à l'autre")

    def test_une_seule_fiche_a_l_adresse_le_retrait_porte(self):
        consent = self._marketing()
        self._desabonne(self.partner.email)
        self.assertEqual(consent.status, "withdrawn")
        self.assertFalse(self._a_verifier(consent))

    def test_l_accord_d_un_voisin_d_adresse_tient_l_adresse_hors_de_la_liste_noire(self):
        """La liste noire est par ADRESSE : y mettre celle-ci ferait taire le voisin."""
        le_mien, le_sien = self._marketing(), self._marketing(partner=self._voisin())
        le_mien.write({"status": "withdrawn", "withdrawn_at": self.maintenant})
        self.assertFalse(self.Blacklist.search([("email", "=", self.partner.email_normalized)]))
        self.assertEqual(le_sien.status, "granted")
        self.assertRegex(self._activites(le_mien).note.lower(), "not put on|pas été mise")
        le_sien.write({"status": "withdrawn", "withdrawn_at": self.maintenant})
        self.assertTrue(
            self.Blacklist.search([("email", "=", self.partner.email_normalized)]).active)

    def test_deux_accords_un_desabonnement_et_chaque_tache_dit_juste(self):
        """L'adresse EST en liste noire quand les deux retraits s'écrivent : aucune tâche ne
        doit dire qu'elle n'y a pas été mise."""
        infolettre = self._marketing()
        invitations = self._marketing(purpose_id=self.env["privacy.purpose"].create({
            "code": "PROMO_loi25_C", "name": "Invitations d'essai",
            "context_scope": "marketing", "commercial_messages": True,
            "default_validity_days": 730,
            "plain_language_summary": "Invitations.",
        }).id)
        self._desabonne(self.partner.email)
        for consent in (infolettre, invitations):
            self.assertEqual(consent.status, "withdrawn")
            note = self._activites(consent).note.lower()
            self.assertNotRegex(note, "not put on|pas été mise")
            self.assertRegex(note, "already on the mailing|déjà sur la liste")

    def _a_verifier(self, consent):
        return self._activites(consent).filtered(
            lambda a: re.search("check this consent|vérifier ce consentement", a.summary or ""))

    def test_un_rebond_n_est_pas_un_retrait(self):
        """Le système met une adresse en liste noire après des rebonds : la personne n'a
        rien retiré. Le registre ne bouge pas, quelqu'un est avisé."""
        consent = self._marketing()
        self.assertEqual(self.env.uid, 1, "prérequis : l'essai tourne en compte système")
        self.env["mail.blacklist"]._add(self.partner.email)
        self.assertEqual(consent.status, "granted")
        self.assertFalse(consent.evidence_ids.filtered(
            lambda e: e.evidence_type == "consent_withdrawn"))
        self.assertFalse(self.env["privacy.contact.preference"].search(
            [("partner_id", "=", self.partner.id)]), "aucun choix n'est prêté à la personne")
        self.assertEqual(len(self._a_verifier(consent)), 1)
        self.assertEqual(self._a_verifier(consent).user_id, self.responsable)

    def test_le_personnel_qui_met_en_liste_noire_ne_retire_rien_au_registre(self):
        consent = self._marketing()
        self._liste_noire_par(self.usager)._add(self.partner.email)
        self.assertEqual(consent.status, "granted")
        tache = self._a_verifier(consent)
        self.assertEqual(len(tache), 1)
        self.assertIn(self.usager.name, tache.note, "la tâche nomme qui a mis l'adresse en liste noire")
        self._liste_noire_par(self.usager)._remove(self.partner.email)
        self._liste_noire_par(self.usager)._add(self.partner.email)
        self.assertEqual(len(self._a_verifier(consent)), 1, "une seule tâche tant qu'elle est ouverte")

    def test_un_portail_qui_se_desabonne_retire_son_accord(self):
        """Le centre de préférences tourne pour un compte portail : c'est la personne."""
        portail = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Portail loi25", "login": "portail-loi25@example.invalid",
            "email": "portail-loi25@example.invalid",
            "groups_id": [(6, 0, [self.env.ref("base.group_portal").id])]})
        consent = self._marketing(partner=portail.partner_id)
        self._desabonne(portail.email, session=portail, page=PAGE_PREFERENCES)
        self.assertEqual(consent.status, "withdrawn")

    def test_un_second_desabonnement_compte_aussi(self):
        """L'entrée de liste noire existe déjà, archivée : elle est RÉACTIVÉE, pas créée."""
        self._desabonne(self.partner.email)
        self._liste_noire_par(self.usager)._remove(self.partner.email)
        nouvel_accord = self._marketing()
        self._desabonne(self.partner.email)
        self.assertEqual(nouvel_accord.status, "withdrawn")

    def test_le_souligne_d_une_adresse_n_est_pas_un_joker(self):
        """`a_b@…` ne doit pas emporter `axb@…` (le souligné est un joker pour LIKE)."""
        vise = self.env["res.partner"].create(
            {"name": "Visée", "email": "a_b-loi25@example.invalid"})
        voisine = self.env["res.partner"].create(
            {"name": "Voisine", "email": "axb-loi25@example.invalid"})
        accord_vise = self._marketing(partner=vise)
        accord_voisine = self._marketing(partner=voisine)
        self._desabonne(vise.email)
        self.assertEqual(accord_vise.status, "withdrawn")
        self.assertEqual(accord_voisine.status, "granted")
        self.assertFalse(self.env["privacy.contact.preference"].search(
            [("partner_id", "=", voisine.id)]))

    def test_sortir_de_la_liste_noire_ne_redonne_rien(self):
        consent = self._marketing()
        self._desabonne(self.partner.email)
        self._liste_noire_par(self.usager)._remove(self.partner.email)
        self.assertEqual(consent.status, "withdrawn")
        pref = self.env["privacy.contact.preference"].search([("partner_id", "=", self.partner.id)])
        self.assertFalse(pref.allow_marketing_email,
                         "recevoir de nouveau est un choix de la personne, pas un effet de bord")


@tagged("post_install", "-at_install", "privacy_consent")
class TestPreferencesEtListeNoire(TransactionCase, RegistreFixture):

    def setUp(self):
        super().setUp()
        self._build_registre()
        self.Pref = self.env["privacy.contact.preference"]
        self.Blacklist = self.env["mail.blacklist"].with_context(active_test=False)

    def _noire(self):
        return self.Blacklist.search([("email", "=", self.partner.email_normalized)])

    def test_une_fiche_nue_ne_desabonne_personne(self):
        pref = self.Pref.create({"partner_id": self.partner.id})
        self.assertFalse(pref.allow_marketing_email, "le défaut reste « non »")
        self.assertFalse(pref.marketing_choice_at, "mais personne n'a dit non")
        self.assertFalse(self._noire())

    def test_une_fiche_ancienne_reste_sans_effet_quand_on_y_touche_autre_chose(self):
        pref = self.Pref.create({"partner_id": self.partner.id})
        pref.write({"notes": "Préfère le matin", "allow_marketing_email": False})
        self.assertFalse(pref.marketing_choice_at, "réécrire la même valeur n'est pas un choix")
        self.assertFalse(self._noire())

    def test_dire_non_apres_avoir_dit_oui_met_en_liste_noire(self):
        pref = self.Pref.create({"partner_id": self.partner.id, "allow_marketing_email": True})
        self.assertTrue(pref.marketing_choice_at)
        self.assertFalse(self._noire())
        pref.write({"allow_marketing_email": False})
        self.assertTrue(self._noire().active)

    def test_ne_plus_etre_contacte_met_en_liste_noire(self):
        pref = self.Pref.create({"partner_id": self.partner.id})
        pref.write({"do_not_contact": True})
        self.assertTrue(pref.marketing_choice_at)
        self.assertTrue(self._noire().active)

    def test_redire_oui_sort_de_la_liste_noire(self):
        pref = self.Pref.create({"partner_id": self.partner.id})
        pref.write({"do_not_contact": True})
        pref.write({"do_not_contact": False, "allow_marketing_email": True})
        self.assertFalse(self._noire().active)

    def test_enregistrer_sans_changer_ne_sort_pas_de_la_liste_noire(self):
        """Un « oui » ancien, puis une mise en liste noire par un tiers : réenregistrer la
        fiche telle quelle ne doit pas lever la liste noire."""
        pref = self.Pref.create({"partner_id": self.partner.id, "allow_marketing_email": True})
        self.env["mail.blacklist"]._add(self.partner.email)
        self.assertTrue(self._noire().active)
        pref.write({"allow_marketing_email": True, "do_not_contact": False, "allow_sms": True})
        self.assertTrue(self._noire().active)

    def test_une_ecriture_groupee_ne_resynchronise_que_les_fiches_changees(self):
        """Deux fiches écrites d'un coup, une seule change : l'autre, dont l'adresse a été
        mise en liste noire par un tiers, ne doit pas en sortir (mutant P3)."""
        inchangee = self.Pref.create({"partner_id": self.partner.id, "allow_marketing_email": True})
        self.env["mail.blacklist"]._add(self.partner.email)
        autre = self.env["res.partner"].create({
            "name": "Autre fiche loi25", "email": "autre-fiche-loi25@example.invalid"})
        changee = self.Pref.create({"partner_id": autre.id, "do_not_contact": True})
        self.assertTrue(self.Blacklist.search([("email", "=", autre.email_normalized)]).active)
        (inchangee | changee).write({"allow_marketing_email": True, "do_not_contact": False})
        self.assertFalse(self.Blacklist.search([("email", "=", autre.email_normalized)]).active,
                         "la fiche qui a changé est synchronisée")
        self.assertTrue(self._noire().active, "celle qui n'a pas changé est laissée tranquille")

    def test_la_synchronisation_tourne_vraiment(self):
        """Avant 18.0.6.5.0 elle ne s'exécutait jamais : un jeu vide lu comme « modèle absent »."""
        pref = self.Pref.create({"partner_id": self.partner.id, "allow_marketing_email": True})
        pref.action_opt_out_all()
        self.assertTrue(self._noire().active)



@tagged("post_install", "-at_install", "privacy_consent", "privacy_portal_http")
class TestPortailRegistreHttp(HttpCase, RegistreFixture):

    def setUp(self):
        super().setUp()
        self._build_registre()
        self.Evidence = self.env["privacy.consent.evidence"]
        self.Pref = self.env["privacy.contact.preference"]
        self.Blacklist = self.env["mail.blacklist"].with_context(active_test=False)
        self.portail = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Personne au portail loi25", "login": "portail-http-loi25@example.invalid",
            "email": "portail-http-loi25@example.invalid", "password": "portail-loi25-essai",
            "groups_id": [(6, 0, [self.env.ref("base.group_portal").id])]})
        self.marketing = self.env["privacy.purpose"].create({
            "code": "PROMO_HTTP_loi25", "name": "Messages commerciaux d'essai HTTP",
            "context_scope": "marketing", "commercial_messages": True,
            "default_validity_days": 730,
            "plain_language_summary": "Infolettre.",
        })

    def _csrf(self, html):
        m = re.search(r'name="csrf_token"\s+value="([^"]+)"', html) or re.search(
            r'value="([^"]+)"\s+name="csrf_token"', html)
        self.assertTrue(m, "la page doit porter un jeton CSRF")
        return m.group(1)

    def _demande(self, partner=None, **extra):
        vals = {"status": "pending", "requested_at": self.maintenant}
        if partner:
            vals["subject_partner_id"] = partner.id
        vals.update(extra)
        consent = self._consent(**vals)
        self.assertTrue(consent.access_token, "prérequis : la demande a son jeton")
        return consent

    def _url(self, consent):
        return f"/privacy/consent/{consent.id}/{consent.access_token}"

    def _instantane(self, consent, action):
        preuve = self.Evidence.search(
            [("consent_id", "=", consent.id), ("consent_action", "=", action)])
        self.assertEqual(len(preuve), 1, f"une preuve et une seule pour « {action} »")
        return preuve, json.loads(preuve.consent_snapshot)

    # --- la preuve porte la réponse (A3) --------------------------------------------------

    def test_la_preuve_d_un_accord_porte_l_accord(self):
        consent = self._demande()
        csrf = self._csrf(self.url_open(self._url(consent)).text)
        self.url_open(self._url(consent) + "/respond", data={"csrf_token": csrf, "action": "grant"})
        consent.invalidate_recordset()
        self.assertEqual(consent.status, "granted")
        preuve, instantane = self._instantane(consent, "grant")
        self.assertEqual(instantane["status"], "granted")
        self.assertTrue(instantane["granted_at"], "la preuve dit QUAND l'accord a été donné")
        self.assertTrue((preuve.session_id or "").startswith("sha256:"),
                        "la session n'est gardée qu'en empreinte")

    def test_la_preuve_d_un_refus_porte_le_refus(self):
        consent = self._demande()
        csrf = self._csrf(self.url_open(self._url(consent)).text)
        self.url_open(self._url(consent) + "/respond", data={"csrf_token": csrf, "action": "refuse"})
        consent.invalidate_recordset()
        self.assertEqual(consent.status, "refused")
        self.assertEqual(self._instantane(consent, "refuse")[1]["status"], "refused")

    def test_la_preuve_d_un_retrait_porte_le_retrait(self):
        consent = self._consent(status="granted", granted_at=self.maintenant - timedelta(days=3))
        csrf = self._csrf(self.url_open(self._url(consent)).text)
        self.url_open(self._url(consent) + "/withdraw",
                      data={"csrf_token": csrf, "withdrawal_reason": "Je ne veux plus"})
        consent.invalidate_recordset()
        self.assertEqual(consent.status, "withdrawn")
        self.assertEqual(self._instantane(consent, "withdraw")[1]["status"], "withdrawn")

    def test_une_action_inconnue_n_est_pas_une_reponse(self):
        """Avant 18.0.6.5.0, tout ce qui n'était pas « grant » comptait pour un refus."""
        consent = self._demande()
        csrf = self._csrf(self.url_open(self._url(consent)).text)
        for action in ("", "bidon", "withdraw", "GRANT"):
            self.url_open(self._url(consent) + "/respond", data={"csrf_token": csrf, "action": action})
            consent.invalidate_recordset()
            self.assertEqual(consent.status, "pending", f"action « {action} »")
        self.assertFalse(self.Evidence.search([
            ("consent_id", "=", consent.id), ("consent_action", "in", ("grant", "refuse"))]))

    # --- le mineur ne répond pas seul (B5) ------------------------------------------------

    def test_un_enfant_de_moins_de_quatorze_ans_ne_repond_pas_seul(self):
        self.portail.partner_id.is_minor_child = True
        consent = self._demande(partner=self.portail.partner_id, is_minor=True)
        self.authenticate("portail-http-loi25@example.invalid", "portail-loi25-essai")
        csrf = self._csrf(self.url_open("/my/privacy/preferences").text)
        reponse = self.url_open(f"/my/privacy/consent/{consent.id}/respond",
                                data={"csrf_token": csrf, "action": "grant"},
                                allow_redirects=False)
        self.assertIn("guardian_required", reponse.headers.get("Location", ""))
        consent.invalidate_recordset()
        self.assertEqual(consent.status, "pending")
        self.assertFalse(self.Evidence.search([("consent_id", "=", consent.id),
                                               ("consent_action", "=", "grant")]))

    def test_un_adulte_repond_pour_lui_meme(self):
        consent = self._demande(partner=self.portail.partner_id)
        self.authenticate("portail-http-loi25@example.invalid", "portail-loi25-essai")
        csrf = self._csrf(self.url_open("/my/privacy/preferences").text)
        self.url_open(f"/my/privacy/consent/{consent.id}/respond",
                      data={"csrf_token": csrf, "action": "grant"})
        consent.invalidate_recordset()
        self.assertEqual(consent.status, "granted")
        self.assertEqual(self._instantane(consent, "grant")[1]["status"], "granted")

    # --- le centre de préférences (A11) ---------------------------------------------------

    def _preferences(self):
        return self.Pref.search([("partner_id", "=", self.portail.partner_id.id)])

    def _noire(self):
        return self.Blacklist.search([("email", "=", self.portail.partner_id.email_normalized)])

    def test_ouvrir_ses_preferences_n_ecrit_rien(self):
        self.authenticate("portail-http-loi25@example.invalid", "portail-loi25-essai")
        page = self.url_open("/my/privacy/preferences")
        self.assertEqual(page.status_code, 200)
        self.assertFalse(self._preferences(), "ouvrir la page créait une fiche « marketing : non »")
        self.assertFalse(self._noire())

    def test_une_adresse_en_liste_noire_est_montree_decochee(self):
        self.Consent.create({
            "subject_partner_id": self.portail.partner_id.id, "purpose_id": self.marketing.id,
            "status": "granted", "granted_at": self.maintenant - timedelta(days=30)})
        self.env["mail.blacklist"]._add(self.portail.email)
        self.authenticate("portail-http-loi25@example.invalid", "portail-loi25-essai")
        page = self.url_open("/my/privacy/preferences").text
        self.assertIn('name="allow_marketing_email"', page)
        self.assertNotRegex(
            page, r'name="allow_marketing_email"[^>]*checked|checked[^>]*name="allow_marketing_email"',
            "une adresse en liste noire ne reçoit rien : la case ne peut pas dire oui")

    def test_enregistrer_sans_rien_cocher_ne_desabonne_personne(self):
        self.authenticate("portail-http-loi25@example.invalid", "portail-loi25-essai")
        csrf = self._csrf(self.url_open("/my/privacy/preferences").text)
        self.url_open("/my/privacy/preferences/save",
                      data={"csrf_token": csrf, "allow_service_email": "on"})
        pref = self._preferences()
        self.assertEqual(len(pref), 1)
        self.assertFalse(pref.marketing_choice_at, "la case était déjà décochée : aucun choix")
        self.assertFalse(self._noire())

    def test_decocher_le_marketing_retire_l_accord_au_registre(self):
        accord = self.Consent.create({
            "subject_partner_id": self.portail.partner_id.id, "purpose_id": self.marketing.id,
            "status": "granted", "granted_at": self.maintenant - timedelta(days=30)})
        self.authenticate("portail-http-loi25@example.invalid", "portail-loi25-essai")
        page = self.url_open("/my/privacy/preferences").text
        self.assertRegex(page, r'name="allow_marketing_email"[^>]*checked|checked[^>]*name="allow_marketing_email"',
                         "la case reflète l'accord en vigueur")
        self.url_open("/my/privacy/preferences/save",
                      data={"csrf_token": self._csrf(page), "allow_service_email": "on"})
        pref = self._preferences()
        self.assertFalse(pref.allow_marketing_email)
        self.assertTrue(pref.marketing_choice_at)
        self.assertTrue(self._noire().active)
        accord.invalidate_recordset()
        self.assertEqual(accord.status, "withdrawn", "la personne a décoché elle-même")

