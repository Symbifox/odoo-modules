"""Le serveur sortant des envois de la liste (`bf_mailing_signup.mail_server_id`).

Ce que ces essais protègent :

1. Réglé, le serveur porte la confirmation, la séquence et les mailings de la liste,
   et l'expéditeur ne change pas (un serveur imposé ne réécrit pas le From).
2. Vide, faux ou archivé, le réglage ne change rien au choix d'Odoo et ne bloque
   aucun envoi.
3. Un mailing d'une autre liste garde son serveur.

On lit le serveur que `send_email` reçoit, pas celui que porte `mail.mail` : le
courriel est effacé au succès (`auto_delete`). Quand cet argument est un id, c'est lui
qui décide par où le courriel part. Quand il est vide, Odoo choisit plus loin
(`_find_mail_server`), hors de portée de ces essais : les essais « sans réglage » prouvent
seulement que le module n'impose pas le relais.
"""

from types import SimpleNamespace

import secrets
import time
from datetime import date
from unittest.mock import patch

from odoo.addons.base.models.ir_mail_server import IrMailServer
from odoo.tests import tagged
from odoo.tools import mute_logger
from odoo.tests.common import HttpCase

from ..controllers import main as ctl


class _Capture:
    """Coupe le SMTP et retient, pour chaque envoi, le serveur demandé et l'expéditeur."""

    def demarrer(self, essai):
        self.envois = []

        def faux_smtp(serveur, message, *a, **kw):
            self.envois.append((kw.get("mail_server_id"), message["From"], message["To"]))
            return "essai"

        correctif = patch.object(IrMailServer, "send_email", faux_smtp)
        correctif.start()
        essai.addCleanup(correctif.stop)

    def serveurs(self):
        return [s for s, _f, _t in self.envois]

    def expediteurs(self):
        return [f for _s, f, _t in self.envois]


@tagged("post_install", "-at_install")
class TestServeurDEnvoi(HttpCase):

    def setUp(self):
        super().setUp()
        patcher = patch.object(ctl, "_defi_valide", side_effect=lambda env, post: (
            secrets.token_hex(32), int(time.time()) + 600))
        patcher.start()
        self.addCleanup(patcher.stop)
        ctl._bucket_data.clear()
        self.capture = _Capture()
        self.capture.demarrer(self)
        domaine = self.env["mail.alias.domain"].search([], limit=1)
        if not domaine:
            domaine = self.env["mail.alias.domain"].create({
                "name": "example.com", "bounce_alias": "bounce",
                "catchall_alias": "catchall", "default_from": "notifications"})
        self.env.company.alias_domain_id = domaine
        self.liste = self.env["mailing.list"].create({"name": "Essai — serveur"})
        self.autre_liste = self.env["mailing.list"].create({"name": "Essai — autre liste"})
        icp = self.env["ir.config_parameter"].sudo()
        icp.set_param(ctl.ICP_LIST, str(self.liste.id))
        icp.set_param(ctl.ICP_NOTIFY, "")
        icp.set_param(ctl.ICP_BASE_URL, "https://exemple.test")
        icp.set_param(ctl.ICP_MAIL_SERVER, "")
        # Un relais dont le filtre ne couvre PAS l'adresse d'envoi de l'instance : c'est le
        # cas courant (un relais qui ne filtre que noreply@), et celui où une réécriture du From
        # se verrait.
        self.relais = self.env["ir.mail_server"].create({
            "name": "Relais d'essai",
            "smtp_host": "smtp.relais.example",
            "smtp_port": 587,
            "from_filter": "noreply@relais.example",
            "sequence": 99,
        })
        self.adresse = "essai.serveur@example.com"

    # ------------------------------------------------------------------ outils

    def _regler(self, valeur):
        self.env["ir.config_parameter"].sudo().set_param(ctl.ICP_MAIL_SERVER, valeur)

    def _demander(self, adresse=None):
        self.url_open("/infolettre", data={"courriel": adresse or self.adresse, "lang": "fr"},
                      allow_redirects=False)

    def _etape(self):
        return self.env["bf.mailing.signup.step"].create({
            "list_id": self.liste.id, "lang": "fr", "rank": 1, "delay_days": 0,
            "subject": "Bienvenue (essai)",
            "body_html": f'<p>Un</p><a href="{ctl.MARQUEUR_DESABONNEMENT}">Se désabonner</a>',
        })

    # ------------------------------------------------------------ confirmation

    def test_sans_reglage_la_confirmation_ne_passe_pas_par_le_relais(self):
        self._demander()
        self.assertEqual(len(self.capture.envois), 1, "une confirmation, et une seule")
        self.assertNotEqual(self.capture.serveurs()[0], self.relais.id)

    def test_reglee_la_confirmation_passe_par_le_relais_sans_changer_d_expediteur(self):
        self._demander("temoin.serveur@example.com")
        expediteur_avant = self.capture.expediteurs()[0]
        self.capture.envois.clear()
        self._regler(str(self.relais.id))
        self._demander()
        self.assertEqual(self.capture.serveurs(), [self.relais.id])
        self.assertEqual(self.capture.expediteurs(), [expediteur_avant],
                         "imposer le serveur ne doit pas réécrire l'expéditeur")

    def test_un_reglage_faux_ou_archive_ne_bloque_pas_la_confirmation(self):
        archive = self.env["ir.mail_server"].create({
            "name": "Relais archivé", "smtp_host": "smtp.archive.example",
            "from_filter": "noreply@archive.example", "active": False})
        for n, valeur in enumerate(("abc", str(archive.id), "999999999", " ")):
            with self.subTest(valeur=valeur):
                self.capture.envois.clear()
                self._regler(valeur)
                self._demander(f"essai.faux{n}@example.com")
                self.assertEqual(len(self.capture.envois), 1, "la confirmation part quand même")
                self.assertNotIn(self.capture.serveurs()[0], (self.relais.id, archive.id))

    # ---------------------------------------------------------------- séquence

    def test_reglee_la_sequence_passe_par_le_relais(self):
        self._etape()
        self._regler(str(self.relais.id))
        self._demander()
        self.capture.envois.clear()
        jeton = ctl._token(self.env, self.liste.id, self.adresse, date.today().toordinal())
        self.url_open("/infolettre/confirmer", data={
            "e": self.adresse, "j": jeton, "lang": "fr"}, allow_redirects=False)
        self.assertEqual(self.capture.serveurs(), [self.relais.id],
                         "le premier courriel de la séquence part au clic, par le relais")

    # ---------------------------------------------------------------- mailings

    def _mailing(self, liste, **vals):
        for n in range(2):
            self.env["mailing.contact"].create({
                "email": f"abonne{n}.{liste.id}@example.com",
                "list_ids": [(4, liste.id)]})
        return self.env["mailing.mailing"].create({
            "subject": "Nouveautés (essai)",
            "body_html": "<p>Nouveautés</p>",
            "email_from": "bonjour@example.com",
            "mailing_model_id": self.env.ref("mass_mailing.model_mailing_list").id,
            "contact_list_ids": [(6, 0, [liste.id])],
            **vals,
        })

    def _envoyer(self, mailing):
        mailing.action_send_mail()
        # Le mailing crée ses courriels en file ; on la vide pour lire le serveur demandé.
        self.env["mail.mail"].sudo().search([("mailing_id", "=", mailing.id)]).send()

    def test_un_mailing_de_la_liste_passe_par_le_relais_puis_retrouve_son_serveur(self):
        self._regler(str(self.relais.id))
        mailing = self._mailing(self.liste)
        defaut = mailing.mail_server_id
        self.assertNotEqual(defaut, self.relais)
        self._envoyer(mailing)
        self.assertEqual(self.capture.serveurs(), [self.relais.id] * 2)
        self.assertEqual(self.capture.expediteurs(), ["bonjour@example.com"] * 2)
        self.assertEqual(mailing.mail_server_id, defaut,
                         "le relais n'est imposé que le temps de l'envoi")
        self.assertEqual(mailing.email_from, "bonjour@example.com")

    def test_l_expediteur_survit_au_retour_d_un_serveur_qui_ne_le_couvre_pas(self):
        """Remettre un serveur dont le filtre ne couvre pas l'expéditeur recalculerait
        `email_from` vers l'adresse de l'instance, si on ne l'écrivait pas avec lui."""
        notification = self.env["ir.mail_server"]._get_default_from_address()
        self.assertTrue(notification, "la base d'essai doit avoir une adresse d'envoi")
        maison = self.env["ir.mail_server"].create({
            "name": "Serveur maison", "smtp_host": "smtp.maison.example",
            "from_filter": notification})
        self._regler(str(self.relais.id))
        mailing = self._mailing(self.liste, mail_server_id=maison.id,
                                email_from="autre.expediteur@example.org")
        self.assertEqual(mailing.email_from, "autre.expediteur@example.org")
        self._envoyer(mailing)
        self.assertEqual(mailing.mail_server_id, maison)
        self.assertEqual(mailing.email_from, "autre.expediteur@example.org")
        self.assertEqual(self.capture.expediteurs(), ["autre.expediteur@example.org"] * 2)

    def test_un_mailing_d_une_autre_liste_garde_son_serveur(self):
        self._regler(str(self.relais.id))
        mailing = self._mailing(self.autre_liste)
        defaut = mailing.mail_server_id
        self._envoyer(mailing)
        self.assertEqual(mailing.mail_server_id, defaut)
        self.assertEqual(len(self.capture.envois), 2)
        self.assertNotIn(self.relais.id, self.capture.serveurs())

    def test_la_copie_d_un_mailing_envoye_vers_une_autre_liste_ne_prend_pas_le_relais(self):
        self._regler(str(self.relais.id))
        envoye = self._mailing(self.liste)
        self._envoyer(envoye)
        # Comme dans le formulaire : dupliquer, puis changer la liste. (`copy` remet
        # les listes d'origine, même passées en défaut.)
        copie = envoye.copy()
        copie.contact_list_ids = [(6, 0, [self.autre_liste.id])]
        self.assertNotEqual(copie.mail_server_id, self.relais)
        for n in range(2):
            self.env["mailing.contact"].create({
                "email": f"autre{n}@example.com", "list_ids": [(4, self.autre_liste.id)]})
        self.capture.envois.clear()
        self._envoyer(copie)
        self.assertTrue(self.capture.envois)
        self.assertNotIn(self.relais.id, self.capture.serveurs())

    def test_un_reste_d_incident_est_repare_au_prochain_envoi(self):
        """Le relais resté écrit sur un mailing (retour jamais commis) est remis sur le
        serveur par défaut au prochain passage, et la copie ne le reprend pas."""
        # Un serveur par défaut ACTIF, propre à l'essai : une base d'essai peut avoir
        # son serveur par défaut archivé.
        defaut = self.env["ir.mail_server"].create({
            "name": "Défaut d'essai", "smtp_host": "smtp.defaut.example"}).id
        self.env["ir.config_parameter"].sudo().set_param("mass_mailing.mail_server_id", str(defaut))
        self._regler(str(self.relais.id))
        mailing = self._mailing(self.liste)
        mailing.mail_server_id = self.relais
        copie = mailing.copy()
        self.assertNotEqual(copie.mail_server_id, self.relais)
        self.assertEqual(copie.mail_server_id.id, defaut)
        self._envoyer(mailing)
        self.assertEqual(self.capture.serveurs(), [self.relais.id] * 2)
        self.assertEqual(mailing.mail_server_id.id, defaut)

    def test_un_mailing_aux_contacts_qui_garde_la_liste_d_un_ancien_choix_n_est_pas_vise(self):
        """Destinataires « Contact de mailing » (par domaine) : `contact_list_ids` peut garder
        la liste d'un choix précédent sans viser ses abonnés.

        Le filtre nomme la liste : `bf_mailing_list_guard`, s'il est installé, refuse un
        envoi aux contacts dont le filtre ne borne pas les listes. Le cas reste entier :
        le modèle est celui des contacts, pas celui de la liste."""
        self._regler(str(self.relais.id))
        mailing = self._mailing(self.liste)
        mailing.write({
            "mailing_model_id": self.env.ref("mass_mailing.model_mailing_contact").id,
            "mailing_domain": repr(["&", ("list_ids", "in", [self.liste.id]),
                                    ("email", "=like", f"abonne%.{self.liste.id}@example.com")]),
        })
        self.assertEqual(mailing.contact_list_ids, self.liste)
        self.assertFalse(mailing.mailing_on_mailing_list)
        self._envoyer(mailing)
        self.assertEqual(len(self.capture.envois), 2)
        self.assertNotIn(self.relais.id, self.capture.serveurs())

    def test_sans_reglage_un_mailing_de_la_liste_garde_son_serveur(self):
        mailing = self._mailing(self.liste)
        defaut = mailing.mail_server_id
        self._envoyer(mailing)
        self.assertEqual(mailing.mail_server_id, defaut)
        self.assertNotIn(self.relais.id, self.capture.serveurs())

    def test_l_envoi_d_essai_prend_le_meme_chemin_que_le_vrai(self):
        self._regler(str(self.relais.id))
        mailing = self._mailing(self.liste)
        defaut = mailing.mail_server_id
        with mute_logger("odoo.addons.mail.models.mail_mail"):
            self.env["mailing.mailing.test"].create({
                "email_to": "essai.mailing@example.com",
                "mass_mailing_id": mailing.id,
            }).send_mail_test()
        self.assertEqual(self.capture.serveurs(), [self.relais.id])
        self.assertEqual(mailing.mail_server_id, defaut)

    # ------------------------------------------------------- expéditeur (cœur)

    def test_le_filtre_du_relais_ne_reecrit_pas_l_expediteur(self):
        """La garantie sur laquelle tout repose, lue dans le cœur : avec une session SMTP
        dont le filtre est celui du relais (noreply@ seul), `_prepare_email_message`
        garde le From. Les autres essais ne passent jamais par là (en essai, `connect`
        ne rend pas de session)."""
        Serveur = self.env["ir.mail_server"]
        notification = Serveur._get_default_from_address()
        for expediteur in (notification, "bonjour@example.com"):
            with self.subTest(expediteur=expediteur):
                message = Serveur.build_email(
                    email_from=expediteur, email_to=["dest@example.com"],
                    subject="Essai", body="<p>Essai</p>", subtype="html")
                session = SimpleNamespace(from_filter=self.relais.from_filter, smtp_from=False)
                _enveloppe, _dest, message = Serveur._prepare_email_message(message, session)
                self.assertEqual(message["From"], expediteur)
