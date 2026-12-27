"""L'état du consentement d'un compte rendu se lit au JOUR de la rencontre."""

import os

from lxml import etree

from unittest.mock import patch

from odoo import fields
from odoo.modules.migration import load_script
from odoo.modules.module import get_module_path
from odoo.tests import TransactionCase, tagged
from odoo.tools.safe_eval import safe_eval

JOUR = "2026-01-15 14:00:00"


@tagged("post_install", "-at_install", "bf_meeting_privacy", "avis")
class TestEtatAuJourDeLaRencontre(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.enregistrement = cls.env.ref("privacy_consent.purpose_recording")
        cls.transcription = cls.env.ref("privacy_consent.purpose_transcription")
        cls.externe = cls.env["res.partner"].create({
            "name": "zz externe avis", "email": "zz-externe-avis@example.invalid",
        })
        cls.autre = cls.env["res.partner"].create({
            "name": "zz autre externe avis", "email": "zz-autre-avis@example.invalid",
        })
        cls.meeting = cls.env["meeting.record"].create({
            "name": "zz rencontre avis",
            "date": JOUR,
            "source_type": "audio",
            "verbatim": "zz : bonjour.",
        })
        cls.env["meeting.attendance"].create({
            "meeting_id": cls.meeting.id, "partner_id": cls.externe.id,
        })

    def _consentement(self, statut, partenaire=None, finalite=None, **dates):
        return self.env["privacy.consent"].sudo().create(dict({
            "subject_partner_id": (partenaire or self.externe).id,
            "purpose_id": (finalite or self.enregistrement).id,
            "company_id": self.meeting.company_id.id,
            "status": statut,
        }, **dates))

    def _etat(self):
        self.meeting.invalidate_recordset()
        return self.meeting.privacy_consent_state

    def test_un_accord_echu_depuis_couvre_toujours_la_rencontre(self):
        self._consentement(
            "expired", granted_at="2025-06-01 12:00:00", expires_at="2026-06-01 12:00:00")
        self.assertEqual(self._etat(), "ok")
        self.assertFalse(self.meeting.privacy_missing_consent_partner_ids)

    def test_un_accord_retire_depuis_couvre_toujours_la_rencontre(self):
        self._consentement(
            "withdrawn", granted_at="2025-06-01 12:00:00", withdrawn_at="2026-03-01 12:00:00")
        self.assertEqual(self._etat(), "ok")
        self.assertFalse(self.meeting.privacy_refused_consent_partner_ids)

    def test_un_refus_en_vigueur_ce_jour_la_s_affiche_comme_un_refus(self):
        self._consentement("refused", refused_at="2026-01-10 09:00:00")
        self.assertEqual(self._etat(), "refused")
        self.assertEqual(self.meeting.privacy_refused_consent_partner_ids, self.externe)
        self.assertFalse(self.meeting.privacy_missing_consent_partner_ids)

    def test_un_retrait_anterieur_a_la_rencontre_est_un_refus(self):
        self._consentement(
            "withdrawn", granted_at="2025-06-01 12:00:00", withdrawn_at="2026-01-05 12:00:00")
        self.assertEqual(self._etat(), "refused")

    def test_un_refus_de_transcription_ce_jour_la_est_un_refus(self):
        self._consentement("granted", granted_at="2025-06-01 12:00:00")
        self._consentement(
            "refused", finalite=self.transcription, refused_at="2026-01-10 09:00:00")
        self.assertEqual(self._etat(), "refused")

    def test_le_jour_est_celui_de_la_societe_pas_celui_d_utc(self):
        """Rencontre le 9 janvier à 21 h à Toronto, donc le 10 à 02 h UTC."""
        self.assertTrue(self.meeting.company_id, "l'essai suppose une société sur le compte rendu")
        self.meeting.sudo().company_id.partner_id.tz = "America/Toronto"
        self.meeting.date = "2026-01-10 02:00:00"
        self._consentement("granted", granted_at="2025-06-01 12:00:00")
        # Le 10 à 01 h, heure de Toronto : c'est le lendemain de la rencontre.
        self._consentement("refused", refused_at="2026-01-10 06:00:00")
        self.assertEqual(self._etat(), "ok", "un refus du lendemain ne refait pas le jour")
        # Le 9 à 23 h, heure de Toronto (le 10 à 04 h UTC) : encore le jour de la rencontre.
        self._consentement(
            "refused", finalite=self.transcription, refused_at="2026-01-10 04:00:00")
        self.assertEqual(self._etat(), "refused")

    def test_les_libelles_se_lisent_en_francais_au_catalogue(self):
        """La source de ce module est en français. Son catalogue `fr_CA` porte
        les mêmes textes : sans lui, la base n'a aucun libellé `fr_CA` (seule
        la langue source en porte un). Le français que la montée a laissé est
        effacé, le catalogue LIVRÉ est rechargé, puis la base est relue."""
        cr = self.env.cr
        cr.execute(
            "UPDATE ir_model_fields f SET field_description = f.field_description - 'fr_CA'"
            " FROM ir_model_data d WHERE d.model = 'ir.model.fields' AND d.res_id = f.id"
            " AND d.module = 'bf_meeting_privacy'")
        cr.execute(
            "UPDATE ir_model_fields_selection s SET name = s.name - 'fr_CA'"
            " FROM ir_model_fields f WHERE f.id = s.field_id"
            " AND f.name = 'privacy_consent_state'")
        compte = (
            "SELECT count(*), count(*) FILTER (WHERE coalesce("
            "f.field_description->>'fr_CA', '') = '') FROM ir_model_fields f"
            " JOIN ir_model_data d ON d.model = 'ir.model.fields' AND d.res_id = f.id"
            " AND d.module = 'bf_meeting_privacy'")
        cr.execute(compte)
        champs, sans = cr.fetchone()
        self.assertTrue(champs)
        self.assertEqual(sans, champs, "l'essai part d'une base sans libellé fr_CA")
        self.env.invalidate_all()
        self.env["ir.module.module"]._load_module_terms(
            ["bf_meeting_privacy"], ["fr_CA"], overwrite=True)
        self.env.invalidate_all()
        self.env.registry.clear_cache()
        cr.execute(compte)
        self.assertEqual(cr.fetchone(), (champs, 0), "chaque champ du module a son libellé fr_CA")
        modele = self.env["meeting.record"].with_context(lang="fr_CA")
        champ = modele._fields["privacy_consent_state"]
        self.assertEqual(
            dict(champ._description_selection(modele.env))["refused"], "Refus en vigueur")
        self.assertEqual(
            champ._description_string(modele.env), "Consentement à l'enregistrement")
        self.assertEqual(
            modele._fields["privacy_refused_consent_partner_ids"]._description_string(modele.env),
            "Refus en vigueur le jour de la rencontre")

    def test_un_refus_de_vive_voix_le_jour_meme_compte(self):
        self._consentement("refused", refused_at="2026-01-15 14:20:00")
        self.assertEqual(self._etat(), "refused")

    def test_un_refus_posterieur_ne_change_pas_le_jour_de_la_rencontre(self):
        self._consentement(
            "withdrawn", granted_at="2025-06-01 12:00:00", withdrawn_at="2026-01-20 12:00:00")
        self._consentement("refused", refused_at="2026-02-01 09:00:00")
        self.assertEqual(self._etat(), "ok")

    def test_un_accord_donne_apres_ne_couvre_pas_la_rencontre(self):
        self._consentement("granted", granted_at="2026-02-01 09:00:00")
        self.assertEqual(self._etat(), "missing")
        self.assertEqual(self.meeting.privacy_missing_consent_partner_ids, self.externe)

    def test_un_accord_echu_avant_la_rencontre_ne_la_couvre_pas(self):
        self._consentement(
            "expired", granted_at="2024-06-01 12:00:00", expires_at="2025-06-01 12:00:00")
        self.assertEqual(self._etat(), "missing")

    def test_le_dernier_mot_du_jour_decide(self):
        self._consentement("refused", refused_at="2025-12-01 09:00:00")
        self._consentement("granted", granted_at="2026-01-10 09:00:00")
        self.assertEqual(self._etat(), "ok")

    def test_un_accord_implicite_pose_au_debut_couvre_la_rencontre(self):
        self._consentement(
            "granted", granted_at=JOUR, informed_at="2026-01-10 09:00:00",
            consent_form="implied", collection_method="notice",
            finalite=self._finalite_implicite())
        self.assertEqual(self._etat(), "ok")

    def _finalite_implicite(self):
        """La finalité `recording` de la base peut exiger un accord exprès : le
        socle refuserait alors un accord implicite. L'essai lève le drapeau."""
        self.enregistrement.sudo().requires_express_opt_in = False
        return self.enregistrement

    def test_chaque_personne_a_son_etat(self):
        self.env["meeting.attendance"].create({
            "meeting_id": self.meeting.id, "partner_id": self.autre.id,
        })
        self._consentement("granted", granted_at="2025-06-01 12:00:00")
        self.assertEqual(self._etat(), "missing")
        self.assertEqual(self.meeting.privacy_missing_consent_partner_ids, self.autre)
        self._consentement("refused", partenaire=self.autre, refused_at="2026-01-10 09:00:00")
        self.assertEqual(self._etat(), "refused")
        self.assertEqual(self.meeting.privacy_refused_consent_partner_ids, self.autre)
        self.assertFalse(self.meeting.privacy_missing_consent_partner_ids)

    # --- Cas limites ----------------------------------------------------

    def _autre_societe(self):
        return self.env["res.company"].sudo().create({"name": "zz autre société avis"})

    def test_un_accord_donne_a_une_autre_societe_ne_couvre_pas_la_rencontre(self):
        """Point 15. Un accord ne couvre que la société à qui il a été donné,
        ou aucune : celui qu'une autre société de la base a reçu ne dit rien
        de nos rencontres."""
        autre = self._autre_societe()
        accord = self._consentement(
            "granted", granted_at="2025-06-01 12:00:00", company_id=autre.id)
        self.assertEqual(self._etat(), "missing")
        self.assertEqual(self.meeting.privacy_missing_consent_partner_ids, self.externe)
        accord.sudo().company_id = False
        self.assertEqual(self._etat(), "ok", "un accord sans société couvre toutes les sociétés")
        accord.sudo().company_id = self.meeting.company_id
        self.assertEqual(self._etat(), "ok")

    def test_un_refus_recu_par_une_autre_societe_est_un_refus(self):
        """Points 9 et 15. Un refus ou un retrait compte d'où qu'il vienne :
        c'est la règle du blocage, et la fiche d'un compte rendu la suit."""
        autre = self._autre_societe()
        self._consentement("granted", granted_at="2025-06-01 12:00:00")
        self._consentement(
            "refused", refused_at="2026-01-10 09:00:00", company_id=autre.id)
        self.assertEqual(self._etat(), "refused")
        self.assertEqual(self.meeting.privacy_refused_consent_partner_ids, self.externe)

    def test_un_retrait_recu_par_une_autre_societe_est_un_refus_mais_son_accord_ne_couvre_pas(self):
        autre = self._autre_societe()
        self._consentement(
            "withdrawn", granted_at="2025-06-01 12:00:00",
            withdrawn_at="2026-01-05 12:00:00", company_id=autre.id)
        self.assertEqual(self._etat(), "refused")
        self.meeting.date = "2025-12-01 14:00:00"
        self.assertEqual(self._etat(), "missing",
                         "avant le retrait, l'accord de l'autre société ne couvrait pas")

    def test_la_lecture_n_ajoute_aucun_contexte(self):
        """Point 4, côté compte rendu, relu avec le registre 6.5.0.
        Archiver n'efface pas un refus : il se lit comme les autres, en contexte
        ordinaire comme quand l'appelant montre les archivés. La lecture n'ajoute
        pourtant AUCUN contexte (c'est `active_test=False` propagé qui avait fait
        diverger la fiche et le contrat) : les archivés sont nommés au domaine."""
        refus = self._consentement("refused", refused_at="2026-01-10 09:00:00")
        self.assertEqual(self._etat(), "refused")
        refus.sudo().write({"active": False})
        self.assertEqual(self._etat(), "refused", "archiver n'efface pas un refus")
        self.meeting.invalidate_recordset()
        self.assertEqual(
            self.meeting.with_context(active_test=False).privacy_consent_state, "refused")
        contextes = []
        classe = type(self.env["privacy.consent"])
        origine = classe.search

        def espion(records, *args, **kwargs):
            contextes.append(dict(records.env.context))
            return origine(records, *args, **kwargs)

        with patch.object(classe, "search", espion):
            etats = self.meeting._privacy_recording_state_on_the_day(refus.subject_partner_id)
        self.assertEqual(etats[refus.subject_partner_id.id], "refused")
        self.assertTrue(contextes, "prérequis : la lecture passe par une recherche")
        self.assertFalse([c for c in contextes if "active_test" in c],
                         "la lecture a ajouté un contexte")

    def test_depend_du_registre_le_dernier_mot_d_aujourd_hui_est_celui_du_socle(self):
        """⚠️ DÉPEND DU REGISTRE. Pour une rencontre tenue maintenant, l'état
        au jour de la rencontre doit être le dernier mot que rend le socle
        (`_privacy_latest_decisions`). Le socle ne sait pas dire le dernier mot
        à une date passée : ce module relit donc l'historique lui-même, en
        contexte ordinaire. Si cet essai rougit après une montée de
        `privacy_consent` (v5 : les archivés lus, les entrées annulées pour
        erreur sautées), c'est que les deux règles ont divergé : il faut alors
        lire le dernier mot « au jour J » par une méthode du socle."""
        self.meeting.date = fields.Datetime.now()
        Consent = self.env["privacy.consent"].sudo()
        cas = (
            ("rien", ()),
            ("accord", (("granted", -30, True),)),
            ("refus", (("refused", -30, True),)),
            ("refus puis accord", (("refused", -30, True), ("granted", -3, True))),
            ("accord puis refus", (("granted", -30, True), ("refused", -3, True))),
            ("refus archivé", (("refused", -30, False),)),
            ("refus puis accord archivé", (("refused", -30, True), ("granted", -3, False))),
            ("accord puis refus archivé", (("granted", -30, True), ("refused", -3, False))),
            # #loi25, registre 6.5.0 : une demande échue sans réponse n'est pas un accord,
            # et une entrée annulée pour erreur n'est la parole de personne.
            ("refus puis demande échue sans réponse",
             (("refused", -30, True), ("expired", -3, True))),
            ("accord puis refus annulé pour erreur",
             (("granted", -30, True), ("refused", -3, True, "annulé"))),
        )
        if "voided_at" not in Consent._fields:
            cas = tuple(c for c in cas if not any(len(ligne) > 3 for ligne in c[1]))
        for rang, (nom, dossier) in enumerate(cas):
            with self.subTest(cas=nom):
                personne = self.env["res.partner"].create({
                    "name": "zz socle %d avis" % rang,
                    "email": "zz-socle-%d-avis@example.invalid" % rang})
                self.meeting.attendance_ids.unlink()
                self.env["meeting.attendance"].create({
                    "meeting_id": self.meeting.id, "partner_id": personne.id})
                for statut, jours, actif, *annule in dossier:
                    quand = fields.Datetime.subtract(fields.Datetime.now(), days=-jours)
                    champ = {"granted": "granted_at", "refused": "refused_at"}.get(statut)
                    consent = self._consentement(
                        statut, partenaire=personne, **({champ: quand} if champ else {}))
                    if not actif:
                        consent.write({"active": False})
                    if annule:
                        consent.write({
                            "voided_at": fields.Datetime.now(),
                            "voided_by_id": self.env.uid,
                            "void_reason": "inscrit par erreur (essai)"})
                mot = Consent._privacy_latest_decisions(personne, self.enregistrement).get(
                    (personne.id, self.enregistrement.id))
                attendu = ("missing" if not mot
                           else "refused" if mot.status in ("refused", "withdrawn") else "ok")
                self.assertEqual(self._etat(), attendu, nom)

    def test_sans_objet_la_liste_des_manquants_ne_s_affiche_pas(self):
        """Point 14. Lu sur la vue telle qu'Odoo la sert, et évalué sur les
        valeurs de la fiche : « Sans objet » ne montre pas de « Sans
        consentement », même quand la liste calculée n'est pas vide."""
        vue = etree.fromstring(self.env["meeting.record"].get_view(view_type="form")["arch"])
        champ = vue.xpath("//field[@name='privacy_missing_consent_partner_ids']")
        self.assertEqual(len(champ), 1)
        condition = champ[0].get("invisible")

        def cachee():
            self.meeting.invalidate_recordset()
            valeurs = self.meeting.read(
                ["privacy_missing_consent_partner_ids", "privacy_consent_state"])[0]
            return bool(safe_eval(condition, dict(valeurs)))

        self.assertEqual(self._etat(), "missing")
        self.assertFalse(cachee(), "une rencontre captée montre qui n'a pas consenti")
        # Saisie à la main, sans transcription : rien n'a été capté.
        self.meeting.write({"source_type": "text", "verbatim": False, "verbatim_html": False})
        self.assertEqual(self._etat(), "na")
        self.assertEqual(self.meeting.privacy_missing_consent_partner_ids, self.externe,
                         "la liste calculée n'est pas vide : c'est la vue qui la cache")
        self.assertTrue(cachee())
        self._consentement("granted", granted_at="2025-06-01 12:00:00")
        self.meeting.write({"source_type": "audio"})
        self.assertEqual(self._etat(), "ok")
        self.assertTrue(cachee(), "personne ne manque : la liste vide reste cachée")

    def test_la_pre_migration_refuse_un_registre_trop_vieux(self):
        """Point 1. Le script `pre` passe sur le registre du banc, et REFUSE
        dès que la méthode requise manque à `privacy.consent`."""
        script = load_script(os.path.join(
            get_module_path("bf_meeting_privacy"), "migrations", "18.0.1.3.0",
            "pre-registre.py"), "zz_bf_meeting_privacy_pre_registre")
        self.assertEqual(script.REQUISES, ("_privacy_decision_date",))
        script.migrate(self.env.cr, "18.0.1.2.0")
        Consent = type(self.env["privacy.consent"])
        porteuses = [(k, vars(k)["_privacy_decision_date"])
                     for k in Consent.__mro__ if "_privacy_decision_date" in vars(k)]
        self.assertTrue(porteuses)
        for classe, _originale in porteuses:
            delattr(classe, "_privacy_decision_date")
        try:
            with self.assertRaises(RuntimeError) as leve:
                script.migrate(self.env.cr, "18.0.1.2.0")
        finally:
            for classe, originale in porteuses:
                setattr(classe, "_privacy_decision_date", originale)
        self.assertIn("_privacy_decision_date", str(leve.exception))
        self.assertIn("bf_meeting_privacy", str(leve.exception))
        script.migrate(self.env.cr, "18.0.1.2.0")
