"""Les corrections du mode « avis » : un essai par défaut.

Chaque essai nomme la correction sans laquelle il rougit. La page de refus,
jouée en HTTP, est dans `test_page_refus.py`.
"""

import os
from datetime import timedelta
from unittest.mock import patch

from psycopg2.extras import Json

from odoo import SUPERUSER_ID, fields
from odoo.exceptions import AccessError, UserError
from odoo.modules.migration import load_script
from odoo.modules.module import get_module_path
from odoo.tests.common import new_test_user, tagged

from .common_avis import (
    INV_FR, SALLE, consentement_avis, consentements_de, invite_de, lien_de, mode_avis,
    rencontre_avis,
)
from .test_avis_enregistrement import _Base

SLOT_CLASS = "bf-recording-notice"
JETON = "zzavisabc"


def _texte(instant):
    return fields.Datetime.to_string(instant)


class _SocleRegressions(_Base):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # La personne responsable de la vie privée, DÉSIGNÉE par la société
        # d'essai : la base du banc a ses propres membres du groupe.
        cls.responsable = new_test_user(
            cls.env, login="zz_viepriv_avis", email="zz-viepriv-avis@example.invalid",
            groups="base.group_user,privacy_consent.group_privacy_officer",
            company_id=cls.societe.id, company_ids=[(6, 0, [cls.societe.id])],
            tz="America/Toronto", lang="en_US")
        cls.societe.sudo().partner_id.privacy_officer_partner_id = cls.responsable.partner_id

    def _personne(self, nom, **valeurs):
        return self.env["res.partner"].create(dict({
            "name": "zz %s avis" % nom,
            "email": "zz-%s-avis@example.invalid" % nom.replace(" ", "-"),
            "lang": "fr_CA"}, **valeurs))

    def _lookup(self, usager=None, **criteres):
        return self.Event.with_user(usager or self.garde).bf_recording_block_lookup(**criteres)

    def _taches(self, record):
        return self.env["mail.activity"].sudo().search([
            ("res_model", "=", record._name), ("res_id", "=", record.id)])


# ---------------------------------------------------------------------------
# La pose ÉTEINTE
# ---------------------------------------------------------------------------
@tagged("post_install", "-at_install", "bf_calendar_privacy", "avis")
class TestPoseEteinte(_SocleRegressions):

    def setUp(self):
        super().setUp()
        mode_avis(self, False)

    def test_la_pre_migration_refuse_un_registre_trop_vieux(self):
        """Point 1. Le script `pre` passe sur le registre du banc, et REFUSE
        dès qu'une des méthodes requises manque à `privacy.consent`."""
        script = load_script(os.path.join(
            get_module_path("bf_calendar_privacy"), "migrations", "18.0.1.2.0",
            "pre-registre.py"), "zz_bf_calendar_privacy_pre_registre")
        self.assertIn("_privacy_standing_refusals", script.REQUISES)
        script.migrate(self.env.cr, "18.0.1.1.0")
        Consent = type(self.env["privacy.consent"])
        for nom in script.REQUISES:
            with self.subTest(methode=nom):
                porteuses = [(k, vars(k)[nom]) for k in Consent.__mro__ if nom in vars(k)]
                self.assertTrue(porteuses, "le registre du banc offre %s" % nom)
                for classe, _originale in porteuses:
                    delattr(classe, nom)
                try:
                    self.assertFalse(hasattr(Consent, nom))
                    with self.assertRaises(RuntimeError) as leve:
                        script.migrate(self.env.cr, "18.0.1.1.0")
                finally:
                    for classe, originale in porteuses:
                        setattr(classe, nom, originale)
                self.assertIn(nom, str(leve.exception))
                self.assertIn("privacy_consent", str(leve.exception))
                self.assertIn("bf_calendar_privacy", str(leve.exception))
        script.migrate(self.env.cr, "18.0.1.1.0")

    def test_un_invite_du_portail_ne_lit_pas_le_refus_des_autres(self):
        """Point 2. Les trois champs calculés sont réservés aux usagers
        internes : un compte portail invité à la rencontre ne les lit pas."""
        portail = new_test_user(
            self.env, login="zz_portail_inv_avis", groups="base.group_portal",
            email="zz-portail-inv-avis@example.invalid")
        event = rencontre_avis(self, timedelta(days=3), self.invitee | portail.partner_id)
        consentement_avis(self, self.invitee, "refused", bf_recording_refusal_choice="no_report")
        self.assertTrue(event.with_user(portail).read(["name"]), "il lit sa rencontre")
        for champ in ("bf_recording_blocked", "bf_recording_refusal_details",
                      "bf_recording_banner"):
            with self.subTest(champ=champ), self.assertRaises(AccessError):
                event.with_user(portail).read([champ])
            self.assertEqual(self.Event._fields[champ].groups, "base.group_user")
        self.assertTrue(event.with_user(self.collegue).bf_recording_blocked)

    def test_le_corps_du_bouton_courriel_est_identique_a_l_octet(self):
        """Point 20. En mode hérité, la vue héritée n'ajoute pas un octet au
        corps que `bf_calendar_invite` rend sans elle."""
        event = rencontre_avis(self, timedelta(days=3), self.invitee | self.invite2)
        gabarit = self.env.ref("bf_calendar_invite.mail_template_calendar_invite")
        vue = self.env.ref("bf_calendar_privacy.mail_body_calendar_invite_recording")
        avec = str(gabarit._render_field("body_html", event.ids, compute_lang=True)[event.id])
        vue.sudo().active = False
        self.env.flush_all()
        self.env.registry.clear_cache("templates")
        try:
            sans = str(gabarit._render_field(
                "body_html", event.ids, compute_lang=True)[event.id])
        finally:
            vue.sudo().active = True
            self.env.flush_all()
            self.env.registry.clear_cache("templates")
        self.assertTrue(sans)
        self.assertEqual(avec, sans)
        mode_avis(self)
        allume = str(gabarit._render_field("body_html", event.ids, compute_lang=True)[event.id])
        self.assertIn(SLOT_CLASS, allume, "la vue héritée est bien celle qui porte le bloc")

    def test_le_courriel_d_un_autre_modele_garde_sa_section(self):
        """Point 20 (mutant M04). Un courriel qui n'est pas celui d'une
        rencontre garde son corps, même s'il porte une section du même nom et
        que son `res_id` est aussi l'identifiant d'une rencontre en mode avis."""
        mode_avis(self)
        event = rencontre_avis(self, timedelta(days=3), self.invitee)
        # Une fiche d'un AUTRE modèle qui porte le même identifiant que la
        # rencontre : sans la garde du modèle, le crochet prendrait ce
        # courriel pour celui de la rencontre.
        Etiquette = self.env["res.partner.category"]
        self.assertFalse(Etiquette.browse(event.id).exists())
        self.env.cr.execute(
            "INSERT INTO res_partner_category (id, name, active, create_uid, write_uid,"
            " create_date, write_date) VALUES (%s, %s, true, %s, %s, now(), now())",
            [event.id, Json({"en_US": "zz autre modèle avis"}), self.env.uid, self.env.uid])
        self.assertTrue(Etiquette.browse(event.id).exists())
        corps = ('<p>zz avant</p><section class="%s"><p>ZZ-A-GARDER</p></section>'
                 '<p>zz apres</p>' % SLOT_CLASS)
        for nom, valeurs in (
                ("destinataire en fiche", {"recipient_ids": [(4, self.invitee.id)]}),
                ("adresse brute", {"email_to": "zz-brut-avis@example.invalid"})):
            with self.subTest(cas=nom):
                courriel = self.env["mail.mail"].sudo().create(dict({
                    "subject": "zz autre modèle avis", "body_html": corps,
                    "model": "res.partner.category", "res_id": event.id,
                    "email_from": "zz-essai-avis@example.invalid",
                    "auto_delete": False}, **valeurs))
                with self._espion():
                    courriel.send()
                    partis = [c["body"] for c in self.partis]
                self.assertEqual(len(partis), 1)
                self.assertIn("ZZ-A-GARDER", partis[0])
                self.assertIn("zz avant", partis[0])
                self.assertNotIn(INV_FR, partis[0])
                self.assertNotIn("/calendar/meeting/recording/", partis[0])
        self.assertFalse(invite_de(event, self.invitee).bf_recording_informed_at)

    def test_aucun_lien_signe_ne_reste_en_base(self):
        """Point 12. Le lien de refus part dans le courriel de chacun, et ne se
        lit ni dans le message de la notification ni dans un courriel gardé."""
        mode_avis(self)
        event = rencontre_avis(self, timedelta(days=3), self.invitee | self.invite2)
        reperes = self._inviter_par_le_coeur(event)
        fr = invite_de(event, self.invitee)
        self.assertIn(lien_de(fr), self._pour(self.invitee.email)[0]["body"])
        self.env.flush_all()
        messages = self._depuis(reperes, "mail.message")
        self.assertTrue(messages.filtered(lambda m: SLOT_CLASS in (m.body or "")),
                        "le message garde le bloc, sans lien")
        for invite in event.attendee_ids:
            signature = invite._bf_recording_link_signature()
            self.assertEqual(len(signature), 64)
            self.assertFalse(messages.filtered(lambda m: signature in (m.body or "")))
            self.assertFalse(self._depuis(reperes, "mail.mail").filtered(
                lambda m: signature in (m.body_html or "")))
            self.assertNotIn(signature, str(invite.read()[0]), "aucun champ ne la porte")
        self.assertNotEqual(fr._bf_recording_link_signature(),
                            invite_de(event, self.invite2)._bf_recording_link_signature())


# ---------------------------------------------------------------------------
# Le refus de vive voix
# ---------------------------------------------------------------------------
@tagged("post_install", "-at_install", "bf_calendar_privacy", "avis")
class TestViveVoix(_SocleRegressions):

    def _assistant(self, event, partenaire, usager, **valeurs):
        return self.env["bf.recording.verbal.refusal"].with_user(usager).with_context(
            mail_defer_seconds=0).create(
            dict({"event_id": event.id, "partner_id": partenaire.id}, **valeurs))

    def test_en_mode_herite_l_assistant_refuse(self):
        """Point 3. Le bouton caché ne suffit pas : la règle est au serveur."""
        mode_avis(self, False)
        event = rencontre_avis(self, timedelta(days=1), self.invitee)
        accord = consentement_avis(
            self, self.invitee, "granted", quand=fields.Datetime.now() - timedelta(days=20))
        with self.assertRaises(UserError):
            self._assistant(event, self.invitee, self.organisateur).action_confirm()
        with self.assertRaises(UserError):
            event.with_user(self.organisateur).action_bf_recording_verbal_refusal()
        self.assertEqual(accord.status, "granted")
        self.assertEqual(consentements_de(self, self.invitee), accord)

    def test_seul_qui_etait_a_la_rencontre_consigne(self):
        """Point 3. L'organisateur ou un invité INTERNE de cette rencontre, de
        la société de la rencontre ; un collègue quelconque ne consigne rien
        et ne lit pas la liste des invités."""
        event = rencontre_avis(self, timedelta(days=1), self.invitee)
        accord = consentement_avis(
            self, self.invitee, "granted", quand=fields.Datetime.now() - timedelta(days=20))
        tiers = self._assistant(event, self.invitee, self.collegue)
        self.assertFalse(tiers.guest_partner_ids, "la liste ne se lit pas par l'assistant")
        with self.assertRaises(UserError):
            tiers.action_confirm()
        with self.assertRaises(UserError):
            event.with_user(self.collegue).action_bf_recording_verbal_refusal()
        self.assertEqual(accord.status, "granted", "l'accord exprès n'a pas bougé")
        # Invité interne, mais d'une AUTRE société que celle de la rencontre.
        autre = self.env["res.company"].sudo().create({"name": "zz autre vive voix avis"})
        etranger = new_test_user(
            self.env, login="zz_etranger_avis", email="zz-etranger-avis@example.invalid",
            groups="base.group_user", company_id=autre.id, company_ids=[(6, 0, [autre.id])])
        event.sudo().with_context(no_mail_to_attendees=True).write(
            {"partner_ids": [(4, etranger.partner_id.id)]})
        self.assertFalse(event._bf_recording_heard_by(etranger))
        with self.assertRaises(UserError):
            self._assistant(event, self.invitee, etranger).action_confirm()
        self.assertEqual(accord.status, "granted")
        # L'invité interne de la société, et l'organisateur : oui.
        event.sudo().with_context(no_mail_to_attendees=True).write(
            {"partner_ids": [(4, self.collegue.partner_id.id)]})
        invite_interne = self._assistant(event, self.invitee, self.collegue)
        self.assertEqual(invite_interne.guest_partner_ids, self.invitee)
        invite_interne.action_confirm()
        self.assertEqual(accord.status, "withdrawn")
        self.assertTrue(event.with_user(self.organisateur).action_bf_recording_verbal_refusal())

    def test_la_preuve_nomme_qui_a_entendu_et_la_vie_privee_confirme(self):
        """Point 3. La preuve nomme l'usager qui a entendu le refus, et une
        tâche va à la personne responsable de la vie privée."""
        event = rencontre_avis(
            self, -timedelta(minutes=5), self.invitee | self.collegue.partner_id)
        reperes = self._reperes()
        self._assistant(event, self.invitee, self.collegue, choice="manual_report",
                        note="zz dit en ouverture").action_confirm()
        refus = consentements_de(self, self.invitee)
        self.assertEqual(refus.status, "refused")
        preuve = refus.evidence_ids
        self.assertEqual(preuve.collected_by_user_id, self.collegue)
        self.assertIn(self.collegue.name, preuve.note)
        self.assertIn("de vive voix", preuve.note)
        tache = self._taches(refus)
        self.assertEqual(len(tache), 1)
        self.assertEqual(tache.user_id, self.responsable)
        self.assertEqual(tache.create_uid, self.collegue)
        self.assertEqual(
            tache.summary,
            "Verbal refusal recorded by %s for %s: to confirm" % (
                self.collegue.name, self.invitee.name))
        self.assertIn("Meeting report written by hand", tache.note)
        # La tâche n'écrit à personne d'autre qu'à la personne responsable.
        self.assertFalse(
            (self._depuis(reperes, "mail.notification").res_partner_id
             | self._depuis(reperes, "mail.mail").recipient_ids)
            - self.responsable.partner_id - self.organisateur.partner_id)
        self.assertFalse(any(c.email_to for c in self._depuis(reperes, "mail.mail")))

    def test_les_textes_de_vive_voix_suivent_la_langue_de_qui_les_lit(self):
        """La tâche se lit dans la langue de qui la reçoit, l'erreur dans celle
        de qui consigne : le français vient du catalogue livré."""
        self.responsable.sudo().lang = "fr_CA"
        event = rencontre_avis(
            self, timedelta(days=1), self.invitee | self.collegue.partner_id)
        self._assistant(event, self.invitee, self.collegue).action_confirm()
        tache = self._taches(consentements_de(self, self.invitee))
        self.assertEqual(
            tache.summary,
            "Refus de vive voix consigné par %s pour %s : à confirmer" % (
                self.collegue.name, self.invitee.name))
        self.assertIn("dit de vive voix par", tache.note)
        self.assertNotIn("said aloud", tache.note)
        mode_avis(self, False)
        with self.assertRaises(UserError) as erreur:
            event.with_user(self.organisateur).with_context(
                lang="fr_CA").action_bf_recording_verbal_refusal()
        self.assertIn("Un refus de vive voix ne se consigne que lorsque le mode",
                      erreur.exception.args[0])

    def test_la_tache_ne_va_pas_a_qui_vient_de_consigner(self):
        """La personne responsable qui consigne elle-même n'est choisie que
        s'il n'y a personne d'autre pour confirmer."""
        event = rencontre_avis(
            self, timedelta(days=1), self.invitee | self.responsable.partner_id)
        second = new_test_user(
            self.env, login="zz_viepriv2_avis", email="zz-viepriv2-avis@example.invalid",
            groups="base.group_user,privacy_consent.group_privacy_officer",
            company_id=self.societe.id, company_ids=[(6, 0, [self.societe.id])])
        self._assistant(event, self.invitee, self.responsable).action_confirm()
        tache = self._taches(consentements_de(self, self.invitee))
        self.assertEqual(len(tache), 1)
        self.assertNotEqual(tache.user_id, self.responsable)
        self.assertFalse(tache.user_id.share)
        self.assertTrue(tache.user_id.has_group("privacy_consent.group_privacy_officer")
                        or tache.user_id.has_group("privacy_consent.group_privacy_manager"))
        self.assertTrue(second)

    def test_l_assistant_ne_se_supprime_pas(self):
        """Point 3. Lire, créer, corriger avant de confirmer : rien de plus."""
        event = rencontre_avis(
            self, timedelta(days=1), self.invitee | self.collegue.partner_id)
        assistant = self._assistant(event, self.invitee, self.collegue)
        assistant.write({"note": "zz corrigée"})
        with self.assertRaises(AccessError):
            assistant.unlink()
        acces = self.env.ref("bf_calendar_privacy.access_bf_recording_verbal_refusal")
        self.assertEqual(
            (acces.perm_read, acces.perm_write, acces.perm_create, acces.perm_unlink),
            (True, True, True, False))


# ---------------------------------------------------------------------------
# Le repérage, pour le processeur de rencontres
# ---------------------------------------------------------------------------
@tagged("post_install", "-at_install", "bf_calendar_privacy", "avis")
class TestReperage(_SocleRegressions):

    def _verdicts(self, event, partenaire):
        """Le verdict de la fiche, du contrat par ses trois chemins, et du
        registre lui-même, pour la même rencontre."""
        self.env.invalidate_all()
        finalites = self.finalite | self.finalite_transcription
        par_adresses = self._lookup(
            start=_texte(event.start), stop=_texte(event.stop), emails=[partenaire.email])
        par_salle = self._lookup(talk_token=JETON, start=_texte(event.start))
        self.assertEqual(par_salle["event_id"], event.id)
        self.assertEqual(par_adresses["event_id"], event.id)
        return {
            "registre": bool(self.env["privacy.consent"].sudo()._privacy_standing_refusals(
                partenaire, finalites)),
            "fiche": event.with_user(self.organisateur).bf_recording_blocked,
            "identifiant": self._lookup(event_id=event.id)["blocked"],
            "salle": par_salle["blocked"],
            "adresses": par_adresses["blocked"],
        }

    def test_la_fiche_et_le_contrat_rendent_le_meme_verdict(self):
        """Point 4. Quel que soit le chemin (identifiant, salle, adresses), le
        contrat dit ce que la fiche dit, y compris avec un refus archivé et
        avec un accord archivé : la règle du dernier mot est celle du socle,
        lue sans contexte ajouté."""
        avant = fields.Datetime.now() - timedelta(days=30)
        apres = fields.Datetime.now() - timedelta(days=3)
        cas = (
            ("rien", (), None),
            ("accord", (("granted", avant, True),), False),
            ("refus", (("refused", avant, True),), True),
            ("refus archivé", (("refused", avant, False),), None),
            ("refus puis accord", (("refused", avant, True), ("granted", apres, True)), False),
            ("refus puis accord archivé",
             (("refused", avant, True), ("granted", apres, False)), None),
            ("accord puis refus archivé",
             (("granted", avant, True), ("refused", apres, False)), None),
        )
        for rang, (nom, dossier, attendu) in enumerate(cas):
            with self.subTest(cas=nom):
                personne = self._personne("verdict %d" % rang)
                event = rencontre_avis(
                    self, timedelta(hours=2 + 6 * rang), personne,
                    videocall_location=SALLE)
                for statut, quand, actif in dossier:
                    consent = consentement_avis(self, personne, statut, quand=quand)
                    if not actif:
                        consent.sudo().write({"active": False})
                verdicts = self._verdicts(event, personne)
                self.assertEqual(
                    len(set(verdicts.values())), 1,
                    "%s : les chemins ne s'accordent pas, %s" % (nom, verdicts))
                if attendu is not None:
                    self.assertEqual(verdicts["fiche"], attendu, nom)
                # Lue avec les archivés montrés, la fiche dit encore la même chose
                # que le contrat lu de la même façon.
                self.env.invalidate_all()
                montres = event.with_context(active_test=False)
                self.assertEqual(
                    montres.with_user(self.organisateur).bf_recording_blocked,
                    self.Event.with_user(self.garde).with_context(
                        active_test=False).bf_recording_block_lookup(
                        event_id=event.id)["blocked"])

    def test_le_reperage_ne_pose_aucun_contexte_sur_le_registre(self):
        """Point 4. Le contexte de l'appelant arrive tel quel au registre : le
        repérage n'y ajoute pas `active_test`."""
        event = rencontre_avis(self, timedelta(hours=2), self.invitee)
        vus = []
        Consent = type(self.env["privacy.consent"])
        original = Consent._privacy_standing_refusals

        def espion(modele, partners, purposes, company=None):
            vus.append(dict(modele.env.context))
            return original(modele, partners, purposes, company=company)

        with patch.object(Consent, "_privacy_standing_refusals", espion):
            self._lookup(event_id=event.id)
            self._lookup(event_id=str(event.id))
        self.assertEqual(len(vus), 2)
        for contexte in vus:
            self.assertNotIn("active_test", contexte)

    def test_les_adresses_s_ajoutent_au_verdict_de_la_rencontre(self):
        """Point 7 (i). Rencontre trouvée ET adresses fournies : bloqué si la
        rencontre OU l'une des adresses porte un refus."""
        event = rencontre_avis(self, timedelta(hours=2), self.invite2)
        consentement_avis(self, self.invitee, "refused", bf_recording_refusal_choice="no_report")
        self.assertEqual(self._lookup(event_id=event.id)["reason"], "no_refusal")
        reponse = self._lookup(event_id=event.id, emails=[self.invitee.email])
        self.assertTrue(reponse["blocked"])
        self.assertEqual(reponse["event_id"], event.id)
        self.assertEqual(reponse["reason"], "refusal_by_email")
        self.assertEqual([l["partner_id"] for l in reponse["refusals"]], [self.invitee.id])
        self.assertEqual(sorted(reponse), ["blocked", "event_id", "reason", "refusals"])
        sans = self._lookup(event_id=event.id, emails=["zz-personne-avis@example.invalid"])
        self.assertEqual((sans["blocked"], sans["reason"]), (False, "no_refusal"))
        # La rencontre bloque déjà : sa raison reste la sienne, les lignes s'ajoutent.
        consentement_avis(self, self.invite2, "refused")
        deux = self._lookup(event_id=event.id, emails=[self.invitee.email])
        self.assertEqual(deux["reason"], "refusal")
        self.assertEqual({l["partner_id"] for l in deux["refusals"]},
                         {self.invitee.id, self.invite2.id})

    def test_la_fenetre_de_l_appel_a_ses_bornes(self):
        """Point 7 (ii). Un appel ouvert jusqu'à 60 minutes avant le début, ou
        jusqu'à 120 minutes après la fin, trouve la rencontre ; une minute de
        plus, non."""
        event = rencontre_avis(self, timedelta(days=2), self.invitee, videocall_location=SALLE)
        consentement_avis(self, self.invitee, "refused")
        for nom, instant, trouve in (
                ("60 min avant", event.start - timedelta(minutes=60), True),
                ("61 min avant", event.start - timedelta(minutes=61), False),
                ("120 min après", event.stop + timedelta(minutes=120), True),
                ("121 min après", event.stop + timedelta(minutes=121), False)):
            for cle in ("start", "stop"):
                with self.subTest(borne=nom, donne=cle):
                    reponse = self._lookup(talk_token=JETON, **{cle: _texte(instant)})
                    self.assertEqual(reponse["event_id"], event.id if trouve else False)
                    self.assertEqual(reponse["reason"], "refusal" if trouve else "no_event")
            with self.subTest(borne=nom, donne="adresses"):
                par_adresses = self._lookup(
                    start=_texte(instant), stop=_texte(instant),
                    emails=[self.invite2.email, self.invitee.email])
                self.assertEqual(par_adresses["event_id"], event.id if trouve else False)

    def test_une_salle_reutilisee_rend_la_rencontre_de_l_heure(self):
        """Point 7 (iii). Avec une heure : la rencontre que l'appel recouvre le
        plus, puis celle dont le début est le plus proche."""
        debut = timedelta(days=2)
        refusee = rencontre_avis(self, debut, self.invitee, videocall_location=SALLE)
        suivante = rencontre_avis(
            self, debut + timedelta(hours=1), self.invite2, videocall_location=SALLE)
        consentement_avis(self, self.invitee, "refused")
        en_avance = self._lookup(
            talk_token=JETON, start=_texte(suivante.start - timedelta(minutes=2)),
            stop=_texte(suivante.stop))
        self.assertEqual(en_avance["event_id"], suivante.id)
        self.assertFalse(en_avance["blocked"])
        debut_seul = self._lookup(
            talk_token=JETON, start=_texte(refusee.start + timedelta(minutes=5)))
        self.assertEqual(debut_seul["event_id"], refusee.id)
        self.assertTrue(debut_seul["blocked"])
        pres_de_la_suivante = self._lookup(
            talk_token=JETON, start=_texte(suivante.start - timedelta(minutes=5)))
        self.assertEqual(pres_de_la_suivante["event_id"], suivante.id)

    def test_une_salle_sans_heure_bloque_des_qu_une_candidate_refuse(self):
        """Point 7 (iii). Sans heure, toutes les rencontres de la salle des 24
        heures autour de maintenant répondent : bloqué dès qu'UNE refuse."""
        proche = rencontre_avis(
            self, timedelta(hours=3), self.invite2, videocall_location=SALLE)
        refusee = rencontre_avis(
            self, timedelta(hours=20), self.invitee, videocall_location=SALLE)
        self.assertEqual(self._lookup(talk_token=JETON)["event_id"], proche.id)
        consentement_avis(self, self.invitee, "refused")
        reponse = self._lookup(talk_token=JETON)
        self.assertTrue(reponse["blocked"])
        self.assertEqual(reponse["event_id"], refusee.id)
        self.assertEqual(reponse["reason"], "refusal")
        # Hors des 24 heures, la rencontre refusée ne répond plus.
        refusee.sudo().write({
            "start": refusee.start + timedelta(hours=6),
            "stop": refusee.stop + timedelta(hours=6)})
        apres = self._lookup(talk_token=JETON)
        self.assertEqual((apres["event_id"], apres["blocked"]), (proche.id, False))
        proche.sudo().write({
            "start": proche.start + timedelta(days=3), "stop": proche.stop + timedelta(days=3)})
        self.assertEqual(self._lookup(talk_token=JETON), {
            "blocked": False, "event_id": False, "refusals": [], "reason": "no_event"})

    def test_sans_rencontre_une_adresse_interne_ne_verifie_rien(self):
        """Complément au point 7. Rencontre introuvable : les adresses des
        usagers internes sont écartées. S'il ne reste rien, la réponse est
        `no_event` (rien n'a été vérifié sur une personne externe), jamais
        `no_refusal_by_email`."""
        consentement_avis(self, self.invitee, "refused", bf_recording_refusal_choice="no_report")
        consentement_avis(self, self.collegue.partner_id, "refused")
        rien = {"blocked": False, "event_id": False, "refusals": [], "reason": "no_event"}
        permis = {"blocked": False, "event_id": False, "refusals": [],
                  "reason": "no_refusal_by_email"}
        loin = fields.Datetime.now() + timedelta(days=400)
        parti = new_test_user(
            self.env, login="zz_parti_rpc_avis", groups="base.group_user",
            email="zz-parti-rpc-avis@example.invalid")
        parti.sudo().active = False
        for nom, adresses, attendu in (
                ("une seule adresse interne", [self.organisateur.email], rien),
                ("deux internes, une en majuscules",
                 [self.organisateur.email, self.collegue.email.upper()], rien),
                ("un collègue parti", [parti.email], rien),
                ("une externe inconnue d'Odoo", ["zz-inconnue-avis@example.invalid"], permis),
                ("une interne et une externe inconnue",
                 [self.organisateur.email, "zz-inconnue-avis@example.invalid"], permis),
                ("une externe connue sans refus", [self.invite2.email], permis)):
            with self.subTest(cas=nom):
                self.assertEqual(self._lookup(emails=adresses), attendu)
                self.assertEqual(
                    self._lookup(start=_texte(loin), stop=_texte(loin + timedelta(hours=1)),
                                 emails=adresses), attendu)
        # Une externe qui a refusé, écrite avec une autre casse.
        refus = self._lookup(emails=[self.invitee.email.upper(), self.organisateur.email])
        self.assertEqual(
            (refus["blocked"], refus["event_id"], refus["reason"]),
            (True, False, "refusal_by_email"))
        self.assertEqual([l["partner_id"] for l in refus["refusals"]], [self.invitee.id])
        # Rencontre trouvée : l'adresse d'un collègue qui « refuse » n'ajoute rien.
        event = rencontre_avis(self, timedelta(hours=2), self.invite2 | self.collegue.partner_id)
        trouvee = self._lookup(event_id=event.id, emails=[self.collegue.email])
        self.assertEqual((trouvee["blocked"], trouvee["reason"]), (False, "no_refusal"))
        par_l_heure = self._lookup(
            start=_texte(event.start), stop=_texte(event.stop), emails=[self.collegue.email])
        self.assertEqual(
            (par_l_heure["event_id"], par_l_heure["reason"]), (event.id, "no_refusal"),
            "l'adresse d'un collègue sert à trouver la rencontre, pas à la juger")

    def test_rien_trouve_n_est_jamais_pas_de_refus(self):
        """Point 7 (iv). `no_event` reste une réponse à part."""
        rencontre_avis(self, timedelta(days=2), self.invitee, videocall_location=SALLE)
        consentement_avis(self, self.invitee, "refused")
        for criteres in (
                {}, {"event_id": 0}, {"event_id": "zz"}, {"talk_token": "zzinconnueavis"},
                {"talk_token": JETON,
                 "start": _texte(fields.Datetime.now() + timedelta(days=40))},
                {"start": _texte(fields.Datetime.now())}):
            with self.subTest(criteres=criteres):
                self.assertEqual(self._lookup(**criteres), {
                    "blocked": False, "event_id": False, "refusals": [],
                    "reason": "no_event"})
        self.assertEqual(
            self._lookup(emails=[self.invite2.email])["reason"], "no_refusal_by_email")
        self.assertEqual(
            self._lookup(emails=[self.invitee.email])["reason"], "refusal_by_email")

    def test_le_detail_est_reserve_au_garde_et_a_la_vie_privee(self):
        """Point 13. Un usager interne quelconque reçoit `blocked` et `reason`
        pour une rencontre qu'il peut lire, jamais les noms ; l'interrogation
        par adresses lui est refusée."""
        event = rencontre_avis(self, timedelta(hours=2), self.invitee)
        consentement_avis(self, self.invitee, "refused", bf_recording_refusal_choice="no_report")
        attendu = {"blocked": True, "event_id": event.id, "refusals": [], "reason": "refusal"}
        self.assertEqual(self._lookup(self.collegue, event_id=event.id), attendu)
        for usager in (self.garde, self.responsable):
            with self.subTest(usager=usager.login):
                detail = self._lookup(usager, event_id=event.id)
                self.assertEqual(
                    [l["name"] for l in detail["refusals"]], [self.invitee.name])
                self.assertEqual(
                    self._lookup(usager, emails=[self.invitee.email])["reason"],
                    "refusal_by_email")
        for criteres in ({"emails": [self.invitee.email]},
                         {"event_id": event.id, "emails": self.invitee.email}):
            with self.subTest(criteres=criteres), self.assertRaises(AccessError):
                self._lookup(self.collegue, **criteres)
        # Le groupe du garde est VIDE à la pose : y mettre le compte du
        # processeur est un geste de pose.
        groupe = self.env.ref("bf_calendar_privacy.group_recording_guard")
        self.assertEqual(groupe.users, self.garde)
        self.assertFalse(groupe.implied_ids)

    def test_sans_le_detail_il_faut_pouvoir_lire_la_rencontre(self):
        """Point 13. `check_access` : la réponse sans noms ne va qu'à qui peut
        lire la rencontre."""
        event = rencontre_avis(
            self, timedelta(hours=2), self.invitee, name="zz réservée avis",
            videocall_location=SALLE)
        consentement_avis(self, self.invitee, "refused")
        self.env["ir.rule"].sudo().create({
            "name": "zz essai avis : rencontre réservée",
            "model_id": self.env.ref("calendar.model_calendar_event").id,
            "domain_force": "[('name', '!=', 'zz réservée avis')]",
        })
        self.env.invalidate_all()
        for criteres in ({"event_id": event.id}, {"talk_token": JETON},
                         {"talk_token": JETON, "start": _texte(event.start)}):
            with self.subTest(criteres=criteres), self.assertRaises(AccessError):
                self._lookup(self.collegue, **criteres)
        self.assertTrue(self._lookup(self.garde, event_id=event.id)["blocked"])


# ---------------------------------------------------------------------------
# Qui bloque, et qui n'a pas d'accord implicite
# ---------------------------------------------------------------------------
@tagged("post_install", "-at_install", "bf_calendar_privacy", "avis")
class TestBlocageAvis(_SocleRegressions):

    def _cron(self):
        return self.Event._cron_bf_recording_implied_consents()

    def test_deux_fiches_pour_la_meme_adresse_sont_une_personne(self):
        """Point 8. Le refus porté par une autre fiche de la même adresse,
        archivée ou non, bloque et écarte l'accord implicite."""
        for archive in (False, True):
            with self.subTest(jumelle_archivee=archive):
                invitee = self._personne("jumelle %s" % archive)
                jumelle = self.env["res.partner"].create({
                    "name": "zz autre fiche avis",
                    "email": '"ZZ" <%s>' % invitee.email.upper()})
                self.assertEqual(jumelle.email_normalized, invitee.email_normalized)
                consentement_avis(self, jumelle, "refused",
                                   bf_recording_refusal_choice="manual_report")
                if archive:
                    jumelle.active = False
                event = rencontre_avis(self, -timedelta(minutes=30), invitee)
                self._informer(event, invitee)
                etat = event._bf_recording_block_state()
                self.assertTrue(etat["blocked"])
                self.assertEqual(etat["refusals"][0]["partner_id"], invitee.id)
                self.assertEqual(etat["refusals"][0]["choice"], "manual_report")
                self.assertFalse(invite_de(event, invitee)._bf_recording_settle())
                self.assertFalse(consentements_de(self, invitee))
                par_adresse = self._lookup(emails=[invitee.email])
                self.assertEqual(par_adresse["reason"], "refusal_by_email")
                self.assertEqual(len(par_adresse["refusals"]), 1, "une ligne par adresse")

    def test_la_regle_de_societe_du_blocage_tient_dans_une_methode(self):
        """Point 9. Le blocage lit toutes les sociétés ; l'accord implicite
        reste celui de la société de l'organisateur. Rétrécir la portée dans
        `_bf_recording_blocking_scope` suffit à changer la règle."""
        autre = self.env["res.company"].sudo().create({"name": "zz autre portée avis"})
        event = rencontre_avis(self, -timedelta(minutes=30), self.invitee | self.invite2)
        self._informer(event, self.invitee)
        self._informer(event, self.invite2)
        consentement_avis(self, self.invitee, "refused", company_id=autre.id)
        self.assertEqual(
            [l["partner_id"] for l in event._bf_recording_block_state()["refusals"]],
            [self.invitee.id])
        finalites, societe = self.Event._bf_recording_blocking_scope()
        self.assertFalse(societe, "aucune société : le socle lit tout le registre")
        self.assertIn(self.finalite, finalites)
        self.assertIn(self.finalite_transcription, finalites)
        Event = type(self.Event)
        with patch.object(Event, "_bf_recording_blocking_scope",
                          lambda modele: (self.finalite, self.societe)):
            self.assertFalse(event._bf_recording_block_state()["blocked"])
        self._cron()
        self.assertFalse(consentements_de(self, self.invitee).filtered(
            lambda c: c.status == "granted"), "aucun accord implicite par-dessus ce refus")
        implicite = consentements_de(self, self.invite2)
        self.assertEqual(implicite.company_id, self.societe)

    def test_un_refus_propre_a_la_rencontre_bloque_sans_toucher_au_dossier(self):
        """Point 5, côté agenda. La marque sur l'invité bloque CETTE rencontre,
        le contrat répond `refusal`, l'accord exprès reste, une tâche va à
        l'organisateur, et aucun accord implicite n'est consigné."""
        accord = consentement_avis(
            self, self.invitee, "granted", quand=fields.Datetime.now() - timedelta(days=20))
        event = rencontre_avis(self, timedelta(hours=2), self.invitee | self.invite2)
        autre = rencontre_avis(self, timedelta(hours=5), self.invitee)
        invite = invite_de(event, self.invitee)
        reperes = self._reperes()
        event.with_context(mail_defer_seconds=0)._bf_recording_meeting_refusal(
            invite, "no_report", "zz preuve avis")
        self.assertEqual(accord.status, "granted", "le dossier de la personne n'est pas touché")
        self.assertEqual(consentements_de(self, self.invitee), accord)
        self.assertEqual(invite.bf_recording_meeting_refusal_choice, "no_report")
        self.assertEqual(invite.bf_recording_meeting_refusal_proof, "zz preuve avis")
        reponse = self._lookup(event_id=event.id)
        self.assertEqual((reponse["blocked"], reponse["reason"]), (True, "refusal"))
        self.assertEqual(reponse["refusals"], [{
            "partner_id": self.invitee.id, "name": self.invitee.name, "choice": "no_report",
            "date": _texte(invite.bf_recording_meeting_refusal_at)}])
        self.env.invalidate_all()
        self.assertTrue(event.with_user(self.organisateur).bf_recording_blocked)
        self.assertIn("this meeting only", event.with_user(self.organisateur).bf_recording_banner)
        self.assertFalse(autre._bf_recording_block_state()["blocked"],
                         "une autre rencontre de la personne n'est pas bloquée")
        self.assertFalse(self._taches(self.invite2))
        tache = self._taches(self.invitee)
        self.assertEqual(len(tache), 1)
        self.assertEqual(tache.user_id, self.organisateur)
        self.assertIn(self.invitee.name, tache.summary)
        self.assertIn(event.name, tache.note, "la tâche nomme la rencontre")
        avis = self._depuis(reperes, "mail.message").filtered(
            lambda m: m.model == "calendar.event" and m.res_id == event.id
            and m.message_type == "user_notification")
        self.assertTrue(avis)
        self.assertFalse(avis.partner_ids - self.organisateur.partner_id)
        # Informée, puis la rencontre commence : pas d'accord implicite.
        self._informer(event, self.invitee, quand=fields.Datetime.now() - timedelta(days=1))
        event.sudo().write({"start": fields.Datetime.now() - timedelta(minutes=10)})
        self.assertFalse(invite._bf_recording_settle())
        self.assertTrue(invite.bf_recording_settled_at)
        self.assertEqual(consentements_de(self, self.invitee), accord)

    def test_aucun_accord_implicite_pour_un_mineur_de_moins_de_14_ans(self):
        """Point 11 (a). Ni au nom de l'enfant, ni par un tuteur que personne
        n'a informé ; la fiche dit de qui le consentement est requis."""
        tuteur = self._personne("tuteur")
        self.invitee.sudo().write({
            "is_minor_child": True, "legal_guardian_ids": [(6, 0, tuteur.ids)]})
        event = rencontre_avis(self, -timedelta(minutes=10), self.invitee | self.invite2)
        self._informer(event, self.invitee)
        self._informer(event, self.invite2)
        self.assertEqual(self._cron(), 1, "seule la personne majeure a un accord implicite")
        self.assertFalse(consentements_de(self, self.invitee))
        self.assertFalse(consentements_de(self, tuteur))
        self.assertTrue(invite_de(event, self.invitee).bf_recording_settled_at)
        self.assertEqual(consentements_de(self, self.invite2).consent_form, "implied")
        bandeau = event.with_user(self.organisateur).bf_recording_banner
        self.assertIn("parental authority", bandeau)
        self.assertIn(self.invitee.name, bandeau.split("parental authority")[0])
        self.assertNotIn(self.invite2.name, bandeau.split("Under 14")[1])

    def test_la_note_de_l_accord_implicite_dit_ce_qui_est_su(self):
        """Point 11 (b). Informé le, par, version, aucun refus au début,
        présence NON vérifiée : la preuve n'affirme rien d'autre."""
        event = rencontre_avis(self, -timedelta(minutes=10), self.invitee | self.invite2)
        self._informer(event, self.invitee)
        invite_de(event, self.invitee).sudo().bf_recording_informed_channel = "invitation"
        self._informer(event, self.invite2)
        invite_de(event, self.invite2).sudo().bf_recording_informed_channel = "booking_page"
        self._cron()
        note = consentements_de(self, self.invitee).evidence_ids.note
        informe = invite_de(event, self.invitee).bf_recording_informed_at
        for attendu in ("Présence non vérifiée", "le courriel d'invitation",
                        _texte(informe), self.version.display_name,
                        "Aucun refus au dossier au début de la rencontre",
                        _texte(event.start)):
            self.assertIn(attendu, note)
        for absent in ("went ahead", "présent à", "a participé"):
            self.assertNotIn(absent, note)
        self.assertIn("la page de réservation",
                      consentements_de(self, self.invite2).evidence_ids.note)

    def test_une_demande_en_attente_est_repondue_pas_doublee(self):
        """Mutant M05. Le refus répond à la demande en attente : un seul
        consentement au dossier, celui de la demande."""
        event = rencontre_avis(self, timedelta(days=2), self.invitee)
        demande = consentement_avis(self, self.invitee, "pending")
        refus = event._bf_recording_register_refusal(
            self.invitee, "no_report", request_obj=None)
        self.assertEqual(refus, demande)
        self.assertEqual(consentements_de(self, self.invitee), demande)
        self.assertEqual(demande.status, "refused")
        self.assertEqual(demande.bf_recording_refusal_choice, "no_report")
        self.assertEqual(demande.collection_method, "verbal")

    def test_l_avis_ne_part_qu_a_un_organisateur_interne_actif(self):
        """Mutant M08. Ni à OdooBot, ni à un compte portail, ni à une personne
        partie : rien n'est écrit, et l'appel le dit."""
        event = rencontre_avis(self, timedelta(days=2), self.invitee)
        portail = new_test_user(
            self.env, login="zz_portail_orga_avis", groups="base.group_portal",
            email="zz-portail-orga-avis@example.invalid")
        parti = new_test_user(
            self.env, login="zz_parti_avis", groups="base.group_user",
            email="zz-parti-avis@example.invalid")
        for nom, usager in (("OdooBot", self.env.ref("base.user_root")),
                            ("portail", portail), ("parti", parti)):
            with self.subTest(organisateur=nom):
                event.sudo().user_id = usager
                if nom == "parti":
                    parti.sudo().active = False
                reperes = self._reperes()
                self.assertFalse(event.with_context(
                    mail_defer_seconds=0)._bf_recording_notify_refusal(self.invitee, "no_report"))
                self.assertFalse(self._depuis(reperes, "mail.message").filtered(
                    lambda m: m.model == "calendar.event" and m.res_id == event.id))
                self._rien_n_est_parti(reperes, "un avis à %s" % nom)
        event.sudo().user_id = self.organisateur
        self.assertTrue(event._bf_recording_notify_refusal(self.invitee, "no_report"))

    def test_aucun_rappel_pour_une_rencontre_que_nous_ne_tenons_pas(self):
        """Mutant M07. Une invitation REÇUE, même bloquée et dans l'heure, ne
        rappelle rien : ses invités sont ceux de quelqu'un d'autre."""
        if "x_imip_uid" not in self.Event._fields:
            self.skipTest("x_imip_uid vient de bf_email_management, absent de cette base : "
                          "aucune invitation n'y est reçue")
        recue = rencontre_avis(self, timedelta(minutes=30), self.invitee)
        recue.sudo().write({"x_imip_uid": "zz-recue-avis@example.invalid"})
        consentement_avis(self, self.invitee, "refused")
        self.assertFalse(recue._bf_recording_concerned())
        self.assertTrue(recue._bf_recording_block_state()["blocked"])
        reperes = self._reperes()
        self.assertEqual(
            self.Event.with_context(mail_defer_seconds=0)._cron_bf_recording_organizer_reminder(),
            0)
        self.assertFalse(recue.bf_recording_reminder_sent_at)
        self._rien_n_est_parti(reperes, "le rappel d'une invitation reçue")

    def test_aucune_page_pour_une_rencontre_que_nous_ne_tenons_pas(self):
        """Mutant M13. La page de refus et le bloc de l'invitation ne sont pas
        offerts sur une invitation reçue."""
        if "x_imip_uid" not in self.Event._fields:
            self.skipTest("x_imip_uid vient de bf_email_management, absent de cette base : "
                          "aucune invitation n'y est reçue")
        event = rencontre_avis(self, timedelta(days=2), self.invitee)
        invite = invite_de(event, self.invitee)
        self.assertTrue(invite._bf_recording_notice_block())
        self.assertEqual(invite._bf_recording_block()["mode"], "notice")
        event.sudo().write({"x_imip_uid": "zz-recue2-avis@example.invalid"})
        self.assertFalse(invite._bf_recording_notice_block())
        self.assertFalse(invite._bf_recording_block())

    def test_la_trace_ne_se_redate_pas(self):
        """Mutant M17. Un second courriel de la même version ne redate pas
        l'information ; une version neuve, si."""
        event = rencontre_avis(self, timedelta(days=3), self.invitee)
        invite = invite_de(event, self.invitee)
        premiere = fields.Datetime.now().replace(microsecond=0) - timedelta(days=4)
        self.assertEqual(event._bf_recording_mark_informed(self.invitee), invite)
        invite.sudo().bf_recording_informed_at = premiere
        self.assertFalse(event._bf_recording_mark_informed(self.invitee))
        self.assertEqual(invite.bf_recording_informed_at, premiere)
        neuve = self.env["privacy.notice.version"].sudo().create({
            "notice_id": self.notice.id, "version": "9.2", "body": self.version.body,
            "effective_date": fields.Date.today()})
        self.notice.invalidate_recordset(["current_version_id"])
        self.assertEqual(event._bf_recording_mark_informed(self.invitee), invite)
        self.assertEqual(invite.bf_recording_notice_version_id, neuve)
        self.assertGreater(invite.bf_recording_informed_at, premiere)

    def test_une_demande_expiree_sans_reponse_ne_leve_pas_un_refus(self):
        """⚠️ DÉPEND DU REGISTRE. Avec `privacy_consent` jusqu'à v4c, une
        demande restée sans réponse, puis expirée, compte comme le dernier mot
        et efface le refus (cas 16 de la ronde 1) : c'est au socle que
        cela se corrige, en v5. L'essai est sauté tant que le socle le dit, et
        vérifie ensuite que ce module suit le socle : bloqué, et aucun accord
        implicite."""
        event = rencontre_avis(self, -timedelta(minutes=10), self.invitee)
        self._informer(event, self.invitee)
        consentement_avis(
            self, self.invitee, "refused", quand=fields.Datetime.now() - timedelta(days=40))
        consentement_avis(self, self.invitee, "expired")
        if not self.env["privacy.consent"].sudo()._privacy_standing_refusals(
                self.invitee, self.finalite):
            self.skipTest(
                "dépend du registre : privacy_consent tient encore une demande expirée "
                "sans réponse pour un dernier mot (corrigé en v5)")
        self.assertTrue(event._bf_recording_block_state()["blocked"])
        self.assertFalse(invite_de(event, self.invitee)._bf_recording_settle())
        self.assertFalse(consentements_de(self, self.invitee).filtered(
            lambda c: c.status == "granted"))

    def test_un_odoobot_organisateur_ne_recoit_pas_la_tache(self):
        """Point 5. Sans organisateur interne, la tâche du refus propre à la
        rencontre va à la personne responsable de la vie privée."""
        event = rencontre_avis(self, timedelta(hours=2), self.invitee)
        event.sudo().user_id = SUPERUSER_ID
        self.env.invalidate_all()
        # La société d'OdooBot n'est pas celle de l'essai : on la désigne.
        societe = event._bf_recording_company()
        societe.sudo().partner_id.privacy_officer_partner_id = self.responsable.partner_id
        self.responsable.sudo().write({"company_ids": [(4, societe.id)]})
        event._bf_recording_meeting_refusal(
            invite_de(event, self.invitee), False, "zz preuve avis")
        tache = self._taches(self.invitee)
        self.assertEqual(tache.user_id, self.responsable)
        self.assertEqual(
            event._bf_recording_block_state()["refusals"][0]["choice"], "unspecified")
