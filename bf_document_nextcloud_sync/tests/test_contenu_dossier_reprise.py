"""Comparaison du contenu d'un dossier (18.0.1.7.1) : invariants et reprise.

L'invariant devenu l'unique domicile de la règle, le point de reprise autour de
`activity_schedule`, les quatre compteurs, l'absence de point de reprise
AILLEURS dans la boucle, les formes de contenu qui font mentir l'empreinte, et
l'enchaînement des trois écrivains de `nc_etag`.

Simulation volontairement DIFFÉRENTE de celle des autres essais là où elle
peut l'être : une partie des cas passe par le vrai parseur XML et le vrai
`_webdav_folder_children`, en ne remplaçant que la couche HTTP.

Aucun réseau : ni `requests`, ni clé Fernet.
"""

import html as html_lib
import json
import re
from unittest.mock import patch
from urllib.parse import quote as url_quote

from odoo.tests import TransactionCase, tagged

JOURNAL = "odoo.addons.bf_document_nextcloud_sync.models.project_document"
DOSSIER = "/Reprise/Module Deux"
TROIS = [
    {"name": "deck-fr.pdf", "size": 1_204_000, "etag": "f1", "dir": False},
    {"name": "deck-en.pdf", "size": 1_180_000, "etag": "e1", "dir": False},
    {"name": "sources", "size": 4_000_000, "etag": "s1", "dir": True},
]


class Socle2(TransactionCase):
    """Un banc d'essai bâti à neuf : même forme de simulation, écrite à part."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for code in ("fr_CA", "en_CA"):
            cls.env["res.lang"]._activate_lang(code)
        cls.config = cls.env["nextcloud.document.config"].create({
            "name": "Reprise",
            "nextcloud_base_url": "https://nc2.example.test",
            "webdav_path": "/remote.php/dav/files/",
            "nextcloud_user": "service",
        })
        cls.Config = type(cls.config)
        cls.Doc = cls.env["project.document"]
        cls.config.company_id.partner_id.lang = "en_CA"
        cls.type_doc = cls.env["project.document.type"].create(
            {"name": "Reprise", "code": "RL2"})
        cls.ann = cls.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Ann reprise", "login": "ann@essai2.invalid",
            "email": "ann@essai2.invalid", "lang": "en_CA",
        })
        cls.prefixe = "/remote.php/dav/files/service"

    # --- fabrique de documents ----------------------------------------
    def _doc(self, code, chemin=DOSSIER, etag="d-1", taille=6_384_000,
             empreinte=None, owner=True):
        doc = self.Doc.create({
            "name": "Reprise " + code, "code": code,
            "type_id": self.type_doc.id, "nc_config_id": self.config.id,
            "nc_file_path": chemin, "nc_etag": etag, "nc_file_size": taille,
            "owner_id": self.ann.id if owner else False,
        })
        if empreinte is not None:
            doc.nc_folder_fingerprint = empreinte
        return doc

    def _empreinte(self, enfants):
        return self.Doc._nc_folder_fingerprint_value(enfants)

    # --- simulation au niveau des dicts (comme test_contenu_dossier) -----------------
    def _patch(self, etag_dossier, enfants, chemin=DOSSIER, est_dossier=True,
               taille=6_384_000, sans_etag_dossier=False):
        appels = {"0": 0, "1": 0}

        def entree(nc_path, etag, size, is_dir):
            e = {
                "href": self.prefixe + url_quote(nc_path) + ("/" if is_dir else ""),
                "is_dir": is_dir, "name": nc_path.rsplit("/", 1)[-1],
                "size": size, "last_modified": "Mon, 2 Nov 2026 21:12:51 GMT",
            }
            if etag is not None:
                e["etag"] = etag
            return e

        def faux(config, path, depth="1", props=None, limit=None):
            # Le travail balaie TOUS les documents de la base : on ne compte
            # que les appels qui portent sur le chemin de l'essai.
            if path != chemin:
                return []
            appels[str(depth)] = appels.get(str(depth), 0) + 1
            moi = entree(chemin,
                         None if sans_etag_dossier else etag_dossier,
                         taille, est_dossier)
            if str(depth) == "0":
                return [moi]
            return [moi] + [
                entree(chemin + "/" + c["name"], c.get("etag"), c["size"],
                       c.get("dir", False))
                for c in enfants
            ]

        return patch.object(self.Config, "_webdav_propfind", autospec=True,
                            side_effect=faux), appels

    def _passage(self, etag_dossier, enfants, **kw):
        patcheur, appels = self._patch(etag_dossier, enfants, **kw)
        with patcheur:
            self.Doc._cron_check_nc_modifications()
        return appels

    # --- simulation au niveau HTTP (le vrai parseur) -------------------
    def _xml(self, chemin, etag, enfants, taille, depth):
        def reponse(nc_path, etag_, size, is_dir, avec_etag=True):
            rt = ("<d:resourcetype><d:collection/></d:resourcetype>"
                  if is_dir else "<d:resourcetype/>")
            bal_etag = ('<d:getetag>&quot;%s&quot;</d:getetag>' % etag_
                        if avec_etag else "")
            return (
                "<d:response><d:href>%s%s%s</d:href>"
                "<d:propstat><d:prop>%s%s<oc:size>%d</oc:size>"
                "<d:getlastmodified>Mon, 02 Nov 2026 21:12:51 GMT"
                "</d:getlastmodified></d:prop>"
                "<d:status>HTTP/1.1 200 OK</d:status></d:propstat>"
                "</d:response>"
            ) % (self.prefixe, url_quote(nc_path), "/" if is_dir else "",
                 rt, bal_etag, size)

        corps = [reponse(chemin, etag, taille, True)]
        if str(depth) == "1":
            for c in enfants:
                corps.append(reponse(
                    chemin + "/" + c["name"], c.get("etag") or "",
                    c["size"], c.get("dir", False),
                    avec_etag=c.get("etag") is not None))
        return ('<?xml version="1.0"?><d:multistatus xmlns:d="DAV:" '
                'xmlns:oc="http://owncloud.org/ns">%s</d:multistatus>'
                % "".join(corps))

    def _passage_http(self, etag_dossier, enfants, chemin=DOSSIER,
                      taille=6_384_000):
        """Le passage complet en ne remplaçant QUE la couche HTTP : le vrai
        parseur XML, le vrai `_webdav_folder_children`, le vrai travail."""
        appels = {"0": 0, "1": 0}

        class Reponse:
            status_code = 207

            def __init__(self, text):
                self.text = text

        vide = ('<?xml version="1.0"?><d:multistatus xmlns:d="DAV:"/>')

        def faux_http(methode, url, **kw):
            depth = kw["headers"]["Depth"]
            if not url.endswith(url_quote(chemin)):
                return Reponse(vide)
            appels[depth] = appels.get(depth, 0) + 1
            return Reponse(self._xml(chemin, etag_dossier, enfants, taille, depth))

        with patch("odoo.addons.bf_document_nextcloud_sync.models."
                   "nextcloud_document_config.requests.request", faux_http), \
                patch.object(self.Config, "_get_auth",
                             lambda s: ("service", "mot-de-passe")):
            self.Doc._cron_check_nc_modifications()
        return appels

    # --- lecture des traces -------------------------------------------
    def _texte(self, valeur):
        return html_lib.unescape(re.sub(r"<[^>]+>", " ", str(valeur)))

    def _activites(self, doc):
        return self.env["mail.activity"].search(
            [("res_model", "=", "project.document"), ("res_id", "=", doc.id)])

    def _notes(self, doc):
        return doc.message_ids.filtered(lambda m: m.message_type == "comment")

    def _versions(self, doc):
        return self.env["project.document.version"].search(
            [("document_id", "=", doc.id)])

    def _compte(self, changed=0, quiet=0, unchecked=0, errors=0, total=1):
        return ("Check: %d changed, %d folder(s) moved without their content "
                "changing, %d not checked, %d error(s), out of %d documents"
                % (changed, quiet, unchecked, errors, total))


# ======================================================================
# 1. L'INVARIANT, UNIQUE DOMICILE DE LA RÈGLE : les quatre cas
# ======================================================================
@tagged("post_install", "-at_install")
class TestInvariantQuatreCas(Socle2):
    """`_nc_keep_fingerprint_invariant` est désormais appelé par les deux
    branches du cron et par « Rafraîchir ». On éprouve, cas par cas : ce qui
    est ÉCRIT, ce qui est COMPTÉ, et le nombre de PROPFIND."""

    def test_cas1_amorce_sur_un_dossier_range_etag_et_empreinte(self):
        doc = self._doc("R2-INV-1", etag=False)
        appels = self._passage("d-9", TROIS)
        self.assertEqual(doc.nc_etag, "d-9")
        self.assertEqual(doc.nc_folder_fingerprint, self._empreinte(TROIS))
        self.assertFalse(self._activites(doc))
        self.assertFalse(self._notes(doc))
        self.assertFalse(self._versions(doc))
        self.assertEqual((appels["0"], appels["1"]), (1, 1),
                         "un depth=0 puis un listage")
        self.assertEqual(self.config.last_sync_message, self._compte(total=1),
                         "l'amorce n'entre dans AUCUNE des quatre colonnes")

    def test_cas2_amorce_sur_un_fichier_ne_coute_aucun_listage(self):
        doc = self._doc("R2-INV-2", chemin="/Reprise/x.pdf", etag=False)
        appels = self._passage("f-9", [], chemin="/Reprise/x.pdf",
                               est_dossier=False)
        self.assertEqual(doc.nc_etag, "f-9")
        self.assertFalse(doc.nc_folder_fingerprint)
        self.assertEqual((appels["0"], appels["1"]), (1, 0))

    def test_cas3_dossier_avec_empreinte_et_etag_fige_n_ecrit_rien(self):
        doc = self._doc("R2-INV-3", empreinte=self._empreinte(TROIS))
        avant = doc.write_date
        appels = self._passage("d-1", TROIS)
        self.assertEqual((appels["0"], appels["1"]), (1, 0),
                         "un sous-arbre inchangé ne coûte aucun listage")
        self.assertEqual(doc.write_date, avant, "aucune écriture n'est due")

    def test_cas4_dossier_sans_empreinte_et_etag_fige_recoit_la_sienne(self):
        """Le cas de la montée : les dossiers portent un etag, aucune empreinte."""
        doc = self._doc("R2-INV-4")
        appels = self._passage("d-1", TROIS)
        self.assertEqual(doc.nc_etag, "d-1", "l'etag ne bouge pas")
        self.assertEqual(doc.nc_folder_fingerprint, self._empreinte(TROIS))
        self.assertEqual((appels["0"], appels["1"]), (1, 1))
        self.assertFalse(self._activites(doc) or self._notes(doc))
        self.assertEqual(self.config.last_sync_message, self._compte(total=1),
                         "l'amorce d'une empreinte n'est comptée nulle part")

    def test_cas5_un_fichier_qui_traine_une_empreinte_la_perd_sans_alerte(self):
        doc = self._doc("R2-INV-5", chemin="/Reprise/y.pdf",
                        empreinte=self._empreinte(TROIS))
        appels = self._passage("d-1", [], chemin="/Reprise/y.pdf",
                               est_dossier=False)
        self.assertFalse(doc.nc_folder_fingerprint, "l'autre moitié de l'invariant")
        self.assertEqual((appels["0"], appels["1"]), (1, 0))
        self.assertFalse(self._notes(doc))

    def test_cas6_un_fichier_sans_empreinte_et_etag_fige_n_ecrit_rien(self):
        doc = self._doc("R2-INV-6", chemin="/Reprise/z.pdf")
        avant = doc.write_date
        self._passage("d-1", [], chemin="/Reprise/z.pdf", est_dossier=False)
        self.assertEqual(doc.write_date, avant,
                         "rien n'est dû : aucune écriture ne part")

    def test_cas7_invariant_en_echec_a_l_amorce_n_ecrit_pas_meme_l_etag(self):
        """Listage coupé : le passage refuse d'avancer l'etag, pour que le passage
        suivant regarde encore."""
        doc = self._doc("R2-INV-7", etag=False)
        gros = [{"name": "f%04d" % i, "size": i, "etag": "e%d" % i, "dir": False}
                for i in range(520)]
        with self.assertLogs(JOURNAL, "WARNING"):
            self._passage("d-9", gros)
        self.assertFalse(doc.nc_etag, "pas même l'etag")
        self.assertFalse(doc.nc_folder_fingerprint)
        self.assertEqual(self.config.last_sync_message,
                         self._compte(errors=1, total=1))

    def test_cas8_invariant_en_echec_a_etag_fige_n_ecrit_rien(self):
        doc = self._doc("R2-INV-8")
        gros = [{"name": "f%04d" % i, "size": i, "etag": "e%d" % i, "dir": False}
                for i in range(520)]
        with self.assertLogs(JOURNAL, "WARNING"):
            self._passage("d-1", gros)
        self.assertEqual(doc.nc_etag, "d-1")
        self.assertFalse(doc.nc_folder_fingerprint)
        self.assertEqual(self.config.last_sync_message,
                         self._compte(errors=1, total=1))

    def test_l_etag_et_l_empreinte_partent_toujours_du_meme_geste(self):
        """Toutes les sorties du travail, en une passe : jamais un etag neuf
        sans empreinte sur un chemin de dossier."""
        a = self._doc("R2-ACC-1", etag=False)                       # amorce
        b = self._doc("R2-ACC-2")                                   # montée
        c = self._doc("R2-ACC-3", empreinte=self._empreinte(TROIS))  # déplacé
        self._passage("d-2", TROIS)
        for doc in (a, b, c):
            self.assertTrue(doc.nc_etag and doc.nc_folder_fingerprint,
                            "%s : etag=%r empreinte=%r"
                            % (doc.code, doc.nc_etag, doc.nc_folder_fingerprint))

    def test_le_vrai_parseur_et_le_vrai_listage_tiennent_de_bout_en_bout(self):
        """Même scénario, mais seule la couche HTTP est remplacée : le XML est
        lu par `_parse_propfind_response`, le dossier par
        `_webdav_folder_children`."""
        doc = self._doc("R2-HTTP-1", etag=False)
        appels = self._passage_http("abc123", TROIS)
        self.assertEqual(doc.nc_etag, "abc123", "les guillemets sont tombés")
        self.assertEqual((appels["0"], appels["1"]), (1, 1))
        lu = json.loads(doc.nc_folder_fingerprint)
        self.assertEqual([c["name"] for c in lu["children"]],
                         ["deck-en.pdf", "deck-fr.pdf", "sources"])
        self.assertTrue([c for c in lu["children"] if c["dir"]],
                        "le sous-dossier est reconnu comme tel")
        # Et le changement d'un enfant, lu du vrai XML, est nommé.
        change = [dict(TROIS[0], etag="f2", size=1_300_000)] + TROIS[1:]
        self._passage_http("abc999", change)
        self.assertIn("deck-fr.pdf: changed",
                      self._texte(self._notes(doc).body))


# ======================================================================
# 2. LE POINT DE REPRISE PAR DOCUMENT : ce qu'il tient
# ======================================================================
@tagged("post_install", "-at_install")
class TestPointDeReprise(Socle2):

    def _sql_casse(self, cible_code, nom):
        """Un remplaçant qui fait lever une VRAIE erreur de base pour UN
        document nommé, et laisse passer les autres par le vrai chemin."""
        vrai = getattr(self.Doc.__class__, nom)

        def faux(self, *a, **kw):
            if self.code == cible_code:
                self.env.cr.execute("SELECT 1 / 0", log_exceptions=False)
                return None
            return vrai(self, *a, **kw)
        return faux

    def test_une_activite_qui_avorte_laisse_passer_les_documents_SUIVANTS(self):
        """La question du gabarit : le passage continue-t-il pour les
        documents d'APRÈS, et pas seulement pour celui-là ?"""
        casse = self._doc("R2-REP-A", empreinte=self._empreinte(TROIS))
        suivant = self._doc("R2-REP-B", empreinte=self._empreinte(TROIS))
        change = [dict(TROIS[0], etag="f2", size=1_300_000)] + TROIS[1:]
        with patch.object(type(casse), "activity_schedule",
                          self._sql_casse("R2-REP-A", "activity_schedule")), \
                self.assertLogs(JOURNAL, "WARNING"):
            self._passage("d-2", change)
        self.assertFalse(self._activites(casse))
        self.assertTrue(self._notes(casse), "sa note au fil sort")
        self.assertTrue(self._activites(suivant),
                        "le document SUIVANT a bien eu sa to-do")
        self.assertTrue(self._notes(suivant))
        self.assertEqual(casse.nc_etag, "d-2")
        self.assertEqual(suivant.nc_etag, "d-2")
        self.assertEqual(self.config.last_sync_message,
                         self._compte(changed=2, total=2),
                         "les deux documents sont comptés comme changés")
        self.assertEqual(self.config.last_sync_status, "success")

    def test_une_note_au_fil_qui_avorte_ne_coute_rien_au_reste_du_passage(self):
        """GARDE (corrigé). Cet essai AFFIRMAIT le défaut,
        sous le nom `test_une_note_au_fil_qui_avorte_emporte_TOUT_le_passage` :
        même scénario, attente inversée.

        La note au fil ÉCRIT elle aussi (le message, ses suiveurs, ses
        notifications). Une erreur de BASE y avortait la transaction : le
        `except` par document attrapait sans rendre un curseur sain, chaque
        document suivant errait, et le `config.write` de fin — hors du `try` —
        levait à son tour, donc l'exception sortait du travail planifié (etags
        annulés, `last_sync_*` jamais écrit, et le travail désactivé après 5
        échecs en 7 jours). Le point de reprise PAR DOCUMENT rend un curseur
        sain : le fautif revient à son état d'avant, le suivant est traité, et
        l'état de la configuration s'écrit.
        """
        a = self._doc("R2-NOTE-A", empreinte=self._empreinte(TROIS))
        b = self._doc("R2-NOTE-B", empreinte=self._empreinte(TROIS))
        change = [dict(TROIS[0], etag="f2", size=1_300_000)] + TROIS[1:]
        self.config.write({"last_sync_message": "temoin-avant"})
        leve = None
        try:
            with self.env.cr.savepoint():
                with patch.object(type(a), "message_post",
                                  self._sql_casse("R2-NOTE-A", "message_post")), \
                        self.assertLogs(JOURNAL, "WARNING") as journal:
                    self._passage("d-2", change)
                # Ce que fait le lanceur de crons avant de valider : plus rien
                # ne reste en attente pour lever après le travail.
                self.env.flush_all()
        except Exception as e:          # noqa: BLE001
            leve = e
        self.assertIsNone(leve, "le travail planifié ne lève plus : %r" % leve)
        # Le fautif est revenu à son état d'avant, sans aucune moitié : le
        # retour au point de reprise a vidé le cache, ces valeurs sont relues
        # en base.
        self.assertEqual(a.nc_etag, "d-1")
        self.assertEqual(a.nc_folder_fingerprint, self._empreinte(TROIS))
        self.assertFalse(self._notes(a))
        self.assertFalse(self._activites(a), "ni to-do sans note")
        self.assertFalse(self._versions(a))
        # Le document SUIVANT est traité de bout en bout.
        self.assertEqual(b.nc_etag, "d-2")
        self.assertEqual(b.nc_folder_fingerprint, self._empreinte(change))
        self.assertTrue(self._notes(b))
        self.assertTrue(self._activites(b))
        # L'état de la configuration est écrit, et le fautif est dans la
        # colonne des erreurs — nulle part ailleurs.
        self.assertEqual(self.config.last_sync_message,
                         self._compte(changed=1, errors=1, total=2))
        self.assertEqual(self.config.last_sync_status, "partial")
        self.assertTrue(
            any("R2-NOTE-A" in ligne and "division by zero" in ligne
                for ligne in journal.output),
            "l'avertissement nomme le document et la cause : %s" % journal.output)
        # Et le curseur est sain après le passage.
        b.write({"nc_file_size": 2_384_001})
        self.assertEqual(b.nc_file_size, 2_384_001)

    def test_une_note_au_fil_qui_leve_en_python_reste_contenue(self):
        """Le témoin : une erreur PYTHON dans la note, elle, est contenue — ce
        qui explique qu'aucun autre essai ne voie le cas d'au-dessus."""
        a = self._doc("R2-NOTE-C", empreinte=self._empreinte(TROIS))
        b = self._doc("R2-NOTE-D", empreinte=self._empreinte(TROIS))
        change = [dict(TROIS[0], etag="f2", size=1_300_000)] + TROIS[1:]

        def python_casse(self, *a, **kw):
            if self.code == "R2-NOTE-C":
                raise RuntimeError("fil en vrac")

        with patch.object(type(a), "message_post", python_casse):
            self._passage("d-2", change)
        self.assertEqual(a.nc_etag, "d-1", "l'alerte perdue garde l'etag d'avant")
        self.assertEqual(b.nc_etag, "d-2", "et le suivant passe")
        self.assertEqual(self.config.last_sync_message,
                         self._compte(changed=1, errors=1, total=2))

    def test_une_ecriture_hors_bornes_est_comptee_et_ne_coute_rien_aux_autres(self):
        """GARDE (corrigé). Cet essai AFFIRMAIT le défaut,
        sous le nom `test_une_ecriture_hors_bornes_emporte_le_passage_sans_
        etre_comptee` : même scénario, attente inversée.

        `nc_file_size` est un `int4` : un `oc:size` récursif au-delà de 2 Gio
        ne lève pas au `write()` mais au flush DIFFÉRÉ, donc hors de toute
        clause `except` du travail. C'est la SORTIE du point de reprise —
        `cr.savepoint(flush=True)`, dont `_FlushingSavepoint._close` rejoue le
        flush — qui provoque l'erreur DANS le `try` de ce document : retour au
        point de reprise, puis la levée, attrapée par le `except` du document.
        """
        a = self._doc("R2-GROS-A", empreinte=self._empreinte(TROIS))
        gros = self._doc("R2-GROS-B", chemin="/Reprise/video.mp4",
                         etag="v-1", taille=12)
        self.config.write({"last_sync_message": "temoin-avant"})
        change = [dict(TROIS[0], etag="f2", size=1_300_000)] + TROIS[1:]
        quand = "Mon, 2 Nov 2026 21:12:51 GMT"

        # ⚠️ La simulation ne délègue PAS à `patcheur.side_effect` : un objet
        # `_patch` de `mock` ne porte pas cet attribut, et la version de cet
        # essai qui l'appelait faisait errer TOUS les autres documents sur un
        # AttributeError venu de l'essai lui-même — ce qui est la vraie raison
        # pour laquelle son voisin perdait son etag.
        def faux(config, path, depth="1", props=None, limit=None):
            if path == "/Reprise/video.mp4":
                # 🔴 Le `oc:size` que Nextcloud rend pour un gros fichier :
                # au-delà de 2 Gio, il ne tient pas dans un `int4`.
                return [{
                    "href": self.prefixe + "/Reprise/video.mp4",
                    "is_dir": False, "name": "video.mp4", "etag": "v-2",
                    "size": 3_000_000_000, "last_modified": quand,
                }]
            if path != DOSSIER:
                return []
            moi = {
                "href": self.prefixe + url_quote(DOSSIER) + "/",
                "is_dir": True, "name": "Module Deux", "size": 6_384_000,
                "etag": "d-2", "last_modified": quand,
            }
            if str(depth) == "0":
                return [moi]
            return [moi] + [{
                "href": self.prefixe + url_quote(DOSSIER + "/" + c["name"]),
                "is_dir": bool(c.get("dir")), "name": c["name"],
                "etag": c["etag"], "size": c["size"], "last_modified": quand,
            } for c in change]

        leve = None
        try:
            with self.env.cr.savepoint():
                # 🔴 `odoo.sql_db` : psycopg rend la requête fautive en ERROR
                # (« bad query … integer out of range »). On la CAPTE ici —
                # c'est la preuve que l'UPDATE hors bornes a bien été tenté —
                # et `assertLogs` la garde hors du journal du banc : un essai
                # vert ne laisse pas un bruit qu'on prendrait pour un vrai
                # défaut au moment de poser.
                with patch.object(self.Config, "_webdav_propfind",
                                  autospec=True, side_effect=faux), \
                        self.assertLogs(JOURNAL, "WARNING") as journal, \
                        self.assertLogs("odoo.sql_db", "ERROR") as sql:
                    self.Doc._cron_check_nc_modifications()
                self.env.flush_all()
        except Exception as e:          # noqa: BLE001
            leve = e
        self.assertIsNone(leve, "le travail planifié ne lève plus : %r" % leve)
        self.assertTrue(
            any("integer out of range" in ligne for ligne in sql.output),
            "l'UPDATE hors bornes a bien été tenté : %s" % sql.output)
        # L'avertissement nomme LE document fautif : l'erreur différée n'est
        # pas mise au compte de son voisin, ni d'un passage entier.
        self.assertTrue(
            any("R2-GROS-B" in ligne and "integer out of range" in ligne
                for ligne in journal.output),
            "l'avertissement nomme le document et la cause : %s" % journal.output)
        # Le voisin est traité normalement.
        self.assertEqual(a.nc_etag, "d-2", "le voisin garde son etag neuf")
        self.assertTrue(self._notes(a))
        # Le fautif n'a rien laissé derrière lui : ni etag, ni taille, ni
        # l'alerte qui avait pourtant été posée avant l'écriture.
        self.assertEqual(gros.nc_etag, "v-1")
        self.assertEqual(gros.nc_file_size, 12)
        self.assertFalse(self._notes(gros))
        self.assertFalse(self._activites(gros))
        # Et il est compté, une seule fois, dans la colonne des erreurs.
        self.assertEqual(self.config.last_sync_message,
                         self._compte(changed=1, errors=1, total=2))
        self.assertEqual(self.config.last_sync_status, "partial")


    # --- cas supplémentaires ------------------------------------------
    def _ordre_du_travail(self, docs):
        """L'ordre dans lequel le travail planifié voit ces documents : sa
        propre recherche, réduite à ceux de l'essai (il balaie toute la base,
        et c'est cet ordre-là qui dit qui est au MILIEU)."""
        tous = self.Doc.search([
            ("nc_config_id", "!=", False),
            ("nc_file_path", "!=", False),
            ("state", "!=", "archived"),
        ])
        vises = {d.id for d in docs}
        return tous.filtered(lambda d: d.id in vises)

    def test_un_document_fautif_au_MILIEU_ne_coute_rien_aux_autres(self):
        """Ce qui manquait : UN fautif parmi PLUSIEURS, au milieu de l'ordre du
        travail — ni en tête, ni en queue. Les documents d'AVANT comme ceux
        d'APRÈS sont traités, le fautif tombe dans la colonne des erreurs et
        nulle part ailleurs (les quatre nombres s'additionnent au total), il ne
        laisse aucune moitié, et l'état de la configuration est écrit à la fin
        du passage."""
        docs = [self._doc("R2-MIL-%d" % i, empreinte=self._empreinte(TROIS))
                for i in range(5)]
        ordre = self._ordre_du_travail(docs)
        self.assertEqual(len(ordre), 5)
        fautif = ordre[2]
        autres = ordre[:2] + ordre[3:]
        self.assertEqual(len(autres), 4, "il y en a bien avant ET après")
        change = [dict(TROIS[0], etag="f2", size=1_300_000)] + TROIS[1:]
        self.config.write({"last_sync": False, "last_sync_status": "success",
                           "last_sync_message": "temoin-avant"})

        with patch.object(type(fautif), "message_post",
                          self._sql_casse(fautif.code, "message_post")), \
                self.assertLogs(JOURNAL, "WARNING") as journal:
            self._passage("d-2", change)

        for doc in autres:
            self.assertEqual(doc.nc_etag, "d-2", doc.code)
            self.assertEqual(doc.nc_folder_fingerprint,
                             self._empreinte(change), doc.code)
            self.assertEqual(len(self._notes(doc)), 1, doc.code)
            self.assertTrue(self._activites(doc), doc.code)
        # Le fautif est revenu à son état d'avant : pas d'etag sans empreinte,
        # pas d'alerte sans etag, pas de to-do sans note, aucune version.
        self.assertEqual(fautif.nc_etag, "d-1")
        self.assertEqual(fautif.nc_folder_fingerprint, self._empreinte(TROIS))
        self.assertFalse(self._notes(fautif))
        self.assertFalse(self._activites(fautif))
        self.assertFalse(self._versions(fautif))
        self.assertTrue(
            any(fautif.code in ligne and "division by zero" in ligne
                for ligne in journal.output), journal.output)
        # Les comptes : quatre modifiés, une erreur, cinq documents.
        self.assertEqual(self.config.last_sync_message,
                         self._compte(changed=4, errors=1, total=5))
        self.assertEqual(self.config.last_sync_status, "partial")
        self.assertTrue(self.config.last_sync, "le passage est daté")
        nombres = [int(n) for n in
                   re.findall(r"\d+", self.config.last_sync_message)]
        self.assertEqual(sum(nombres[:4]), nombres[4],
                         "les quatre nombres s'additionnent au total : %s"
                         % nombres)

    def test_les_deux_points_de_reprise_imbriques_tiennent_ensemble(self):
        """Le point de reprise de l'activité garde son rôle SOUS celui du
        document : dans le même passage, une to-do qui avorte n'emporte pas la
        note (le document est compté MODIFIÉ et son état est rangé), tandis
        qu'une note qui avorte annule tout ce document-là."""
        docs = [self._doc("R2-IMB-%d" % i, empreinte=self._empreinte(TROIS))
                for i in range(4)]
        ordre = self._ordre_du_travail(docs)
        self.assertEqual(len(ordre), 4)
        sans_todo, sans_rien = ordre[1], ordre[2]
        sains = ordre[0] + ordre[3]
        change = [dict(TROIS[0], etag="f2", size=1_300_000)] + TROIS[1:]

        with patch.object(type(sans_todo), "activity_schedule",
                          self._sql_casse(sans_todo.code,
                                          "activity_schedule")), \
                patch.object(type(sans_rien), "message_post",
                             self._sql_casse(sans_rien.code,
                                             "message_post")), \
                self.assertLogs(JOURNAL, "WARNING"):
            self._passage("d-2", change)

        # La to-do a avorté : la note sort quand même, l'état est rangé, et le
        # document compte parmi les modifiés.
        self.assertFalse(self._activites(sans_todo))
        self.assertTrue(self._notes(sans_todo), "la note au fil survit")
        self.assertEqual(sans_todo.nc_etag, "d-2")
        self.assertEqual(sans_todo.nc_folder_fingerprint,
                         self._empreinte(change))
        # La note a avorté : rien de ce document, et il compte en erreur.
        self.assertFalse(self._activites(sans_rien))
        self.assertFalse(self._notes(sans_rien))
        self.assertEqual(sans_rien.nc_etag, "d-1")
        self.assertEqual(sans_rien.nc_folder_fingerprint,
                         self._empreinte(TROIS))
        for doc in sains:
            self.assertEqual(doc.nc_etag, "d-2", doc.code)
            self.assertTrue(self._activites(doc), doc.code)
            self.assertTrue(self._notes(doc), doc.code)
        self.assertEqual(self.config.last_sync_message,
                         self._compte(changed=3, errors=1, total=4))
        self.assertEqual(self.config.last_sync_status, "partial")


# ======================================================================
# 3. LES QUATRE COMPTEURS ET L'ÉTAT
# ======================================================================
@tagged("post_install", "-at_install")
class TestComptesEtEtat(Socle2):

    def _passage_mixte(self, etag, enfants):
        """Un passage sur cinq documents du même dossier plus un dont le
        PROPFIND ne rend rien."""
        def faux(config, path, depth="1", props=None, limit=None):
            if path == "/Reprise/ailleurs":
                return []
            moi = {
                "href": self.prefixe + url_quote(path) + "/",
                "is_dir": True, "name": path.rsplit("/", 1)[-1],
                "size": 6_384_000, "etag": etag,
                "last_modified": "Mon, 2 Nov 2026 21:12:51 GMT",
            }
            if str(depth) == "0":
                return [moi]
            return [moi] + [{
                "href": self.prefixe + url_quote(path + "/" + c["name"])
                        + ("/" if c.get("dir") else ""),
                "is_dir": c.get("dir", False), "name": c["name"],
                "etag": c["etag"], "size": c["size"],
                "last_modified": "Mon, 2 Nov 2026 21:12:51 GMT",
            } for c in enfants]

        with patch.object(self.Config, "_webdav_propfind", autospec=True,
                          side_effect=faux), self.assertLogs(JOURNAL, "WARNING"):
            self.Doc._cron_check_nc_modifications()

    def test_les_quatre_nombres_ne_couvrent_pas_tous_les_documents(self):
        """FORME. Six documents, six sorts, quatre colonnes : l'amorce d'un
        document, l'amorce d'une empreinte (le sort des dossiers à la
        montée) et un document figé sont indiscernables dans le message
        d'état — une passe annoncerait « 0, 0, 0, 0 »."""
        change = self._doc("R2-CPT-1", empreinte=self._empreinte(TROIS))
        amorce = self._doc("R2-CPT-3", etag=False)
        montee = self._doc("R2-CPT-4")
        fige = self._doc("R2-CPT-5", empreinte=self._empreinte(TROIS))
        perdu = self._doc("R2-CPT-6", chemin="/Reprise/ailleurs")
        nouveaux = [dict(TROIS[0], etag="f2", size=1_300_000)] + TROIS[1:]

        # Passage 1 : l'etag ne bouge pour personne. Trois documents reçoivent
        # pourtant une écriture (amorce, empreinte), et rien ne le dit.
        self._passage_mixte("d-1", TROIS)
        self.assertEqual(
            self.config.last_sync_message, self._compte(unchecked=1, total=5),
            "amorce, montée et figés : aucune colonne")
        self.assertTrue(amorce.nc_etag and montee.nc_folder_fingerprint,
                        "deux écritures silencieuses ont bien eu lieu")
        # Passage 2 : l'etag bouge et le contenu change pour les quatre
        # dossiers servis.
        self._passage_mixte("d-2", nouveaux)
        self.assertEqual(self.config.last_sync_message,
                         self._compte(changed=4, unchecked=1, total=5))
        self.assertEqual(len(self._notes(change)), 1)
        self.assertEqual(len(self._notes(amorce)), 1)
        self.assertEqual(len(self._notes(montee)), 1)
        self.assertEqual(len(self._notes(fige)), 1)
        self.assertFalse(self._notes(perdu))

    def test_un_dossier_deplace_sans_changement_est_bien_compte(self):
        doc = self._doc("R2-CPT-Q", empreinte=self._empreinte(TROIS))
        self._passage("d-2", TROIS)
        self.assertEqual(self.config.last_sync_message,
                         self._compte(quiet=1, total=1))
        self.assertEqual(doc.nc_etag, "d-2")
        self.assertEqual(self.config.last_sync_status, "success")

    def test_deux_facons_de_ne_pas_pouvoir_comparer_sont_comptees_a_part(self):
        """FORME. « Listage coupé » compte en ERREUR, « empreinte illisible »
        compte en NON VÉRIFIÉ, alors que les deux disent la même chose :
        aucune comparaison n'a eu lieu."""
        illisible = self._doc("R2-CPT-I", empreinte="{ ceci n'est pas du JSON")
        with self.assertLogs(JOURNAL, "WARNING"):
            self._passage("d-2", TROIS)
        self.assertEqual(self.config.last_sync_message,
                         self._compte(unchecked=1, total=1))
        self.assertEqual(illisible.nc_folder_fingerprint, self._empreinte(TROIS),
                         "l'empreinte neuve est rangée pour le prochain passage")
        self.assertFalse(self._notes(illisible))

    def test_une_erreur_sur_un_document_ne_peint_pas_la_configuration_en_rouge(self):
        bon = self._doc("R2-CPT-OK", empreinte=self._empreinte(TROIS))
        gros = [{"name": "f%04d" % i, "size": i, "etag": "e%d" % i, "dir": False}
                for i in range(520)]
        perdu = self._doc("R2-CPT-KO", chemin="/Reprise/coupe")

        def faux(config, path, depth="1", props=None, limit=None):
            est_coupe = path == "/Reprise/coupe"
            moi = {"href": self.prefixe + url_quote(path) + "/", "is_dir": True,
                   "name": "x", "size": 10, "etag": "d-2",
                   "last_modified": "Mon, 2 Nov 2026 21:12:51 GMT"}
            if str(depth) == "0":
                return [moi]
            enfants = gros if est_coupe else TROIS
            return [moi] + [{
                "href": self.prefixe + url_quote(path + "/" + c["name"]),
                "is_dir": False, "name": c["name"], "etag": c["etag"],
                "size": c["size"],
                "last_modified": "Mon, 2 Nov 2026 21:12:51 GMT"} for c in enfants]

        with patch.object(self.Config, "_webdav_propfind", autospec=True,
                          side_effect=faux), self.assertLogs(JOURNAL, "WARNING"):
            self.Doc._cron_check_nc_modifications()
        self.assertEqual(self.config.last_sync_status, "partial")
        self.assertEqual(self.config.last_sync_message,
                         self._compte(quiet=1, errors=1, total=2))
        del bon, perdu

    def test_la_taille_d_un_dossier_fige_n_est_pas_corrigee(self):
        """FORME : les dossiers dont
        `nc_file_size` vaut 0 ne sont PAS corrigés tant que leur etag ne bouge
        pas — la branche de l'etag figé n'écrit que l'empreinte."""
        doc = self._doc("R2-TAILLE", taille=0)
        self._passage("d-1", TROIS)
        self.assertTrue(doc.nc_folder_fingerprint)
        self.assertEqual(doc.nc_file_size, 0,
                         "la taille reste à 0 : seule l'empreinte est écrite")


# ======================================================================
# 4. L'EMPREINTE : les formes qui la font mentir ou lever
# ======================================================================
@tagged("post_install", "-at_install")
class TestEmpreinte(Socle2):

    def test_un_json_valide_qui_n_est_pas_un_objet_compte_en_erreur(self):
        """Point ouvert 1 du § 12 : pas muet, mais compté en ERREUR et non en
        non-vérifié, et l'avertissement ne nomme ni le chemin ni la cause
        lisiblement."""
        doc = self._doc("R2-EMP-1", empreinte="42")
        with self.assertLogs(JOURNAL, "WARNING") as journal:
            self._passage("d-2", TROIS)
        self.assertEqual(self.config.last_sync_message,
                         self._compte(errors=1, total=1))
        self.assertFalse(self._notes(doc), "rien n'est dit à l'usager")
        self.assertEqual(doc.nc_etag, "d-1", "et rien n'est rangé non plus")
        self.assertTrue(any("AttributeError" in l or "has no attribute" in l
                            for l in journal.output), journal.output)

    def test_un_enfant_sans_nom_dans_l_empreinte_leve_et_bloque_le_document(self):
        """Même famille : un enfant sans clé `name` (une empreinte semée par un
        script externe) fait lever un TypeError de tri. Le document n'est PLUS
        JAMAIS comparé : son etag n'avance pas, donc chaque passage recommence."""
        doc = self._doc("R2-EMP-2", empreinte=json.dumps(
            {"v": 1, "children": [{"size": 1, "etag": "a", "dir": False}]}))
        with self.assertLogs(JOURNAL, "WARNING"):
            self._passage("d-2", TROIS)
        self.assertEqual(self.config.last_sync_message,
                         self._compte(errors=1, total=1))
        self.assertEqual(doc.nc_etag, "d-1")
        with self.assertLogs(JOURNAL, "WARNING"):
            self._passage("d-3", TROIS)
        self.assertEqual(doc.nc_etag, "d-1", "bloqué pour de bon")

    def test_un_enfant_sans_etag_fait_avaler_un_vrai_changement(self):
        """Un enfant dont le serveur ne rend pas d'etag entre dans
        l'empreinte avec un etag VIDE. Il n'est alors comparé que par sa
        taille : un fichier refait à la même taille ne dit RIEN, et le passage
        compte le dossier parmi les « déplacés sans que leur contenu change »."""
        sans_etag = [{"name": "deck-fr.pdf", "size": 1_204_000, "etag": None,
                      "dir": False}]
        doc = self._doc("R2-EMP-3")
        self._passage("d-1", sans_etag)           # amorce : etag vide rangé
        lu = json.loads(doc.nc_folder_fingerprint)
        self.assertEqual(lu["children"][0]["etag"], "",
                         "l'etag manquant est rangé comme vide")
        # Le fichier est refait, même taille, et le serveur ne rend toujours
        # pas d'etag : l'etag du DOSSIER bouge, lui.
        self._passage("d-2", sans_etag)
        self.assertFalse(self._notes(doc), "le changement est avalé en silence")
        self.assertFalse(self._activites(doc))
        self.assertEqual(self.config.last_sync_message,
                         self._compte(quiet=1, total=1),
                         "et il est compté comme un dossier seulement déplacé")

    def test_l_empreinte_est_stable_d_un_passage_a_l_autre(self):
        doc = self._doc("R2-EMP-4", etag=False)
        self._passage("d-1", TROIS)
        ref = doc.nc_folder_fingerprint
        for ordre in ([TROIS[2], TROIS[0], TROIS[1]], list(reversed(TROIS))):
            self._passage("d-1", ordre)
            self.assertEqual(doc.nc_folder_fingerprint, ref,
                             "l'ordre du serveur ne change pas l'empreinte")
        avant = doc.write_date
        self._passage("d-1", TROIS)
        self.assertEqual(doc.write_date, avant, "et plus aucune écriture")

    def test_deux_noms_unicode_equivalents_restent_deux_enfants(self):
        """NFC et NFD du même nom sont deux clés distinctes : l'empreinte ne
        les confond pas, et aucun des deux ne disparaît du compte."""
        nfc = "resumé.pdf"          # e + combinant
        pre = "résume.pdf"           # é précomposé
        enfants = [
            {"name": nfc, "size": 10, "etag": "a", "dir": False},
            {"name": pre, "size": 20, "etag": "b", "dir": False},
        ]
        doc = self._doc("R2-EMP-5", etag=False)
        self._passage("d-1", enfants)
        lu = json.loads(doc.nc_folder_fingerprint)
        self.assertEqual(len(lu["children"]), 2)
        self.assertEqual({c["name"] for c in lu["children"]}, {nfc, pre})
        # Et le retrait de l'un des deux est nommé, sans toucher l'autre.
        self._passage("d-2", enfants[:1])
        texte = self._texte(self._notes(doc).body)
        self.assertIn("removed", texte)
        self.assertEqual(texte.count("removed"), 1)

    def test_un_enfant_sans_taille_ne_cree_pas_de_fausse_alerte(self):
        enfants = [{"name": "a.pdf", "size": 0, "etag": "a", "dir": False}]
        doc = self._doc("R2-EMP-6", etag=False)
        self._passage("d-1", enfants)
        self._passage("d-2", enfants)
        self.assertFalse(self._notes(doc))
        self.assertEqual(self.config.last_sync_message,
                         self._compte(quiet=1, total=1))

    def test_un_sous_dossier_dont_le_contenu_change_est_vu_par_son_etag(self):
        """La profondeur : un changement SOUS un enfant-dossier remonte à
        l'etag de cet enfant, donc l'empreinte le voit."""
        doc = self._doc("R2-EMP-7", empreinte=self._empreinte(TROIS))
        change = TROIS[:2] + [dict(TROIS[2], etag="s2", size=5_000_000)]
        self._passage("d-2", change)
        self.assertIn("sources: changed", self._texte(self._notes(doc).body))

    def test_un_dossier_de_500_enfants_est_compare_celui_de_501_non(self):
        plein = [{"name": "f%04d" % i, "size": i, "etag": "e%d" % i, "dir": False}
                 for i in range(500)]
        doc = self._doc("R2-EMP-8", etag=False)
        self._passage("d-1", plein)
        self.assertTrue(doc.nc_folder_fingerprint, "500 enfants : comparable")
        self.assertEqual(len(json.loads(doc.nc_folder_fingerprint)["children"]), 500)
        with self.assertLogs(JOURNAL, "WARNING"):
            self._passage("d-2", plein + [
                {"name": "f0500", "size": 1, "etag": "x", "dir": False}])
        self.assertEqual(doc.nc_etag, "d-1", "501 : rien n'est conclu")


# ======================================================================
# 5. LES TROIS ÉCRIVAINS DE nc_etag, ENCHAÎNÉS
# ======================================================================
@tagged("post_install", "-at_install")
class TestTroisEcrivains(Socle2):

    def _refresh(self, doc, etag, enfants, **kw):
        patcheur, appels = self._patch(etag, enfants, chemin=doc.nc_file_path,
                                       **kw)
        with patcheur:
            doc.action_refresh_from_nextcloud()
        return appels

    def test_rafraichir_puis_un_vrai_changement_est_bien_annonce(self):
        """L'enchaînement humain, refait à neuf."""
        doc = self._doc("R2-ECR-1", etag=False)
        self._refresh(doc, "d-1", TROIS)
        self.assertEqual(doc.nc_etag, "d-1")
        self.assertEqual(doc.nc_folder_fingerprint, self._empreinte(TROIS),
                         "« Rafraîchir » range l'empreinte lui-même")
        change = [dict(TROIS[0], etag="f2", size=1_300_000)] + TROIS[1:]
        self._passage("d-2", change)
        self.assertIn("deck-fr.pdf: changed", self._texte(self._notes(doc).body))

    def test_rafraichir_sans_etag_rendu_avance_l_empreinte_SEULE(self):
        """Forme. L'invariant promet les deux dans le même geste.
        Quand le serveur ne rend pas d'etag pour le dossier, « Rafraîchir »
        écrit l'empreinte NEUVE sur l'etag ANCIEN : la moitié inverse du demi-
        état. Conséquence mesurée ici : le changement déjà survenu est adopté
        en silence au passage suivant."""
        doc = self._doc("R2-ECR-2", empreinte=self._empreinte(TROIS))
        change = [dict(TROIS[0], etag="f2", size=1_300_000)] + TROIS[1:]
        self._refresh(doc, "d-2", change, sans_etag_dossier=True)
        self.assertEqual(doc.nc_etag, "d-1", "l'etag n'a pas avancé")
        self.assertEqual(doc.nc_folder_fingerprint, self._empreinte(change),
                         "l'empreinte, elle, a avancé seule")
        self._passage("d-2", change)
        self.assertFalse(self._notes(doc),
                         "le changement d'avant est avalé sans un mot")
        self.assertEqual(self.config.last_sync_message,
                         self._compte(quiet=1, total=1))

    def test_rafraichir_sur_un_dossier_illisible_ne_bouge_ni_l_un_ni_l_autre(self):
        doc = self._doc("R2-ECR-3", empreinte=self._empreinte(TROIS))
        gros = [{"name": "f%04d" % i, "size": i, "etag": "e%d" % i, "dir": False}
                for i in range(520)]
        with self.assertLogs(JOURNAL, "WARNING"):
            self._refresh(doc, "d-2", gros)
        self.assertEqual(doc.nc_etag, "d-1")
        self.assertEqual(doc.nc_folder_fingerprint, self._empreinte(TROIS))

    def test_changer_de_configuration_laisse_l_empreinte_de_l_autre_serveur(self):
        """Durcissement. `write` n'efface l'empreinte que si
        `nc_file_path` change. Repointer le document vers une AUTRE
        configuration Nextcloud, au même chemin, garde l'empreinte lue sur le
        premier serveur : le passage suivant nomme tout le contenu de l'un
        comme retiré et tout celui de l'autre comme ajouté."""
        doc = self._doc("R2-ECR-4", empreinte=self._empreinte(TROIS))
        autre = self.env["nextcloud.document.config"].create({
            "name": "Autre serveur",
            "nextcloud_base_url": "https://nc3.example.test",
            "webdav_path": "/remote.php/dav/files/",
            "nextcloud_user": "service",
        })
        doc.write({"nc_config_id": autre.id})
        self.assertTrue(doc.nc_folder_fingerprint,
                        "l'empreinte de l'ancien serveur survit")
        ailleurs = [{"name": "tout-autre.pdf", "size": 9, "etag": "z",
                     "dir": False}]
        self._passage("d-2", ailleurs)
        texte = self._texte(self._notes(doc).body)
        self.assertIn("tout-autre.pdf: added", texte)
        self.assertIn("deck-fr.pdf: removed", texte)

    def test_changer_de_chemin_efface_bien_l_empreinte(self):
        doc = self._doc("R2-ECR-5", empreinte=self._empreinte(TROIS))
        doc.write({"nc_file_path": "/Reprise/Autre dossier"})
        self.assertFalse(doc.nc_folder_fingerprint)

    def test_l_assistant_de_televersement_efface_l_empreinte(self):
        doc = self._doc("R2-ECR-6", empreinte=self._empreinte(TROIS))
        wiz = self.env["document.nc.upload.wizard"].create({
            "document_id": doc.id, "nc_config_id": self.config.id,
            "nc_file_path": "/Reprise/depose.pdf",
            "file_name": "depose.pdf", "file_data": b"Zm9v",
            "create_version_record": False,
        })
        patcheur, _ = self._patch("f-1", [], chemin="/Reprise/depose.pdf",
                                   est_dossier=False)
        with patcheur, \
                patch.object(self.Config, "_webdav_put", lambda *a, **k: True), \
                patch.object(self.Config, "_webdav_mkcol", lambda *a, **k: True):
            wiz.action_upload()
        self.assertFalse(doc.nc_folder_fingerprint)
        self.assertEqual(doc.nc_etag, "f-1")

    def test_un_televersement_dont_le_propfind_echoue_laisse_un_etag_de_dossier(self):
        """FORME (antérieure à 18.0.1.7.1) : si le PROPFIND d'après le PUT échoue,
        le document garde l'etag du DOSSIER d'avant sur un chemin de fichier.
        Le passage suivant annonce une fausse modification de fichier — bruit,
        jamais silence."""
        doc = self._doc("R2-ECR-7", empreinte=self._empreinte(TROIS))
        wiz = self.env["document.nc.upload.wizard"].create({
            "document_id": doc.id, "nc_config_id": self.config.id,
            "nc_file_path": "/Reprise/depose2.pdf",
            "file_name": "depose2.pdf", "file_data": b"Zm9v",
            "create_version_record": False,
        })

        def propfind_casse(*a, **k):
            raise RuntimeError("Nextcloud injoignable")

        with patch.object(self.Config, "_webdav_propfind", propfind_casse), \
                patch.object(self.Config, "_webdav_put", lambda *a, **k: True), \
                patch.object(self.Config, "_webdav_mkcol", lambda *a, **k: True):
            wiz.action_upload()
        self.assertEqual(doc.nc_etag, "d-1", "l'etag du dossier d'avant")
        self.assertFalse(doc.nc_folder_fingerprint)
        self._passage("f-9", [], chemin="/Reprise/depose2.pdf",
                      est_dossier=False)
        tout = "".join(str(m.body) for m in self._notes(doc))
        self.assertIn("ETag: d-1 -> f-9", self._texte(tout))


# ======================================================================
# 6. CE QUI DOIT TENIR (non-régression, vérifiée de première main)
# ======================================================================
@tagged("post_install", "-at_install")
class TestNonRegression(Socle2):

    def test_un_nom_d_enfant_hostile_ressort_echappe(self):
        hostile = [
            {"name": "<img src=x onerror=alert(1)>.pdf", "size": 1,
             "etag": "a", "dir": False},
            {"name": "a&b 'c' \"d\".pdf", "size": 2, "etag": "b", "dir": False},
            {"name": "javascript:alert(1).pdf", "size": 3, "etag": "c",
             "dir": False},
        ]
        doc = self._doc("R2-NR-1", etag=False)
        self._passage("d-1", hostile)
        self._passage("d-2", [dict(c, etag=c["etag"] + "2") for c in hostile])
        note = self._notes(doc)
        self.assertTrue(note)
        brut = str(note.body)
        self.assertNotIn("<img src=x", brut)
        self.assertIn("&lt;img src=x onerror=alert(1)&gt;", brut)
        self.assertIn("alert(1)", self._texte(brut))
        act = self._activites(doc)
        self.assertNotIn("<img src=x", str(act.note))
        # Et le FIL comme la to-do portent la même chose.
        self.assertIn("javascript:alert(1).pdf", self._texte(brut))

    def test_les_noms_a_pourcent_accents_et_espaces_font_le_tour(self):
        exotiques = [
            {"name": "100 % reussi.pdf", "size": 1, "etag": "a", "dir": False},
            {"name": "a%2Fb.pdf", "size": 2, "etag": "b", "dir": False},
            {"name": "resume-ete.pdf", "size": 3, "etag": "c", "dir": False},
            {"name": "ete 2026 — resume.pdf", "size": 4, "etag": "d",
             "dir": False},
        ]
        doc = self._doc("R2-NR-2", etag=False)
        self._passage("d-1", exotiques)
        lu = json.loads(doc.nc_folder_fingerprint)
        self.assertEqual({c["name"] for c in lu["children"]},
                         {c["name"] for c in exotiques})

    def test_un_sous_dossier_homonyme_n_est_pas_pris_pour_son_parent(self):
        nom = DOSSIER.rsplit("/", 1)[-1]
        enfants = [{"name": nom, "size": 5, "etag": "h1", "dir": True}]
        doc = self._doc("R2-NR-3", etag=False)
        self._passage("d-1", enfants)
        lu = json.loads(doc.nc_folder_fingerprint)
        self.assertEqual(len(lu["children"]), 1)
        self.assertEqual(lu["children"][0]["name"], nom)

    def test_aucune_version_n_est_ouverte_par_le_travail(self):
        doc = self._doc("R2-NR-4", empreinte=self._empreinte(TROIS))
        avant = self.env["project.document.version"].search_count([])
        self._passage("d-2", [dict(TROIS[0], etag="f2")] + TROIS[1:])
        self.assertTrue(self._notes(doc))
        self.assertEqual(self.env["project.document.version"].search_count([]),
                         avant, "plus aucune version brouillon")

    def test_l_alerte_ne_se_repete_pas_et_le_passage_d_apres_est_gratuit(self):
        doc = self._doc("R2-NR-5", empreinte=self._empreinte(TROIS))
        change = [dict(TROIS[0], etag="f2")] + TROIS[1:]
        self._passage("d-2", change)
        appels = self._passage("d-2", change)
        self.assertEqual(len(self._notes(doc)), 1)
        self.assertEqual(len(self._activites(doc)), 1)
        self.assertEqual(appels["1"], 0, "aucun listage sur un etag figé")

    def test_un_document_sans_responsable_garde_la_note(self):
        doc = self._doc("R2-NR-6", empreinte=self._empreinte(TROIS),
                        owner=False)
        doc.author_id = False
        with self.assertLogs(JOURNAL, "INFO"):
            self._passage("d-2", [dict(TROIS[0], etag="f2")] + TROIS[1:])
        self.assertFalse(self._activites(doc))
        self.assertTrue(self._notes(doc), "la note reste la seule trace")

    def test_le_sujet_de_la_to_do_dit_fichier_meme_pour_un_dossier(self):
        """FORME : le corps dit bien « The content of the folder … », mais le
        SUJET de la to-do reste « File changed on Nextcloud »."""
        doc = self._doc("R2-NR-7", empreinte=self._empreinte(TROIS))
        self._passage("d-2", [dict(TROIS[0], etag="f2")] + TROIS[1:])
        act = self._activites(doc)
        self.assertIn("File changed on Nextcloud", act.summary)
        self.assertIn("content of the folder", self._texte(self._notes(doc).body))
