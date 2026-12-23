"""Des destinataires reçus en CHAÎNE par l'API mobile, route par route.

L'app envoie toujours une liste. Un client tiers de l'API envoyait
``"to": "a@b.c"``, et la chaîne était parcourue caractère par caractère : une
fiche contact par lettre (« a », « @ », « b »…), un envoi vers des adresses
qui n'existent pas, et ``{"ok": true}`` quand même. Le même chemin servait un
corps posté en formulaire, que ``_body`` accepte et où tout arrive en chaîne.

Une chaîne se lit désormais comme un en-tête To: (découpée aux virgules, les
guillemets respectés), et toute entrée qui n'est pas une adresse fait refuser
le message entier en 400, avant qu'une seule fiche soit créée.
"""
import json
import time
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import HttpCase, tagged

from .common import build_rfc822, exiger_pont_cc_bcc
from .test_mobile_compositeur_http import BASE, MobileHttpMixin


@tagged("post_install", "-at_install")
class TestDestinatairesEnChaine(MobileHttpMixin, HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.owner = cls.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Porteur Chaîne",
            "login": "mobile.chaine@test.invalid",
            "email": "chaine@test.invalid",
            "tz": "America/Montreal",
            "groups_id": [(6, 0, [cls.env.ref("base.group_user").id])],
        })
        cls.account = cls.env["bf.email.account"].create({
            "name": "Boîte chaîne", "user_id": cls.owner.id,
            "host": "imap.test.invalid", "port": 993,
            "login": "chaine@test.invalid", "password": "x",
            "state": "connected",
        })
        Identity = cls.env["bf.email.identity"].sudo()
        Identity.search([("user_id", "=", cls.owner.id)]).unlink()
        Identity.create({
            "user_id": cls.owner.id, "name": "Porteur Chaîne",
            "email": "chaine@test.invalid", "verified": True,
            "is_default": True, "account_id": cls.account.id,
        })
        cls.email = cls.env["bf.email"].with_user(cls.owner).create({
            "subject": "Sujet chaîne",
            "email_from": "Tiers <tiers.chaine@test.invalid>",
            "email_to": "chaine@test.invalid",
            "direction": "in", "status": "new",
            "source": "imap", "account_id": cls.account.id,
            "user_id": cls.owner.id, "imap_in_inbox": True,
            "message_id_header": "<chaine-1@test.invalid>",
            "date": "2026-11-28 12:00:00",
            "raw_rfc822": build_rfc822("Sujet chaîne", "tiers.chaine@test.invalid",
                                       "chaine@test.invalid", "Corps."),
        })
        cls.device = cls.env["bf.email.mobile.device"]._issue(
            cls.owner.id, name="Appareil chaîne")
        cls.env.cr.flush()

    # ------------------------------------------------------------ outils
    def setUp(self):
        super().setUp()
        Partner = self.env["res.partner"].sudo().with_context(active_test=False)
        self.Partner = Partner
        self.dernier_id = Partner.search([], order="id desc", limit=1).id

    def _nouvelles_fiches(self):
        return self.Partner.search([("id", ">", self.dernier_id)])

    def _destinataires(self, sujet):
        """Les adresses portées par le message envoyé sous ce sujet."""
        message = self.env["mail.message"].sudo().search(
            [("subject", "=", sujet)], order="id desc", limit=1)
        self.assertTrue(message, f"aucun message envoyé sous « {sujet} »")
        return set(message.partner_ids.mapped("email"))

    def _refus_sans_trace(self, reponse):
        self.assertEqual(reponse.status_code, 400, reponse.text)
        self.assertFalse(self._nouvelles_fiches(),
                         "un refus ne laisse aucune fiche contact derrière lui")
        return reponse.json()["error"]

    # ------------------------------------------------------------ /compose
    def test_compose_une_chaine_d_une_adresse_vise_cette_adresse(self):
        reponse = self._post("/compose", {
            "to": "un.seul@test.invalid", "subject": "Chaîne simple",
            "body": "Bonjour.",
        }, self._auth())
        self.assertEqual(reponse.status_code, 200, reponse.text)
        self.assertEqual(self._nouvelles_fiches().mapped("email"),
                         ["un.seul@test.invalid"],
                         "une fiche, pas une par caractère")
        self.assertEqual(self._destinataires("Chaîne simple"),
                         {"un.seul@test.invalid"})

    def test_compose_une_chaine_se_decoupe_comme_un_en_tete(self):
        """Les virgules séparent, sauf entre guillemets ; et le nom accentué
        n'est pas encodé en RFC 2047 en chemin."""
        exiger_pont_cc_bcc(self)
        reponse = self._post("/compose", {
            "to": '"Exemple, Noémie" <noemie@test.invalid>, deux@test.invalid',
            "cc": "copie.chaine@test.invalid",
            "bcc": "cache.chaine@test.invalid",
            "subject": "Chaîne à virgules", "body": "Bonjour.",
        }, self._auth())
        self.assertEqual(reponse.status_code, 200, reponse.text)
        fiches = self._nouvelles_fiches()
        self.assertEqual(set(fiches.mapped("email")), {
            "noemie@test.invalid", "deux@test.invalid",
            "copie.chaine@test.invalid", "cache.chaine@test.invalid"})
        self.assertEqual(
            fiches.filtered(lambda p: p.email == "noemie@test.invalid").name,
            "Exemple, Noémie")
        # La copie et la copie cachée voyagent par mail_composer_cc_bcc, hors
        # de ``partner_ids`` : leur fiche, contrôlée plus haut, suffit ici.
        self.assertTrue({"noemie@test.invalid", "deux@test.invalid"}
                        <= self._destinataires("Chaîne à virgules"))

    def test_compose_une_chaine_mal_formee_est_refusee_pas_amputee(self):
        """``getaddresses`` perd du texte sans le dire : « a; b » ne rend
        qu'une paire vide, « pas une adresse » rend « pas ». Les deux se
        refusent, et le refus cite ce qui a été REÇU."""
        for valeur in ("un@test.invalid; deux@test.invalid",
                       "un@test.invalid, , deux@test.invalid",
                       "pas une adresse"):
            with self.subTest(valeur=valeur):
                erreur = self._refus_sans_trace(self._post("/compose", {
                    "to": valeur, "subject": "Mal formée", "body": "Bonjour.",
                }, self._auth()))
                self.assertIn(f'"{valeur}" is not a valid email address', erreur)

    def test_compose_une_virgule_en_queue_est_tolere(self):
        reponse = self._post("/compose", {
            "to": " queue@test.invalid, ", "subject": "Queue", "body": "Bonjour.",
        }, self._auth())
        self.assertEqual(reponse.status_code, 200, reponse.text)
        self.assertEqual(self._destinataires("Queue"), {"queue@test.invalid"})

    def test_compose_une_entree_qui_n_est_pas_une_adresse_refuse_tout(self):
        erreur = self._refus_sans_trace(self._post("/compose", {
            "to": ["valide@test.invalid", "d"], "subject": "Mélange",
            "body": "Bonjour.",
        }, self._auth()))
        self.assertIn('"d" is not a valid email address', erreur)
        self.assertFalse(self.env["mail.message"].sudo().search_count(
            [("subject", "=", "Mélange")]), "rien n'est parti")

    def test_compose_un_destinataire_qui_n_est_pas_du_texte_est_refuse(self):
        for valeur in ([42], [{"email": "x@test.invalid"}],
                       {"to": "x@test.invalid"}, 42):
            with self.subTest(valeur=valeur):
                self._refus_sans_trace(self._post("/compose", {
                    "to": valeur, "subject": "Type", "body": "Bonjour.",
                }, self._auth()))

    def test_compose_en_formulaire_envoie_a_la_bonne_adresse(self):
        """Le repli documenté de ``_body`` : en form-encodé, tout est chaîne."""
        reponse = self.url_open(
            BASE + "/compose",
            data={"to": "formulaire@test.invalid", "subject": "Formulaire",
                  "body": "Bonjour."},
            headers=self._auth(), timeout=30)
        self.assertEqual(reponse.status_code, 200, reponse.text)
        self.assertEqual(self._nouvelles_fiches().mapped("email"),
                         ["formulaire@test.invalid"])
        self.assertEqual(self._destinataires("Formulaire"),
                         {"formulaire@test.invalid"})

    def test_compose_une_liste_d_adresses_reste_une_adresse_par_element(self):
        """Le chemin de l'app ne change pas : un élément, une adresse."""
        reponse = self._post("/compose", {
            "to": ["Liste Un <liste.un@test.invalid>", "liste.deux@test.invalid"],
            "subject": "Liste", "body": "Bonjour.",
        }, self._auth())
        self.assertEqual(reponse.status_code, 200, reponse.text)
        self.assertEqual(self._destinataires("Liste"),
                         {"liste.un@test.invalid", "liste.deux@test.invalid"})

    def test_compose_une_adresse_que_la_normalisation_repare_est_refusee(self):
        """``email_normalize("lise exemple@x")`` rend « exemple@x » : une
        AUTRE personne, et c'est elle que l'envoi aurait visée."""
        for valeur in ("lise exemple@test.invalid", ["lise exemple@test.invalid"],
                       ["Noémie Exemple n@test.invalid"]):
            with self.subTest(valeur=valeur):
                erreur = self._refus_sans_trace(self._post("/compose", {
                    "to": valeur, "subject": "Réparée", "body": "Bonjour.",
                }, self._auth()))
                attendu = valeur if isinstance(valeur, str) else valeur[0]
                self.assertIn(f'"{attendu}" is not a valid email address', erreur)

    def test_compose_des_espaces_recolles_ne_visent_pas_une_autre_adresse(self):
        """``getaddresses`` recolle les espaces : « jean@client.c a » se lit
        « jean@client.ca », une adresse valide qui n'a jamais été tapée."""
        for valeur in ("recolle@test.invalid x", ["recolle@test.inval id"]):
            with self.subTest(valeur=valeur):
                self._refus_sans_trace(self._post("/compose", {
                    "to": valeur, "subject": "Recollée", "body": "Bonjour.",
                }, self._auth()))

    def test_compose_un_caractere_invisible_est_refuse(self):
        for valeur in (["\u200bzero@test.invalid"], "nul\x00@test.invalid"):
            with self.subTest(valeur=valeur):
                self._refus_sans_trace(self._post("/compose", {
                    "to": valeur, "subject": "Invisible", "body": "Bonjour.",
                }, self._auth()))

    def test_compose_les_jokers_sql_ne_trouvent_pas_une_autre_fiche(self):
        """``=ilike`` est un LIKE : sans échappement, « lise_exemple@ »
        trouvait « lise.exemple@ », et « %@% » la première fiche venue."""
        voisine = self.Partner.create({"name": "Voisine",
                                       "email": "lise.exemple@test.invalid"})
        self.dernier_id = voisine.id
        reponse = self._post("/compose", {
            "to": ["lise_exemple@test.invalid"], "subject": "Joker",
            "body": "Bonjour.",
        }, self._auth())
        self.assertEqual(reponse.status_code, 200, reponse.text)
        self.assertEqual(self._destinataires("Joker"),
                         {"lise_exemple@test.invalid"})
        self.assertEqual(self._nouvelles_fiches().mapped("email"),
                         ["lise_exemple@test.invalid"])

    def test_une_longue_chaine_rend_la_main_tout_de_suite(self):
        """L'ancienne lecture ôtait les virgules par une expression
        régulière quadratique : 11 s pour 40 000 espaces au milieu."""
        Api = self.env["bf.email"].with_user(self.owner)
        for valeur in ("a@test.invalid" + " " * 20000 + "x",
                       "a@test.invalid" + " " * 400000 + "x",
                       ["a@test.invalid"] * 1000,
                       ["x" * 5000 + "@test.invalid"]):
            with self.subTest(taille=len(valeur)):
                debut = time.perf_counter()
                with self.assertRaises(UserError):
                    Api._mobile_address_pairs(valeur)
                self.assertLess(time.perf_counter() - debut, 1.0)

    def test_une_partie_locale_accentuee_en_majuscules_passe(self):
        """``email_normalize`` ne baisse que les parties locales ASCII :
        comparer sa sortie sans la baisser refusait « ÉRIC@… »."""
        reponse = self._post("/compose", {
            "to": ["Noémie.Exemple@test.invalid", '"Éric" <ÉRIC@test.invalid>'],
            "subject": "Accents", "body": "Bonjour.",
        }, self._auth())
        self.assertEqual(reponse.status_code, 200, reponse.text)
        self.assertEqual(len(self._nouvelles_fiches()), 2)

    def test_une_chaine_trop_imbriquee_rend_un_refus_et_non_un_500(self):
        """Groupes et commentaires se lisent par récursion : mille « : »
        épuisaient la pile, et l'erreur faisait un 500."""
        Api = self.env["bf.email"].with_user(self.owner)
        for valeur in (":" * 1000, "(" * 500 + ")" * 500,
                       "a@test.invalid, " + ":" * 1000):
            with self.subTest(debut=valeur[:20]), self.assertRaises(UserError):
                Api._mobile_address_pairs(valeur)
        self._refus_sans_trace(self._post("/compose", {
            "to": ":" * 1000, "subject": "Pile", "body": "Bonjour.",
        }, self._auth()))

    def test_les_doublons_ne_coutent_qu_une_recherche(self):
        """« a@b, » répété des milliers de fois tient dans la borne de
        longueur : refusé au nombre d'entrées lues, et en deçà, chaque
        adresse n'est résolue qu'une fois."""
        exiger_pont_cc_bcc(self)
        # 3 000 entrées en 21 000 caractères : SOUS la borne de longueur, pour
        # que ce soit bien la borne d'entrées lues qui refuse.
        chaine = "d@t.io," * 3000
        self.assertLess(len(chaine), 25600)
        erreur = self._refus_sans_trace(self._post("/compose", {
            "to": chaine, "subject": "Doublons", "body": "Bonjour.",
        }, self._auth()))
        self.assertIn("Too many recipients", erreur)
        recherches = []
        Partner = type(self.env["res.partner"])
        origine = Partner.search

        def compter(this, domain, *args, **kwargs):
            if any(isinstance(c, (list, tuple)) and c[:1] in (("email",), ["email"])
                   for c in domain):
                recherches.append(domain)
            return origine(this, domain, *args, **kwargs)

        with patch.object(Partner, "search", compter):
            reponse = self._post("/compose", {
                "to": "dup@test.invalid," * 150, "cc": ["DUP@test.invalid"] * 150,
                "subject": "Doublons admis", "body": "Bonjour.",
            }, self._auth())
        self.assertEqual(reponse.status_code, 200, reponse.text)
        self.assertEqual(self._nouvelles_fiches().mapped("email"),
                         ["dup@test.invalid"])
        self.assertLessEqual(len(recherches), 4,
                             "une adresse, une résolution par champ")

    def test_une_fiche_au_courriel_deja_habille_revient_lisible(self):
        """Une fiche dont ``email`` porte « "X" <adresse> » : l'app
        envelopperait le champ brut dans « "Nom" <…> », illisible. Le serveur
        rend la forme normale, au brouillon comme dans les contacts."""
        habillee = self.Partner.create({
            "name": "Habillée", "email": '"Habillée Inc." <habillee@test.invalid>'})
        self.dernier_id = habillee.id
        Api = self.env["bf.email"].with_user(self.owner)
        self.assertEqual(Api._mobile_draft_addresses(habillee),
                         ["habillee@test.invalid"])
        contacts = Api.mobile_search_contacts("Habillée")
        self.assertIn("habillee@test.invalid",
                      [c["email"] for c in contacts["contacts"]])
        brouillon = self._brouillon()
        reponse = self._post("/draft/save", {
            "id": brouillon.id, "subject": "Objet retouché",
            "to": ['"Habillée" <habillee@test.invalid>'],
        }, self._auth())
        self.assertEqual(reponse.status_code, 200, reponse.text)
        brouillon.invalidate_recordset(["partner_ids"])
        self.assertEqual(brouillon.partner_ids, habillee)

    # ------------------------------------------------------------ /reply
    def test_reply_transfert_vers_une_chaine(self):
        reponse = self._post("/reply", {
            "email_id": self.email.id, "mode": "forward", "body": "Pour toi.",
            "to": "transfert@test.invalid", "subject": "Transfert chaîne",
        }, self._auth())
        self.assertEqual(reponse.status_code, 200, reponse.text)
        self.assertEqual(self._nouvelles_fiches().mapped("email"),
                         ["transfert@test.invalid"])
        self.assertEqual(self._destinataires("Transfert chaîne"),
                         {"transfert@test.invalid"})

    def test_reply_une_copie_invalide_refuse_tout(self):
        erreur = self._refus_sans_trace(self._post("/reply", {
            "email_id": self.email.id, "mode": "reply", "body": "Réponse.",
            "to": ["tiers.chaine@test.invalid"], "cc": "pas une adresse",
            "subject": "Réponse refusée",
        }, self._auth()))
        self.assertIn("pas une adresse", erreur)
        # Relu en base : le cache de l'essai garde l'état du setUpClass.
        self.email.invalidate_recordset(["status"])
        self.assertEqual(self.email.status, "new", "rien n'est parti")

    # ------------------------------------------------------------ /draft/save
    def _brouillon(self):
        return self.env["mail.scheduled.message"].with_user(self.owner).create({
            "model": "bf.email", "res_id": self.email.id,
            "subject": "Brouillon chaîne", "body": "<p>Bonjour.</p>",
            "author_id": self.owner.partner_id.id,
            "partner_ids": [(6, 0, [self.owner.partner_id.id])],
            "scheduled_date": "2031-01-01 12:00:00",
            "bf_is_draft": True,
            "notification_parameters": json.dumps({}),
        })

    def test_draft_save_une_chaine_remplace_les_destinataires(self):
        brouillon = self._brouillon()
        reponse = self._post("/draft/save", {
            "id": brouillon.id,
            "to": ("brouillon.un@test.invalid, "
                   "Brouillon Deux <brouillon.deux@test.invalid>"),
        }, self._auth())
        self.assertEqual(reponse.status_code, 200, reponse.text)
        self.assertTrue(reponse.json()["ok"])
        brouillon.invalidate_recordset(["partner_ids"])
        self.assertEqual(set(brouillon.partner_ids.mapped("email")),
                         {"brouillon.un@test.invalid", "brouillon.deux@test.invalid"})
        self.assertEqual(len(self._nouvelles_fiches()), 2)

    def test_draft_save_une_adresse_invalide_ne_touche_pas_au_brouillon(self):
        brouillon = self._brouillon()
        self._refus_sans_trace(self._post("/draft/save", {
            "id": brouillon.id, "to": "d", "subject": "Ne doit pas rester",
        }, self._auth()))
        brouillon.invalidate_recordset(["partner_ids", "subject"])
        self.assertEqual(brouillon.partner_ids, self.owner.partner_id)
        self.assertEqual(brouillon.subject, "Brouillon chaîne")
