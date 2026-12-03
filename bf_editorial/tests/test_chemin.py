# -*- coding: utf-8 -*-
"""Chemin de publication, finitions à échéance, approbation, version
sœur, garde outrepassable, publication hors de l'atelier.

Chaque essai part d'un état qu'il pose lui-même : la base d'essai peut être une copie
d'une base réelle, et rien de ce qu'elle contient n'est supposé.
"""

from datetime import timedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, new_test_user, tagged

from ..models.version import structure_fingerprint, text_fingerprint


ARTICLE = (
    "<h2>Pourquoi</h2><p>Trois raisons, chiffrées à 42 %.</p>"
    "<p>Voir <a href='/fr/blog/x#ancre'>l'autre billet</a>.</p>"
    "<h2>Comment</h2><ul><li>Un</li><li>Deux</li></ul>"
)


@tagged("post_install", "-at_install")
class TestChemin(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.calendrier = cls.env["bf.editorial.calendar"].create({
            "name": "Chemin essai",
            "require_all_langs": "no",
            "word_floor": 0,
            "require_approval": False,
        })
        cls.Stage = cls.env["bf.editorial.stage"]

    def _entree(self, **valeurs):
        base = {"name": "Entrée chemin", "calendar_id": self.calendrier.id,
                "kind": "social"}
        base.update(valeurs)
        entree = self.env["bf.editorial.entry"].create(base)
        return entree

    def _jalon(self, entree):
        entree.invalidate_recordset()
        return entree.stage_id.milestone

    # --- l'étape suit les faits ---------------------------------------------
    def test_entree_vide_est_une_idee(self):
        self.assertEqual(self._jalon(self._entree()), "idea")

    def test_cadrage_puis_finitions_puis_relecture_puis_pret(self):
        entree = self._entree(hook="Une accroche")
        self.assertEqual(self._jalon(entree), "framing")

        entree.write({"thesis": "Une thèse", "promise": "Une promesse"})
        bloquantes = entree.checklist_ids.filtered("is_blocking")
        if not bloquantes:
            bloquantes = self.env["bf.editorial.checklist"].create({
                "entry_id": entree.id, "name": "Visuel", "is_blocking": True,
            })
        self.assertEqual(self._jalon(entree), "finishing")

        entree.checklist_ids.write({"done": True})
        self.assertEqual(self._jalon(entree), "review",
                         "la QA n'a pas été passée : relecture")

        entree.qa_state = "clean"
        self.assertEqual(self._jalon(entree), "ready")

        entree.scheduled_publish_date = fields.Datetime.now() + timedelta(days=2)
        self.assertEqual(self._jalon(entree), "scheduled")

    def test_abandon_tient(self):
        abandon = self.Stage.search([("milestone", "=", "abandoned")], limit=1)
        entree = self._entree(hook="x", stage_id=abandon.id)
        entree.write({"thesis": "t", "promise": "p"})
        self.assertEqual(self._jalon(entree), "abandoned")

    def test_affirmation_sans_verdict_retient_a_la_verification(self):
        entree = self._entree(thesis="t", promise="p")
        entree.checklist_ids.unlink()
        self.env["bf.editorial.claim"].create({
            "entry_id": entree.id, "name": "Le chiffre est juste",
        })
        self.assertEqual(self._jalon(entree), "checking")
        self.assertTrue(entree.path_next)
        self.assertTrue(entree.path_html)
        self.assertEqual(entree.path_done_count, 3,
                         "cadrage, rédaction (social) et finitions (aucune ligne)")

    # --- âge --------------------------------------------------------------
    def test_age_dans_l_etape(self):
        entree = self._entree(thesis="t", promise="p")
        self.calendrier.write({"aging_warn_days": 3, "aging_alert_days": 6})
        entree.stage_date = fields.Datetime.now() - timedelta(days=4)
        entree.invalidate_recordset()
        self.assertEqual(entree.stage_age_days, 4)
        self.assertEqual(entree.stage_age_level, "warn")
        entree.stage_date = fields.Datetime.now() - timedelta(days=9)
        entree.invalidate_recordset()
        self.assertEqual(entree.stage_age_level, "alert")

    def test_etape_posee_a_la_main_remet_l_age_a_zero(self):
        entree = self._entree(thesis="t", promise="p")
        entree.stage_date = fields.Datetime.now() - timedelta(days=30)
        autre = self.Stage.search([("milestone", "=", "writing")], limit=1)
        entree.stage_id = autre
        entree.invalidate_recordset()
        self.assertEqual(entree.stage_age_days, 0)

    # --- échéances à rebours ---------------------------------------------
    def test_echeance_et_retard(self):
        entree = self._entree(planned_date=fields.Date.today() + timedelta(days=2))
        ligne = self.env["bf.editorial.checklist"].create({
            "entry_id": entree.id, "name": "Visuels", "offset_days": 5,
        })
        self.assertEqual(ligne.deadline, fields.Date.today() - timedelta(days=3))
        self.assertTrue(ligne.is_overdue)
        self.assertIn(ligne, self.env["bf.editorial.checklist"].search(
            [("is_overdue", "=", True), ("entry_id", "=", entree.id)]))
        ligne.done = True
        self.assertFalse(ligne.is_overdue)

    def test_le_gabarit_porte_son_echeance_sur_la_ligne(self):
        gabarit = self.env["bf.editorial.checklist.template"].create({
            "name": "Gabarit J-4 essai", "offset_days": 4, "kind": "social",
        })
        entree = self._entree()
        ligne = entree.checklist_ids.filtered(lambda l: l.name == gabarit.name)
        self.assertEqual(ligne.offset_days, 4)

    # --- approbation -----------------------------------------------------
    def test_approbation_exigee_puis_perimee(self):
        self.calendrier.require_approval = True
        relecteur = new_test_user(
            self.env, login="relecteur_chemin",
            groups="base.group_user,bf_editorial.group_editorial_user",
        )
        entree = self._entree(thesis="t", promise="p", reviewer_id=relecteur.id,
                              qa_state="clean")
        entree.checklist_ids.unlink()
        source = self.env["bf.editorial.version"].create({
            "entry_id": entree.id,
            "lang_id": self.env.ref("base.lang_en").id,
            "is_source": True, "state": "reviewed",
            "structure_fingerprint": structure_fingerprint(ARTICLE),
            "text_fingerprint": text_fingerprint(ARTICLE),
        })
        entree.invalidate_recordset()
        self.assertIn("approval", [c for c, _m in entree._preflight_findings()])
        self.assertEqual(self._jalon(entree), "review")

        entree.with_user(relecteur).action_approve()
        entree.invalidate_recordset()
        self.assertTrue(entree.approval_ok)
        self.assertFalse(entree._preflight_problems())
        self.assertEqual(self._jalon(entree), "ready")

        # Le texte change sans que la structure bouge : on approuvait CE texte.
        reformule = ARTICLE.replace("Trois raisons", "Aucune raison")
        self.assertEqual(structure_fingerprint(reformule), structure_fingerprint(ARTICLE))
        source.text_fingerprint = text_fingerprint(reformule)
        entree.invalidate_recordset()
        self.assertTrue(entree.approval_stale)
        self.assertFalse(entree.approval_ok)
        self.assertEqual(self._jalon(entree), "review")

    def test_un_tiers_ne_peut_pas_approuver(self):
        self.calendrier.require_approval = True
        relecteur = new_test_user(self.env, login="rel_cheminb",
                                  groups="base.group_user,bf_editorial.group_editorial_user")
        tiers = new_test_user(self.env, login="tiers_chemin",
                              groups="base.group_user,bf_editorial.group_editorial_user")
        entree = self._entree(reviewer_id=relecteur.id)
        with self.assertRaises(AccessError):
            entree.with_user(tiers).action_approve()

    def test_demande_de_relecture_puis_approbation_ferme_l_activite(self):
        relecteur = new_test_user(self.env, login="rel_cheminc",
                                  groups="base.group_user,bf_editorial.group_editorial_user")
        entree = self._entree(reviewer_id=relecteur.id)
        entree.action_request_review()
        self.assertEqual(len(entree.activity_ids), 1)
        entree.with_user(relecteur).action_approve()
        self.assertFalse(entree.activity_ids)

    # --- version sœur ----------------------------------------------------
    def test_empreinte_ignore_la_formulation_pas_le_fond(self):
        base = structure_fingerprint(ARTICLE)
        reformule = ARTICLE.replace("Trois raisons", "Trois bonnes raisons")
        self.assertEqual(structure_fingerprint(reformule), base)
        self.assertEqual(
            structure_fingerprint(ARTICLE.replace("/fr/blog/x#ancre", "/en/blog/x")),
            base, "même lien, autre langue de chemin",
        )
        self.assertNotEqual(structure_fingerprint(ARTICLE.replace("42", "43")), base)
        self.assertNotEqual(structure_fingerprint(ARTICLE + "<p>Neuf</p>"), base)
        self.assertNotEqual(
            structure_fingerprint(ARTICLE.replace("Comment", "Combien")), base)
        self.assertFalse(structure_fingerprint("<p> </p>"))
        self.assertEqual(structure_fingerprint(ARTICLE + "<p><br></p>"), base,
                         "une ligne vide de l'éditeur n'est pas du fond")
        avec_image = ARTICLE + "<img src='/a.png' data-original-src='/x.png'/>"
        self.assertEqual(
            structure_fingerprint(avec_image),
            structure_fingerprint(avec_image.replace("/x.png", "/y.png")),
            "un recadrage (data-original-src) n'est pas du fond",
        )

    def test_la_soeur_repasse_a_relire(self):
        fr = self.env.ref("base.lang_fr")
        en = self.env.ref("base.lang_en")
        for lang in (fr, en):
            lang.active = True
        self.calendrier.lang_ids = [(6, 0, (fr | en).ids)]
        self.calendrier.require_all_langs = "yes"
        entree = self._entree(thesis="t", promise="p")
        source = self.env["bf.editorial.version"].create({
            "entry_id": entree.id, "lang_id": fr.id, "is_source": True,
            "state": "reviewed",
            "structure_fingerprint": structure_fingerprint(ARTICLE),
        })
        soeur = self.env["bf.editorial.version"].create({
            "entry_id": entree.id, "lang_id": en.id, "state": "translated",
        })
        soeur.state = "reviewed"
        self.assertFalse(soeur.source_changed)
        entree.invalidate_recordset()
        self.assertTrue(entree.langs_ready)

        source.structure_fingerprint = structure_fingerprint(ARTICLE + "<h2>Neuf</h2>")
        soeur.invalidate_recordset()
        entree.invalidate_recordset()
        self.assertTrue(soeur.source_changed)
        self.assertFalse(entree.langs_ready)
        self.assertIn("langs", [c for c, _m in entree._preflight_findings()])

        soeur.action_mark_reviewed()
        soeur.invalidate_recordset()
        self.assertFalse(soeur.source_changed)

    # --- garde -------------------------------------------------------------
    def test_la_derogation_couvre_maintenant_une_finition(self):
        entree = self._entree(qa_state="clean")
        entree.checklist_ids.unlink()
        self.env["bf.editorial.checklist"].create({
            "entry_id": entree.id, "name": "Visuels", "is_blocking": True,
        })
        entree.invalidate_recordset()
        self.assertFalse(entree.preflight_ok)
        fenetre = self.env["bf.editorial.waiver"].create({
            "entry_id": entree.id,
            "problems": "\n".join(entree._waivable_problems()),
            "reason": "Visuel livré par le client après la sortie.",
        })
        fenetre.action_sign()
        entree.invalidate_recordset()
        self.assertTrue(entree.preflight_ok)

    def test_publier_quand_meme(self):
        entree = self._entree()
        entree.invalidate_recordset()
        self.assertFalse(entree.preflight_ok)
        action = entree.action_open_override()
        fenetre = self.env["bf.editorial.waiver"].browse(action["res_id"])
        self.assertEqual(fenetre.mode, "override")
        self.assertTrue(fenetre.problems)
        with self.assertRaises(UserError):
            fenetre.action_override()
        fenetre.reason = "Actualité : on sort ce soir."
        fenetre.action_override()
        self.assertTrue(entree.published_date)
        self.assertEqual(self._jalon(entree), "published")
        self.assertIn("Actualité", entree.message_ids[0].body)
        self.assertFalse(entree.qa_waived, "outrepasser ne laisse pas de dérogation")

    def test_la_fenetre_de_derogation_s_ouvre_vide(self):
        """Régression de production : la fenêtre naît sans raison. Elle
        plantait sur un NOT NULL ; elle doit s'ouvrir, puis refuser de signer
        sans raison."""
        entree = self._entree(qa_state="findings", qa_findings="[fr_CA] x")
        action = entree.action_open_waiver()
        fenetre = self.env["bf.editorial.waiver"].browse(action["res_id"])
        self.assertEqual(fenetre.mode, "sign")
        with self.assertRaises(UserError):
            fenetre.action_sign()

    def test_publier_quand_meme_exige_la_direction(self):
        redaction = new_test_user(self.env, login="red_chemin",
                                  groups="base.group_user,bf_editorial.group_editorial_user")
        entree = self._entree()
        with self.assertRaises(AccessError):
            entree.with_user(redaction).action_open_override()
        with self.assertRaises(AccessError):
            entree.with_user(redaction)._publish_override("non")

    # --- publication hors de l'atelier -------------------------------------
    def _billet(self):
        blog = self.env["blog.blog"].create({"name": "Blogue essai"})
        return self.env["blog.post"].create({
            "name": "Billet essai", "blog_id": blog.id, "is_published": False,
            "content": ARTICLE,
        })

    def test_publication_depuis_le_blogue_est_constatee(self):
        billet = self._billet()
        entree = self._entree(kind="blog", post_id=billet.id)
        billet.is_published = True
        entree.invalidate_recordset()
        self.assertTrue(entree.published_date)
        self.assertEqual(self._jalon(entree), "published")
        corps = entree.message_ids[0].body
        self.assertTrue("outside the workshop" in corps or "hors de l" in corps, corps)

    def test_publication_par_l_atelier_ne_se_dit_pas_hors_atelier(self):
        billet = self._billet()
        entree = self._entree(kind="blog", post_id=billet.id)
        entree._do_publish()
        self.assertTrue(billet.is_published)
        corps = " ".join(entree.message_ids.mapped("body"))
        self.assertNotIn("outside the workshop", corps)
        self.assertNotIn("hors de l'atelier", corps)

    def test_le_contenu_du_billet_rafraichit_l_empreinte(self):
        billet = self._billet()
        entree = self._entree(kind="blog", post_id=billet.id)
        entree.action_sync_from_post()
        avant = entree.version_ids.mapped("structure_fingerprint")
        billet.content = ARTICLE + "<h2>Nouvelle section</h2><p>Texte.</p>"
        entree.invalidate_recordset()
        self.assertNotEqual(entree.version_ids.mapped("structure_fingerprint"), avant)

    # --- cas limites --------------------------------------------------------
    def test_un_calendrier_neuf_exige_l_approbation(self):
        neuf = self.env["bf.editorial.calendar"].create({"name": "Neuf essai"})
        self.assertTrue(neuf.require_approval)

    def test_le_redacteur_ne_s_approuve_pas(self):
        self.calendrier.require_approval = True
        auteur = new_test_user(self.env, login="auteur_chemin",
                               groups="base.group_user,bf_editorial.group_editorial_user")
        entree = self._entree(user_id=auteur.id, reviewer_id=auteur.id)
        with self.assertRaises(AccessError):
            entree.with_user(auteur).action_approve()

    def test_approbation_et_derogation_ne_se_forgent_pas(self):
        redaction = new_test_user(self.env, login="forge_chemin",
                                  groups="base.group_user,bf_editorial.group_editorial_user")
        entree = self._entree()
        for vals in ({"approved_by": self.env.user.id},
                     {"qa_waived": True, "qa_waiver_problems": "x"}):
            with self.assertRaises(AccessError):
                entree.with_user(redaction).write(vals)
        with self.assertRaises(AccessError):
            self.env["bf.editorial.entry"].with_user(redaction).create({
                "name": "Forgée", "calendar_id": self.calendrier.id,
                "approved_by": self.env.user.id,
            })

    def test_la_derogation_tombe_quand_le_texte_change(self):
        entree = self._entree(qa_state="todo")
        entree.checklist_ids.unlink()
        source = self.env["bf.editorial.version"].create({
            "entry_id": entree.id, "lang_id": self.env.ref("base.lang_en").id,
            "is_source": True, "state": "reviewed",
            "text_fingerprint": text_fingerprint(ARTICLE),
        })
        self.env["bf.editorial.waiver"].create({
            "entry_id": entree.id,
            "problems": "\n".join(entree._waivable_problems()),
            "reason": "QA passée hors ligne.",
        }).action_sign()
        entree.invalidate_recordset()
        self.assertTrue(entree.preflight_ok)
        source.text_fingerprint = text_fingerprint(ARTICLE + "<p>Réécrit</p>")
        entree.invalidate_recordset()
        self.assertTrue(entree.qa_waiver_stale)
        self.assertFalse(entree.preflight_ok)

    def test_l_etape_suit_la_derogation(self):
        self.calendrier.word_floor = 1000
        billet = self._billet()
        entree = self._entree(kind="blog", post_id=billet.id, thesis="t",
                              promise="p", qa_state="clean")
        entree.checklist_ids.unlink()
        entree.action_sync_from_post()
        entree.version_ids.write({"is_source": False})
        entree.version_ids[:1].write({"is_source": True})
        self.assertEqual(self._jalon(entree), "writing", "sous le plancher")
        self.env["bf.editorial.waiver"].create({
            "entry_id": entree.id,
            "problems": "\n".join(entree._waivable_problems()),
            "reason": "Billet court assumé.",
        }).action_sign()
        self.assertEqual(self._jalon(entree), "ready")

    def test_publication_planifiee_native_n_est_pas_constatee(self):
        billet = self._billet()
        entree = self._entree(kind="blog", post_id=billet.id)
        billet.write({"is_published": True,
                      "published_date": fields.Datetime.now() + timedelta(days=3)})
        entree.invalidate_recordset()
        self.assertFalse(entree.published_date)
        billet.published_date = fields.Datetime.now() - timedelta(minutes=1)
        self.env["bf.editorial.entry"]._cron_publish_scheduled()
        entree.invalidate_recordset()
        self.assertTrue(entree.published_date, "constatée par le travail planifié")

    def test_une_entree_abandonnee_n_est_pas_constatee(self):
        abandon = self.Stage.search([("milestone", "=", "abandoned")], limit=1)
        billet = self._billet()
        entree = self._entree(kind="blog", post_id=billet.id, stage_id=abandon.id)
        billet.is_published = True
        entree.invalidate_recordset()
        self.assertFalse(entree.published_date)
        self.assertEqual(self._jalon(entree), "abandoned")

    def test_un_editeur_du_site_sans_groupe_editorial_publie(self):
        designer = new_test_user(self.env, login="design_chemin",
                                 groups="base.group_user,website.group_website_designer")
        billet = self._billet()
        entree = self._entree(kind="blog", post_id=billet.id)
        billet.with_user(designer).write({"is_published": True})
        billet.with_user(designer).write({"content": ARTICLE + "<p>Plus.</p>"})
        entree.invalidate_recordset()
        self.assertTrue(entree.published_date)

    def test_cocher_les_langues_relit_un_creneau_perime(self):
        fr = self.env.ref("base.lang_fr")
        en = self.env.ref("base.lang_en")
        (fr | en).write({"active": True})
        self.calendrier.lang_ids = [(6, 0, (fr | en).ids)]
        self.calendrier.require_all_langs = "yes"
        entree = self._entree()
        source = self.env["bf.editorial.version"].create({
            "entry_id": entree.id, "lang_id": fr.id, "is_source": True,
            "state": "reviewed", "structure_fingerprint": structure_fingerprint(ARTICLE),
        })
        soeur = self.env["bf.editorial.version"].create({
            "entry_id": entree.id, "lang_id": en.id, "state": "reviewed",
        })
        source.structure_fingerprint = structure_fingerprint(ARTICLE + "<h2>x</h2>")
        entree.invalidate_recordset()
        self.assertFalse(entree.langs_ready)
        entree.langs_ready = True
        entree.invalidate_recordset()
        soeur.invalidate_recordset()
        self.assertFalse(soeur.source_changed)
        self.assertTrue(entree.langs_ready)

    def test_le_cron_ne_repete_pas_son_refus(self):
        entree = self._entree(scheduled_publish_date=fields.Datetime.now() - timedelta(hours=1))
        Entry = self.env["bf.editorial.entry"]
        Entry._cron_publish_scheduled()
        Entry._cron_publish_scheduled()
        self.assertEqual(len(entree.activity_ids), 1)

    def test_une_idee_reste_une_idee_jusqu_a_ce_qu_on_l_en_sorte(self):
        entree = self._entree()
        self.assertEqual(self._jalon(entree), "idea")
        entree.write({"thesis": "t", "promise": "p"})
        self.assertEqual(self._jalon(entree), "idea", "la décision tient")
        cadrage = self.Stage.search([("milestone", "=", "framing")], limit=1)
        entree.stage_id = cadrage
        entree.write({"hook": "Accroche"})
        self.assertNotEqual(self._jalon(entree), "idea", "sortie, l'étape suit les faits")

    def test_sans_aucun_fait_l_etape_posee_a_la_main_tient(self):
        pret = self.Stage.search([("milestone", "=", "ready")], limit=1)
        entree = self._entree(kind="social", stage_id=pret.id)
        entree.write({"planned_date": fields.Date.today() + timedelta(days=9)})
        self.assertEqual(self._jalon(entree), "ready")
        entree.write({"is_blocked": True, "blocked_reason": "Attente du client"})
        self.assertEqual(self._jalon(entree), "blocked")
        entree.write({"is_blocked": False})
        self.assertNotEqual(self._jalon(entree), "blocked", "ne reste pas coincée")

    # --- cas limites, suite ---------------------------------------------------
    def test_un_titre_vide_n_est_pas_du_fond(self):
        self.assertEqual(structure_fingerprint(ARTICLE + "<h2><br></h2>"),
                         structure_fingerprint(ARTICLE))

    def test_sans_site_le_creneau_source_est_designe(self):
        self.calendrier.website_id = False
        billet = self._billet()
        entree = self._entree(kind="blog", post_id=billet.id)
        entree.action_sync_from_post()
        self.assertEqual(len(entree.version_ids.filtered("is_source")), 1)
        self.assertTrue(entree._source_fingerprint())

    def test_seule_la_direction_programme_la_publication(self):
        redaction = new_test_user(self.env, login="prog_chemin",
                                  groups="base.group_user,bf_editorial.group_editorial_user")
        entree = self._entree(user_id=redaction.id)
        with self.assertRaises(AccessError):
            entree.with_user(redaction).write(
                {"scheduled_publish_date": fields.Datetime.now() + timedelta(days=1)})

    def test_une_etape_fournie_a_la_creation_date_son_age(self):
        pret = self.Stage.search([("milestone", "=", "ready")], limit=1)
        self.assertTrue(self._entree(stage_id=pret.id).stage_date)

    def test_un_duplicata_ne_garde_pas_l_etape_publiee(self):
        publie = self.Stage.search([("milestone", "=", "published")], limit=1)
        entree = self._entree(stage_id=publie.id)
        self.assertNotEqual(entree.copy().stage_id, publie)

    def test_le_constat_ne_libere_que_les_creneaux_relus(self):
        fr = self.env.ref("base.lang_fr")
        en = self.env.ref("base.lang_en")
        (fr | en).write({"active": True})
        self.calendrier.lang_ids = [(6, 0, (fr | en).ids)]
        billet = self._billet()
        entree = self._entree(kind="blog", post_id=billet.id)
        Version = self.env["bf.editorial.version"]
        relu = Version.create({"entry_id": entree.id, "lang_id": fr.id,
                               "is_source": True, "state": "reviewed"})
        a_traduire = Version.create({"entry_id": entree.id, "lang_id": en.id,
                                     "state": "todo"})
        entree._record_outside_publication()
        self.assertEqual(relu.state, "published")
        self.assertEqual(a_traduire.state, "todo")
