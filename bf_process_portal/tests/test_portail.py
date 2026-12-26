# -*- coding: utf-8 -*-
"""Ce que le portail doit tenir, et surtout ce qu'il doit refuser.

Les tests d'accès sont écrits par la NÉGATIVE d'abord : un portail se juge
sur ce qu'il ne laisse pas passer. Chaque refus est éprouvé avec un jeton
valide en main, parce qu'un refus qui ne tient que faute de jeton ne prouve
rien sur le cloisonnement entre deux clients.
"""
import base64

from odoo.tests import HttpCase, tagged


PALETTE = {
    "title": "Vue d’ensemble",
    "level": "Niveau 1",
    "code": "d1",
    "bpmn_id": "d1",
    "pool": "Client inc. — essai",
    "col_w": 176.0, "row_h": 100.0, "lane_pad": 52.0,
    "lanes": [{"id": "op", "name": "Opérateur"}],
    "ext": [{"id": "cli", "name": "Clients", "pos": "top"}],
    "nodes": [
        {"id": "s", "kind": "start", "name": "Demande reçue", "col": 0, "row": 0},
        {"id": "a", "kind": "sub", "name": "Traiter la demande", "col": 1, "row": 0},
        {"id": "t", "kind": "task", "name": "Classer le dossier", "col": 2, "row": 0},
        {"id": "e", "kind": "end", "name": "Demande classée", "col": 3, "row": 0},
        {"id": "n", "kind": "note", "tone": "risk", "w": 180,
         "name": "Aucun délai n’a été relevé.", "col": 2, "row": -1.2},
    ],
    "flows": [
        {"src": "s", "tgt": "a"}, {"src": "a", "tgt": "t"},
        {"src": "t", "tgt": "e"},
        {"src": "t", "tgt": "n", "r": "assoc", "a": "T", "b": "B"},
    ],
    "msgs": [{"node": "s", "pool": "cli", "dir": "in", "label": "Demande"}],
}

ENFANT = {
    "title": "Traiter la demande",
    "level": "Niveau 2",
    "code": "d2",
    "bpmn_id": "d2",
    "pool": "Client inc. — essai",
    "col_w": 176.0, "row_h": 100.0, "lane_pad": 52.0,
    "lanes": [{"id": "op", "name": "Opérateur"}],
    "ext": [],
    "nodes": [
        {"id": "s", "kind": "start", "name": "Demande à traiter", "col": 0, "row": 0},
        {"id": "t1", "kind": "task", "name": "Analyser la demande", "col": 1, "row": 0},
        {"id": "e", "kind": "end", "name": "Demande traitée", "col": 2, "row": 0},
    ],
    "flows": [{"src": "s", "tgt": "t1"}, {"src": "t1", "tgt": "e"}],
    "msgs": [],
}


@tagged("post_install", "-at_install")
class TestPortailCartographie(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.user.groups_id |= cls.env.ref(
            "bf_process.group_bf_process_manager")
        Process = cls.env["bf.process"]

        cls.client_a = cls.env["res.partner"].create({"name": "Client A inc."})
        cls.client_b = cls.env["res.partner"].create({"name": "Client B inc."})

        cls.carte = Process.browse(Process.charger_dicts(
            {"name": "Traiter une demande", "code": "ESSAI", "version": "1.0",
             "pool_name": PALETTE["pool"], "partner_id": cls.client_a.id,
             "source": "Carte d’essai.\nDeuxième ligne."},
            [PALETTE, ENFANT]))
        cls.autre = Process.browse(Process.charger_dicts(
            {"name": "Carte d’un autre client", "code": "AUTRE",
             "version": "1.0", "pool_name": "Autre", "partner_id": cls.client_b.id},
            [dict(PALETTE, code="d1", bpmn_id="d1"), dict(ENFANT, code="d2", bpmn_id="d2")]))
        cls.carte.portail_publie = True
        cls.autre.portail_publie = True

        cls.n1 = cls.carte.diagram_ids[0]
        cls.n2 = cls.carte.diagram_ids[1]
        cls.tache = cls.n1.node_ids.filtered(lambda n: n.code == "t")
        cls.ressource = cls.env["bf.process.node.resource"].create({
            "node_id": cls.tache.id, "kind": "procedure",
            "name": "Procédure de classement",
            "url": "https://exemple.test/procedure.pdf"})
        cls.jeton = cls.carte._portal_ensure_token()
        cls.jeton_autre = cls.autre._portal_ensure_token()

    # ------------------------------------------------------------------ refus
    def test_sans_jeton_le_public_est_renvoye(self):
        """Une carte publiée n'est pas pour autant publique."""
        r = self.url_open("/my/cartographies/%s" % self.carte.id,
                          allow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertIn("/my", r.headers.get("Location", ""))

    def test_carte_non_publiee_refusee_meme_avec_jeton(self):
        """Le jeton ouvre ; la publication décide s'il y a quelque chose à ouvrir.

        Un jeton existe dès qu'on a voulu un lien, parfois pour une relecture
        interne. Il ne doit pas suffire à sortir une carte que personne n'a
        décidé de publier.
        """
        self.carte.portail_publie = False
        r = self.url_open(
            "/my/cartographies/%s/niveau/%s?access_token=%s" % (
                self.carte.id, self.n1.id, self.jeton),
            allow_redirects=False)
        self.carte.portail_publie = True
        self.assertEqual(r.status_code, 303)
        self.assertTrue(r.headers.get("Location", "").endswith("/my"))

    def test_niveau_d_une_autre_carte_ne_passe_pas(self):
        """Le jeton d'une carte n'est pas un passe-partout vers une autre."""
        r = self.url_open(
            "/my/cartographies/%s/niveau/%s?access_token=%s" % (
                self.carte.id, self.autre.diagram_ids[0].id, self.jeton),
            allow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertIn("/my/cartographies/%s" % self.carte.id,
                      r.headers.get("Location", ""))

    def test_etape_d_une_autre_carte_ne_passe_pas(self):
        etrangere = self.autre.diagram_ids[0].node_ids[0]
        r = self.url_open(
            "/my/cartographies/%s/etape/%s?access_token=%s" % (
                self.carte.id, etrangere.id, self.jeton),
            allow_redirects=False)
        self.assertEqual(r.status_code, 303)

    def test_ressource_d_une_autre_etape_rend_404(self):
        """Deviner un identifiant de ressource ne doit pas contourner l'étape."""
        autre_noeud = self.n2.node_ids[0]
        r = self.url_open(
            "/my/cartographies/%s/etape/%s/ressource/%s?access_token=%s" % (
                self.carte.id, autre_noeud.id, self.ressource.id, self.jeton),
            allow_redirects=False)
        self.assertEqual(r.status_code, 404)

    def test_format_de_fichier_inconnu_rend_404(self):
        r = self.url_open(
            "/my/cartographies/%s/fichier/docx?access_token=%s" % (
                self.carte.id, self.jeton), allow_redirects=False)
        self.assertEqual(r.status_code, 404)

    # ---------------------------------------------------------------- lecture
    def test_le_jeton_ouvre_le_trace(self):
        r = self.url_open("/my/cartographies/%s/niveau/%s?access_token=%s" % (
            self.carte.id, self.n1.id, self.jeton))
        self.assertEqual(r.status_code, 200)
        self.assertIn("<svg", r.text)
        # les libellés sont posés par le serveur : s'ils sont là, le tracé
        # a bien été calculé et non pas laissé à un script
        self.assertIn("Classer le dossier", r.text)
        self.assertIn("Opérateur", r.text)

    def test_le_sous_processus_ouvre_son_niveau(self):
        r = self.url_open("/my/cartographies/%s/niveau/%s?access_token=%s" % (
            self.carte.id, self.n1.id, self.jeton))
        self.assertIn("/my/cartographies/%s/niveau/%s" % (self.carte.id, self.n2.id),
                      r.text)

    def test_l_etape_porteuse_ouvre_sa_fiche(self):
        r = self.url_open("/my/cartographies/%s/niveau/%s?access_token=%s" % (
            self.carte.id, self.n1.id, self.jeton))
        self.assertIn("/my/cartographies/%s/etape/%s" % (self.carte.id, self.tache.id),
                      r.text)

    def test_la_fiche_d_etape_liste_ses_documents(self):
        r = self.url_open("/my/cartographies/%s/etape/%s?access_token=%s" % (
            self.carte.id, self.tache.id, self.jeton))
        self.assertEqual(r.status_code, 200)
        self.assertIn("Procédure de classement", r.text)

    def test_la_ressource_externe_redirige_en_absolu(self):
        """⚠️ `request.redirect` est LOCAL par défaut.

        Sans `local=False`, une adresse externe est réécrite en chemin
        relatif et servie par Odoo lui-même, en 404.
        """
        r = self.url_open(
            "/my/cartographies/%s/etape/%s/ressource/%s?access_token=%s" % (
                self.carte.id, self.tache.id, self.ressource.id, self.jeton),
            allow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertEqual(r.headers.get("Location"),
                         "https://exemple.test/procedure.pdf")

    # ------------------------------------------------- fichier d'une ressource
    def _url_ressource(self, ressource):
        return "/my/cartographies/%s/etape/%s/ressource/%s?access_token=%s" % (
            self.carte.id, self.tache.id, ressource.id, self.jeton)

    def test_la_piece_de_la_ressource_sort(self):
        ressource = self.env["bf.process.node.resource"].create({
            "node_id": self.tache.id, "kind": "procedure",
            "name": "Fiche de poste", "url": "https://exemple.test/x"})
        piece = self.env["ir.attachment"].create({
            "name": "fiche.pdf", "datas": base64.b64encode(b"FICHE-DU-POSTE"),
            "res_model": ressource._name, "res_id": ressource.id})
        ressource.write({"url": False, "attachment_id": piece.id})
        r = self.url_open(self._url_ressource(ressource))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.content, b"FICHE-DU-POSTE")
        self.assertIn("fiche.pdf", r.headers.get("Content-Disposition", ""))

    def test_la_piece_d_un_autre_dossier_ne_sort_pas(self):
        """🔴 Donnée héritée : la ressource pointe la pièce d'un autre client.

        `bf_process` 18.0.5.0.5 refuse de la poser, mais sa migration a laissé
        en base celles qui existaient déjà. La route du code QR les refusait ;
        le portail les servait, au porteur du lien de la carte.
        """
        piece = self.env["ir.attachment"].create({
            "name": "paie.pdf", "datas": base64.b64encode(b"SECRET-PAIE"),
            "res_model": "res.partner", "res_id": self.client_b.id})
        ressource = self.env["bf.process.node.resource"].create({
            "node_id": self.tache.id, "kind": "procedure", "name": "Héritée",
            "url": "https://exemple.test/x"})
        # Écrit en SQL : la garde du modèle refuse cette pièce aujourd'hui, et
        # c'est précisément l'état d'avant la garde qu'on reproduit.
        self.env.cr.execute(
            "UPDATE bf_process_node_resource SET url = NULL, attachment_id = %s"
            " WHERE id = %s", (piece.id, ressource.id))
        ressource.invalidate_recordset()
        r = self.url_open(self._url_ressource(ressource))
        self.assertEqual(r.status_code, 404)
        self.assertNotIn(b"SECRET-PAIE", r.content)

    def test_une_ressource_sans_rien_a_servir_rend_404(self):
        """Ni pièce ni corps : 404, plus un renvoi vers la fiche d'étape."""
        ressource = self.env["bf.process.node.resource"].create({
            "node_id": self.tache.id, "kind": "procedure", "name": "Vide",
            "url": "https://exemple.test/x"})
        self.env.cr.execute(
            "UPDATE bf_process_node_resource SET url = NULL WHERE id = %s",
            (ressource.id,))
        ressource.invalidate_recordset()
        r = self.url_open(self._url_ressource(ressource), allow_redirects=False)
        self.assertEqual(r.status_code, 404)

    def test_les_trois_fichiers_sortent(self):
        for genre, mimetype in (("pdf", "application/pdf"),
                                ("bpmn", "application/xml"),
                                ("drawio", "application/xml")):
            r = self.url_open("/my/cartographies/%s/fichier/%s?access_token=%s" % (
                self.carte.id, genre, self.jeton))
            self.assertEqual(r.status_code, 200, genre)
            self.assertIn(mimetype, r.headers.get("Content-Type", ""), genre)
            self.assertTrue(r.content, genre)

    # -------------------------------------------------------------- périmètre
    def test_la_liste_ne_montre_que_ses_cartes(self):
        """Un portail qui montre la carte du voisin n'est pas un portail."""
        util = self.env["res.users"].create({
            "name": "Contact A", "login": "contact.a@exemple.test",
            "partner_id": self.client_a.id,
            "groups_id": [(6, 0, [self.env.ref("base.group_portal").id])]})
        self.authenticate("contact.a@exemple.test", "contact.a@exemple.test")
        util.password = "contact.a@exemple.test"
        self.authenticate("contact.a@exemple.test", "contact.a@exemple.test")
        r = self.url_open("/my/cartographies")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Traiter une demande", r.text)
        self.assertNotIn("Carte d’un autre client", r.text)

    # ------------------------------------------------------------ ce qui sort
    def test_le_pourquoi_ne_sort_pas_les_notes_internes(self):
        """La matrice sort champ par champ, jamais en bloc."""
        matrice = self.env["project.knowledge.matrix"].create({
            "name": "Matrice d’essai"})
        section = self.env["project.knowledge.section"].create({
            "name": "Décisions", "code": "DEC-ESSAI"})
        item = self.env["project.knowledge.item"].create({
            "matrix_id": matrice.id, "section_id": section.id,
            "decision_id": "ESS1", "name": "Choix du classement",
            "decision_text": "Classer par fournisseur.",
            "rationale": "C’est ainsi qu’on cherche.",
            "notes": "NOTE INTERNE À NE PAS SORTIR"})
        self.tache.knowledge_item_ids = [(6, 0, [item.id])]
        sortie = self.tache._portail_pourquoi()
        self.assertEqual(len(sortie), 1)
        self.assertIn("Classer par fournisseur.", sortie[0]["decision"])
        self.assertNotIn("notes", sortie[0])
        r = self.url_open("/my/cartographies/%s/etape/%s?access_token=%s" % (
            self.carte.id, self.tache.id, self.jeton))
        self.assertIn("Classer par fournisseur.", r.text)
        self.assertNotIn("NOTE INTERNE", r.text)

    def test_l_adresse_de_portail_est_celle_du_module(self):
        self.assertEqual(self.carte.access_url,
                         "/my/cartographies/%s" % self.carte.id)
        lien = self.carte.action_portail_lien()
        self.assertIn("/my/cartographies/%s?access_token=" % self.carte.id, lien)
