"""Un consentement accordé porte l'échéance de sa finalité, d'où qu'il naisse.

Des accords actifs restaient sans échéance. `action_grant` posait bien l'échéance, mais un
consentement CRÉÉ déjà accordé (la case de la réservation, un pont) ne passait pas par là.
Et l'avis des 30 jours allait à l'auteur de la fiche : souvent le compte public, que
personne ne lit.
"""
from datetime import timedelta

from odoo import fields
from odoo.tests import TransactionCase, tagged

from .test_refusal_closes_link import RefusalFixture

JOURS = 180  # la durée de la finalité d'essai (RefusalFixture)


@tagged("post_install", "-at_install", "privacy_consent")
class TestEcheanceALOctroi(TransactionCase, RefusalFixture):

    def setUp(self):
        super().setUp()
        self._build_fixture()
        self.sans_duree = self.env["privacy.purpose"].create({
            "code": "SANS_DUREE_loi25",
            "name": "Finalité d'essai sans durée",
            "default_validity_days": 0,
            "plain_language_summary": "Sans terme.",
        })

    def _vals(self, **extra):
        vals = {
            "subject_partner_id": self.partner.id,
            "purpose_id": self.purpose.id,
            "notice_id": self.notice.id,
        }
        vals.update(extra)
        return vals

    # --- à la création -----------------------------------------------------------------

    def test_ne_accorde_recoit_l_echeance_de_la_finalite(self):
        accord = fields.Datetime.now().replace(microsecond=0)
        consent = self.Consent.create(self._vals(status="granted", granted_at=accord))
        self.assertEqual(consent.expires_at, accord + timedelta(days=JOURS))

    def test_l_echeance_part_de_la_date_d_accord_pas_d_aujourd_hui(self):
        accord = (fields.Datetime.now() - timedelta(days=100)).replace(microsecond=0)
        consent = self.Consent.create(self._vals(status="granted", granted_at=accord))
        self.assertEqual(consent.expires_at, accord + timedelta(days=JOURS),
                         "un accord saisi après coup compte depuis sa date")

    def test_ne_accorde_sans_date_d_accord_compte_depuis_maintenant(self):
        avant = fields.Datetime.now() - timedelta(seconds=5)
        consent = self.Consent.create(self._vals(status="granted"))
        self.assertTrue(consent.expires_at)
        self.assertGreaterEqual(consent.expires_at, avant + timedelta(days=JOURS))
        self.assertLessEqual(consent.expires_at,
                             fields.Datetime.now() + timedelta(days=JOURS, seconds=5))

    def test_une_echeance_donnee_est_gardee(self):
        voulue = (fields.Datetime.now() + timedelta(days=30)).replace(microsecond=0)
        consent = self.Consent.create(self._vals(
            status="granted", granted_at=fields.Datetime.now(), expires_at=voulue))
        self.assertEqual(consent.expires_at, voulue)

    def test_une_echeance_nommee_vide_reste_vide(self):
        """Qui nomme `expires_at`, même vide, a décidé : c'est ainsi qu'un pont déclare un
        consentement sans terme (le miroir des heures de travail)."""
        consent = self.Consent.create(self._vals(
            status="granted", granted_at=fields.Datetime.now(), expires_at=False))
        self.assertFalse(consent.expires_at)

    def test_finalite_sans_duree_reste_sans_terme(self):
        consent = self.Consent.create({
            "subject_partner_id": self.partner.id, "purpose_id": self.sans_duree.id,
            "status": "granted", "granted_at": fields.Datetime.now()})
        self.assertFalse(consent.expires_at)

    def test_la_finalite_tiree_de_l_avis_donne_aussi_l_echeance(self):
        accord = fields.Datetime.now().replace(microsecond=0)
        consent = self.Consent.create({
            "subject_partner_id": self.partner.id, "notice_id": self.notice.id,
            "status": "granted", "granted_at": accord})
        self.assertEqual(consent.purpose_id, self.purpose)
        self.assertEqual(consent.expires_at, accord + timedelta(days=JOURS))

    def test_un_refus_ou_une_demande_n_ont_pas_d_echeance(self):
        for status in ("draft", "pending", "refused"):
            consent = self.Consent.create(self._vals(status=status))
            self.assertFalse(consent.expires_at, status)
            consent.write({"notes": "une note"})
            self.assertFalse(consent.expires_at, f"{status} : une écriture sans rapport a posé un terme")

    def test_une_date_d_accord_en_chaine_compte_aussi(self):
        """Par RPC, la date arrive en texte."""
        consent = self.Consent.create(self._vals(status="granted", granted_at="2026-11-01 10:00:00"))
        self.assertEqual(consent.expires_at,
                         fields.Datetime.to_datetime("2026-11-01 10:00:00") + timedelta(days=JOURS))

    def test_un_accord_plus_vieux_que_sa_duree_nait_echu(self):
        """Choix assumé : un accord saisi après coup, plus vieux que la durée de sa finalité,
        porte une échéance déjà passée. Il a pris fin, le registre le dit."""
        accord = (fields.Datetime.now() - timedelta(days=JOURS + 40)).replace(microsecond=0)
        consent = self.Consent.create(self._vals(status="granted", granted_at=accord))
        self.assertEqual(consent.expires_at, accord + timedelta(days=JOURS))
        self.assertLess(consent.expires_at, fields.Datetime.now())

    # --- au passage à « accordé » ------------------------------------------------------

    def test_passer_a_accorde_par_ecriture_pose_l_echeance(self):
        consent = self.Consent.create(self._vals(status="pending"))
        accord = (fields.Datetime.now() - timedelta(days=10)).replace(microsecond=0)
        consent.write({"status": "granted", "granted_at": accord})
        self.assertEqual(consent.expires_at, accord + timedelta(days=JOURS),
                         "l'échéance compte depuis la date d'accord écrite")

    def test_finalite_sans_duree_reste_sans_terme_a_l_ecriture(self):
        consent = self.Consent.create({
            "subject_partner_id": self.partner.id, "purpose_id": self.sans_duree.id,
            "status": "pending"})
        consent.write({"status": "granted", "granted_at": fields.Datetime.now()})
        self.assertFalse(consent.expires_at)

    def test_l_octroi_par_le_bouton_ne_change_pas(self):
        consent = self.Consent.create(self._vals(status="pending"))
        consent.action_grant()
        self.assertEqual(consent.status, "granted")
        ecart = consent.expires_at - (consent.granted_at + timedelta(days=JOURS))
        self.assertLess(abs(ecart.total_seconds()), 5)

    def test_une_echeance_ecrite_avec_l_octroi_est_gardee(self):
        consent = self.Consent.create(self._vals(status="pending"))
        voulue = (fields.Datetime.now() + timedelta(days=10)).replace(microsecond=0)
        consent.write({"status": "granted", "granted_at": fields.Datetime.now(),
                       "expires_at": voulue})
        self.assertEqual(consent.expires_at, voulue)

    def test_une_echeance_nommee_vide_avec_l_octroi_reste_vide(self):
        consent = self.Consent.create(self._vals(status="pending"))
        consent.write({"status": "granted", "granted_at": fields.Datetime.now(),
                       "expires_at": False})
        self.assertFalse(consent.expires_at)

    def test_une_autre_ecriture_ne_pose_pas_d_echeance(self):
        """Un vieil accord sans terme n'en reçoit pas un au détour d'une écriture sans
        rapport : le rattrapage est un geste voulu, pas un effet de bord."""
        ancien = self.Consent.create(self._vals(
            status="granted", granted_at=fields.Datetime.now() - timedelta(days=30),
            expires_at=False))
        ancien.write({"notes": "une note"})
        self.assertFalse(ancien.expires_at)

    def test_une_autre_ecriture_ne_deplace_pas_l_echeance(self):
        consent = self.Consent.create(self._vals(status="granted",
                                                 granted_at=fields.Datetime.now()))
        avant = consent.expires_at
        self.assertTrue(avant)
        consent.write({"notes": "une note"})
        self.assertEqual(consent.expires_at, avant)

    def test_reecrire_accorde_sur_un_accord_sans_terme_ne_pose_rien(self):
        """Seul le PASSAGE à « accordé » compte : réécrire le même statut ne décide rien."""
        ancien = self.Consent.create(self._vals(
            status="granted", granted_at=fields.Datetime.now() - timedelta(days=30),
            expires_at=False))
        ancien.write({"status": "granted"})
        self.assertFalse(ancien.expires_at)

    def test_un_accord_expire_puis_reaccorde_recoit_une_echeance_neuve(self):
        vieux = (fields.Datetime.now() - timedelta(days=JOURS + 40)).replace(microsecond=0)
        consent = self.Consent.create(self._vals(status="granted", granted_at=vieux))
        consent.write({"status": "expired"})
        self.assertLess(consent.expires_at, fields.Datetime.now())
        accord = fields.Datetime.now().replace(microsecond=0)
        consent.write({"status": "granted", "granted_at": accord})
        self.assertEqual(consent.expires_at, accord + timedelta(days=JOURS),
                         "le terme passé est resté : l'accord retomberait échu la nuit même")

    def test_un_lot_ne_pose_que_les_echeances_manquantes(self):
        sans = self.Consent.create(self._vals(status="pending"))
        voulue = (fields.Datetime.now() + timedelta(days=10)).replace(microsecond=0)
        avec = self.Consent.create(self._vals(status="pending"))
        avec.write({"expires_at": voulue})
        accord = (fields.Datetime.now() - timedelta(days=3)).replace(microsecond=0)
        (sans | avec).write({"status": "granted", "granted_at": accord})
        self.assertEqual(sans.expires_at, accord + timedelta(days=JOURS))
        self.assertEqual(avec.expires_at, voulue)


@tagged("post_install", "-at_install", "privacy_consent")
class TestAvisAuResponsable(TransactionCase, RefusalFixture):
    """L'avis des 30 jours va à quelqu'un qui peut ouvrir le consentement."""

    def setUp(self):
        super().setUp()
        self._build_fixture()
        self.todo = self.env.ref("mail.mail_activity_data_todo")
        officier = self.env.ref("privacy_consent.group_privacy_officer")
        usager = self.env.ref("privacy_consent.group_privacy_user")
        interne = self.env.ref("base.group_user")
        # Les responsables déjà en base (admin, données de démonstration) fausseraient le choix.
        officier.sudo().write({"users": [(5, 0, 0)]})
        self.env.ref("privacy_consent.group_privacy_manager").sudo().write({"users": [(5, 0, 0)]})
        self.env.company.partner_id.sudo().privacy_officer_partner_id = False
        Users = self.env["res.users"].with_context(no_reset_password=True)
        self.gestionnaire = Users.create({
            "name": "Gestionnaire loi25", "login": "gestionnaire-loi25@example.invalid",
            "groups_id": [(6, 0, [interne.id, self.env.ref(
                "privacy_consent.group_privacy_manager").id])]})
        self.responsable = Users.create({
            "name": "Responsable loi25", "login": "responsable-loi25@example.invalid",
            "groups_id": [(6, 0, [interne.id, officier.id])]})
        self.auteur = Users.create({
            "name": "Autrice loi25", "login": "autrice-loi25@example.invalid",
            "groups_id": [(6, 0, [interne.id, usager.id])]})
        self.sans_droit = Users.create({
            "name": "Sans droit loi25", "login": "sans-droit-loi25@example.invalid",
            "groups_id": [(6, 0, [interne.id])]})
        self.public = self.env.ref("base.public_user")

    def _bientot_echu(self, par):
        """Un accord qui échoit dans 20 jours, écrit sous le compte `par`."""
        consent = self.Consent.with_user(par).sudo().create({
            "subject_partner_id": self.partner.id, "purpose_id": self.purpose.id,
            "notice_id": self.notice.id, "status": "granted",
            "granted_at": fields.Datetime.now() - timedelta(days=160),
            "expires_at": fields.Datetime.now() + timedelta(days=20)})
        self.assertEqual(consent.create_uid, par, "le jeu d'essai n'a pas l'auteur voulu")
        return consent

    def _tache(self, consent):
        return self.env["mail.activity"].search([
            ("res_model", "=", "privacy.consent"), ("res_id", "=", consent.id),
            ("activity_type_id", "=", self.todo.id)])

    def _passer(self):
        self.Consent.cron_check_expiring_consents()
        self.env.flush_all()

    def test_accord_ecrit_par_le_compte_public_va_au_responsable(self):
        consent = self._bientot_echu(self.public)
        self._passer()
        tache = self._tache(consent)
        self.assertEqual(len(tache), 1, "l'accord né d'une page publique n'a pas d'avis")
        self.assertEqual(tache.user_id, self.responsable)

    def test_l_auteur_interne_garde_son_avis(self):
        consent = self._bientot_echu(self.auteur)
        self._passer()
        self.assertEqual(self._tache(consent).user_id, self.auteur)

    def test_un_auteur_sans_droit_sur_le_registre_cede_au_responsable(self):
        consent = self._bientot_echu(self.sans_droit)
        self._passer()
        self.assertEqual(self._tache(consent).user_id, self.responsable)

    def test_un_auteur_archive_cede_au_responsable(self):
        consent = self._bientot_echu(self.auteur)
        self.auteur.active = False
        self._passer()
        self.assertEqual(self._tache(consent).user_id, self.responsable)

    def test_responsable_archive_l_avis_va_a_un_gestionnaire(self):
        self.responsable.active = False
        consent = self._bientot_echu(self.public)
        self._passer()
        self.assertEqual(self._tache(consent).user_id, self.gestionnaire)

    def test_sans_destinataire_l_avis_attend_et_n_est_pas_retenu(self):
        self.responsable.active = False
        self.gestionnaire.active = False
        consent = self._bientot_echu(self.public)
        with self.assertLogs("odoo.addons.privacy_consent.models.privacy_consent", "WARNING"):
            self._passer()
        self.assertFalse(self._tache(consent), "une tâche est née pour un compte que personne ne lit")
        self.assertFalse(consent.expiry_warning_for, "l'avis est retenu sans avoir été donné")
        self.responsable.active = True
        self._passer()
        self.assertEqual(self._tache(consent).user_id, self.responsable)

    def test_entre_deux_responsables_le_choix_est_stable(self):
        second = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Second responsable loi25", "login": "second-loi25@example.invalid",
            "groups_id": [(6, 0, [self.env.ref("base.group_user").id,
                                  self.env.ref("privacy_consent.group_privacy_officer").id])]})
        self.assertLess(self.responsable.id, second.id)
        consent = self._bientot_echu(self.public)
        self._passer()
        self.assertEqual(self._tache(consent).user_id, self.responsable)

    def test_le_responsable_designe_de_la_societe_passe_avant_le_groupe(self):
        designe = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Responsable désignée loi25", "login": "designee-loi25@example.invalid",
            "groups_id": [(6, 0, [self.env.ref("base.group_user").id,
                                  self.env.ref("privacy_consent.group_privacy_user").id])]})
        self.assertLess(self.responsable.id, designe.id)
        consent = self._bientot_echu(self.public)
        de_l_autrice = self._bientot_echu(self.auteur)
        consent.company_id.partner_id.sudo().privacy_officer_partner_id = designe.partner_id.id
        self._passer()
        self.assertEqual(self._tache(consent).user_id, designe)
        self.assertEqual(self._tache(de_l_autrice).user_id, self.auteur,
                         "l'autrice qui peut ouvrir sa fiche passe avant le responsable désigné")

    def test_accord_ecrit_par_un_compte_portail_va_au_responsable(self):
        """Le compte portail de la personne a un droit de lecture sur son consentement : il n'en
        reçoit pas l'avis pour autant, et son accès n'est même pas interrogé."""
        portail = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Sujet du refus", "login": "portail-loi25@example.invalid",
            "partner_id": self.partner.id,
            "groups_id": [(6, 0, [self.env.ref("base.group_portal").id])]})
        consent = self._bientot_echu(portail)
        self._passer()
        self.assertEqual(self._tache(consent).user_id, self.responsable)

    def test_l_avis_ne_depend_pas_des_societes_de_qui_lance_la_tournee(self):
        """Lancée à la main par quelqu'un qui a deux sociétés cochées, la tournée juge l'accès
        du destinataire sur SES sociétés (sinon Odoo refuse : « unauthorized companies »)."""
        autre = self.env["res.company"].create({"name": "Société cochée loi25"})
        consent = self._bientot_echu(self.public)
        self.Consent.with_context(
            allowed_company_ids=[self.env.company.id, autre.id]).cron_check_expiring_consents()
        self.env.flush_all()
        self.assertEqual(self._tache(consent).user_id, self.responsable)

    def test_un_responsable_d_une_autre_societe_ne_recoit_pas_l_avis(self):
        autre = self.env["res.company"].create({"name": "Autre société loi25"})
        consent = self._bientot_echu(self.public)
        consent.sudo().company_id = autre.id
        de_l_autre = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Responsable de l'autre société", "login": "resp-autre-loi25@example.invalid",
            "company_id": autre.id, "company_ids": [(6, 0, [autre.id])],
            "groups_id": [(6, 0, [self.env.ref("base.group_user").id,
                                  self.env.ref("privacy_consent.group_privacy_officer").id])]})
        self.assertLess(self.responsable.id, de_l_autre.id)
        self._passer()
        self.assertEqual(self._tache(consent).user_id, de_l_autre)
