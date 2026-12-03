"""Le verrou générique de Gen sur les modèles sensibles.

Ces essais n'ont besoin d'aucun module sensible : une portée d'essai est posée
sur `res.partner` le temps de l'essai. Le verrou lui-même (canal API, vrais
appels XML-RPC) s'éprouve dans le module qui déclare une portée
(`bf_health/tests/test_humeur_http.py`).
"""
import json
from contextlib import contextmanager
from unittest.mock import patch

from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests.common import HttpCase, TransactionCase, new_test_user, tagged
from odoo.tools import mute_logger

from ..models import gen_sensitive

PORTEE = "essai.portee"


@contextmanager
def portee_d_essai():
    with patch.object(gen_sensitive, "portees_sensibles", return_value={"res.partner": PORTEE}):
        yield


@tagged("post_install", "-at_install", "verrou_gen")
class TestVerrouSensible(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # A et B créent des contacts (leurs propres fiches) ; sur
        # certaines bases, un usager interne seul n'en crée pas.
        groupes = "base.group_user,base.group_partner_manager"
        cls.a = new_test_user(cls.env, login="verrou_a", groups=groupes)
        cls.b = new_test_user(cls.env, login="verrou_b", groups=groupes)
        cls.admin = new_test_user(cls.env, login="verrou_admin",
                                  groups="base.group_user,base.group_system")
        cls.fiche = cls.env["res.partner"].create({"name": "Fiche d'essai"})

    def ouvrir(self, *portees):
        self.env["ir.config_parameter"].sudo().set_param(gen_sensitive.PARAM_INSTANCE, ",".join(portees))

    # -- Le canal --------------------------------------------------------
    def test_sans_requete_canal_serveur_et_rien_n_est_ajoute(self):
        with portee_d_essai():
            self.assertEqual(gen_sensitive.canal(self.env(user=self.a)), gen_sensitive.CANAL_SERVEUR)
            self.assertIsNone(gen_sensitive.domaine_verrou(self.env(user=self.a), "res.partner", "read"))

    def test_sans_portee_rien_n_est_ajoute(self):
        with patch.object(gen_sensitive, "portees_sensibles", return_value={}):
            self.assertIsNone(gen_sensitive.domaine_verrou(self.env, "mail.message", "read"))

    # -- Le consentement ---------------------------------------------------
    def test_consentement_refuse_si_l_instance_est_fermee(self):
        with portee_d_essai():
            with self.assertRaises(UserError):
                self.env["bf.gen.consent"].with_user(self.a).create({"scope": PORTEE})

    def test_consentement_portee_inconnue(self):
        self.ouvrir(PORTEE)
        with portee_d_essai():
            with self.assertRaises(ValidationError):
                self.env["bf.gen.consent"].with_user(self.a).create({"scope": "inconnue"})

    def test_consentement_toujours_au_nom_de_soi(self):
        self.ouvrir(PORTEE)
        with portee_d_essai():
            c = self.env["bf.gen.consent"].with_user(self.admin).create(
                {"scope": PORTEE, "user_id": self.a.id})
            self.assertEqual(c.user_id, self.admin)
            mien = self.env["bf.gen.consent"].with_user(self.a).create({"scope": PORTEE})
            self.env.invalidate_all()
            # Règle globale : ni B ni l'administrateur ne voient celui de A.
            for qui in (self.b, self.admin):
                self.assertFalse(self.env["bf.gen.consent"].with_user(qui).search([("id", "=", mien.id)]))
            with self.assertRaises(AccessError):
                mien.with_user(self.a).write({"user_id": self.b.id})
            # Le retrait date, il n'efface pas.
            with self.assertRaises(AccessError):
                mien.with_user(self.a).unlink()
            mien.with_user(self.a).write({"withdrawn_date": fields.Datetime.now()})
            self.assertTrue(mien.exists())
            self.assertTrue(mien.withdrawn_date)

    def test_consentement_lu_et_pose_par_l_api_du_module(self):
        self.ouvrir(PORTEE)
        with portee_d_essai():
            Consent = self.env["bf.gen.consent"].with_user(self.a)
            self.assertTrue(Consent._gen_instance_open(PORTEE))
            self.assertFalse(Consent._gen_has_consent(PORTEE))
            Consent._gen_set_consent(PORTEE, True)
            self.assertTrue(Consent._gen_has_consent(PORTEE))
            Consent._gen_set_consent(PORTEE, False)
            self.assertFalse(Consent._gen_has_consent(PORTEE))

    # -- Le départ d'un tour ----------------------------------------------
    def _session(self, user, fiche=None):
        vals = {"user_id": user.id, "name": "Essai", "origin": "web"}
        if fiche:
            vals.update(res_model=fiche._name, res_id=fiche.id)
        session = self.env["claude.chat.session"].with_user(user).create(vals)
        pending = self.env["claude.chat.message"].sudo().create({
            "session_id": session.id, "role": "assistant", "content": "…", "state": "pending"})
        return session, pending

    def test_tour_sur_fiche_sensible_instance_fermee(self):
        with portee_d_essai():
            session, pending = self._session(self.a, self.fiche)
            self.assertEqual(session.gen_scope, PORTEE)
            charge = {}
            gen_sensitive.preparer_tour(self.env, session, pending, charge)
            self.assertNotIn("gen_grant", charge, "instance fermée : aucun jeton")
            self.assertTrue(session.gen_private)
            self.assertEqual(session.gen_read_scopes, PORTEE, "elle retient la portée de sa fiche")

    def test_tour_sur_fiche_sensible_sans_consentement_n_ouvre_rien(self):
        """La fiche d'origine n'ouvre plus rien à elle seule, et son
        nom ne part pas au modèle."""
        self.ouvrir(PORTEE)
        with portee_d_essai():
            session, pending = self._session(self.a, self.fiche)
            charge = {"context": {"model": "res.partner", "res_id": self.fiche.id,
                                  "display_name": "NOM-SENSIBLE"}}
            gen_sensitive.preparer_tour(self.env, session, pending, charge)
            self.assertNotIn("gen_grant", charge)
            self.assertNotIn("context", charge)
            self.assertTrue(charge.get("gen_private"))
            self.assertFalse(pending.gen_grant_hash)

    def test_tour_sur_fiche_sensible_instance_ouverte(self):
        # La fiche est celle de A, dont A est
        # titulaire ; une fiche d'autrui ne se nomme plus (essai suivant).
        self.ouvrir(PORTEE)
        fiche_a = self.env["res.partner"].with_user(self.a).create({"name": "Fiche de A"})
        with portee_d_essai():
            self.env["bf.gen.consent"].with_user(self.a).create({"scope": PORTEE})
            session, pending = self._session(self.a, fiche_a)
            charge = {"context": {"model": "res.partner", "res_id": fiche_a.id,
                                  "display_name": "NOM"}}
            gen_sensitive.preparer_tour(self.env, session, pending, charge)
            self.assertEqual(charge["context"]["display_name"], "NOM", "portée ouverte : le contexte part")
            self.assertEqual(charge["gen_grant"]["scopes"], [PORTEE])
            jeton = charge["gen_grant"]["token"]
            self.assertGreaterEqual(len(jeton), 40)
            self.assertEqual(pending.gen_grant_hash, gen_sensitive.empreinte(jeton))
            self.assertNotEqual(pending.gen_grant_hash, jeton, "seule l'empreinte est gardée")
            self.assertEqual(pending.gen_grant_scope, PORTEE)

    def test_tour_sur_la_fiche_d_autrui_ne_la_nomme_pas(self):
        """Portée ouverte et consentie, mais la fiche est
        celle de B (la carte d'un autre membre, ouverte à l'écran). Son nom ne
        part pas au modèle ; celui de sa propre fiche, oui (témoin)."""
        self.ouvrir(PORTEE)
        fiche_b = self.env["res.partner"].with_user(self.b).create({"name": "Fiche de B"})
        fiche_a = self.env["res.partner"].with_user(self.a).create({"name": "Fiche de A"})
        with portee_d_essai():
            self.env["bf.gen.consent"].with_user(self.a).create({"scope": PORTEE})
            for fiche, part in ((fiche_b, False), (fiche_a, True)):
                session, pending = self._session(self.a, fiche)
                charge = {"context": {"model": "res.partner", "res_id": fiche.id,
                                      "display_name": fiche.name}}
                gen_sensitive.preparer_tour(self.env, session, pending, charge)
                self.assertTrue(charge.get("gen_grant"), "le jeton part quand même")
                self.assertEqual("context" in charge, part, fiche.name)

    def test_tour_ordinaire_reste_public_sans_consentement(self):
        with portee_d_essai():
            session, pending = self._session(self.a)
            charge = {}
            gen_sensitive.preparer_tour(self.env, session, pending, charge)
            self.assertFalse(session.gen_private)
            self.assertNotIn("gen_grant", charge)

    def test_tour_ordinaire_prive_si_la_personne_a_consenti(self):
        self.ouvrir(PORTEE)
        with portee_d_essai():
            self.env["bf.gen.consent"].with_user(self.a).create({"scope": PORTEE})
            session, pending = self._session(self.a)
            gen_sensitive.preparer_tour(self.env, session, pending, {})
            self.assertTrue(session.gen_private)

    def test_champs_du_serveur(self):
        with portee_d_essai():
            session, pending = self._session(self.a, self.fiche)
            gen_sensitive.preparer_tour(self.env, session, pending, {})
            with self.assertRaises(AccessError):
                session.with_user(self.a).write({"gen_private": False})
            with self.assertRaises(AccessError):
                self.env["claude.chat.message"].with_user(self.a).create({
                    "session_id": session.id, "role": "user", "content": "x",
                    "gen_grant_hash": "f" * 64})
            # Les portées lues ne s'effacent pas non plus (elles rouvriraient la
            # conversation à un jeton plus étroit).
            with self.assertRaises(AccessError):
                session.with_user(self.a).write({"gen_read_scopes": False})
            self.assertEqual(session.gen_read_scopes, PORTEE)

    # -- Ce qui sort de l'instance, et l'administration ---------------------
    def test_administrateur_ne_lit_pas_la_conversation_privee_d_autrui(self):
        with portee_d_essai():
            privee, pending = self._session(self.a, self.fiche)
            gen_sensitive.preparer_tour(self.env, privee, pending, {})
            publique, _p = self._session(self.a)
            self.env.invalidate_all()
            Session = self.env["claude.chat.session"].with_user(self.admin)
            self.assertFalse(Session.search([("id", "=", privee.id)]))
            self.assertTrue(Session.search([("id", "=", publique.id)]), "contre-épreuve")
            Message = self.env["claude.chat.message"].with_user(self.admin)
            self.assertFalse(Message.search([("session_id", "=", privee.id)]))
            self.assertTrue(self.env["claude.chat.session"].with_user(self.a).search([("id", "=", privee.id)]))

    def test_conversation_privee_hors_du_suivi_quotidien(self):
        with portee_d_essai():
            privee, pending = self._session(self.a, self.fiche)
            gen_sensitive.preparer_tour(self.env, privee, pending, {})
            privee.sudo().write({"closure_state": "waiting"})
            Session = self.env["claude.chat.session"]
            trouvees = Session.with_user(self.a).search(Session._to_follow_domain())
            self.assertNotIn(privee, trouvees)
            self.assertEqual(Session._closure_counts(self.a).get("attend", 0), 0)

    def test_relance_de_nuit_ne_note_rien_sur_la_fiche(self):
        with portee_d_essai():
            privee, pending = self._session(self.a, self.fiche)
            gen_sensitive.preparer_tour(self.env, privee, pending, {})
            privee.sudo().write({"closure_state": "open", "closure_reason": "RAISON-PRIVEE"})
            avant = len(self.fiche.message_ids)
            privee.sudo()._note_on_record(5)
            self.assertEqual(len(self.fiche.message_ids), avant)

    def test_poussee_au_telephone_neutre_pour_une_conversation_privee(self):
        """La poussée sort de l'instance (UnifiedPush) : ni titre ni réponse
        pour une conversation privée. Transport simulé : le module de
        poussée n'est pas forcément installé."""
        from ..controllers.mobile_api import _push

        class FauxEnv:
            def __init__(self, env):
                self.env, self.envois = env, []

            def __contains__(self, modele):
                return True

            def __getitem__(self, modele):
                dehors = self

                class Transport:
                    def sudo(self):
                        return self

                    def _send(self, user, charge):
                        dehors.envois.append(charge)
                return Transport()

            def _(self, *args, **kwargs):
                return self.env._(*args, **kwargs)

        with portee_d_essai():
            privee, pending = self._session(self.a, self.fiche)
            privee.name = "Humeur du 2 oct."
            gen_sensitive.preparer_tour(self.env, privee, pending, {})
            publique, _p = self._session(self.a)
            publique.name = "Projet de rénovation"
        faux = FauxEnv(self.env)
        _push(faux, self.a, privee, "Ton humeur a baissé trois jours de suite.")
        _push(faux, self.a, publique, "Voici le devis.")
        prive, public = faux.envois
        self.assertEqual(prive["title"], "Gen")
        self.assertNotIn("humeur", prive["body"].lower())
        self.assertNotIn("Humeur", prive["title"])
        self.assertEqual(public["title"], "Projet de rénovation")
        self.assertEqual(public["body"], "Voici le devis.")

    # -- Cas limites ---------------------------------------------------

    def test_conversation_ancienne_rendue_privee_en_fin_de_montee(self):
        """Ouverte avant le verrou (ou avant que le module ne se déclare
        sensible) : sans portée, pas privée. La fin de montée la rattrape."""
        session, _p = self._session(self.a, self.fiche)
        self.assertFalse(session.gen_scope, "aucune portée déclarée à la création")
        self.assertFalse(session.gen_private)
        with portee_d_essai():
            n = self.env["claude.chat.session"]._bf_gen_rafraichir_portees()
        self.assertGreaterEqual(n, 1)
        self.assertEqual(session.gen_scope, PORTEE)
        self.assertTrue(session.gen_private)
        self.assertEqual(session.gen_read_scopes, PORTEE, "elle a pu lire la portée de sa fiche")
        domaine = [("id", "=", session.id)]
        self.assertFalse(self.env["claude.chat.session"].with_user(self.admin).search(domaine),
                         "l'administration ne la lit plus")

    def test_a_suivre_ecran_garde_les_privees_les_sorties_non(self):
        with portee_d_essai():
            privee, pending = self._session(self.a, self.fiche)
            gen_sensitive.preparer_tour(self.env, privee, pending, {})
        privee.sudo().write({"closure_state": "waiting"})
        Session = self.env["claude.chat.session"].with_user(self.a)
        ecran = Session.search([("id", "=", privee.id)] + Session._to_follow_screen_domain())
        sorties = Session.search([("id", "=", privee.id)] + Session._to_follow_domain())
        self.assertEqual(ecran, privee, "la personne la voit dans « À suivre »")
        self.assertFalse(sorties, "ni courriel quotidien ni poussée")


@tagged("post_install", "-at_install", "verrou_gen")
class TestJetonObligatoire(TransactionCase):
    """Une ouverture exige l'instance, le consentement ET un jeton de
    tour vivant, présenté sous l'identité de la personne qui tient le tour.

    Le canal API est posé par la vraie marque de fil (`appel_api`), celle que
    `controllers/rpc_canal.py` pose autour de chaque appel XML-RPC."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        groupes = "base.group_user,base.group_partner_manager"
        cls.a = new_test_user(cls.env, login="jeton_a", groups=groupes)
        cls.b = new_test_user(cls.env, login="jeton_b", groups=groupes)
        # La fiche est celle de A (``create_uid``),
        # le consentement n'ouvrant plus que ses propres fiches.
        cls.fiche = cls.env["res.partner"].with_user(cls.a).create({"name": "Fiche d'essai"})

    def setUp(self):
        super().setUp()
        self.env["ir.config_parameter"].sudo().set_param(gen_sensitive.PARAM_INSTANCE, PORTEE)
        self.patch(gen_sensitive, "portees_sensibles", lambda env: {"res.partner": PORTEE})

    def _tour(self, user, consentir=True):
        if consentir:
            self.env["bf.gen.consent"].with_user(user).create({"scope": PORTEE})
        session = self.env["claude.chat.session"].with_user(user).create(
            {"user_id": user.id, "name": "Essai", "origin": "web"})
        pending = self.env["claude.chat.message"].sudo().create({
            "session_id": session.id, "role": "assistant", "content": "…", "state": "pending",
            "runner_heartbeat": fields.Datetime.now()})
        charge = {}
        gen_sensitive.preparer_tour(self.env, session, pending, charge)
        return session, pending, (charge.get("gen_grant") or {}).get("token")

    def _lit(self, user, jeton=None):
        """Ce que le canal API rend à `user` sur la fiche sensible."""
        ctx = {gen_sensitive.CLE_JETON: jeton} if jeton else {}
        with gen_sensitive.appel_api():
            env = self.env(user=user, context=ctx)
            gen_sensitive.oublier(env)
            return env["res.partner"].search([("id", "=", self.fiche.id)])

    def test_temoin_positif_consentement_et_jeton(self):
        _s, _p, jeton = self._tour(self.a)
        self.assertTrue(jeton)
        self.assertEqual(self._lit(self.a, jeton), self.fiche)

    def test_ecran_et_serveur_ne_sont_pas_touches(self):
        # Hors canal API, la fiche se lit sans rien : le verrou ne vise que Gen.
        self.assertEqual(self.env["res.partner"].with_user(self.a).search(
            [("id", "=", self.fiche.id)]), self.fiche)

    def test_consentement_sans_jeton_ne_lit_rien(self):
        self._tour(self.a)
        self.assertFalse(self._lit(self.a))

    def test_jeton_faux_ne_lit_rien(self):
        self._tour(self.a)
        self.assertFalse(self._lit(self.a, "x" * 43))

    def test_sans_consentement_aucun_jeton(self):
        _s, pending, jeton = self._tour(self.a, consentir=False)
        self.assertFalse(jeton)
        self.assertFalse(pending.gen_grant_hash)

    def test_jeton_d_une_autre_personne_ne_lit_rien(self):
        """L'identité partagée : Gen appelle sous B (l'administrateur, faute de
        clé d'opérateur) avec le jeton du tour de A. B a consenti lui aussi."""
        _s, _p, jeton_a = self._tour(self.a)
        self.env["bf.gen.consent"].with_user(self.b).create({"scope": PORTEE})
        self.assertFalse(self._lit(self.b, jeton_a))
        self.assertEqual(self._lit(self.a, jeton_a), self.fiche, "contre-épreuve")

    def test_identite_partagee_le_jeton_de_a_n_ouvre_pas_les_fiches_de_b(self):
        """Jeton non lié à la personne : l'essai précédent ne le voit
        plus, la règle « ses propres fiches » rendant déjà vide la fiche de A lue
        sous B. Le vrai risque : B, l'administrateur sous lequel Gen parle faute
        de clé d'opérateur, consent et possède SES fiches ; un tour de A émet un
        jeton ; Gen appelle sous B avec ce jeton. Le tour n'est pas celui de B :
        ses fiches restent fermées."""
        admin = new_test_user(
            self.env, login="jeton_admin_partage",
            groups="base.group_user,base.group_partner_manager,base.group_system")
        fiche_admin = self.env["res.partner"].with_user(admin).create({"name": "Fiche de l'admin"})
        _sb, _pb, jeton_admin = self._tour(admin)
        _sa, _pa, jeton_a = self._tour(self.a)
        self.assertTrue(jeton_admin and jeton_a, "sans les deux jetons, l'essai ne prouve rien")
        self.assertFalse(self._lit_ids(admin, jeton_a, fiche_admin),
                         "le jeton du tour de A n'ouvre pas les fiches de l'identité partagée")
        self.assertEqual(self._lit_ids(admin, jeton_admin, fiche_admin), fiche_admin,
                         "témoin : sous son propre jeton, l'administrateur lit SES fiches")

    def test_retrait_pendant_le_tour_referme(self):
        _s, _p, jeton = self._tour(self.a)
        self.env["bf.gen.consent"].with_user(self.a)._gen_set_consent(PORTEE, False)
        self.assertFalse(self._lit(self.a, jeton))

    def test_instance_refermee_pendant_le_tour(self):
        _s, _p, jeton = self._tour(self.a)
        self.env["ir.config_parameter"].sudo().set_param(gen_sensitive.PARAM_INSTANCE, "")
        self.assertFalse(self._lit(self.a, jeton))

    def test_tour_fini_ou_muet_ne_lit_rien(self):
        _s, pending, jeton = self._tour(self.a)
        pending.sudo().write({"runner_heartbeat": fields.Datetime.now() - timedelta(
            seconds=gen_sensitive.JETON_SIGNE_DE_VIE_SECONDES + 30)})
        self.assertFalse(self._lit(self.a, jeton))
        pending.sudo().write({"runner_heartbeat": fields.Datetime.now(), "state": "done"})
        self.assertFalse(self._lit(self.a, jeton))

    def test_le_jeton_n_ouvre_pas_l_ecriture(self):
        _s, _p, jeton = self._tour(self.a)
        with gen_sensitive.appel_api():
            env = self.env(user=self.a, context={gen_sensitive.CLE_JETON: jeton})
            with self.assertRaises(AccessError):
                env["res.partner"].browse(self.fiche.id).write({"name": "ÉCRIT PAR GEN"})

    def test_compagnons_fermes_sans_jeton(self):
        """Les compagnons restent fermés MÊME avec le jeton
        (choix de conception) ; la fiche elle-même
        se lit (témoin)."""
        self.fiche.message_post(body="NOTE-SENSIBLE")
        _s, _p, jeton = self._tour(self.a)
        with gen_sensitive.appel_api():
            dom = gen_sensitive.domaine_verrou(self.env(user=self.a), "mail.message", "read")
            self.assertEqual(dom, [("model", "not in", ["res.partner"])])
            env = self.env(user=self.a, context={gen_sensitive.CLE_JETON: jeton})
            gen_sensitive.oublier(env)
            self.assertEqual(gen_sensitive.domaine_verrou(env, "mail.message", "read"),
                             [("model", "not in", ["res.partner"])])
            self.assertFalse(env["mail.message"].search(
                [("model", "=", "res.partner"), ("res_id", "=", self.fiche.id)]))
            self.assertEqual(env["res.partner"].search([("id", "=", self.fiche.id)]), self.fiche,
                             "témoin : la fiche se lit, son fil non")

    def test_ses_propres_fiches_seulement(self):
        """Le jeton de A n'ouvre pas la fiche de B, même
        quand B consent aussi et que A la lit à l'écran."""
        fiche_b = self.env["res.partner"].with_user(self.b).create({"name": "Fiche de B"})
        self.env["bf.gen.consent"].with_user(self.b).create({"scope": PORTEE})
        _s, _p, jeton = self._tour(self.a)
        self.assertEqual(self.env["res.partner"].with_user(self.a).search(
            [("id", "=", fiche_b.id)]), fiche_b, "à l'écran, A la lit")
        self.assertFalse(self._lit_ids(self.a, jeton, fiche_b))
        self.assertEqual(self._lit_ids(self.a, jeton, self.fiche), self.fiche, "témoin : la sienne")
        with gen_sensitive.appel_api():
            env = self.env(user=self.a, context={gen_sensitive.CLE_JETON: jeton})
            gen_sensitive.oublier(env)
            self.assertEqual(gen_sensitive.domaine_verrou(env, "res.partner", "read"),
                             [("create_uid", "=", self.a.id)])

    def test_champ_du_titulaire_declare(self):
        """``_gen_owner_field`` remplace ``create_uid`` : un chemin, ou un tuple
        de chemins (l'un OU l'autre)."""
        fiche_b = self.env["res.partner"].with_user(self.b).create(
            {"name": "Fiche tenue par A", "user_id": self.a.id})
        _s, _p, jeton = self._tour(self.a)
        Partner = type(self.env["res.partner"])
        self.assertFalse(self._lit_ids(self.a, jeton, fiche_b), "par défaut : l'auteur (B)")
        with patch.object(Partner, "_gen_owner_field", "user_id", create=True):
            self.assertEqual(self._lit_ids(self.a, jeton, fiche_b), fiche_b)
            self.assertFalse(self._lit_ids(self.a, jeton, self.fiche),
                             "le titulaire déclaré remplace l'auteur")
        with patch.object(Partner, "_gen_owner_field", ("user_id", "create_uid"), create=True):
            self.assertEqual(self._lit_ids(self.a, jeton, fiche_b | self.fiche), fiche_b | self.fiche)
            self.assertEqual(gen_sensitive.champs_titulaire(self.env, "res.partner"),
                             ("user_id", "create_uid"))

    def _lit_ids(self, user, jeton, fiches):
        with gen_sensitive.appel_api():
            env = self.env(user=user, context={gen_sensitive.CLE_JETON: jeton})
            gen_sensitive.oublier(env)
            return env["res.partner"].search([("id", "in", fiches.ids)])

    def test_valeur_suivie_fermee_par_son_message_et_par_son_champ(self):
        """Comme l'avis de Healthy Fox, une valeur
        suivie se ferme aussi par le modèle de son champ."""
        admin = new_test_user(self.env, login="jeton_admin", groups="base.group_user,base.group_system")
        support = self.env["res.partner.category"].create({"name": "Support"})
        message = self.env["mail.message"].create({
            "model": "res.partner.category", "res_id": support.id, "body": "x",
            "message_type": "notification"})
        Champ = self.env["ir.model.fields"]
        sensible = self.env["mail.tracking.value"].create({
            "mail_message_id": message.id, "field_id": Champ._get("res.partner", "name").id,
            "old_value_char": "SECRET-AVANT", "new_value_char": "SECRET-APRES"})
        ordinaire = self.env["mail.tracking.value"].create({
            "mail_message_id": message.id, "field_id": Champ._get("res.partner.category", "name").id,
            "old_value_char": "a", "new_value_char": "b"})
        with gen_sensitive.appel_api():
            env = self.env(user=admin)
            gen_sensitive.oublier(env)
            self.assertEqual(gen_sensitive.domaine_verrou(env, "mail.tracking.value", "read"), [
                ("mail_message_id.model", "not in", ["res.partner"]),
                ("field_id.model", "not in", ["res.partner"])])
            trouvees = env["mail.tracking.value"].search([("mail_message_id", "=", message.id)])
        self.assertNotIn(sensible, trouvees, "le champ d'un modèle sensible ferme la valeur")
        self.assertIn(ordinaire, trouvees, "témoin : la valeur d'un champ ordinaire se lit")

    def test_conversation_privee_fermee_a_l_api_externe_sans_jeton(self):
        session, _p, jeton = self._tour(self.a)
        self.assertTrue(session.gen_private)
        with gen_sensitive.appel_api():
            env = self.env(user=self.a)
            gen_sensitive.oublier(env)
            self.assertFalse(env["claude.chat.session"].search([("id", "=", session.id)]))
            self.assertFalse(env["claude.chat.message"].search([("session_id", "=", session.id)]))
            env = self.env(user=self.a, context={gen_sensitive.CLE_JETON: jeton})
            gen_sensitive.oublier(env)
            self.assertEqual(env["claude.chat.session"].search([("id", "=", session.id)]), session)
        # L'écran de la personne (et son téléphone) la garde.
        self.assertEqual(self.env["claude.chat.session"].with_user(self.a).search(
            [("id", "=", session.id)]), session)


PORTEE2 = "essai.portee2"


@tagged("post_install", "-at_install", "verrou_gen")
class TestConversationRetientSesPortees(TransactionCase):
    """Un jeton qui ouvre UNE portée ouvrait TOUTES
    les conversations privées. Elle retient désormais les portées qu'elle a pu
    lire ; l'API externe ne la rend qu'au jeton qui les ouvre toutes."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.a = new_test_user(cls.env, login="portees_a", groups="base.group_user")

    def setUp(self):
        super().setUp()
        self.env["ir.config_parameter"].sudo().set_param(
            gen_sensitive.PARAM_INSTANCE, PORTEE + "," + PORTEE2)
        self.patch(gen_sensitive, "portees_sensibles",
                   lambda env: {"res.partner": PORTEE, "res.partner.category": PORTEE2})
        self.Consent = self.env["bf.gen.consent"].with_user(self.a)

    def _tour(self):
        session = self.env["claude.chat.session"].with_user(self.a).create(
            {"user_id": self.a.id, "name": "Essai", "origin": "web"})
        pending = self.env["claude.chat.message"].sudo().create({
            "session_id": session.id, "role": "assistant", "content": "…", "state": "pending",
            "runner_heartbeat": fields.Datetime.now()})
        charge = {}
        gen_sensitive.preparer_tour(self.env, session, pending, charge)
        return session, (charge.get("gen_grant") or {}).get("token")

    def _api(self, jeton=None):
        ctx = {gen_sensitive.CLE_JETON: jeton} if jeton else {}
        env = self.env(user=self.a, context=ctx)
        gen_sensitive.oublier(env)
        return env

    def test_sous_ensembles(self):
        self.assertEqual(gen_sensitive.sous_ensembles({"b", "a"}), ["a", "b", "a,b"])
        self.assertEqual(gen_sensitive.joindre_portees(["b", "a", "a", ""]), "a,b")
        self.assertIs(gen_sensitive.joindre_portees([]), False)

    def test_un_jeton_plus_etroit_ne_rend_pas_la_conversation_plus_large(self):
        self.Consent._gen_set_consent(PORTEE, True)
        self.Consent._gen_set_consent(PORTEE2, True)
        large, jeton_large = self._tour()
        self.assertEqual(large.gen_read_scopes, ",".join(sorted((PORTEE, PORTEE2))))
        # La personne retire la seconde portée : le tour suivant n'ouvre que la première.
        self.Consent._gen_set_consent(PORTEE2, False)
        etroite, jeton_etroit = self._tour()
        self.assertEqual(etroite.gen_read_scopes, PORTEE)
        with gen_sensitive.appel_api():
            env = self._api(jeton_etroit)
            Session, Message = env["claude.chat.session"], env["claude.chat.message"]
            self.assertFalse(Session.search([("id", "=", large.id)]),
                             "la conversation qui a lu la seconde portée reste fermée")
            self.assertFalse(Message.search([("session_id", "=", large.id)]))
            self.assertEqual(Session.search([("id", "=", etroite.id)]), etroite,
                             "témoin : celle que ce jeton couvre se lit")
            self.assertTrue(Message.search([("session_id", "=", etroite.id)]))
        # Témoin : la seconde portée rouverte, un jeton qui couvre tout la rend.
        self.Consent._gen_set_consent(PORTEE2, True)
        _s, jeton_complet = self._tour()
        with gen_sensitive.appel_api():
            self.assertEqual(self._api(jeton_complet)["claude.chat.session"].search(
                [("id", "=", large.id)]), large)

    def test_conversation_privee_sans_portee_lue(self):
        """Privée parce que la personne consent, sans rien avoir lu (instance
        fermée à ce moment-là) : fermée sans jeton, rendue à tout jeton vivant
        de la personne."""
        self.Consent._gen_set_consent(PORTEE, True)
        self.env["ir.config_parameter"].sudo().set_param(gen_sensitive.PARAM_INSTANCE, "")
        session, jeton = self._tour()
        self.assertTrue(session.gen_private)
        self.assertFalse(jeton)
        self.assertFalse(session.gen_read_scopes)
        self.env["ir.config_parameter"].sudo().set_param(gen_sensitive.PARAM_INSTANCE, PORTEE)
        _s, jeton = self._tour()
        with gen_sensitive.appel_api():
            self.assertFalse(self._api()["claude.chat.session"].search([("id", "=", session.id)]))
            self.assertEqual(self._api(jeton)["claude.chat.session"].search(
                [("id", "=", session.id)]), session)


@tagged("post_install", "-at_install", "verrou_gen")
class TestEntreeApiLectureSeule(TransactionCase):
    """À l'entrée de l'API externe, un modèle
    sensible n'accepte que la lecture, jeton ou non (`controllers/rpc_canal.py`).
    Les vrais appels XML-RPC et JSON-RPC s'éprouvent dans le pont famille-santé
    (`bf_household_family_health/tests/test_verrou_gen.py`)."""

    PHRASE = "Through the external API, a sensitive journal is read only"

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.a = new_test_user(cls.env, login="entree_a", groups="base.group_user")
        cls.a.lang = "en_US"

    def setUp(self):
        super().setUp()
        self.patch(gen_sensitive, "portees_sensibles", lambda env: {"res.partner": PORTEE})
        self.verifies = []
        # Le refus se traduit sous un curseur neuf, comme dans le serveur : celui de
        # l'essai, pour voir la personne qu'il vient de créer.
        self.registry.enter_test_mode(self.cr)
        self.addCleanup(self.registry.leave_test_mode)

    def _garder(self, modele, methode, service="object", rpc="execute_kw"):
        def verifier(base, uid, mdp):
            self.verifies.append((base, uid, mdp))
        return gen_sensitive.garder_appel_externe(
            service, rpc, [self.env.cr.dbname, self.a.id, "cle", modele, methode, [[1]], {}],
            registre=self.registry, verifier=verifier)

    def test_ecriture_et_bouton_refuses_sur_un_modele_sensible(self):
        for rpc in ("execute_kw", "execute"):
            for methode in ("write", "create", "unlink", "action_archive", "message_post",
                            "onchange", "copy", "export_data"):
                with self.subTest(rpc=rpc, methode=methode):
                    with self.assertRaises(AccessError) as refus:
                        self._garder("res.partner", methode, rpc=rpc)
                    self.assertIn(self.PHRASE, str(refus.exception))
                    self.assertNotIn("res.partner", str(refus.exception), "le refus ne nomme rien")
        self.assertTrue(self.verifies, "l'identité est vérifiée avant le refus")

    def test_lecture_passe_meme_sans_jeton(self):
        """Témoin positif : la lecture traverse la garde (la règle du verrou
        décide ensuite de ce qu'elle rend)."""
        for methode in sorted(gen_sensitive.METHODES_DE_LECTURE):
            with self.subTest(methode=methode):
                self.assertIsNone(self._garder("res.partner", methode))
        self.assertFalse(self.verifies, "rien n'est vérifié deux fois sur le chemin permis")

    def test_liste_des_lectures_epinglee(self):
        """Toute méthode ajoutée à la liste passe la garde sur un modèle sensible :
        l'ajout doit toucher cet essai, et se relire : l'essai positif, qui boucle
        sur la liste, ne le prouverait pas."""
        self.assertEqual(gen_sensitive.METHODES_DE_LECTURE, frozenset({
            "search", "search_read", "search_count", "search_fetch", "read", "fetch",
            "read_group", "web_read_group", "web_search_read", "web_read",
            "read_progress_bar", "fields_get", "get_views", "get_view", "name_search",
            "check_access_rights", "check_access", "has_access",
            "check_field_access_rights",
        }))

    def test_les_ecrans_se_lisent(self):
        """La structure des écrans d'un modèle sensible se lit (le contrôle
        des vidéos en dépend) ; elle ne rend aucune fiche."""
        for methode in ("get_views", "get_view", "fields_get"):
            with self.subTest(methode=methode):
                self.assertIsNone(self._garder("res.partner", methode))
        for methode in ("get_formview_action", "get_formview_id", "load_views"):
            with self.subTest(methode=methode), self.assertRaises(AccessError):
                self._garder("res.partner", methode)

    def test_modele_ordinaire_et_autres_services_intacts(self):
        self.assertIsNone(self._garder("res.users", "write"))
        self.assertIsNone(self._garder("res.partner", "write", service="common"))
        self.assertIsNone(self._garder("res.partner", "write", rpc="authenticate"))

    def test_identite_refusee_avant_tout(self):
        from odoo.exceptions import AccessDenied

        def refuser(base, uid, mdp):
            raise AccessDenied()
        with self.assertRaises(AccessDenied):
            gen_sensitive.garder_appel_externe(
                "object", "execute_kw", [self.env.cr.dbname, self.a.id, "faux", "res.partner",
                                         "write", [[1]], {}], registre=self.registry, verifier=refuser)


@tagged("post_install", "-at_install", "verrou_gen")
class TestRegistreDuConsentement(TransactionCase):
    """Le consentement se garde comme celui de l'avis d'activation."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.a = new_test_user(cls.env, login="registre_a", groups="base.group_user")
        cls.admin = new_test_user(cls.env, login="registre_admin",
                                  groups="base.group_user,base.group_system")

    def setUp(self):
        super().setUp()
        self.env["ir.config_parameter"].sudo().set_param(gen_sensitive.PARAM_INSTANCE, PORTEE)
        self.patch(gen_sensitive, "portees_sensibles", lambda env: {"res.partner": PORTEE})
        self.Consent = self.env["bf.gen.consent"].with_user(self.a)

    def test_preuve_datee_versionnee_et_empreinte(self):
        c = self.Consent.create({"scope": PORTEE, "version": "1999", "given_date": "2000-01-01",
                                 "text_sha256": "f" * 64, "withdrawn_date": "2000-01-02"})
        self.assertEqual(c.version, gen_sensitive.CONSENTEMENT_VERSION, "la version vient du serveur")
        self.assertGreater(c.given_date, fields.Datetime.now() - timedelta(minutes=5))
        self.assertFalse(c.withdrawn_date)
        texte = gen_sensitive.texte_consentement(self.env(context={"lang": c.lang}), PORTEE)
        self.assertEqual(c.text_sha256, gen_sensitive.empreinte(texte))
        self.assertTrue(c.active_consent)

    def test_retrait_date_sans_effacer_puis_nouveau_consentement(self):
        self.Consent._gen_set_consent(PORTEE, True)
        self.Consent._gen_set_consent(PORTEE, True)  # un second oui ne double rien
        lignes = self.env["bf.gen.consent"].sudo().search([("user_id", "=", self.a.id)])
        self.assertEqual(len(lignes), 1)
        self.Consent._gen_set_consent(PORTEE, False)
        self.assertTrue(lignes.withdrawn_date)
        self.assertFalse(self.Consent._gen_has_consent(PORTEE))
        self.Consent._gen_set_consent(PORTEE, True)
        lignes = self.env["bf.gen.consent"].sudo().search([("user_id", "=", self.a.id)])
        self.assertEqual(len(lignes), 2, "l'historique garde le retrait")
        self.assertTrue(self.Consent._gen_has_consent(PORTEE))

    def test_deux_oui_simultanes_sans_erreur(self):
        """Deux onglets disent « oui » ensemble. Le
        second ne voit pas encore le premier (recherche vide) et bute sur l'index
        unique : point de sauvegarde, pas d'erreur 500, un seul consentement."""
        self.Consent._gen_set_consent(PORTEE, True)  # l'autre onglet, déjà passé
        Consent = type(self.env["bf.gen.consent"])
        rien = self.env["bf.gen.consent"].browse()
        with patch.object(Consent, "search", lambda rec, *a, **k: rien.with_env(rec.env)), \
                mute_logger("odoo.sql_db"):  # la requête refusée, que Postgres journalise
            self.assertTrue(self.Consent._gen_set_consent(PORTEE, True))
        lignes = self.env["bf.gen.consent"].sudo().search([("user_id", "=", self.a.id)])
        self.assertEqual(len(lignes), 1)
        self.assertTrue(self.Consent._gen_has_consent(PORTEE), "la transaction reste utilisable")

    def test_un_retrait_ne_se_defait_pas(self):
        self.Consent._gen_set_consent(PORTEE, True)
        self.Consent._gen_set_consent(PORTEE, False)
        ligne = self.env["bf.gen.consent"].sudo().search([("user_id", "=", self.a.id)])
        with self.assertRaises(AccessError):
            ligne.with_user(self.a).write({"withdrawn_date": False})
        with self.assertRaises(AccessError):
            ligne.with_user(self.a).write({"version": gen_sensitive.CONSENTEMENT_VERSION})

    def test_une_autre_version_n_ouvre_rien(self):
        self.Consent._gen_set_consent(PORTEE, True)
        self.env["bf.gen.consent"].sudo().search([("user_id", "=", self.a.id)]).write(
            {"version": "2026-01-01"})
        self.assertFalse(self.Consent._gen_has_consent(PORTEE))

    def test_jamais_par_l_api_ni_en_superutilisateur(self):
        with gen_sensitive.appel_api():
            with self.assertRaises(AccessError):
                self.Consent.create({"scope": PORTEE})
        with self.assertRaises(AccessError):
            self.env["bf.gen.consent"].sudo().create({"scope": PORTEE, "user_id": self.a.id})
        self.assertFalse(self.env["bf.gen.consent"].sudo().search([("user_id", "=", self.a.id)]))

    def test_le_retrait_passe_par_l_api(self):
        self.Consent._gen_set_consent(PORTEE, True)
        with gen_sensitive.appel_api():
            self.Consent._gen_set_consent(PORTEE, False)
        self.assertFalse(self.Consent._gen_has_consent(PORTEE))

    def test_ni_l_administration_ni_personne_n_efface(self):
        self.Consent._gen_set_consent(PORTEE, True)
        ligne = self.env["bf.gen.consent"].sudo().search([("user_id", "=", self.a.id)])
        with self.assertRaises(AccessError):
            ligne.with_user(self.a).unlink()
        with self.assertRaises(AccessError):
            ligne.with_user(self.admin).unlink()
        self.assertTrue(ligne.exists())
        ligne.sudo().unlink()  # la procédure d'effacement sur demande
        self.assertFalse(ligne.exists())


@tagged("post_install", "-at_install", "verrou_gen")
class TestPorteDInstance(TransactionCase):
    """La porte d'instance ne s'ouvre pas par l'API (un Gen administrateur
    l'ouvrirait lui-même) ; la refermer passe partout."""

    def setUp(self):
        super().setUp()
        self.admin = new_test_user(self.env, login="porte_admin",
                                   groups="base.group_user,base.group_system")
        self.ICP = self.env["ir.config_parameter"]

    def test_ouvrir_par_l_api_refuse(self):
        with gen_sensitive.appel_api():
            with self.assertRaises(AccessError):
                self.ICP.with_user(self.admin).set_param(gen_sensitive.PARAM_INSTANCE, "bf_health")
        self.assertFalse(self.ICP.sudo().get_param(gen_sensitive.PARAM_INSTANCE))

    def test_renommer_une_autre_cle_refuse(self):
        autre = self.ICP.sudo().create({"key": "essai.autre", "value": "bf_health"})
        with gen_sensitive.appel_api():
            with self.assertRaises(AccessError):
                autre.with_user(self.admin).write({"key": gen_sensitive.PARAM_INSTANCE})

    def test_refermer_par_l_api_et_ouvrir_hors_api_permis(self):
        self.ICP.with_user(self.admin).set_param(gen_sensitive.PARAM_INSTANCE, "bf_health")
        self.assertEqual(self.ICP.sudo().get_param(gen_sensitive.PARAM_INSTANCE), "bf_health")
        with gen_sensitive.appel_api():
            self.ICP.with_user(self.admin).set_param(gen_sensitive.PARAM_INSTANCE, "")
        self.assertFalse(self.ICP.sudo().get_param(gen_sensitive.PARAM_INSTANCE))


@tagged("post_install", "-at_install", "verrou_gen")
class TestTitreDUneConversationPrivee(TransactionCase):
    """Le premier titre automatique
    envoyait au pont la question et 300 caractères de la réponse, conversation
    privée comprise. Une conversation privée ne demande plus de titre au pont."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.a = new_test_user(cls.env, login="titre_a", groups="base.group_user")

    def setUp(self):
        super().setUp()
        # Le titre relit la conversation sous un curseur neuf, comme en service :
        # celui de l'essai, pour qu'il la voie.
        self.registry.enter_test_mode(self.cr)
        self.addCleanup(self.registry.leave_test_mode)

    def _titrer(self, session):
        from ..controllers import main as main_ctrl
        self.env.flush_all()  # en service, la conversation est déjà commise
        with patch.object(main_ctrl.transport, "post", return_value={"title": "TITRE DU PONT"}) as post:
            main_ctrl._generate_smart_title(self.env.cr.dbname, session.id, session.name,
                                            "Mes médicaments ?", "Vous prenez…", "", "/tmp/absent.sock")
        session.invalidate_recordset()
        return post

    def test_privee_ne_part_pas_au_pont(self):
        session = self.env["claude.chat.session"].with_user(self.a).create(
            {"user_id": self.a.id, "name": "Mes médicaments ?", "origin": "web"})
        session.sudo().write({"gen_private": True})
        post = self._titrer(session)
        post.assert_not_called()
        self.assertEqual(session.name, "Mes médicaments ?", "elle garde le titre tiré de sa question")

    def test_temoin_publique_titree_par_le_pont(self):
        session = self.env["claude.chat.session"].with_user(self.a).create(
            {"user_id": self.a.id, "name": "Le devis", "origin": "web"})
        post = self._titrer(session)
        post.assert_called_once()
        self.assertEqual(session.name, "TITRE DU PONT")


@tagged("post_install", "-at_install", "verrou_gen")
class TestPieceEnAttente(HttpCase):
    """Une pièce
    de Gen EN ATTENTE (``res_id = 0``) se lisait par l'API externe sous une clé
    d'administrateur. Elle n'est plus lisible que par son auteur à l'API
    externe ; l'écran ne change pas. Vrais appels XML-RPC."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.a = new_test_user(cls.env, login="piece_a", password="piece_a_mdp", groups="base.group_user")
        cls.admin = new_test_user(cls.env, login="piece_admin", password="piece_admin_mdp",
                                  groups="base.group_user,base.group_system")
        Cle = cls.env["res.users.apikeys"]
        cls.cle_a = Cle.with_user(cls.a).sudo()._generate(None, "piece-a", None)
        cls.cle_admin = Cle.with_user(cls.admin).sudo()._generate(None, "piece-admin", None)
        cls.piece = cls.env["ir.attachment"].with_user(cls.a).create(
            {"name": "attente.txt", "raw": b"SECRETPJ", "res_model": "claude.chat.message", "res_id": 0})
        cls.ordinaire = cls.env["ir.attachment"].with_user(cls.a).create(
            {"name": "ordinaire.txt", "raw": b"x", "res_model": "res.partner", "res_id": 0})

    def rpc(self, user, cle, model, method, *args, **kw):
        return self.xmlrpc_object.execute_kw(self.env.cr.dbname, user.id, cle, model, method, list(args), kw)

    def test_l_administration_ne_la_lit_pas_par_l_api(self):
        import xmlrpc.client
        vus = self.rpc(self.admin, self.cle_admin, "ir.attachment", "search_read",
                       [("id", "in", [self.piece.id, self.ordinaire.id])], ["name"])
        self.assertEqual([v["id"] for v in vus], [self.ordinaire.id],
                         "témoin : une pièce en attente ordinaire reste lisible à l'administration")
        with self.assertRaises(xmlrpc.client.Fault):
            self.rpc(self.admin, self.cle_admin, "ir.attachment", "read", [self.piece.id], ["raw"])
        with self.assertRaises(xmlrpc.client.Fault):
            self.rpc(self.admin, self.cle_admin, "ir.attachment", "write", [self.piece.id],
                     {"index_content": "CONSIGNE GLISSÉE"})
        self.assertNotEqual(self.piece.sudo().index_content, "CONSIGNE GLISSÉE")

    def test_temoins_l_auteur_la_lit_a_l_api_et_a_l_ecran(self):
        lue = self.rpc(self.a, self.cle_a, "ir.attachment", "read", [self.piece.id], ["name"])
        self.assertEqual(lue[0]["name"], "attente.txt")
        self.authenticate("piece_a", "piece_a_mdp")
        r = self.url_open("/web/dataset/call_kw/ir.attachment/read", data=json.dumps({
            "jsonrpc": "2.0", "method": "call", "params": {
                "model": "ir.attachment", "method": "read", "args": [[self.piece.id], ["name"]],
                "kwargs": {}}}), headers={"Content-Type": "application/json"}).json()
        self.assertEqual(r["result"][0]["name"], "attente.txt")
        # À l'écran, l'administration la lit toujours (comportement d'Odoo inchangé).
        self.authenticate("piece_admin", "piece_admin_mdp")
        r = self.url_open("/web/dataset/call_kw/ir.attachment/search_read", data=json.dumps({
            "jsonrpc": "2.0", "method": "call", "params": {
                "model": "ir.attachment", "method": "search_read",
                "args": [[("id", "=", self.piece.id)], ["name"]], "kwargs": {}}}),
            headers={"Content-Type": "application/json"}).json()
        self.assertEqual([v["id"] for v in r["result"]], [self.piece.id])
