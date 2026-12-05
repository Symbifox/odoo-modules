"""« Je n'ai rien à fournir ici » : le client écarte une pièce facultative.

Ce qui compte : le bouton ne paraît que sur une pièce FACULTATIVE qui n'a ni
fichier ni déclaration ; le clic consigne une ligne et une note au dossier, une
seule fois ; la pièce s'affiche « Rien à fournir » et le dépôt reste ouvert ; un
fichier envoyé ensuite la remet à « Reçue » ; une pièce requise ne s'écarte
jamais ; la route tient les mêmes gardes que le dépôt (jeton, publication, code
d'accès, étape faite ou en cours de CE mandat) ; le responsable n'est avisé que
si la société l'a coché.
"""
import re
from unittest.mock import patch

from odoo.exceptions import AccessError
from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged
from odoo.tools import SQL, mute_logger

from .test_avis import _AvecResponsable
from .test_otp import CODE, JETON_CSRF, JETON_CSRF_SCRIPT
from .test_portail import _Mandat

BOUTON = "I have nothing to provide here"
ECARTEE = "Nothing to provide"
A_ENVOYER = "To send"
RECUE = "Received"


def _boite(page, document):
    """Le bloc HTML d'UNE pièce : de son ancre à la suivante (ou à la fin des
    pièces). Sans lui, un essai sur « la page contient » lirait la pastille ou
    le bouton d'une AUTRE pièce."""
    trouve = re.search(
        r'id="doc-%s"(.*?)(?=id="doc-\d+"|name="step_extra"|o_progression_portal_links|</li>)'
        % document.id, page, re.S)
    return trouve.group(1) if trouve else ""


class _PageAvecPieces(_Mandat):

    def _monter(self):
        self.projet, self.colonnes = self._mandat(self.env)
        Document = self.env["bf.progression.document"]
        # Étape EN COURS (colonne 2) : une requise, deux facultatives.
        self.requise = Document.create({
            "name": "Certificat de localisation", "stage_id": self.colonnes[1].id})
        self.facultative = Document.create({
            "name": "Données de marché", "stage_id": self.colonnes[1].id,
            "required": False})
        self.autre_facultative = Document.create({
            "name": "Analyse de la concurrence", "stage_id": self.colonnes[1].id,
            "required": False})
        # Étape À VENIR (colonne 4) et colonne INTERNE (3) : jamais offertes.
        self.a_venir = Document.create({
            "name": "Procuration signée", "stage_id": self.colonnes[3].id,
            "required": False})
        self.interne = Document.create({
            "name": "Pièce d'une colonne interne", "stage_id": self.colonnes[2].id,
            "required": False})
        self.lien = Document.create({
            "name": "Réserver la rencontre", "stage_id": self.colonnes[1].id,
            "kind": "link", "url": "https://exemple.invalid/rdv", "required": False})
        # L'anglais de la page ne se suppose pas : il se demande.
        self.env["res.lang"]._activate_lang("en_US")
        self.projet.partner_id.lang = "en_US"
        self.projet.action_progression_portal_publish()
        self.jeton = self.projet.progression_portal_token
        self.page = "/progression/%s/%s" % (self.projet.id, self.jeton)
        self.Declaration = self.env["bf.progression.waiver"].sudo()

    def _declarations(self, projet=None):
        self.env.invalidate_all()
        return self.Declaration.search([("project_id", "=", (projet or self.projet).id)])


@tagged("post_install", "-at_install")
class TestRienAFournir(HttpCase, _PageAvecPieces):

    def setUp(self):
        super().setUp()
        self._monter()
        texte = self.url_open(self.page).text
        self.csrf = (JETON_CSRF.search(texte) or JETON_CSRF_SCRIPT.search(texte)).group(1)

    def _ecarter(self, document, jeton=None, projet=None, csrf=None):
        projet = projet or self.projet
        return self.url_open(
            "/progression/%s/%s/nothing/%s" % (projet.id, jeton or self.jeton, document.id),
            data={"csrf_token": csrf or self.csrf}, allow_redirects=False)

    def _deposer(self, document, nom="piece.pdf", contenu=b"%PDF-1.4 essai"):
        return self.url_open(
            "%s/deposit/%s" % (self.page, document.id),
            data={"csrf_token": self.csrf},
            files={"file": (nom, contenu)}, allow_redirects=False)

    def _notes(self, cible, fragment):
        self.env.invalidate_all()
        return cible.sudo().message_ids.filtered(lambda m: fragment in (m.body or ""))

    # ------------------------------------------------------------------
    # Ce que la page offre
    # ------------------------------------------------------------------

    def test_le_bouton_ne_parait_que_sur_une_piece_facultative(self):
        page = self.url_open(self.page).text
        for document in (self.facultative, self.autre_facultative):
            with self.subTest(document.name):
                boite = _boite(page, document)
                self.assertIn(BOUTON, boite)
                self.assertIn("/nothing/%s" % document.id, boite)
                self.assertIn(A_ENVOYER, boite)
        boite = _boite(page, self.requise)
        self.assertTrue(boite, "la pièce requise est bien sur la page")
        self.assertNotIn(BOUTON, boite)
        self.assertNotIn("/nothing/", boite)
        # Ni un lien, ni une pièce d'une étape à venir ou d'une colonne interne.
        for document in (self.lien, self.a_venir, self.interne):
            with self.subTest(document.name):
                self.assertNotIn("/nothing/%s" % document.id, page)

    def test_le_clic_consigne_et_la_page_le_dit(self):
        reponse = self._ecarter(self.facultative)
        self.assertEqual(reponse.status_code, 303)
        self.assertIn("message=noted", reponse.headers["Location"])
        self.assertTrue(reponse.headers["Location"].endswith("#doc-%s" % self.facultative.id))

        declaration = self._declarations()
        self.assertEqual(len(declaration), 1)
        self.assertEqual(declaration.document_id, self.facultative)
        self.assertEqual(declaration.document_name, "Données de marché")
        self.assertTrue(declaration.declared_at)
        self.assertTrue(declaration.ip_address)
        # La note va à la tâche OUVERTE de la colonne, comme un dépôt.
        self.assertEqual(declaration.task_id.name, "Revue interne du dossier fiscal 2026")
        note = self._notes(declaration.task_id, "Données de marché")
        self.assertEqual(len(note), 1)
        self.assertIn("nothing to provide", note.body)
        self.assertTrue(note.subtype_id.internal, "une note interne, pas un courriel")
        self.assertEqual(note.author_id, self.projet.partner_id)

        page = self.url_open(reponse.headers["Location"]).text
        self.assertIn("Noted: nothing to provide for this document", page)
        boite = _boite(page, self.facultative)
        self.assertIn(ECARTEE, boite)
        self.assertNotIn(A_ENVOYER, boite)
        self.assertNotIn(BOUTON, boite)
        # Grise par une classe du module, pas par la couleur de marque du thème.
        self.assertIn("o_progression_portal_waived", boite)
        self.assertNotIn("text-bg-secondary", boite)
        # Le dépôt reste ouvert : le champ de fichier de CETTE pièce est là.
        self.assertIn("/deposit/%s" % self.facultative.id, boite)
        # L'autre pièce facultative n'a pas bougé.
        boite = _boite(page, self.autre_facultative)
        self.assertIn(A_ENVOYER, boite)
        self.assertIn(BOUTON, boite)

    def test_un_second_clic_ne_consigne_rien_de_plus(self):
        self._ecarter(self.facultative)
        reponse = self._ecarter(self.facultative)
        self.assertEqual(reponse.status_code, 303)
        self.assertIn("message=noted", reponse.headers["Location"])
        declaration = self._declarations()
        self.assertEqual(len(declaration), 1)
        self.assertEqual(len(self._notes(declaration.task_id, "Données de marché")), 1)

    def test_le_client_n_est_pas_abonne_par_son_clic(self):
        self._ecarter(self.facultative)
        tache = self._declarations().task_id
        self.assertNotIn(self.projet.partner_id, tache.sudo().message_partner_ids)
        self.assertNotIn(self.projet.partner_id, self.projet.sudo().message_partner_ids)

    def test_sans_tache_ouverte_la_note_va_au_projet(self):
        self.env["project.task"].search([
            ("project_id", "=", self.projet.id),
            ("stage_id", "=", self.colonnes[1].id)]).write({"state": "1_done"})
        # L'étape des pièces est faite : ses pièces restent offertes.
        self.assertEqual(self._ecarter(self.facultative).status_code, 303)
        declaration = self._declarations()
        self.assertEqual(len(declaration), 1)
        self.assertFalse(declaration.task_id)
        self.assertEqual(len(self._notes(self.projet, "Données de marché")), 1)

    # ------------------------------------------------------------------
    # Le dépôt reste ouvert, et il l'emporte
    # ------------------------------------------------------------------

    def test_un_fichier_envoye_ensuite_remet_la_piece_a_recue(self):
        self._ecarter(self.facultative)
        self.assertEqual(self._deposer(self.facultative).status_code, 303)
        boite = _boite(self.url_open(self.page).text, self.facultative)
        self.assertIn(RECUE, boite)
        self.assertNotIn(ECARTEE, boite)
        self.assertNotIn(BOUTON, boite)
        # La déclaration reste au dossier, comme trace de ce qui s'est dit.
        self.assertEqual(len(self._declarations()), 1)

    def test_une_piece_recue_ne_s_ecarte_plus(self):
        self._deposer(self.facultative)
        page = self.url_open(self.page).text
        self.assertNotIn("/nothing/%s" % self.facultative.id, page)
        reponse = self._ecarter(self.facultative)
        self.assertEqual(reponse.status_code, 303)
        self.assertNotIn("message=", reponse.headers["Location"])
        self.assertFalse(self._declarations())
        self.assertIn(RECUE, _boite(self.url_open(self.page).text, self.facultative))

    def test_une_piece_devenue_requise_redevient_a_envoyer(self):
        self._ecarter(self.facultative)
        self.facultative.required = True
        boite = _boite(self.url_open(self.page).text, self.facultative)
        self.assertIn(A_ENVOYER, boite)
        self.assertNotIn(ECARTEE, boite)
        self.assertNotIn(BOUTON, boite)

    # ------------------------------------------------------------------
    # Les gardes de la route
    # ------------------------------------------------------------------

    def test_une_piece_requise_ne_s_ecarte_pas(self):
        self.assertEqual(self._ecarter(self.requise).status_code, 404)
        self.assertFalse(self._declarations())

    def test_on_n_ecarte_que_ce_qui_est_offert_maintenant(self):
        for document in (self.a_venir, self.interne, self.lien):
            with self.subTest(document.name):
                self.assertEqual(self._ecarter(document).status_code, 404)
        self.facultative.active = False
        self.assertEqual(self._ecarter(self.facultative).status_code, 404)
        _autre, colonnes = self._mandat(self.env)
        etrangere = self.env["bf.progression.document"].create({
            "name": "Pièce d'un autre mandat", "stage_id": colonnes[1].id,
            "required": False})
        self.assertEqual(self._ecarter(etrangere).status_code, 404)
        self.assertEqual(self._ecarter(self.env["bf.progression.document"].browse(999999999)).status_code, 404)
        self.assertFalse(self._declarations())

    def test_sans_jeton_ou_portail_ferme_rien_ne_passe(self):
        self.assertEqual(self._ecarter(self.facultative, jeton="x" * 43).status_code, 404)
        self.projet.action_progression_portal_unpublish()
        self.assertEqual(self._ecarter(self.facultative).status_code, 404)
        self.projet.action_progression_portal_publish()
        self.projet.active = False
        self.assertEqual(self._ecarter(self.facultative).status_code, 404)
        self.assertFalse(self._declarations())

    def test_le_jeton_d_un_mandat_n_ecarte_pas_la_piece_d_un_autre(self):
        """Le jeton de B avec la pièce de A : la pièce n'est pas offerte à B."""
        autre, colonnes = self._mandat(self.env)
        autre.action_progression_portal_publish()
        reponse = self._ecarter(self.facultative, projet=autre,
                                jeton=autre.progression_portal_token)
        self.assertEqual(reponse.status_code, 404)
        self.assertFalse(self._declarations())
        self.assertFalse(self._declarations(autre))

    def test_la_route_ne_repond_qu_a_un_envoi_de_formulaire(self):
        adresse = "%s/nothing/%s" % (self.page, self.facultative.id)
        self.assertIn(self.url_open(adresse, allow_redirects=False).status_code, (404, 405))
        # Sans jeton CSRF : Odoo refuse avant notre garde.
        with mute_logger("odoo.http"):
            reponse = self.url_open(adresse, data={"x": "1"}, allow_redirects=False)
        self.assertEqual(reponse.status_code, 400)
        self.assertFalse(self._declarations())

    def test_derriere_le_code_d_acces_rien_ne_s_ecarte_sans_l_appareil(self):
        self.projet.partner_id.email = "client@essai.invalid"
        self.env.ref("mail.ir_cron_mail_scheduler_action").sudo().active = True
        self.projet.progression_otp_required = True
        self.assertEqual(self._ecarter(self.facultative).status_code, 404)
        self.assertFalse(self._declarations())
        # Une fois l'appareil reconnu, le même clic passe.
        with patch("odoo.addons.bf_stepbystep_clients.models.progression_otp"
                   ".secrets.randbelow", return_value=int(CODE)):
            self.url_open(self.page, allow_redirects=False)
        reponse = self.url_open(
            "%s/code" % self.page, data={"csrf_token": self.csrf, "code": CODE},
            allow_redirects=False)
        self.assertEqual(reponse.status_code, 303)
        self.assertEqual(self._ecarter(self.facultative).status_code, 303)
        self.assertEqual(len(self._declarations()), 1)

    # ------------------------------------------------------------------
    # L'aperçu du personnel
    # ------------------------------------------------------------------

    def test_l_apercu_montre_le_bouton_sans_pouvoir_ecarter(self):
        new_test_user(self.env, login="apercu_rien", password="apercu_rien!1A",
                      groups="project.group_project_manager")
        self.authenticate("apercu_rien", "apercu_rien!1A")
        page = self.url_open("/progression/preview/%s" % self.projet.id).text
        self.assertIn(BOUTON, _boite(page, self.facultative))
        # Le bouton est DANS l'enveloppe désactivée de l'aperçu.
        debut = page.index("o_progression_portal_body")
        self.assertIn("disabled", page[debut - 200:debut + 200])
        self.assertLess(debut, page.index(BOUTON))
        self.assertLess(page.index(BOUTON), page.index("</fieldset>"))
        self.assertFalse(self._declarations())


@tagged("post_install", "-at_install")
class TestRienAFournirAuModele(TransactionCase, _PageAvecPieces):

    def setUp(self):
        super().setUp()
        self._monter()

    def _etat(self, document):
        etape = next(e for e in self.projet._progression_portal_steps()
                     if document.stage_id.id in e["stage_ids"])
        return next(d for d in self.projet._progression_portal_documents(etape)
                    if d["id"] == document.id)

    def test_l_etat_de_la_piece(self):
        self.assertFalse(self._etat(self.facultative)["waived"])
        self.Declaration._declarer(self.projet, self.facultative, ip="203.0.113.7")
        self.assertTrue(self._etat(self.facultative)["waived"])
        self.assertFalse(self._etat(self.autre_facultative)["waived"])
        self.assertFalse(self._etat(self.requise)["waived"])
        # La déclaration d'un mandat ne vaut pas pour un autre qui partage l'étape.
        autre = self.projet.copy({"name": "Autre mandat"})
        autre.type_ids = self.projet.type_ids
        etape = {"state": "current", "stage_ids": [self.colonnes[1].id]}
        etats = {d["id"]: d["waived"] for d in autre._progression_portal_documents(etape)}
        self.assertFalse(etats[self.facultative.id])

    def test_le_verrou_du_mandat_est_pris_avant_d_ecrire_la_declaration(self):
        """Deux clics simultanés compteraient chacun zéro déclaration : c'est
        l'écriture de la ligne du projet, AVANT l'insertion, qui fait lever la
        seconde transaction. L'essai prouve que cette requête part, pour CE
        mandat, avant l'insertion. Il ne simule pas la course."""
        Curseur = type(self.env.cr)
        vraie = Curseur.execute
        requetes = []

        def espion(curseur, requete, params=None, *args, **kwargs):
            if isinstance(requete, SQL):
                requetes.append((requete.code, tuple(requete.params)))
            else:
                requetes.append((requete, tuple(params or ())))
            return vraie(curseur, requete, params, *args, **kwargs)

        with patch.object(Curseur, "execute", espion):
            declaration = self.Declaration._declarer(self.projet, self.facultative)
        self.assertTrue(declaration)
        verrou = ("UPDATE project_project SET write_date = write_date WHERE id = %s",
                  (self.projet.id,))
        self.assertEqual(requetes.count(verrou), 1)
        insertions = [rang for rang, (texte, _params) in enumerate(requetes)
                      if isinstance(texte, str)
                      and texte.startswith('INSERT INTO "bf_progression_waiver"')]
        self.assertEqual(len(insertions), 1)
        self.assertLess(requetes.index(verrou), insertions[0])

    def test_le_filet_d_unicite_avale_le_doublon(self):
        """La course que le verrou n'aurait pas arrêtée : la contrainte refuse la
        seconde ligne, et le client ne reçoit pas une erreur pour un double clic."""
        premiere = self.Declaration._declarer(self.projet, self.facultative)
        self.assertTrue(premiere)
        Modele = type(self.Declaration)
        vrai_regard = Modele._de
        appels = []

        def aveugle(soi, projet, document):
            # Aveugle au PREMIER regard seulement : celui d'avant l'écriture.
            appels.append(1)
            if len(appels) == 1:
                return soi.browse()
            return vrai_regard(soi, projet, document)

        with patch.object(Modele, "_de", aveugle), mute_logger("odoo.sql_db"):
            seconde = self.Declaration._declarer(self.projet, self.facultative)
        self.assertEqual(seconde, premiere)
        self.assertEqual(len(self._declarations()), 1)
        tache = premiere.task_id
        self.assertEqual(len(tache.message_ids.filtered(
            lambda m: "Données de marché" in (m.body or ""))), 1)

    def test_la_trace_survit_a_la_piece_retiree(self):
        declaration = self.Declaration._declarer(self.projet, self.facultative)
        self.facultative.unlink()
        self.assertTrue(declaration.exists())
        self.assertFalse(declaration.document_id)
        self.assertEqual(declaration.document_name, "Données de marché")

    def test_la_declaration_ne_suit_pas_la_copie_du_mandat(self):
        self.Declaration._declarer(self.projet, self.facultative)
        copie = self.projet.copy()
        self.assertFalse(copie.progression_waiver_ids)

    def test_les_declarations_se_lisent_comme_le_mandat(self):
        """Mêmes règles que les dépôts : un usager de Projet ne lit pas les
        déclarations d'un mandat privé qu'il ne suit pas, ni celles d'une autre
        société ; il ne les supprime jamais."""
        declaration = self.Declaration._declarer(self.projet, self.facultative)
        usager = new_test_user(self.env, login="lecteur_rien",
                               groups="project.group_project_user")
        Lu = self.env["bf.progression.waiver"].with_user(usager)
        self.projet.privacy_visibility = "employees"
        self.assertEqual(Lu.search([("id", "=", declaration.id)]), declaration)
        self.projet.privacy_visibility = "followers"
        self.assertFalse(Lu.search([("id", "=", declaration.id)]))
        self.projet.privacy_visibility = "employees"
        autre_societe = self.env["res.company"].create({"name": "Autre société (essai)"})
        self.projet.partner_id.company_id = False
        self.projet.company_id = autre_societe
        self.env.flush_all()
        self.assertFalse(Lu.search([("id", "=", declaration.id)]))
        self.projet.company_id = False
        with self.assertRaises(AccessError):
            declaration.with_user(usager).unlink()
        with self.assertRaises(AccessError):
            Lu.create({"project_id": self.projet.id, "document_id": self.autre_facultative.id})
        # Un administrateur de projets la supprime : c'est l'annulation interne.
        chef = new_test_user(self.env, login="chef_rien",
                             groups="project.group_project_manager")
        declaration.with_user(chef).unlink()
        self.assertFalse(self._etat(self.facultative)["waived"])


@tagged("post_install", "-at_install")
class TestAvisDuRienAFournir(TransactionCase, _PageAvecPieces, _AvecResponsable):

    def setUp(self):
        super().setUp()
        self._monter()
        self.responsable = self._responsable(self.env, login="resp_rien")
        self.projet.user_id = self.responsable
        self.societe = self.projet.company_id or self.responsable.company_id
        self._regler(self.societe, "activity", "email")
        self.env.ref("bf_stepbystep_clients.ir_cron_progression_notices").sudo().active = True
        self.tache = self.projet._progression_tache_du_depot(self.colonnes[1])

    def test_sans_la_coche_aucun_avis(self):
        self.assertFalse(self.societe.progression_notify_nothing, "décoché par défaut")
        self.Declaration._declarer(self.projet, self.facultative)
        self.assertFalse(self._en_file(self.projet))
        self._traiter()
        self.assertFalse(self._activites(self.tache))

    def test_avec_la_coche_le_responsable_est_avise(self):
        self.societe.progression_notify_nothing = True
        depuis = self._dernier_courriel_id()
        self.Declaration._declarer(self.projet, self.facultative)
        avis = self._en_file(self.projet)
        self.assertEqual(avis.mapped("event"), ["nothing"])
        self.assertEqual(avis.with_context(lang="en_US").event_label, "Nothing to provide")
        # Un second clic ne met rien de plus en file.
        self.Declaration._declarer(self.projet, self.facultative)
        self.assertEqual(len(self._en_file(self.projet)), 1)
        self._traiter()
        self.assertEqual(self._en_file(self.projet).state, "done")
        activite = self._activites(self.tache)
        self.assertEqual(len(activite), 1)
        self.assertEqual(activite.user_id, self.responsable)
        self.assertIn("Données de marché", activite.summary)
        courriel = self._avis_par_courriel(depuis)
        self.assertEqual(len(courriel), 1)
        self.assertIn("Données de marché", courriel.body_html)
        self.assertIn("nothing to provide", courriel.body_html)

    def test_la_coche_se_lit_sur_la_societe_du_mandat(self):
        autre = self.env["res.company"].create({"name": "Société qui veut l'avis (essai)"})
        autre.progression_notify_nothing = True
        self.assertFalse(self.projet._progression_aviser_du_rien_a_fournir())
        self.projet.partner_id.company_id = False
        self.projet.company_id = autre
        self.assertTrue(self.projet._progression_aviser_du_rien_a_fournir())

    def test_un_avis_qui_echoue_ne_fait_pas_echouer_le_clic(self):
        self.societe.progression_notify_nothing = True
        Avis = type(self.env["bf.progression.notice"])
        with patch.object(Avis, "create", side_effect=ValueError("avis en panne")), \
                mute_logger("odoo.addons.bf_stepbystep_clients.models.progression_avis"):
            declaration = self.Declaration._declarer(self.projet, self.facultative)
        self.assertTrue(declaration)
        self.assertFalse(self._en_file(self.projet))
