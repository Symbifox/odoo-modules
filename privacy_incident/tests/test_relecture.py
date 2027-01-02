"""Cas limites du registre des incidents, tenus par des essais.

Chaque essai AFFIRME ce que le registre doit faire, et rougit par une assertion quand la
correction manque.

* l'entrée « inscrite par erreur » : une sortie pour l'entrée créée par erreur, le doublon
  ou l'essai, qui ne fait disparaître ni l'entrée, ni son motif, ni qui l'a posée ;
* l'organisation et la société d'une entrée ;
* la clôture : l'avis public pour agir rapidement, l'avis différé, la mesure
  seulement prévue, les nombres, les espaces ;
* l'entrée close : ni vidée, ni ses mesures réécrites sans trace ;
* le terme jugé en UTC, les messages ;
* l'avis à la Commission et les documents ;
* les gardes qu'on pourrait retirer sans qu'un autre essai tombe.

Chaque refus a son témoin positif : le même geste, permis à qui il revient.
Les essais créent leurs propres fiches (préfixe `zz-`, adresses en `@example.invalid`).
"""
import datetime
import html
import re
from datetime import timedelta

from dateutil.relativedelta import relativedelta
from freezegun import freeze_time
from lxml import etree

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.osv import expression
from odoo.tests import tagged
from odoo.tools import format_date, mute_logger
from odoo.tools.safe_eval import safe_eval

from .test_registre import RegistreCase


class RelectureCase(RegistreCase):

    CAI = "privacy_incident.report_incident_cai_notice"
    PERSONNES = "privacy_incident.report_incident_subject_notice"
    REGISTRE = "privacy_incident.report_incident_register"

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Les notes que le registre écrit au fil, et les valeurs suivies, sont dans la langue
        # de la maison : posée ici pour ne rien devoir à la base.
        cls.env.company.partner_id.lang = "fr_CA"
        # Le compte système n'a pas le rôle de personne responsable : retiré s'il l'avait.
        cls.env.ref("privacy_consent.group_privacy_officer").sudo().write({"users": [(3, cls.env.uid)]})
        Users = cls.env["res.users"].with_context(no_reset_password=True)
        groupe = cls.env.ref
        # Le rôle Vie privée le plus bas : crée et écrit les entrées, sans être la personne
        # responsable.
        cls.simple = Users.create({
            "name": "zz-usager essai", "login": "zz-usager-essai@example.invalid",
            "email": "zz-usager-essai@example.invalid", "lang": "fr_CA",
            "groups_id": [(6, 0, [groupe("base.group_user").id,
                                  groupe("privacy_consent.group_privacy_user").id])]})
        # Gère les contacts, sans aucun rôle Vie privée.
        cls.contacts = Users.create({
            "name": "zz-contacts essai", "login": "zz-contacts-essai@example.invalid",
            "email": "zz-contacts-essai@example.invalid", "lang": "fr_CA",
            "groups_id": [(6, 0, [groupe("base.group_user").id,
                                  groupe("base.group_partner_manager").id])]})

    # --- des fiches qui existent déjà -----------------------------------
    # Le suivi d'Odoo ne trace pas ce qui s'écrit dans la transaction qui CRÉE la fiche : il
    # le tient pour la création même. En service, chaque geste est sa propre transaction ;
    # ici, on clôt la fenêtre de création pour que les écritures de l'essai soient suivies.
    def _entree(self, **vals):
        incident = super()._entree(**vals)
        self.env.cr.flush()
        return incident

    def _complet(self, **extra):
        incident = super()._complet(**extra)
        self.env.cr.flush()
        return incident

    # --- qui agit ------------------------------------------------------
    def _par(self, user, records):
        return records.with_user(user).with_context(lang="fr_CA")

    def _refuse(self, geste, *fragments):
        """Le geste est refusé par la garde (ni les droits, ni la base), et le refus dit pourquoi.

        Toute autre issue fait ÉCHOUER l'essai par une assertion : un geste qui passe, un refus
        de droits, une erreur de la base.
        """
        try:
            with mute_logger("odoo.sql_db"), self.env.cr.savepoint():
                geste()
        except AccessError as erreur:
            self.fail("refus de droits, pas de la garde : %s" % erreur)
        except UserError as erreur:
            message = str(erreur.args[0])
            for fragment in fragments:
                self.assertIn(fragment, message)
            return message
        except Exception as erreur:  # noqa: BLE001 - toute autre erreur est un échec de l'essai
            self.fail("refus illisible (%s) : %s" % (type(erreur).__name__, erreur))
        self.fail("le geste a passé : aucune garde ne l'a refusé")

    def _permis(self, geste, quoi):
        """Le témoin positif : le geste passe. Un refus fait ÉCHOUER l'essai par une assertion."""
        try:
            return geste()
        except UserError as erreur:
            self.fail("%s : refusé (%s)" % (quoi, erreur.args[0]))

    # --- ce que le fil garde -------------------------------------------
    def _notes(self, incident):
        """Le texte des messages du fil, du plus récent au plus ancien."""
        self.env.cr.flush()  # le suivi s'écrit au pré-commit
        return [html.unescape(re.sub(r"<[^>]+>", " ", m.body or ""))
                for m in incident.sudo().message_ids]

    def _suivi(self, incident, champ):
        """Les valeurs suivies d'un champ : (auteur, ancienne, nouvelle), du plus récent au plus ancien."""
        self.env.cr.flush()
        lignes = self.env["mail.tracking.value"].sudo().search([
            ("mail_message_id.model", "=", "privacy.incident"),
            ("mail_message_id.res_id", "=", incident.id),
            ("field_id.name", "=", champ)], order="id desc")
        return lignes

    # --- les documents --------------------------------------------------
    def _html(self, ref, incidents, lang="fr_CA", user=None):
        Report = self.env["ir.actions.report"].with_user(user or self.officer).with_context(lang=lang)
        contenu, _type = Report._render_qweb_html(ref, incidents.ids)
        return html.unescape(contenu.decode())

    def _rangee(self, page, libelle):
        """Le texte de la cellule qui suit ce libellé, ou None si la rangée n'est pas imprimée."""
        trouve = re.search(re.escape(libelle) + r"\s*</th>\s*<td[^>]*>(.*?)</td>", page, re.S)
        return trouve and re.sub(r"<[^>]+>", "", trouve.group(1)).strip()

    def _date(self, jour, lang="fr_CA"):
        return format_date(self.env(context={"lang": lang}), jour)

    def _clos(self, **extra):
        incident = self._complet(**extra)
        incident.action_close()
        self.assertEqual(incident.state, "closed")
        return incident


# ======================================================================================
# « Inscrite par erreur »
# ======================================================================================
@tagged("post_install", "-at_install", "registre_incidents")
class TestInscriteParErreur(RelectureCase):

    MOTIF = "zz-doublon de la déclaration du portail"

    def _marquee(self, incident=None, motif=None):
        incident = incident or self._entree(title="zz-entrée par erreur")
        incident.write({"mistake_reason": motif or self.MOTIF})
        incident.action_mark_mistake()
        return incident

    def test_seule_la_personne_responsable_marque_une_entree(self):
        incident = self._entree()
        # Un rôle Vie privée ordinaire : ni le motif, ni la mention.
        self._refuse(lambda: self._par(self.simple, incident).write({"mistake_reason": self.MOTIF}),
                     "personne responsable")
        self._refuse(lambda: self._par(self.simple, incident).write(
            {"state": "mistake", "mistake_reason": self.MOTIF}), "personne responsable")
        # Ni par `sudo()` : le rôle se juge sur le compte, pas sur le mode.
        self._refuse(lambda: self._par(self.simple, incident).sudo().write(
            {"state": "mistake", "mistake_reason": self.MOTIF}), "personne responsable")
        # Ni par le compte système.
        self._refuse(lambda: self.env["privacy.incident"].with_context(lang="fr_CA").browse(incident.id).write(
            {"state": "mistake", "mistake_reason": self.MOTIF}), "personne responsable")
        self.assertEqual(incident.state, "draft")
        # Témoin positif : la personne responsable, elle, marque.
        self._marquee(incident)
        self.assertEqual(incident.state, "mistake")
        self.assertEqual(incident.mistake_marked_by_id, self.officer)
        self.assertTrue(incident.mistake_marked_on)

    def test_marquer_exige_un_motif(self):
        incident = self._entree()
        self._refuse(incident.action_mark_mistake, "sans son motif")
        self._refuse(lambda: incident.write({"state": "mistake", "mistake_reason": "   \n "}), "sans son motif")
        self.assertEqual(incident.state, "draft")
        incident.write({"state": "mistake", "mistake_reason": self.MOTIF})
        self.assertEqual(incident.state, "mistake")

    def test_le_fil_garde_le_motif_son_auteur_et_sa_date(self):
        incident = self._marquee()
        notes = self._notes(incident)
        self.assertTrue(any("inscrite par erreur" in n and self.MOTIF in n for n in notes), notes)
        message = incident.sudo().message_ids.filtered(lambda m: self.MOTIF in (m.body or ""))[:1]
        self.assertEqual(message.author_id, self.officer.partner_id, "la note est signée de qui a marqué")
        self.assertTrue(message.date)
        etats = self._suivi(incident, "state")
        self.assertTrue(etats, "le passage à « inscrite par erreur » est suivi")
        self.assertEqual(etats[0].new_value_char, "Inscrite par erreur")

    def test_marquer_ne_fait_disparaitre_ni_l_entree_ni_son_motif_ni_son_auteur(self):
        """Marquer par erreur n'est PAS une sortie du registre pour une vraie entrée."""
        incident = self._marquee(self._complet(title="zz-vraie entrée marquée"))
        # Elle ne se supprime pas avant le terme, ne s'archive pas, pour personne.
        self._refuse(incident.unlink, "cinq ans")
        self._refuse(lambda: incident.sudo().unlink(), "cinq ans")
        self._refuse(lambda: incident.write({"active": False}), "archivée")
        self.assertTrue(incident.exists())
        self.assertTrue(incident.active)
        # La copie du registre la porte, avec la mention, le motif, qui l'a posée et quand.
        page = self._html(self.REGISTRE, incident)
        self.assertIn("zz-vraie entrée marquée", page)
        self.assertEqual(self._rangee(page, "État de l'entrée"), "Inscrite par erreur")
        self.assertEqual(self._rangee(page, "Entrée inscrite par erreur : motif"), self.MOTIF)
        pose = self._rangee(page, "Entrée inscrite par erreur : mention posée")
        self.assertIn(self.officer.name, pose)
        self.assertIn(self._date(fields.Date.context_today(self.Incident, incident.mistake_marked_on)), pose)
        # Ses rubriques restent lisibles : c'est une copie, pas un tri.
        self.assertIn("zz-circonstances de l'essai", page)
        # La copie entière du menu la prend aussi.
        self.assertIn(incident.id, self.Incident.action_print_register_copy()["context"]["active_ids"])

    def _domaine(self, filtre):
        vue = self.env.ref("privacy_incident.view_privacy_incident_search")
        noeud = etree.fromstring(vue.arch).xpath("//filter[@name='%s']" % filtre)
        self.assertTrue(noeud, "le filtre %s a disparu : l'essai ne mesure rien" % filtre)
        return safe_eval(noeud[0].get("domain"))

    def _par_defaut(self, xmlid):
        """Le domaine qu'une action applique en s'ouvrant : ses facettes `search_default_*`.

        Elles sont toutes du même groupe de la vue de recherche, donc un OU.
        """
        contexte = safe_eval(self.env.ref(xmlid).context)
        facettes = sorted(cle[len("search_default_"):] for cle, valeur in contexte.items()
                          if cle.startswith("search_default_") and valeur)
        self.assertTrue(facettes, "%s n'a plus de facette par défaut : l'essai ne mesure rien" % xmlid)
        return facettes, expression.OR([self._domaine(facette) for facette in facettes])

    def test_l_entree_marquee_sort_des_vues_par_defaut(self):
        ouverte = self._entree(title="zz-ouverte")
        marquee = self._marquee()
        Incident = self.env["privacy.incident"]
        ids = (ouverte | marquee).ids
        # La liste de travail : son filtre par défaut.
        action = self.env.ref("privacy_incident.action_privacy_incident")
        self.assertEqual(safe_eval(action.context).get("search_default_filter_open"), 1)
        en_cours = Incident.search([("id", "in", ids)] + self._domaine("filter_open"))
        self.assertEqual(en_cours, ouverte, "l'entrée inscrite par erreur n'est plus « en cours »")
        # Le registre : ses deux facettes par défaut, du même groupe (un OU).
        registre = safe_eval(self.env.ref("privacy_incident.action_privacy_incident_register").context)
        self.assertEqual((registre.get("search_default_filter_open"), registre.get("search_default_filter_closed")),
                         (1, 1))
        close = self._clos(title="zz-close")
        ids.append(close.id)
        par_defaut = Incident.search(
            [("id", "in", ids)] + ["|"] + self._domaine("filter_open") + self._domaine("filter_closed"))
        self.assertEqual(par_defaut, ouverte | close)
        # Ce que chaque action applique VRAIMENT en s'ouvrant, toutes ses facettes lues :
        # l'entrée inscrite par erreur n'y est pas, les autres y restent.
        for xmlid, attendues in (("privacy_incident.action_privacy_incident", ouverte),
                                 ("privacy_incident.action_privacy_incident_register", ouverte | close)):
            facettes, domaine = self._par_defaut(xmlid)
            self.assertNotIn("filter_mistake", facettes, xmlid)
            vues = Incident.search([("id", "in", ids)] + domaine)
            self.assertNotIn(marquee, vues, "%s montre par défaut une entrée inscrite par erreur" % xmlid)
            self.assertEqual(vues, attendues, xmlid)
        # Elle se retrouve par son filtre, et ne compte plus parmi les incomplètes.
        self.assertEqual(Incident.search([("id", "in", ids)] + self._domaine("filter_mistake")), marquee)
        self.assertFalse(marquee.register_complete, "le témoin dit vrai : il manque des éléments")
        self.assertNotIn(marquee, Incident.search([("id", "in", ids)] + self._domaine("filter_incomplete")))
        self.assertIn(ouverte, Incident.search([("id", "in", ids)] + self._domaine("filter_incomplete")))

    def test_une_entree_incomplete_se_marque_sans_controle_de_cloture(self):
        incident = self._entree()
        self.assertFalse(incident.register_complete)
        self._marquee(incident)
        self.assertEqual(incident.state, "mistake")

    def test_seule_la_personne_responsable_leve_la_mention(self):
        incident = self._marquee()
        self._refuse(lambda: self._par(self.simple, incident).write({"state": "assessment"}),
                     "personne responsable")
        self._refuse(lambda: self._par(self.simple, incident).action_unmark_mistake(), "personne responsable")
        self.assertEqual(incident.state, "mistake")
        incident.action_unmark_mistake()
        self.assertEqual(incident.state, "assessment", "elle reprend à l'évaluation, comme une entrée rouverte")
        self.assertFalse(incident.mistake_reason)
        self.assertFalse(incident.mistake_marked_by_id)
        self.assertFalse(incident.mistake_marked_on)
        # Le fil garde la trace de la mention levée et de son motif d'alors.
        self.assertTrue(any("a été levée" in n for n in self._notes(incident)))
        motifs = self._suivi(incident, "mistake_reason")
        self.assertIn(self.MOTIF, motifs.mapped("old_value_text"))

    def test_une_entree_marquee_ne_se_reecrit_plus_que_par_la_personne_responsable(self):
        incident = self._marquee()
        self._refuse(lambda: self._par(self.simple, incident).write({"title": "zz-réécrit"}),
                     "inscrite par erreur", "personne responsable")
        self._refuse(lambda: self._par(self.simple, incident).write(
            {"measure_ids": [(0, 0, {"name": "zz-mesure ajoutée"})]}), "inscrite par erreur")
        self.assertEqual(incident.title, "zz-entrée par erreur")
        # Une mesure créée directement, sans passer par l'écriture de l'entrée : pareil, sudo compris.
        Mesure = self._par(self.simple, self.env["privacy.incident.measure"])
        for modele in (Mesure, Mesure.sudo()):
            self._refuse(lambda m=modele: m.create({"incident_id": incident.id, "name": "zz-mesure directe"}),
                         "inscrite par erreur", "personne responsable")
        self.assertFalse(incident.measure_ids)
        # Témoin positif : la personne responsable corrige, et ajoute une mesure (consigné au fil).
        self._permis(lambda: incident.measure_ids.create({"incident_id": incident.id, "name": "zz-mesure du RPRP"}),
                     "la personne responsable ajoute une mesure à une entrée marquée")
        self.assertTrue(any("Mesure ajoutée" in n and "zz-mesure du RPRP" in n for n in self._notes(incident)))
        incident.write({"title": "zz-corrigé par la personne responsable"})
        self.assertEqual(incident.title, "zz-corrigé par la personne responsable")
        # Le motif ne s'efface pas, et la signature ne s'écrit pas à la main, même par elle.
        self._refuse(lambda: incident.write({"mistake_reason": " "}), "ne peut pas être effacé")
        self._refuse(lambda: incident.write({"mistake_marked_by_id": self.simple.id}), "pas à la main")
        self._refuse(lambda: incident.write({"mistake_marked_on": "2020-01-01 00:00:00"}), "pas à la main")
        self.assertEqual(incident.mistake_reason, self.MOTIF)
        self.assertEqual(incident.mistake_marked_by_id, self.officer)

    def test_la_provenance_d_un_avis_recu_arrive_encore_sur_une_entree_marquee(self):
        """La réception d'une mise à jour du mandataire (en superutilisateur) ne doit pas échouer."""
        incident = self._marquee()
        self._par(self.simple, incident).sudo().write({"processor_notice_version": 2})
        self.assertEqual(incident.processor_notice_version, 2)
        self.assertEqual(incident.state, "mistake")

    def test_une_entree_ne_nait_pas_inscrite_par_erreur(self):
        for vals, contexte in (({"state": "mistake", "mistake_reason": self.MOTIF}, {}),
                               ({}, {"default_state": "mistake", "default_mistake_reason": self.MOTIF}),
                               ({"mistake_reason": self.MOTIF}, {}),
                               ({"mistake_marked_by_id": self.officer.id}, {})):
            self._refuse(lambda v=vals, c=contexte: self.Incident.with_context(**c).create(
                dict({"title": "zz-née par erreur", "awareness_date": self.today}, **v)), "se pose sur une entrée qui existe")
        self.assertFalse(self.env["privacy.incident"].search_count([("title", "=", "zz-née par erreur")]))

    def test_une_entree_ne_se_duplique_pas(self):
        close = self._clos(title="zz-close à dupliquer")
        avant = self.env["privacy.incident"].with_context(active_test=False).search_count([])
        self._refuse(close.copy, "ne se duplique pas")
        self._refuse(lambda: close.sudo().copy({"title": "zz-copie"}), "ne se duplique pas")
        self.assertEqual(self.env["privacy.incident"].with_context(active_test=False).search_count([]), avant)
        # Le formulaire et la liste n'offrent plus « Dupliquer ».
        for xmlid in ("privacy_incident.view_privacy_incident_form", "privacy_incident.view_privacy_incident_list"):
            self.assertEqual(etree.fromstring(self.env.ref(xmlid).arch).get("duplicate"), "0", xmlid)

    def test_aucun_avis_ne_sort_d_une_entree_marquee(self):
        incident = self._marquee(self._complet())
        for ref in (self.CAI, self.PERSONNES):
            self._refuse(lambda r=ref: self._html(r, incident), "inscrite par erreur")

    def test_marquer_et_lever_ne_font_rien_partir(self):
        incident = self._entree()
        self.env.flush_all()
        avant = self._compteurs_d_envoi()
        self._marquee(incident)
        incident.action_unmark_mistake()
        self.env.cr.flush()
        self.assertEqual(self._compteurs_d_envoi(), avant)


# ======================================================================================
# L'organisation et la société d'une entrée
# ======================================================================================
@tagged("post_install", "-at_install", "registre_incidents")
class TestOrganisationEtSociete(RelectureCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.org = cls.env["res.partner"].create(
            {"name": "zz-organisation cliente essai", "is_company": True, "company_registry": "1177777771"})
        cls.autre_org = cls.env["res.partner"].create({"name": "zz-autre organisation essai", "is_company": True})

    def test_l_organisation_d_une_entree_ne_se_supprime_pas(self):
        """Par une personne qui gère les contacts, sans rôle Vie privée."""
        incident = self._entree(partner_id=self.org.id)
        self.assertEqual(incident.organization_neq, "1177777771")
        message = self._refuse(lambda: self._par(self.contacts, self.org).unlink(),
                               "registre des incidents de confidentialité", "Archivez-la")
        self.assertNotIn(incident.name, message, "le refus ne montre rien de l'entrée")
        self.assertTrue(self.org.exists())
        incident.invalidate_recordset()
        self.assertEqual(incident.partner_id, self.org, "l'entrée n'est pas tombée au registre de la société")
        # Archivée, l'entrée reste au registre : l'organisation ne se supprime pas davantage.
        echue = self._entree_echue(partner_id=self.autre_org.id)
        echue.write({"active": False})
        self._refuse(lambda: self._par(self.contacts, self.autre_org).unlink(), "registre des incidents")
        # Témoin positif : une fiche que le registre ne nomme pas se supprime.
        libre = self.env["res.partner"].create({"name": "zz-fiche libre essai", "is_company": True})
        self._par(self.contacts, libre).unlink()
        self.assertFalse(libre.exists())

    def test_la_base_refuse_aussi_de_vider_l_organisation(self):
        self.assertEqual(self.env["privacy.incident"]._fields["partner_id"].ondelete, "restrict")
        self.env.cr.execute(
            "SELECT confdeltype FROM pg_constraint WHERE conname = 'privacy_incident_partner_id_fkey'")
        self.assertEqual(self.env.cr.fetchall(), [("r",)], "la clé étrangère refuse la suppression (RESTRICT)")

    def test_la_fusion_de_l_organisation_est_reservee(self):
        """La fusion réécrit l'organisation en SQL : même règle que l'écriture, et une trace."""
        incident = self._entree(partner_id=self.org.id)
        Fusion = self.env["base.partner.merge.automatic.wizard"]
        fusionner = lambda qui, sudo=False: self._par(qui, Fusion).sudo(sudo)._merge(  # noqa: E731
            [self.org.id, self.autre_org.id], self.autre_org)
        self._refuse(lambda: fusionner(self.contacts),
                     "registre des incidents de confidentialité", "personne responsable")
        # Administrer la base ne fait pas de quelqu'un la personne responsable.
        groupe = self.env.ref
        admin = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "zz-admin essai", "login": "zz-admin-essai@example.invalid",
            "email": "zz-admin-essai@example.invalid", "lang": "fr_CA",
            "groups_id": [(6, 0, [groupe("base.group_user").id, groupe("base.group_system").id,
                                  groupe("base.group_partner_manager").id])]})
        self._refuse(lambda: fusionner(admin), "personne responsable")
        self._refuse(lambda: fusionner(admin, sudo=True), "personne responsable")  # le mode sudo ne prête pas le rôle
        self.assertTrue(self.org.exists())
        incident.invalidate_recordset()
        self.assertEqual(incident.partner_id, self.org)
        # Témoin positif : la personne responsable fusionne, et le fil garde l'ancienne organisation.
        # En sudo : la fusion d'Odoo recopie des champs de comptabilité que ce compte d'essai ne
        # lit pas ; la garde, elle, juge le compte, qui reste le sien.
        try:
            fusionner(self.officer, sudo=True)
        except UserError as erreur:
            self.fail("la personne responsable n'a pas pu fusionner : %s" % erreur)
        incident.invalidate_recordset()
        self.assertEqual(incident.partner_id, self.autre_org)
        fusion = [n for n in self._notes(incident) if "fusionnées" in n]
        self.assertTrue(fusion, "la fusion a déplacé l'entrée sans laisser de trace")
        self.assertIn("zz-organisation cliente essai", fusion[0], "l'ancienne organisation")
        self.assertIn("zz-autre organisation essai", fusion[0])
        # Témoin : une fusion qui ne touche aucune entrée reste ouverte à qui gère les contacts.
        a, b = (self.env["res.partner"].create({"name": "zz-doublon %s essai" % n}) for n in "ab")
        try:
            self._par(self.contacts, Fusion).sudo()._merge([a.id, b.id], b)
        except UserError as erreur:
            self.fail("une fusion sans rapport avec le registre est refusée : %s" % erreur)
        self.assertFalse(a.exists())

    def test_la_societe_et_l_organisation_ne_bougent_plus_passe_l_etape_declare(self):
        autre_societe = self.env["res.company"].create({"name": "zz-autre société essai"})
        (self.officer | self.simple).write({"company_ids": [(4, autre_societe.id)]})
        incident = self._entree(partner_id=self.org.id)
        simple = self._par(self.simple, incident)
        # À l'étape « Déclaré », une déclaration mal classée se corrige (témoin positif).
        self._permis(lambda: simple.write({"partner_id": self.autre_org.id}),
                     "corriger l'organisation d'une déclaration à l'étape « Déclaré »")
        self.assertEqual(incident.partner_id, self.autre_org)
        self._permis(lambda: simple.write({"partner_id": self.org.id}), "la remettre")
        incident.action_start_assessment()
        for vals in ({"partner_id": self.autre_org.id}, {"partner_id": False},
                     {"company_id": autre_societe.id}):
            self._refuse(lambda v=vals: simple.write(v), "Déclaré", "personne responsable")
            self._refuse(lambda v=vals: simple.sudo().write(v), "Déclaré")
        self.assertEqual(incident.partner_id, self.org)
        self.assertEqual(incident.company_id, self.env.company)
        # Réécrire la même valeur n'est pas un déplacement.
        simple.write({"partner_id": self.org.id, "title": "zz-même organisation"})
        # Revenir à « Déclaré » pour le faire quand même est réservé aussi.
        self._refuse(lambda: simple.write({"state": "draft"}), "Déclaré", "personne responsable")
        self.assertEqual(incident.state, "assessment")
        # Témoin positif : la personne responsable déplace, et le fil le garde.
        incident.write({"company_id": autre_societe.id, "partner_id": self.autre_org.id})
        self.assertEqual(incident.company_id, autre_societe)
        societes = self._suivi(incident, "company_id")
        self.assertTrue(societes, "le changement de société est suivi")
        self.assertEqual(societes[0].old_value_char, self.env.company.name)
        self.assertEqual(societes[0].new_value_char, autre_societe.name)

    def test_le_registre_d_origine_garde_son_entree_close(self):
        """Une entrée close changeait de société par une simple écriture."""
        autre_societe = self.env["res.company"].create({"name": "zz-autre société essai"})
        (self.officer | self.simple).write({"company_ids": [(4, autre_societe.id)]})
        close = self._clos(title="zz-close de la société d'origine")
        self._refuse(lambda: self._par(self.simple, close).write({"company_id": autre_societe.id}),
                     "personne responsable")
        self.assertEqual(close.company_id, self.env.company)
        copie = self.Incident.with_company(self.env.company).action_print_register_copy()
        self.assertIn(close.id, copie["context"]["active_ids"])


# ======================================================================================
# La clôture
# ======================================================================================
@tagged("post_install", "-at_install", "registre_incidents")
class TestClotureRelecture(RelectureCase):

    def test_un_avis_public_pour_agir_rapidement_ne_tient_pas_lieu_d_avis_aux_personnes(self):
        """Règlement, art. 6, al. 3 : l'avis à la personne reste dû, avec diligence."""
        incident = self._complet(subjects_notification_date=False, public_notice_given=True,
                                 public_notice_date=self.today, public_notice_ground="rapid_action")
        self.assertIn("avis aux personnes concernées (7°)", incident.register_gaps)
        self._refuse(incident.action_close, "avis aux personnes concernées (7°)", "ne le remplace pas")
        # Un avis public sans motif choisi ne dit pas qu'il tient lieu de l'avis individuel.
        incident.write({"public_notice_ground": False, "public_notice_reason": "zz-raison libre"})
        self._refuse(incident.action_close, "avis aux personnes concernées (7°)")
        self.assertNotEqual(incident.state, "closed")
        # Témoin positif 1 : l'avis à la personne daté, l'entrée se clôt.
        incident.write({"public_notice_ground": "rapid_action", "subjects_notification_date": self.today})
        incident.action_close()
        self.assertEqual(incident.state, "closed")

    def test_un_avis_public_de_l_alinea_2_tient_lieu_d_avis_aux_personnes(self):
        """Règlement, art. 6, al. 2 : dans ces trois circonstances, l'avis se donne par avis public."""
        for motif in ("increased_harm", "excessive_hardship", "no_contact_info"):
            incident = self._complet(subjects_notification_date=False, public_notice_given=True,
                                     public_notice_date=self.today, public_notice_ground=motif)
            self.assertTrue(incident.register_complete, (motif, incident.register_gaps))
            incident.action_close()
            self.assertEqual(incident.state, "closed", motif)
        # Sans sa date, l'avis public ne date rien.
        sans_date = self._complet(subjects_notification_date=False, public_notice_given=True,
                                  public_notice_ground="no_contact_info")
        self._refuse(sans_date.action_close, "avis aux personnes concernées (7°)")

    def test_un_avis_differe_pendant_une_enquete_reste_du(self):
        """Loi, art. 3.5, al. 3 : la personne n'a pas à être avisée TANT QUE cela entraverait une enquête."""
        incident = self._complet(subjects_notification_date=False, notification_deferred_investigation=True,
                                 notification_deferral_note="zz-enquête en cours")
        self.assertFalse(incident.register_complete)
        self._refuse(incident.action_close, "avis aux personnes concernées (7°)", "différé", "reste dû")
        self.assertNotEqual(incident.state, "closed")
        incident.write({"subjects_notification_date": self.today})
        incident.action_close()
        self.assertEqual(incident.state, "closed")

    def test_la_raison_de_l_avis_public_est_exigee_a_la_cloture(self):
        """Le motif choisi suffit, le texte libre aussi."""
        incident = self._complet(public_notice_given=True, public_notice_date=self.today)
        self._refuse(incident.action_close, "raison de l'avis public (7°)")
        incident.write({"public_notice_reason": "  \n "})
        self._refuse(incident.action_close, "raison de l'avis public (7°)")
        self.assertNotEqual(incident.state, "closed")
        # Le motif choisi suffit, sans texte libre.
        incident.write({"public_notice_reason": False, "public_notice_ground": "rapid_action"})
        self.assertTrue(incident.register_complete, incident.register_gaps)
        self._permis(incident.action_close, "clore avec le motif choisi, sans texte libre")
        self.assertEqual(incident.state, "closed")
        # Le texte libre suffit aussi, sans motif choisi.
        libre = self._complet(public_notice_given=True, public_notice_date=self.today,
                              public_notice_reason="zz-raison de l'avis public")
        self._permis(libre.action_close, "clore avec la raison libre de l'avis public, sans motif choisi")
        self.assertEqual(libre.state, "closed")

    def test_une_mesure_seulement_prevue_ne_suffit_pas_a_clore(self):
        """Art. 7, 8° : les mesures PRISES."""
        prevue = [(0, 0, {"name": "zz-mesure prévue", "measure_type": "prevention",
                          "date_planned": self.today + timedelta(days=30)})]
        incident = self._complet(measure_ids=prevue)
        self.assertIn("mesures prises (8°)", incident.register_gaps)
        self._refuse(incident.action_close, "mesures prises (8°)", "aucune des mesures consignées n'est faite")
        incident.measure_ids.write({"state": "in_progress"})
        self._refuse(incident.action_close, "mesures prises (8°)")
        # Une mesure faite dont le nom n'est que des espaces n'en est pas une.
        incident.measure_ids.write({"state": "done", "name": "   "})
        self._refuse(incident.action_close, "mesures prises (8°)")
        self.assertNotEqual(incident.state, "closed")
        # Témoin positif : la mesure faite, l'entrée se clôt.
        incident.measure_ids.write({"name": "zz-mesure faite", "date_done": self.today})
        self.assertTrue(incident.register_complete, incident.register_gaps)
        incident.action_close()
        self.assertEqual(incident.state, "closed")

    def test_un_nombre_negatif_ne_vaut_pas_un_nombre_de_personnes(self):
        incident = self._complet()
        # Par l'ORM, un nombre négatif ne s'écrit pas.
        self._refuse(lambda: incident.write({"subject_count": -3}), "négatif")
        self._refuse(lambda: incident.write({"subject_count_quebec": -1}), "négatif")
        self._refuse(lambda: self._complet(subject_count=-3, subject_count_quebec=0), "négatif")
        # Une ligne d'avant, que la base porterait déjà : la clôture la refuse.
        incident.flush_recordset()
        self.env.cr.execute("UPDATE privacy_incident SET subject_count = -3, subject_count_quebec = 0 WHERE id = %s",
                            (incident.id,))
        incident.invalidate_recordset()
        self._refuse(incident.action_close, "personnes concernées (5°)")
        self.assertNotEqual(incident.state, "closed")

    def test_des_espaces_ne_sont_pas_un_contenu(self):
        """Des espaces ne sont pas un contenu."""
        incident = self._complet(serious_harm_risk="no", cai_notification_date=False, subjects_notification_date=False)
        for champ, attendu in (("circumstances", "circonstances (2°)"),
                               ("risk_rationale", "motifs de la conclusion (6°)"),
                               ("pi_description", "renseignements visés (1°)")):
            valeur = incident[champ]
            incident.write({champ: " \n\t "})
            self.assertIn(attendu, incident.register_gaps, champ)
            self._refuse(incident.action_close, attendu)
            incident.write({champ: valeur})
        # La raison de l'impossibilité, la précision de la survenance : mêmes exigences.
        incident.write({"pi_description": False, "pi_description_unknown": True, "pi_unknown_reason": "  "})
        self._refuse(incident.action_close, "renseignements visés (1°)")
        incident.write({"pi_unknown_reason": "zz-raison de l'impossibilité",
                        "occurrence_date": False, "occurrence_date_note": "   "})
        self._refuse(incident.action_close, "survenance (3°)")
        incident.write({"occurrence_date_note": "zz-au cours de l'automne"})
        incident.action_close()
        self.assertEqual(incident.state, "closed")


# ======================================================================================
# Le contenu d'une entrée close
# ======================================================================================
@tagged("post_install", "-at_install", "registre_incidents")
class TestEntreeClose(RelectureCase):

    def test_les_mesures_d_une_entree_close_ne_se_suppriment_ni_ne_se_reecrivent(self):
        """Par un rôle Vie privée ordinaire."""
        close = self._clos()
        mesures = self._par(self.simple, close.measure_ids)
        self._refuse(mesures.unlink, "close", "personne responsable")
        self._refuse(lambda: mesures[0].write({"name": "zz-réécrite"}), "close")
        self._refuse(lambda: mesures[0].write({"state": "planned"}), "close")
        self._refuse(lambda: mesures.sudo().unlink(), "close")
        FIGEES = "ses mesures ne se modifient ni ne se suppriment plus"
        prevention = mesures.filtered(lambda m: m.measure_type == "prevention")
        self.assertEqual(len(prevention), 1, "la mesure de prévention de l'essai a disparu : l'essai ne mesure rien")
        for ensemble in (prevention, prevention.sudo()):  # le mode sudo ne prête pas le rôle
            self._refuse(ensemble.unlink, FIGEES, "personne responsable")
            self._refuse(lambda e=ensemble: e.write({"name": "zz-réécrite"}), FIGEES, "personne responsable")
        # Par l'écriture de l'entrée (les commandes imbriquées du formulaire) : pareil.
        simple = self._par(self.simple, close)
        self._refuse(lambda: simple.write({"measure_ids": [(2, close.measure_ids[0].id)]}), "close")
        self._refuse(lambda: simple.write({"measure_ids": [(5,)]}), "close")
        self._refuse(lambda: simple.write({"measure_ids": [(1, close.measure_ids[0].id, {"name": "zz-réécrite"})]}),
                     "close")
        # Déplacer une mesure vers une entrée close, ou hors d'elle : pareil.
        ouverte = self._complet()
        self._refuse(lambda: mesures[0].write({"incident_id": ouverte.id}), "close")
        self._refuse(lambda: self._par(self.simple, ouverte.measure_ids[0]).write({"incident_id": close.id}), "close")
        close.invalidate_recordset()
        self.assertEqual(close.state, "closed")
        self.assertEqual(close.measure_ids.mapped("name"), ["zz-mesure de confinement", "zz-mesure de prévention"])
        self.assertTrue(close.register_complete)

    def test_la_personne_responsable_reecrit_une_mesure_et_le_fil_garde_l_ancien_contenu(self):
        close = self._clos()
        confinement = close.measure_ids.filtered(lambda m: m.measure_type == "containment")
        prevention = close.measure_ids - confinement
        confinement.write({"name": "zz-confinement précisé"})
        self.assertEqual(confinement.name, "zz-confinement précisé")
        notes = self._notes(close)
        modifiee = [n for n in notes if "Mesure modifiée" in n]
        self.assertTrue(modifiee, notes)
        self.assertIn("zz-mesure de confinement", modifiee[0], "l'ancien contenu")
        self.assertIn("zz-confinement précisé", modifiee[0], "le nouveau contenu")
        self.assertIn("zz-détail de la mesure", modifiee[0])
        # Supprimer une mesure qui ne retire rien à l'entrée : permis à elle, et consigné.
        prevention.unlink()
        supprimee = [n for n in self._notes(close) if "Mesure supprimée" in n]
        self.assertTrue(supprimee)
        self.assertIn("zz-mesure de prévention", supprimee[0])
        self.assertEqual(close.state, "closed")
        self.assertTrue(close.register_complete)

    def test_une_ecriture_qui_viderait_une_entree_close_est_refusee_pour_tous(self):
        close = self._clos()
        faite = close.measure_ids.filtered(lambda m: m.state == "done")
        # La personne responsable non plus ne retire pas la seule mesure faite : il faut rouvrir.
        self._refuse(faite.unlink, "close", "incomplète", "mesures prises (8°)")
        self._refuse(lambda: faite.write({"state": "planned"}), "incomplète", "mesures prises (8°)")
        self._refuse(lambda: close.write({"measure_ids": [(2, faite.id)]}), "incomplète")
        for vals, manque in (({"circumstances": False}, "circonstances (2°)"),
                             ({"risk_rationale": "  "}, "motifs de la conclusion (6°)"),
                             ({"pi_description": False}, "renseignements visés (1°)"),
                             ({"subjects_notification_date": False}, "avis aux personnes concernées (7°)"),
                             ({"cai_notification_date": False}, "avis à la Commission (7°)"),
                             ({"serious_harm_risk": "undetermined"}, "conclusion sur le préjudice sérieux (6°)"),
                             ({"subject_count": 0, "subject_count_quebec": 0}, "personnes concernées (5°)")):
            for qui in (self.officer, self.simple):
                self._refuse(lambda v=vals, q=qui: self._par(q, close).write(v), "close", "incomplète", manque)
        close.invalidate_recordset()
        self.assertEqual(close.state, "closed")
        self.assertTrue(close.register_complete, close.register_gaps)
        self.assertEqual(close.circumstances, "zz-circonstances de l'essai")
        # Témoins positifs : une écriture qui ne retire rien passe, et réécrire « clos » aussi.
        self._par(self.simple, close).write({"title": "zz-titre précisé", "circumstances": "zz-circonstances précisées"})
        self._par(self.simple, close).write({"state": "closed"})
        self.assertEqual(close.title, "zz-titre précisé")

    def test_une_entree_close_deja_incomplete_se_complete_librement(self):
        """Une entrée close avant le contrôle de clôture : on la complète, on ne lui retire rien."""
        close = self._clos()
        close.flush_recordset()
        self.env.cr.execute("UPDATE privacy_incident SET risk_rationale = NULL WHERE id = %s", (close.id,))
        close.invalidate_recordset()
        simple = self._par(self.simple, close)
        self._permis(lambda: simple.write({"title": "zz-titre d'une entrée déjà incomplète"}),
                     "écrire sur une entrée close qui était déjà incomplète")
        self._refuse(lambda: simple.write({"circumstances": False}), "incomplète", "circonstances (2°)")
        self._permis(lambda: simple.write({"risk_rationale": "zz-motifs retrouvés"}),
                     "compléter une entrée close qui était déjà incomplète")
        self.assertEqual(close.risk_rationale, "zz-motifs retrouvés")

    def test_rouvrir_puis_reclore_repasse_par_le_controle(self):
        close = self._clos()
        close.action_reopen()
        close.write({"risk_rationale": False})
        self._refuse(close.action_close, "motifs de la conclusion (6°)")

    def test_une_entree_rouverte_garde_la_trace_de_ce_qu_on_lui_reecrit(self):
        """Rouvrir reste permis au rôle Vie privée : ce qu'on réécrit ensuite laisse l'ancien contenu."""
        close = self._clos()
        close.write({"sensitivity_analysis": "zz-analyse de la sensibilité", "cause": "zz-cause connue",
                     "contact_details": "zz-coordonnées publiées"})
        self.env.cr.flush()
        simple = self._par(self.simple, close)
        simple.action_reopen()
        self.assertTrue(self._suivi(close, "state"), "la réouverture est suivie")
        confinement = self._par(self.simple, close.measure_ids.filtered(lambda m: m.measure_type == "containment"))
        confinement.write({"name": "zz-réécrite après réouverture", "description": False})
        modifiee = [n for n in self._notes(close) if "Mesure modifiée" in n]
        self.assertTrue(modifiee, "réécrire la mesure d'une entrée rouverte ne laissait aucune trace")
        self.assertIn("Avant : zz-mesure de confinement", modifiee[0], "l'ancien contenu")
        self.assertIn("zz-détail de la mesure", modifiee[0], "l'ancien détail")
        self.assertIn("Après : zz-réécrite après réouverture", modifiee[0])
        self.assertNotIn("close ou inscrite par erreur", modifiee[0], "l'entrée n'est plus close : la note le dit juste")
        message = close.sudo().message_ids.filtered(lambda m: "zz-réécrite après réouverture" in (m.body or ""))[:1]
        self.assertEqual(message.author_id, self.simple.partner_id)
        # Les champs du registre et des avis qu'on vide : suivis, avec l'ancienne valeur.
        simple.write({"sensitivity_analysis": False, "cause": False, "contact_details": False})
        for champ, ancienne in (("sensitivity_analysis", "zz-analyse de la sensibilité"),
                                ("cause", "zz-cause connue"), ("contact_details", "zz-coordonnées publiées")):
            lignes = self._suivi(close, champ)
            self.assertTrue(lignes, "le champ %s n'est pas suivi" % champ)
            self.assertEqual(lignes[0].old_value_text or lignes[0].old_value_char, ancienne)
        # Témoin : changer l'ordre des lignes ne change rien de ce que le registre montre.
        avant = len(self._notes(close))
        confinement.write({"sequence": 99})
        self.assertEqual(len(self._notes(close)), avant, "une note pour un changement d'ordre : du bruit")

    def test_supprimer_une_mesure_laisse_sa_trace_meme_sur_une_entree_ouverte(self):
        ouverte = self._complet()
        self._par(self.simple, ouverte.measure_ids.filtered(lambda m: m.measure_type == "prevention")).unlink()
        supprimee = [n for n in self._notes(ouverte) if "Mesure supprimée" in n]
        self.assertTrue(supprimee, "la suppression d'une mesure ne laissait aucune trace")
        self.assertIn("zz-mesure de prévention", supprimee[0])
        message = ouverte.sudo().message_ids.filtered(lambda m: "zz-mesure de prévention" in (m.body or ""))[:1]
        self.assertEqual(message.author_id, self.simple.partner_id)

    def test_ajouter_une_mesure_a_une_entree_close_est_permis_et_consigne(self):
        close = self._clos()
        self._par(self.simple, close).write({"measure_ids": [(0, 0, {"name": "zz-mesure d'après la clôture"})]})
        self.assertIn("zz-mesure d'après la clôture", close.measure_ids.mapped("name"))
        ajoutee = [n for n in self._notes(close) if "Mesure ajoutée" in n]
        self.assertTrue(ajoutee)
        self.assertIn("zz-mesure d'après la clôture", ajoutee[0])

    def test_les_elements_du_registre_sont_suivis_au_fil(self):
        """Vider un champ ne laissait pas toujours de trace."""
        fin = self.today - timedelta(days=1)
        incident = self._complet(awareness_date_end=fin, occurrence_date_note="zz-précision",
                                 public_notice_given=True, public_notice_date=self.today,
                                 public_notice_ground="rapid_action", public_notice_reason="zz-raison")
        self._par(self.simple, incident).write({
            "awareness_date_end": False, "occurrence_date_note": False, "public_notice_date": False,
            "public_notice_ground": False, "public_notice_reason": False,
            "subject_count_quebec": 3, "subject_count_is_estimate": True})
        for champ in ("awareness_date_end", "occurrence_date_note", "public_notice_date", "public_notice_ground",
                      "public_notice_reason", "subject_count_quebec", "subject_count_is_estimate"):
            lignes = self._suivi(incident, champ)
            self.assertTrue(lignes, "le champ %s n'est pas suivi" % champ)
            self.assertEqual(lignes[0].mail_message_id.author_id, self.simple.partner_id, champ)

    def test_avancer_le_terme_est_reserve_et_suivi(self):
        """Effacer la fin de période libérait une entrée ancienne, sans trace."""
        il_y_a_six_ans = self.today - relativedelta(years=6)
        fin = self.today - relativedelta(years=2)
        ancienne = self._inscrite_le(
            self._entree(awareness_date=il_y_a_six_ans, awareness_date_end=fin), il_y_a_six_ans)
        self.assertEqual(ancienne.register_kept_until, fin + relativedelta(years=5))
        simple = self._par(self.simple, ancienne)
        self._refuse(lambda: simple.write({"awareness_date_end": False}), "avancerait", "personne responsable")
        self._refuse(lambda: simple.write({"awareness_date_end": fin - timedelta(days=1)}), "avancerait")
        self._refuse(lambda: simple.sudo().write({"awareness_date_end": False}), "avancerait")
        self.assertEqual(ancienne.awareness_date_end, fin)
        self._refuse(lambda: simple.write({"active": False}), "archivée")
        # Témoin positif : reculer le terme (une période plus longue) est permis à tous.
        simple.write({"awareness_date_end": fin + timedelta(days=1)})
        # Témoin positif : la personne responsable corrige, et le fil le garde. (Le suivi
        # d'Odoo regroupe les écritures d'une même transaction : on clôt celle d'avant.)
        self.env.cr.flush()
        ancienne.write({"awareness_date_end": False})
        self.assertFalse(ancienne.awareness_date_end)
        lignes = self._suivi(ancienne, "awareness_date_end")
        self.assertTrue(lignes, "le changement de la fin de période est suivi")
        self.assertEqual(lignes[0].mail_message_id.author_id, self.officer.partner_id)

    def test_corriger_une_date_qui_n_avance_pas_le_terme_reste_ouvert_a_tous(self):
        """Une entrée inscrite aujourd'hui : le plancher d'inscription la tient, la date se corrige."""
        incident = self._entree()
        self._par(self.simple, incident).write({"awareness_date": self.today - timedelta(days=20)})
        self.assertEqual(incident.awareness_date, self.today - timedelta(days=20))
        self.assertEqual(incident.register_kept_until, self.today + relativedelta(years=5))


# ======================================================================================
# Le terme, jugé en UTC ; les messages ; le lot mixte
# ======================================================================================
@tagged("post_install", "-at_install", "registre_incidents")
class TestTermeEtMessages(RelectureCase):

    def test_le_fuseau_du_contexte_n_avance_pas_le_terme(self):
        """`with_context(tz="Pacific/Kiritimati")` supprimait le dernier jour."""
        incident = self._inscrite_le(self._entree(awareness_date=datetime.date(2021, 6, 15)), "2021-06-10")
        with freeze_time("2026-06-15 12:00:00"):
            self.assertEqual(incident._register_kept_until(), datetime.date(2026, 6, 15))
            for fuseau in ("Pacific/Kiritimati", "Pacific/Auckland", "America/Toronto", "Etc/GMT+12", False):
                ailleurs = incident.with_context(tz=fuseau)
                self._refuse(ailleurs.unlink, "cinq ans")
                self._refuse(lambda a=ailleurs: a.write({"active": False}), "archivée")
        self.assertTrue(incident.exists())
        self.assertTrue(incident.active)
        # Témoin positif : le lendemain UTC, l'entrée se libère, quel que soit le fuseau du contexte.
        with freeze_time("2026-06-16 00:30:00"):
            try:
                incident.with_context(tz="Etc/GMT+12").unlink()
            except UserError as erreur:
                self.fail("le terme échu en UTC est encore retenu sous un fuseau en retard : %s" % erreur)
        self.assertFalse(incident.exists())

    def test_le_jour_de_l_inscription_se_lit_en_utc(self):
        """Inscrite à 23 h 30 UTC : son plancher ne glisse pas au lendemain sous un fuseau en avance."""
        incident = self._inscrite_le(self._entree(awareness_date=datetime.date(2015, 1, 1)), "2021-06-10 23:30:00")
        self.assertEqual(incident.with_context(tz="Pacific/Kiritimati")._register_kept_until(),
                         datetime.date(2026, 6, 10))
        self.assertEqual(incident.with_context(tz="Etc/GMT+12")._register_kept_until(), datetime.date(2026, 6, 10))

    def test_un_lot_mixte_ne_s_archive_pas(self):
        """L'archivage d'un lot ne se juge pas sur sa première entrée."""
        echue = self._entree_echue(title="zz-échue")
        gardee = self._entree(title="zz-gardée")
        for lot in (echue | gardee, gardee | echue):
            message = self._refuse(lambda l=lot: l.write({"active": False}), "archivée")
            self.assertIn("zz-gardée", message, "le refus nomme l'entrée que le registre retient")
        self.assertTrue(echue.active)
        self.assertTrue(gardee.active)

    def test_le_refus_de_naitre_archivee_dit_les_deux_regles(self):
        """La date citée est le plancher d'inscription, pas l'article 8 seul."""
        message = self._refuse(lambda: self._entree(active=False), "archivée", "art. 8", "inscription",
                               "règle de ce registre")
        self.assertIn(self._date(self.today + relativedelta(years=5)), message)

    def test_le_refus_d_archiver_ne_dit_plus_que_l_entree_quitte_la_copie(self):
        """La copie du registre garde les archivées."""
        message = self._refuse(lambda: self._entree().write({"active": False}), "archivée", "listes")
        self.assertNotIn("copie", message)

    def test_la_fiche_montre_la_date_que_la_garde_applique(self):
        recente = self._entree(awareness_date=self.today - timedelta(days=10))
        self.assertEqual(recente.register_retention_until, self.today - timedelta(days=10) + relativedelta(years=5))
        self.assertEqual(recente.register_kept_until, self.today + relativedelta(years=5))
        self.assertEqual(recente.register_kept_until, recente._register_kept_until())


# ======================================================================================
# L'avis à la Commission et les documents
# ======================================================================================
@tagged("post_install", "-at_install", "registre_incidents")
class TestDocumentsRelecture(RelectureCase):

    QUEBEC = "Dont personnes qui résident au Québec"
    DIFFERE = "7° Avis aux personnes différé tant qu'il serait susceptible d'entraver une enquête"

    def test_le_nombre_de_residents_du_quebec_ne_s_imprime_que_confirme(self):
        """L'avis imprimait « 0 » résident du Québec que personne n'avait saisi."""
        incident = self._complet(subject_count_quebec=0, subject_count_quebec_confirmed=False)
        self._refuse(lambda: self._html(self.CAI, incident), "article 3", "résident au Québec", "confirmé")
        self.assertFalse(incident._report_subject_count_quebec_text(),
                         "le document n'imprime aucun nombre que personne n'a confirmé, pas même « 0 »")
        # Un nombre saisi ne se confirme pas tout seul.
        incident.write({"subject_count_quebec": 9})
        self._refuse(lambda: self._html(self.CAI, incident), "résident au Québec")
        self.assertFalse(incident._report_subject_count_quebec_text())
        # Témoins positifs : confirmé, il s'imprime, zéro compris.
        incident.write({"subject_count_quebec_confirmed": True})
        self.assertEqual(self._rangee(self._html(self.CAI, incident), self.QUEBEC), "9")
        incident.write({"subject_count_quebec": 0})
        self.assertEqual(self._rangee(self._html(self.CAI, incident), self.QUEBEC), "0")
        # L'approximation vaut pour les deux nombres (art. 3, 7° : « une approximation de ces nombres »).
        incident.write({"subject_count_quebec": 9, "subject_count_is_estimate": True})
        self.assertEqual(self._rangee(self._html(self.CAI, incident), self.QUEBEC), "9 (approximatif)")

    def test_plus_de_residents_du_quebec_que_de_personnes_est_refuse(self):
        incident = self._complet()
        self._refuse(lambda: incident.write({"subject_count": 5, "subject_count_quebec": 50}), "ne peut pas dépasser")
        self._refuse(lambda: incident.write({"subject_count_quebec": 13}), "ne peut pas dépasser")
        self._refuse(lambda: incident.write({"subject_count": 8}), "ne peut pas dépasser")
        self._refuse(lambda: self._complet(subject_count=5, subject_count_quebec=50), "ne peut pas dépasser")
        self.assertEqual((incident.subject_count, incident.subject_count_quebec), (12, 9))
        incident.write({"subject_count": 20, "subject_count_quebec": 20})
        self.assertEqual((incident.subject_count, incident.subject_count_quebec), (20, 20))

    def test_les_nombres_d_un_avis_recu_se_gardent_mais_l_avis_a_la_commission_les_refuse(self):
        """La réception d'un avis de mandataire ne doit pas échouer sur des nombres incohérents."""
        vals = self._valeurs_completes(subject_count=5, subject_count_quebec=50, processor_notice_locked=True)
        recu = self._permis(lambda: self.env["privacy.incident"].sudo().with_context(lang="fr_CA").create(vals),
                            "recevoir l'avis d'un mandataire dont les nombres ne se tiennent pas")
        self.assertEqual((recu.subject_count, recu.subject_count_quebec), (5, 50))
        self._refuse(lambda: self._html(self.CAI, recu), "ne dépasse pas")

    def _differe(self, **extra):
        return self._complet(subjects_notification_date=False, subjects_notification_timeframe="zz-après l'enquête",
                             notification_deferred_investigation=True, **extra)

    def test_oui_se_lit_en_francais_dans_les_deux_documents(self):
        """« Yes » sortait en anglais dans l'avis à la Commission et la copie du registre."""
        incident = self._differe()
        avis = self._html(self.CAI, incident)
        self.assertEqual(self._rangee(
            avis, "Avis différé tant qu'il serait susceptible d'entraver une enquête (art. 3.5, troisième alinéa)"), "Oui")
        copie = self._html(self.REGISTRE, incident)
        self.assertEqual(self._rangee(
            copie, self.DIFFERE), "Oui")
        for page in (avis, copie):
            self.assertNotRegex(page, r">\s*Yes\s*<")
        # En anglais, le mot anglais ; avec une précision, la précision.
        self.assertEqual(self._rangee(
            self._html(self.CAI, incident, lang="en_US"),
            "Notice deferred while it would hinder an investigation (s. 3.5, third paragraph)"), "Yes")
        precise = self._differe(notification_deferral_note="zz-enquête du service de police")
        self.assertEqual(self._rangee(
            self._html(self.REGISTRE, precise), self.DIFFERE),
            "zz-enquête du service de police")
        # Sans report, la rangée ne s'imprime pas.
        self.assertIsNone(self._rangee(
            self._html(self.REGISTRE, self._complet()), self.DIFFERE))

    def test_le_delai_ne_s_imprime_pas_quand_les_personnes_sont_avisees(self):
        """Art. 3, 9° : la date OU le délai envisagé."""
        avise = self._complet(subjects_notification_timeframe="zz-d'ici dix jours")
        page = self._html(self.CAI, avise)
        self.assertNotIn("zz-d'ici dix jours", page)
        self.assertIsNone(self._rangee(page, "Délai d'exécution envisagé"))
        self.assertEqual(self._rangee(page, "Date où les personnes ont été avisées"),
                         self._date(self.today - timedelta(days=2)))
        # Témoin positif : pas encore avisées, le délai s'imprime.
        a_venir = self._complet(subjects_notification_date=False, subjects_notification_timeframe="zz-d'ici dix jours")
        self.assertEqual(self._rangee(self._html(self.CAI, a_venir), "Délai d'exécution envisagé"), "zz-d'ici dix jours")
        # Un avis public pour agir rapidement n'avise pas les personnes : le délai reste dû à l'avis.
        rapide = self._complet(subjects_notification_date=False, public_notice_given=True,
                               public_notice_date=self.today, public_notice_ground="rapid_action")
        self._refuse(lambda: self._html(self.CAI, rapide), "le délai envisagé (9°)")

    def test_la_copie_dit_la_date_que_la_garde_applique_et_la_regle_qui_joue(self):
        """La copie dit la date que la garde applique, et la règle qui joue."""
        libelle = "Conservation au registre jusqu'au"
        # Inscrite aujourd'hui : c'est la règle du registre (cinq ans après l'inscription) qui tient.
        recente = self._complet()
        texte = self._rangee(self._html(self.REGISTRE, recente), libelle)
        self.assertIn(self._date(self.today + relativedelta(years=5)), texte)
        self.assertIn("inscription", texte)
        self.assertIn("règle de ce registre", texte)
        self.assertNotIn(self._date(recente.register_retention_until), texte)
        # Inscrite il y a longtemps, connue sur une période qui finit plus tard : c'est l'article 8.
        fin = self.today - relativedelta(years=1)
        ancienne = self._inscrite_le(
            self._entree(awareness_date=self.today - relativedelta(years=6), awareness_date_end=fin),
            self.today - relativedelta(years=6))
        texte = self._rangee(self._html(self.REGISTRE, ancienne), libelle)
        self.assertIn(self._date(fin + relativedelta(years=5)), texte)
        self.assertIn("art. 8", texte)
        self.assertNotIn("règle de ce registre", texte)

    def test_l_avis_a_la_commission_nomme_la_personne_a_contacter_selon_le_reglement(self):
        """Art. 3, 2° : le nom et les coordonnées de la personne à contacter."""
        self.officer.partner_id.email = "zz Personne À Contacter <zz-rprp-essai@example.invalid>"
        page = self._html(self.CAI, self._complet())
        self.assertIn("2. Personne à contacter au sein de l'organisation relativement à l'incident", page)
        coordonnees = self._rangee(page, "Coordonnées")
        self.assertIn("zz-rprp-essai@example.invalid", coordonnees)
        self.assertNotIn("zz Personne À Contacter", coordonnees, "l'adresse seule, pas la forme « Nom <adresse> »")

    def test_l_avis_a_la_commission_exige_la_personne_a_contacter_et_ses_coordonnees(self):
        """La personne à contacter et ses coordonnées sont exigées (art. 3, 2°)."""
        sans_personne = self._complet(contact_person_id=False)
        self._refuse(lambda: self._html(self.CAI, sans_personne), "article 3", "la personne à contacter", "(2°)")
        sans_coordonnees = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "zz-personne sans coordonnées", "login": "zz-sans-coordonnees-essai",
            "groups_id": [(6, 0, [self.env.ref("base.group_user").id])]})
        sans_coordonnees.partner_id.write({"email": False, "phone": False, "mobile": False})
        incident = self._complet(contact_person_id=sans_coordonnees.id, contact_details="   ")
        self._refuse(lambda: self._html(self.CAI, incident), "la personne à contacter", "(2°)")
        # Témoin positif : les coordonnées à publier de la fiche suffisent.
        incident.write({"contact_details": "zz-renseignements@example.invalid"})
        self.assertIn("zz-renseignements@example.invalid", self._rangee(self._html(self.CAI, incident), "Coordonnées"))

    def test_l_avis_aux_personnes_ne_se_produit_que_s_il_y_a_risque_serieux(self):
        """Pas d'avis aux personnes sans risque de préjudice sérieux (art. 5)."""
        for risque in ("no", "undetermined"):
            incident = self._complet(serious_harm_risk=risque)
            self._refuse(lambda i=incident: self._html(self.PERSONNES, i), "article 5", "risque de préjudice sérieux")
        self.assertIn("zz-changer son mot de passe", self._html(self.PERSONNES, self._complet()))

    def test_l_avis_a_la_commission_refuse_sans_mesure(self):
        """Pas d'avis à la Commission sans mesure (art. 3, 10°)."""
        incident = self._complet(measure_ids=[])
        self._refuse(lambda: self._html(self.CAI, incident), "article 3", "les mesures prises ou envisagées (10°)")
        # Témoin positif : une mesure seulement prévue suffit à l'AVIS (« prises ou envisagées »).
        incident.write({"measure_ids": [(0, 0, {"name": "zz-mesure envisagée", "measure_type": "mitigation",
                                                "date_planned": self.today + timedelta(days=7)})]})
        self.assertIn("zz-mesure envisagée", self._html(self.CAI, incident))

    def test_des_espaces_ne_font_pas_le_contenu_d_un_avis(self):
        incident = self._complet()
        incident.write({"circumstances": "  \n "})
        self._refuse(lambda: self._html(self.CAI, incident), "les circonstances (4°)")
        self._refuse(lambda: self._html(self.PERSONNES, incident), "les circonstances (2°)")


# ======================================================================================
# C. Les traductions : ce que la base porte après la montée
# ======================================================================================
@tagged("post_install", "-at_install", "registre_incidents")
class TestMigrationRelecture(RelectureCase):
    """18.0.1.3.0 : le témoin « entrée complète », stocké, suit les règles de clôture."""

    def _migration(self):
        import importlib.util
        from odoo.modules.module import get_module_path
        chemin = get_module_path("privacy_incident") + "/migrations/18.0.1.3.0/post-migrate.py"
        spec = importlib.util.spec_from_file_location("zz_migration_essai_tour2", chemin)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module.migrate

    def _stocke(self, incident):
        self.env.cr.execute(
            "SELECT register_complete, COALESCE(register_gaps, ''), state FROM privacy_incident WHERE id = %s",
            (incident.id,))
        return self.env.cr.fetchone()

    def test_la_montee_recalcule_le_temoin_d_une_entree_d_avant(self):
        close = self._clos()
        temoin = self._complet(title="zz-témoin resté complet")
        self.env.flush_all()
        # L'état d'avant : une entrée close « complète » selon l'ancienne règle, ses mesures
        # seulement prévues. Posé par SQL : l'ORM refuse maintenant de le faire.
        self.env.cr.execute("UPDATE privacy_incident_measure SET state = 'planned' WHERE incident_id = %s",
                            (close.id,))
        self.env.invalidate_all()
        self.assertEqual(self._stocke(close), (True, "", "closed"), "la colonne stockée dit encore « complète »")
        avant = self._compteurs_d_envoi()
        messages = len(close.sudo().message_ids)
        migrate = self._migration()
        migrate(self.env.cr, None)  # installation neuve : rien à faire
        self.assertEqual(self._stocke(close), (True, "", "closed"))
        migrate(self.env.cr, "18.0.1.2.0")
        self.assertEqual(
            self._stocke(close),
            (False, "mesures prises (8°) : aucune des mesures consignées n'est faite", "closed"),
            "le témoin dit ce qui manque, et l'état de l'entrée n'est pas touché")
        self.assertEqual(self._stocke(temoin)[:2], (True, ""), "une entrée complète le reste")
        migrate(self.env.cr, "18.0.1.2.0")  # se rejoue sans effet
        self.env.flush_all()
        self.env.invalidate_all()
        self.assertEqual(self._stocke(close)[0], False)
        self.assertEqual(len(close.sudo().message_ids), messages, "la montée n'écrit rien au fil")
        self.assertEqual(self._compteurs_d_envoi(), avant, "la montée n'envoie rien")


@tagged("post_install", "-at_install", "registre_incidents")
class TestTraductionsRelecture(RelectureCase):

    def test_les_champs_et_l_etat_neufs_se_lisent_en_francais(self):
        Champs = self.env["ir.model.fields"]
        for champ, francais in (
                ("mistake_reason", "Motif de l'inscription par erreur"),
                ("mistake_marked_by_id", "Mention « inscrite par erreur » posée par"),
                ("mistake_marked_on", "Mention « inscrite par erreur » posée le"),
                ("subject_count_quebec_confirmed", "Nombre de personnes résidant au Québec confirmé"),
                ("register_kept_until", "Suppression et archivage refusés jusqu'au")):
            fiche = Champs.search([("model", "=", "privacy.incident"), ("name", "=", champ)], limit=1)
            self.assertTrue(fiche, "le champ %s a disparu : l'essai ne mesure rien" % champ)
            self.assertEqual(fiche.with_context(lang="fr_CA").field_description, francais)
            self.assertTrue(fiche.with_context(lang="fr_CA").help or champ.startswith("mistake_marked"), champ)
        etat = self.env["ir.model.fields.selection"].search([
            ("field_id.model", "=", "privacy.incident"), ("field_id.name", "=", "state"), ("value", "=", "mistake")])
        self.assertEqual(etat.with_context(lang="fr_CA").name, "Inscrite par erreur")
        self.assertEqual(etat.with_context(lang="en_US").name, "Recorded by mistake")
        aide = Champs.search([("model", "=", "privacy.incident"), ("name", "=", "subject_count_quebec_confirmed")])
        self.assertIn("zéro compris", aide.with_context(lang="fr_CA").help)

    def test_les_vues_neuves_se_lisent_en_francais(self):
        Incident = self.env["privacy.incident"].with_user(self.officer).with_context(lang="fr_CA")
        formulaire = Incident.get_view(self.env.ref("privacy_incident.view_privacy_incident_form").id, "form")["arch"]
        for attendu in ("Inscrite par erreur", "Cette entrée a été inscrite par erreur.",
                        "Marquer « inscrite par erreur »", "Lever la mention « inscrite par erreur »",
                        "Pourquoi cette entrée n'aurait pas dû être inscrite"):
            self.assertIn(attendu, html.unescape(formulaire))
        recherche = Incident.get_view(self.env.ref("privacy_incident.view_privacy_incident_search").id, "search")["arch"]
        filtres = {f.get("name"): f.get("string") for f in etree.fromstring(recherche).xpath("//filter")}
        self.assertEqual(filtres.get("filter_mistake"), "Inscrite par erreur")
        self.assertEqual(filtres.get("filter_closed"), "Clos")

    def test_un_refus_neuf_sort_en_francais_et_en_anglais(self):
        incident = self._entree()
        francais = self._refuse(lambda: self._par(self.simple, incident).write({"state": "mistake"}),
                                "Seule la personne responsable de la protection des renseignements personnels")
        self.assertNotIn("Only the person", francais)
        anglais = self._refuse(lambda: incident.with_user(self.simple).with_context(lang="en_US").write(
            {"state": "mistake"}), "Only the person in charge of the protection of personal information")
        self.assertNotIn("Seule", anglais)
