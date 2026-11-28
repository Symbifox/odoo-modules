"""Défauts d'affichage de bf_sign relevés lors d'une campagne de captures.

Chaque essai nomme ce qu'un usager lisait ou voyait avant, pour qu'une
régression se lise comme un symptôme et non comme une assertion cassée.
"""

import base64
import io
from datetime import timedelta

from lxml import etree

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged

from odoo.addons.bf_sign.models.bf_sign_log import METHODES_IDENTITE

from .common import BaseNeuve


@tagged("post_install", "-at_install", "bf_sign")
class TestCorrectifsAffichage(BaseNeuve, TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.Request = cls.env["bf.sign.request"]
        cls.Signer = cls.env["bf.sign.signer"]
        cls.Log = cls.env["bf.sign.log"]

    @staticmethod
    def _pdf():
        from reportlab.pdfgen import canvas
        from reportlab.lib.pagesizes import letter
        buf = io.BytesIO()
        c = canvas.Canvas(buf, pagesize=letter)
        c.drawString(72, 720, "Entente de services")
        c.showPage()
        c.save()
        return buf.getvalue()

    def _demande(self, ordre="sequential", signataires=3):
        req = self.Request.create({
            "document_file": base64.b64encode(self._pdf()),
            "document_filename": "entente.pdf",
            "signing_order": ordre,
        })
        for i in range(signataires):
            self.Signer.create({
                "request_id": req.id,
                "name": "Signataire %d" % (i + 1),
                "email": "signataire%d@example.com" % (i + 1),
                "sequence": 10 + i,
            })
        return req

    # ── défaut a : « Signed On » ─────────────────────────────────────────────
    def test_la_date_de_signature_a_un_libelle_francais(self):
        """Si ça casse : l'en-tête de la colonne redit « Signed On », le seul
        mot anglais d'une liste française. Le champ n'avait pas de `string`,
        alors Odoo le fabriquait depuis le nom du champ."""
        decrit = self.Signer.fields_get(["signed_on"])["signed_on"]
        self.assertEqual(decrit["string"], "Signé le")

    def test_la_demande_garde_son_propre_libelle(self):
        """Les deux champs portent le même nom et NE disent pas la même chose :
        « Finalisé le » scelle la demande, « Signé le » est le geste d'une
        personne. Corriger l'un ne doit pas écraser l'autre."""
        decrit = self.Request.fields_get(["signed_on"])["signed_on"]
        self.assertEqual(decrit["string"], "Finalisé le")

    # ── défaut b : relance offerte hors tour ────────────────────────────────
    def test_la_relance_ne_s_offre_qu_au_signataire_dont_c_est_le_tour(self):
        """Si ça casse : « Relancer ce signataire » reparaît sur le 3e
        signataire d'une demande séquentielle, et le clic répond par une erreur."""
        req = self._demande()
        req.action_send()
        premier, deuxieme, troisieme = req.signer_ids.sorted("sequence")
        self.assertTrue(premier.can_resend_invitation)
        self.assertFalse(deuxieme.can_resend_invitation)
        self.assertFalse(troisieme.can_resend_invitation)

    def test_la_vue_et_l_action_disent_la_meme_chose(self):
        """Une seule source de vérité, dans LES DEUX directions : là où le
        bouton se cache, l'action refuse ; là où il s'offre, elle part.

        ⚠️ La direction positive n'est pas du luxe : c'est le trou par lequel
        un bouton s'est offert pour rien. La première version du champ oubliait
        la fenêtre d'une heure que l'action porte, et un essai qui ne regardait
        que les signataires cachés ne pouvait pas le voir.
        """
        req = self._demande()
        req.action_send()
        offerts = 0
        for signataire in req.signer_ids.sorted("sequence"):
            if signataire.can_resend_invitation:
                signataire.action_resend_invitation()
                offerts += 1
            else:
                # Le MESSAGE est épinglé : `assertRaises(UserError)` seul se
                # satisfait de n'importe quelle erreur, un échec d'envoi compris.
                with self.assertRaisesRegex(UserError, "pas au tour"):
                    signataire.action_resend_invitation()
        self.assertEqual(offerts, 1, "un seul signataire est à son tour")

    def test_le_bouton_se_retire_apres_une_relance(self):
        """Si ça casse : le bouton reste offert après une relance et le clic
        suivant répond « vient d'être relancé ». L'action a toujours porté une
        fenêtre d'une heure ; c'est la vue qui l'ignorait."""
        req = self._demande()
        req.action_send()
        premier = req.signer_ids.sorted("sequence")[0]
        self.assertTrue(premier.can_resend_invitation)
        premier.action_resend_invitation()
        # ⛔ PAS d'`invalidate_recordset` ici. Vider le cache à la main
        # recalculerait le champ depuis la base quoi qu'il arrive, et l'essai
        # passerait même si `last_reminder_on` sortait du `@api.depends` — or
        # c'est cette dépendance qui fait que la vue suit l'action. Le champ a
        # été lu juste au-dessus (donc mis en cache) : c'est au `depends` de
        # l'invalider à l'écriture.
        self.assertTrue(premier.last_reminder_on)
        self.assertFalse(premier.can_resend_invitation)
        with self.assertRaises(UserError):
            premier.action_resend_invitation()

    def test_passe_l_heure_le_bouton_revient(self):
        """La fenêtre est une fenêtre, pas un verrou définitif."""
        req = self._demande()
        req.action_send()
        premier = req.signer_ids.sorted("sequence")[0]
        premier.action_resend_invitation()
        # Le champ se lit ICI, avant l'antidatage : sans cette lecture il n'y
        # aurait rien en cache, et l'essai passerait sans rien éprouver.
        self.assertFalse(premier.can_resend_invitation)
        premier.sudo().last_reminder_on = fields.Datetime.now() - timedelta(
            hours=1, minutes=1)
        self.assertTrue(premier.can_resend_invitation)

    def test_en_parallele_tout_le_monde_est_relancable(self):
        """La garde ne vaut QUE pour le séquentiel : une demande en parallèle
        invite tout le monde d'un coup, donc tout le monde est relançable."""
        req = self._demande(ordre="parallel")
        req.action_send()
        self.assertTrue(all(s.can_resend_invitation for s in req.signer_ids))

    def test_un_brouillon_ne_relance_personne(self):
        """Avant l'envoi, il n'y a rien à relancer."""
        req = self._demande()
        self.assertFalse(any(s.can_resend_invitation for s in req.signer_ids))

    # ── défaut c : codes techniques dans la piste ───────────────────────────
    def test_la_piste_nomme_la_methode_d_identite(self):
        """Si ça casse : la piste de vérification réaffiche « internal_user »
        et « email_link_token » à un lecteur qui vérifie une signature."""
        req = self._demande()
        attendu = {
            "internal_user": "Usager interne (session Odoo)",
            "email_link_token": "Lien unique par courriel",
            "email_otp": "Code à usage unique par courriel",
            "system": "Système",
            "cron": "Tâche planifiée",
            "rfc3161": "Horodatage RFC 3161",
        }
        # La table du module EST la source : une septième méthode écrite sans
        # entrée passerait sinon inaperçue derrière six libellés recopiés.
        self.assertEqual(set(METHODES_IDENTITE), set(attendu))
        for code, libelle in attendu.items():
            entree = self.Log._append(req, "sent", identity_method=code)
            self.assertEqual(entree.identity_method_label, libelle)
            # La valeur stockée entre dans la chaîne d'empreintes : intouchée.
            self.assertEqual(entree.identity_method, code)

    def test_un_code_inconnu_se_rend_tel_quel(self):
        """Une piste de vérification ne cache rien : un code qu'on n'a pas
        prévu s'affiche brut plutôt que de disparaître."""
        req = self._demande()
        entree = self.Log._append(req, "sent", identity_method="carte_a_puce")
        self.assertEqual(entree.identity_method_label, "carte_a_puce")

    def test_une_methode_vide_ne_rend_rien(self):
        req = self._demande()
        entree = self.Log._append(req, "viewed")
        self.assertFalse(entree.identity_method_label)

    # ── défaut d : colonnes tronquées ───────────────────────────────────────
    def test_la_liste_des_signataires_tient_dans_sa_page(self):
        """Si ça casse : neuf colonnes de données et deux boutons reviennent
        dans la page du carnet, et « Réjean Po… » / « r-poulin@… » avec elles.
        Les colonnes retirées restent au menu des colonnes facultatives."""
        arch = self.Request.get_view(
            self.env.ref("bf_sign.view_bf_sign_request_form").id, "form")["arch"]
        liste = etree.fromstring(arch).xpath(
            "//field[@name='signer_ids']/list")[0]
        # Les vraies colonnes : ni les facultatives cachées, ni la colonne
        # technique du bouton, ni la poignée de glissement (`widget="handle"`),
        # qui ne porte pas de texte et ne prend que 40 px.
        visibles = [
            n.get("name") for n in liste.xpath("./field")
            if n.get("optional") != "hide"
            and n.get("column_invisible") != "True"
            and n.get("widget") != "handle"
        ]
        for parti in ("first_viewed_on", "reminder_count", "partner_id"):
            self.assertNotIn(parti, visibles, parti)
        # Ce que la liste doit garder : qui, où, où ça en est, quand.
        for garde in ("name", "email", "state", "signed_on"):
            self.assertIn(garde, visibles)
        # MESURÉ à 1440 px : à cinq colonnes de texte et deux boutons
        # libellés, « name » et « email » tiennent à 100 %. Une sixième les
        # remet sous l'ellipse.
        self.assertLessEqual(len(visibles), 5, visibles)

    def test_les_boutons_de_ligne_gardent_leur_libelle(self):
        """Si ça casse : quelqu'un retire le libellé des deux boutons pour
        gagner de la largeur, et le bouton perd son NOM ACCESSIBLE.

        Vérifié dans la source d'Odoo 18 : `view_button.xml` ne rend de texte
        que `props.string`, n'émet aucun `aria-label`, et le bloc `button_group`
        de `list_renderer.xml` ne transmet pas `attrs` — un `aria-label` écrit
        dans la vue n'atteindrait donc jamais le DOM. Sans `string`, un lecteur
        d'écran annonce « bouton », et l'infobulle d'Odoo n'écoute ni `focus`
        ni la fin d'un toucher : au doigt, le tap lance l'envoi d'un courriel à
        un signataire sans qu'on ait pu lire ce que le bouton fait.
        La largeur se gagne sur les colonnes, pas sur les libellés.

        ⚠️ On lit la SOURCE de la vue, pas `get_view` : celui-ci retire les
        boutons réservés à un groupe selon l'usager qui lit, et « Copier le
        lien » est réservé aux gestionnaires.
        """
        arch = self.env.ref("bf_sign.view_bf_sign_request_form").arch_db
        liste = etree.fromstring(arch.encode()).xpath(
            "//field[@name='signer_ids']/list")[0]
        boutons = liste.xpath("./button")
        self.assertEqual(len(boutons), 2, [b.get("name") for b in boutons])
        for b in boutons:
            nom = b.get("name")
            self.assertTrue(b.get("string"), nom)
            self.assertTrue(b.get("icon"), nom)

    # ── défaut e : la pastille couvre l'étiquette ──────────────────────────
    # ⛔ Volontairement SANS essai Python. Une assertion sur le texte de la
    # feuille de style (« left:13px » cherché à l'octet) donnerait une fausse
    # assurance : elle passerait alors qu'une règle plus spécifique écrase la
    # nôtre plus loin — la vraie classe de bug — et elle casserait à la
    # première reformulation du CSS, sans rapport. Le chevauchement se mesure
    # où il se produit : un parcours au navigateur compare les
    # rectangles rendus (`getBoundingClientRect`) de la pastille et de
    # l'étiquette, et chiffre le recouvrement en pixels.
