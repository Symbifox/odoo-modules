"""L'extension de navigateur : arrivées, détails, avis à retirer, Vu et Reporter.

Chaque essai porte la valeur qui ferait passer une version fautive : la boîte
entière annoncée au premier appel, un envoi en masse que l'avis d'Odoo tait,
une règle « pas d'avis », un compte dont l'avis est éteint, le courriel d'une
collègue, le mode « ne pas déranger », un report échu jamais rappelé, et un
« Vu » qui écrirait sur la ligne.
"""
import json
from datetime import timedelta
from unittest.mock import patch

from odoo import fields

from odoo.tests import HttpCase, tagged

from .common import build_rfc822
from ..models import bf_email_navigateur as navigateur

BASE = "/bf_email_management/mobile/v1"


@tagged("post_install", "-at_install")
class TestExtensionNavigateur(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Users = cls.env["res.users"].with_context(no_reset_password=True)
        groupe = cls.env.ref("base.group_user")
        cls.owner = Users.create({
            "name": "Porteur Navigateur", "login": "nav.owner@test.invalid",
            "password": "nav.owner@test.invalid", "email": "nav.owner@test.invalid",
            "groups_id": [(6, 0, [groupe.id])],
        })
        cls.voisin = Users.create({
            "name": "Voisine Navigateur", "login": "nav.voisine@test.invalid",
            "password": "nav.voisine@test.invalid",
            "email": "nav.voisine@test.invalid",
            "groups_id": [(6, 0, [groupe.id])],
        })
        Compte = cls.env["bf.email.account"]
        cls.compte = Compte.create({
            "name": "Boîte principale", "user_id": cls.owner.id,
            "host": "imap.test.invalid", "port": 993, "login": cls.owner.email,
            "password": "x", "state": "connected", "popup_mode": "transient",
            "popup_skip_bulk": True, "popup_snooze_minutes": 45,
            "popup_color": "blue" if "blue" in dict(
                Compte._fields["popup_color"].selection) else False,
        })
        cls.compte_muet = Compte.create({
            "name": "Boîte sans avis", "user_id": cls.owner.id,
            "host": "imap.test.invalid", "port": 993,
            "login": "muet." + cls.owner.email, "password": "x",
            "state": "connected", "popup_mode": "none",
        })
        cls.compte_voisin = Compte.create({
            "name": "Boîte voisine", "user_id": cls.voisin.id,
            "host": "imap.test.invalid", "port": 993, "login": cls.voisin.email,
            "password": "x", "state": "connected", "popup_mode": "transient",
        })
        # 🔴 Les règles par défaut d'une base peuvent s'appliquer à la
        # création et traiter d'office une infolettre et un « noreply@ ». Un essai qui les laisse
        # actives passe parce que la ligne est traitée, pas pour ce qu'il
        # prétend mesurer. Désactivées dans la transaction de l'essai, APRÈS la création des
        # comptes, qui sème les règles par défaut de la personne.
        cls.env["bf.email.rule"].sudo().search([]).write({"active": False})
        cls.ancien = cls._courriel(cls.owner, cls.compte, "Ancien")
        cls.device = cls.env["bf.email.mobile.device"]._issue(
            cls.owner.id, name="Brave (linux)")
        cls.env.cr.flush()

    _n = 0

    @classmethod
    def _courriel(cls, user, compte, sujet, expediteur="client@test.invalid",
                  **extra):
        cls._n += 1
        vals = {
            "subject": sujet, "email_from": expediteur, "email_to": user.email,
            "direction": "in", "status": "new", "source": "imap",
            "account_id": compte.id, "user_id": user.id, "imap_in_inbox": True,
            "message_id_header": "<nav-%s-%s@test.invalid>" % (cls._n, user.id),
            "date": "2026-12-02 15:00:00",
            "raw_rfc822": build_rfc822(sujet, expediteur, user.email, "Bonjour."),
        }
        vals.update(extra)
        return cls.env["bf.email"].with_user(user).sudo().create(vals)

    def _masse(self, sujet):
        """Un envoi en masse par l'EN-TÊTE (`List-Unsubscribe`), d'un expéditeur
        ordinaire. ⚠️ Pas « noreply@ » : les règles par défaut d'une base
        peuvent classer ce courriel-là et le TRAITER d'office,
        et l'essai passait alors parce que la ligne était traitée, pas parce que
        le compte tait les envois en masse."""
        return self._courriel(
            self.owner, self.compte, sujet, expediteur="lettres@infolettre.test",
            raw_headers="List-Unsubscribe: <mailto:desabonner@infolettre.test>\r\n")

    def _est_une_masse_en_boite(self, masse):
        """La condition de l'essai : envoi en masse, ET encore à annoncer."""
        self.assertTrue(masse.is_bulk, "le cas d'essai doit être un envoi en masse")
        self.assertFalse(masse.is_handled, "le cas d'essai ne doit pas être traité d'office")
        self.assertEqual(masse.status, "new")
        self.assertFalse(masse.bf_no_popup)

    # ------------------------------------------------------------ outils
    def _auth(self):
        return {"Authorization": "Bearer %s" % self.device.device_token}

    def _get(self, route, **params):
        q = "&".join("%s=%s" % (k, v) for k, v in params.items() if v is not None)
        return self.url_open("%s/extension/%s?%s" % (BASE, route, q),
                             headers=self._auth(), timeout=30)

    def _arrivees(self, since=None, open_ids=None, top=None):
        reponse = self._get(
            "arrivals", since=since, top=top,
            open=",".join(str(i) for i in open_ids) if open_ids is not None else None)
        self.assertEqual(reponse.status_code, 200, reponse.text)
        return reponse.json()

    def _plancher(self):
        data = self._arrivees()
        self.assertTrue(data["reset"])
        return data["cursor"]

    @staticmethod
    def _ids(data):
        return [item[0] for item in data["items"]]

    def _details(self, ids, detail=None):
        reponse = self._get("rows", ids=",".join(str(i) for i in ids), detail=detail)
        self.assertEqual(reponse.status_code, 200, reponse.text)
        return reponse.json()["rows"]

    def _poster(self, route, corps):
        return self.url_open(
            "%s/extension/%s" % (BASE, route), data=json.dumps(corps),
            headers=dict(self._auth(), **{"Content-Type": "application/json"}),
            timeout=30)

    def _reveiller(self, ligne):
        """Le vrai cron de réveil, sans le miroir IMAP (une base d'essai peut porter
        des comptes réels : aucune connexion ne doit partir d'un essai)."""
        Email = type(self.env["bf.email"])
        with patch.object(Email, "_imap_mirror_account", lambda self, account: None):
            self.env["bf.email"]._cron_imap_mirror()
        ligne.invalidate_recordset()

    # ---------------------------------------------------------- le plancher
    def test_le_premier_appel_ne_rend_que_le_plancher(self):
        """Une extension qu'on vient d'apparier n'annonce pas la boîte entière."""
        data = self._arrivees()
        self.assertTrue(data["reset"])
        self.assertEqual(data["items"], [])
        self.assertGreaterEqual(data["cursor"], self.ancien.id)
        self.assertIn("inbox_unread", data["counts"])

    def test_un_reveil_d_avant_l_appariement_est_appris_pas_annonce(self):
        """Le premier appel rend ce qui est DÉJÀ dans la fenêtre (un report
        réveillé avant l'appariement) : le client l'apprend sans l'annoncer."""
        ligne = self._courriel(self.owner, self.compte, "Réveillé avant", status="read")
        ligne.sudo().write({"snooze_woken_at": fields.Datetime.now()})
        self.env.flush_all()
        data = self._arrivees()
        self.assertTrue(data["reset"])
        self.assertEqual(self._ids(data), [ligne.id])
        self.assertTrue(data["items"][0][1])

    def test_un_plancher_plus_haut_que_la_base_repart_de_zero(self):
        """Un plancher venu d'une autre base, ou d'une base restaurée : le client
        doit le savoir pour repartir, pas seulement recevoir une liste vide."""
        data = self._arrivees(since=10 ** 9)
        self.assertTrue(data["reset"])
        self.assertEqual(data["items"], [])
        self.assertLess(data["cursor"], 10 ** 9)

    def test_un_plancher_illisible_ou_negatif_est_un_400(self):
        for since in ("abc", "-5", "true"):
            with self.subTest(since=since):
                self.assertEqual(self._get("arrivals", since=since).status_code, 400)

    def test_sans_jeton_401(self):
        reponse = self.url_open("%s/extension/arrivals" % BASE, timeout=30)
        self.assertEqual(reponse.status_code, 401)

    # ------------------------------------------------- ce qui fait surface
    def test_un_courriel_neuf_fait_surface_et_se_detaille(self):
        plancher = self._plancher()
        neuf = self._courriel(self.owner, self.compte, "Soumission urgente")
        self.env.flush_all()
        data = self._arrivees(since=plancher)
        self.assertFalse(data["reset"])
        self.assertEqual(data["items"], [[neuf.id, None]])
        self.assertEqual(data["total"], 1)
        [ligne] = self._details([neuf.id])
        self.assertEqual(ligne["id"], neuf.id)
        self.assertEqual(ligne["subject"], "Soumission urgente")
        self.assertEqual(ligne["account_label"], "Boîte principale")
        self.assertFalse(ligne["sticky"])

    def test_plus_recents_d_abord(self):
        plancher = self._plancher()
        a = self._courriel(self.owner, self.compte, "Premier")
        b = self._courriel(self.owner, self.compte, "Second")
        self.env.flush_all()
        self.assertEqual(self._ids(self._arrivees(since=plancher)), [b.id, a.id])

    def test_la_fenetre_tient_deux_jours_pas_plus(self):
        """🔴 Le client se souvient TROIS jours (``DEJA_JOURS``) : une fenêtre
        plus longue que sa mémoire lui ferait réannoncer ce qu'il a oublié. Les
        deux bords sont mesurés à une heure près."""
        plancher = self._plancher()
        dedans = self._courriel(self.owner, self.compte, "Il y a 47 heures")
        dehors = self._courriel(self.owner, self.compte, "Il y a 49 heures")
        self.env.flush_all()
        maintenant = fields.Datetime.now()
        for ligne, heures in ((dedans, 47), (dehors, 49)):
            self.env.cr.execute("UPDATE bf_email SET create_date = %s WHERE id = %s",
                                [maintenant - timedelta(hours=heures), ligne.id])
        self.assertEqual(self._ids(self._arrivees(since=plancher)), [dedans.id])

    def test_un_reveil_n_est_pas_pousse_dehors_par_la_borne(self):
        """Un réveil garde son ANCIEN identifiant : sous une borne commune triée
        par identifiant, les neufs le poussaient dehors ."""
        ancien = self._courriel(self.owner, self.compte, "Reporté la semaine passée",
                                status="read")
        self.env.flush_all()
        plancher = self._plancher()
        neufs = [self._courriel(self.owner, self.compte, "Neuf %s" % i) for i in range(3)]
        ancien.sudo().write({"snooze_woken_at": fields.Datetime.now()})
        self.env.flush_all()
        with patch.object(navigateur, "CANDIDATS_MAX", 2):
            data = self._arrivees(since=plancher)
        self.assertIn(ancien.id, self._ids(data))
        self.assertTrue(data["truncated"], "la borne des neufs est atteinte, et dite")
        self.assertEqual(len([i for i in self._ids(data) if i in {n.id for n in neufs}]), 2)

    def test_mode_for_reste_l_autorite_apres_le_prefiltre(self):
        """``PREFILTRE`` ne fait qu'alléger la borne : ce que ``_mode_for`` tait
        (aujourd'hui ou par une règle qu'on lui ajoutera) ne sort pas, même si
        le SQL l'a laissé passer."""
        plancher = self._plancher()
        tu = self._courriel(self.owner, self.compte, "Tu par une règle future")
        garde = self._courriel(self.owner, self.compte, "Gardé")
        self.env.flush_all()
        Popup = type(self.env["bf.email.popup"])
        origine = Popup._mode_for

        def mode_for(popup, rec):
            return "none" if rec.id == tu.id else origine(popup, rec)

        with patch.object(Popup, "_mode_for", mode_for):
            data = self._arrivees(since=plancher)
            details = self._details([tu.id, garde.id])
        self.assertEqual(self._ids(data), [garde.id])
        self.assertEqual([r["id"] for r in details], [garde.id])

    def test_ce_que_l_avis_tait_n_occupe_pas_la_borne(self):
        plancher = self._plancher()
        vrai = self._courriel(self.owner, self.compte, "Une vraie personne")
        for i in range(3):
            self._masse("Infolettre %s" % i)
            self._courriel(self.owner, self.compte, "Battement %s" % i, bf_no_popup=True)
            self._courriel(self.owner, self.compte_muet, "Compte muet %s" % i)
        self.env.flush_all()
        with patch.object(navigateur, "CANDIDATS_MAX", 1):
            data = self._arrivees(since=plancher)
        self.assertEqual(self._ids(data), [vrai.id])

    def test_une_base_restauree_sous_le_haut_vu_repart_de_zero(self):
        """Le client a vu jusqu'à ``top`` ; la base restaurée n'y monte plus :
        les identifiants suivants seraient pris pour déjà vus."""
        sommet = self._plancher()
        data = self._arrivees(since=sommet, top=sommet + 500)
        self.assertTrue(data["reset"])
        self.assertFalse(self._arrivees(since=sommet, top=sommet)["reset"])

    def test_le_detail_suit_le_reglage_du_poste(self):
        """Loi 25 : ce que le poste n'affichera pas ne quitte pas le serveur."""
        ligne = self._courriel(self.owner, self.compte, "Soumission confidentielle")
        self.env.flush_all()
        [discret] = self._details([ligne.id], detail="discret")
        self.assertEqual(set(discret), {"id", "sticky"})
        [expediteur] = self._details([ligne.id], detail="expediteur")
        self.assertNotIn("preview", expediteur)
        self.assertEqual(expediteur["subject"], "Soumission confidentielle")
        [extrait] = self._details([ligne.id], detail="extrait")
        self.assertIn("preview", extrait)
        [defaut] = self._details([ligne.id])
        self.assertNotIn("preview", defaut, "par défaut : pas d'extrait")

    def test_ce_que_l_avis_d_odoo_tait_reste_tu(self):
        """Envoi en masse, règle « pas d'avis », compte à l'avis éteint."""
        plancher = self._plancher()
        masse = self._masse("Infolettre")
        regle = self._courriel(self.owner, self.compte, "Battement",
                               bf_no_popup=True)
        muet = self._courriel(self.owner, self.compte_muet, "Compte muet")
        vrai = self._courriel(self.owner, self.compte, "Une vraie personne")
        self.env.flush_all()
        self._est_une_masse_en_boite(masse)
        data = self._arrivees(since=plancher)
        self.assertEqual(self._ids(data), [vrai.id])
        self.assertEqual(data["total"], 1)
        self.assertEqual([r["id"] for r in self._details([masse.id, regle.id, muet.id,
                                                          vrai.id])], [vrai.id])

    def test_la_masse_fait_surface_si_le_compte_ne_la_tait_pas(self):
        """Le réglage du compte décide, pas une règle de l'extension."""
        self.compte.write({"popup_skip_bulk": False})
        plancher = self._plancher()
        masse = self._masse("Infolettre voulue")
        self.env.flush_all()
        self._est_une_masse_en_boite(masse)
        self.assertIn(masse.id, self._ids(self._arrivees(since=plancher)))

    def test_lu_traite_sortant_ou_en_sourdine_ne_fait_pas_surface(self):
        plancher = self._plancher()
        sourdine = self._courriel(self.owner, self.compte, "Fil en sourdine",
                                  is_muted=True)
        lu = self._courriel(self.owner, self.compte, "Déjà lu", status="read")
        traite = self._courriel(self.owner, self.compte, "Déjà traité",
                                is_handled=True)
        sortant = self._courriel(self.owner, self.compte, "Envoyé",
                                 direction="out")
        temoin = self._courriel(self.owner, self.compte, "Témoin")
        self.env.flush_all()
        self.assertEqual(self._ids(self._arrivees(since=plancher)), [temoin.id])

    def test_la_boite_d_une_collegue_reste_invisible(self):
        plancher = self._plancher()
        autre = self._courriel(self.voisin, self.compte_voisin, "Pour la voisine")
        self.env.flush_all()
        data = self._arrivees(since=plancher)
        self.assertNotIn(autre.id, self._ids(data))
        self.assertEqual(self._details([autre.id]), [])
        # Et son identifiant ne fait pas même avancer le curseur du porteur.
        self.assertLess(data["cursor"], autre.id)

    def test_un_dossier_suivi_rend_l_avis_persistant(self):
        self.compte.popup_sticky_folders = "Clients"
        plancher = self._plancher()
        # Rangé hors de l'INBOX par une règle du serveur : c'est le cas que le
        # dossier suivi existe pour annoncer.
        suivi = self._courriel(self.owner, self.compte, "Dans Clients",
                               imap_folder="Clients", imap_in_inbox=False)
        self.env.flush_all()
        self.assertEqual(self._ids(self._arrivees(since=plancher)), [suivi.id])
        self.assertTrue(self._details([suivi.id])[0]["sticky"])

    # ------------------------------------------------------- le report échu
    def test_un_report_echu_est_rappele_meme_lu_et_sous_le_plancher(self):
        """L'avis d'Odoo rappelle un report échu (``wake=True``). Le courriel
        revient sous son ANCIEN identifiant, souvent déjà ouvert."""
        ligne = self._courriel(self.owner, self.compte, "Reporté puis échu",
                               status="read")
        self.env.flush_all()
        plancher = self._plancher()
        self.assertGreaterEqual(plancher, ligne.id)
        ligne.sudo().write({
            "is_handled": True,
            "snoozed_until": fields.Datetime.now() - timedelta(minutes=1),
        })
        self.assertEqual(self._arrivees(since=plancher)["items"], [],
                         "encore reporté : rien")
        self._reveiller(ligne)
        self.assertFalse(ligne.is_handled)
        self.assertTrue(ligne.snooze_woken_at, "le cron pose la trace du réveil")
        self.env.flush_all()
        data = self._arrivees(since=plancher, open_ids=[ligne.id])
        self.assertEqual(self._ids(data), [ligne.id])
        self.assertTrue(data["items"][0][1], "marqué comme un réveil")
        self.assertEqual(data["gone"], [], "lu, mais réveillé : l'avis reste")
        self.assertEqual([r["id"] for r in self._details([ligne.id])], [ligne.id])
        ligne.sudo().is_handled = True
        self.env.flush_all()
        self.assertEqual(self._arrivees(since=plancher, open_ids=[ligne.id])["gone"],
                         [ligne.id], "traité ensuite : l'avis part")

    # ----------------------------------------------------- ne pas déranger
    def test_ne_pas_deranger_rend_quand_meme_les_identifiants(self):
        plancher = self._plancher()
        neuf = self._courriel(self.owner, self.compte, "Pendant la rencontre")
        self.env.flush_all()
        Dnd = type(self.env["bf.dnd"])
        with patch.object(Dnd, "_active_for", lambda self, user, now=None: True):
            data = self._arrivees(since=plancher)
        self.assertTrue(data["dnd"])
        self.assertEqual(self._ids(data), [neuf.id], "le client sait quoi résumer")
        self.assertFalse(self._arrivees(since=plancher)["dnd"])

    def test_odoo_popup_dit_si_l_onglet_affiche_deja_l_avis(self):
        Popup = type(self.env["bf.email.popup"])
        for valeur in (True, False):
            with self.subTest(valeur=valeur), patch.object(
                    Popup, "_instance_enabled", lambda self, v=valeur: v):
                self.assertIs(self._arrivees()["odoo_popup"], valeur)

    def test_les_totaux_comptent_des_messages_pas_des_fils(self):
        racine = "<fil-essai@test.invalid>"
        a = self._courriel(self.owner, self.compte, "Fil, 1", thread_root_id=racine)
        b = self._courriel(self.owner, self.compte, "Fil, 2", thread_root_id=racine,
                           in_reply_to=racine)
        self.env.flush_all()
        self.assertEqual(a.thread_root_id, b.thread_root_id, "un seul fil")
        Email = self.env["bf.email"].with_user(self.owner)
        a_plat = Email._mobile_counts(grouped=False)["unread"]
        self.assertEqual(Email._mobile_counts(grouped=True)["unread"], a_plat - 1,
                         "le cas d'essai doit distinguer les deux comptes")
        self.assertEqual(self._arrivees()["counts"]["unread"], a_plat)

    # ------------------------------------------------------- avis à retirer
    def test_gone_nomme_les_avis_qui_n_ont_plus_rien_a_dire(self):
        reste = self._courriel(self.owner, self.compte, "Reste")
        lu = self._courriel(self.owner, self.compte, "Sera lu")
        traite = self._courriel(self.owner, self.compte, "Sera traité")
        autre = self._courriel(self.voisin, self.compte_voisin, "Voisine")
        lu.sudo().status = "read"
        traite.sudo().is_handled = True
        self.env.flush_all()
        data = self._arrivees(
            open_ids=[reste.id, lu.id, traite.id, autre.id, "x", 0])
        self.assertEqual(sorted(data["gone"]), sorted([lu.id, traite.id, autre.id]))

    # -------------------------------------------------------- Vu, Reporter
    def test_vu_n_ecrit_rien_et_previent_les_onglets(self):
        ligne = self._courriel(self.owner, self.compte, "Vu au navigateur")
        self.env.flush_all()
        Popup = type(self.env["bf.email.popup"])
        appels = []
        with patch.object(Popup, "_notify_seen",
                          lambda self, emails: appels.append(emails.ids)):
            reponse = self._poster("seen", {"email_ids": [ligne.id]})
        self.assertEqual(reponse.status_code, 200, reponse.text)
        self.assertEqual(appels, [[ligne.id]])
        ligne.invalidate_recordset()
        self.assertEqual(ligne.status, "new")
        self.assertFalse(ligne.is_handled)

    def test_vu_exige_une_liste_d_entiers_a_soi(self):
        """« 12 » en texte deviendrait les lignes 1 et 2 dans ``popup_mark_seen``."""
        autre = self._courriel(self.voisin, self.compte_voisin, "Pas à moi")
        self.env.flush_all()
        for corps in ({"email_ids": str(autre.id)}, {"email_ids": [True]},
                      {"email_ids": []}, {"email_ids": [autre.id]}):
            with self.subTest(corps=corps):
                self.assertEqual(self._poster("seen", corps).status_code, 400)

    def test_reporter_prend_la_duree_du_compte(self):
        ligne = self._courriel(self.owner, self.compte, "À reporter")
        self.env.flush_all()
        reponse = self._poster("snooze", {"email_id": ligne.id})
        self.assertEqual(reponse.status_code, 200, reponse.text)
        data = reponse.json()
        self.assertEqual(data["minutes"], 45)
        self.assertIn("inbox", data["counts"])
        ligne.invalidate_recordset()
        self.assertTrue(ligne.snoozed_until)

    def test_reporter_refuse_un_booleen_la_ligne_d_autrui_et_le_deja_traite(self):
        autre = self._courriel(self.voisin, self.compte_voisin, "Pas à moi")
        range_ailleurs = self._courriel(self.owner, self.compte, "Archivé au téléphone",
                                        is_handled=True)
        self.env.flush_all()
        for corps in ({"email_id": True}, {"email_id": "abc"},
                      {"email_id": autre.id}, {"email_id": range_ailleurs.id}):
            with self.subTest(corps=corps):
                self.assertEqual(self._poster("snooze", corps).status_code, 400)
        range_ailleurs.invalidate_recordset()
        self.assertFalse(range_ailleurs.snoozed_until,
                         "un courriel rangé ne doit pas revenir à l'échéance")
