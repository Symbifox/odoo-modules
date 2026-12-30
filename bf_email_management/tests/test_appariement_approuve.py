"""Appariement approuvé depuis un appareil déjà apparié.

Chaque essai porte la valeur qui ferait passer une version fautive : le
réglage éteint, un code inconnu répété, un code juste APRÈS cinq ratés, une
demande refusée puis interrogée, un secret rejoué, une demande expirée, un
approbateur sans boîte, la page web sans jeton CSRF, l'approbateur révoqué.
"""
import json
import re
from datetime import timedelta

from odoo import fields
from odoo.tests import HttpCase, tagged

BASE = "/bf_email_management/mobile/v1"
PAIR = "/bf_email_management/pair"


@tagged("post_install", "-at_install")
class TestAppariementApprouve(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Users = cls.env["res.users"].with_context(no_reset_password=True)
        groupes = [(6, 0, [cls.env.ref("base.group_user").id])]
        cls.owner = Users.create({
            "name": "Approbatrice essai", "login": "appr.essai@test.invalid",
            "password": "appr.essai@test.invalid", "email": "appr.essai@test.invalid",
            "groups_id": groupes,
        })
        cls.sans_boite = Users.create({
            "name": "Sans boîte essai", "login": "sansboite.essai@test.invalid",
            "password": "sansboite.essai@test.invalid",
            "email": "sansboite.essai@test.invalid", "groups_id": groupes,
        })
        cls.env["bf.email.account"].sudo().create({
            "name": "Boîte appr essai", "user_id": cls.owner.id,
            "host": "imap.test.invalid", "port": 993,
            "login": "appr.essai@test.invalid", "password": "x", "state": "connected",
        })
        Device = cls.env["bf.email.mobile.device"]
        cls.approbateur = Device._issue(cls.owner.id, name="Téléphone d'approbation")
        cls.jeton_approbateur = cls.approbateur.device_token
        cls.sans_boite_appareil = Device._issue(cls.sans_boite.id, name="Poste sans boîte")
        cls.jeton_sans_boite = cls.sans_boite_appareil.device_token
        cls.env["ir.config_parameter"].sudo().set_param("bf_email.pairing_approval", "1")
        cls.Req = cls.env["bf.email.pairing.request"]

    # ------------------------------------------------------------ outils
    def _post(self, chemin, charge, jeton=None):
        entetes = {"Content-Type": "application/json"}
        if jeton:
            entetes["Authorization"] = "Bearer %s" % jeton
        r = self.url_open(BASE + chemin, data=json.dumps(charge).encode(),
                          headers=entetes, timeout=30)
        try:
            return r.status_code, r.json()
        except ValueError:
            return r.status_code, {}

    def _demarrer(self, nom="Thunderbird (linux)"):
        code, data = self._post("/auth/device/start",
                                {"device_name": nom, "platform": "linux"})
        self.assertEqual(code, 200, data)
        return data

    def _interroger(self, secret):
        return self._post("/auth/device/poll", {"device_code": secret})

    def _approuver(self, user_code, decision="allow", jeton=None):
        return self._post("/auth/device/approve",
                          {"user_code": user_code, "decision": decision},
                          jeton or self.jeton_approbateur)

    def _demande(self, secret):
        return self.Req.sudo().search(
            [("device_code_hash", "=", self.Req._hash(secret))])

    # ------------------------------------------------------------ essais
    def test_eteint_par_defaut_et_annonce_au_ping(self):
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param("bf_email.pairing_approval", "0")
        self.assertFalse(self.url_open(BASE + "/ping").json()["pairing_approval"])
        code, data = self._post("/auth/device/start", {"device_name": "X"})
        self.assertEqual((code, data.get("error")), (403, "disabled"))
        code, _data = self._post("/auth/device/lookup", {"user_code": "BCDF-GHJK"},
                                 self.jeton_approbateur)
        self.assertEqual(code, 403)
        icp.set_param("bf_email.pairing_approval", "1")
        self.assertTrue(self.url_open(BASE + "/ping").json()["pairing_approval"])
        # Le réglage se lit aussi par la façade des Réglages, et « non » tient.
        reglages = self.env["res.config.settings"].create({})
        self.assertTrue(reglages.bf_email_pairing_approval)
        reglages.bf_email_pairing_approval = False
        # Un module voisin (OnlyOffice, s'il est installé) sonde son serveur en
        # enregistrant les Réglages ; sa sonde n'a rien à voir ici.
        if "doc_server_demo" in reglages._fields:
            reglages.doc_server_demo = True
        reglages.set_values()
        self.assertEqual(icp.get_param("bf_email.pairing_approval"), "0")
        self.assertFalse(self.env["res.config.settings"].create({}).bf_email_pairing_approval)

    def test_parcours_complet_par_un_appareil(self):
        d = self._demarrer()
        self.assertRegex(d["user_code"], r"^[BCDFGHJKLMNPQRSTVWXZ]{4}-[BCDFGHJKLMNPQRSTVWXZ]{4}$")
        self.assertGreaterEqual(len(d["device_code"]), 40)
        # Seul le haché du secret est gardé.
        demande = self._demande(d["device_code"])
        self.assertEqual(len(demande), 1)
        self.assertNotIn(d["device_code"], json.dumps(demande.read()[0], default=str))
        self.assertEqual(self._interroger(d["device_code"])[1]["status"], "pending")
        self.assertEqual(self._interroger(d["device_code"])[1]["status"], "slow_down")
        # Le code s'essaie dans toutes ses formes tapées.
        code, details = self._post("/auth/device/lookup",
                                   {"user_code": d["user_code"].lower().replace("-", " ")},
                                   self.jeton_approbateur)
        self.assertEqual(code, 200, details)
        self.assertEqual(details["device_name"], "Thunderbird (linux)")
        self.assertEqual(details["ip"], "127.0.0.1")
        code, rep = self._approuver(d["user_code"])
        self.assertEqual((code, rep.get("ok")), (200, True), rep)
        demande.invalidate_recordset()
        demande.write({"last_poll": fields.Datetime.now() - timedelta(seconds=10)})
        avant = self.env["mail.message"].sudo().search_count(
            [("partner_ids", "in", self.owner.partner_id.ids)])
        code, fin = self._interroger(d["device_code"])
        self.assertEqual((code, fin["status"]), (200, "approved"), fin)
        self.assertEqual(fin["user_id"], self.owner.id)
        neuf = self.env["bf.email.mobile.device"]._resolve(fin["token"])
        self.assertEqual(neuf.user_id, self.owner)
        self.assertEqual(neuf.approved_by_device_id, self.approbateur)
        self.assertEqual(neuf.approved_via, "device")
        self.assertEqual(neuf.approval_ip, "127.0.0.1")
        self.assertFalse(neuf.sudo().device_token, "le jeton en clair doit être scellé")
        # La personne est avisée.
        apres = self.env["mail.message"].sudo().search_count(
            [("partner_ids", "in", self.owner.partner_id.ids)])
        self.assertEqual(apres, avant + 1)
        # Le secret ne sert qu'une fois.
        self.assertEqual(self._interroger(d["device_code"])[1]["status"], "invalid")
        self.assertEqual(self.env["bf.email.mobile.device"].sudo().search_count(
            [("approved_by_device_id", "=", self.approbateur.id)]), 1)

    def test_refus_ne_cree_aucun_appareil(self):
        d = self._demarrer("Poste refusé")
        avant = self.env["bf.email.mobile.device"].sudo().search_count([])
        code, rep = self._approuver(d["user_code"], decision="deny")
        self.assertEqual((code, rep.get("decision")), (200, "deny"))
        self.assertEqual(self._interroger(d["device_code"])[1]["status"], "refused")
        self.assertEqual(self.env["bf.email.mobile.device"].sudo().search_count([]), avant)
        # Une demande décidée ne se décide pas deux fois.
        self.assertEqual(self._approuver(d["user_code"])[0], 404)

    def test_cinq_codes_manques_ferment_la_porte_meme_au_bon(self):
        d = self._demarrer("Poste visé")
        for _i in range(5):
            code, _rep = self._post("/auth/device/lookup", {"user_code": "BCDF-GHJK"},
                                    self.jeton_approbateur)
            self.assertEqual(code, 404)
        code, rep = self._post("/auth/device/lookup", {"user_code": d["user_code"]},
                               self.jeton_approbateur)
        self.assertEqual((code, rep.get("error")), (429, "too_many_attempts"))
        self.assertEqual(self._approuver(d["user_code"])[0], 429)
        self.assertEqual(self._demande(d["device_code"]).state, "pending")
        # La fenêtre passée, l'appareil peut de nouveau essayer.
        self.approbateur.sudo().write({
            "pairing_failures_since": fields.Datetime.now() - timedelta(minutes=11)})
        self.assertEqual(self._post("/auth/device/lookup", {"user_code": d["user_code"]},
                                    self.jeton_approbateur)[0], 200)

    def test_demande_expiree(self):
        d = self._demarrer("Poste en retard")
        self._demande(d["device_code"]).write(
            {"expiry": fields.Datetime.now() - timedelta(seconds=1)})
        self.assertEqual(self._approuver(d["user_code"])[0], 404)
        self.assertEqual(self._interroger(d["device_code"])[1]["status"], "expired")
        self.assertFalse(self._demande(d["device_code"]))

    def test_une_approbation_non_reclamee_expire(self):
        d = self._demarrer("Poste distrait")
        self.assertEqual(self._approuver(d["user_code"])[0], 200)
        demande = self._demande(d["device_code"])
        # Approuvée, elle ne vit plus que deux minutes, même si la demande en
        # avait dix.
        reste = (demande.expiry - fields.Datetime.now()).total_seconds()
        self.assertLessEqual(reste, 121)
        demande.write({"expiry": fields.Datetime.now() - timedelta(seconds=1)})
        avant = self.env["bf.email.mobile.device"].sudo().search_count([])
        self.assertEqual(self._interroger(d["device_code"])[1]["status"], "expired")
        self.assertEqual(self.env["bf.email.mobile.device"].sudo().search_count([]), avant)

    def test_une_decision_absente_n_est_ni_oui_ni_non(self):
        d = self._demarrer("Poste indécis")
        for charge in ({"user_code": d["user_code"]},
                       {"user_code": d["user_code"], "decision": "ALLOW"}):
            code, rep = self._post("/auth/device/approve", charge, self.jeton_approbateur)
            self.assertEqual((code, rep.get("error")), (400, "bad_request"))
        self.assertEqual(self._demande(d["device_code"]).state, "pending")
        # Et ce n'est pas compté comme un code manqué.
        self.assertFalse(self.approbateur.pairing_failures)

    def test_trois_demandes_par_ip(self):
        for i in range(3):
            self._demarrer("Poste %s" % i)
        code, rep = self._post("/auth/device/start", {"device_name": "Quatrième"})
        self.assertEqual((code, rep.get("error")), (429, "too_many_requests"))

    def test_approbateur_sans_boite_refuse(self):
        d = self._demarrer("Poste pour sans-boîte")
        code, rep = self._approuver(d["user_code"], jeton=self.jeton_sans_boite)
        self.assertEqual((code, rep.get("error")), (403, "no_mailbox"))
        self.assertEqual(self._demande(d["device_code"]).state, "pending")

    def test_sans_jeton_rien(self):
        d = self._demarrer("Poste anonyme")
        self.assertEqual(self._post("/auth/device/lookup", {"user_code": d["user_code"]})[0], 401)
        self.assertEqual(self._post("/auth/device/approve",
                                    {"user_code": d["user_code"], "decision": "allow"})[0], 401)
        self.assertEqual(self._interroger("pas-un-secret")[1]["status"], "invalid")

    def test_page_web_approuve_avec_le_code_tape(self):
        d = self._demarrer("Poste par le web")
        # Sans session : la page renvoie à la connexion, rien n'est montré.
        r = self.url_open(PAIR, allow_redirects=False)
        self.assertIn(r.status_code, (302, 303))
        self.authenticate("appr.essai@test.invalid", "appr.essai@test.invalid")
        page = self.url_open(PAIR).text
        csrf = re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)
        # Sans jeton CSRF, Odoo refuse avant nous.
        r = self.url_open(PAIR, data={"user_code": d["user_code"], "decision": "allow"})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self._demande(d["device_code"]).state, "pending")
        # Le code tapé montre l'appareil, sans rien décider.
        r = self.url_open(PAIR, data={"csrf_token": csrf, "user_code": d["user_code"]})
        self.assertIn("Poste par le web", r.text)
        self.assertIn("127.0.0.1", r.text)
        self.assertEqual(self._demande(d["device_code"]).state, "pending")
        r = self.url_open(PAIR, data={"csrf_token": csrf, "user_code": d["user_code"],
                                      "decision": "allow"})
        self.assertEqual(r.status_code, 200)
        demande = self._demande(d["device_code"])
        self.assertEqual((demande.state, demande.approved_via, demande.user_id),
                         ("approved", "web", self.owner))
        demande.write({"last_poll": False})
        fin = self._interroger(d["device_code"])[1]
        neuf = self.env["bf.email.mobile.device"]._resolve(fin["token"])
        self.assertEqual((neuf.approved_via, neuf.approved_by_device_id.id), ("web", False))

    def test_page_web_compte_ses_echecs(self):
        d = self._demarrer("Poste visé par le web")
        self.authenticate("appr.essai@test.invalid", "appr.essai@test.invalid")
        csrf = re.search(r'name="csrf_token" value="([^"]+)"',
                         self.url_open(PAIR).text).group(1)
        for _i in range(5):
            self.url_open(PAIR, data={"csrf_token": csrf, "user_code": "BCDF-GHJK"})
        r = self.url_open(PAIR, data={"csrf_token": csrf, "user_code": d["user_code"],
                                      "decision": "allow"})
        self.assertNotIn("Poste visé par le web", r.text)
        self.assertEqual(self._demande(d["device_code"]).state, "pending")

    def test_pas_de_code_tout_rempli_par_lien(self):
        d = self._demarrer("Poste du lien")
        self.authenticate("appr.essai@test.invalid", "appr.essai@test.invalid")
        r = self.url_open(PAIR + "?user_code=%s&decision=allow" % d["user_code"])
        self.assertNotIn("Poste du lien", r.text)
        self.assertEqual(self._demande(d["device_code"]).state, "pending")

    def test_purge_des_demandes_mortes(self):
        d = self._demarrer("Poste oublié")
        self._demande(d["device_code"]).write(
            {"expiry": fields.Datetime.now() - timedelta(days=2)})
        self._demarrer("Poste suivant")
        self.assertFalse(self._demande(d["device_code"]))

    # ------------------------------------------------ cas limites
    def _apparier(self, nom, jeton=None):
        """Un poste neuf apparié de bout en bout ; rend (appareil, jeton)."""
        d = self._demarrer(nom)
        code, rep = self._approuver(d["user_code"], jeton=jeton)
        self.assertEqual(code, 200, rep)
        fin = self._interroger(d["device_code"])[1]
        self.assertEqual(fin["status"], "approved", fin)
        return self.env["bf.email.mobile.device"]._resolve(fin["token"]), fin["token"]

    def test_revoquer_l_approbateur_revoque_ce_qu_il_a_approuve(self):
        Device = self.env["bf.email.mobile.device"]
        neuf, jeton = self._apparier("Poste à révoquer")
        autre, jeton_autre = self._apparier("Poste à supprimer")
        # 🔴 La révocation descend.
        self.approbateur.sudo().write({"active": False, "push_endpoint": False})
        self.assertFalse(Device._resolve(jeton))
        self.assertFalse(Device._resolve(jeton_autre))
        # Supprimer l'approbateur aussi (la trace ne doit pas sauter avant).
        self.approbateur.sudo().write({"active": True})
        autre.sudo().write({"active": True})
        self.approbateur.sudo().unlink()
        self.assertFalse(Device._resolve(jeton_autre))

    def test_l_expiration_pour_inactivite_ne_descend_pas(self):
        Device = self.env["bf.email.mobile.device"]
        neuf, jeton = self._apparier("Poste d'un oublieux")
        self.env.cr.execute("UPDATE bf_email_mobile_device SET last_seen = %s WHERE id = %s",
                            (fields.Datetime.now() - timedelta(days=200), self.approbateur.id))
        self.approbateur.invalidate_recordset()
        self.assertFalse(Device._resolve(self.jeton_approbateur))
        self.assertEqual(Device._resolve(jeton), neuf)

    def test_un_appareil_approuve_n_en_approuve_pas_d_autre(self):
        neuf, jeton = self._apparier("Premier maillon")
        d = self._demarrer("Deuxième maillon")
        code, rep = self._approuver(d["user_code"], jeton=jeton)
        self.assertEqual((code, rep.get("error")), (403, "chain_refused"))
        self.assertEqual(self._demande(d["device_code"]).state, "pending")
        # Refuser, lui, reste permis : ce n'est pas une porte.
        self.assertEqual(self._approuver(d["user_code"], "deny", jeton=jeton)[0], 200)

    def test_deux_approbations_par_jour(self):
        self._apparier("Premier du jour")
        self._apparier("Deuxième du jour")
        d = self._demarrer("Troisième du jour")
        code, rep = self._approuver(d["user_code"])
        self.assertEqual((code, rep.get("error")), (403, "approval_limit"))
        self.assertEqual(self._demande(d["device_code"]).state, "pending")
        # Une approbation pas encore réclamée compte aussi.
        self.env["bf.email.mobile.device"].sudo().search(
            [("approved_by_device_id", "=", self.approbateur.id)]).write(
            {"approved_by_device_id": False})
        self.assertEqual(self._approuver(d["user_code"])[0], 200)
        e = self._demarrer("Quatrième du jour")
        self.assertEqual(self._approuver(e["user_code"])[0], 200)
        f = self.Req._start("Cinquième", "linux", "10.0.0.9")[1]
        self.assertEqual(self._approuver(f["user_code"])[1].get("error"), "approval_limit")
        # Le lendemain, la porte se rouvre.
        self.env.cr.execute(
            "UPDATE bf_email_mobile_device SET create_date = create_date - interval '25 hours'")
        self.env.cr.execute(
            "UPDATE bf_email_pairing_request SET state = 'consumed' WHERE state = 'approved'")
        self.env.invalidate_all()
        self.assertEqual(self._approuver(f["user_code"])[0], 200)

    def test_avis_par_courriel_quand_les_notifications_sont_dans_odoo(self):
        self.owner.sudo().notification_type = "inbox"
        # Une base vierge n'a ni adresse de société ni expéditeur par défaut :
        # l'essai pose la première, qu'une vraie instance a toujours.
        self.owner.company_id.sudo().email = "societe.essai@test.invalid"
        avant = self.env["mail.mail"].sudo().search_count(
            [("email_to", "ilike", "appr.essai@test.invalid")])
        self._apparier("Poste à signaler")
        mails = self.env["mail.mail"].sudo().search(
            [("email_to", "ilike", "appr.essai@test.invalid")])
        self.assertEqual(len(mails), avant + 1)
        self.assertIn("Poste à signaler", mails[0].body_html)
        self.assertTrue(mails[0].email_from)

    def test_annuler_libere_la_place(self):
        secrets_ = [self._demarrer("Poste %s" % i)["device_code"] for i in range(3)]
        self.assertEqual(self._post("/auth/device/start", {"device_name": "Trop"})[0], 429)
        code, rep = self._post("/auth/device/cancel", {"device_code": secrets_[0]})
        self.assertEqual((code, rep), (200, {"ok": True}))
        self.assertFalse(self._demande(secrets_[0]))
        self._demarrer("Enfin")
        # Même réponse pour un secret inconnu ou mal typé ; rien d'autre ne bouge.
        for charge in ({"device_code": "inconnu"}, {"device_code": 12}, {}):
            self.assertEqual(self._post("/auth/device/cancel", charge), (200, {"ok": True}))
        self.assertTrue(self._demande(secrets_[1]))
        # Une demande approuvée ne s'annule pas : sa réclamation reste due.
        self.assertEqual(self._approuver(
            self._demande(secrets_[1]).user_code)[0], 200)
        self._post("/auth/device/cancel", {"device_code": secrets_[1]})
        self.assertEqual(self._demande(secrets_[1]).state, "approved")

    def test_un_corps_mal_type_ne_fait_pas_d_erreur_500(self):
        code, d = self._post("/auth/device/start", {"device_name": 12, "platform": ["x"]})
        self.assertEqual(code, 200, d)
        for valeur in (12, ["x"], {"a": 1}, None):
            code, rep = self._interroger(valeur)
            self.assertEqual((code, rep.get("status")), (200, "invalid"))

    def test_un_usager_portail_ne_cherche_rien(self):
        d = self._demarrer("Poste vu du portail")
        self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Portail essai", "login": "portail.essai@test.invalid",
            "password": "portail.essai@test.invalid",
            "groups_id": [(6, 0, [self.env.ref("base.group_portal").id])],
        })
        self.authenticate("portail.essai@test.invalid", "portail.essai@test.invalid")
        page = self.url_open(PAIR).text
        self.assertNotIn('name="user_code"', page)
        self.assertNotIn("<form", page)
        self.assertEqual(self._demande(d["device_code"]).state, "pending")

    def test_session_ouverte_par_un_jeton_approuve_au_nom_du_poste(self):
        from odoo.http import root
        neuf, _jeton = self._apparier("Poste né d'une approbation")
        d = self._demarrer("Poste par une session de jeton")
        self.authenticate("appr.essai@test.invalid", "appr.essai@test.invalid")
        csrf = re.search(r'name="csrf_token" value="([^"]+)"',
                         self.url_open(PAIR).text).group(1)
        # La session porte maintenant un poste né d'une approbation : refus.
        self.session["bf_email_device_id"] = neuf.id
        root.session_store.save(self.session)
        r = self.url_open(PAIR, data={"csrf_token": csrf, "user_code": d["user_code"],
                                      "decision": "allow"})
        self.assertIn("cannot approve another one", r.text)
        self.assertEqual(self._demande(d["device_code"]).state, "pending")
        # Portée par l'approbateur d'origine : approuvée, et à son nom.
        self.session["bf_email_device_id"] = self.approbateur.id
        root.session_store.save(self.session)
        self.url_open(PAIR, data={"csrf_token": csrf, "user_code": d["user_code"],
                                  "decision": "allow"})
        demande = self._demande(d["device_code"])
        self.assertEqual((demande.state, demande.approver_device_id, demande.approved_via),
                         ("approved", self.approbateur, "device"))

    # ------------------------------------------------ session du poste
    def _session_du_poste(self, appareil):
        from odoo.http import root
        self.authenticate("appr.essai@test.invalid", "appr.essai@test.invalid")
        self.session["bf_email_device_id"] = appareil.id
        root.session_store.save(self.session)

    def test_une_session_de_jeton_n_apparie_pas_par_consentement(self):
        """F1 : sans cette garde, un jeton volé se donnait par la page de
        consentement un héritier sans lignée, hors de toutes les bornes."""
        defi = "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"
        url = (BASE + "/auth/start?mode=code&code_challenge=%s"
               "&code_challenge_method=S256&device_name=Heritier" % defi)
        # Une session ouverte par le mot de passe voit la page de consentement.
        self.authenticate("appr.essai@test.invalid", "appr.essai@test.invalid")
        self.assertIn('name="decision"', self.url_open(url).text)
        # Ouverte par le jeton d'un poste : refus, sans formulaire.
        self._session_du_poste(self.approbateur)
        page = self.url_open(url).text
        self.assertNotIn('name="decision"', page)
        self.assertIn("sign in with your password", page)

    def test_un_appareil_revoque_ne_se_retablit_pas(self):
        """F2 : la personne (ou une session à son nom) révoque, mais ne
        ressuscite pas : sinon le jeton volé et ses descendants revivaient."""
        from odoo.exceptions import AccessError
        neuf, jeton = self._apparier("Poste à ne pas ressusciter")
        mien = self.approbateur.with_user(self.owner)
        mien.write({"active": False})
        self.assertFalse(self.env["bf.email.mobile.device"]._resolve(jeton))
        with self.assertRaises(AccessError):
            mien.with_context(active_test=False).write({"active": True})
        with self.assertRaises(AccessError):
            neuf.with_user(self.owner).with_context(active_test=False).write({"active": True})
        # Écrire sur un appareil vivant reste permis.
        autre = self.env["bf.email.mobile.device"]._issue(self.owner.id, name="Vivant")
        autre.with_user(self.owner).write({"name": "Renommé", "active": True})

    def test_un_approbateur_revoque_avant_la_reclamation_ne_donne_rien(self):
        """F5 : l'approbation tombe avec l'appareil qui l'a donnée."""
        Device = self.env["bf.email.mobile.device"]
        d = self._demarrer("Poste réclamé trop tard")
        self.assertEqual(self._approuver(d["user_code"])[0], 200)
        avant = Device.sudo().with_context(active_test=False).search_count([])
        self.approbateur.sudo().write({"active": False})
        # La cascade refuse elle-même l'approbation, avant toute réclamation.
        self.assertEqual(self._demande(d["device_code"]).state, "refused")
        self.assertEqual(self._interroger(d["device_code"])[1]["status"], "refused")
        # Même si la cascade n'a pas touché la demande (révoqué sans elle).
        self.approbateur.sudo().with_context(active_test=False).write({"active": True})
        e = self._demarrer("Poste réclamé trop tard, bis")
        self.assertEqual(self._approuver(e["user_code"])[0], 200)
        self.approbateur.sudo().with_context(bf_email_sans_descendants=True).write(
            {"active": False})
        self.assertEqual(self._demande(e["device_code"]).state, "approved")
        self.assertEqual(self._interroger(e["device_code"])[1]["status"], "refused")
        self.assertEqual(Device.sudo().with_context(active_test=False).search_count([]), avant)

    def test_une_approbation_expiree_ne_compte_plus(self):
        """F8 : une approbation jamais réclamée ne prend pas la place du jour."""
        for nom in ("Oublié 1", "Oublié 2"):
            d = self._demarrer(nom)
            self.assertEqual(self._approuver(d["user_code"])[0], 200)
            self._demande(d["device_code"]).write(
                {"expiry": fields.Datetime.now() - timedelta(seconds=1)})
        f = self.Req._start("Troisième", "linux", "10.0.0.7")[1]
        self.assertEqual(self._approuver(f["user_code"])[0], 200)

    def test_l_avis_dit_que_la_revocation_descend(self):
        self.owner.sudo().notification_type = "inbox"
        self._apparier("Poste prévenu")
        mail = self.env["mail.mail"].sudo().search(
            [("email_to", "ilike", "appr.essai@test.invalid")], limit=1)
        self.assertIn("will also revoke this new device", mail.body_html)

    # ------------------------------------------------ mutants survivants
    def _csrf_web(self, login):
        self.authenticate(login, login)
        return re.search(r'name="csrf_token" value="([^"]+)"',
                         self.url_open(PAIR).text).group(1)

    def test_page_web_refuse_un_approbateur_sans_boite(self):
        """L20 : la page web vérifie la boîte de qui approuve, comme l'API."""
        d = self._demarrer("Poste pour sans-boîte, par le web")
        csrf = self._csrf_web("sansboite.essai@test.invalid")
        self.url_open(PAIR, data={"csrf_token": csrf, "user_code": d["user_code"],
                                  "decision": "allow"})
        self.assertEqual(self._demande(d["device_code"]).state, "pending")

    def test_un_usager_archive_avant_la_reclamation_ne_recoit_rien(self):
        """L22 : approuvée, puis la personne quitte : pas de jeton."""
        Device = self.env["bf.email.mobile.device"]
        d = self._demarrer("Poste d'un départ")
        self.assertEqual(self._approuver(d["user_code"])[0], 200)
        avant = Device.sudo().with_context(active_test=False).search_count([])
        self.owner.sudo().active = False
        code, fin = self._interroger(d["device_code"])
        self.assertEqual((code, fin.get("status"), fin.get("token")), (200, "refused", None))
        self.assertEqual(Device.sudo().with_context(active_test=False).search_count([]), avant)

    def test_deux_approbations_web_par_jour(self):
        """R4 : le plafond vaut aussi pour la personne en session web."""
        csrf = self._csrf_web("appr.essai@test.invalid")
        demandes = [self.Req._start("Web %s" % i, "linux", "10.0.1.%s" % i)[1]
                    for i in range(3)]
        for d in demandes[:2]:
            self.url_open(PAIR, data={"csrf_token": csrf, "user_code": d["user_code"],
                                      "decision": "allow"})
            self.assertEqual(self._demande(d["device_code"]).state, "approved")
            # Réclamée : elle compte désormais comme appareil né, plus comme attente.
            self.assertEqual(self._interroger(d["device_code"])[1]["status"], "approved")
        r = self.url_open(PAIR, data={"csrf_token": csrf, "user_code": demandes[2]["user_code"],
                                      "decision": "allow"})
        self.assertIn("two devices in the last 24 hours", r.text)
        self.assertEqual(self._demande(demandes[2]["device_code"]).state, "pending")
