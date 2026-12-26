"""Le texte que reçoit Gen suit la langue du lecteur, et le français ne bouge pas.

Avant la 18.0.3.3.4, `_build_claude_summary` écrivait en dur, hors `_()`, chaque ligne
du bloc donné à Gen (« Relation à surveiller », « Nos derniers courriels… »,
« Copies : », « Notes ton: »…) : un usager anglophone lisait l'onglet « What Gen
receives » en français, et Gen recevait le français.

Le français doit rester identique, mot pour mot : c'est ce que Gen lit sur toutes les
bases francophones. `_ancien_resume` est le code d'avant, recopié tel quel ; chaque
configuration éprouvée compare le français neuf à lui. Chaque essai lit aussi l'anglais :
un essai en français seul passerait avec la source d'avant.
"""

from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.tests import tagged
from odoo.tools import html2plaintext

from ..models.contact_persona import LONG_MESSAGE_WORDS
from .common import PersonaCase

# Code d'avant la 18.0.3.3.4, recopié tel quel (seul `self` devient `p`).
_ADRESSE = {"tu": "tu", "vous": "vous", "auto": "auto"}
_TON = {"warm": "chaleureux", "neutral": "neutre", "formal": "formel", "tense": "tendu", "na": "n/d"}

# Ce qu'aucune ligne anglaise ne doit plus porter.
FRANCAIS = ("Relation à surveiller", "RELATION DÉGRADÉE", "À savoir", "Nos derniers courriels",
            "mots de médiane", "envoyé(s) sans réponse", "Notre ton", "jamais en copie",
            "en copie :", "(obligatoire)", "Copies :", "Notes ton", "Notes notre ton",
            "clôture", "salutation:", "par défaut", "aucune", "chaleureux", "tendu", "n/d")


def _ancien_resume(p):
    if p.addressing_style == "auto":
        addressing = "auto (par défaut: vous)"
    else:
        addressing = _ADRESSE.get(p.addressing_style, "auto")
    salut = p.preferred_salutation or "aucune"
    close = p.closing_formula or "aucune"
    tone = _TON.get(p.tone_summary or "na", "n/d")
    our_tone = _TON.get(p.our_tone_summary or "na", "n/d")
    head = (
        f"[Persona {p.partner_id.display_name or '?'} : "
        f"{addressing}, salutation: \"{salut}\", clôture: \"{close}\", "
        f"ton: {tone}]"
    )
    lines = [head]
    signals = p._health_signals()
    if signals:
        label = "RELATION DÉGRADÉE" if signals[0][0] == "degraded" else "Relation à surveiller"
        lines.append(f"⚠ {label} : " + " ; ".join(reason for _level, reason in signals) + ".")
    if p.custom_appellations:
        lines.append(f"À savoir : {p.custom_appellations.strip()[:400]}")
    if p.our_words_median >= LONG_MESSAGE_WORDS:
        lines.append(
            f"Nos derniers courriels à ce contact font {p.our_words_median} mots "
            f"de médiane, ce qui est long : écrire plus court que ça."
        )
    elif p.our_words_median:
        lines.append(
            f"Nos derniers courriels à ce contact font {p.our_words_median} mots "
            f"de médiane : ne pas dépasser cette longueur."
        )
    if p.unanswered_count and not p._unanswered_is_signal():
        lines.append(
            f"{p.unanswered_count} courriel(s) envoyé(s) sans réponse depuis le "
            f"{p.unanswered_since}."
        )
    if p.our_tone_summary and p.our_tone_summary != "na":
        lines.append(f"Notre ton: {our_tone}.")
    rules = []
    for rule in p.cc_rule_ids.filtered(lambda r: r.state == "active"):
        names = ", ".join(q.display_name for q in rule.cc_partner_ids)
        if rule.rule_type == "never":
            rules.append(f"jamais en copie : {names}")
        else:
            mark = " (obligatoire)" if rule.mandatory else ""
            rules.append(f"en copie : {names}{mark}")
    if rules:
        lines.append("Copies : " + "; ".join(rules) + ".")
    lines.extend(p._summary_extra_lines())
    if p.tone_notes:
        note = html2plaintext(p.tone_notes).strip()
        if note:
            lines.append(f"Notes ton: {note[:280]}")
    if p.our_tone_notes:
        note = html2plaintext(p.our_tone_notes).strip()
        if note:
            lines.append(f"Notes notre ton: {note[:280]}")
    return "\n".join(lines)


@tagged("post_install", "-at_install")
class TestResumeGenLangue(PersonaCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env["res.lang"]._activate_lang("en_US")
        cls.Rule = cls.env["contact.cc.rule"]
        cls.p = cls.Persona.create({"partner_id": cls.eli.id})

    def resume(self, lang):
        return self.p.with_context(lang=lang)._build_claude_summary()

    def assert_francais_inchange_et_anglais_propre(self):
        francais = self.resume("fr_CA")
        self.assertEqual(francais, _ancien_resume(self.p.with_context(lang="fr_CA")))
        anglais = self.resume("en_US")
        for mot in FRANCAIS:
            self.assertNotIn(mot, anglais)
        return francais, anglais

    # --- le français d'avant, configuration par configuration ------------------

    def test_fiche_nue(self):
        """Rien de rempli : auto, aucune salutation ni clôture, ton n/d."""
        francais, anglais = self.assert_francais_inchange_et_anglais_propre()
        self.assertIn('auto (par défaut: vous), salutation: "aucune", clôture: "aucune", ton: n/d]',
                      francais)
        self.assertEqual(
            anglais,
            '[Persona Exemple Inc., Ada Exemple: auto (default: vous), greeting: "none", '
            'sign-off: "none", tone: n/a]')

    def test_fiche_pleine(self):
        """Toutes les lignes que la base peut écrire seule, sauf la relation dégradée."""
        self.p.write({
            "addressing_style": "vous", "preferred_salutation": "Bonjour Ada,",
            "closing_formula": "Au plaisir,", "tone_summary": "warm",
            "our_tone_summary": "formal", "custom_appellations": "  Écrire à info@ pour la doc.  ",
            "tone_notes": "<p>Très occupée en fin de mois.</p>",
            "our_tone_notes": "<p>On la vouvoie.</p>",
            "our_words_median": 30,
            "unanswered_count": 1,
            "unanswered_since": fields.Date.today() - timedelta(days=3),
        })
        self.Rule.create({"persona_id": self.p.id, "cc_partner_ids": [(6, 0, self.hm.ids)],
                          "mandatory": True})
        self.Rule.create({"persona_id": self.p.id, "cc_partner_ids": [(6, 0, self.jul.ids)]})
        self.Rule.create({"persona_id": self.p.id, "cc_partner_ids": [(6, 0, self.client.ids)],
                          "rule_type": "never"})
        francais, anglais = self.assert_francais_inchange_et_anglais_propre()
        # Témoin : la configuration porte bien chaque ligne, sinon l'égalité ne prouve rien.
        for ligne in ("vous, salutation", "À savoir : Écrire", "ne pas dépasser", "1 courriel(s)",
                      "Notre ton: formel.", "(obligatoire)", "jamais en copie : Exemple Inc.",
                      "Notes ton: Très", "Notes notre ton: On"):
            self.assertIn(ligne, francais)
        jour = fields.Date.to_string(fields.Date.today() - timedelta(days=3))
        for ligne in (
            '[Persona Exemple Inc., Ada Exemple: formal (vous), greeting: "Bonjour Ada,", '
            'sign-off: "Au plaisir,", tone: warm]',
            "Good to know: Écrire à info@ pour la doc.",
            "Our latest emails to this contact run 30 words at the median: "
            "do not go beyond that length.",
            "1 email(s) sent without a reply since %s." % jour,
            "Our tone: formal.",
            "Copies: in copy: Clara Exemple (mandatory); in copy: Exemple Inc., Bruno Exemple; "
            "never in copy: Exemple Inc..",
            "Tone notes: Très occupée en fin de mois.",
            "Notes on our tone: On la vouvoie.",
        ):
            self.assertIn(ligne, anglais.split("\n"))

    def test_tutoiement_long_et_relation_a_surveiller(self):
        self.p.write({"addressing_style": "tu", "tone_summary": "tense",
                      "our_words_median": LONG_MESSAGE_WORDS})
        self.received(self.eli, days=40)
        for day in (30, 20, 10):
            self.sent([self.eli], days=day)
        self.p._refresh_relationship_facts()
        self.p.our_words_median = LONG_MESSAGE_WORDS
        self.assertEqual(self.p.relationship_health, "watch")
        francais, anglais = self.assert_francais_inchange_et_anglais_propre()
        self.assertIn("⚠ Relation à surveiller : ", francais)
        self.assertIn("ce qui est long", francais)
        self.assertIn(": tu, salutation", francais)
        self.assertIn("ton: tendu]", francais)
        self.assertIn("⚠ Relationship to watch: 3 emails unanswered since ", anglais)
        self.assertIn("which is long: write shorter than that.", anglais)
        self.assertIn(": informal (tu), greeting", anglais)
        self.assertIn("tone: tense]", anglais)

    def test_relation_degradee_et_plusieurs_signaux(self):
        """La base n'écrit pas « dégradée » seule (le pont de l'expérience client le fait) :
        on lui donne deux signaux, le plus grave d'abord, comme le pont."""
        signaux = [("degraded", "plainte ouverte"), ("watch", "note basse")]
        with patch.object(type(self.p), "_health_signals", lambda rec: signaux):
            francais, anglais = self.assert_francais_inchange_et_anglais_propre()
        self.assertIn("⚠ RELATION DÉGRADÉE : plainte ouverte ; note basse.", francais)
        self.assertIn("⚠ RELATIONSHIP DEGRADED: plainte ouverte; note basse.", anglais)

    # --- le champ lu par l'onglet et par Gen -------------------------------------

    def test_le_champ_suit_la_langue_de_l_usager_pas_celle_de_la_requete(self):
        """Symbifox Mobile appelle Gen sans session : sa requête arrive en en_US quelle que
        soit la langue de l'usager. Le texte suit l'usager, pas la requête : un usager
        francophone garde le français que Gen recevait avant la 18.0.3.3.4."""
        self.p.write({"addressing_style": "vous", "tone_summary": "warm"})
        self.assertEqual(self.env.user.lang, "fr_CA")
        francais = self.p.with_context(lang="en_US").claude_context_summary
        self.assertEqual(francais, _ancien_resume(self.p.with_context(lang="fr_CA")))
        self.assertIn("salutation:", francais)

    def test_deux_usagers_dans_une_meme_transaction(self):
        """La lecture du contrôleur de Gen se fait en sudo, l'usager restant celui de la
        requête : le cache ne doit pas servir à l'un le texte lu par l'autre."""
        self.p.write({"addressing_style": "vous", "tone_summary": "warm"})
        anglo = self.env["res.users"].create({
            "name": "Anna Anglo", "login": "anna.anglo@essai.invalid", "lang": "en_US",
        })
        francais = self.p.sudo().claude_context_summary
        anglais = self.p.with_user(anglo).sudo().claude_context_summary
        self.assertIn("salutation:", francais)
        self.assertIn("greeting:", anglais)
        self.assertNotIn("salutation:", anglais)
        self.assertEqual(self.p.sudo().claude_context_summary, francais)
