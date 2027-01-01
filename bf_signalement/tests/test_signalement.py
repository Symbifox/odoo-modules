# -*- coding: utf-8 -*-
from datetime import date

from dateutil.relativedelta import relativedelta

from odoo import SUPERUSER_ID
from odoo.addons.mail.tests.common import MockEmail, mail_new_test_user
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import TransactionCase, tagged

FAITS = "Le gestionnaire crie sur Zoé en réunion, trois fois ce mois-ci."


@tagged("post_install", "-at_install")
class TestSignalement(TransactionCase, MockEmail):
    """Chaque rôle, tel qu'il est : la personne qui signale, la réception, la
    personne visée, un autre employé, l'administration. Jamais en `sudo()` pour
    mesurer un accès (le cache réchauffé en sudo ment sur les droits)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.societe = cls.env["res.company"].create({
            "name": "Boréal essais", "email": "info@boreal.example"})
        cls.autre_societe = cls.env["res.company"].create({
            "name": "Ailleurs essais", "email": "info@ailleurs.example"})
        groupes_user = "base.group_user"
        groupes_reception = "base.group_user,bf_signalement.group_signalement_reception"

        def usager(login, groupes, societe=None):
            societe = societe or cls.societe
            return mail_new_test_user(
                cls.env, login=login, groups=groupes, name=login.capitalize(),
                email=f"{login}@boreal.example", company_id=societe.id,
                company_ids=[(6, 0, [societe.id])], notification_type="email")

        cls.auteur = usager("alix", groupes_user)
        cls.autre = usager("bruno", groupes_user)
        cls.reception = usager("carmen", groupes_reception)
        cls.cible = usager("denis", groupes_reception)
        cls.admin = usager("eve", "base.group_user,base.group_system")
        cls.reception_ailleurs = usager("fanny", groupes_reception, cls.autre_societe)
        # La réception d'une société est SA liste (le groupe seul ne suffit pas).
        cls.societe.bf_signalement_reception_ids = [(6, 0, [cls.reception.id, cls.cible.id])]
        cls.autre_societe.bf_signalement_reception_ids = [(6, 0, [cls.reception_ailleurs.id])]
        Employe = cls.env["hr.employee"]
        cls.emp_cible = Employe.create({"name": "Denis", "user_id": cls.cible.id,
                                        "company_id": cls.societe.id})
        cls.emp_ailleurs = Employe.create({"name": "Gaston ailleurs",
                                           "company_id": cls.autre_societe.id})

    # ------------------------------------------------------------------

    def _signaler(self, user=None, **valeurs):
        user = user or self.auteur
        vals = {"identite": "nomme", "nature": "harcelement", "faits": FAITS}
        vals.update(valeurs)
        assistant = self.env["bf.signalement.assistant"].with_user(user).create(vals)
        action = assistant.action_envoyer()
        recu = self.env["bf.signalement.recu"].with_user(user).browse(action["res_id"])
        dossier = self.env["bf.signalement"].sudo().search([("recu_id", "=", recu.id)])
        return dossier, recu

    def _courriels(self, destinataire):
        """Les courriels créés pour `destinataire`, partis ou encore en file."""
        trouves = []
        for mail in self._new_mails.exists():
            adresses = mail.recipient_ids.mapped("email") + [mail.email_to or ""]
            if any(destinataire in (a or "") for a in adresses):
                trouves.append({"body": mail.body_html or "", "email_from": mail.email_from})
        for envoi in self._mails:
            if any(destinataire in a for a in envoi["email_to"]):
                trouves.append(envoi)
        return trouves

    def _corps(self, destinataire):
        return " ".join(str(m["body"]) for m in self._courriels(destinataire))

    # ------------------------------------------------------------------
    # Envoi et lecture
    # ------------------------------------------------------------------

    def test_envoi_cree_le_dossier_et_l_accuse(self):
        with self.mock_mail_gateway(mail_unlink_sent=True):
            dossier, recu = self._signaler()
        self.assertEqual(dossier.auteur_id, self.auteur)
        self.assertEqual(dossier.company_id, self.societe)
        self.assertEqual(recu.user_id, self.auteur)
        self.assertEqual(recu.state, "recu")
        self.assertEqual(recu.faits, FAITS)
        self.assertFalse(self.env["bf.signalement.assistant"].sudo().search(
            [("create_uid", "=", self.auteur.id)]), "l'assistant s'efface après l'envoi")

    def test_la_personne_qui_signale_ne_lit_pas_son_dossier(self):
        dossier, _recu = self._signaler()
        Dossier = self.env["bf.signalement"].with_user(self.auteur)
        with self.assertRaises(AccessError):
            Dossier.browse(dossier.id).read(["faits"])
        with self.assertRaises(AccessError):
            Dossier.search([])

    def test_rien_n_est_cree_sous_l_uid_de_qui_signale(self):
        """`sudo()` garde l'uid : le dossier, ses messages et activités seraient à elle."""
        dossier, _recu = self._signaler()
        self.assertEqual(dossier.create_uid.id, SUPERUSER_ID)
        self.assertFalse(dossier.activity_ids.filtered(lambda a: a.create_uid == self.auteur))
        self.assertFalse(self.env["mail.message"].sudo().search([
            ("create_uid", "=", self.auteur.id),
            ("create_date", ">=", dossier.create_date)]))
        self.assertFalse(self.env["mail.message"].with_user(self.auteur).search(
            [("model", "=", "bf.signalement")]))

    def test_aucun_courriel_ne_s_attache_au_dossier(self):
        """Un courriel rattaché au dossier se lirait par ses destinataires, et resterait au fil."""
        with self.mock_mail_gateway(mail_unlink_sent=True):
            dossier, _recu = self._signaler()
        self.assertTrue(self._new_mails, "l'essai ne mesure rien sans courriel")
        self.assertFalse(self._new_mails.filtered(lambda m: m.model or m.res_id))
        self.assertFalse(self.env["mail.message"].sudo().search([
            ("model", "=", "bf.signalement"), ("res_id", "=", dossier.id),
            ("message_type", "in", ("email", "email_outgoing"))]))

    def test_l_accuse_ne_se_modifie_pas(self):
        _dossier, recu = self._signaler()
        with self.assertRaises(AccessError):
            recu.write({"state": "clos", "mot_de_cloture": "inventé"})

    def test_la_reception_lit_le_dossier(self):
        dossier, _recu = self._signaler()
        lu = self.env["bf.signalement"].with_user(self.reception).browse(dossier.id)
        self.assertEqual(lu.faits, FAITS)
        self.assertEqual(lu.auteur_id, self.auteur)

    def test_un_autre_employe_ne_lit_rien(self):
        dossier, recu = self._signaler()
        with self.assertRaises(AccessError):
            self.env["bf.signalement"].with_user(self.autre).browse(dossier.id).read(["faits"])
        self.assertFalse(self.env["bf.signalement.recu"].with_user(self.autre).search(
            [("id", "=", recu.id)]))

    def test_la_reception_ne_lit_pas_l_accuse(self):
        _dossier, recu = self._signaler()
        self.assertFalse(self.env["bf.signalement.recu"].with_user(self.reception).search(
            [("id", "=", recu.id)]))

    def test_la_reception_d_une_autre_societe_ne_lit_rien(self):
        dossier, _recu = self._signaler()
        self.assertFalse(self.env["bf.signalement"].with_user(self.reception_ailleurs).search(
            [("id", "=", dossier.id)]))
        self.assertNotIn(self.reception_ailleurs, dossier.activity_ids.user_id)

    # ------------------------------------------------------------------
    # La personne visée
    # ------------------------------------------------------------------

    def test_la_personne_visee_ne_recoit_ni_ne_lit(self):
        with self.mock_mail_gateway(mail_unlink_sent=True):
            dossier, _recu = self._signaler(personne_visee_id=self.emp_cible.id)
        self.assertEqual(dossier.personne_visee_user_id, self.cible)
        self.assertEqual(dossier.activity_ids.user_id, self.reception)
        self.assertFalse(self._corps(self.cible.email), "aucun courriel à la personne visée")
        self.assertFalse(self.env["bf.signalement"].with_user(self.cible).search(
            [("id", "=", dossier.id)]))

    def test_la_personne_visee_est_figee(self):
        dossier, _recu = self._signaler(personne_visee_id=self.emp_cible.id)
        self.emp_cible.user_id = self.autre
        self.assertEqual(dossier.personne_visee_user_id, self.cible)
        self.assertFalse(self.env["bf.signalement"].with_user(self.cible).search(
            [("id", "=", dossier.id)]))

    def test_une_fiche_qui_recoit_un_compte_ensuite_reste_ecartee(self):
        sans_compte = self.env["hr.employee"].create({"name": "Irène", "company_id": self.societe.id})
        dossier, _recu = self._signaler(personne_visee_id=sans_compte.id)
        self.assertFalse(dossier.personne_visee_user_id)
        nouvelle = mail_new_test_user(
            self.env, login="irene", name="Irène", email="irene@boreal.example",
            groups="base.group_user,bf_signalement.group_signalement_reception",
            company_id=self.societe.id, company_ids=[(6, 0, [self.societe.id])])
        self.societe.bf_signalement_reception_ids = [(4, nouvelle.id)]
        sans_compte.user_id = nouvelle
        self.assertFalse(self.env["bf.signalement"].with_user(nouvelle).search(
            [("id", "=", dossier.id)]))
        self.assertNotIn(nouvelle, dossier._reception())

    def test_la_personne_visee_ne_s_efface_pas_du_dossier(self):
        dossier, _recu = self._signaler(personne_visee_id=self.emp_cible.id)
        self.assertEqual(dossier.personne_visee_nom, "Denis")
        with self.assertRaises(Exception):
            with self.env.cr.savepoint():
                self.emp_cible.unlink()
        self.emp_cible.name = "Denis renommé"
        self.assertEqual(dossier.personne_visee_nom, "Denis")

    def test_le_nom_d_une_personne_illisible_ne_sort_pas_par_onchange(self):
        Assistant = self.env["bf.signalement.assistant"].with_user(self.auteur)
        res = Assistant.onchange(
            {"personne_visee_id": self.emp_ailleurs.id}, [],
            {"personne_visee_id": {"fields": {"display_name": {}}}})
        self.assertNotIn("Gaston", str(res))

    def test_qui_signale_en_reception_ne_lit_pas_son_dossier(self):
        dossier, _recu = self._signaler(user=self.cible)
        self.assertFalse(self.env["bf.signalement"].with_user(self.cible).search(
            [("id", "=", dossier.id)]))
        self.assertNotIn(self.cible, dossier.activity_ids.user_id)

    def test_une_personne_d_une_autre_societe_ne_se_nomme_pas(self):
        """Le nom d'un many2one se lit en superutilisateur : il se vérifie ici."""
        Assistant = self.env["bf.signalement.assistant"].with_user(self.auteur)
        defauts = Assistant.with_context(
            default_personne_visee_id=self.emp_ailleurs.id).default_get(["personne_visee_id"])
        self.assertNotIn("personne_visee_id", defauts)
        with self.assertRaises(AccessError):
            Assistant.create({"identite": "nomme", "nature": "autre", "faits": "x",
                              "personne_visee_id": self.emp_ailleurs.id})

    def test_l_assistant_d_autrui_ne_se_lit_pas(self):
        assistant = self.env["bf.signalement.assistant"].with_user(self.auteur).create(
            {"identite": "nomme", "nature": "autre", "faits": FAITS})
        self.assertFalse(self.env["bf.signalement.assistant"].with_user(self.autre).search(
            [("id", "=", assistant.id)]))

    # ------------------------------------------------------------------
    # Courriels
    # ------------------------------------------------------------------

    # ------------------------------------------------------------------
    # Les chemins réels du chatter (`sudo()`)
    # ------------------------------------------------------------------

    def _chatter(self, dossier, user, **kwargs):
        """Comme `/mail/message/post` : `thread.sudo().message_post(...)` sous l'usager."""
        kwargs.setdefault("message_type", "comment")
        kwargs.setdefault("subtype_xmlid", "mail.mt_note")
        return self.env["bf.signalement"].with_user(user).browse(dossier.id).sudo().message_post(
            body="Note de la réception.", **kwargs)

    def test_le_chatter_ne_mentionne_pas_la_personne_visee(self):
        dossier, _recu = self._signaler(personne_visee_id=self.emp_cible.id)
        for intrus in (self.cible, self.auteur, self.autre):
            with self.assertRaises(AccessError):
                self._chatter(dossier, self.reception, partner_ids=intrus.partner_id.ids)
            with self.assertRaises(AccessError):
                self._chatter(dossier, self.reception, subtype_xmlid="mail.mt_comment",
                              partner_ids=intrus.partner_id.ids)

    def test_modifier_une_note_n_y_ajoute_pas_la_personne_visee(self):
        dossier, _recu = self._signaler(personne_visee_id=self.emp_cible.id)
        note = self._chatter(dossier, self.reception)
        with self.assertRaises(AccessError):
            note.sudo().write({"partner_ids": [(4, self.cible.partner_id.id)]})
        with self.assertRaises(AccessError):
            note.sudo().write({"partner_ids": [(6, 0, self.cible.partner_id.ids)]})

    def test_un_cc_ne_passe_pas_la_garde(self):
        """`mail_composer_cc_bcc`, s'il est installé, ajoute des destinataires hors `partner_ids`."""
        if "recipient_cc_ids" not in self.env["mail.message"]._fields:
            self.skipTest("mail_composer_cc_bcc absent")
        dossier, _recu = self._signaler(personne_visee_id=self.emp_cible.id)
        for champ in ("recipient_cc_ids", "recipient_bcc_ids"):
            with self.assertRaises(AccessError):
                self.env["mail.message"].sudo().create({
                    "model": "bf.signalement", "res_id": dossier.id, "body": "x",
                    "message_type": "comment", champ: [(4, self.cible.partner_id.id)]})

    def test_une_note_n_abonne_personne(self):
        dossier, _recu = self._signaler()
        self._chatter(dossier, self.reception)
        self._chatter(dossier, self.reception, subtype_xmlid="mail.mt_comment")
        self.assertTrue(dossier.message_ids.filtered(lambda m: m.author_id == self.reception.partner_id))
        self.assertFalse(self.env["mail.followers"].sudo().search(
            [("res_model", "=", "bf.signalement")]))

    def test_la_reception_est_avisee_dans_odoo_jamais_par_courriel(self):
        dossier, _recu = self._signaler()
        with self.mock_mail_gateway(mail_unlink_sent=False):
            message = self.env["bf.signalement"].sudo().browse(dossier.id).message_post(
                body="Pour la réception.", message_type="comment",
                subtype_xmlid="mail.mt_comment", partner_ids=self.reception.partner_id.ids)
            # Avec `mail_post_defer`, Odoo diffère toute notification de 30 secondes :
            # elle part de `mail.message.schedule`, qui recalcule les destinataires.
            if "mail.message.schedule" in self.env:
                self.env["mail.message.schedule"].sudo().search(
                    [("mail_message_id", "=", message.id)])._send_notifications()
        notifs = self.env["mail.notification"].sudo().search([("mail_message_id", "=", message.id)])
        self.assertEqual(notifs.res_partner_id, self.reception.partner_id)
        self.assertEqual(set(notifs.mapped("notification_type")), {"inbox"})
        self.assertFalse(self._courriels(self.reception.email))

    def test_un_recours_change_apres_l_envoi_n_atteint_pas_le_dossier(self):
        with self.mock_mail_gateway(mail_unlink_sent=True):
            dossier, _recu = self._signaler(user=self.reception,
                                            personne_visee_id=self.emp_cible.id)
        self.assertTrue(dossier.sans_destinataire)
        self.societe.bf_signalement_recours_email = "denis.perso@ailleurs.example"
        with self.mock_mail_gateway(mail_unlink_sent=True):
            self.env["bf.signalement"]._cron_reacheminer()
        self.assertFalse(dossier.recours_externe)
        self.assertNotIn("Le gestionnaire crie", self._corps("denis.perso@ailleurs.example"))

    def test_le_recours_n_est_jamais_une_personne_en_cause(self):
        for adresse in (" Denis@Boreal.example ", "carmen@boreal.example"):
            self.societe.bf_signalement_recours_email = adresse
            with self.mock_mail_gateway(mail_unlink_sent=True):
                dossier, _recu = self._signaler(user=self.reception,
                                                personne_visee_id=self.emp_cible.id)
            self.assertFalse(dossier.recours_externe, adresse)
            self.assertTrue(dossier.sans_destinataire, adresse)
            self.assertNotIn("Le gestionnaire crie", self._corps(adresse.strip().lower()))

    def test_un_cc_ajoute_au_gabarit_ne_part_pas(self):
        gabarit = self.env.ref("bf_signalement.mail_template_signalement_recours")
        gabarit.email_cc = "espion@ailleurs.example"
        self.societe.bf_signalement_recours_email = "rh@externe.example"
        with self.mock_mail_gateway(mail_unlink_sent=True):
            dossier, _recu = self._signaler(user=self.reception,
                                            personne_visee_id=self.emp_cible.id)
        self.assertTrue(dossier.recours_externe)
        self.assertTrue(self._courriels("rh@externe.example"))
        self.assertFalse(self._courriels("espion@ailleurs.example"))
        for envoi in self._mails:
            self.assertNotIn("espion", " ".join(envoi.get("email_cc") or []))

    def test_une_activite_ne_se_deplace_pas_sur_le_dossier(self):
        # Le dossier prend LE MÊME numéro qu'un partenaire neuf (séquence avancée,
        # jamais reculée), puis Denis déplace son activité du partenaire au dossier
        # en n'écrivant QUE `res_model_id`.
        self.env.cr.execute("SELECT greatest((SELECT last_value FROM bf_signalement_id_seq),"
                            " (SELECT last_value FROM res_partner_id_seq)) + 1")
        numero = self.env.cr.fetchone()[0]
        self.env.cr.execute("SELECT setval('res_partner_id_seq', %s)", [numero - 1])
        voisin = self.env["res.partner"].create({"name": "Voisin"})
        self.assertEqual(voisin.id, numero)
        self.env.cr.execute("SELECT setval('bf_signalement_id_seq', %s)", [numero - 1])
        dossier, _recu = self._signaler(personne_visee_id=self.emp_cible.id)
        self.assertEqual(dossier.id, voisin.id)
        activite = self.env["mail.activity"].sudo().with_context(
            mail_activity_quick_update=True).create({
            "res_model_id": self.env["ir.model"]._get_id("res.partner"),
            "res_id": voisin.id, "user_id": self.cible.id,
            "activity_type_id": self.env.ref("mail.mail_activity_data_todo").id})
        with self.assertRaises(AccessError):
            activite.with_user(self.cible).write(
                {"res_model_id": self.env["ir.model"]._get_id("bf.signalement")})

    def test_une_fiche_archivee_ne_rend_pas_le_dossier(self):
        sans_compte = self.env["hr.employee"].create({"name": "Irène", "company_id": self.societe.id})
        dossier, _recu = self._signaler(personne_visee_id=sans_compte.id)
        nouvelle = mail_new_test_user(
            self.env, login="irene2", name="Irène", email="irene2@boreal.example",
            groups="base.group_user,bf_signalement.group_signalement_reception",
            company_id=self.societe.id, company_ids=[(6, 0, [self.societe.id])])
        self.societe.bf_signalement_reception_ids = [(4, nouvelle.id)]
        sans_compte.user_id = nouvelle
        sans_compte.active = False
        Dossier = self.env["bf.signalement"].with_user(nouvelle)
        self.assertFalse(Dossier.search([("id", "=", dossier.id)]))
        with self.assertRaises(AccessError):
            Dossier.browse(dossier.id).read(["faits"])

    def test_un_dossier_dont_la_reception_part_repart(self):
        with self.mock_mail_gateway(mail_unlink_sent=True):
            dossier, _recu = self._signaler()
        self.assertFalse(dossier.sans_destinataire)
        self.societe.bf_signalement_reception_ids = [(5, 0, 0)]
        with self.mock_mail_gateway(mail_unlink_sent=True):
            self.env["bf.signalement"]._cron_reacheminer()
        self.assertTrue(dossier.sans_destinataire)
        self.assertEqual(len(self._courriels(self.admin.email)), 1)

    # ------------------------------------------------------------------
    # La réception est une liste par société
    # ------------------------------------------------------------------

    def test_acceder_a_une_societe_ne_suffit_pas(self):
        """Carmen a accès aux deux sociétés, mais n'est de la réception que de Boréal."""
        self.reception.company_ids = [(4, self.autre_societe.id)]
        gilles = mail_new_test_user(
            self.env, login="gilles", name="Gilles", email="gilles@ailleurs.example",
            groups="base.group_user", company_id=self.autre_societe.id,
            company_ids=[(6, 0, [self.autre_societe.id])])
        with self.mock_mail_gateway(mail_unlink_sent=True):
            ailleurs, _recu = self._signaler(user=gilles)
        self.assertEqual(ailleurs.company_id, self.autre_societe)
        self.assertEqual(ailleurs._reception(), self.reception_ailleurs)
        self.assertNotIn(self.reception, ailleurs.activity_ids.user_id)
        self.assertFalse(self._courriels(self.reception.email))
        Dossier = self.env["bf.signalement"].with_user(self.reception).with_context(
            allowed_company_ids=[self.societe.id, self.autre_societe.id])
        self.assertFalse(Dossier.search([("id", "=", ailleurs.id)]))
        with self.assertRaises(AccessError):
            Dossier.browse(ailleurs.id).read(["faits"])

    def test_quitter_la_societe_fait_sortir_de_la_reception(self):
        """La liste vérifie la société à l'entrée seulement : un départ se fait
        sur la fiche de l'usager, sans repasser par la contrainte de la liste."""
        mona = mail_new_test_user(
            self.env, login="mona", name="Mona", email="mona@boreal.example",
            groups="base.group_user", company_id=self.societe.id,
            company_ids=[(6, 0, [self.societe.id, self.autre_societe.id])])
        self.societe.bf_signalement_reception_ids = [(4, mona.id)]
        mona.write({"company_id": self.autre_societe.id,
                    "company_ids": [(6, 0, [self.autre_societe.id])]})
        self.assertIn(mona, self.societe.bf_signalement_reception_ids)
        with self.mock_mail_gateway(mail_unlink_sent=True):
            dossier, _recu = self._signaler()
        self.assertNotIn(mona, dossier._reception())
        self.assertNotIn(mona, dossier.activity_ids.user_id)
        self.assertFalse(self._courriels("mona@boreal.example"))

    def test_le_groupe_sans_la_liste_ne_recoit_rien(self):
        hors_liste = mail_new_test_user(
            self.env, login="karim", name="Karim", email="karim@boreal.example",
            groups="base.group_user,bf_signalement.group_signalement_reception",
            company_id=self.societe.id, company_ids=[(6, 0, [self.societe.id])])
        with self.mock_mail_gateway(mail_unlink_sent=True):
            dossier, _recu = self._signaler()
        self.assertNotIn(hors_liste, dossier._reception())
        self.assertFalse(self._courriels("karim@boreal.example"))
        with self.assertRaises(AccessError):
            self.env["bf.signalement"].with_user(hors_liste).browse(dossier.id).read(["faits"])

    def test_entrer_a_la_liste_donne_le_groupe_et_se_dit(self):
        nouvelle = mail_new_test_user(
            self.env, login="lea", name="Léa", email="lea@boreal.example",
            groups="base.group_user", company_id=self.societe.id,
            company_ids=[(6, 0, [self.societe.id])])
        groupe = self.env.ref("bf_signalement.group_signalement_reception")
        self.assertNotIn(nouvelle, groupe.users)
        with self.mock_mail_gateway(mail_unlink_sent=True):
            self.societe.with_user(self.admin).sudo().bf_signalement_reception_ids = [
                (4, nouvelle.id)]
        self.assertIn(nouvelle, groupe.users)
        for adresse in (self.reception.email, self.cible.email, "lea@boreal.example"):
            self.assertIn("Léa", self._corps(adresse), adresse)

    def test_la_liste_n_accepte_que_le_personnel_de_la_societe(self):
        with self.assertRaises(ValidationError):
            self.societe.bf_signalement_reception_ids = [(4, self.reception_ailleurs.id)]

    def test_hors_reception_on_n_avise_pas_la_reception_depuis_le_dossier(self):
        """🔴 Odoo ne vérifie PAS le document d'un message `user_notification`
        (`message_notify`) : seule la garde du canal l'arrête."""
        dossier, _recu = self._signaler(personne_visee_id=self.emp_cible.id)
        for intrus in (self.auteur, self.autre, self.cible):
            with self.assertRaises(AccessError):
                self.env["bf.signalement"].with_user(intrus).browse(dossier.id).message_notify(
                    body="x", partner_ids=self.reception.partner_id.ids)

    def test_une_commande_qui_cree_un_destinataire_est_refusee(self):
        dossier, _recu = self._signaler(personne_visee_id=self.emp_cible.id)
        with self.assertRaises(AccessError):
            self.env["mail.message"].sudo().create({
                "model": "bf.signalement", "res_id": dossier.id, "body": "x",
                "message_type": "comment",
                "partner_ids": [(0, 0, {"name": "Nouveau", "email": "nouveau@ailleurs.example"})]})

    def test_le_dernier_filet_des_notifications(self):
        """Même si un destinataire hors réception entrait au message, il n'est pas avisé."""
        dossier, _recu = self._signaler(personne_visee_id=self.emp_cible.id)
        message = self._chatter(dossier, self.reception, subtype_xmlid="mail.mt_comment",
                                partner_ids=self.reception.partner_id.ids)
        self.env.cr.execute(
            "INSERT INTO mail_message_res_partner_rel (mail_message_id, res_partner_id) "
            "VALUES (%s, %s), (%s, %s)",
            [message.id, self.cible.partner_id.id, message.id, self.autre.partner_id.id])
        self.env.invalidate_all()
        self.assertIn(self.cible.partner_id, message.sudo().partner_ids)
        recus = self.env["bf.signalement"].sudo().browse(dossier.id)._notify_get_recipients(
            message.sudo(), {})
        avises = {r["id"] for r in recus}
        self.assertNotIn(self.cible.partner_id.id, avises)
        self.assertNotIn(self.autre.partner_id.id, avises)
        self.assertEqual({r["notif"] for r in recus} - {"inbox"}, set())

    def test_le_dossier_ignore_le_contexte_meme_appele_en_direct(self):
        """Le dossier se protège seul, sans compter sur l'assistant qui l'appelle."""
        mt = self.env.ref("mail.mt_comment") | self.env.ref("mail.mt_note")
        Dossier = self.env["bf.signalement"].with_user(SUPERUSER_ID).with_context(
            default_state="clos", default_mot_de_cloture="inventé",
            default_recours_externe=True,
            default_message_follower_ids=[{
                "partner_id": self.auteur.partner_id.id, "res_model": "bf.signalement",
                "subtype_ids": [(6, 0, mt.ids)]}])
        with self.mock_mail_gateway(mail_unlink_sent=True):
            dossier = Dossier.create({
                "auteur_id": self.auteur.id, "company_id": self.societe.id,
                "identite": "nomme", "nature": "autre", "faits": FAITS,
                # hors constat : ignorés
                "state": "clos", "mot_de_cloture": "forcé", "admin_avise": True,
                "recours_fige": "espion@ailleurs.example"})
        self.assertEqual(dossier.state, "recu")
        self.assertFalse(dossier.mot_de_cloture)
        self.assertFalse(dossier.recours_externe)
        self.assertFalse(dossier.message_follower_ids)
        self.assertNotEqual(dossier.recours_fige, "espion@ailleurs.example")

    def test_un_courriel_du_canal_ignore_le_contexte(self):
        dossier, _recu = self._signaler()
        with self.mock_mail_gateway(mail_unlink_sent=False):
            dossier.with_context(
                default_reply_to="espion@ailleurs.example",
                default_email_cc="espion@ailleurs.example",
            )._envoyer("bf_signalement.mail_template_signalement_recu", dossier,
                       destinataires=self.reception.partner_id)
        self.assertTrue(self._new_mails)
        for mail in self._new_mails.exists():
            self.assertNotIn("espion", mail.reply_to or "")
            self.assertNotIn("espion", mail.email_cc or "")

    def test_le_contexte_de_l_appel_ne_passe_pas_au_dossier(self):
        """🔴 Le contexte suit `with_user` : des `default_*` passés par RPC remplissaient
        le dossier en superutilisateur."""
        mt = self.env.ref("mail.mt_comment") | self.env.ref("mail.mt_note")
        contexte = {
            "default_message_follower_ids": [{
                "partner_id": self.auteur.partner_id.id, "res_model": "bf.signalement",
                "subtype_ids": [(6, 0, mt.ids)]}],
            "default_state": "clos",
            "default_mot_de_cloture": "inventé",
            "default_date_cloture": "2000-01-01",
            "default_recours_externe": True,
            "default_headers": repr({"Bcc": "espion@ailleurs.example"}),
            "default_reply_to": "espion@ailleurs.example",
        }
        assistant = self.env["bf.signalement.assistant"].with_user(self.auteur).with_context(
            contexte).create({"identite": "nomme", "nature": "autre", "faits": FAITS})
        with self.mock_mail_gateway(mail_unlink_sent=True):
            action = assistant.with_context(contexte).action_envoyer()
        dossier = self.env["bf.signalement"].sudo().search([("recu_id", "=", action["res_id"])])
        self.assertFalse(dossier.message_follower_ids)
        self.assertEqual(dossier.state, "recu")
        self.assertFalse(dossier.mot_de_cloture or dossier.date_cloture or dossier.recours_externe)
        for mail in self._new_mails.exists():
            self.assertNotIn("espion", mail.headers or "")
            self.assertNotIn("espion", mail.reply_to or "")

    def test_les_courriels_portent_les_en_tetes_du_canal(self):
        with self.mock_mail_gateway(mail_unlink_sent=True):
            self._signaler()
        self.assertTrue(self._new_mails)
        for mail in self._new_mails.exists():
            self.assertIn("X-BF-Sans-Suivi", mail.headers or "")
            self.assertIn("X-BF-Signalement", mail.headers or "")

    def test_aucun_releve_de_suivi_ne_survit(self):
        """Sur une base qui a `mail_tracking` : un relevé sans courriel se lit par tous."""
        if "mail.tracking.email" not in self.env:
            self.skipTest("mail_tracking absent")
        Releve = self.env["mail.tracking.email"].sudo()
        # Témoin : un courriel ordinaire laisse bien un relevé sur cette base.
        with self.mock_mail_gateway(mail_unlink_sent=True):
            self.env["mail.mail"].sudo().create({
                "subject": "Témoin", "body_html": "<p>x</p>",
                "email_to": "temoin@ailleurs.example"}).send()
        self.assertTrue(Releve.search([("recipient", "ilike", "temoin@ailleurs.example")]),
                        "témoin : mail_tracking ne crée aucun relevé, l'essai ne mesurerait rien")
        # Le recours (envoi immédiat), puis l'avis à la personne qui a signalé (en file).
        self.societe.bf_signalement_recours_email = "rh@externe.example"
        with self.mock_mail_gateway(mail_unlink_sent=True):
            dossier, _recu = self._signaler(user=self.reception,
                                            personne_visee_id=self.emp_cible.id)
            self.assertTrue(dossier.recours_externe)
        with self.mock_mail_gateway(mail_unlink_sent=True):
            dossier.write({"state": "en_cours"})
            file = self.env["mail.mail"].sudo().search([("id", "in", self._new_mails.ids)])
            self.assertTrue(file, "l'avis à la personne qui a signalé est en file")
            file.send()
        self.assertTrue(self._courriels(self.reception.email))
        self.assertFalse(Releve.search(["|", ("recipient", "ilike", "rh@externe.example"),
                                        ("recipient", "ilike", self.reception.email)]))

    def test_le_recours_ne_va_pas_dans_l_historique_courriel(self):
        """S'il est installé, `bf_email_management` recopie les envois dans l'historique de l'administration."""
        if "bf.email" not in self.env:
            self.skipTest("bf_email_management absent")
        self.societe.bf_signalement_recours_email = "rh@externe.example"
        with self.mock_mail_gateway(mail_unlink_sent=True):
            self._signaler(user=self.reception, personne_visee_id=self.emp_cible.id)
        self.assertFalse(self.env["bf.email"].sudo().search(
            [("body_html", "ilike", "Le gestionnaire crie")]))

    def test_repondre_au_recours_va_a_la_personne_qui_a_signale(self):
        self.societe.bf_signalement_recours_email = "rh@externe.example"
        with self.mock_mail_gateway(mail_unlink_sent=True):
            self._signaler(user=self.reception, personne_visee_id=self.emp_cible.id)
        envoi = [m for m in self._mails if "rh@externe.example" in " ".join(m["email_to"])]
        self.assertTrue(envoi)
        self.assertIn(self.reception.email, envoi[0]["reply_to"])

    def test_le_courriel_a_la_reception_ne_dit_rien(self):
        with self.mock_mail_gateway(mail_unlink_sent=True):
            self._signaler(identite="confidentiel")
        corps = self._corps(self.reception.email)
        self.assertTrue(corps)
        for indice in (FAITS, "Alix", "harass", "Harcèlement", "Confidential"):
            self.assertNotIn(indice, corps)
        envoi = self._courriels(self.reception.email)[0]
        self.assertIn("boreal.example", envoi["email_from"])
        self.assertNotIn("alix", envoi["email_from"])

    def test_recours_externe_quand_personne_d_autre(self):
        self.societe.bf_signalement_recours_email = "rh@externe.example"
        with self.mock_mail_gateway(mail_unlink_sent=True):
            dossier, recu = self._signaler(user=self.reception,
                                           personne_visee_id=self.emp_cible.id)
        self.assertTrue(dossier.recours_externe)
        self.assertFalse(dossier.sans_destinataire)
        self.assertTrue(recu.recours_externe)
        corps = self._corps("rh@externe.example")
        self.assertIn("Le gestionnaire crie", corps)
        self.assertFalse(self.env["mail.mail"].sudo().search(
            [("body_html", "ilike", "Le gestionnaire crie")]),
            "le courriel du recours ne reste pas dans la file")

    def test_recours_en_echec_jete_le_courriel(self):
        self.societe.bf_signalement_recours_email = "pas-une-adresse"
        with self.mock_mail_gateway(mail_unlink_sent=True):
            dossier, recu = self._signaler(user=self.reception,
                                           personne_visee_id=self.emp_cible.id)
        self.assertTrue(dossier.recours_echec)
        self.assertTrue(dossier.sans_destinataire)
        self.assertTrue(recu.sans_destinataire)
        self.assertFalse(self.env["mail.mail"].sudo().search(
            [("body_html", "ilike", "Le gestionnaire crie")]))

    def test_sans_destinataire_avise_l_administration_sans_rien_dire(self):
        with self.mock_mail_gateway(mail_unlink_sent=True):
            dossier, recu = self._signaler(user=self.reception,
                                           personne_visee_id=self.emp_cible.id)
        self.assertTrue(dossier.sans_destinataire)
        self.assertTrue(recu.sans_destinataire)
        self.assertIn("CNESST", recu.acheminement)
        corps = self._corps(self.admin.email)
        self.assertTrue(corps)
        self.assertNotIn("Le gestionnaire crie", corps)
        self.assertNotIn("Carmen", corps)
        self.assertNotIn("Denis", corps)
        with self.assertRaises(AccessError):
            self.env["bf.signalement"].with_user(self.admin).browse(dossier.id).read(["faits"])

    def test_l_administration_n_est_avisee_qu_une_fois(self):
        with self.mock_mail_gateway(mail_unlink_sent=True):
            dossier, _recu = self._signaler(user=self.reception,
                                            personne_visee_id=self.emp_cible.id)
            self.env["bf.signalement"]._cron_reacheminer()
            self.env["bf.signalement"]._cron_reacheminer()
        self.assertTrue(dossier.sans_destinataire)
        self.assertEqual(len(self._courriels(self.admin.email)), 1)

    def test_le_dossier_repart_des_qu_on_designe(self):
        dossier, recu = self._signaler(user=self.reception,
                                       personne_visee_id=self.emp_cible.id)
        self.assertTrue(dossier.sans_destinataire)
        nouvelle = mail_new_test_user(
            self.env, login="helene", name="Hélène", email="helene@boreal.example",
            groups="base.group_user,bf_signalement.group_signalement_reception",
            company_id=self.societe.id, company_ids=[(6, 0, [self.societe.id])])
        self.societe.bf_signalement_reception_ids = [(4, nouvelle.id)]
        self.env["bf.signalement"]._cron_reacheminer()
        self.assertFalse(dossier.sans_destinataire)
        self.assertFalse(recu.sans_destinataire)
        self.assertIn(nouvelle, dossier.activity_ids.user_id)

    # ------------------------------------------------------------------
    # Traitement et suivi
    # ------------------------------------------------------------------

    def test_le_constat_ne_se_reecrit_pas(self):
        dossier, _recu = self._signaler()
        lu = self.env["bf.signalement"].with_user(self.reception).browse(dossier.id)
        for champ, valeur in (("faits", "autre chose"), ("auteur_id", self.autre.id),
                              ("personne_visee_user_id", self.reception.id),
                              ("identite", "nomme"), ("levee_consentie", True)):
            with self.assertRaises(AccessError):
                lu.write({champ: valeur})

    def test_la_reception_ne_fabrique_pas_de_dossier(self):
        with self.assertRaises(AccessError):
            self.env["bf.signalement"].with_user(self.reception).create(
                {"auteur_id": self.autre.id, "nature": "autre", "faits": "x"})

    def test_cloture_exige_le_mot_et_le_rend_a_l_accuse(self):
        dossier, recu = self._signaler()
        lu = self.env["bf.signalement"].with_user(self.reception).browse(dossier.id)
        lu.action_prendre_en_charge()
        self.assertEqual(recu.state, "en_cours")
        lu.mot_de_cloture = "Nous avons rencontré les personnes ; des mesures sont prises."
        self.assertFalse(recu.mot_de_cloture, "le mot ne paraît qu'à la clôture")
        lu.mot_de_cloture = False
        with self.assertRaises(ValidationError):
            lu.action_clore()
        lu.mot_de_cloture = "Des mesures sont prises."
        with self.mock_mail_gateway(mail_unlink_sent=True):
            lu.action_clore()
        self.assertEqual(recu.state, "clos")
        self.assertEqual(recu.mot_de_cloture, "Des mesures sont prises.")
        self.assertEqual(dossier.date_cloture, date.today())
        corps = self._corps(self.auteur.email)
        self.assertTrue(corps, "la personne qui a signalé est avisée")
        self.assertNotIn("Des mesures sont prises", corps)
        # 🔴 L'avis part sur un geste de la RÉCEPTION : créé sous son uid, il se
        # lirait par elle (`create_uid`). Il doit l'être en superutilisateur.
        avis = self._new_mails.exists().filtered(
            lambda m: self.auteur.partner_id in m.recipient_ids)
        self.assertTrue(avis)
        self.assertEqual(avis.create_uid.ids, [SUPERUSER_ID])

    def test_rouvrir_et_le_mot_ne_se_reecrit_pas_clos(self):
        dossier, recu = self._signaler()
        lu = self.env["bf.signalement"].with_user(self.reception).browse(dossier.id)
        lu.action_prendre_en_charge()
        lu.mot_de_cloture = "Premier mot."
        lu.action_clore()
        with self.assertRaises(UserError):
            lu.mot_de_cloture = "Réécrit en silence."
        self.assertEqual(recu.mot_de_cloture, "Premier mot.")
        lu.action_rouvrir()
        self.assertEqual(recu.state, "en_cours")
        self.assertFalse(recu.mot_de_cloture, "rouvert : le mot n'est plus affiché")
        self.assertFalse(dossier.date_cloture)
        lu.mot_de_cloture = "Second mot."
        lu.action_clore()
        self.assertEqual(recu.mot_de_cloture, "Second mot.")

    def test_l_accuse_ne_dit_pas_qui_a_agi(self):
        dossier, recu = self._signaler()
        self.env["bf.signalement"].with_user(self.reception).browse(dossier.id).action_prendre_en_charge()
        self.assertEqual(recu.sudo().write_uid.id, SUPERUSER_ID)

    def test_un_changement_de_recours_se_dit(self):
        self.societe.bf_signalement_recours_email = "rh@externe.example"
        with self.mock_mail_gateway(mail_unlink_sent=True):
            self.societe.with_user(self.admin).sudo().bf_signalement_recours_email = "eve@boreal.example"
        for adresse in ("rh@externe.example", "eve@boreal.example", self.reception.email):
            self.assertTrue(self._courriels(adresse), adresse)

    def test_les_avis_de_reglage_portent_la_mise_en_page(self):
        """🔴 Les avis « la réception a changé » et « le recours a changé » partaient en
        `mail.mail` brut : ni bandeau, ni logo, ni pied (vu au premier envoi réel).
        Ils passent maintenant par la mise en page commune."""
        if not self.env.ref("bluefox_branding.bf_mail_layout", raise_if_not_found=False):
            self.skipTest("mise en page commune absente")
        marque = "/brand/logo/%d/brand" % self.societe.id
        with self.mock_mail_gateway(mail_unlink_sent=True):
            self.societe.with_user(self.admin).sudo().bf_signalement_recours_email = "rh@externe.example"
        recours = self._courriels("rh@externe.example")
        self.assertTrue(recours)
        self.assertTrue(all(marque in c["body"] and 'width="600"' in c["body"] for c in recours),
                        "l'avis de recours ne porte pas la mise en page commune")
        self.assertTrue(any("rh@externe.example" in c["body"] for c in recours),
                        "l'avis de recours ne dit pas la nouvelle adresse")
        with self.mock_mail_gateway(mail_unlink_sent=True):
            self.societe.with_user(self.admin).sudo().bf_signalement_reception_ids = [(4, self.autre.id)]
        avis = self._courriels(self.autre.email)
        self.assertTrue(avis)
        self.assertTrue(all(marque in c["body"] and self.autre.name in c["body"] for c in avis),
                        "l'avis de réception ne porte pas la mise en page ou le nom ajouté")

    def test_l_accuse_dit_l_adresse_du_recours(self):
        self.societe.bf_signalement_recours_email = "rh@externe.example"
        with self.mock_mail_gateway(mail_unlink_sent=True):
            _dossier, recu = self._signaler(user=self.reception,
                                            personne_visee_id=self.emp_cible.id)
        self.assertIn("rh@externe.example", recu.acheminement)

    def test_le_responsable_vient_de_la_reception(self):
        dossier, _recu = self._signaler(personne_visee_id=self.emp_cible.id)
        lu = self.env["bf.signalement"].with_user(self.reception).browse(dossier.id)
        with self.assertRaises(ValidationError):
            lu.responsable_id = self.cible
        with self.assertRaises(ValidationError):
            lu.responsable_id = self.autre

    def test_conservation_deux_ans(self):
        dossier, _recu = self._signaler()
        with self.assertRaises(UserError):
            dossier.sudo().unlink()
        dossier.sudo().write({"state": "clos", "mot_de_cloture": "Clos."})
        with self.assertRaises(UserError):
            dossier.sudo().unlink()
        dossier.sudo().date_cloture = date.today() - relativedelta(years=2) + relativedelta(days=1)
        with self.assertRaises(UserError, msg="un jour avant les deux ans"):
            dossier.sudo().unlink()
        dossier.sudo().date_cloture = date.today() - relativedelta(years=2, days=1)
        dossier.sudo().unlink()
        self.assertFalse(dossier.exists())

    # ------------------------------------------------------------------
    # Confidentialité
    # ------------------------------------------------------------------

    def test_consentement_par_la_personne_seule(self):
        dossier, recu = self._signaler(identite="confidentiel")
        recu_autre = self.env["bf.signalement.recu"].with_user(self.autre).browse(recu.id)
        with self.assertRaises(AccessError):
            recu_autre.action_consentir_levee()
        recu_reception = self.env["bf.signalement.recu"].with_user(self.reception).browse(recu.id)
        with self.assertRaises(AccessError):
            recu_reception.action_consentir_levee()
        self.assertFalse(dossier.levee_consentie)
        recu.action_consentir_levee()
        self.assertTrue(dossier.levee_consentie)
        self.assertTrue(recu.levee_consentie)

    def test_personne_n_entre_au_dossier_hors_reception(self):
        dossier, _recu = self._signaler(personne_visee_id=self.emp_cible.id)
        lu = self.env["bf.signalement"].with_user(self.reception).browse(dossier.id)
        for intrus in (self.cible, self.autre, self.auteur, self.reception):
            lu.message_subscribe(partner_ids=intrus.partner_id.ids)
        self.assertFalse(dossier.message_follower_ids, "personne ne s'abonne à un dossier")
        self.assertFalse(self.env["mail.followers"].sudo().search(
            [("res_model", "=", "bf.signalement")]), "la table des abonnés ne dit rien")
        for intrus in (self.cible, self.autre, self.auteur):
            with self.assertRaises(AccessError):
                lu.activity_schedule("mail.mail_activity_data_todo", user_id=intrus.id)
        activite = dossier.activity_ids[:1].with_user(self.reception)
        with self.assertRaises(AccessError):
            activite.user_id = self.cible

    def test_un_message_au_dossier_vient_de_la_reception_et_y_reste(self):
        dossier, _recu = self._signaler(personne_visee_id=self.emp_cible.id)
        for intrus in (self.auteur, self.autre, self.cible):
            with self.assertRaises(AccessError):
                self.env["mail.message"].with_user(intrus).create({
                    "model": "bf.signalement", "res_id": dossier.id,
                    "body": "x", "message_type": "comment"})
            with self.assertRaises(AccessError):
                self.env["bf.signalement"].with_user(intrus).browse(dossier.id).message_notify(
                    body="x", partner_ids=intrus.partner_id.ids)
        lu = self.env["bf.signalement"].with_user(self.reception).browse(dossier.id)
        lu.message_post(body="Note de travail", message_type="comment",
                        subtype_xmlid="mail.mt_note")
        with self.assertRaises(AccessError):
            lu.message_post(body="Pour toi", message_type="comment",
                            partner_ids=self.cible.partner_id.ids)
        with self.assertRaises(AccessError):
            self.env["bf.signalement"].sudo().browse(dossier.id).message_post(
                body="forgé", message_type="email")
