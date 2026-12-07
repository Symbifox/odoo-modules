"""Le rapport de fin d'appel du softphone.

Des appels coupaient sans laisser de trace de leur côté : le
central ne consigne pas les BYE, et JsSIP raccroche aussi tout seul quand
l'audio tombe. Le navigateur envoie désormais, avec le journal de l'appel, qui
a raccroché, la cause que donne JsSIP et un relevé du média. Ces essais
prouvent :

* le rapport est gardé sur l'appel : origine, cause, JSON relisible ;
* ce que l'appelant envoie est borné : origine hors liste refusée, cause
  coupée, rapport trop long raccourci SANS casser le JSON, et par la fin
  (la coupure se lit à la fin de l'appel) ;
* un rapport illisible, ou une panne en le gardant, ne fait jamais échouer
  la journalisation de l'appel ;
* le même appel renvoyé (reprise après une réponse perdue) garde le premier
  rapport ;
* un membre n'écrit jamais sur l'appel d'un autre, même en devinant son
  empreinte ;
* une valeur que Postgres refuse n'emporte pas le journal de l'appel ;
* `softphone_log_call` reste joignable en RPC ;
* la fiche de l'appel montre l'origine et la cause.

Tous les numéros sont fictifs (555-01xx).
"""

import json
from unittest.mock import patch

from odoo import fields
from odoo.service.model import get_public_method
from odoo.tests.common import TransactionCase, tagged

from ..models import res_users as res_users_module

NUMERO = "418 555-0177"


def rapport(**autres):
    base = {
        "v": 1,
        "originator": "local",
        "cause": "RTP Timeout",
        "sip": "",
        "reason": "",
        "failed": False,
        "dir": "outgoing",
        "lasted_s": 200,
        "pair": "relay/udp/host",
        "summary": {"samples": 98, "rx_zero": 11, "tx_zero": 0,
                    "rx_longest_gap_s": 22, "rx_first_gap_at_s": 176.2,
                    "rx_gap_at_end": True},
        "events": [[1.2, "ice", "checking"], [1.9, "ice", "connected"],
                   [178.4, "ice", "disconnected"], [199.6, "ice", "failed"]],
        "cols": ["t_s", "rx", "lost", "tx", "jitter_ms", "rtt_ms", "level_x1000"],
        "samples": [[196.0, 0, 0, 100, 4, 260, 0], [198.0, 0, 0, 100, 4, None, 0]],
        "browser": "Mozilla/5.0 (essai)",
    }
    base.update(autres)
    return base


@tagged("post_install", "-at_install")
class TestFinAppel(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.membre = cls.env["res.users"].create({
            "name": "Poste d'essai fin d'appel",
            "login": "softphone-fin-appel",
            "groups_id": [(4, cls.env.ref("bf_softphone.group_softphone_user").id)],
        })
        cls.Users = cls.env["res.users"].with_user(cls.membre)

    def _appel(self, call_id):
        return self.env["call.archive.call"].sudo().browse(call_id)

    def test_le_rapport_est_garde_sur_l_appel(self):
        call_id = self.Users.softphone_log_call(
            NUMERO, "outgoing", 200, diagnostic=rapport())
        appel = self._appel(call_id)
        self.assertEqual(appel.softphone_end_originator, "local")
        self.assertEqual(appel.softphone_end_cause, "RTP Timeout")
        relu = json.loads(appel.softphone_diagnostic)
        self.assertEqual(relu["summary"]["rx_longest_gap_s"], 22)
        self.assertEqual(relu["events"][-1], [199.6, "ice", "failed"])

    def test_sans_rapport_rien_ne_change(self):
        appel = self._appel(self.Users.softphone_log_call(NUMERO, "outgoing", 12))
        self.assertTrue(appel.exists())
        self.assertFalse(appel.softphone_end_originator)
        self.assertFalse(appel.softphone_end_cause)
        self.assertFalse(appel.softphone_diagnostic)

    def test_l_appel_par_position_reste_valide(self):
        """L'ancienne forme d'appel (sans heure ni rapport) marche toujours."""
        call_id = self.Users.softphone_log_call(NUMERO, "outgoing", 0)
        self.assertTrue(call_id)

    def test_une_origine_hors_liste_est_refusee_et_la_cause_coupee(self):
        appel = self._appel(self.Users.softphone_log_call(
            NUMERO, "outgoing", 30,
            diagnostic=rapport(originator="<script>", cause="x" * 500)))
        self.assertFalse(appel.softphone_end_originator)
        self.assertEqual(len(appel.softphone_end_cause), 64)

    def test_un_rapport_qui_n_est_pas_un_objet_est_ignore(self):
        for illisible in ("RTP Timeout", ["local"], 42):
            with self.subTest(rapport=illisible):
                appel = self._appel(self.Users.softphone_log_call(
                    NUMERO, "outgoing", 40 + len(str(illisible)), diagnostic=illisible))
                self.assertTrue(appel.exists())
                self.assertFalse(appel.softphone_diagnostic)

    def test_un_rapport_trop_long_reste_du_json_et_garde_la_fin(self):
        releves = [[float(i), 50, 0, 50, 3, 250, 120] for i in range(2000)]
        appel = self._appel(self.Users.softphone_log_call(
            NUMERO, "outgoing", 4000, diagnostic=rapport(samples=releves)))
        texte = appel.softphone_diagnostic
        self.assertLessEqual(len(texte), res_users_module._DIAG_MAX_CHARS)
        relu = json.loads(texte)
        self.assertTrue(relu["truncated"])
        self.assertEqual(relu["samples"][-1][0], 1999.0)
        self.assertEqual(relu["cause"], "RTP Timeout")

    def test_un_rapport_demesure_garde_au_moins_l_en_tete(self):
        enorme = {"originator": "remote", "cause": "Terminated", "summary": {"x": 1},
                  "browser": "y" * 50000}
        appel = self._appel(self.Users.softphone_log_call(
            NUMERO, "outgoing", 5000, diagnostic=enorme))
        relu = json.loads(appel.softphone_diagnostic)
        self.assertLessEqual(len(appel.softphone_diagnostic),
                             res_users_module._DIAG_MAX_CHARS)
        self.assertEqual(relu["cause"], "Terminated")
        self.assertNotIn("browser", relu)
        self.assertEqual(appel.softphone_end_originator, "remote")

    def test_une_panne_du_rapport_ne_perd_pas_l_appel(self):
        with patch.object(type(self.env["res.users"]), "_softphone_diagnostic_text",
                          side_effect=RuntimeError("panne d'essai")), \
                self.assertLogs("odoo.addons.bf_softphone.models.res_users", "ERROR"):
            call_id = self.Users.softphone_log_call(
                NUMERO, "outgoing", 77, diagnostic=rapport())
        appel = self._appel(call_id)
        self.assertTrue(appel.exists())
        self.assertFalse(appel.softphone_diagnostic)

    def test_le_meme_appel_renvoye_garde_le_premier_rapport(self):
        """La requête arrive, sa réponse se perd, la file du navigateur renvoie.

        Le navigateur envoie la MÊME heure de fin (celle du poste) en direct et
        en reprise : c'est ce qui rend l'empreinte identique."""
        heure = int(fields.Datetime.now().timestamp() * 1000) - 60000
        premier = self.Users.softphone_log_call(
            NUMERO, "outgoing", 198, heure, diagnostic=rapport(cause="RTP Timeout"))
        second = self.Users.softphone_log_call(
            NUMERO, "outgoing", 198, heure, diagnostic=rapport(cause="Terminated"))
        self.assertEqual(premier, second)
        self.assertEqual(self._appel(premier).softphone_end_cause, "RTP Timeout")

    def test_un_appel_manque_renvoye_n_a_qu_une_activite(self):
        """La file du navigateur renvoie un appel manqué déjà enregistré."""
        self.membre.sudo().sip_missed_call_activity = True
        partenaire = self.env["res.partner"].create({"name": "Contact fin d'appel"})
        # Un premier appel crée le fil du numéro ; on y rattache le contact.
        amorce = self.Users.softphone_log_call(NUMERO, "outgoing", 3)
        self._appel(amorce).thread_id.sudo().partner_id = partenaire
        Activites = self.env["mail.activity"].sudo()
        domaine = [("res_model", "=", "res.partner"), ("res_id", "=", partenaire.id)]
        heure = int(fields.Datetime.now().timestamp() * 1000) - 30000
        premier = self.Users.softphone_log_call(NUMERO, "missed", 0, heure)
        self.assertEqual(Activites.search_count(domaine), 1,
                         "l'essai suppose une activité au premier envoi")
        second = self.Users.softphone_log_call(NUMERO, "missed", 0, heure)
        self.assertEqual(premier, second)
        self.assertEqual(Activites.search_count(domaine), 1)

    def test_une_heure_de_poste_invraisemblable_prend_celle_du_serveur(self):
        maintenant = fields.Datetime.now().timestamp() * 1000
        for decalage in (-30 * 24 * 3600 * 1000, 3600 * 1000):
            with self.subTest(decalage=decalage):
                appel = self._appel(self.Users.softphone_log_call(
                    NUMERO, "outgoing", 60 + abs(decalage) % 97, maintenant + decalage))
                self.assertLess(abs(int(appel.date_ms) - maintenant), 120 * 1000)
        juste = maintenant - 3600 * 1000
        appel = self._appel(
            self.Users.softphone_log_call(NUMERO, "outgoing", 61, juste))
        self.assertEqual(int(appel.date_ms), int(juste))

    def test_la_porte_rpc(self):
        self.assertTrue(get_public_method(self.env["res.users"], "softphone_log_call"))

    def test_un_membre_n_ecrit_pas_sur_l_appel_d_un_autre(self):
        """L'empreinte est globale : un collègue qui la devine retombe sur MON appel."""
        collegue = self.env["res.users"].create({
            "name": "Collègue d'essai", "login": "softphone-fin-appel-collegue",
            "groups_id": [(4, self.env.ref("bf_softphone.group_softphone_user").id)],
        })
        heure = int(fields.Datetime.now().timestamp() * 1000) - 60000
        mien = self.Users.softphone_log_call(NUMERO, "outgoing", 0, heure)
        sien = self.env["res.users"].with_user(collegue).softphone_log_call(
            NUMERO, "outgoing", 0, heure,
            diagnostic=rapport(originator="remote", cause="Faux"))
        self.assertEqual(mien, sien, "l'essai suppose la même empreinte")
        appel = self._appel(mien)
        self.assertEqual(appel.owner_id, self.membre)
        self.assertFalse(appel.softphone_end_cause)
        self.assertFalse(appel.softphone_diagnostic)

    def test_une_valeur_refusee_par_postgres_n_emporte_pas_l_appel(self):
        """Un octet nul passe le cache de l'ORM et n'éclate qu'au vidage."""
        with self.assertLogs("odoo.addons.bf_softphone.models.res_users", "ERROR"):
            call_id = self.Users.softphone_log_call(
                NUMERO, "outgoing", 91, diagnostic=rapport(cause="RTP\x00Timeout"))
        self.env.flush_all()
        appel = self._appel(call_id)
        self.assertTrue(appel.exists())
        self.assertFalse(appel.softphone_end_cause)
        self.assertFalse(appel.softphone_diagnostic)

    def test_nan_n_est_pas_du_json(self):
        with self.assertLogs("odoo.addons.bf_softphone.models.res_users", "ERROR"):
            appel = self._appel(self.Users.softphone_log_call(
                NUMERO, "outgoing", 92, diagnostic=rapport(lasted_s=float("nan"))))
        self.assertTrue(appel.exists())
        self.assertFalse(appel.softphone_diagnostic)

    def test_la_fiche_de_l_appel_montre_l_origine_et_la_cause(self):
        arch = self.env["call.archive.call"].get_view(view_type="form")["arch"]
        for champ in ("softphone_end_originator", "softphone_end_cause"):
            with self.subTest(champ=champ):
                self.assertIn(f'name="{champ}"', arch)

    def test_les_libelles_sont_traduits_par_le_catalogue(self):
        """🔴 Odoo fusionne le .po avec le .pot du module, et polib rend OBSOLÈTE
        toute entrée absente du .pot : un libellé ajouté au seul fr_CA.po reste
        en anglais, sans erreur.

        Le français déjà en base est d'abord effacé : sinon l'essai passerait
        sur une traduction posée par une montée précédente, sans rien mesurer
        du catalogue."""
        self.env["res.lang"]._activate_lang("fr_CA")
        self.env.cr.execute("""
            UPDATE ir_model_fields
               SET field_description =
                       jsonb_build_object('en_US', field_description->>'en_US'),
                   help = jsonb_build_object('en_US', help->>'en_US')
             WHERE model = 'call.archive.call' AND name LIKE 'softphone\\_%%'""")
        self.env.cr.execute("""
            UPDATE ir_model_fields_selection s
               SET name = jsonb_build_object('en_US', s.name->>'en_US')
              FROM ir_model_fields f
             WHERE f.id = s.field_id AND f.model = 'call.archive.call'
               AND f.name = 'softphone_end_originator'""")
        self.env.invalidate_all()
        cause = self.env["ir.model.fields"].with_context(lang="fr_CA").search(
            [("model", "=", "call.archive.call"), ("name", "=", "softphone_end_cause")])
        self.assertEqual(cause.field_description, "End cause",
                         "le français n'a pas été effacé : l'essai ne mesurerait rien")
        self.env["ir.module.module"]._load_module_terms(
            ["bf_softphone"], ["fr_CA"], overwrite=True)
        Champs = self.env["ir.model.fields"].with_context(lang="fr_CA")
        attendu = {"softphone_end_originator": "Raccroché par",
                   "softphone_end_cause": "Cause de fin",
                   "softphone_diagnostic": "Diagnostic du softphone"}
        for nom, libelle in attendu.items():
            with self.subTest(champ=nom):
                champ = Champs.search(
                    [("model", "=", "call.archive.call"), ("name", "=", nom)])
                self.assertEqual(champ.field_description, libelle)
        choix = self.env["ir.model.fields.selection"].with_context(lang="fr_CA").search(
            [("field_id.model", "=", "call.archive.call"),
             ("field_id.name", "=", "softphone_end_originator")])
        self.assertEqual(sorted(choix.mapped("name")),
                         sorted(["Ce téléphone", "L'autre partie", "La connexion"]))
