"""L'invitation du CSAT « survey » ne part plus en carte dans la carte.

Le code posait `mail.mail_notification_light` en dur. Depuis bluefox_branding 3.26.0 ce
gabarit light EST une carte de marque, et le gabarit d'invitation du sondage porte déjà
la sienne : deux cartes. Le correctif suit la mise en page que l'assistant d'invitation
du sondage mettrait dans son contexte sur cette base, celle-là même que l'usager
obtiendrait par le bouton « Partager » du sondage.

Le calcul part de la fermeture du billet et touche au code d'un autre module : il se
mesure donc aussi sur ce qu'il ne doit JAMAIS faire — casser la fermeture, laisser une
écriture ou une transaction cassée derrière lui, retomber sur le light.
"""
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import TransactionCase, tagged

from .test_csat_v2 import CsatCommon

LIGHT = "mail.mail_notification_light"
JOURNAL = "odoo.addons.bf_helpdesk.models.helpdesk_ticket"
# Ce que `ir.actions.act_window.context` porte en base : du TEXTE, pas un dictionnaire.
CONTEXTE_EN_CHAINE = "{'default_email_layout_xmlid': 'mail.mail_notification_light'}"


@tagged("bf_helpdesk", "bf_helpdesk_csat")
class TestCsatSurveyLayout(CsatCommon, TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls._setup_csat()
        cls.survey = cls.env["survey.survey"].create({
            "title": "Ancien CSAT",
            "question_and_page_ids": [(0, 0, {
                "title": "Êtes-vous satisfait?",
                "question_type": "simple_choice",
                "suggested_answer_ids": [
                    (0, 0, {"value": "Oui"}), (0, 0, {"value": "Non"}),
                ],
            })],
        })
        cls.team.write({"csat_mode": "survey", "csat_survey_id": cls.survey.id})
        # Le garde-fou de sollicitation de bf_cx_helpdesk est sur le chemin de la
        # fermeture. Ce n'est pas lui qu'on mesure ici, et le laisser ferait dépendre
        # ces essais de l'état d'un autre module (liste de non-sollicitation, délai
        # de carence, compte en recouvrement).
        cls.env["ir.config_parameter"].sudo().set_param(
            "bf_cx.guard_rating_requests", "False")
        cls.Survey = type(cls.env["survey.survey"])
        cls.Template = type(cls.env["mail.template"])
        cls.Billet = type(cls.env["helpdesk.ticket"])
        cls.gabarit = cls.env.ref("survey.mail_template_user_input_invite")

    # ------------------------------------------------------------------ outils
    def _assistant_dit(self, contexte):
        return patch.object(self.Survey, "action_send_survey",
                            lambda survey: {"type": "ir.actions.act_window",
                                            "context": contexte})

    def _assistant_leve(self, erreur):
        def refuse(survey):
            raise erreur

        return patch.object(self.Survey, "action_send_survey", refuse)

    def _billet(self):
        return self.Ticket.create({
            "name": "Courriel qui ne part pas",
            "description": "<p>x</p>",
            "team_id": self.team.id,
            "stage_id": self.stage_open.id,
            "partner_id": self.client.id,
            "partner_email": self.client.email,
            "user_id": self.agent.id,
        })

    def _invite(self, billet):
        """FERME le billet et rend (mises en page passées, courriel en file).

        La fermeture, pas `_send_csat_survey_invite()` en direct : c'est le chemin
        que le produit emprunte, et un envoi direct sauterait ce que ce chemin
        ajoute ou retire.
        """
        pages = []
        original = self.Template.send_mail

        def espion(template, res_id, *args, **kwargs):
            pages.append(kwargs.get("email_layout_xmlid"))
            return original(template, res_id, *args, **kwargs)

        with patch.object(self.Template, "send_mail", espion):
            billet.stage_id = self.stage_closed
        self.assertTrue(billet.stage_id.closed)
        courriel = self.env["mail.mail"].search([
            ("model", "=", "survey.user_input"),
            ("res_id", "=", billet.csat_user_input_id.id),
        ])
        return pages, courriel

    def _coquilles(self, corps):
        """Les marques de structure d'une coquille de courriel, comptées."""
        return {m: (corps or "").count(m) for m in ('width="600"', "<img", 'width="590"')}

    def _refus_journalise(self, sondage):
        """Le calcul, en EXIGEANT le chemin d'erreur : un avertissement au journal."""
        with self.assertLogs(JOURNAL, level="WARNING") as capture:
            calcul = self.Ticket._bf_csat_survey_layout(sondage)
        self.assertIn("mise en page", "\n".join(capture.output))
        return calcul

    def _calcul_sans_refus(self, sondage):
        """Le calcul, en EXIGEANT le chemin heureux : RIEN au journal.

        C'est le témoin qui rend les deux essais de sondage refusé discriminants :
        jusqu'à bluefox_branding 18.0.3.33.1, le chemin heureux rendait la MÊME
        valeur (`False`) que le refus ; depuis la 18.0.3.34.0 il rend le light, mais
        le témoin garde l'exigence de RIEN au journal. Sans lui, ces essais
        passeraient aussi sans chemin d'erreur du tout.
        """
        with self.assertNoLogs(JOURNAL, level="WARNING"):
            return self.Ticket._bf_csat_survey_layout(sondage)

    # ------------------------------------------------------- la base servie
    def test_le_calcul_suit_l_assistant_sur_cette_base(self):
        """Sur CETTE base, le calcul rend ce que l'assistant du sondage dirait.

        Et la valeur attendue est nommée, pas recopiée de l'assistant : le light
        d'Odoo, avec ou sans module de marque. Jusqu'à bluefox_branding 18.0.3.33.1,
        ce module retirait le light du contexte de l'assistant (le gabarit
        d'invitation portait sa propre coquille) et l'attente était « aucune mise
        en page » ; depuis la 18.0.3.34.0, le gabarit n'a plus de coquille
        et l'assistant garde le light, que la marque habille.
        """
        calcul = self.Ticket._bf_csat_survey_layout(self.survey)
        self.assertEqual(calcul, LIGHT, "l'assistant du sondage pose le light d'Odoo")
        self.assertEqual(
            calcul,
            (self.survey.action_send_survey().get("context") or {})
            .get("default_email_layout_xmlid") or False)

    # ------------------------------------------------- les deux cas d'assistant
    def test_l_assistant_garde_le_light(self):
        with self._assistant_dit({"default_email_layout_xmlid": LIGHT}):
            self.assertEqual(self.Ticket._bf_csat_survey_layout(self.survey), LIGHT)

    def test_l_assistant_retire_la_mise_en_page(self):
        with self._assistant_dit({"default_survey_id": self.survey.id}):
            self.assertIs(self.Ticket._bf_csat_survey_layout(self.survey), False)

    def test_un_assistant_sans_contexte(self):
        with self._assistant_dit(None):
            self.assertIs(self.Ticket._bf_csat_survey_layout(self.survey), False)

    def test_un_assistant_qui_ne_rend_pas_un_dictionnaire(self):
        """Une surcharge qui rend autre chose qu'une action ne doit rien casser."""
        with patch.object(self.Survey, "action_send_survey", lambda survey: True):
            self.assertIs(self.Ticket._bf_csat_survey_layout(self.survey), False)

    def test_un_contexte_en_chaine_se_lit_sous_la_garde(self):
        """Le `context` d'une `ir.actions.act_window` est nativement une CHAÎNE.

        Une surcharge qui rend l'action telle qu'elle est en base (par
        `_for_xml_id`) rend donc un contexte en texte. Deux mesures : le contrôle
        de type l'écarte SANS bruit au journal (sans lui, `str.get` lève et la
        garde avale l'erreur pour rien), et la fermeture du billet passe (si la
        lecture ressortait de la garde, elle casserait).
        """
        with self._assistant_dit(CONTEXTE_EN_CHAINE):
            self.assertIs(self._calcul_sans_refus(self.survey), False)
        billet = self._billet()
        with self._assistant_dit(CONTEXTE_EN_CHAINE):
            pages, courriel = self._invite(billet)
        self.assertEqual(pages, [False])
        self.assertEqual(len(courriel), 1, "l'invitation n'est pas partie")

    # --------------------------------------------- les chemins qui pourraient nuire
    def test_un_sondage_sans_question_part_sans_mise_en_page(self):
        """`check_validity` lève : on ne retombe pas sur le light, qui ferait deux cartes."""
        vide = self.env["survey.survey"].create({"title": "Sondage sans question"})
        with self.assertRaises(UserError):
            vide.action_send_survey()
        self.assertIs(self._refus_journalise(vide), False)
        self._calcul_sans_refus(self.survey)  # témoin : voir _calcul_sans_refus

    def test_un_sondage_note_a_score_maximal_zero_part_sans_mise_en_page(self):
        """Le chemin d'erreur est atteint par une configuration VIVANTE, pas par un défaut.

        `check_validity` refuse aussi un sondage noté dont le score maximal
        obtenable est 0 — une question, des réponses, mais aucun point à gagner —
        qui est par ailleurs un CSAT parfaitement envoyable. La mise en page
        tombe alors à celle du gabarit : chez un locataire SANS module de marque,
        c'est le corps nu au lieu du light, avec le seul avertissement au journal
        pour signal. Dégradation assumée : jamais deux cartes.
        """
        note = self.survey.copy({"title": "CSAT noté sans point",
                                 "scoring_type": "scoring_without_answers"})
        note.question_ids.suggested_answer_ids.write({"answer_score": 0})
        self.assertEqual(note.scoring_max_obtainable, 0)
        with self.assertRaises(UserError):
            note.action_send_survey()
        self.assertIs(self._refus_journalise(note), False)
        self._calcul_sans_refus(self.survey)  # témoin : voir _calcul_sans_refus

    def test_un_sondage_archive_ninvite_personne(self):
        """Le produit n'atteint jamais ce calcul sur un sondage archivé.

        `_create_answer` refuse d'abord (« Creating token for closed/archived
        surveys is not allowed »), donc aucune invitation ne part et le billet se
        ferme quand même. L'essai mesure ça, et non la valeur que le calcul
        rendrait sur un chemin que le produit n'emprunte pas.
        """
        archive = self.survey.copy({"title": "Ancien CSAT archivé"})
        archive.active = False
        self.team.csat_survey_id = archive
        appels = []
        original = self.Billet._bf_csat_survey_layout

        def espion(billets, survey):
            appels.append(survey.id)
            return original(billets, survey)

        avant = self.env["mail.mail"].search_count([])
        billet = self._billet()
        with patch.object(self.Billet, "_bf_csat_survey_layout", espion):
            billet.stage_id = self.stage_closed
        self.assertTrue(billet.stage_id.closed, "la fermeture a été bloquée")
        self.assertFalse(billet.csat_user_input_id, "une invitation est partie quand même")
        self.assertEqual(appels, [], "le calcul de mise en page a été atteint")
        self.assertEqual(self.env["mail.mail"].search_count([]), avant,
                         "un courriel est parti quand même")

    def test_un_assistant_qui_leve_autre_chose_ne_bloque_pas_la_fermeture(self):
        """Une surcharge tierce qui lève autre chose qu'une UserError ne doit rien casser."""
        billet = self._billet()
        with self._assistant_leve(ValueError("surcharge hostile")):
            billet.stage_id = self.stage_closed
        self.assertTrue(billet.stage_id.closed, "la fermeture a été bloquée")
        self.assertTrue(billet.csat_user_input_id,
                        "l'invitation est partie malgré l'assistant hostile")

    # ------------------------------------------- le point de reprise
    def test_un_assistant_qui_casse_la_transaction_ne_bloque_pas_la_fermeture(self):
        """Rattraper ne répare pas : il faut un point de reprise.

        Une surcharge tierce qui laisse la transaction en échec (ici un
        `SELECT 1/0`) fait lever l'envoi QUI SUIT, pas le calcul : sans point de
        reprise, la garde avale l'erreur et la fermeture casse une ligne plus bas.
        """
        cr = self.env.cr

        def casse(survey):
            cr.execute("SELECT 1 / 0")

        billet = self._billet()
        with patch.object(self.Survey, "action_send_survey", casse):
            pages, courriel = self._invite(billet)
        self.assertEqual(pages, [False])
        self.assertEqual(len(courriel), 1, "l'invitation n'est pas partie")
        self.env.cr.execute("SELECT 1")
        self.assertEqual(self.env.cr.fetchone()[0], 1, "la transaction est restée cassée")

    def test_une_ecriture_de_l_assistant_qui_leve_est_annulee(self):
        """Ce que l'assistant d'un autre module écrit avant de lever ne survit pas."""
        self.assertFalse(self.client.function)

        def ecrit_puis_leve(survey):
            self.client.function = "écrit par un tiers"
            raise ValueError("surcharge hostile, après une écriture")

        with patch.object(self.Survey, "action_send_survey", ecrit_puis_leve):
            self.assertIs(self.Ticket._bf_csat_survey_layout(self.survey), False)
        self.assertFalse(self.client.function,
                         "l'écriture de l'assistant a survécu au rattrapage")

    # ------------------------------------------------------- l'envoi lui-même
    def test_l_envoi_sans_mise_en_page_na_qu_une_coquille(self):
        """Sans mise en page de l'assistant, le courriel prend celle DU GABARIT, rien de plus.

        `False` laisse `send_mail` lire `email_layout_xmlid` du gabarit. Depuis
        bluefox_branding 18.0.3.34.0, le gabarit d'invitation n'a plus de
        coquille et déclare `bluefox_branding.bf_mail_layout` : UNE mise en page (un
        seul `<body`). Sans module de marque, il n'en déclare aucune et le corps part
        tel que le gabarit le rend.
        """
        billet = self._billet()
        with self._assistant_dit({}):
            pages, courriel = self._invite(billet)
        self.assertEqual(pages, [False])
        self.assertEqual(len(courriel), 1)
        self.assertNotIn("mail_notification_light", courriel.body_html or "")
        if self.gabarit.email_layout_xmlid:
            self.assertEqual((courriel.body_html or "").count("<body"), 1,
                             "une seule mise en page, celle du gabarit")
            return
        rendu = self.gabarit._render_field(
            "body_html", [billet.csat_user_input_id.id])[billet.csat_user_input_id.id]
        self.assertEqual(self._coquilles(courriel.body_html), self._coquilles(rendu),
                         "une mise en page s'est ajoutée autour du gabarit")

    def test_le_controle_discrimine(self):
        """Le même contrôle, avec le light : il doit AJOUTER des coquilles.

        Sans ce témoin, le contrôle ci-dessus passerait aussi sur un défaut qui
        n'ajoute rien de mesurable.
        """
        billet = self._billet()
        with self._assistant_dit({"default_email_layout_xmlid": LIGHT}):
            pages, courriel = self._invite(billet)
        self.assertEqual(pages, [LIGHT])
        rendu = self.gabarit._render_field(
            "body_html", [billet.csat_user_input_id.id])[billet.csat_user_input_id.id]
        avec = self._coquilles(courriel.body_html)
        seul = self._coquilles(rendu)
        self.assertGreater(sum(avec.values()), sum(seul.values()),
                           "le light n'ajoute rien de mesurable : le contrôle ne prouve rien")
