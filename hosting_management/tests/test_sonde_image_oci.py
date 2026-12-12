# -*- coding: utf-8 -*-
"""La sonde de fraîcheur des images publiées.

Ce que ces essais tiennent en place, et pourquoi chacun est écrit :

* 🔴 **le silence n'est jamais vert.** Une chaîne gelée peut durer des semaines
  parce que les deux juges qu'on aurait interrogés répondent « succès » quand ils
  ne savent rien : `systemctl show` sur une unité déchargée, `is-enabled` sur une
  minuterie arrêtée. Cinq essais couvrent les cinq façons de ne rien savoir —
  aucune image à mesurer, aucun plafond posé, registre jamais lu, liste lue à
  moitié, registre muet — et aucune ne rend `up` ;
* 🔴 **et le silence ne dure pas.** Deux chronomètres, pas un : l'âge de la
  construction connue, et l'âge de cette connaissance. Sans le second, un
  registre muet se lisait « on ne sait pas » pendant près de huit jours, un
  statut qui n'alerte pas et ne compte pas dans la disponibilité ;
* 🔴 **une liste lue à moitié ne se juge pas sur une valeur gelée** : une seule
  référence devenue illisible pour de bon faisait partir une alerte « chaîne en
  retard » sur une chaîne qui publiait, et laissait la fiche rouge
  indéfiniment. C'est le désarmement du témoin, pire que son absence ;
* 🔴 **une sonde qui lève ne tue pas la passe.** C'est le défaut le plus
  grave : un `created` mal formé dans un blob de
  registre qu'on ne contrôle pas emportait toutes les fiches du parc,
  à chaque minute. Deux essais, un sur le lecteur, un sur la passe ;
* **le constat nomme l'image** en retard, et ne nomme pas celles qui vont bien ;
* ⚠️ **la cadence s'ancre sur les vraies mesures de CETTE sonde** : ancrée sur la
  dernière ligne, elle n'atteint jamais son terme (défaut déjà vécu) ;
  ancrée sur n'importe quelle ligne, un relevé HTTP laissé par le bouton
  « Rafraîchir » ferait répéter un vert jamais mesuré ;
* ⚠️ **les reprises du cron ne s'appliquent pas** : à l'échelle d'un âge en
  jours elles ne confirment rien, et neuf fois sur dix elles reliraient la
  mesure en cache — 400 s de sommeil par heure ;
* ⚠️ **la latence rapportée est celle de la lecture la plus lente**, pas leur
  somme : le seuil de lenteur du module se compare à UNE réponse.

La lecture du registre est éprouvée sans réseau par
``TestLectureRegistrePublie`` : un faux `requests` rend les formes que GHCR
sert, index OCI compris, et **cinquante formes hostiles** dont aucune ne doit
sortir autrement que par `ImageIllisible`.
"""

from datetime import datetime, timedelta
from unittest.mock import patch

from odoo import fields
from odoo.tests.common import TransactionCase, tagged

from odoo.addons.hosting_management.models import oci_registre

IMG_BF = "ghcr.io/exemple/os-principal:latest"
IMG_FACTICE = "ghcr.io/exemple/os-factice:latest"
IMG_SURFACE = "ghcr.io/exemple/os-portable:latest"


class _Lecteur:
    """Un faux lecteur de registre qui compte ses passages.

    ⚠️ Il remplace ``lire_image_publiee``, donc AUCUN essai de ce fichier ne
    sort vers un registre : un harnais qui laisse partir le vrai appel mesure le
    réseau de la machine d'essai, pas le code.

    ⚠️ Il rend un `datetime`, comme le vrai lecteur depuis que son contrat a été
    resserré : rendre une chaîne ferait mesurer un parse qui n'existe plus.
    """

    def __init__(self, ages=None, leve=None, leve_pour=None):
        self.ages = ages or {}
        self.leve = leve
        self.leve_pour = leve_pour or ()
        self.passages = 0

    def __call__(self, requests_mod, reference, **kw):
        self.passages += 1
        if self.leve and (not self.leve_pour or reference in self.leve_pour):
            raise self.leve
        jours = self.ages.get(reference, 1.0)
        return {
            "reference": reference,
            "created": fields.Datetime.now() - timedelta(days=jours),
            "revision": "0123456789abcdef0123456789abcdef01234567",
            "version": "1.20260101.1",
            "base": "ghcr.io/exemple/base:latest",
        }


@tagged("post_install", "-at_install")
class TestSondeImageOci(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # 🔴 La langue des constats est celle de la SOCIÉTÉ (`_hosting_ops_env`),
        # pas celle de l'essai. On l'épingle à l'anglais pour mesurer la source,
        # sinon les assertions de ce fichier mesurent l'état du catalogue : elles
        # passeraient du vert au rouge sans qu'une ligne de la sonde ait changé,
        # au gré de la traduction versée. La traduction, elle, a sa propre garde,
        # `test_le_constat_sort_dans_la_langue_des_operateurs`.
        cls.env.company.partner_id.lang = "en_US"
        cls.client = cls.env["res.partner"].create({"name": "Locataire essai"})
        cls.logiciel = cls.env["hosting.software"].create({
            "name": "Chaîne d'images essai",
            "code": "T-OCI",
            "software_type": "self_hosted",
        })

    def _service(self, references=(IMG_BF, IMG_FACTICE), plafond=10, **extra):
        vals = {
            "name": "Chaîne de republication (canari essai)",
            "partner_id": self.client.id,
            "software_id": self.logiciel.id,
            "state": "active",
            "health_kind": "oci_image",
            "oci_image_refs": "\n".join(references),
            "oci_max_age_days": plafond,
        }
        vals.update(extra)
        return self.env["hosting.service"].create(vals)

    def _sonder(self, service, lecteur, force=True, dormir=False):
        """Éprouver la sonde avec un faux lecteur.

        ⚠️ Le sommeil des reprises par référence est remplacé par défaut : un
        essai qui dort pour de vrai ajoute du temps qui ne mesure rien. Le
        COMPTE des tentatives, lui, reste mesuré — c'est lui qui porte la garde.

        ⚠️ `dormir=True` le rend : l'essai de latence ne peut discriminer « la
        plus lente » de « leur somme » qu'avec une horloge qui avance vraiment.
        """
        if dormir:
            with patch.object(oci_registre, "lire_image_publiee", lecteur):
                return service._do_oci_image_check(force=force)
        with patch.object(oci_registre, "lire_image_publiee", lecteur), \
             patch("time.sleep"):
            return service._do_oci_image_check(force=force)

    def _illisible(self, pour=()):
        return _Lecteur(leve=oci_registre.ImageIllisible("HTTP 503"), leve_pour=pour)

    # ── Les cinq façons de ne rien savoir, et aucune n'est verte ─────────────

    def test_sans_image_rien_nest_vert(self):
        """Une liste vide ne mesure rien, donc elle ne rassure pas."""
        service = self._service(references=())
        lecteur = _Lecteur()
        statut, _ms, _code, erreur = self._sonder(service, lecteur)
        self.assertEqual(statut, "degraded")
        self.assertIn("no image to measure", erreur)
        self.assertEqual(lecteur.passages, 0, "rien ne devait être lu")

    def test_sans_plafond_la_sonde_refuse_de_conclure(self):
        """⚠️ Un plafond vide ne retombe PAS sur un jour.

        La version d'avant faisait `max(int(... or 0), 1)` : un opérateur qui
        vidait le champ obtenait « en retard (plafond 1 jour) » sur une chaîne
        hebdomadaire parfaitement saine. Un défaut inventé est exactement ce qui
        reste vert et faux — ou rouge et faux.
        """
        service = self._service(plafond=0)
        lecteur = _Lecteur()
        statut, _ms, _code, erreur = self._sonder(service, lecteur)
        self.assertEqual(statut, "degraded")
        self.assertIn("no age limit", erreur)
        self.assertEqual(lecteur.passages, 0)

    def test_registre_jamais_lu_crie(self):
        """Jamais lu une seule fois : aucun relevé sur quoi se replier."""
        service = self._service()
        statut, _ms, _code, erreur = self._sonder(service, self._illisible())
        self.assertEqual(statut, "degraded")
        self.assertIn("never been read", erreur)
        self.assertFalse(service.oci_last_read_at)

    def test_registre_illisible_avec_un_releve_frais_rend_on_ne_sait_pas(self):
        """Un hoquet du registre ne vaut pas une panne de la chaîne."""
        service = self._service()
        self.assertEqual(self._sonder(service, _Lecteur())[0], "up")
        releve = service.oci_last_read_at
        statut, _ms, _code, erreur = self._sonder(service, self._illisible())
        self.assertEqual(statut, "unknown")
        self.assertIn("nothing new is known", erreur)
        self.assertEqual(service.oci_last_read_at, releve,
                         "un échec de lecture ne doit pas écraser le relevé")

    def test_registre_muet_trop_longtemps_cesse_de_se_taire(self):
        """🔴 L'ignorance qui DURE doit crier, même si rien n'a vieilli.

        Sans ce second chronomètre, le seul était l'âge de CONSTRUCTION : des
        images fraîches plus un registre muet rendaient « on ne sait pas » —
        qui n'alerte pas et ne compte pas dans la disponibilité — jusqu'à ce que
        la construction franchisse son propre plafond, soit près de huit jours.
        """
        service = self._service()
        self.assertEqual(self._sonder(service, _Lecteur(ages={
            IMG_BF: 0.1, IMG_FACTICE: 0.1}))[0], "up")
        # Le registre se tait depuis un jour : la construction connue n'a que
        # 1,1 jour, donc l'ancien chronomètre se taisait encore.
        service.write({
            "oci_last_read_at": fields.Datetime.now() - timedelta(days=1),
            "oci_last_built_at": fields.Datetime.now() - timedelta(days=1, hours=2),
        })
        statut, _ms, _code, erreur = self._sonder(service, self._illisible())
        self.assertEqual(statut, "degraded")
        self.assertIn("not been fully read", erreur)

    def test_registre_illisible_et_dernier_releve_perime_rend_en_panne(self):
        """🔴 L'ignorance totale se juge sur ce qu'on détient, et il est vieux."""
        service = self._service()
        vieux = fields.Datetime.now() - timedelta(days=20)
        service.write({"oci_last_read_at": vieux, "oci_last_built_at": vieux})
        statut, _ms, _code, erreur = self._sonder(service, self._illisible())
        self.assertEqual(statut, "down")
        self.assertIn("20.0 days old", erreur)
        self.assertIn("OLDEST", erreur, "c'est la plus ANCIENNE image qui juge")

    # ── La liste lue à moitié ────────────────────────────────────────────────

    def test_lecture_partielle_ne_crie_jamais_au_retard(self):
        """🔴 Le désarmement du témoin, et c'est pire que son absence.

        Deux images se lisent et sont fraîches, la troisième est illisible pour
        de bon (renommée, passée en privé, épinglée par digest). La version
        d'avant se repliait sur la dernière valeur gelée et finissait par
        annoncer « la chaîne de publication est en retard » — indéfiniment — sur
        une chaîne qui publiait chaque semaine.
        """
        service = self._service(references=(IMG_BF, IMG_FACTICE, IMG_SURFACE))
        # Un relevé complet d'il y a trois semaines, puis une image illisible.
        service.write({
            "oci_last_read_at": fields.Datetime.now() - timedelta(days=21),
            "oci_last_built_at": fields.Datetime.now() - timedelta(days=21),
        })
        statut, _ms, _code, erreur = self._sonder(
            service, self._illisible(pour=(IMG_SURFACE,)))
        self.assertEqual(statut, "degraded", "ni en panne, ni muet")
        self.assertIn("cannot be vouched for", erreur)
        self.assertIn(IMG_SURFACE, erreur)
        self.assertNotIn("is late", erreur)

    def test_lecture_partielle_consigne_ce_quelle_a_lu(self):
        """⚠️ Et elle ne pose PAS les dates de repli.

        Ce qu'on a lu doit se lire sur la fiche, sinon l'opérateur n'a rien
        devant lui. Mais le minimum d'un sous-ensemble est plus RÉCENT que celui
        de la liste : nourrir le repli d'une lecture partielle le ferait se lire
        plus frais que la réalité.
        """
        service = self._service(references=(IMG_BF, IMG_SURFACE))
        self._sonder(service, self._illisible(pour=(IMG_SURFACE,)))
        self.assertIn(IMG_BF, service.oci_detail)
        self.assertIn("unread", service.oci_detail)
        self.assertIn(IMG_SURFACE, service.oci_detail)
        self.assertFalse(service.oci_last_read_at,
                         "une lecture partielle n'est pas un relevé complet")
        self.assertFalse(service.oci_last_built_at)

    # ── Le verdict nominal, et ce qu'il nomme ────────────────────────────────

    def test_images_fraiches_rendent_up_et_sont_consignees(self):
        service = self._service()
        statut, ms, _code, erreur = self._sonder(
            service, _Lecteur(ages={IMG_BF: 1.5, IMG_FACTICE: 4.0}))
        self.assertEqual(statut, "up")
        self.assertFalse(erreur)
        self.assertGreater(ms, 0, "l'ancre de la cadence exige un ms positif")
        self.assertTrue(service.oci_last_read_at)
        # Le relevé consigné est celui de l'image la PLUS VIEILLE : c'est sur
        # elle que se juge la fraîcheur de la chaîne.
        age_consigne = (fields.Datetime.now()
                        - service.oci_last_built_at).total_seconds() / 86400.0
        self.assertAlmostEqual(age_consigne, 4.0, delta=0.1)
        self.assertEqual(len(service.oci_detail.splitlines()), 2)
        self.assertIn("0123456", service.oci_detail)
        self.assertIn("UTC", service.oci_detail,
                      "la date est en UTC et doit le dire : le champ voisin "
                      "s'affiche dans le fuseau de l'usager")

    def test_une_image_trop_vieille_nomme_l_image_et_pas_les_autres(self):
        service = self._service()
        statut, _ms, _code, erreur = self._sonder(
            service, _Lecteur(ages={IMG_BF: 1.0, IMG_FACTICE: 25.0}))
        self.assertEqual(statut, "down")
        self.assertIn(IMG_FACTICE, erreur)
        self.assertNotIn(IMG_BF, erreur)
        self.assertIn("25.0 days ago", erreur)
        # ⚠️ Le plafond est annoncé AVANT la liste : le constat est tronqué à
        # 500 caractères, et au-delà de cinq images en retard la queue tombait.
        self.assertIn("limit 10 days", erreur)
        self.assertLess(erreur.index("limit"), erreur.index(IMG_FACTICE))

    def test_le_plafond_tient_meme_avec_beaucoup_d_images_en_retard(self):
        """La mesure survit à la troncature à 500 caractères."""
        refs = tuple("ghcr.io/exemple/image-%d:latest" % n
                     for n in range(8))
        service = self._service(references=refs, plafond=3)
        statut, _ms, _code, erreur = self._sonder(
            service, _Lecteur(ages=dict.fromkeys(refs, 40.0)))
        self.assertEqual(statut, "down")
        self.assertIn("limit 3 days", erreur)

    def test_date_dans_l_avenir_est_dite_pour_ce_qu_elle_est(self):
        """⚠️ Ni fraîche, ni « en retard » : une horloge à regarder.

        Une image morte ne doit pas se lire fraîche parce que l'horloge d'un
        constructeur avance. Mais « il y a -0,0 jours, la chaîne est en
        retard » est une phrase absurde, et l'opérateur qui la lit cherche au
        mauvais endroit.
        """
        service = self._service(references=(IMG_BF,))
        statut, _ms, _code, erreur = self._sonder(
            service, _Lecteur(ages={IMG_BF: -3.0}))
        self.assertEqual(statut, "down")
        self.assertIn("FUTURE", erreur)
        self.assertNotIn("is late", erreur)

    def test_le_plafond_de_la_fiche_est_celui_qui_juge(self):
        """Deux fiches, la même image : seul le plafond les sépare."""
        lache = self._service(references=(IMG_BF,), plafond=30)
        serre = self._service(references=(IMG_BF,), plafond=3)
        self.assertEqual(self._sonder(lache, _Lecteur(ages={IMG_BF: 20.0}))[0], "up")
        self.assertEqual(self._sonder(serre, _Lecteur(ages={IMG_BF: 20.0}))[0], "down")

    # ── La reprise, et la latence ───────────────────────────────────────────

    def test_une_lecture_qui_echoue_est_rejouee_sur_place(self):
        """⚠️ Trois tentatives, et seulement sur la référence qui tombe.

        Le cron sait reprendre une sonde entière, mais à l'échelle d'un âge en
        jours une reprise à dix secondes ne confirme rien, et neuf fois sur dix
        elle relirait la mesure en cache de la cadence. La reprise utile est
        celle d'une lecture, et elle se fait ici.
        """
        service = self._service(references=(IMG_BF, IMG_SURFACE))
        lecteur = self._illisible(pour=(IMG_SURFACE,))
        self._sonder(service, lecteur)
        # 1 lecture réussie + 3 tentatives sur celle qui tombe.
        self.assertEqual(lecteur.passages, 4)

    def test_la_nature_est_hors_des_reprises_du_cron(self):
        """La garde du cron doit la connaître, sinon 400 s de sommeil par heure."""
        from odoo.addons.hosting_management.models import hosting_service as hs
        self.assertIn("oci_image", hs.SONDES_SANS_REPRISE)
        # ⚠️ Et PAS dans l'autre tuple : celui-là sert aussi à `_est_lent`, et
        # cette sonde mesure bien une latence.
        self.assertNotIn("oci_image", hs.SONDES_PAR_DEPOT)

    def test_la_latence_rapportee_est_la_plus_lente_pas_la_somme(self):
        """⚠️ `_est_lent` compare ce champ au seuil d'UNE réponse (5 s).

        Quatre lectures de 150 ms : leur somme dépasse 600 ms, la plus lente
        non. L'essai discrimine par construction — une somme ne peut PAS
        descendre sous 600 ms, puisque `sleep` est un plancher — et il ne peut
        échouer à tort que si une seule lecture dépassait 400 ms, soit un
        dépassement d'ordonnancement de 2,6 fois.

        Ce n'est pas une inquiétude théorique : le canari de l'agent mettait
        l'ÂGE de son relevé dans ce champ, et faisait partir un courriel
        « service lent » à chaque passe du cron.
        """
        import time as _horloge

        class _Lent(_Lecteur):
            def __call__(self, requests_mod, reference, **kw):
                _horloge.sleep(0.15)
                return super().__call__(requests_mod, reference, **kw)

        service = self._service(references=(
            IMG_BF, IMG_FACTICE, IMG_SURFACE,
            "ghcr.io/exemple/os-essai:latest"))
        statut, ms, _code, _erreur = self._sonder(service, _Lent(), dormir=True)
        self.assertEqual(statut, "up")
        self.assertGreaterEqual(ms, 140, "aucune lecture n'a été chronométrée")
        self.assertLess(ms, 400, "la somme des quatre lectures a été rapportée")

    # ── La cadence ──────────────────────────────────────────────────────────

    def test_cadence_une_heure_repete_sans_lire_et_force_court_circuite(self):
        service = self._service(references=(IMG_BF,))
        lecteur = _Lecteur()
        # Une vraie mesure, consignée comme le cron le fait.
        statut, ms, _code, _erreur = self._sonder(service, lecteur)
        self.env["hosting.health.check"].create({
            "service_id": service.id, "status": statut, "response_time_ms": ms or 1,
        })
        self.assertEqual(lecteur.passages, 1)
        self.assertTrue(service.oci_last_attempt_at)

        # Dans l'heure : la mesure est répétée, le registre n'est pas touché.
        statut, ms, _code, _erreur = self._sonder(service, lecteur, force=False)
        self.assertEqual(lecteur.passages, 1)
        self.assertEqual(statut, "up")
        self.assertIsNone(ms, "une répétition ne porte aucun temps de réponse")

        # Le bouton, lui, mesure pour de vrai : il est pressé quand on doute.
        self._sonder(service, lecteur, force=True)
        self.assertEqual(lecteur.passages, 2)

        # ⚠️ Passé l'heure, le cron remesure — et l'horloge qu'on recule est
        # celle de la TENTATIVE, pas la date du relevé : c'est elle qui freine
        # depuis que le frein ne dépend plus d'un succès.
        service.oci_last_attempt_at = fields.Datetime.now() - timedelta(hours=2)
        self._sonder(service, lecteur, force=False)
        self.assertEqual(lecteur.passages, 3)

    def test_la_cadence_ne_sancre_pas_sur_une_repetition(self):
        """⚠️ Le défaut déjà vécu : ancrée sur la dernière ligne, la
        cadence n'atteint jamais son terme et la sonde répète pour toujours."""
        service = self._service(references=(IMG_BF,))
        lecteur = _Lecteur()
        service.oci_last_attempt_at = fields.Datetime.now() - timedelta(hours=3)
        # Une vraie mesure il y a deux heures, puis cent répétitions depuis,
        # comme le cron en écrit une par minute.
        self.env["hosting.health.check"].create({
            "service_id": service.id, "status": "up", "response_time_ms": 12,
            "check_date": fields.Datetime.now() - timedelta(hours=2),
        })
        for minute in range(100, 0, -1):
            self.env["hosting.health.check"].create({
                "service_id": service.id, "status": "up",
                "check_date": fields.Datetime.now() - timedelta(minutes=minute),
            })
        self._sonder(service, lecteur, force=False)
        self.assertEqual(lecteur.passages, 1,
                         "cent répétitions ne doivent pas repousser la cadence")

    def test_la_cadence_ne_sancre_pas_sur_le_releve_d_une_autre_sonde(self):
        """🔴 Un relevé HTTP laissé par le bouton « Rafraîchir » du tableau de
        bord ferait répéter un « en ligne » jamais mesuré ici, pendant une heure
        — juste au moment où un opérateur regarde, puisque c'est lui qui vient
        de presser le bouton."""
        service = self._service(references=(IMG_BF,))
        self.env["hosting.health.check"].create({
            "service_id": service.id, "status": "up", "response_time_ms": 40,
            "check_date": fields.Datetime.now() - timedelta(minutes=1),
        })
        lecteur = _Lecteur(ages={IMG_BF: 30.0})
        self.assertFalse(service.oci_last_attempt_at,
                         "cette sonde n'a jamais tenté : rien ne doit freiner")
        statut, _ms, _code, _erreur = self._sonder(service, lecteur, force=False)
        self.assertEqual(lecteur.passages, 1, "le registre devait être lu")
        self.assertEqual(statut, "down")

    def test_le_frein_tient_meme_sans_un_seul_releve_complet(self):
        """🔴 Le frein ne s'accroche pas à un succès, sinon il n'existe pas.

        Il a d'abord tenu sur `oci_last_read_at`, qui ne se remplit que sur un
        relevé COMPLET. Dans les seuls états que cette sonde existe pour voir —
        une référence mal tapée à la pose, un paquet passé en privé — elle
        n'avait donc plus de frein et remesurait à la minute : des centaines de
        requêtes par heure au lieu de quelques-unes. Et la
        boucle se nourrit, puisque l'étranglement qu'elle provoque fait échouer
        les lectures suivantes.
        """
        service = self._service(references=(IMG_BF, IMG_SURFACE))
        lecteur = self._illisible()
        self.assertEqual(self._sonder(service, lecteur)[0], "degraded")
        self.assertFalse(service.oci_last_read_at, "aucun relevé complet")
        self.assertTrue(service.oci_last_attempt_at, "la tentative est consignée")
        passages = lecteur.passages
        # Le cron rappelle la sonde dans l'heure : elle ne doit plus sortir.
        self.env["hosting.health.check"].create({
            "service_id": service.id, "status": "degraded",
            "response_time_ms": 5, "error_message": "illisible",
        })
        for _ in range(10):
            statut, ms, _code, _erreur = self._sonder(service, lecteur, force=False)
            self.assertEqual(statut, "degraded")
            self.assertIsNone(ms)
        self.assertEqual(lecteur.passages, passages,
                         "dix passes du cron n'ont pas touché le registre")

    def test_une_ligne_commentee_met_une_image_de_cote(self):
        """⚠️ Les deux gestes naturels pour écarter une image étaient des
        pièges : la commenter rendait « seul ghcr.io est lu », l'épingler par
        digest rendait « référence figée ». Les deux, en permanence."""
        service = self._service(references=(
            IMG_BF, "# " + IMG_SURFACE + "  (figée, dépôt amont en retard)"))
        lecteur = _Lecteur()
        statut, _ms, _code, erreur = self._sonder(service, lecteur)
        self.assertEqual(statut, "up")
        self.assertFalse(erreur)
        self.assertEqual(lecteur.passages, 1, "une seule image à lire")

    def test_une_reference_mal_ecrite_nest_pas_rejouee(self):
        """⚠️ Trois tentatives et une seconde de sommeil ne feront jamais d'une
        ligne non-`ghcr.io` une adresse lisible : le refus est antérieur au
        réseau, et il se rend une fois."""
        service = self._service(references=(IMG_BF, "docker.io/library/alpine:3"))
        lecteur = _Lecteur()
        statut, _ms, _code, erreur = self._sonder(service, lecteur)
        self.assertEqual(statut, "degraded")
        self.assertIn("only ghcr.io", erreur)
        self.assertEqual(lecteur.passages, 1,
                         "la référence refusée n'a pas touché le lecteur")

    # ── La langue des constats ──────────────────────────────────────────────

    def test_le_constat_sort_dans_la_langue_des_operateurs(self):
        """⚠️ Le constat est relu par l'équipe, pas par qui déclenche la sonde.

        Il doit donc sortir dans la langue de la SOCIÉTÉ. Cette garde est la
        seule qui tombe si un libellé neuf n'atteint pas le catalogue : le
        lecteur de .po d'Odoo fusionne le `.pot` du module et **jette en
        silence** tout msgid qui n'y figure pas. Sans elle, un constat d'alerte
        redeviendrait anglais dans une console française sans que rien ne le
        dise.
        """
        langues = dict(self.env["res.lang"].get_installed())
        if "fr_CA" not in langues:
            self.skipTest("fr_CA n'est pas installée sur cette base")
        self.env.company.partner_id.lang = "fr_CA"
        service = self._service(references=())
        _statut, _ms, _code, erreur = self._sonder(service, _Lecteur())
        self.assertIn("aucune image à mesurer", erreur)
        self.assertNotIn("no image to measure", erreur)

    # ── La couture : le cron atteint-il la sonde, et survit-il ? ─────────────

    def test_le_cron_aiguille_vers_la_sonde_et_consigne(self):
        """🔴 L'invariant qui manquait : la couture est éprouvée.

        Tous les autres essais appellent la sonde en face. Celui-ci passe par
        `_cron_health_check`, donc par l'aiguillage : retirer la ligne
        d'aiguillage laisserait les autres verts et celui-ci rouge.

        ⚠️ Le domaine est restreint à CETTE fiche : sans ça, la passe
        éprouverait tous les services de la base, et certains sortent pour de
        vrai sur le réseau.
        """
        service = self._service(references=(IMG_BF,))
        lecteur = _Lecteur(ages={IMG_BF: 42.0})
        with patch.object(oci_registre, "lire_image_publiee", lecteur):
            self._passe_du_cron(service)
        self.assertGreaterEqual(lecteur.passages, 1,
                                "le cron n'a jamais atteint la sonde")
        releve = self._dernier_releve(service)
        self.assertEqual(releve.status, "down")
        self.assertIn(IMG_BF, releve.error_message or "")

    def test_une_sonde_qui_leve_ne_tue_pas_la_passe(self):
        """🔴 Le défaut le plus grave.

        Une levée de la sonde emportait la passe ENTIÈRE : plus aucun relevé
        pour aucun des services, `ir.cron` avançant son
        `nextcall` dans un curseur séparé, donc la même mort à la minute
        suivante — et rien n'alerte avant que la couverture ne tombe à « sans
        relevé », trente jours plus tard. Le défaut d'UNE sonde rétablissait
        l'angle mort des services sans relevé pour tout le parc.

        Le déclencheur mesuré était un `created` que le registre sert mal
        formé. Le lecteur le refuse maintenant proprement, mais le filet doit
        tenir pour la levée qu'on n'a pas prévue : ici on la provoque.
        """
        service = self._service(references=(IMG_BF,))

        def _explose(*args, **kw):
            raise TypeError("'int' object is not subscriptable")

        # ⚠️ On fait lever la SONDE elle-même, pas son lecteur : une levée du
        # lecteur est déjà rattrapée par référence et devient un grief. Le filet
        # qu'on éprouve ici est celui du cron, pour la levée non prévue.
        with patch.object(type(self.env["hosting.service"]),
                          "_do_oci_image_check", _explose):
            self._passe_du_cron(service)
        releve = self._dernier_releve(service)
        self.assertTrue(releve, "la passe n'a écrit aucun relevé : elle est morte")
        self.assertEqual(releve.status, "unknown")
        self.assertIn("TypeError", releve.error_message or "")

    def _passe_du_cron(self, service):
        """Une passe du cron de santé, bornée à CETTE fiche et sans envoi."""
        Service = type(self.env["hosting.service"])
        with patch.object(Service, "_domaine_sonde_active",
                          return_value=[("id", "=", service.id)]), \
             patch.object(Service, "_is_in_maintenance_window", return_value=False), \
             patch.object(Service, "_send_health_alert_email"), \
             patch.object(Service, "_send_ntfy_alert"):
            self.env["hosting.service"]._cron_health_check()

    def _dernier_releve(self, service):
        return self.env["hosting.health.check"].search(
            [("service_id", "=", service.id)], order="id desc", limit=1)

    def test_la_fiche_est_couverte_et_non_pas_sans_releve(self):
        """Une fiche éprouvée par cette sonde compte comme éprouvée.

        ⚠️ Sans ça, elle porterait le badge « sans relevé » et
        tomberait dans la liste des services que rien ne surveille — la sonde
        existerait et ne compterait pour personne.
        """
        service = self._service(references=(IMG_BF,))
        statut, ms, _code, _erreur = self._sonder(service, _Lecteur())
        self.env["hosting.health.check"].create({
            "service_id": service.id, "status": statut,
            "response_time_ms": ms or 1,
        })
        service.invalidate_recordset()
        self.assertEqual(service.health_coverage, "probed")
        self.assertTrue(service.is_service_up)


class _Reponse:
    def __init__(self, code, charge=None, brut=False):
        self.status_code = code
        self._charge = charge
        self._brut = brut

    def json(self):
        if self._brut:
            raise ValueError("Expecting value: line 1 column 1 (char 0)")
        return self._charge


class _FauxRequests:
    """Un faux `requests` qui sert les formes que GHCR sert vraiment."""

    class RequestException(Exception):
        pass

    def __init__(self, reponses):
        self.reponses = reponses
        self.appels = []

    def get(self, url, params=None, headers=None, timeout=None):
        self.appels.append(url)
        for motif, reponse in self.reponses:
            if motif in url:
                return reponse
        return _Reponse(404)


INDEX = {"manifests": [
    {"digest": "sha256:arm", "platform": {"architecture": "arm64", "os": "linux"}},
    {"digest": "sha256:amd", "platform": {"architecture": "amd64", "os": "linux"}},
]}
MANIFESTE = {"config": {"digest": "sha256:conf"}}
CONFIG = {
    "created": "2026-11-17T09:43:29.220157602Z",
    "config": {"Labels": {
        "org.opencontainers.image.revision": "0123456789ab",
        "org.opencontainers.image.version": "1.20260101.1",
    }},
}


@tagged("post_install", "-at_install")
class TestLectureRegistrePublie(TransactionCase):
    """La lecture du registre, sans réseau et sans Odoo.

    🔴 **Le contrat de ce lecteur a été cassé une fois, et c'était bloquant.**
    Il promet de rendre un enregistrement propre ou de lever `ImageIllisible`,
    et JAMAIS rien d'autre. La première version se contentait de tronquer la
    fraction de l'horodatage : un `created` au format de Go, un `"unknown"`, un
    mois 13 ou une révision servie comme un NOMBRE levaient `ValueError` ou
    `TypeError` chez l'appelant, hors de son filet — donc la passe de santé du
    parc entier mourait, à chaque minute. Le registre ne valide pas ce blob :
    GHCR sert les octets qu'on y a poussés.

    ⚠️ Éprouvé sur les formes RÉELLES : un index OCI à deux plateformes (ce que
    bluebuild publie), une fraction de NEUF chiffres dans `created` (ce que
    podman écrit, et que `fromisoformat` refuse au-delà de six), et le 403 que
    GHCR rend sur un paquet inconnu — jamais un 404.
    """

    def _faux(self, token=None, manifeste=None, blob=None):
        return _FauxRequests([
            ("/token", token or _Reponse(200, {"token": "t"})),
            ("/manifests/latest", manifeste or _Reponse(200, INDEX)),
            ("/manifests/sha256:amd", _Reponse(200, MANIFESTE)),
            ("/blobs/sha256:conf", blob or _Reponse(200, CONFIG)),
        ])

    def test_index_oci_descend_sur_linux_amd64(self):
        faux = self._faux()
        lu = oci_registre.lire_image_publiee(faux, IMG_BF)
        self.assertEqual(lu["revision"], "0123456789ab")
        # ⚠️ Naïve par CONTRAT : la sonde compare à `fields.Datetime.now()`,
        # qui est un UTC naïf. Une date aware se comparerait mal, pas du tout.
        attendue = datetime(2026, 11, 17, 9, 43, 29, 220157)  # noqa: DTZ001
        self.assertEqual(lu["created"], attendue)
        self.assertIn("/manifests/sha256:amd", " ".join(faux.appels))
        self.assertNotIn("sha256:arm", " ".join(faux.appels))

    def test_un_manifeste_simple_se_lit_sans_index(self):
        lu = oci_registre.lire_image_publiee(
            self._faux(manifeste=_Reponse(200, MANIFESTE)), IMG_BF)
        self.assertEqual(lu["version"], "1.20260101.1")

    def test_la_date_rendue_est_un_datetime_naif_en_utc(self):
        """⚠️ Le contrat : l'appelant ne parse RIEN. C'est ici que ça se fait,
        dans le seul endroit qui sait lever `ImageIllisible`."""
        lu = oci_registre.lire_image_publiee(self._faux(), IMG_BF)
        self.assertIsInstance(lu["created"], datetime)
        self.assertIsNone(lu["created"].tzinfo)
        # 🔴 Sans la troncature à six chiffres, `fromisoformat` lève et la sonde
        # deviendrait muette sur toutes les images que podman a construites.
        self.assertEqual(lu["created"].microsecond, 220157)

    def test_un_fuseau_est_ramene_a_utc(self):
        blob = dict(CONFIG, created="2026-11-17T09:43:29+13:00")
        lu = oci_registre.lire_image_publiee(
            self._faux(blob=_Reponse(200, blob)), IMG_BF)
        attendue = datetime(2026, 11, 16, 20, 43, 29)  # noqa: DTZ001
        self.assertEqual(lu["created"], attendue)

    def test_les_dates_mal_formees_levent_image_illisible(self):
        """🔴 Chaque forme mal formée, une à une.

        Chacune faisait lever `ValueError` ou `TypeError` chez l'appelant, hors
        de son filet par référence, donc tuait la passe de santé du parc.
        """
        for brut in [
            "2026-11-17 09:43:29.220157602 +0000 UTC m=+0.000000001",  # Go
            "unknown",
            "2026-11-17T03:00:00 EST",
            "2026-13-01T03:00:00Z",
            "",
            None,
            1763372609,
            {"quand": "hier"},
            "2026-11-17T09:43:29.220157602",  # sans fuseau : accepté
        ]:
            with self.subTest(created=brut):
                blob = dict(CONFIG, created=brut)
                faux = self._faux(blob=_Reponse(200, blob))
                if brut == "2026-11-17T09:43:29.220157602":
                    lu = oci_registre.lire_image_publiee(faux, IMG_BF)
                    self.assertIsInstance(lu["created"], datetime)
                    continue
                with self.assertRaises(oci_registre.ImageIllisible):
                    oci_registre.lire_image_publiee(faux, IMG_BF)

    def test_une_annee_absurde_est_refusee(self):
        blob = dict(CONFIG, created="0001-01-01T00:00:00Z")
        with self.assertRaises(oci_registre.ImageIllisible) as pris:
            oci_registre.lire_image_publiee(
                self._faux(blob=_Reponse(200, blob)), IMG_BF)
        self.assertIn("absurd", str(pris.exception))

    def test_une_etiquette_servie_comme_un_nombre_devient_une_chaine(self):
        """🔴 `(lue["revision"] or "?")[:12]` chez l'appelant levait
        `TypeError: 'int' object is not subscriptable`."""
        blob = {"created": CONFIG["created"], "config": {"Labels": {
            "org.opencontainers.image.revision": 123456,
            "org.opencontainers.image.version": None,
        }}}
        lu = oci_registre.lire_image_publiee(
            self._faux(blob=_Reponse(200, blob)), IMG_BF)
        self.assertEqual(lu["revision"], "123456")
        self.assertEqual(lu["version"], "")
        self.assertEqual(lu["revision"][:12], "123456")

    def test_les_formes_hostiles_ne_sortent_que_par_image_illisible(self):
        """⚠️ Tout ce qui vient du JSON d'un tiers : types inattendus, `null`,
        objets là où on attend des listes. Aucune ne doit sortir autrement."""
        formes = [
            ("jeton non-objet", {"token": _Reponse(200, [1, 2, 3])}),
            ("jeton vide", {"token": _Reponse(200, {})}),
            ("jeton numerique", {"token": _Reponse(200, {"token": 42})}),
            ("jeton pas du JSON", {"token": _Reponse(200, brut=True)}),
            ("manifeste non-objet", {"manifeste": _Reponse(200, ["a"])}),
            ("plateformes non-liste",
             {"manifeste": _Reponse(200, {"manifests": {"a": 1}})}),
            ("plateforme non-objet",
             {"manifeste": _Reponse(200, {"manifests": ["x"]})}),
            ("platform non-objet",
             {"manifeste": _Reponse(200, {"manifests": [{"platform": "amd64"}]})}),
            ("digest numerique", {"manifeste": _Reponse(200, {"manifests": [
                {"digest": 7,
                 "platform": {"architecture": "amd64", "os": "linux"}}]})}),
            ("config absente", {"manifeste": _Reponse(200, {})}),
            ("config non-objet", {"manifeste": _Reponse(200, {"config": "sha256:x"})}),
            ("digest de config absent", {"manifeste": _Reponse(200, {"config": {}})}),
            ("blob non-objet", {"blob": _Reponse(200, [1])}),
            # ⚠️ Le `config` du BLOB, et non celui du manifeste : c'était la
            # dernière descente sans garde de type, et les dix-huit formes de
            # cette liste la rataient.
            ("config du blob non-objet",
             {"blob": _Reponse(200, {"created": CONFIG["created"],
                                     "config": "brrr"})}),
            ("config du blob numerique",
             {"blob": _Reponse(200, {"created": CONFIG["created"],
                                     "config": 7})}),
            ("blob pas du JSON", {"blob": _Reponse(200, brut=True)}),
            ("created null", {"blob": _Reponse(200, {"created": None, "config": {}})}),
            ("blob 500", {"blob": _Reponse(500)}),
            ("manifeste 404", {"manifeste": _Reponse(404)}),
            ("jeton 403", {"token": _Reponse(403)}),
        ]
        for nom, kw in formes:
            with self.subTest(forme=nom):
                try:
                    oci_registre.lire_image_publiee(self._faux(**kw), IMG_BF)
                except oci_registre.ImageIllisible:
                    pass
                except Exception as exc:  # noqa: BLE001 — c'est le défaut qu'on traque
                    self.fail("%s a levé %s au lieu d'ImageIllisible : %s"
                              % (nom, type(exc).__name__, exc))
                else:
                    self.fail("%s n'a rien levé" % nom)

    def test_des_etiquettes_absentes_ne_sont_pas_un_refus(self):
        """⚠️ Une image sans étiquette se lit quand même : c'est sa DATE qu'on
        juge. Refuser ici rendrait la sonde muette sur les images publiées avant
        que les recettes n'émettent `org.opencontainers.image.revision`."""
        blob = {"created": CONFIG["created"], "config": {"Labels": None}}
        lu = oci_registre.lire_image_publiee(
            self._faux(blob=_Reponse(200, blob)), IMG_BF)
        self.assertEqual(lu["revision"], "")
        self.assertIsInstance(lu["created"], datetime)

    def test_403_sur_le_jeton_dit_paquet_inconnu(self):
        """⚠️ GHCR refuse le JETON d'un paquet inconnu, il ne rend pas 404."""
        with self.assertRaises(oci_registre.ImageIllisible) as pris:
            oci_registre.lire_image_publiee(self._faux(token=_Reponse(403)), IMG_BF)
        self.assertIn("non-public", str(pris.exception))

    def test_index_sans_linux_amd64_refuse_au_lieu_de_deviner(self):
        arm = {"digest": "sha256:arm",
               "platform": {"architecture": "arm64", "os": "linux"}}
        faux = self._faux(manifeste=_Reponse(200, {"manifests": [arm]}))
        with self.assertRaises(oci_registre.ImageIllisible) as pris:
            oci_registre.lire_image_publiee(faux, IMG_BF)
        self.assertIn("linux/amd64", str(pris.exception))

    def test_les_references_refusees_sont_nommees(self):
        for mauvaise, attendu in [
            ("", "empty"),
            (None, "not a string"),
            (42, "not a string"),
            ("docker.io/library/alpine:3", "only ghcr.io"),
            ("ghcr.io/sansbarre", "unreadable"),
            ("ghcr.io/o/n@sha256:" + "0" * 64, "pinned"),
        ]:
            with self.subTest(reference=mauvaise):
                with self.assertRaises(oci_registre.ImageIllisible) as pris:
                    oci_registre.lire_image_publiee(self._faux(), mauvaise)
                self.assertIn(attendu, str(pris.exception))

    def test_une_image_sans_date_refuse(self):
        """Un horodatage supposé est ce qui reste vert et faux."""
        with self.assertRaises(oci_registre.ImageIllisible) as pris:
            oci_registre.lire_image_publiee(
                self._faux(blob=_Reponse(200, {"config": {}})), IMG_BF)
        self.assertIn("no build date", str(pris.exception))
