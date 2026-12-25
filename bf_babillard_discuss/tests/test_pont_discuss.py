from unittest.mock import patch

from psycopg2 import errors as pg_errors

from odoo import Command
from odoo.tests import TransactionCase, tagged

from odoo.addons.bf_babillard_discuss.models import babillard_post as module_pont
from odoo.addons.bf_babillard_discuss.models.babillard_post import (
    PARAM_ACTIF,
    PARAM_CANAL,
)


@tagged("post_install", "-at_install", "bf_babillard_discuss")
class TestPontDiscuss(TransactionCase):
    """Éprouvé sur de VRAIS messages postés : on lit le fil du canal, pas un drapeau."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, no_reset_password=True, tracking_disable=True))
        cls.societe = cls.env.company
        interne = cls.env.ref("base.group_user")

        def usager(login, groupes=interne, societe=None):
            societe = societe or cls.societe
            return cls.env["res.users"].create({
                "name": f"Pont {login}", "login": f"essai-p-{login}",
                "email": f"essai-p-{login}@example.invalid",
                "company_id": societe.id, "company_ids": [Command.set(societe.ids)],
                "groups_id": [Command.set(groupes.ids)],
            })

        cls.usager = staticmethod(usager)
        cls.a, cls.b = usager("a"), usager("b")
        cls.redaction = usager("redaction", interne | cls.env.ref("bf_babillard.group_babillard_redacteur"))
        # Un canal ordinaire se lit SANS en être membre par tout son groupe autorisé :
        # le canal d'essai est réservé à un groupe qui ne compte que les destinataires.
        cls.groupe_annonces = cls.env["res.groups"].create({
            "name": "Annonces essai", "users": [Command.set((cls.a | cls.b | cls.redaction).ids)]})
        cls.canal = cls.env["discuss.channel"].create({
            "name": "Annonces essai", "channel_type": "channel",
            "group_public_id": cls.groupe_annonces.id})
        cls.canal.channel_member_ids.unlink()
        cls.canal._add_members(users=cls.a | cls.b | cls.redaction, post_joined_message=False)
        icp = cls.env["ir.config_parameter"].sudo()
        icp.set_param(PARAM_ACTIF, "True")
        icp.set_param(PARAM_CANAL, str(cls.canal.id))

    def _publier(self, **vals):
        post = self.env["bf.babillard.post"].with_user(self.redaction).create({
            "name": "Fermeture du 24 décembre", "corps_html": "<p>Le bureau ferme à midi.</p>",
            "company_id": self.societe.id, **vals})
        post.action_publier()
        return post

    def _annonces(self, post, canal=None):
        """Les annonces de CETTE publication : créer un employé fait publier une carte
        de bienvenue pour tous, qui s'annonce à bon droit dans le même canal."""
        return self.env["mail.message"].sudo().search([
            ("model", "=", "discuss.channel"), ("res_id", "=", (canal or self.canal).id),
            ("message_type", "=", "comment"),
            ("body", "ilike", f"model=bf.babillard.post&amp;res_id={post.id}\""),
        ])

    def test_une_publication_pour_tous_s_annonce_une_seule_fois(self):
        post = self._publier()
        annonces = self._annonces(post)
        self.assertEqual(len(annonces), 1)
        self.assertIn("Fermeture du 24 décembre", annonces.body)
        self.assertIn("Le bureau ferme à midi.", annonces.body)
        self.assertEqual(annonces.author_id, self.redaction.partner_id)
        self.assertTrue(post.discuss_annonce_le)
        post.write({"state": "brouillon"})
        post.action_publier()
        self.assertEqual(len(self._annonces(post)), 1, "republiée, elle ne se réannonce pas")

    def test_un_lecteur_hors_audience_ferme_le_canal(self):
        autre = self.env["res.company"].create({"name": "Autre essai-p"})
        intrus = self.usager("intrus", societe=autre)
        self.canal._add_members(users=intrus, post_joined_message=False)
        post = self._publier()
        self.assertFalse(self._annonces(post), "un lecteur d'une autre société : rien n'est annoncé")
        self.assertTrue(post.discuss_annonce_le, "daté quand même : republier ne réessaie pas")

    def test_un_compte_portail_membre_ferme_le_canal(self):
        portail = self.usager("portail", self.env.ref("base.group_portal"))
        self.canal.sudo()._add_members(users=portail, post_joined_message=False)
        self.assertFalse(self._annonces(self._publier()))

    def test_un_invite_ferme_le_canal(self):
        invite = self.env["mail.guest"].create({"name": "Invité essai"})
        self.canal.sudo()._add_members(guests=invite, post_joined_message=False)
        self.assertFalse(self._annonces(self._publier()))

    def test_un_lecteur_non_membre_ferme_le_canal(self):
        """Un interne d'une autre société, NON membre,
        lit le canal par son groupe autorisé ; il ferme le canal."""
        autre = self.env["res.company"].create({"name": "Autre essai-p"})
        intrus = self.usager("intrus-groupe", societe=autre)
        self.groupe_annonces.users = [Command.link(intrus.id)]
        self.assertNotIn(intrus.partner_id, self.canal.channel_member_ids.partner_id)
        self.assertFalse(self._annonces(self._publier()))

    def test_un_canal_sans_groupe_autorise_n_est_jamais_retenu(self):
        """Sans groupe autorisé, Odoo ouvre le canal à tous, portail compris."""
        self.canal.group_public_id = False
        self.assertFalse(self._annonces(self._publier()))

    def test_un_canal_ouvert_aux_internes_et_les_autres_societes(self):
        """#general (groupe Interne) : un interne d'une autre société le lit, donc une
        publication réservée à CETTE société n'y va pas."""
        autre = self.env["res.company"].create({"name": "Autre essai-q"})
        self.usager("intrus-interne", societe=autre)
        self.canal.group_public_id = self.env.ref("base.group_user")
        self.assertFalse(self._annonces(self._publier()))

    def test_un_administrateur_lit_tout_canal_ordinaire(self):
        """Relecture n° 2 : la règle du cœur ouvre tout canal ordinaire aux
        administrateurs ; un administrateur hors audience ferme le canal."""
        autre = self.env["res.company"].create({"name": "Autre essai-a"})
        self.usager("admin-ailleurs", self.env.ref("base.group_user") | self.env.ref("base.group_system"),
                    societe=autre)
        self.assertFalse(self._annonces(self._publier()))

    def test_une_annonce_annulee_ne_laisse_pas_de_notification(self):
        """`ROLLBACK TO SAVEPOINT` ne touche pas le bus : ce qu'une annonce annulée y
        avait posé est retiré."""
        def casse(self_):
            self_.env["bus.bus"]._sendone("essai-p-annule", "test", {})
            raise ValueError("panne simulée")
        with patch.object(type(self.env["bf.babillard.post"]), "_bf_discuss_annoncer", casse), \
                self.assertLogs(module_pont.__name__, level="ERROR"):
            self._publier()
        en_attente = self.env.cr.precommit.data.get("bus.bus.values") or []
        self.assertFalse([v for v in en_attente if "essai-p-annule" in v["channel"]])

    def test_un_membre_sans_compte_actif_ne_compte_pas(self):
        """Mutant « compte inactif compté lecteur ». Désactiver un usager le retire déjà
        des canaux (Odoo) : la garde se prouve avec un contact SANS compte, membre du
        canal, qui ne peut rien y lire."""
        contact = self.env["res.partner"].create({"name": "Fournisseur essai-p"})
        self.canal.sudo()._add_members(partners=contact, post_joined_message=False)
        self.assertIn(contact, self.canal.channel_member_ids.partner_id)
        post = self._publier()
        self.assertEqual(len(self._annonces(post)), 1)

    def test_une_audience_de_departement_ne_fuit_pas_dans_le_canal_general(self):
        dep = self.env["hr.department"].create({"name": "Pont essai"})
        self.env["hr.employee"].create({"name": "Pont a", "user_id": self.a.id, "department_id": dep.id})
        post = self._publier(audience="departements", department_ids=[Command.set(dep.ids)])
        self.assertFalse(self._annonces(post), "b et la rédaction lisent ce canal sans être visés")

    def test_le_canal_d_equipe_du_departement_vise_la_recoit(self):
        Canal = self.env["discuss.channel"]
        if "bf_department_id" not in Canal._fields:
            self.skipTest("bf_team_space absent")
        # Le vrai canal, tenu par bf_team_space, réglage allumé.
        self.env["ir.config_parameter"].sudo().set_param("bf_team_space.canaux_departement", "True")
        dep = self.env["hr.department"].create({"name": "Équipe pont essai"})
        # b dans un SOUS-département : le canal le compte, et l'annonce au parent le
        # vise aussi (bf_babillard 18.0.1.9.0).
        sous = self.env["hr.department"].create({"name": "Sous-équipe pont essai", "parent_id": dep.id})
        self.env["hr.employee"].create({"name": self.a.name, "user_id": self.a.id, "department_id": dep.id})
        self.env["hr.employee"].create({"name": self.b.name, "user_id": self.b.id, "department_id": sous.id})
        self.env.flush_all()
        self.env.cr.precommit.run()
        equipe = Canal.sudo().search([("bf_department_id", "=", dep.id)])
        self.assertEqual(equipe.channel_member_ids.partner_id, (self.a | self.b).partner_id)
        post = self._publier(audience="departements", department_ids=[Command.set(dep.ids)])
        self.assertEqual(len(self._annonces(post, equipe)), 1)
        self.assertFalse(self._annonces(post), "le canal des annonces a d'autres lecteurs")

    def test_eteint_rien_n_est_annonce(self):
        self.env["ir.config_parameter"].sudo().set_param(PARAM_ACTIF, "False")
        post = self._publier()
        self.assertFalse(self._annonces(post))
        self.assertFalse(post.discuss_annonce_le)

    def test_sans_canal_choisi_c_est_general(self):
        self.env["ir.config_parameter"].sudo().set_param(PARAM_CANAL, "")
        self.assertEqual(self.env["bf.babillard.post"]._bf_discuss_canal_choisi(),
                         self.env.ref("mail.channel_all_employees"))

    def test_a_lire_le_dit_dans_la_langue_de_la_maison(self):
        if not self.env["res.lang"]._lang_get("fr_CA"):
            self.skipTest("fr_CA inactif sur cette base")
        self.societe.partner_id.lang = "fr_CA"
        corps = self._annonces(self._publier(lecture_requise=True)).body
        self.assertIn("Annonce", corps)
        self.assertIn("À lire et à confirmer au babillard.", corps)

    def test_une_panne_n_empeche_pas_la_publication(self):
        def casse(self_):
            raise ValueError("panne simulée")
        with patch.object(type(self.env["bf.babillard.post"]), "_bf_discuss_annoncer", casse), \
                self.assertLogs(module_pont.__name__, level="ERROR"):
            post = self._publier()
        self.assertEqual(post.state, "publie")
        self.assertFalse(self._annonces(post))

    def test_une_collision_remonte_pour_que_la_requete_soit_rejouee(self):
        """Une collision avalée publiait sans annonce, pour
        toujours. Elle doit remonter (Odoo rejoue alors toute la requête)."""
        def collision(self_):
            raise pg_errors.SerializationFailure("could not serialize access")
        with patch.object(type(self.env["bf.babillard.post"]), "_bf_discuss_annoncer", collision), \
                self.assertRaises(pg_errors.SerializationFailure):
            self._publier()
