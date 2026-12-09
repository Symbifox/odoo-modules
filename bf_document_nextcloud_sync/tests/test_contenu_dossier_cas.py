"""Comparaison du contenu d'un dossier (18.0.1.7.1) : cas limites.

Chaque essai tient un cas qui faisait mentir la première version de la
comparaison, avec l'attente corrigée. Les essais de durcissement (noms hostiles,
href exotiques, entrées hors du dossier) complètent.

Aucun réseau : le PROPFIND de la configuration est simulé aux deux profondeurs.
"""

import base64
import html as html_lib
import re
from unittest.mock import patch
from urllib.parse import quote as url_quote

from odoo.exceptions import ValidationError
from odoo.tests import TransactionCase, tagged

from odoo.addons.bf_document_nextcloud_sync.models.nextcloud_document_config import (
    MAX_PROPFIND_ENTRIES,
)

PREFIXE = "/remote.php/dav/files/service"
DOSSIER = "/Decks/Module Essai"
DEUX = [
    {"name": "deck-fr.pdf", "size": 1_204_000, "etag": "e-fr-1", "dir": False},
    {"name": "deck-en.pdf", "size": 1_180_000, "etag": "e-en-1", "dir": False},
]


class SocleDossier(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for code in ("fr_CA", "en_CA"):
            cls.env["res.lang"]._activate_lang(code)
        cls.config = cls.env["nextcloud.document.config"].create({
            "name": "Cas limites",
            "nextcloud_base_url": "https://nc.example.test",
            "webdav_path": "/remote.php/dav/files/",
            "nextcloud_user": "service",
        })
        cls.Config = type(cls.config)
        cls.config.company_id.partner_id.lang = "en_CA"
        cls.type_doc = cls.env["project.document.type"].create(
            {"name": "Essai", "code": "ESS"})
        cls.anglo = cls.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Ann essai", "login": "ann@essai.invalid",
            "email": "ann@essai.invalid", "lang": "en_CA",
        })

    # --- outils (meme forme que test_contenu_dossier) ---------------------
    def _doc(self, code, chemin=DOSSIER, etag="dossier-1", taille=2_384_000,
             empreinte=None):
        doc = self.env["project.document"].create({
            "name": "Essai " + code, "code": code,
            "type_id": self.type_doc.id, "nc_config_id": self.config.id,
            "nc_file_path": chemin, "nc_etag": etag, "nc_file_size": taille,
            "owner_id": self.anglo.id,
        })
        if empreinte is not None:
            doc.nc_folder_fingerprint = empreinte
        return doc

    def _empreinte(self, enfants):
        return self.env["project.document"]._nc_folder_fingerprint_value(enfants)

    def _patch(self, etag_dossier, enfants, chemin=DOSSIER, est_dossier=True,
               taille=2_384_000, hrefs=None):
        """hrefs : href brut force pour un nom donne (serveur exotique)."""
        appels = {"0": 0, "1": 0}
        hrefs = hrefs or {}

        def entree(nc_path, etag, size, is_dir, href=None):
            return {
                "href": href or (PREFIXE + url_quote(nc_path) + ("/" if is_dir else "")),
                "is_dir": is_dir, "name": nc_path.rsplit("/", 1)[-1],
                "etag": etag, "size": size,
                "last_modified": "Mon, 2 Nov 2026 21:12:51 GMT",
            }

        def faux(config, path, depth="1", props=None, limit=None):
            appels[str(depth)] = appels.get(str(depth), 0) + 1
            if path != chemin:
                return []
            moi = entree(chemin, etag_dossier, taille, est_dossier)
            if str(depth) == "0":
                return [moi]
            return [moi] + [
                entree(chemin + "/" + c["name"], c["etag"], c["size"],
                       c.get("dir", False), href=hrefs.get(c["name"]))
                for c in enfants
            ]

        return patch.object(self.Config, "_webdav_propfind", autospec=True,
                            side_effect=faux), appels

    def _verifier(self, etag_dossier, enfants, **kw):
        patcheur, appels = self._patch(etag_dossier, enfants, **kw)
        with patcheur:
            self.env["project.document"]._cron_check_nc_modifications()
        return appels

    def _texte(self, valeur):
        return html_lib.unescape(re.sub(r"<[^>]+>", " ", str(valeur)))

    def _activite(self, doc):
        return self.env["mail.activity"].search(
            [("res_model", "=", "project.document"), ("res_id", "=", doc.id)])

    def _notes(self, doc):
        return doc.message_ids.filtered(lambda m: m.message_type == "comment")

    def _compte(self, changed=0, quiet=0, unchecked=0, errors=0, total=1):
        """Le message d'etat unique, qui porte TOUJOURS les quatre nombres."""
        return ("Check: %d changed, %d folder(s) moved without their content "
                "changing, %d not checked, %d error(s), out of %d documents"
                % (changed, quiet, unchecked, errors, total))

    JOURNAL = ("odoo.addons.bf_document_nextcloud_sync.models."
               "project_document")


@tagged("post_install", "-at_install")
class TestDossierVide(SocleDossier):
    """Un dossier VIDE n'est plus confondu avec un listage
    tronque.

    `_cron_check_nc_modifications` jugeait la VALEUR DE RETOUR de
    `_nc_folder_baseline`, qui est la liste des enfants : un dossier vide rend
    `[]`, faux comme le `None` de la troncature. L'empreinte n'etait jamais
    rangee, et le premier depot dans ce dossier tombait ensuite dans la branche
    « pas d'empreinte, on adopte sans rien dire » — l'alerte perdue. Le test de
    verite est maintenant `is not None`, et l'empreinte est rangee dans le MEME
    geste que l'etag sur les trois chemins qui l'ecrivent (l'invariant).

    ⚠️ Un dossier vraiment vide annonce `oc:size` a 0 : c'est ce que ces essais
    simulent (`taille=0`). Un dossier qui annonce une taille et se lit vide ne
    conclut plus rien : voir TestDossierLuVide.
    """

    def test_un_dossier_vide_recoit_bien_son_empreinte(self):
        doc = self._doc("REL-VIDE-1")
        self.assertFalse(doc.nc_folder_fingerprint)
        appels = self._verifier("dossier-1", [], taille=0)  # etag inchange
        self.assertEqual(appels["1"], 1, "le contenu a bien ete lu")
        self.assertEqual(
            doc.nc_folder_fingerprint, self._empreinte([]),
            "l'empreinte d'un dossier vide est rangee comme les autres")

    def test_le_premier_depot_dans_un_dossier_vide_est_annonce(self):
        """La suite du cas : le fichier depose EST annonce."""
        doc = self._doc("REL-VIDE-2")
        self._verifier("dossier-1", [], taille=0)  # passage de la montee
        self.assertEqual(doc.nc_folder_fingerprint, self._empreinte([]))
        # Un depot : l'etag du dossier bouge, un enfant apparait.
        self._verifier("dossier-2", DEUX)
        self.assertTrue(self._activite(doc), "une to-do pour le depot")
        self.assertTrue(self._notes(doc), "et la note au fil")
        self.assertIn("deck-fr.pdf: added (1204000 bytes)",
                      self._texte(self._activite(doc).note))
        self.assertEqual(doc.nc_folder_fingerprint, self._empreinte(DEUX))
        self.assertEqual(self.config.last_sync_message,
                         self._compte(changed=1, total=1),
                         "et le compte annonce a l'operateur le porte")

    def test_un_document_neuf_sur_un_dossier_vide_entend_son_premier_depot(self):
        """Le scénario complet, celui qu'aucun amorcage ne rattrape :
        un document CREE APRES, sur un dossier encore vide (un dossier de deck
        ouvert avant que le deck existe), le bouton « Rafraichir » que
        l'operateur presse en posant le chemin, puis le premier depot."""
        doc = self.env["project.document"].create({
            "name": "Essai REL-VIDE-4", "code": "REL-VIDE-4",
            "type_id": self.type_doc.id, "nc_config_id": self.config.id,
            "nc_file_path": DOSSIER, "owner_id": self.anglo.id,
        })
        self.assertFalse(doc.nc_etag)
        patcheur, _ = self._patch("dossier-1", [], taille=0)
        with patcheur:
            doc.action_refresh_from_nextcloud()   # le geste de l'operateur
        self.assertEqual(doc.nc_etag, "dossier-1", "le bouton a range l'etag")
        self.assertEqual(doc.nc_folder_fingerprint, self._empreinte([]),
                         "et l'empreinte dans le meme geste (invariant)")
        self._verifier("dossier-1", [], taille=0)  # passage du travail
        self.assertEqual(doc.nc_folder_fingerprint, self._empreinte([]))
        self._verifier("dossier-2", DEUX)          # les decks sont deposes
        self.assertTrue(self._activite(doc), "le depot EST annonce")
        self.assertIn("deck-fr.pdf: added (1204000 bytes)",
                      self._texte(self._activite(doc).note))
        self.assertTrue(self._notes(doc))

    def test_un_dossier_vide_amorce_annonce_bien_son_premier_depot(self):
        """Contre-epreuve (inchangee) : avec l'empreinte vide posee a la main
        (comme le ferait un amorçage externe), le depot etait deja
        annonce. Le trou ne tenait qu'a la valeur de verite."""
        doc = self._doc("REL-VIDE-3", empreinte=self._empreinte([]))
        self._verifier("dossier-2", DEUX)
        self.assertTrue(self._activite(doc))
        self.assertIn("deck-fr.pdf: added (1204000 bytes)",
                      self._texte(self._activite(doc).note))


@tagged("post_install", "-at_install")
class TestDossierAlertePerdue(SocleDossier):
    """L'alerte est posee AVANT que l'etag soit range, et
    la to-do ne peut plus emporter la note."""

    def test_une_to_do_qui_echoue_laisse_la_note_au_fil(self):
        """(b) La planification de l'activite est entouree : un avertissement
        au journal nomme le document et la cause, et la note au fil — ce qui
        survit — est posee quoi qu'il arrive."""
        doc = self._doc("REL-PERDU-1", empreinte=self._empreinte(DEUX))
        change = [dict(DEUX[0], etag="e-fr-2", size=1_300_000), DEUX[1]]

        def casse(self, *a, **kw):
            raise RuntimeError("couche de notification en vrac")

        with patch.object(type(doc), "activity_schedule", casse), \
                self.assertLogs(self.JOURNAL, "WARNING") as journal:
            self._verifier("dossier-2", change)
        self.assertFalse(self._activite(doc), "la to-do n'a pas pu etre posee")
        self.assertTrue(self._notes(doc), "la note au fil, elle, est posee")
        self.assertIn("deck-fr.pdf: changed",
                      self._texte(self._notes(doc).body))
        self.assertTrue(
            any("REL-PERDU-1" in ligne and "couche de notification" in ligne
                for ligne in journal.output),
            "l'avertissement nomme le document et la cause : %s" % journal.output)
        self.assertEqual(doc.nc_etag, "dossier-2")
        self.assertEqual(doc.nc_folder_fingerprint, self._empreinte(change),
                         "l'etat range est entier : rien ne taira le prochain")
        self.assertEqual(self.config.last_sync_status, "success")
        self.assertEqual(self.config.last_sync_message,
                         self._compte(changed=1, total=1),
                         "le passage est compte")
        # Et le changement SUIVANT est bien annonce.
        encore = [dict(change[0], etag="e-fr-3", size=1_400_000), DEUX[1]]
        self._verifier("dossier-3", encore)
        self.assertTrue(self._activite(doc), "le prochain changement sort")

    def test_une_to_do_qui_avorte_la_transaction_laisse_la_note_au_fil(self):
        """(b bis) La VRAIE erreur de base — celle pour laquelle le point de
        reprise existe.

        L'essai au-dessus fait lever une erreur PYTHON ordinaire : le curseur
        n'en souffre pas, et le `try/except` seul suffirait à la tenir. La
        couche de notification, elle, écrit en base (le `mail.activity`, ses
        suiveurs, ses notifications, ses contraintes), et une erreur SQL AVORTE
        la transaction : tout ce qui suit lève `InFailedSqlTransaction` jusqu'au
        prochain ROLLBACK. Sans le `cr.savepoint()`, la note au fil tombe avec
        la to-do, le passage s'arrête sur ce document et l'état de la
        configuration ne s'écrit même plus. Retirer le point de reprise en gardant le
        `try/except` laissait pourtant la suite entière au vert : rien
        n'éprouvait l'autre moitié.
        """
        doc = self._doc("REL-PERDU-3", empreinte=self._empreinte(DEUX))
        change = [dict(DEUX[0], etag="e-fr-2", size=1_300_000), DEUX[1]]

        def avorte(self, *a, **kw):
            # `log_exceptions=False` : l'erreur est VOULUE, le journal du banc
            # n'a pas à porter une ligne ERROR pour un essai vert.
            self.env.cr.execute("SELECT 1 / 0", log_exceptions=False)

        with patch.object(type(doc), "activity_schedule", avorte), \
                self.assertLogs(self.JOURNAL, "WARNING") as journal:
            self._verifier("dossier-2", change)
        self.assertFalse(self._activite(doc), "la to-do n'a pas pu etre posee")
        self.assertTrue(self._notes(doc),
                        "la note au fil est posee : le curseur a ete rendu sain")
        self.assertIn("deck-fr.pdf: changed",
                      self._texte(self._notes(doc).body))
        self.assertTrue(
            any("REL-PERDU-3" in ligne and "division by zero" in ligne
                for ligne in journal.output),
            "l'avertissement nomme le document et la cause : %s" % journal.output)
        # Le passage CONTINUE : l'etat du document est range, et celui de la
        # configuration s'ecrit — deux ecritures qu'un curseur avorte refuse.
        self.assertEqual(doc.nc_etag, "dossier-2")
        self.assertEqual(doc.nc_folder_fingerprint, self._empreinte(change))
        self.assertEqual(self.config.last_sync_status, "success")
        self.assertEqual(self.config.last_sync_message,
                         self._compte(changed=1, total=1))
        # Et la transaction reste saine apres le passage.
        doc.write({"nc_file_size": 2_384_001})
        self.assertEqual(doc.nc_file_size, 2_384_001)

    def test_une_note_qui_echoue_laisse_l_etag_d_avant(self):
        """(a) L'ordre : les lignes, l'alerte, PUIS les valeurs. Une alerte
        perdue laisse l'etag du dernier passage, et le passage suivant regarde
        encore — une alerte repetee vaut mieux qu'une alerte perdue."""
        doc = self._doc("REL-PERDU-2", empreinte=self._empreinte(DEUX))
        change = [dict(DEUX[0], etag="e-fr-2", size=1_300_000), DEUX[1]]

        def casse(self, *a, **kw):
            raise RuntimeError("fil en vrac")

        with patch.object(type(doc), "message_post", casse):
            self._verifier("dossier-2", change)
        self.assertEqual(doc.nc_etag, "dossier-1", "l'etag d'avant est garde")
        self.assertEqual(doc.nc_folder_fingerprint, self._empreinte(DEUX),
                         "l'empreinte d'avant aussi")
        self.assertFalse(self._notes(doc))
        self.assertEqual(self.config.last_sync_status, "error")
        # Le passage suivant voit encore le changement, et le dit.
        self._verifier("dossier-2", change)
        self.assertTrue(self._notes(doc), "l'alerte n'est pas perdue")
        self.assertIn("deck-fr.pdf: changed",
                      self._texte(self._notes(doc).body))
        self.assertEqual(doc.nc_etag, "dossier-2")

    def test_une_alerte_ne_se_repete_pas_au_passage_suivant(self):
        """Durcissement (inchange) : l'alerte posee, l'etag est bien range, et
        le passage suivant ne la repete pas."""
        doc = self._doc("REL-REPET-1", empreinte=self._empreinte(DEUX))
        change = [dict(DEUX[0], etag="e-fr-2", size=1_300_000), DEUX[1]]
        self._verifier("dossier-2", change)
        self.assertEqual(len(self._activite(doc)), 1)
        self._verifier("dossier-2", change)
        self._verifier("dossier-2", change)
        self.assertEqual(len(self._activite(doc)), 1, "une seule to-do en trois passages")
        self.assertEqual(len(self._notes(doc)), 1)


@tagged("post_install", "-at_install")
class TestDossierComptes(SocleDossier):
    """Un seul message d'etat, qui porte TOUJOURS
    les quatre nombres, et un etat « error » reserve au cas ou TOUS les
    documents de la configuration ont erre."""

    def test_un_dossier_en_erreur_garde_le_compte_des_deplaces(self):
        quiet = self._doc("REL-CPT-1", empreinte=self._empreinte(DEUX))
        plafond = self._doc("REL-CPT-2", chemin="/Decks/Plafond",
                            empreinte=self._empreinte(DEUX))
        beaucoup = [{"name": "f%04d.pdf" % i, "size": i, "etag": "e%d" % i,
                     "dir": False} for i in range(MAX_PROPFIND_ENTRIES + 1)]
        appels = {"0": 0, "1": 0}

        def faux(config, path, depth="1", props=None, limit=None):
            appels[str(depth)] += 1
            dossier = path in (DOSSIER, "/Decks/Plafond")
            if not dossier:
                return []
            moi = {"href": PREFIXE + url_quote(path) + "/", "is_dir": True,
                   "name": path.rsplit("/", 1)[-1], "etag": "dossier-2",
                   "size": 10, "last_modified": "Mon, 2 Nov 2026 21:12:51 GMT"}
            if str(depth) == "0":
                return [moi]
            enfants = beaucoup if path == "/Decks/Plafond" else DEUX
            return [moi] + [
                {"href": PREFIXE + url_quote(path + "/" + c["name"]),
                 "is_dir": False, "name": c["name"], "etag": c["etag"],
                 "size": c["size"], "last_modified": ""} for c in enfants]

        with patch.object(self.Config, "_webdav_propfind", autospec=True,
                          side_effect=faux):
            self.env["project.document"]._cron_check_nc_modifications()
        self.assertEqual(quiet.nc_etag, "dossier-2", "le dossier deplace est traite")
        self.assertEqual(plafond.nc_etag, "dossier-1", "le tronque ne conclut rien")
        self.assertEqual(self.config.last_sync_status, "partial",
                         "un seul document sur deux cale : « partial », pas "
                         "« error » — un chemin disparu ne peint pas la "
                         "configuration en rouge tous les jours")
        self.assertEqual(
            self.config.last_sync_message,
            self._compte(quiet=1, errors=1, total=2),
            "le dossier deplace sans changement reste au compte malgre l'erreur")

    def test_un_document_sans_etag_rendu_est_compte_comme_non_verifie(self):
        """Un PROPFIND qui ne rend pas d'etag (propstat en 404, prop absente) :
        le document n'est pas verifie, et l'operateur le LIT maintenant au lieu
        de lire « 0 modifie sur 2 »."""
        vu = self._doc("REL-ETAG-1", empreinte=self._empreinte(DEUX))
        muet = self._doc("REL-ETAG-2", chemin="/Decks/Muet",
                         empreinte=self._empreinte(DEUX))

        def faux(config, path, depth="1", props=None, limit=None):
            if path == "/Decks/Muet":
                return [{"href": PREFIXE + url_quote(path) + "/", "is_dir": True,
                         "name": "Muet", "size": 0}]  # aucune cle etag
            if path != DOSSIER:
                return []
            moi = {"href": PREFIXE + url_quote(path) + "/", "is_dir": True,
                   "name": "x", "etag": "dossier-1", "size": 10}
            return [moi] if str(depth) == "0" else [moi] + [
                {"href": PREFIXE + url_quote(path + "/" + c["name"]),
                 "is_dir": False, "name": c["name"], "etag": c["etag"],
                 "size": c["size"]} for c in DEUX]

        with patch.object(self.Config, "_webdav_propfind", autospec=True,
                          side_effect=faux), \
                self.assertLogs(self.JOURNAL, "WARNING") as journal:
            self.env["project.document"]._cron_check_nc_modifications()
        self.assertEqual(self.config.last_sync_status, "success",
                         "un document non verifie n'est pas une erreur")
        self.assertEqual(self.config.last_sync_message,
                         self._compte(unchecked=1, total=2))
        self.assertEqual(muet.nc_etag, "dossier-1")
        self.assertTrue(
            any("REL-ETAG-2" in ligne for ligne in journal.output),
            "le journal nomme le document saute : %s" % journal.output)
        self.assertTrue(vu.nc_etag, "l'autre document a bien ete vu")

    def test_un_propfind_sans_reponse_est_compte_comme_non_verifie(self):
        """L'autre moitie du compte : un PROPFIND qui ne rend AUCUNE entree."""
        doc = self._doc("REL-ETAG-3", empreinte=self._empreinte(DEUX))

        def faux(config, path, depth="1", props=None, limit=None):
            return []

        with patch.object(self.Config, "_webdav_propfind", autospec=True,
                          side_effect=faux), \
                self.assertLogs(self.JOURNAL, "WARNING") as journal:
            self.env["project.document"]._cron_check_nc_modifications()
        self.assertEqual(self.config.last_sync_message,
                         self._compte(unchecked=1, total=1))
        self.assertEqual(self.config.last_sync_status, "success")
        self.assertEqual(doc.nc_etag, "dossier-1")
        self.assertTrue(any("REL-ETAG-3" in l for l in journal.output),
                        journal.output)

    def test_toutes_les_erreurs_rendent_la_configuration_rouge(self):
        """« error » quand TOUS les documents de la configuration ont erre."""
        self._doc("REL-CPT-3", empreinte=self._empreinte(DEUX))
        self._doc("REL-CPT-4", chemin="/Decks/Autre",
                  empreinte=self._empreinte(DEUX))

        def faux(config, path, depth="1", props=None, limit=None):
            raise RuntimeError("Nextcloud injoignable")

        with patch.object(self.Config, "_webdav_propfind", autospec=True,
                          side_effect=faux):
            self.env["project.document"]._cron_check_nc_modifications()
        self.assertEqual(self.config.last_sync_status, "error")
        self.assertEqual(self.config.last_sync_message,
                         self._compte(errors=2, total=2))


@tagged("post_install", "-at_install")
class TestDossierNoms(SocleDossier):
    """Ce que Nextcloud peut rendre d'inattendu, et les champs HTML."""

    # 🔴 Un nom Nextcloud ne peut pas porter de « / » : les balises fermantes
    # sont donc exclues, et un href qui en porterait un serait de toute facon
    # ecarte comme « hors du dossier ». Ce qui RESTE possible, et que le module
    # ne contraint pas (sa contrainte ne couvre que le chemin du document) :
    HOSTILES = [
        {"name": "Deck <img src=x onerror=alert(1)>.pdf", "size": 11,
         "etag": "h1", "dir": False},
        {"name": "Rapport & l'\u00e9t\u00e9 <b>2026<b>.pdf", "size": 12,
         "etag": "h2", "dir": False},
        {"name": 'javascript:alert(1) "cite".pdf', "size": 13, "etag": "h3",
         "dir": False},
    ]

    def test_un_nom_de_fichier_hostile_est_echappe_dans_la_to_do_et_au_fil(self):
        doc = self._doc("REL-HTML-1", empreinte=self._empreinte(DEUX))
        self._verifier("dossier-2", DEUX + self.HOSTILES)
        brut = str(self._activite(doc).note)
        self.assertNotIn("<img", brut, "la balise est echappee")
        self.assertIn("&lt;img src=x onerror=alert(1)&gt;", brut)
        self.assertNotIn("<b>", brut)
        self.assertIn("&amp;", brut)
        self.assertNotIn("href", brut, "aucun lien n'est fabrique")
        corps = str(self._notes(doc).body)
        self.assertNotIn("<img", corps)
        self.assertIn("&lt;img", corps)
        self.assertNotIn("<b>", corps)
        # Les noms restent lisibles pour qui lit.
        lu = self._texte(self._activite(doc).note)
        self.assertIn("Deck <img src=x onerror=alert(1)>.pdf: added (11 bytes)", lu)
        self.assertIn("javascript:alert(1) \"cite\".pdf: added", lu)
        self.assertIn("Rapport & l'\u00e9t\u00e9 <b>2026<b>.pdf: added", lu)

    def test_le_nom_du_dossier_lui_meme_ne_peut_pas_porter_de_chevrons(self):
        """La contrainte du modele ferme la porte en amont (chemin du document)."""
        with self.assertRaises(ValidationError):
            self._doc("REL-HTML-2", chemin="/Decks/<img src=x>")

    def test_un_chemin_a_sequence_pourcent_est_refuse_a_la_source(self):
        """Un chemin qui se decoderait est refuse, pas decode. Aucun
        document ne peut donc porter un `%XX` dans son chemin."""
        with self.assertRaises(ValidationError):
            self._doc("REL-PCT-1", chemin="/Decks/Module %2F essai")

    def test_les_noms_a_pourcent_accents_espaces_apostrophes_font_le_tour(self):
        """Les enfants viennent de Nextcloud : leur nom n'est pas contraint.
        L'href est percent-encode par le serveur et decode une seule fois."""
        exotiques = [
            {"name": "100 % de l'ete.pdf", "size": 21, "etag": "x1", "dir": False},
            {"name": "Precis %2F non-decode.pdf", "size": 22, "etag": "x2", "dir": False},
            {"name": "Resume - ete 2026 (final).pdf", "size": 23, "etag": "x3", "dir": False},
            {"name": "deja vu #1 + 2 = 3.pdf", "size": 24, "etag": "x4", "dir": False},
            {"name": "Pr\u00e9sentation \u00e9t\u00e9 \u2014 v2.pdf", "size": 25,
             "etag": "x5", "dir": False},
        ]
        doc = self._doc("REL-NOMS-1", empreinte=self._empreinte(exotiques))
        self._verifier("dossier-2", exotiques)
        self.assertFalse(self._activite(doc),
                         "les noms exotiques font le tour sans bouger")
        self.assertEqual(doc.nc_folder_fingerprint, self._empreinte(exotiques))

    def test_un_dossier_accentue_reconnait_sa_propre_collection(self):
        """Un chemin accentué se reconnaît dans sa propre collection."""
        accentue = "/Soci\u00e9t\u00e9/Pr\u00e9sentations/Module \u00e9lectronique"
        doc = self._doc("REL-ACC-1", chemin=accentue,
                        empreinte=self._empreinte(DEUX))
        self._verifier("dossier-2", DEUX, chemin=accentue)
        self.assertFalse(self._activite(doc), "le contenu est bien relu")
        self.assertEqual(doc.nc_etag, "dossier-2")
        change = [dict(DEUX[0], etag="e-fr-9"), DEUX[1]]
        self._verifier("dossier-3", change, chemin=accentue)
        self.assertIn("Module \u00e9lectronique", self._texte(self._activite(doc).note))

    def test_une_collection_rendue_en_nfd_vide_le_dossier(self):
        """Durcissement : si l'href de la collection ne retombe pas EXACTEMENT
        sur le chemin du document (normalisation Unicode, casse), tout est
        ecarte comme « hors du dossier » et le dossier se lit VIDE a cette
        couche. Ce qui a
        change : l'appelant ne conclut plus rien d'un dossier lu vide qui
        annonce une taille — voir TestDossierLuVide."""
        nfc = "/Decks/Module \u00e9lectronique"
        nfd = "/Decks/Module e\u0301lectronique"

        def faux(config, path, depth="1", props=None, limit=None):
            base = PREFIXE + url_quote(nfd)
            return [
                {"href": base + "/", "is_dir": True, "name": "x",
                 "etag": "dossier-2", "size": 9},
                {"href": base + "/deck-fr.pdf", "is_dir": False,
                 "name": "deck-fr.pdf", "etag": "e-fr-1", "size": 12},
            ]

        with patch.object(self.Config, "_webdav_propfind", autospec=True,
                          side_effect=faux):
            enfants, tronque = self.config._webdav_folder_children(nfc)
        self.assertEqual(enfants, [], "le dossier se lit vide")
        self.assertFalse(tronque)

    def test_un_href_qui_se_decode_en_chemin_plus_profond_disparait(self):
        """Durcissement : un serveur qui sous-encode un `/` fait disparaitre
        l'enfant du contenu, en silence pour l'operateur (un avertissement au
        journal). Nextcloud encode bien : sans exploitation ici."""
        exotique = {"name": "a%2Fb.pdf", "size": 31, "etag": "y1", "dir": False}
        patcheur, _ = self._patch(
            "dossier-2", [exotique],
            hrefs={"a%2Fb.pdf": PREFIXE + url_quote(DOSSIER) + "/a%2Fb.pdf"})
        with patcheur:
            enfants, tronque = self.config._webdav_folder_children(DOSSIER)
        self.assertFalse(tronque)
        self.assertEqual(enfants, [], "l'enfant a disparu du contenu")

    def test_les_entrees_hors_du_dossier_sont_ignorees(self):
        """Un serveur qui repond plus profond que demande, ou a cote."""
        def faux(config, path, depth="1", props=None, limit=None):
            base = PREFIXE + url_quote(DOSSIER)
            return [
                {"href": base + "/", "is_dir": True, "name": "x",
                 "etag": "dossier-2", "size": 9},
                {"href": base + "/sous/", "is_dir": True, "name": "sous",
                 "etag": "z1", "size": 8},
                {"href": base + "/sous/petit-fils.pdf", "is_dir": False,
                 "name": "petit-fils.pdf", "etag": "z2", "size": 7},
                {"href": PREFIXE + url_quote("/Ailleurs/intrus.pdf"),
                 "is_dir": False, "name": "intrus.pdf", "etag": "z3", "size": 6},
            ]

        with patch.object(self.Config, "_webdav_propfind", autospec=True,
                          side_effect=faux):
            enfants, tronque = self.config._webdav_folder_children(DOSSIER)
        self.assertEqual([c["name"] for c in enfants], ["sous"],
                         "seul l'enfant direct compte")

    def test_un_dossier_dont_le_seul_enfant_est_un_dossier(self):
        seul = [{"name": "Gabarit", "size": 4_096, "etag": "g1", "dir": True}]
        doc = self._doc("REL-SEUL-1", empreinte=self._empreinte(seul))
        self._verifier("dossier-2", seul)
        self.assertFalse(self._activite(doc))
        grossi = [dict(seul[0], etag="g2", size=9_000)]
        self._verifier("dossier-3", grossi)
        self.assertIn("Gabarit: changed (4096 -> 9000 bytes, +4904)",
                      self._texte(self._activite(doc).note))

    def test_une_taille_qui_bouge_a_etag_egal_est_nommee(self):
        """L'empreinte porte le nom, la taille, l'etag et
        la nature de chaque enfant — elle se juge ENTIERE. Improbable sur
        Nextcloud (un fichier reecrit change d'etag), mais c'est la taille
        rangee que la comparaison suivante lira. Une nature qui change tombe
        dans la meme ligne : une ressource neuve porte un etag neuf."""
        doc = self._doc("REL-TAILLE-1", empreinte=self._empreinte(DEUX))
        grossi = [dict(DEUX[0], size=1_300_000), DEUX[1]]  # meme etag
        self._verifier("dossier-2", grossi)
        self.assertIn("deck-fr.pdf: changed (1204000 -> 1300000 bytes, +96000)",
                      self._texte(self._activite(doc).note))
        self.assertEqual(doc.nc_folder_fingerprint, self._empreinte(grossi))

    def test_le_plafond_se_compte_sur_les_enfants(self):
        """La collection elle-meme compte parmi les entrees
        d'un `depth=1`. Un dossier de MAX-1 enfants (499) etait declare coupe,
        donc plus jamais compare, et l'etat de la configuration restait rouge.
        Le plafond se juge maintenant sur les ENFANTS."""
        for combien, attendu in ((MAX_PROPFIND_ENTRIES - 1, False),
                                 (MAX_PROPFIND_ENTRIES, False),
                                 (MAX_PROPFIND_ENTRIES + 1, True)):
            enfants = [{"name": "f%04d.pdf" % i, "size": i, "etag": "e%d" % i,
                        "dir": False} for i in range(combien)]
            patcheur, _ = self._patch("dossier-2", enfants)
            with patcheur:
                lus, tronque = self.config._webdav_folder_children(DOSSIER)
            self.assertEqual(len(lus), combien, combien)
            self.assertEqual(tronque, attendu,
                             "%d enfants, tronque attendu : %s" % (combien, attendu))

    def test_le_listage_d_un_dossier_demande_plus_que_le_plafond(self):
        """Ce qui rend le plafond exact : le PROPFIND du listage demande la
        collection, le plafond d'enfants, et UN enfant de plus. Sans cette
        entree de rab, `tronque` ne pourrait jamais etre vrai."""
        vu = {}

        def faux(config, path, depth="1", props=None, limit=None):
            vu["limit"] = limit
            return [{"href": PREFIXE + url_quote(DOSSIER) + "/", "is_dir": True,
                     "name": "x", "etag": "dossier-2", "size": 9}]

        with patch.object(self.Config, "_webdav_propfind", autospec=True,
                          side_effect=faux):
            self.config._webdav_folder_children(DOSSIER)
        self.assertEqual(vu["limit"], MAX_PROPFIND_ENTRIES + 2)


@tagged("post_install", "-at_install")
class TestDossierLuVide(SocleDossier):
    """Un dossier lu vide ne se confond plus avec un
    dossier reellement vide. Le `oc:size` recursif deja lu au `depth=0` tranche
    — une taille annoncee et aucun enfant lu ne conclut RIEN, comme un listage
    tronque, avec un avertissement au journal qui nomme le document."""

    def test_un_dossier_qui_annonce_une_taille_et_se_lit_vide_ne_conclut_rien(self):
        doc = self._doc("REL-LUVIDE-1", empreinte=self._empreinte(DEUX))
        with self.assertLogs(self.JOURNAL, "WARNING") as journal:
            self._verifier("dossier-2", [], taille=2_384_000)
        self.assertFalse(self._activite(doc), "aucun retrait n'est annonce")
        self.assertFalse(self._notes(doc))
        self.assertEqual(doc.nc_etag, "dossier-1", "l'etag n'est pas range")
        self.assertEqual(doc.nc_folder_fingerprint, self._empreinte(DEUX),
                         "l'empreinte d'avant est gardee telle quelle")
        self.assertEqual(self.config.last_sync_status, "error")
        self.assertEqual(self.config.last_sync_message,
                         self._compte(errors=1, total=1))
        self.assertTrue(
            any("REL-LUVIDE-1" in ligne and "2384000" in ligne
                for ligne in journal.output),
            "le journal nomme le document et la taille annoncee : %s"
            % journal.output)

    def test_un_dossier_vraiment_vide_annonce_zero_et_se_range(self):
        """La contre-epreuve : `oc:size` a 0, le dossier est vraiment vide, et
        le retrait de ses deux fichiers est bien annonce."""
        doc = self._doc("REL-LUVIDE-2", empreinte=self._empreinte(DEUX))
        self._verifier("dossier-2", [], taille=0)
        lu = self._texte(self._activite(doc).note)
        self.assertIn("deck-fr.pdf: removed", lu)
        self.assertIn("deck-en.pdf: removed", lu)
        self.assertEqual(doc.nc_folder_fingerprint, self._empreinte([]))

    def test_un_dossier_lu_vide_a_l_amorce_ne_range_rien(self):
        """Le meme refus de conclure sur le chemin d'amorce : pas d'empreinte
        vide posee sur un dossier qu'on n'a pas su lire."""
        doc = self._doc("REL-LUVIDE-3")
        with self.assertLogs(self.JOURNAL, "WARNING"):
            self._verifier("dossier-1", [], taille=2_384_000)
        self.assertFalse(doc.nc_folder_fingerprint)
        self.assertEqual(self.config.last_sync_status, "error")


@tagged("post_install", "-at_install")
class TestDossierParseur(SocleDossier):
    """Ce que le parseur fait d'une reponse WebDAV inattendue."""

    MULTI_404_DABORD = """<?xml version="1.0"?>
<d:multistatus xmlns:d="DAV:" xmlns:oc="http://owncloud.org/ns">
 <d:response>
  <d:href>/remote.php/dav/files/service/Decks/Module%20Essai/</d:href>
  <d:propstat>
   <d:prop><d:getcontentlength/><d:getcontenttype/></d:prop>
   <d:status>HTTP/1.1 404 Not Found</d:status>
  </d:propstat>
  <d:propstat>
   <d:prop>
    <d:getetag>&quot;6a1f2b3c&quot;</d:getetag>
    <d:resourcetype><d:collection/></d:resourcetype>
    <oc:size>2384000</oc:size>
   </d:prop>
   <d:status>HTTP/1.1 200 OK</d:status>
  </d:propstat>
 </d:response>
</d:multistatus>"""

    FAIBLE = """<?xml version="1.0"?>
<d:multistatus xmlns:d="DAV:" xmlns:oc="http://owncloud.org/ns">
 <d:response>
  <d:href>/remote.php/dav/files/service/Decks/x.pdf</d:href>
  <d:propstat><d:prop>
    <d:getetag>W/&quot;6a1f2b3c&quot;</d:getetag>
    <d:resourcetype/>
    <d:getcontentlength>12</d:getcontentlength>
  </d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat>
 </d:response>
</d:multistatus>"""

    def test_un_propstat_404_rendu_en_premier_ne_perd_plus_rien(self):
        """Le parseur lit TOUS les propstat et retient celui
        qui porte un statut 200. Sabre rend le 200 d'abord, donc rien n'etait
        exploite — mais l'ordre inverse faisait d'un dossier un fichier SANS
        etag, que le travail sautait en silence."""
        lus = self.config._parse_propfind_response(self.MULTI_404_DABORD, DOSSIER)
        self.assertEqual(len(lus), 1)
        self.assertEqual(lus[0].get("etag"), "6a1f2b3c", "l'etag est lu")
        self.assertTrue(lus[0]["is_dir"], "et le dossier reste un dossier")
        self.assertEqual(lus[0]["size"], 2384000)

    def test_un_propstat_sans_statut_est_lu_quand_meme(self):
        """Le repli : sans aucun statut a 200, le premier propstat est lu."""
        brut = self.MULTI_404_DABORD.replace(
            "<d:status>HTTP/1.1 200 OK</d:status>", "")
        lus = self.config._parse_propfind_response(brut, DOSSIER)
        self.assertEqual(len(lus), 1)
        self.assertNotIn("etag", lus[0], "le premier propstat est celui du 404")

    def test_un_etag_faible_perd_son_prefixe_et_ses_guillemets(self):
        """`.strip('"')` seul sur `W/"abc"` laissait
        `W/"abc`. Stable d'un passage a l'autre, donc sans faux positif, mais
        c'est cette forme tronquee qui s'ecrivait au registre et dans la
        to-do."""
        lus = self.config._parse_propfind_response(self.FAIBLE, "/Decks/x.pdf")
        self.assertEqual(lus[0]["etag"], "6a1f2b3c")
        self.assertFalse(lus[0]["is_dir"])

    def test_le_plafond_du_parseur_suit_la_limite_demandee(self):
        """Le parametre de limite, a la source."""
        corps = ["<?xml version=\"1.0\"?>", '<d:multistatus xmlns:d="DAV:">']
        for i in range(5):
            corps.append(
                "<d:response><d:href>/remote.php/dav/files/service/Decks/"
                "f%d.pdf</d:href><d:propstat><d:prop><d:getetag>&quot;e%d"
                "&quot;</d:getetag></d:prop><d:status>HTTP/1.1 200 OK"
                "</d:status></d:propstat></d:response>" % (i, i))
        corps.append("</d:multistatus>")
        brut = "".join(corps)
        self.assertEqual(
            len(self.config._parse_propfind_response(brut, "/Decks", limit=2)), 2)
        self.assertEqual(
            len(self.config._parse_propfind_response(brut, "/Decks")), 5)

    SAIN = """<?xml version="1.0"?>
<d:multistatus xmlns:d="DAV:" xmlns:oc="http://owncloud.org/ns">
 <d:response>
  <d:href>/remote.php/dav/files/service/Decks/Module%20Essai/</d:href>
  <d:propstat>
   <d:prop>
    <d:getetag>&quot;6a1f2b3c&quot;</d:getetag>
    <d:resourcetype><d:collection/></d:resourcetype>
    <oc:size>2384000</oc:size>
   </d:prop>
   <d:status>HTTP/1.1 200 OK</d:status>
  </d:propstat>
 </d:response>
</d:multistatus>"""

    def test_un_etag_entre_guillemets_est_nettoye(self):
        lus = self.config._parse_propfind_response(self.SAIN, DOSSIER)
        self.assertEqual(lus[0].get("etag"), "6a1f2b3c")
        self.assertTrue(lus[0]["is_dir"])
        self.assertEqual(lus[0]["size"], 2384000)


@tagged("post_install", "-at_install")
class TestDossierEmpreinteOrpheline(SocleDossier):
    """Les trois ecrivains de `nc_etag` rangent l'empreinte
    dans le meme geste — le travail planifie, le bouton « Rafraichir » et
    l'assistant de televersement — et repointer un document efface l'empreinte
    de l'ancien chemin."""

    def test_le_bouton_rafraichir_range_l_empreinte_avec_l_etag(self):
        doc = self._doc("REL-ORPH-1", empreinte=self._empreinte(DEUX))
        change = [dict(DEUX[0], etag="e-fr-2", size=1_300_000), DEUX[1]]
        patcheur, _ = self._patch("dossier-2", change)
        with patcheur:
            doc.action_refresh_from_nextcloud()
        self.assertEqual(doc.nc_etag, "dossier-2", "l'etag neuf est range par le bouton")
        self.assertEqual(doc.nc_folder_fingerprint, self._empreinte(change),
                         "et l'empreinte du contenu lu avec lui")
        self._verifier("dossier-2", change)
        self.assertFalse(self._activite(doc),
                         "ce que l'operateur vient d'adopter n'est pas re-annonce")
        # Et le changement SUIVANT, lui, sort bien.
        encore = [dict(change[0], etag="e-fr-3", size=1_400_000), DEUX[1]]
        self._verifier("dossier-3", encore)
        self.assertIn("deck-fr.pdf: changed (1300000 -> 1400000 bytes, +100000)",
                      self._texte(self._activite(doc).note))

    def test_le_bouton_rafraichir_sur_un_dossier_illisible_garde_l_etag(self):
        """L'invariant plutot qu'un demi-etat : si le contenu ne peut pas etre
        lu, le bouton ne fait pas avancer l'etag non plus."""
        doc = self._doc("REL-ORPH-4", empreinte=self._empreinte(DEUX))
        patcheur, _ = self._patch("dossier-2", [], taille=2_384_000)
        with patcheur, self.assertLogs(self.JOURNAL, "WARNING"):
            doc.action_refresh_from_nextcloud()
        self.assertEqual(doc.nc_etag, "dossier-1", "l'etag n'a pas bouge")
        self.assertEqual(doc.nc_folder_fingerprint, self._empreinte(DEUX))

    def test_l_assistant_de_televersement_efface_l_empreinte(self):
        """Un televersement pose un FICHIER : l'empreinte du dossier d'avant ne
        lui survit pas. Et l'assistant ouvre toujours sa version — c'est un
        geste humain, le travail planifie n'en ouvre plus aucune."""
        doc = self._doc("REL-ORPH-3", empreinte=self._empreinte(DEUX))
        assistant = self.env["document.nc.upload.wizard"].create({
            "document_id": doc.id, "nc_config_id": self.config.id,
            "nc_file_path": DOSSIER + "/deck-fr.pdf",
            "file_name": "deck-fr.pdf", "version_number": "9.9",
            "file_data": base64.b64encode(b"%PDF-1.4 essai"),
            "create_version_record": True,
        })
        with patch.object(self.Config, "_webdav_mkcol"), \
                patch.object(self.Config, "_webdav_put"), \
                patch.object(self.Config, "_webdav_propfind", autospec=True,
                             return_value=[{"href": PREFIXE + "/x.pdf",
                                            "is_dir": False, "name": "x.pdf",
                                            "etag": "fichier-1", "size": 14}]):
            assistant.action_upload()
        self.assertFalse(doc.nc_folder_fingerprint, "l'empreinte est effacee")
        self.assertEqual(doc.nc_etag, "fichier-1")
        self.assertTrue(
            self.env["project.document.version"].search(
                [("document_id", "=", doc.id)]),
            "le geste humain ouvre bien une version")

    def test_changer_le_dossier_vise_efface_l_empreinte_de_l_ancien(self):
        """Repointer un document sur un AUTRE dossier comparait le contenu du
        neuf a l'empreinte de l'ancien : une alerte qui nommait tout, en
        ajout d'un cote et en retrait de l'autre."""
        doc = self._doc("REL-ORPH-2", empreinte=self._empreinte(DEUX))
        autre = [{"name": "rapport.docx", "size": 500, "etag": "r1", "dir": False}]
        doc.nc_file_path = "/Decks/Autre module"
        self.assertFalse(doc.nc_folder_fingerprint,
                         "l'empreinte est effacee au changement de chemin")
        self._verifier("dossier-2", autre, chemin="/Decks/Autre module")
        self.assertFalse(self._activite(doc), "rien n'est annonce : le contenu "
                         "du dossier neuf est simplement adopte")
        self.assertEqual(doc.nc_folder_fingerprint, self._empreinte(autre))
        # Et le premier vrai changement du dossier neuf est annonce.
        bouge = [dict(autre[0], etag="r2", size=700)]
        self._verifier("dossier-3", bouge, chemin="/Decks/Autre module")
        self.assertIn("rapport.docx: changed (500 -> 700 bytes, +200)",
                      self._texte(self._activite(doc).note))

    def test_reecrire_le_meme_chemin_garde_l_empreinte(self):
        """La contre-epreuve : ecrire le chemin qu'il a deja n'efface rien."""
        doc = self._doc("REL-ORPH-5", empreinte=self._empreinte(DEUX))
        doc.write({"nc_file_path": DOSSIER})
        self.assertEqual(doc.nc_folder_fingerprint, self._empreinte(DEUX))


@tagged("post_install", "-at_install")
class TestDossierLangueDossier(SocleDossier):
    """Les huit msgids neufs ne sont juges qu'en anglais par les autres essais :
    ici, on les lit dans le catalogue fr_CA, ou vit la traduction que lit
    un responsable francophone."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env["ir.module.module"]._load_module_terms(
            ["bf_document_nextcloud_sync"], ["fr_CA"], overwrite=True)
        cls.franco = cls.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Félix essai", "login": "felix@essai.invalid",
            "email": "felix@essai.invalid", "lang": "fr_CA",
        })

    def _doc_fr(self, code, empreinte=None):
        doc = self.env["project.document"].create({
            "name": "Essai " + code, "code": code,
            "type_id": self.type_doc.id, "nc_config_id": self.config.id,
            "nc_file_path": DOSSIER, "nc_etag": "dossier-1",
            "nc_file_size": 2_384_000, "owner_id": self.franco.id,
        })
        if empreinte is not None:
            doc.nc_folder_fingerprint = empreinte
        return doc

    def test_les_lignes_d_un_dossier_se_lisent_en_francais(self):
        doc = self._doc_fr("REL-FR-1", empreinte=self._empreinte(DEUX))
        apres = [dict(DEUX[0], etag="e-fr-2", size=1_300_000),
                 {"name": "deck-de.pdf", "size": 700, "etag": "n1", "dir": False}]
        self._verifier("dossier-2", apres)
        lu = self._texte(self._activite(doc).note)
        self.assertIn("Le contenu du dossier 'Module Essai' a changé sur "
                      "Nextcloud depuis la dernière vérification.", lu)
        self.assertIn("deck-fr.pdf : modifié (1204000 -> 1300000 octets, +96000)", lu)
        self.assertIn("deck-de.pdf : ajouté (700 octets)", lu)
        self.assertIn("deck-en.pdf : retiré", lu)
        self.assertEqual(self._activite(doc).summary,
                         "Fichier modifié sur Nextcloud : Essai REL-FR-1")
        self.assertIn("deck-fr.pdf : modifié", self._texte(self._notes(doc).body))

    def test_un_enfant_refait_a_la_meme_taille_en_francais(self):
        doc = self._doc_fr("REL-FR-2", empreinte=self._empreinte(DEUX))
        self._verifier("dossier-2", [dict(DEUX[0], etag="e-fr-3"), DEUX[1]])
        self.assertIn("deck-fr.pdf : modifié, même taille (1204000 octets)",
                      self._texte(self._activite(doc).note))

    def _compte_fr(self, changed=0, quiet=0, unchecked=0, errors=0, total=1):
        return ("Vérification : %d modifié(s), %d dossier(s) déplacé(s) "
                "sans que leur contenu change, %d non vérifié(s), "
                "%d erreur(s), sur %d documents"
                % (changed, quiet, unchecked, errors, total))

    def test_le_compte_des_dossiers_deplaces_se_lit_en_francais(self):
        """Le msgid unique, traduit : les quatre nombres, et
        l'espace avant le deux-point comme le reste du catalogue."""
        self.config.company_id.partner_id.lang = "fr_CA"
        self._doc_fr("REL-FR-3", empreinte=self._empreinte(DEUX))
        self._verifier("dossier-2", DEUX)
        self.assertEqual(self.config.last_sync_message,
                         self._compte_fr(quiet=1, total=1))

    def test_le_compte_des_non_verifies_se_lit_en_francais(self):
        self.config.company_id.partner_id.lang = "fr_CA"
        doc = self._doc_fr("REL-FR-6", empreinte=self._empreinte(DEUX))

        def faux(config, path, depth="1", props=None, limit=None):
            return [{"href": PREFIXE + url_quote(DOSSIER) + "/", "is_dir": True,
                     "name": "x", "size": 0}]   # aucune cle etag

        with patch.object(self.Config, "_webdav_propfind", autospec=True,
                          side_effect=faux):
            self.env["project.document"]._cron_check_nc_modifications()
        self.assertEqual(self.config.last_sync_message,
                         self._compte_fr(unchecked=1, total=1))
        self.assertEqual(doc.nc_etag, "dossier-1")

    def test_une_langue_desactivee_chez_le_responsable_garde_la_note(self):
        """`_nc_installed_lang` protege la langue du
        CONTEXTE, pas celle que la couche de notification lit sur la fiche du
        responsable notifie. Un responsable dont la fiche garde un code
        desactive depuis (`fr_FR` par exemple)
        faisait lever « Invalid language code » et emportait toute l'alerte.

        La note au fil — ce qui survit a une to-do faite — est maintenant posee
        quoi qu'il arrive, le passage est compte, et l'etat range est entier :
        rien ne taira le prochain changement."""
        installees = [c for c, _n in self.env["res.lang"].get_installed()]
        if "fr_FR" in installees:
            self.skipTest("fr_FR est active sur cette base")
        doc = self._doc_fr("REL-FR-4", empreinte=self._empreinte(DEUX))
        self.env.cr.execute("UPDATE res_partner SET lang = 'fr_FR' WHERE id = %s",
                            (self.franco.partner_id.id,))
        self.env.invalidate_all()
        self.assertEqual(self.franco.lang, "fr_FR")
        self.config.company_id.partner_id.lang = "fr_CA"
        doc.company_id.partner_id.lang = "fr_CA"
        change = [dict(DEUX[0], etag="e-fr-4"), DEUX[1]]
        self._verifier("dossier-2", change)
        self.assertTrue(self._notes(doc), "la note au fil est posee")
        self.assertIn("deck-fr.pdf : modifié", self._texte(self._notes(doc).body))
        self.assertEqual(doc.nc_etag, "dossier-2")
        self.assertEqual(doc.nc_folder_fingerprint, self._empreinte(change),
                         "l'etat range est entier")
        self.assertEqual(self.config.last_sync_message,
                         self._compte_fr(changed=1, total=1),
                         "le passage est compte")
        # Et le changement SUIVANT est encore vu, et dit.
        encore = [dict(change[0], etag="e-fr-5", size=1_300_000), DEUX[1]]
        self._verifier("dossier-3", encore)
        self.assertEqual(len(self._notes(doc)), 2,
                         "le prochain changement est dit lui aussi")

    def test_un_abonne_dont_la_langue_est_desactivee_ne_casse_rien(self):
        """Ce qui tient : le code mort d'un ABONNE tiers (un contact client
        ajoute au suivi) ne fait pas tomber la note. Seule la langue du
        responsable notifie le fait."""
        installees = [c for c, _n in self.env["res.lang"].get_installed()]
        if "fr_FR" in installees:
            self.skipTest("fr_FR est active sur cette base")
        doc = self._doc_fr("REL-FR-5", empreinte=self._empreinte(DEUX))
        tiers = self.env["res.partner"].create({"name": "Fournisseur essai",
                                                "email": "f@essai.invalid"})
        doc.message_subscribe(partner_ids=tiers.ids)
        self.env.cr.execute("UPDATE res_partner SET lang = 'fr_FR' WHERE id = %s",
                            (tiers.id,))
        self.env.invalidate_all()
        change = [dict(DEUX[0], etag="e-fr-5"), DEUX[1]]
        self._verifier("dossier-2", change)
        self.assertEqual(doc.nc_etag, "dossier-2")
        self.assertTrue(self._notes(doc), "la note au fil est bien posee")
        self.assertTrue(self._activite(doc))
        self.assertEqual(self.config.last_sync_status, "success")
