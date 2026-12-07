"""Réparation automatique : réassigner plutôt que crier.

Le cas qui a motivé la fonction n'est pas un départ d'employé, c'est l'uid 1
(``__system__``), archivé dans toute base Odoo alors que toutes les tâches planifiées
tournent sous lui : un générateur qui replie son assigné sur ``self.env.user`` pose son
rappel sur un compte que personne n'ouvrira jamais.

Deux essais gardent les cas limites : jamais un compte PORTAIL
(``mail.activity.write`` abonne l'assigné à l'enregistrement, hors de la garde d'avis),
et la réparation éprouvée sur un ``project.document``, un modèle réel plutôt qu'un
partner d'essai.
"""

from datetime import timedelta

from odoo import fields
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestReparationAuto(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.detecteur = cls.env.ref("bf_irregularity.detector_activity_inactive_user")
        Users = cls.env["res.users"]
        cls.vivant = Users.create({"name": "Humaine vivante",
                                   "login": "vivante.essai@essai.invalid"})
        cls.robot = Users.create({"name": "Robot",
                                  "login": "robot.essai@essai.invalid"})
        cls.dossier = cls.env["res.partner"].create({
            "name": "Dossier d'essai", "user_id": cls.vivant.id,
        })
        cls.todo = cls.env.ref("mail.mail_activity_data_todo")

    def _activite(self, assigne, dossier=None):
        """Une activité à échéance LOINTAINE, posée puis orphelinée.

        L'activité se crée tant que le compte est vivant, puis le compte s'archive :
        c'est l'ordre réel, et il évite de dépendre de ce que `create` accepte.
        """
        cible = dossier if dossier is not None else self.dossier
        activite = self.env["mail.activity"].create({
            "res_model_id": self.env["ir.model"]._get_id(cible._name),
            "res_id": cible.id,
            "activity_type_id": self.todo.id,
            "summary": "Rappel d'essai",
            "date_deadline": fields.Date.today() + timedelta(days=90),
            "user_id": assigne.id,
        })
        assigne.active = False
        return activite

    def _constat(self, activite):
        return self.env["bf.irregularity"].with_context(active_test=False).search([
            ("detector_id", "=", self.detecteur.id),
            ("key", "=", "mail.activity,%s" % activite.id),
        ])

    def test_la_reparation_reassigne_et_classe_le_constat_resolu(self):
        activite = self._activite(self.robot)
        self.detecteur.auto_repair = True

        self.detecteur._run()
        self.assertFalse(self.detecteur.last_error, self.detecteur.last_error)

        self.assertEqual(activite.user_id, self.vivant,
                         "l'activité devait passer au responsable vivant du dossier")
        constat = self._constat(activite)
        self.assertEqual(constat.state, "resolved",
                         "une réparation se classe résolue, pas ouverte")
        self.assertIn(self.vivant.name, constat.name,
                      "le constat résolu doit nommer la cible retenue")
        self.assertEqual(constat.owner_id, self.vivant)

    def test_sans_reparation_le_constat_reste_ouvert_et_rien_n_est_ecrit(self):
        activite = self._activite(self.robot)
        self.detecteur.auto_repair = False

        self.detecteur._run()
        self.assertFalse(self.detecteur.last_error, self.detecteur.last_error)

        self.assertEqual(activite.user_id, self.robot,
                         "détecteur sans réparation : il signale, il n'écrit pas")
        self.assertEqual(self._constat(activite).state, "open")

    def test_sans_aucun_responsable_vivant_le_constat_reste_ouvert(self):
        """Ce qu'on ne sait pas réparer se signale encore : pas de cible inventée."""
        repli = self.env["res.users"].create({
            "name": "Repli archivé", "login": "repli.essai@essai.invalid"})
        dossier = self.env["res.partner"].create({
            "name": "Dossier sans vivant", "user_id": self.robot.id})
        activite = self._activite(self.robot, dossier=dossier)
        repli.active = False
        self.detecteur.write({"auto_repair": True, "default_owner_id": repli.id})

        self.detecteur._run()
        self.assertFalse(self.detecteur.last_error, self.detecteur.last_error)

        self.assertEqual(activite.user_id, self.robot)
        self.assertEqual(self._constat(activite).state, "open")

    def test_la_reparation_n_envoie_aucun_avis(self):
        """Une passe de réparation ne notifie pas : le constat résolu porte la trace.

        ``mail.activity.write`` appelle ``action_notify()`` dès que ``user_id`` change,
        et un avis par constat réparé ferait d'un ménage un envoi en masse.
        """
        activite = self._activite(self.robot)
        self.detecteur.auto_repair = True
        avant = self.env["mail.message"].search_count([
            ("model", "=", "res.partner"), ("res_id", "=", self.dossier.id)])

        self.detecteur._run()
        self.assertFalse(self.detecteur.last_error, self.detecteur.last_error)

        apres = self.env["mail.message"].search_count([
            ("model", "=", "res.partner"), ("res_id", "=", self.dossier.id)])
        self.assertEqual(apres, avant, "la réparation a posté un message")

    def test_jamais_un_compte_portail_et_le_client_ne_devient_pas_abonne(self):
        """🔴 Jamais un compte portail du client.

        ``res.partner.user_ids`` rend les comptes PORTAIL du client. Les désigner
        serait déjà faux, mais le prix réel est ailleurs : ``mail.activity.write``
        abonne le nouvel assigné à l'enregistrement, et cet abonnement est HORS de la
        garde ``mail_activity_quick_update``. Le client recevrait les notes publiques
        suivantes d'un dossier interne.
        """
        # Le partner n'a PAS de vendeur (le cas de la plupart des comptes portail) :
        # sans la garde, la sonde descend sur `user_ids`, donc sur le client.
        client = self.env["res.partner"].create({
            "name": "Client portail", "user_id": False,
        })
        portail = self.env["res.users"].create({
            "name": "Compte client",
            "login": "client.essai@essai.invalid",
            "partner_id": client.id,
            "groups_id": [(6, 0, [self.env.ref("base.group_portal").id])],
        })
        self.assertTrue(portail.share, "le compte d'essai doit être un compte portail")
        self.assertIn(portail, client.user_ids, "la sonde doit avoir ce candidat devant elle")
        activite = self._activite(self.robot, dossier=client)
        self.detecteur.auto_repair = True

        self.detecteur._run()
        self.assertFalse(self.detecteur.last_error, self.detecteur.last_error)

        self.assertNotEqual(activite.user_id, portail,
                            "un compte portail ne reçoit jamais le rappel")
        self.assertEqual(activite.user_id, self.detecteur.default_owner_id,
                         "faute d'interne au dossier, le repli du détecteur hérite")
        self.assertNotIn(client, client.message_follower_ids.mapped("partner_id"),
                         "le client est devenu abonné par la réassignation")

    def test_la_reparation_sur_un_document_de_projet(self):
        """Un modèle réel, et non un partner d'essai."""
        if "project.document" not in self.env:
            self.skipTest("project_knowledge_matrix n'est pas installé")
        type_doc = self.env["project.document.type"].create({
            "name": "Type", "code": "TESSAI"})
        doc = self.env["project.document"].create({
            "name": "Document d'essai", "code": "DOC-ESSAI",
            "type_id": type_doc.id, "state": "active",
            "owner_id": False, "author_id": self.robot.id,
        })
        activite = self._activite(self.robot, dossier=doc)
        self.detecteur.auto_repair = True

        self.detecteur._run()
        self.assertFalse(self.detecteur.last_error, self.detecteur.last_error)

        self.assertEqual(activite.user_id, self.detecteur.default_owner_id,
                         "l'auteur archivé étant le seul candidat, le repli hérite")
        self.assertEqual(self._constat(activite).state, "resolved")

    # ------------------------------------------ comptes de service

    def test_la_liste_des_comptes_de_service_est_livree_non_vide(self):
        """Le paramètre livré existe : sans lui, la garde ne garde rien, en silence.

        ⚠️ On juge qu'il est POSÉ, pas son contenu : l'exploitant le modifie sans
        pose, et un essai qui exigerait des logins précis tomberait à sa première
        correction.
        """
        valeur = self.env["ir.config_parameter"].sudo().get_param(
            "bf_irregularity.service_account_logins")
        self.assertTrue(valeur, "la liste des comptes de service n'est pas livrée")
        self.assertTrue(
            self.env["bf.irregularity.detector"]._service_account_logins(),
            "la liste livrée se lit vide : la garde ne garderait rien")

    def test_un_compte_de_service_ne_recoit_jamais_le_rappel(self):
        """🔴 Un robot est vivant, interne et non portail : rien ne l'écartait.

        Une tâche créée par une intégration a souvent ce compte comme SEUL
        assigné. Réassigner là perd le rappel exactement
        comme avant, abonne le robot à la tâche, et sort le constat du digest par deux
        chemins : classé résolu, et `owner_id` = le robot.
        """
        robot_de_service = self.env["res.users"].create({
            "name": "API d'essai", "login": "api-essai.essai@essai.invalid"})
        self.assertTrue(robot_de_service.active, "le robot d'essai doit être vivant")
        self.assertFalse(robot_de_service.share, "le robot d'essai est interne")
        self.env["ir.config_parameter"].sudo().set_param(
            "bf_irregularity.service_account_logins", robot_de_service.login)
        dossier = self.env["res.partner"].create({
            "name": "Dossier au robot", "user_id": robot_de_service.id})
        activite = self._activite(self.robot, dossier=dossier)
        self.detecteur.auto_repair = True
        # ⚠️ Les abonnés se mesurent en DELTA : `mail_autosubscribe` abonne déjà le
        # vendeur du partner à sa création, donc « le robot n'est pas abonné »
        # échouerait sur un abonnement que la réparation n'a pas posé. Et un « rien n'a
        # changé » serait faux dans l'autre sens : réassigner à un collègue vivant
        # l'abonne, et c'est voulu. Ce qu'on refuse, c'est que le ROBOT s'y ajoute.
        abonnes_avant = dossier.message_follower_ids.mapped("partner_id")

        self.detecteur._run()
        self.assertFalse(self.detecteur.last_error, self.detecteur.last_error)

        self.assertNotEqual(
            activite.user_id, robot_de_service,
            "le rappel est allé au compte de service : il est aussi perdu qu'avant")
        self.assertEqual(
            activite.user_id, self.detecteur.default_owner_id,
            "faute d'humain au dossier, le repli du détecteur hérite")
        dossier.invalidate_recordset()
        ajoutes = dossier.message_follower_ids.mapped("partner_id") - abonnes_avant
        self.assertNotIn(
            robot_de_service.partner_id, ajoutes,
            "la réparation a abonné le compte de service au dossier")
        constat = self._constat(activite)
        self.assertNotEqual(
            constat.owner_id, robot_de_service,
            "le constat a pris le robot comme propriétaire")

    def test_un_constat_muet_ne_se_repare_pas_et_ne_se_reecrit_pas(self):
        """🔴 La réparation ne lisait jamais l'état du constat existant.

        ``_trace_repairs`` écrit ``state: resolved`` AVEC ``mute_until: False`` : une
        passe passait donc par-dessus un « muet 30 jours » posé à la main, faisait ce
        que l'opérateur avait décidé de laisser, et effaçait la décision sans trace.
        Porte à sens unique dès que ``auto_repair`` est allumé.
        """
        activite = self._activite(self.robot)
        # Le constat naît d'abord, sans réparation : c'est l'ordre réel, l'opérateur
        # ne met en muet que ce qu'il a vu dans le digest.
        self.detecteur.auto_repair = False
        self.detecteur._run()
        constat = self._constat(activite)
        self.assertEqual(constat.state, "open")
        constat.action_mute()
        echeance_du_muet = constat.mute_until
        self.assertTrue(
            echeance_du_muet > fields.Date.context_today(constat),
            "le muet d'essai doit être encore valide")
        libelle = constat.name

        self.detecteur.auto_repair = True
        self.detecteur._run()
        self.assertFalse(self.detecteur.last_error, self.detecteur.last_error)

        # 🔴 Relecture d'un recordset déjà lu : sans vider le cache, l'essai
        # pourrait rendre l'ANCIENNE valeur et passer sans rien mesurer.
        activite.invalidate_recordset()
        constat.invalidate_recordset()
        self.assertEqual(
            activite.user_id, self.robot,
            "la réparation a traversé le muet et réassigné quand même")
        self.assertEqual(
            constat.state, "muted", "le muet de l'opérateur a été écrasé")
        self.assertEqual(
            constat.mute_until, echeance_du_muet,
            "la date du muet a été effacée ou redécalée")
        self.assertEqual(
            constat.name, libelle,
            "le libellé porte une réparation qui n'a pas eu lieu")

    def test_un_muet_perime_se_repare_comme_les_autres(self):
        """⚠️ Le témoin de la garde précédente : un muet ÉCHU n'est plus un muet.

        Sans lui, « écarter les muets » pourrait geler un constat pour toujours, et
        l'essai d'à côté passerait quand même. Même lecture que ``_sync``.
        """
        activite = self._activite(self.robot)
        self.detecteur.auto_repair = False
        self.detecteur._run()
        constat = self._constat(activite)
        constat.action_mute()
        constat.mute_until = fields.Date.context_today(constat) - timedelta(days=1)

        self.detecteur.auto_repair = True
        self.detecteur._run()
        self.assertFalse(self.detecteur.last_error, self.detecteur.last_error)

        self.assertEqual(activite.user_id, self.vivant)
        self.assertEqual(self._constat(activite).state, "resolved")
