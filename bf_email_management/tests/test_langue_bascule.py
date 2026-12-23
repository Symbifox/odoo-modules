"""La bascule en source anglaise se lit dans les deux langues.

La source du module est anglaise depuis 18.0.11.90.0 ; le français vit dans
`i18n/fr_CA.po`. Les autres essais du module lisent la source (contexte
anglais) : on pourrait livrer un `fr_CA.po` vide ou abîmé et ils passeraient.
Ceux-ci lisent le français RENDU, une famille de textes par essai :

* menu, libellé de champ, valeur de liste, nom d'action, nom de cron (donnée
  `noupdate`) : rangés en base. 🔴 Le français que l'installation ou la montée
  y a déjà posé est EFFACÉ, puis le catalogue livré est rechargé : sans cela,
  l'essai passerait sur une valeur déjà en base, même avec un catalogue vide.
  `test_l_effacement_a_bien_mis_le_francais_a_nu` prouve que l'effacement a
  porté (avant le rechargement, fr_CA lisait l'anglais).
* message `_()` du code (un refus) et motif rendu dans la langue d'un AUTRE que
  l'usager courant (le propriétaire de l'absence) : traductions de code, lues
  dans le fichier. Le cache des traductions de code est vidé : c'est le fichier
  livré qui répond, pas ce qu'un processus en a gardé.

Le lecteur anglophone est en_CA (activée ici) : une base peut ne pas avoir
en_US active. Aucun `lang` n'est posé sur `cls.env` : chaque lecture épingle
sa langue avec `with_context`.

Vider `i18n/fr_CA.po` fait tomber chaque essai de ce fichier, sauf le témoin
d'effacement (qui ne lit que l'anglais).
"""

import re

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged
from odoo.tools.translate import code_translations

from unittest.mock import patch

from odoo.addons.bf_email_management.models.bf_email_imap import ImapConnectionError

from odoo.addons.bf_email_management.models.bf_email_mobile import MAX_BULK_IDS

MODULE = "bf_email_management"
FR = "fr_CA"
EN = "en_CA"

# (table, colonne traduisible, modèle de ir_model_data) : les cinq chemins de
# chargement des familles rangées en base.
TABLES_TRADUITES = (
    ("ir_ui_menu", "name", "ir.ui.menu"),
    ("ir_act_window", "name", "ir.actions.act_window"),
    ("ir_act_server", "name", "ir.actions.server"),
    ("ir_model_fields", "field_description", "ir.model.fields"),
    ("ir_model_fields_selection", "name", "ir.model.fields.selection"),
    # Les vues : leurs termes (`model_terms`) portent aussi des entrées à contexte.
    ("ir_ui_view", "arch_db", "ir.ui.view"),
)


@tagged("post_install", "-at_install")
class TestLangueBascule(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for code in (FR, EN):
            cls.env["res.lang"]._activate_lang(code)
        cr = cls.env.cr
        for table, colonne, modele in TABLES_TRADUITES:
            cr.execute(
                f"""UPDATE {table} t SET {colonne} = t.{colonne} - %s
                      FROM ir_model_data d
                     WHERE d.model = %s AND d.res_id = t.id AND d.module = %s""",
                [FR, modele, MODULE])
        cls.env.invalidate_all()
        cls.env.registry.clear_cache()
        cls.menu = cls.env.ref("bf_email_management.menu_bf_email_all")
        # Le témoin de l'effacement, lu AVANT le rechargement.
        cls.menu_fr_avant_rechargement = cls.menu.with_context(lang=FR).name
        cls.env["ir.module.module"]._load_module_terms([MODULE], [FR], overwrite=True)
        cls.env.invalidate_all()
        cls.env.registry.clear_cache()

    def setUp(self):
        super().setUp()
        # Les traductions de code se relisent dans le fichier livré.
        code_translations.python_translations.clear()

    def _deux_langues(self, lire):
        return lire(EN), lire(FR)

    # ------------------------------------------------------------------
    # Le témoin de l'effacement
    # ------------------------------------------------------------------
    def test_l_effacement_a_bien_mis_le_francais_a_nu(self):
        """Sans ce témoin, les essais de base pourraient lire un français resté
        en base et passer avec un catalogue vide."""
        self.assertEqual(self.menu_fr_avant_rechargement, "All emails")

    # ------------------------------------------------------------------
    # Rangé en base : rechargé depuis le catalogue
    # ------------------------------------------------------------------
    def test_un_menu(self):
        self.assertEqual(
            self._deux_langues(lambda lang: self.menu.with_context(lang=lang).name),
            ("All emails", "Tous les courriels"))

    def test_un_libelle_de_champ(self):
        """Par `fields_get`, le chemin que lit l'interface."""
        self.assertEqual(
            self._deux_langues(lambda lang: self.env["bf.email"].with_context(
                lang=lang).fields_get(["is_muted"])["is_muted"]["string"]),
            ("Muted thread", "Fil en sourdine"))

    def test_une_valeur_de_liste(self):
        champ = self.env["bf.email.rule"]._fields["match_type"]
        self.assertEqual(
            self._deux_langues(lambda lang: dict(champ._description_selection(
                self.env(context=dict(self.env.context, lang=lang))))["all"]),
            ("All conditions (AND)", "Toutes les conditions (ET)"))

    def test_un_nom_d_action(self):
        action = self.env.ref("bf_email_management.bf_email_action_all")
        self.assertEqual(
            self._deux_langues(lambda lang: action.with_context(lang=lang).name),
            ("All emails", "Tous les courriels"))

    def test_un_nom_de_cron_livre_noupdate(self):
        """Un cron est une donnée `noupdate` : son nom anglais vient de la
        migration de la bascule, son français du catalogue."""
        cron = self.env.ref("bf_email_management.ir_cron_sync_imap")
        self.assertEqual(
            self._deux_langues(lambda lang: cron.with_context(lang=lang).name),
            ("Emails: direct IMAP ingestion", "Courriels : ingestion IMAP directe"))

    # ------------------------------------------------------------------
    # Traductions de code
    # ------------------------------------------------------------------
    def test_un_refus_du_code(self):
        """Un `UserError` levé par `_()` parle la langue de qui le reçoit."""
        trop = MAX_BULK_IDS + 50
        rendus = {}
        for lang in (EN, FR):
            with self.subTest(lang=lang), self.assertRaises(UserError) as refus:
                self.env["bf.email"].with_context(lang=lang).mobile_set_handled(
                    [1] * trop, handled=True)
            rendus[lang] = str(refus.exception)
        self.assertEqual(rendus[EN], "Too many emails at once (%d, maximum %d)."
                         % (trop, MAX_BULK_IDS))
        self.assertEqual(rendus[FR], "Trop de courriels d'un coup (%d, maximum %d)."
                         % (trop, MAX_BULK_IDS))

    def _absence_de(self, lang):
        """Une absence en cours, dont le propriétaire lit ``lang``."""
        suffixe = lang.lower()
        owner = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Absente %s" % lang,
            "login": "absente.essai.%s@test.invalid" % suffixe,
            "email": "absente.essai.%s@exemple.test" % suffixe,
            "lang": lang,
            "groups_id": [(6, 0, [self.env.ref("base.group_user").id])],
        })
        account = self.env["bf.email.account"].sudo().create({
            "name": "Boîte essai %s" % lang, "user_id": owner.id,
            "host": "imap.exemple.test", "port": 993,
            "login": owner.email, "password": "x",
        })
        maintenant = fields.Datetime.now()
        absence = self.env["bf.email.absence"].sudo().create({
            "name": "Absence essai %s" % lang,
            "user_id": owner.id,
            "date_from": fields.Datetime.subtract(maintenant, days=1),
            "date_to": fields.Datetime.add(maintenant, days=6),
            "reply_ids": [(0, 0, {"name": "Tout le monde",
                                  "body_html": "<p>Absente.</p>"})],
        })
        courriel = self.env["bf.email"].sudo().create({
            "date": maintenant,
            "email_from": "Client <client.essai@ailleurs.test>",
            "email_to": owner.email,
            "subject": "Question essai %s" % lang,
            "direction": "in",
            "source": "imap",
            "user_id": owner.id,
            "account_id": account.id,
            "raw_headers": "From: client.essai@ailleurs.test\nTo: %s\nReturn-Path: <>"
                           % owner.email,
            "message_id_header": "<absence-essai-%s@test.invalid>" % suffixe,
        })
        return absence, courriel

    def test_le_motif_d_absence_suit_la_langue_du_proprietaire(self):
        """Le motif s'inscrit au journal, souvent depuis la relève (cron) : il
        est rédigé dans la langue du PROPRIÉTAIRE, qui le lira, et non dans
        celle de qui déclenche le calcul."""
        absence, courriel = self._absence_de(FR)
        self.assertEqual(
            absence.with_context(lang=EN)._blocked_reason(courriel),
            "retour nul (rebond ou notification de service)")
        # Et la réciproque : un propriétaire anglophone, un appel en français.
        absence_en, courriel_en = self._absence_de(EN)
        self.assertEqual(
            absence_en.with_context(lang=FR)._blocked_reason(courriel_en),
            "null return path (bounce or service notification)")

    def test_le_journal_ecrit_en_base_la_langue_du_proprietaire(self):
        """Ce que `_send` RANGE en base (le motif du journal automatique) est
        dans la langue du propriétaire, quel que soit le contexte de l'appel."""
        absence, courriel = self._absence_de(FR)
        absence.with_context(lang=EN)._send(courriel)
        journal = self.env["bf.email.auto.log"].sudo().search(
            [("absence_id", "=", absence.id)], limit=1)
        self.assertEqual(journal.state, "skipped")
        self.assertEqual(journal.reason, "mode test : aucun envoi")

    # -- Correctifs faits à la main pendant la bascule ---------------------
    def test_un_refus_imap_se_range_dans_la_langue_du_titulaire(self):
        """La relève (cron) n'a pas de requête : un refus d'hôte rendu par
        `_()` dans une fonction de module sortait en anglais, et se range dans
        `last_error`, lu par le TITULAIRE. Il suit la langue du titulaire."""
        self.env["ir.config_parameter"].sudo().set_param(
            "bf_email.autoriser_hotes_internes", "0")
        for lang, attendu in ((FR, "IMAP refusé pour 127.0.0.1 : serveur interne."),
                              (EN, "IMAP refused for 127.0.0.1: internal server.")):
            absence, _courriel = self._absence_de(lang)
            compte = self.env["bf.email.account"].sudo().search(
                [("user_id", "=", absence.user_id.id)], limit=1)
            compte.host = "127.0.0.1"
            autre = EN if lang == FR else FR
            with self.assertRaises(ImapConnectionError) as refus:
                compte.with_context(lang=autre)._ouvrir_imap()
            self.assertIn(attendu, str(refus.exception))

    def test_le_nom_de_la_tache_de_plainte_suit_la_langue_de_la_societe(self):
        """La tâche se RETROUVE par son nom : il se rend dans la langue de la
        société, pas de qui signale, sinon deux tâches pour un expéditeur."""
        absence, courriel = self._absence_de(EN)
        signaleur = absence.user_id
        signaleur.groups_id = [(4, self.env.ref("project.group_project_user").id)]
        societe = signaleur.company_id
        projet = self.env["project.project"].create({"name": "Plaintes essai"})
        societe.write({"bf_email_complaints_enabled": True,
                       "bf_email_complaint_project_id": projet.id})
        societe.partner_id.lang = FR
        crtc = self.env.ref("bf_email_management.report_authority_crtc")
        brouillon = courriel.with_user(signaleur).with_context(
            lang=EN)._report_stage_complaint(crtc, kind="phish")
        tache = self.env["project.task"].browse(brouillon.res_id)
        self.assertTrue(tache.name.endswith("(hameçonnage)"), tache.name)

    def test_les_invites_gen_suivent_le_lecteur_et_le_message(self):
        """Le résumé dans la langue du lecteur ; la réponse dans celle du
        dernier message reçu. Les deux invites fixaient « en français »."""
        invites = []
        def capter(rec, invite, timeout=None):
            invites.append(invite)
            return ""
        Gen = type(self.env["bf.email"])
        with patch.object(Gen, "_gen_call", capter):
            for lang in (EN, FR):
                _absence, courriel = self._absence_de(lang)
                courriel.with_context(lang=FR if lang == EN else EN).action_gen_summary()
                courriel.action_gen_reply()
        resume_en, reponse_en, resume_fr, _reponse_fr = invites
        self.assertIn("Résume-le en anglais", resume_en)
        self.assertIn("Résume-le en français", resume_fr)
        self.assertIn("dans la langue de ce message", reponse_en)
        self.assertNotIn("en français", reponse_en)

    # Termes JS courts qu'un autre module traduit par un SYNONYME : l'un ou l'autre
    # français reste juste à l'écran. Tout autre écart de sens est refusé.
    SYNONYMES_TOLERES = {
        "Status": {"État", "Statut"},
        "Refresh": {"Actualiser", "Rafraîchir", "Rafraîchissement"},
        "Retry": {"Réessayer", "Nouvelle tentative"},
        "search": {"rechercher", "Rechercher"},
        "Loading…": {"Chargement…", "En cours de chargement..."},
        "No data": {"Aucune donnée", "Pas de données"},
        "View all": {"Voir tous", "Voir tout"},
        "To:": {"À :", "À\u202f:"},
        "Add": {"Ajouter", "Ajoutez"},
        "Keep": {"Garder", "Retenir"},
        "Loading...": {"Chargement...", "En cours de chargement..."},
    }

    def test_aucun_autre_module_ne_traduit_nos_textes_js_autrement(self):
        """Le client web fond les traductions JS de TOUS les modules installés en
        un seul dictionnaire, le dernier chargé gagne : « forward » de web
        donnait « avancer », « Open » de mail « Ouvert » sur un bouton. Chaque texte
        JS du module a un anglais propre, ou le même français (à un synonyme
        toléré près) que tout autre module qui le porte."""
        code_translations.web_translations.clear()
        miens = {m["id"]: m["string"] for m in
                 code_translations.get_web_translations(MODULE, FR)["messages"]}
        self.assertIn("Filed under", miens, "le témoin : nos termes JS sont bien lus")
        autres = self.env["ir.module.module"].search(
            [("state", "=", "installed"), ("name", "!=", MODULE)]).mapped("name")
        conflits = []
        for mod in autres:
            for m in code_translations.get_web_translations(mod, FR)["messages"]:
                ident, ailleurs = m["id"], m["string"]
                if ident not in miens or not ailleurs or ailleurs == miens[ident]:
                    continue
                if {miens[ident], ailleurs} <= self.SYNONYMES_TOLERES.get(ident, set()):
                    continue
                conflits.append(f"{ident!r} : {miens[ident]!r} ici, {ailleurs!r} dans {mod}")
        self.assertFalse(conflits, "\n".join(sorted(conflits)))

    def test_chaque_champ_et_vue_garde_le_francais_de_son_contexte(self):
        """La source anglaise fusionne des français distincts sous une chaîne
        (« Les miennes » des règles et « Les miens » des comptes sous `Mine`) :
        le catalogue porte une entrée `msgctxt` par français d'origine, et Odoo
        applique chacune à SES références. Lu après effacement et rechargement
        du catalogue (setUpClass) : c'est le fichier livré qui répond."""
        import re
        import polib
        from odoo.tools.misc import file_path
        po = polib.pofile(file_path(f"{MODULE}/i18n/fr_CA.po"))
        a_contexte = [e for e in po if e.msgctxt]
        self.assertGreaterEqual(len(a_contexte), 15, "le témoin : des contextes sont livrés")
        lus = 0
        for e in a_contexte:
            for occ, _l in e.occurrences:
                m = re.match(r"(model|model_terms):([\w.]+),(\w+):([\w.]+)$", occ)
                if not m:
                    continue
                genre, _modele, champ, xmlid = m.groups()
                rec = self.env.ref(xmlid)
                if genre == "model":
                    self.assertEqual(rec.with_context(lang=FR)[champ], e.msgstr, (xmlid, e.msgctxt))
                else:
                    trad, _c = rec.get_field_translations(champ, langs=[FR])
                    vals = {t["value"] for t in trad if t["source"] == e.msgid}
                    self.assertEqual(vals, {e.msgstr}, (xmlid, e.msgctxt))
                lus += 1
        self.assertGreaterEqual(lus, 15)
        # ⚠️ La boucle ci-dessus lit ses attentes dans le fichier livré : un catalogue abîmé
        # partout la ferait passer (circulaire). Ces attentes-ci viennent de la source
        # FRANÇAISE d'avant la bascule, écrites ici, indépendantes du catalogue.
        champs = (
            ("bf_email_management.selection__bf_email__status__archived", "name", "Archivé"),
            ("bf_email_management.selection__bf_email__direction__in", "name", "Reçu"),
            ("bf_email_management.selection__bf_email__direction__out", "name", "Envoyé"),
            ("bf_email_management.field_bf_email__status", "field_description", "Statut"),
            ("bf_email_management.field_bf_email__subject", "field_description", "Objet"),
        )
        for xmlid, champ, attendu in champs:
            self.assertEqual(self.env.ref(xmlid).with_context(lang=FR)[champ], attendu, xmlid)
        vues = (
            ("bf_email_management.bf_email_rule_view_search", "Mine", "Les miennes"),
            ("bf_email_management.bf_recipient_group_view_search", "Mine", "Les miens"),
            ("bf_email_management.bf_email_identity_view_search", "Archived", "Archivées"),
            ("bf_email_management.bf_email_rule_view_search", "Inactive", "Inactives"),
        )
        for xmlid, source, attendu in vues:
            trad, _c = self.env.ref(xmlid).get_field_translations("arch_db", langs=[FR])
            self.assertEqual({t["value"] for t in trad if t["source"] == source}, {attendu},
                             (xmlid, source))

    def test_les_recettes_de_regles_suivent_la_personne_qui_les_recoit(self):
        """Le catalogue des recettes était en français dur : un anglophone le
        lisait en français dans l'assistant et recevait des règles françaises.
        Rendu dans la langue de la personne qui reçoit la règle."""
        from odoo.addons.bf_email_management.models.bf_email_rule import RECIPES_BY_KEY
        Rule = self.env["bf.email.rule"].sudo()
        attendus = {FR: ("Je suis seulement en c.c. → hors de la boîte", "Copie conforme"),
                    EN: ("Only in Cc → out of the inbox", "Carbon copy")}
        for lang, (nom, dossier) in attendus.items():
            absence, _courriel = self._absence_de(lang)
            autre = EN if lang == FR else FR
            vals = Rule.with_context(lang=autre)._recipe_to_vals(
                RECIPES_BY_KEY["cc_only"], user=absence.user_id)
            self.assertEqual(vals["name"], nom)
            self.assertEqual(vals["set_folder"], dossier)

    def test_l_avis_au_telephone_suit_le_titulaire(self):
        """La relève (cron) pousse l'avis d'un courriel reçu : il se lit dans la
        langue du TITULAIRE, pas de l'usager du cron."""
        _absence, courriel = self._absence_de(FR)
        courriel.subject = False
        Push = self.env["bf.email.unifiedpush"].with_context(lang=EN)
        envois = []
        module = "odoo.addons.bf_email_management.models.push_transport"
        with patch.object(type(Push), "_devices", lambda self, owner: True), \
                patch.object(type(Push), "_send",
                             lambda self, owner, payload: envois.append(payload)):
            Push._notify_new_emails(courriel)
            with patch(module + ".BATCH_NOTIFY_MAX", 0):
                Push._notify_new_emails(courriel)
        self.assertEqual(envois[0]["body"], "(sans objet)")
        self.assertEqual(envois[1]["title"], "1 nouveaux courriels")
        self.assertEqual(envois[1]["body"], "Synchronisation de la boîte de réception")

    def test_l_avis_remis_en_boite_suit_la_personne(self):
        """Avis collant envoyé par le cron de reprise : dans la langue de la
        personne avisée."""
        _absence, courriel = self._absence_de(FR)
        avis = []
        Bus = type(self.env["bus.bus"])
        with patch.object(Bus, "_sendone",
                          lambda self, cible, genre, charge: avis.append(charge)):
            self.env["bf.email"].with_context(lang=EN)._writeback_pending_notify(courriel)
        self.assertEqual(avis[0]["title"], "Courriels remis en boîte")

    def test_le_titre_du_reacheminement_est_traduit(self):
        """Le titre de la fenêtre « Importer dans un chatter » était écrit en dur."""
        _absence, courriel = self._absence_de(FR)
        self.assertEqual(
            courriel.with_context(lang=FR).action_reroute()["name"],
            "Importer dans un chatter")

    def test_aucun_texte_en_dur_dans_une_expression_de_gabarit(self):
        """Un littéral dans une expression OWL (`t-esc="x or '(sans objet)'"`) n'est
        jamais extrait au catalogue : il restait en français pour un anglophone, et
        aucune relecture ne l'a vu (`'Envoy\\u00e9s: '` échappait même aux
        recherches d'accents). Les textes visibles passent par `_t` dans le composant."""
        import pathlib
        racine = pathlib.Path(__file__).resolve().parent.parent / "static" / "src"
        attribut = re.compile(
            r'(t-esc|t-out|t-att-title|t-att-placeholder|t-att-aria-label|t-att-alt'
            r'|t-att-data-tooltip)="([^"]*)"')
        texte = re.compile(r"[A-Za-zÀ-ÿ]{3,}|\\u[0-9a-fA-F]{4}")
        trouves = []
        for chemin in sorted(racine.rglob("*.xml")):
            for no, ligne in enumerate(chemin.read_text(encoding="utf-8").splitlines(), 1):
                for _attr, expr in attribut.findall(ligne):
                    # Les littéraux se lisent par paires de guillemets, de gauche à droite.
                    if any(texte.search(lit) for lit in re.findall(r"'([^']*)'", expr)):
                        trouves.append("%s:%d %s" % (chemin.name, no, expr))
        self.assertEqual(trouves, [])

