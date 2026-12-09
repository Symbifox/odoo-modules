"""Un etag de DOSSIER n'est pas l'etag de son contenu.

L'etag d'un dossier Nextcloud bouge à tout geste dans l'arbre, une copie serveur
SORTANTE comprise : un document lié à un dossier (un deck, une politique, un
formulaire) recevait une version brouillon et une to-do alors qu'aucun de ses
fichiers n'avait bougé.

Ce que ces essais tiennent :
- l'etag du dossier reste le filtre d'entrée (Nextcloud le propage vers le haut),
  mais c'est la comparaison du CONTENU qui tranche;
- un contenu identique ne dit RIEN, et l'etag neuf est quand même rangé;
- un vrai changement NOMME le fichier, avec l'ancienne et la nouvelle taille;
- plus aucune version brouillon n'est ouverte par le travail planifié : le numéro
  d'une version appartient à qui pose une édition;
- un listage tronqué ne conclut rien, dans aucun sens.

Aucun réseau : le PROPFIND de la configuration est simulé, aux deux profondeurs.
"""

import html as html_lib
import re
from unittest.mock import patch
from urllib.parse import quote as url_quote

from odoo.tests import TransactionCase, tagged

from odoo.addons.bf_document_nextcloud_sync.models.nextcloud_document_config import (
    MAX_PROPFIND_ENTRIES,
)

PREFIXE = "/remote.php/dav/files/service"
DOSSIER = "/Decks/Module Signature electronique"
JOURNAL = "odoo.addons.bf_document_nextcloud_sync.models.project_document"
QUATRE = [
    {"name": "deck-fr.pdf", "size": 1_204_000, "etag": "e-fr-1", "dir": False},
    {"name": "deck-fr.pptx", "size": 2_410_000, "etag": "e-fr-2", "dir": False},
    {"name": "deck-en.pdf", "size": 1_180_000, "etag": "e-en-1", "dir": False},
    {"name": "deck-en.pptx", "size": 2_390_000, "etag": "e-en-2", "dir": False},
]


@tagged("post_install", "-at_install")
class TestDossierContenu(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for code in ("fr_CA", "en_CA"):
            cls.env["res.lang"]._activate_lang(code)
        cls.config = cls.env["nextcloud.document.config"].create({
            "name": "Essai dossier",
            "nextcloud_base_url": "https://nc.example.test",
            "webdav_path": "/remote.php/dav/files/",
            "nextcloud_user": "service",
        })
        cls.Config = type(cls.config)
        # L'état de la configuration se lit dans la langue de la société : on
        # l'épingle, sinon l'essai suppose la langue de la base qui l'accueille.
        cls.config.company_id.partner_id.lang = "en_CA"
        cls.type_doc = cls.env["project.document.type"].create(
            {"name": "Présentation", "code": "PRE453"})
        cls.anglo = cls.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Ann Essai", "login": "ann@essai.invalid",
            "email": "ann@essai.invalid", "lang": "en_CA",
        })

    # ------------------------------------------------------------------
    # Outils : un arbre simulé, aux deux profondeurs
    # ------------------------------------------------------------------
    def _doc(self, code, chemin=DOSSIER, etag="dossier-1", taille=7_184_000,
             empreinte=None, owner=None):
        doc = self.env["project.document"].create({
            "name": "Présentation " + code, "code": code,
            "type_id": self.type_doc.id, "nc_config_id": self.config.id,
            "nc_file_path": chemin, "nc_etag": etag, "nc_file_size": taille,
            "owner_id": (owner or self.anglo).id,
        })
        if empreinte is not None:
            doc.nc_folder_fingerprint = empreinte
        return doc

    def _empreinte(self, enfants):
        return self.env["project.document"]._nc_folder_fingerprint_value(enfants)

    def _propfind(self, etag_dossier, enfants, chemin=DOSSIER, est_dossier=True,
                  taille=7_184_000, modifie="Mon, 2 Nov 2026 21:12:51 GMT"):
        """Le PROPFIND de la configuration, simulé aux profondeurs 0 et 1.

        Compte aussi les appels par profondeur : un passage qui n'a pas besoin
        du contenu ne doit pas aller le lire.
        """
        appels = {"0": 0, "1": 0}

        def entree(nc_path, etag, size, is_dir):
            return {
                "href": PREFIXE + url_quote(nc_path) + ("/" if is_dir else ""),
                "is_dir": is_dir, "name": nc_path.rsplit("/", 1)[-1],
                "etag": etag, "size": size, "last_modified": modifie,
            }

        def faux(config, path, depth="1", props=None, limit=None):
            appels[str(depth)] = appels.get(str(depth), 0) + 1
            if path != chemin:
                return []
            moi = entree(chemin, etag_dossier, taille, est_dossier)
            if str(depth) == "0":
                return [moi]
            return [moi] + [
                entree(chemin + "/" + c["name"], c["etag"], c["size"], c.get("dir", False))
                for c in enfants
            ]

        patcheur = patch.object(self.Config, "_webdav_propfind", autospec=True,
                                side_effect=faux)
        return patcheur, appels

    def _verifier(self, etag_dossier, enfants, **kw):
        patcheur, appels = self._propfind(etag_dossier, enfants, **kw)
        with patcheur:
            self.env["project.document"]._cron_check_nc_modifications()
        return appels

    def _texte(self, valeur):
        """Le texte d'un champ HTML, balises retirées et entités rendues.

        Le champ `note` d'une activité et le corps d'un message sont des champs
        HTML : ils échappent le « > » de nos lignes en `&gt;` et ramènent
        l'apostrophe de `&#39;` à `\'`. On juge le texte, pas l'échappement.
        """
        return html_lib.unescape(re.sub(r"<[^>]+>", " ", str(valeur)))

    def _activite(self, doc):
        return self.env["mail.activity"].search(
            [("res_model", "=", "project.document"), ("res_id", "=", doc.id)])

    def _notes(self, doc):
        return doc.message_ids.filtered(lambda m: m.message_type == "comment")

    def _versions(self, doc):
        return self.env["project.document.version"].search([("document_id", "=", doc.id)])

    def _rien_dit(self, doc):
        self.assertFalse(self._activite(doc), "aucune to-do attendue")
        self.assertFalse(self._notes(doc), "aucune note au fil attendue")
        self.assertFalse(self._versions(doc), "aucune version attendue")

    # ------------------------------------------------------------------
    # LE cas d'origine
    # ------------------------------------------------------------------
    def test_un_etag_de_dossier_qui_bouge_sans_que_le_contenu_change_ne_dit_rien(self):
        """Une copie sortante : l'etag du dossier bouge, les quatre fichiers non."""
        doc = self._doc("DOC-SIGN-FR", empreinte=self._empreinte(QUATRE))
        appels = self._verifier("dossier-2-apres-la-copie", QUATRE)
        self._rien_dit(doc)
        self.assertEqual(doc.nc_etag, "dossier-2-apres-la-copie",
                         "l'etag neuf est rangé : le prochain passage ne relit pas le contenu")
        self.assertEqual(appels["1"], 1, "le contenu n'est lu qu'une fois")
        self.assertEqual(self.config.last_sync_status, "success")
        self.assertIn("1 folder(s) moved without their content changing",
                      self.config.last_sync_message)

    def test_un_dossier_dont_l_etag_n_a_pas_bouge_ne_coute_aucun_listage(self):
        doc = self._doc("DOC-SIGN-EN", empreinte=self._empreinte(QUATRE))
        appels = self._verifier("dossier-1", QUATRE)
        self._rien_dit(doc)
        self.assertEqual(appels["1"], 0, "rien ne bouge : le contenu n'est pas relu")

    # ------------------------------------------------------------------
    # Un vrai changement : la to-do NOMME ce qui a bougé
    # ------------------------------------------------------------------
    def test_un_enfant_modifie_nomme_le_fichier_et_sa_taille(self):
        doc = self._doc("DOC-BUDGET-FR", empreinte=self._empreinte(QUATRE))
        refait = [dict(c) for c in QUATRE]
        refait[0] = {**refait[0], "etag": "e-fr-1-bis", "size": 1_310_000}
        self._verifier("dossier-3", refait)
        activite = self._activite(doc)
        self.assertEqual(len(activite), 1)
        self.assertEqual(activite.summary,
                         "File changed on Nextcloud: Présentation DOC-BUDGET-FR")
        note = self._texte(activite.note)
        self.assertIn("The content of the folder 'Module Signature electronique' "
                      "changed", note)
        self.assertIn("deck-fr.pdf: changed (1204000 -> 1310000 bytes, +106000)", note)
        self.assertIn("<ul><li>", str(activite.note), "les lignes sont une liste HTML")
        self.assertNotIn("deck-en.pdf", note, "ce qui n'a pas bougé n'est pas nommé")
        self.assertFalse(self._versions(doc), "plus aucune version brouillon")
        # La note au fil porte le même compte : c'est elle qui survit à la to-do.
        self.assertEqual(len(self._notes(doc)), 1)
        self.assertIn("deck-fr.pdf: changed", self._texte(self._notes(doc).body))
        self.assertEqual(doc.nc_folder_fingerprint, self._empreinte(refait))

    def test_un_enfant_ajoute_et_un_enfant_retire_sont_nommes(self):
        doc = self._doc("DOC-GEN-FR", empreinte=self._empreinte(QUATRE))
        apres = [c for c in QUATRE if c["name"] != "deck-en.pptx"]
        apres.append({"name": "deck-fr-v2.pdf", "size": 900, "etag": "neuf", "dir": False})
        self._verifier("dossier-4", apres)
        note = self._texte(self._activite(doc).note)
        self.assertIn("deck-fr-v2.pdf: added (900 bytes)", note)
        self.assertIn("deck-en.pptx: removed", note)

    def test_un_enfant_refait_a_la_meme_taille_est_quand_meme_signale(self):
        """Un rendu rejoué peut faire le même octet : c'est l'etag qui le dit."""
        doc = self._doc("DOC-ROUTE-FR", empreinte=self._empreinte(QUATRE))
        refait = [dict(c) for c in QUATRE]
        refait[1] = {**refait[1], "etag": "e-fr-2-bis"}
        self._verifier("dossier-5", refait)
        self.assertIn("deck-fr.pptx: changed, same size (2410000 bytes)",
                      self._texte(self._activite(doc).note))

    def test_l_ordre_rendu_par_le_serveur_ne_compte_pas(self):
        doc = self._doc("DOC-ORDRE-FR", empreinte=self._empreinte(QUATRE))
        self._verifier("dossier-6", list(reversed(QUATRE)))
        self._rien_dit(doc)

    def test_un_enfant_homonyme_du_dossier_n_est_pas_pris_pour_le_dossier(self):
        """Un sous-dossier qui porte le nom de son parent : comparer les noms de base
        l'aurait fait disparaître du contenu, donc annoncé un retrait."""
        enfants = QUATRE + [{"name": "Module Signature electronique",
                             "size": 10, "etag": "sous", "dir": True}]
        doc = self._doc("DOC-HOMO-FR", empreinte=self._empreinte(enfants))
        self._verifier("dossier-7", enfants)
        self._rien_dit(doc)

    # ------------------------------------------------------------------
    # Premiers passages : jamais d'alarme, jamais de silence qui s'ignore
    # ------------------------------------------------------------------
    def test_un_dossier_sans_empreinte_dont_l_etag_a_bouge_adopte_son_contenu(self):
        doc = self._doc("DOC-AMORCE-1")
        self.assertFalse(doc.nc_folder_fingerprint)
        self._verifier("dossier-8", QUATRE)
        self._rien_dit(doc)
        self.assertEqual(doc.nc_folder_fingerprint, self._empreinte(QUATRE))
        # Une amorce n'est pas un faux positif évité : elle ne gonfle pas le
        # compte que l'opérateur lit sur la configuration. Depuis cette version ce
        # compte est UN message qui porte toujours les quatre nombres.
        self.assertEqual(
            self.config.last_sync_message,
            "Check: 0 changed, 0 folder(s) moved without their content "
            "changing, 0 not checked, 0 error(s), out of 1 documents")

    def test_un_dossier_sans_empreinte_dont_l_etag_n_a_pas_bouge_recoit_la_sienne(self):
        """La montée en 18.0.1.7.1 n'apporte aucune empreinte : un etag inchangé
        prouve que le contenu est celui du dernier passage, on peut l'adopter."""
        doc = self._doc("DOC-AMORCE-2")
        appels = self._verifier("dossier-1", QUATRE)
        self._rien_dit(doc)
        self.assertEqual(appels["1"], 1)
        self.assertEqual(doc.nc_folder_fingerprint, self._empreinte(QUATRE))

    def test_un_document_sans_etag_du_tout_ne_dit_rien_et_range_les_deux(self):
        doc = self._doc("DOC-AMORCE-3", etag=False)
        self._verifier("dossier-9", QUATRE)
        self._rien_dit(doc)
        self.assertEqual(doc.nc_etag, "dossier-9")
        self.assertEqual(doc.nc_folder_fingerprint, self._empreinte(QUATRE))

    def test_une_empreinte_illisible_ne_crie_pas_au_loup(self):
        """Elle ne crie pas au loup — et elle ne se fait pas passer pour une
        comparaison non plus.

        🔴 Autrefois, ce document tombait dans la branche silencieuse et
        gonflait le compte des « dossiers déplacés sans que leur contenu
        change » : l'opérateur lisait le compte d'une comparaison qui n'avait
        PAS eu lieu, et rien au journal ne disait que l'empreinte était
        illisible. Elle se compte désormais avec les NON VÉRIFIÉS, et
        l'avertissement nomme le document, son chemin et la cause. Le silence
        vis-à-vis de l'usager ne change pas, et l'empreinte neuve est rangée
        pour que le prochain passage compare enfin."""
        doc = self._doc("DOC-CASSE-1", empreinte="{ceci n'est pas du JSON")
        with self.assertLogs(JOURNAL, "WARNING") as journal:
            self._verifier("dossier-10", QUATRE)
        self._rien_dit(doc)
        self.assertEqual(doc.nc_folder_fingerprint, self._empreinte(QUATRE))
        self.assertEqual(doc.nc_etag, "dossier-10",
                         "l'etag neuf est rangé : le prochain passage compare")
        self.assertEqual(
            self.config.last_sync_message,
            "Check: 0 changed, 0 folder(s) moved without their content "
            "changing, 1 not checked, 0 error(s), out of 1 documents")
        self.assertEqual(self.config.last_sync_status, "success",
                         "un document non vérifié n'est pas une erreur")
        self.assertTrue(
            any("DOC-CASSE-1" in ligne and DOSSIER in ligne
                and "not readable JSON" in ligne
                for ligne in journal.output),
            "l'avertissement nomme le document, son chemin et la cause : %s"
            % journal.output)

    # ------------------------------------------------------------------
    # Un listage tronqué ne conclut rien
    # ------------------------------------------------------------------
    def test_un_listage_tronque_ne_conclut_ni_changement_ni_silence(self):
        """Au-DELÀ du plafond du PROPFIND, la liste est une COUPE du dossier :
        elle basculerait d'un passage à l'autre toute seule. On ne range même
        pas l'etag, pour regarder encore au prochain passage.

        ⚠️ Le plafond se compte sur les ENFANTS, la collection elle-même ne
        compte pas : il faut donc MAX + 1 enfants pour
        couper vraiment, et un dossier de MAX enfants se compare encore."""
        doc = self._doc("DOC-PLAFOND-1", empreinte=self._empreinte(QUATRE))
        beaucoup = [{"name": "f%04d.pdf" % i, "size": i, "etag": "e%d" % i, "dir": False}
                    for i in range(MAX_PROPFIND_ENTRIES + 1)]
        self._verifier("dossier-11", beaucoup)
        self._rien_dit(doc)
        self.assertEqual(doc.nc_etag, "dossier-1", "l'etag n'est pas rangé")
        self.assertEqual(doc.nc_folder_fingerprint, self._empreinte(QUATRE))
        self.assertEqual(self.config.last_sync_status, "error")
        self.assertIn("1 error(s)", self.config.last_sync_message)

    # ------------------------------------------------------------------
    # Un fichier reste un fichier
    # ------------------------------------------------------------------
    def test_un_fichier_modifie_pose_une_to_do_et_plus_de_version(self):
        doc = self._doc("DOC-FICHIER-1", chemin="/Politiques/POL-9001.pdf",
                        etag="fichier-1", taille=1024)
        self._verifier("fichier-2", [], chemin="/Politiques/POL-9001.pdf",
                       est_dossier=False, taille=2048)
        note = self._texte(self._activite(doc).note)
        self.assertIn("The file 'POL-9001.pdf' was changed on Nextcloud", note)
        self.assertIn("- ETag: fichier-1 -> fichier-2", note)
        self.assertIn("- Size: 1024 -> 2048 bytes (+1024)", note)
        self.assertFalse(self._versions(doc))
        self.assertFalse(doc.nc_folder_fingerprint, "un fichier n'a pas d'empreinte de dossier")

    def test_un_fichier_perd_l_empreinte_de_dossier_qu_il_tramait(self):
        """L'autre moitié de l'invariant : chemin qui n'est pas un dossier, empreinte effacée.

        Un document qui a pointé un dossier puis un fichier — ou qui traîne une
        empreinte d'avant la montée — la garderait sinon indéfiniment, et le jour
        où son chemin redevient un dossier, elle servirait de référence périmée :
        une alerte qui nomme tout. Rien ne gardait cette moitié.
        """
        doc = self._doc("DOC-ORPHELINE-1", chemin="/Politiques/POL-9001-B.pdf",
                        etag="fichier-1", taille=1024,
                        empreinte=self._empreinte(QUATRE))
        self.assertTrue(doc.nc_folder_fingerprint)
        self._verifier("fichier-2", [], chemin="/Politiques/POL-9001-B.pdf",
                       est_dossier=False, taille=2048)
        self.assertFalse(doc.nc_folder_fingerprint,
                         "l'empreinte d'un chemin qui n'est pas un dossier est effacée")
        self.assertTrue(self._activite(doc), "le changement du fichier est quand même dit")

    def test_un_fichier_a_etag_inchange_perd_aussi_l_empreinte(self):
        """L'autre chemin de la même moitié d'invariant : l'etag n'a PAS bougé.

        Un document posé sur un fichier qui traîne l'empreinte du dossier
        d'avant (ou d'avant la montée) ne passe jamais par la branche où l'etag
        bouge : la sienne est la branche silencieuse, et c'est elle qui doit
        l'effacer. Elle a longtemps réécrit la règle pour son compte — abîmer
        `_nc_keep_fingerprint_invariant` laissait alors la suite entièrement
        verte, les copies faisant le travail.
        """
        chemin = "/Politiques/POL-9001-C.pdf"
        doc = self._doc("DOC-ORPHELINE-2", chemin=chemin, etag="fichier-1",
                        taille=1024, empreinte=self._empreinte(QUATRE))
        self.assertTrue(doc.nc_folder_fingerprint)
        appels = self._verifier("fichier-1", [], chemin=chemin,
                                est_dossier=False, taille=1024)
        self.assertFalse(doc.nc_folder_fingerprint,
                         "l'empreinte d'un chemin qui n'est pas un dossier est "
                         "effacée, etag inchangé ou pas")
        self.assertEqual(doc.nc_etag, "fichier-1", "l'etag, lui, ne bouge pas")
        self._rien_dit(doc)
        self.assertEqual(appels["1"], 0,
                         "un fichier ne coûte aucun listage de contenu")
        self.assertEqual(self.config.last_sync_status, "success")
        self.assertEqual(
            self.config.last_sync_message,
            "Check: 0 changed, 0 folder(s) moved without their content "
            "changing, 0 not checked, 0 error(s), out of 1 documents",
            "effacer une empreinte orpheline n'est pas un changement à annoncer")

    def test_un_document_archive_reste_hors_du_passage(self):
        doc = self._doc("DOC-ARCHIVE-1", empreinte=self._empreinte(QUATRE))
        doc.state = "archived"
        self._verifier("dossier-12", [c for c in QUATRE[:2]])
        self._rien_dit(doc)
        self.assertEqual(doc.nc_etag, "dossier-1")
