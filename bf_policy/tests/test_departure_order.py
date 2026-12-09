"""Ordre de depart d'un poste : verrouiller ou effacer (18.0.2.15.1).

Ce qui est garde ici, et qui n'existait pas avant :

- LE PIEGE D'ARCHITECTURE : revoquer un poste qui porte un ordre non confirme
  est REFUSE. Dans l'autre ordre, la machine tombe en 401 et l'ordre ne lui
  parvient jamais : le bouton « Revoquer » suivi du bouton « Effacer »
  produirait exactement rien.
- la revocation est la CONSEQUENCE de l'ordre execute : c'est le compte rendu
  du poste qui archive la fiche, et qui retire la phrase de passe du sequestre
  quand le disque a ete efface ;
- le droit de gardien et le nom d'hote a retaper : ni l'un ni l'autre ne
  s'obtient par un clic ;
- l'ordre ne part que sur /machine, jamais sur /me : une installation neuve ne
  porte aucun ordre ;
- l'ordre nomme SA machine : une politique recopiee d'un autre poste ne
  l'efface pas ;
- un compte rendu en retard ou etranger ne ferme pas l'ordre du jour, et il
  laisse une TRACE : un disque detruit pendant l'annulation de son ordre ne
  doit pas disparaitre des ecritures ;
- un echec signale ne RETIRE pas l'ordre : il se retente, et il se voit ;
- un REFUS du poste (sa garde a refuse d'agir) est accepte, laisse l'ordre
  pose, et ne se confond ni avec un echec ni avec un poste hors ligne ;
- les droits passent par les DONNEES : les champs `wipe_*` sont sous `groups=`
  et `write` refuse de poser un ordre hors de l'ecran, ou d'archiver une fiche
  qui en porte un (l'action « Archiver » de la liste defaisait le piege) ;
- le sequestre ne se detruit JAMAIS sur la parole du poste ;
- un verrouillage confirme n'archive PAS la fiche : le disque est intact et le
  poste doit continuer a recevoir sa politique ;
- l'ordre porte SA cible : sur un poste partage, la personne qui part n'est pas
  forcement l'usager d'enrolement ;
- UN SEUL CHEMIN D'ORDRE : des qu'un ordre attend, c'est la charge
  `bf-policy/order-v1` qui est servie, autorise ou pas ; la charge v2 ne porte
  plus JAMAIS `departure.order` ;
- « remis » n'est pas « remis a un agent qui sait le lire » : le
  poste annonce sa capacite a chaque synchronisation, et l'ecran REFUSE de
  poser un ordre sans cette annonce, sauf sortie explicite.

🔴 UNE METHODE A NE PAS REFAIRE.
`TransactionCase.assertRaises` d'Odoo entre dans un SAVEPOINT et le ROULE EN
ARRIERE quand l'exception attendue sort (`BaseCase._assertRaises`). Une
post-condition ecrite APRES le bloc relit donc l'etat d'AVANT le bloc : elle
est vraie quoi qu'il arrive, et ne prouve rien. On n'en ecrit plus. Ce qui
prouve qu'une garde a mordu, c'est SON MESSAGE — et c'est aussi ce qui
distingue deux gardes qui refusent le meme geste pour deux raisons
differentes. Le piege a couvert un trou reel : avec la garde de
`action_revoke` desarmee, `rec.active = False` se heurtait a la surcharge de
`write`, l'essai voyait toujours une exception et restait vert.
"""

import json
from datetime import timedelta
from unittest.mock import patch

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import TransactionCase, tagged

from odoo.addons.bf_policy.models import escrow
from odoo.addons.bf_policy.models.bf_policy import (
    CAPACITE_DEPART, EN_TETE_CAPACITES, ORDER_SCHEMA, _WIPE_CTX,
    _WIPE_EN_COURS, _WIPE_SRV_CTX)

from .test_access_hardening import _HOST, _PHRASE, _HttpBase, _users

_MACHINE = "/api/v1/policy/machine"
_ME = "/api/v1/policy/me"
_DONE = "/api/v1/policy/departure-done"
_GROUPE = "bf_policy.group_machine_wipe"


class _Base(TransactionCase):
    """Un poste enrole, et quelqu'un qui porte le droit de gardien."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env["res.company"].create({"name": "Doe Test Co."})
        cls.org = cls.env["bf.policy.org"].create({
            "company_id": cls.company.id, "domain": _HOST,
            "provision_mode": "any", "disk_escrow": True})
        (cls.jane,) = _users(cls.env, cls.company,
                             ("Jane Doe", "jane.doe@example.test", "base.group_user"))
        cls.Machine = cls.env["bf.policy.machine"].with_context(active_test=False)
        cls.machine, cls.token = cls.Machine._enrol(
            cls.org, cls.jane, "jane-uuid-depart-1", "bf-jane")
        # Le poste a annonce savoir executer un ordre de depart,
        # sans quoi l'ecran de confirmation refuse de poser quoi que ce soit.
        # C'est ce qu'une synchronisation fait en vrai, en lisant l'en-tete.
        cls.machine._touch("203.0.113.1", [CAPACITE_DEPART])
        # Le droit de gardien s'attribue a la piece : on le pose sur l'usager
        # des essais, comme il faudra le poser sur une personne en vrai.
        cls.env.user.sudo().write({"groups_id": [(4, cls.env.ref(_GROUPE).id)]})
        cls.env.flush_all()

    def _poser(self, mode="wipe", reason="essai", machine=None, **kw):
        machine = machine if machine is not None else self.machine
        return machine.with_context(**{_WIPE_CTX: True})._order_departure(
            mode, reason, **kw)

    def _annoncer(self, capacites, machine=None):
        """Rejoue ce qu'une synchronisation inscrit."""
        machine = machine if machine is not None else self.machine
        machine._touch("203.0.113.1", list(capacites))
        machine.invalidate_recordset()

    def _constater(self, machine=None):
        """Le geste humain : « j'ai regarde le disque ». Baisse le marqueur."""
        machine = machine if machine is not None else self.machine
        machine.action_drop_escrow()

    def _forcer(self, machine=None, **vals):
        """Ecrit un champ `wipe_*` a la main, comme un chemin de service.

        Depuis que les droits passent par les donnees, un `write` nu sur un
        champ `wipe_*` est REFUSE : l'essai doit donc dire explicitement qu'il
        joue le role d'un chemin interne.
        """
        machine = machine if machine is not None else self.machine
        machine.sudo().with_context(**{_WIPE_SRV_CTX: True}).write(vals)


@tagged("post_install", "-at_install")
class TestRevocationNeDevancePasLOrdre(_Base):
    """Le piege d'un ordre pose apres la revocation, garde par un refus."""

    def test_revoquer_un_poste_qui_porte_un_ordre_est_refuse(self):
        """🔴 L'ASSERTION PORTE SUR LE MESSAGE, ET C'EST TOUT L'ESSAI.

        Deux gardes refusent ce geste pour deux raisons : celle de
        `action_revoke`, et celle de `write` contre `active = False`. Comme
        `action_revoke` ecrit `rec.active = False`, desarmer la premiere
        laissait la seconde lever — l'essai voyait une exception et restait
        vert, la garde desarmee passait inapercue, et plus rien ne disait QUELLE garde mordait.
        « Le revoquer maintenant » n'existe que dans le refus de
        `action_revoke` ; « L'archiver maintenant » n'existe que dans celui de
        `write`. Chacune est donc couverte pour elle-meme.

        Pas de post-condition apres le bloc : `assertRaises` roule le savepoint
        en arriere, elle serait vraie quoi qu'il arrive.
        """
        self._poser()
        for etat in _WIPE_EN_COURS:
            self._forcer(wipe_state=etat)
            with self.assertRaises(UserError) as capture:
                self.machine.action_revoke()
            message = str(capture.exception)
            self.assertIn("Le revoquer maintenant", message, etat)
            self.assertNotIn("L'archiver maintenant", message, etat)
            self.assertIn("ne lui parviendrait jamais", message, etat)

    def test_la_garde_d_archiver_est_distincte_de_celle_de_revoquer(self):
        """L'autre moitie : `write` refuse `active = False` pour SA raison."""
        self._poser()
        with self.assertRaises(UserError) as capture:
            self.machine.sudo().write({"active": False})
        message = str(capture.exception)
        self.assertIn("L'archiver maintenant", message)
        self.assertNotIn("Le revoquer maintenant", message)

    def test_revoquer_ne_coupe_rien_quand_une_seule_fiche_est_fautive(self):
        """Le refus etait DANS la boucle : sur une selection de liste, les
        fiches d'AVANT la fautive etaient deja revoquees quand l'erreur
        remontait, et l'operateur lisait un echec sur un geste a moitie fait.

        ⚠️ `try/except` ET NON `assertRaises` : celui d'Odoo roule un savepoint
        en arriere, ce qui effacerait precisement l'ecriture partielle qu'on
        cherche. On laisse donc l'exception sortir a la main, on vide le cache
        vers la base, et on relit.

        Les DEUX ordres de selection sont eprouves : avec un seul, l'essai
        passerait pour rien si la fautive se trouvait en tete.
        """
        voisine, _token = self.Machine._enrol(
            self.org, self.jane, "jane-uuid-voisine", "bf-voisine")
        self._annoncer([CAPACITE_DEPART], machine=voisine)
        self._poser(machine=voisine)
        for selection in (self.machine | voisine, voisine | self.machine):
            try:
                selection.action_revoke()
            except UserError:
                pass
            else:
                self.fail("la selection aurait du etre refusee en entier")
            self.env.flush_all()
            self.env.invalidate_all()
            self.assertTrue(self.machine.active, "fiche saine revoquee")
            self.assertTrue(voisine.active, "fiche fautive revoquee")

    def test_revoquer_reste_possible_sans_ordre(self):
        self.machine.action_revoke()
        self.assertFalse(self.machine.active)

    def test_revoquer_reste_possible_apres_un_effacement_confirme(self):
        self._poser()
        self.machine._close_order(self.machine.wipe_order_id, "done")
        # Deja archivee par le compte rendu ; le bouton ne doit pas lever.
        self.assertFalse(self.machine.active)
        self.machine.action_revoke()
        self.assertFalse(self.machine.active)

    def test_annuler_l_ordre_rouvre_la_revocation(self):
        self._poser()
        self.machine.action_cancel_departure()
        self.machine.action_revoke()
        self.assertFalse(self.machine.active)


@tagged("post_install", "-at_install")
class TestGardeFous(_Base):
    def test_sans_le_droit_de_gardien_rien_ne_se_pose(self):
        """⚠️ Aucune post-condition apres le bloc : `assertRaises` roule un
        savepoint en arriere, et « l'etat n'a pas bouge » y serait vrai meme
        avec la garde desarmee. C'est le MESSAGE qui prouve."""
        self.env.user.sudo().write({"groups_id": [(3, self.env.ref(_GROUPE).id)]})
        with self.assertRaises(AccessError) as capture:
            self._poser()
        self.assertIn("ordonner le depart", str(capture.exception))
        with self.assertRaises(AccessError) as capture:
            self.machine.action_order_departure()
        self.assertIn("ordonner le depart", str(capture.exception))

    def test_sans_le_contexte_de_l_ecran_rien_ne_se_pose(self):
        """Le droit seul ne suffit pas : il faut etre passe par l'ecran.

        🔴 L'assertion porte sur la phrase PROPRE a cette garde-ci. La
        premiere version cherchait « Depart de la personne », qui figure AUSSI
        dans le message de la surcharge de `write` : quand on retirait la garde
        du contexte, l'appel descendait jusqu'au `write`, qui refusait avec sa
        phrase a lui, et l'essai restait vert en couvrant la MAUVAISE garde.
        Desarmer la garde ne faisait rien tomber. Deux
        gardes qui se recouvrent doivent se distinguer, sinon desarmer l'une ne
        se voit pas.
        """
        with self.assertRaises(AccessError) as capture:
            self.machine._order_departure("wipe", "par rpc")
        message = str(capture.exception)
        self.assertIn("ne se pose que par le bouton", message)
        self.assertNotIn("`write` ordinaire", message)

    def test_l_ecran_ne_se_cree_pas_sans_le_bouton(self):
        with self.assertRaises(AccessError):
            self.env["bf.policy.machine.departure"].create(
                {"machine_id": self.machine.id, "mode": "wipe"})

    def test_le_nom_d_hote_doit_etre_retape_exactement(self):
        action = self.machine.action_order_departure()
        wizard = self.env["bf.policy.machine.departure"].browse(action["res_id"])
        for frappe in ("", "BF-JANE", " bf-jane", "bf-jane ", "bf-jean"):
            wizard.sudo().confirmation = frappe
            with self.assertRaises(UserError) as capture:
                wizard.action_confirm()
            self.assertIn("ne correspond pas", str(capture.exception), frappe)
        # Ce qui prouve que les refus portaient bien sur la frappe : le MEME
        # ecran, avec le bon nom, pose l'ordre.
        wizard.sudo().confirmation = "bf-jane"
        wizard.action_confirm()
        self.assertEqual(self.machine.wipe_state, "ordered")

    def test_l_ecran_propose_le_reglage_de_l_organisation(self):
        self.org.revoke_action = "wipe"
        action = self.machine.action_order_departure()
        wizard = self.env["bf.policy.machine.departure"].browse(action["res_id"])
        self.assertEqual(wizard.mode, "wipe")

    def test_un_poste_deja_revoque_refuse_l_ordre(self):
        self.machine.action_revoke()
        with self.assertRaises(UserError) as capture:
            self._poser()
        self.assertIn("deja revoque", str(capture.exception))

    def test_un_seul_ordre_a_la_fois(self):
        self._poser()
        with self.assertRaises(UserError):
            self._poser()

    def test_un_poste_deja_efface_ET_CONSTATE_ne_se_reordonne_pas(self):
        """⚠️ « Deja efface » ne vaut que CONSTATE : voir
        TestUnDoneMenteurNImmunisePas pour l'autre moitie."""
        self._poser()
        self.machine._close_order(self.machine.wipe_order_id, "done")
        self.machine.sudo().active = True
        self._constater()
        with self.assertRaises(UserError) as capture:
            self._poser()
        self.assertIn("CONSTATE", str(capture.exception))

    def test_une_nature_d_ordre_inconnue_est_refusee(self):
        for mode in ("", "WIPE", "efface", None, "format"):
            with self.assertRaises(UserError) as capture:
                self._poser(mode=mode)
            self.assertIn("Nature d'ordre inconnue",
                          str(capture.exception), str(mode))

    def test_annuler_sans_ordre_est_refuse(self):
        with self.assertRaises(UserError):
            self.machine.action_cancel_departure()

    def test_annuler_sans_le_droit_est_refuse(self):
        self._poser()
        self.env.user.sudo().write({"groups_id": [(3, self.env.ref(_GROUPE).id)]})
        with self.assertRaises(AccessError) as capture:
            self.machine.action_cancel_departure()
        self.assertIn("ordonner le depart", str(capture.exception))


@tagged("post_install", "-at_install")
class TestTraceDeLOrdre(_Base):
    def test_la_fiche_porte_qui_quand_et_pourquoi(self):
        self._poser(mode="wipe", reason="Depart du 2026-11-30, portable non rendu")
        self.assertEqual(self.machine.wipe_state, "ordered")
        self.assertEqual(self.machine.wipe_mode, "wipe")
        self.assertEqual(self.machine.wipe_ordered_by, self.env.user)
        self.assertTrue(self.machine.wipe_ordered_on)
        self.assertEqual(self.machine.wipe_reason,
                         "Depart du 2026-11-30, portable non rendu")
        self.assertTrue(self.machine.wipe_pending)
        self.assertFalse(self.machine.wipe_delivered_on)

    def test_la_pose_est_journalisee(self):
        with self.assertLogs("odoo.addons.bf_policy.models.bf_policy",
                             "WARNING") as logs:
            self._poser(mode="wipe", reason="motif lisible")
        ligne = next(m for m in logs.output if "ORDRE DE DEPART" in m)
        self.assertIn("bf-jane", ligne)
        self.assertIn("jane-uuid-depart-1", ligne)
        self.assertIn("motif lisible", ligne)

    def test_le_motif_est_borne(self):
        self._poser(reason="x" * 400)
        self.assertEqual(len(self.machine.wipe_reason), 255)

    def test_un_ordre_repose_tire_un_nouvel_identifiant(self):
        self._poser()
        premier = self.machine.wipe_order_id
        self.machine.action_cancel_departure()
        self._poser()
        self.assertTrue(self.machine.wipe_order_id)
        self.assertNotEqual(self.machine.wipe_order_id, premier)


@tagged("post_install", "-at_install")
class TestCompteRenduDuPoste(_Base):
    def test_le_compte_rendu_archive_la_fiche_et_marque_le_sequestre(self):
        with patch.dict("os.environ", {escrow.ENV_VAR: _une_cle()}):
            ok, _raison = self.machine._escrow_disk_passphrase(_PHRASE)
            self.assertTrue(ok)
            self._poser(mode="wipe")
            ok, raison = self.machine._close_order(
                self.machine.wipe_order_id, "done", "2 volumes, 3 keyslots")
        self.assertTrue(ok, raison)
        self.assertEqual(self.machine.wipe_state, "done")
        self.assertFalse(self.machine.active)
        self.assertTrue(self.machine.wipe_closed_on)
        self.assertFalse(self.machine.wipe_order_id)
        # ⚠️ LA CLE EST CONSERVEE : un « done » est la parole du poste. Elle
        # est seulement MARQUEE a retirer, et c'est un geste humain qui
        # l'efface (voir TestSequestreSurParoleDuPoste).
        self.assertTrue(self.machine.disk_escrowed)
        self.assertTrue(self.machine.sudo().disk_passphrase_enc)
        self.assertTrue(self.machine.disk_escrow_to_drop)
        self.assertEqual(self.machine.wipe_detail, "2 volumes, 3 keyslots")

    def test_un_verrouillage_ne_touche_pas_au_sequestre(self):
        with patch.dict("os.environ", {escrow.ENV_VAR: _une_cle()}):
            self.machine._escrow_disk_passphrase(_PHRASE)
            self._poser(mode="lock")
            self.machine._close_order(self.machine.wipe_order_id, "done")
        self.assertEqual(self.machine.wipe_state, "done")
        # Le disque est intact : la fiche RESTE active et la cle sert encore.
        self.assertTrue(self.machine.active)
        self.assertTrue(self.machine.disk_escrowed)
        self.assertFalse(self.machine.disk_escrow_to_drop)

    def test_un_identifiant_qui_ne_correspond_pas_est_refuse(self):
        self._poser()
        for faux in ("", "autre-chose", self.machine.wipe_order_id + "x"):
            ok, raison = self.machine._close_order(faux, "done")
            self.assertFalse(ok, faux)
            self.assertEqual(raison, "identifiant d'ordre inconnu")
        self.assertEqual(self.machine.wipe_state, "ordered")
        self.assertTrue(self.machine.active)

    def test_un_compte_rendu_sans_ordre_est_refuse(self):
        ok, raison = self.machine._close_order("peu importe", "done")
        self.assertFalse(ok)
        self.assertEqual(raison, "aucun ordre en cours")
        self.assertTrue(self.machine.active)

    def test_un_compte_rendu_apres_annulation_ne_ferme_rien(self):
        self._poser()
        identifiant = self.machine.wipe_order_id
        self.machine.action_cancel_departure()
        ok, _raison = self.machine._close_order(identifiant, "done")
        self.assertFalse(ok)
        self.assertEqual(self.machine.wipe_state, "none")
        self.assertTrue(self.machine.active)

    def test_un_echec_ne_retire_pas_l_ordre_et_se_compte(self):
        self._poser()
        identifiant = self.machine.wipe_order_id
        for attendu in (1, 2, 3):
            ok, _raison = self.machine._close_order(
                identifiant, "failed", f"cryptsetup a rendu {attendu}")
            self.assertTrue(ok)
            self.assertEqual(self.machine.wipe_failures, attendu)
            self.assertEqual(self.machine.wipe_state, "failed")
            self.assertTrue(self.machine.active)
            # L'ordre reste servi : le poste le retentera.
            self.assertTrue(self.machine._order_block())
            self.assertEqual(self.machine.wipe_order_id, identifiant)
        self.assertIn("cryptsetup a rendu 3", self.machine.wipe_detail)

    def test_un_echec_sans_detail_le_dit(self):
        self._poser()
        self.machine._close_order(self.machine.wipe_order_id, "failed", "   ")
        self.assertEqual(self.machine.wipe_detail, "echec sans detail")

    def test_le_detail_est_borne(self):
        self._poser()
        self.machine._close_order(self.machine.wipe_order_id, "done", "y" * 400)
        self.assertEqual(len(self.machine.wipe_detail), 255)


@tagged("post_install", "-at_install")
class TestBlocServi(_Base):
    def test_rien_a_servir_sans_ordre(self):
        self.assertEqual(self.machine._order_block(), {})

    def test_le_bloc_nomme_sa_machine(self):
        self._poser(mode="wipe", reason="motif")
        bloc = self.machine._order_block()
        self.assertEqual(bloc["machine_uuid"], "jane-uuid-depart-1")
        self.assertEqual(bloc["mode"], "wipe")
        self.assertEqual(bloc["order_id"], self.machine.wipe_order_id)
        self.assertEqual(bloc["retries"], 0)

    def test_le_bloc_ne_porte_pas_le_motif_du_depart(self):
        """Le poste n'en a aucun usage, et il finit en 0644 sur son disque.

        Servi, le motif atterrissait dans policy-public.json, lisible de tout
        le monde : la personne visee y lisait la note des ressources humaines
        et apprenait qu'un effacement etait en route.
        """
        self._poser(mode="wipe", reason="Conge pour faute grave, dossier RH 12")
        bloc = self.machine._order_block()
        self.assertNotIn("reason", bloc)
        self.assertNotIn("faute grave", json.dumps(bloc))
        # Mais la fiche, elle, le garde.
        self.assertIn("faute grave", self.machine.wipe_reason)

    def test_le_bloc_ne_porte_aucun_secret_de_la_machine(self):
        self._poser()
        bloc = json.dumps(self.machine._order_block())
        self.assertNotIn(self.token, bloc)
        self.assertNotIn(self.machine.sudo().token_hash, bloc)

    def test_la_politique_dit_ce_que_l_organisation_ferait(self):
        for reglage in ("lock", "wipe"):
            self.org.revoke_action = reglage
            politique = self.org.get_policy_json(self.jane)
            self.assertEqual(politique["departure"]["on_revoke"], reglage)
            self.assertNotIn("order", politique["departure"])

    def test_le_defaut_d_une_organisation_est_de_verrouiller(self):
        company = self.env["res.company"].create({"name": "Fresh Test Co."})
        org = self.env["bf.policy.org"].create({"company_id": company.id})
        self.assertEqual(org.revoke_action, "lock")

    def test_la_fenetre_hors_ligne_est_rappelee(self):
        self.org.offline_max_days = 3
        politique = self.org.get_policy_json(self.jane)
        self.assertEqual(politique["departure"]["offline_max_days"], 3)

    def test_la_politique_v2_ne_porte_JAMAIS_l_ordre(self):
        """Plus de cle `order` dans la charge v2, meme avec un
        ordre en vol et un usager parfaitement autorise.

        Deux defauts fermes d'un coup : l'ordre atterrissait dans
        `policy-public.json` (0644), lisible par la personne visee et reecrit a
        chaque passage tant qu'il echouait ; et un agent qui ne connait pas ce
        bloc l'IGNORAIT en sortant 0, unite verte, la fiche affichant « Ordre
        remis au poste » pour toujours.
        """
        self._poser(mode="wipe")
        politique = self.org.get_policy_json(self.jane)
        self.assertNotIn("order", politique["departure"])
        self.assertNotIn(self.machine.wipe_order_id or "x",
                         json.dumps(politique))
        self.assertNotIn("jane-uuid-depart-1", json.dumps(politique))
        # Et le bloc garde ce qui est purement informatif.
        self.assertEqual(set(politique["departure"]),
                         {"on_revoke", "offline_max_days"})

    def test_meme_avec_un_poste_la_politique_ne_porte_jamais_d_ordre(self):
        """Garde par la SORTIE et non plus par la signature.

        L'essai d'avant exigeait que `get_policy_json` n'ait PAS de parametre
        `machine` : la forme tenait le contrat. Les sieges partages
        (18.0.2.12.0) le font revenir, et legitimement — la
        politique d'un poste partage depend du poste, pour ses emprunteurs et son
        nom d'hote. Garder le contrat par la signature interdisait donc une
        fonctionnalite qu'il ne visait pas.

        Ce qui compte se mesure a la sortie, et plus largement qu'avant : un ordre
        en vol, le poste passe en argument, sur le chemin PERSONNEL comme sur
        celui d'un SIEGE, et la charge v2 ne porte ni `departure.order` ni
        `order_only`. Un ordre ne voyage que par `get_departure_only_json`.
        """
        self._poser()
        chemins = [("personnel", self.org.get_policy_json(
            self.jane, machine=self.machine))]
        chemins.append(("siege", self._politique_de_siege()))
        for chemin, politique in chemins:
            with self.subTest(chemin=chemin):
                self.assertEqual(politique["schema"], "bf-policy/v2")
                self.assertNotIn("order", politique["departure"])
                self.assertNotIn("order_only", politique)

    def _politique_de_siege(self):
        """La politique d'un poste PARTAGE qui porte lui aussi un ordre.

        Le mode annuaire est pose ici : un profil de siege actif l'exige (avec des
        comptes locaux, l'installateur ne cree qu'un compte, celui de l'operateur).
        """
        self.org.sudo().write({
            "login_mode": "sssd",
            "ldap_uri": "ldaps://annuaire.example.test:636",
            "ldap_base_dn": "dc=example,dc=test"})
        profil = self.env["bf.policy.seat.profile"].create({
            "org_id": self.org.id, "name": "Laboratoire", "code": "labo-essai",
            "login_groups": "eleves"})
        poste, _jeton = self.Machine._enrol(
            self.org, self.jane, "labo-uuid-depart-1", "", seat_profile=profil)
        poste._touch("203.0.113.2", [CAPACITE_DEPART])
        self._poser(machine=poste)
        return self.org.get_policy_json(
            self.env["res.users"], seat_profile=profil, machine=poste)

    def test_sans_machine_la_politique_ne_porte_jamais_d_ordre(self):
        self._poser()
        politique = self.org.get_policy_json(self.jane)
        self.assertNotIn("order", politique["departure"])

    def test_la_remise_se_note_une_fois(self):
        self._poser()
        self.machine._mark_order_delivered()
        self.assertEqual(self.machine.wipe_state, "delivered")
        premiere = self.machine.wipe_delivered_on
        self.assertTrue(premiere)
        self.machine._mark_order_delivered()
        self.assertEqual(self.machine.wipe_delivered_on, premiere)

    def test_la_remise_ne_note_rien_sans_ordre(self):
        self.machine._mark_order_delivered()
        self.assertEqual(self.machine.wipe_state, "none")
        self.assertFalse(self.machine.wipe_delivered_on)

    def test_la_premiere_remise_ne_se_reecrit_jamais(self):
        """La garde `if not self.wipe_delivered_on`.

        Sans elle, la date de PREMIERE remise se reecrivait a chaque passage du
        poste. Et l'essai « la remise se note une fois » ne le voyait pas : les
        deux appels tombent dans la meme seconde, donc la valeur reecrite est
        identique. On vieillit donc la date entre les deux.
        """
        self._poser()
        self.machine._mark_order_delivered()
        veille = fields.Datetime.now() - timedelta(days=1)
        self._forcer(wipe_delivered_on=veille)
        self.machine._mark_order_delivered()
        self.assertEqual(self.machine.wipe_delivered_on, veille)

    def test_apres_un_echec_la_remise_ne_perd_pas_la_date(self):
        self._poser()
        self.machine._mark_order_delivered()
        premiere = self.machine.wipe_delivered_on
        self.machine._close_order(self.machine.wipe_order_id, "failed", "bute")
        self.machine._mark_order_delivered()
        self.assertEqual(self.machine.wipe_delivered_on, premiere)


def _une_cle():
    from cryptography.fernet import Fernet
    return Fernet.generate_key().decode()


@tagged("post_install", "-at_install")
class TestCheminHttp(_HttpBase):
    """Le chemin reel : /machine sert l'ordre, /departure-done le ferme."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.jane, = _users(cls.env, cls.company,
                           ("Jane Doe", "jane.doe@example.test", "base.group_user"))
        cls.autre, = _users(cls.env, cls.company,
                            ("Alex Doe", "alex.doe@example.test", "base.group_user"))
        Machine = cls.env["bf.policy.machine"]
        cls.machine, cls.token = Machine._enrol(
            cls.org, cls.jane, "uuid-http-depart-1", "bf-jane")
        cls.voisine, cls.token_voisine = Machine._enrol(
            cls.org, cls.autre, "uuid-http-depart-2", "bf-alex")
        cls.env.user.sudo().write({"groups_id": [(4, cls.env.ref(_GROUPE).id)]})
        cls.env.flush_all()

    def _sync(self, token=None):
        return self._call(_MACHINE,
                          bearer=f"bfos-machine {token or self.token}")

    def _rendre(self, body, token=None):
        return self._call(_DONE, body=body,
                          bearer=f"bfos-machine {token or self.token}")

    def _poser(self, mode="wipe", machine=None):
        machine = machine if machine is not None else self.machine
        machine.with_context(**{_WIPE_CTX: True})._order_departure(mode, "essai")
        self.env.flush_all()

    def test_la_synchro_sert_l_ordre_et_note_la_remise(self):
        self._poser()
        resp = self._sync()
        self.assertEqual(resp.status_code, 200)
        ordre = resp.json()["departure"]["order"]
        self.assertEqual(ordre["machine_uuid"], "uuid-http-depart-1")
        self.assertEqual(ordre["mode"], "wipe")
        self.assertEqual(self.machine.wipe_state, "delivered")
        self.assertTrue(self.machine.wipe_delivered_on)

    def test_une_synchro_sans_ordre_ne_porte_pas_la_cle(self):
        resp = self._sync()
        self.assertEqual(resp.status_code, 200)
        self.assertNotIn("order", resp.json()["departure"])

    def test_me_ne_porte_jamais_d_ordre(self):
        self._poser()
        resp = self._call(_ME, {"email": "jane.doe@example.test"})
        self.assertEqual(resp.status_code, 200)
        self.assertNotIn("order", resp.json()["departure"])

    def test_la_voisine_ne_recoit_pas_l_ordre_du_poste_d_a_cote(self):
        self._poser()
        resp = self._sync(self.token_voisine)
        self.assertEqual(resp.status_code, 200)
        self.assertNotIn("order", resp.json()["departure"])

    def test_le_compte_rendu_ferme_l_ordre(self):
        self._poser()
        ordre = self._sync().json()["departure"]["order"]
        resp = self._rendre({"order_id": ordre["order_id"], "result": "done",
                             "detail": "1 volume"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), {"accepted": True, "result": "done"})
        self.assertEqual(self.machine.wipe_state, "done")
        self.assertFalse(self.machine.active)

    def test_la_synchro_suivante_est_coupee_apres_l_effacement(self):
        self._poser()
        ordre = self._sync().json()["departure"]["order"]
        self._rendre({"order_id": ordre["order_id"], "result": "done"})
        # La fiche est archivee : _authenticate ne la voit plus.
        self.assertEqual(self._sync().status_code, 401)

    def test_un_compte_rendu_sans_jeton_de_machine_est_refuse(self):
        self._poser()
        for bearer in ("", "jeton-opaque", "bfos-machine "):
            resp = self._call(_DONE, body={"order_id": "x", "result": "done"},
                              bearer=bearer or None)
            self.assertEqual(resp.status_code, 401, bearer)
        self.assertEqual(self.machine.wipe_state, "ordered")

    def test_le_compte_rendu_d_une_voisine_ne_ferme_pas_notre_ordre(self):
        self._poser()
        ordre = self._sync().json()["departure"]["order"]
        resp = self._rendre({"order_id": ordre["order_id"], "result": "done"},
                            token=self.token_voisine)
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(self.machine.wipe_state, "delivered")
        self.assertTrue(self.machine.active)

    def test_un_identifiant_inconnu_rend_409(self):
        self._poser()
        resp = self._rendre({"order_id": "pas-le-bon", "result": "done"})
        self.assertEqual(resp.status_code, 409)
        self.assertEqual(resp.json()["error"], "identifiant d'ordre inconnu")
        self.assertTrue(self.machine.active)

    def test_un_resultat_hors_vocabulaire_rend_400(self):
        self._poser()
        ordre = self._sync().json()["departure"]["order"]
        for result in ("DONE", "ok", "", "wiped", None, "REFUSED", "refuse"):
            resp = self._rendre({"order_id": ordre["order_id"], "result": result})
            self.assertEqual(resp.status_code, 400, result)
        self.assertTrue(self.machine.active)

    def test_un_refus_du_poste_est_accepte(self):
        """Cote serveur : sans ce mot, le poste recevait 400.

        Il prenait alors le 400 pour un refus definitif et ne redisait plus
        rien : la fiche restait « ordre remis » pour toujours, alors que le
        poste avait dit explicitement qu'il n'executerait pas.
        """
        self._poser()
        ordre = self._sync().json()["departure"]["order"]
        resp = self._rendre({"order_id": ordre["order_id"], "result": "refused",
                             "detail": "l'ordre ne nomme pas cette machine"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json(), {"accepted": True, "result": "refused"})
        self.assertEqual(self.machine.wipe_state, "refused")
        self.assertIn("ne nomme pas cette machine", self.machine.wipe_detail)

    def test_un_refus_laisse_l_ordre_ouvert_et_servi(self):
        self._poser()
        ordre = self._sync().json()["departure"]["order"]
        self._rendre({"order_id": ordre["order_id"], "result": "refused",
                      "detail": "uuid de la fiche perime"})
        # Rien d'archive, l'ordre toujours servi, le meme identifiant.
        self.assertTrue(self.machine.active)
        encore = self._sync().json()["departure"]["order"]
        self.assertEqual(encore["order_id"], ordre["order_id"])
        # Et la cause levee, le poste peut encore rendre compte pour de bon.
        resp = self._rendre({"order_id": ordre["order_id"], "result": "done"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self.machine.wipe_state, "done")

    def test_un_corps_illisible_rend_400(self):
        self._poser()
        resp = self._call(_DONE, body="pas du json",
                          bearer=f"bfos-machine {self.token}")
        self.assertEqual(resp.status_code, 400)

    def test_un_echec_signale_laisse_l_ordre_servi(self):
        self._poser()
        ordre = self._sync().json()["departure"]["order"]
        resp = self._rendre({"order_id": ordre["order_id"], "result": "failed",
                             "detail": "cryptsetup absent"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self.machine.wipe_state, "failed")
        self.assertTrue(self.machine.active)
        encore = self._sync().json()["departure"]["order"]
        self.assertEqual(encore["order_id"], ordre["order_id"])
        self.assertEqual(encore["retries"], 1)

    def test_l_ordre_servi_porte_sa_cible_et_pas_le_motif(self):
        self.machine.with_context(**{_WIPE_CTX: True})._order_departure(
            "lock", "Depart du 2026-11-30, dossier RH 12")
        self.env.flush_all()
        ordre = self._sync().json()["departure"]["order"]
        self.assertEqual(ordre["target_login"], "jane.doe@example.test")
        self.assertIs(ordre["seat_only"], False)
        self.assertNotIn("reason", ordre)
        self.assertNotIn("dossier RH", json.dumps(ordre))

    def test_un_compte_rendu_apres_annulation_rend_409_et_laisse_une_trace(self):
        """Le cas qui a decide du contrat : l'operateur annule pendant que le
        poste efface. Le disque est detruit — Odoo doit le savoir."""
        self._poser()
        ordre = self._sync().json()["departure"]["order"]
        self.machine.action_cancel_departure()
        self.env.flush_all()
        resp = self._rendre({"order_id": ordre["order_id"], "result": "done",
                             "detail": "2 volumes, 3 keyslots"})
        self.assertEqual(resp.status_code, 409)
        self.machine.invalidate_recordset()
        self.assertIn("2 volumes, 3 keyslots", self.machine.wipe_detail)
        self.assertTrue(self.machine.message_ids.filtered(
            lambda m: "HORS ORDRE" in (m.body or "")))


@tagged("post_install", "-at_install")
class TestUsagerCoupeMaisOrdreEnAttente(_HttpBase):
    """Le piege dans sa forme la plus courante.

    Au depart de quelqu'un, on ne revoque pas ses postes un par un : on le sort
    du groupe autorise, ou on archive son compte. /machine rejoue cette
    autorisation a chaque synchronisation et repondait 403 — le canal se
    refermait avant que l'ordre ne passe, et le poste gardait sa politique ET
    son cache d'identifiants pendant tout `offline_max_days`.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.jane, = _users(cls.env, cls.company,
                           ("Jane Doe", "jane.doe@example.test", "base.group_user"))
        cls.machine, cls.token = cls.env["bf.policy.machine"]._enrol(
            cls.org, cls.jane, "uuid-coupe-1", "bf-jane")
        cls.env.user.sudo().write({"groups_id": [(4, cls.env.ref(_GROUPE).id)]})
        cls.env.flush_all()

    def _sync(self):
        return self._call(_MACHINE, bearer=f"bfos-machine {self.token}")

    def _poser(self, mode="wipe"):
        self.machine.with_context(**{_WIPE_CTX: True})._order_departure(mode, "depart")
        self.env.flush_all()

    def _couper(self):
        self.jane.sudo().active = False
        self.env.flush_all()

    def test_sans_ordre_un_usager_coupe_reste_coupe(self):
        self._couper()
        resp = self._sync()
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(resp.json(),
                         {"error": "user not authorized to provision"})

    def test_avec_un_ordre_la_charge_reduite_passe(self):
        self._poser()
        self._couper()
        resp = self._sync()
        self.assertEqual(resp.status_code, 200)
        charge = resp.json()
        self.assertTrue(charge["order_only"])
        self.assertEqual(charge["departure"]["order"]["machine_uuid"],
                         "uuid-coupe-1")
        self.assertEqual(charge["departure"]["order"]["mode"], "wipe")
        self.assertEqual(self.machine.wipe_state, "delivered")
        self.assertTrue(self.machine.wipe_delivered_on)

    def test_la_charge_reduite_ne_peut_pas_etre_prise_pour_une_politique(self):
        """Le controle de forme de l'agent EN PRODUCTION doit la REJETER.

        Cet essai en tire la lecon : verifier l'absence de
        secrets ne suffisait pas. L'agent du parc valide ce qu'il recoit par
        `schema == "bf-policy/v2"` ET `install` present — et la charge reduite
        portait exactement ces deux choses, l'`install: {}` vide etant
        precisement ce qui la faisait passer. Elle devenait le
        provisioning.json du poste, qui perdait sa configuration de session
        sans jamais executer l'ordre.
        """
        # La cle de sequestre : l'inverse de `ldap_bind_password` chiffre, et
        # `_with_key()` ne couvre que les appels HTTP du double.
        with self._with_key():
            self.org.write({"login_mode": "sssd",
                            "ldap_uri": "ldaps://ldap.example.test:636",
                            "ldap_bind_dn": "cn=svc,dc=example,dc=test",
                            "ldap_bind_password": "secret-de-liaison"})
        self._poser()
        self._couper()
        charge = self._sync().json()
        # Le controle de forme de l'agent de production, mot pour mot.
        self.assertNotEqual(charge["schema"], "bf-policy/v2")
        self.assertEqual(charge["schema"], ORDER_SCHEMA)
        self.assertNotIn("install", charge)
        self.assertFalse(isinstance(charge.get("install"), dict))
        self.assertTrue(charge["order_only"])
        # Et aucun bloc de politique, ni le secret de liaison.
        for bloc in ("session", "apps", "services", "policies", "browser",
                     "org", "user"):
            self.assertNotIn(bloc, charge, bloc)
        self.assertNotIn("secret-de-liaison", json.dumps(charge))

    def test_la_charge_reduite_nomme_la_cible_dans_l_ORDRE(self):
        """La cible voyage avec l'ordre, pas avec la politique.

        Le poste deduisait la personne a purger de `policy["user"]["login"]` —
        vide sur un poste partage, ce qui lui faisait purger le cache de tous
        les emprunteurs.
        """
        self._poser(mode="lock")
        self._couper()
        charge = self._sync().json()
        self.assertNotIn("user", charge)
        ordre = charge["departure"]["order"]
        self.assertEqual(ordre["target_login"], "jane.doe@example.test")
        # Defaut : la purge COMPLETE, celle qui ferme la fenetre hors ligne.
        self.assertIs(ordre["seat_only"], False)

    def test_le_compte_rendu_passe_aussi_quand_l_usager_est_coupe(self):
        self._poser()
        self._couper()
        ordre = self._sync().json()["departure"]["order"]
        resp = self._call(_DONE,
                          body={"order_id": ordre["order_id"], "result": "done"},
                          bearer=f"bfos-machine {self.token}")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self.machine.wipe_state, "done")
        self.assertFalse(self.machine.active)

    def test_apres_la_confirmation_le_poste_est_coupe_pour_de_bon(self):
        self._poser()
        self._couper()
        ordre = self._sync().json()["departure"]["order"]
        self._call(_DONE, body={"order_id": ordre["order_id"], "result": "done"},
                   bearer=f"bfos-machine {self.token}")
        self.assertEqual(self._sync().status_code, 401)

    def test_un_ordre_annule_referme_le_canal(self):
        self._poser()
        self._couper()
        self.assertEqual(self._sync().status_code, 200)
        self.machine.action_cancel_departure()
        self.env.flush_all()
        self.assertEqual(self._sync().status_code, 403)


@tagged("post_install", "-at_install")
class TestCorpsHostile(_Base):
    """Un identifiant d'ordre arrive d'un client : il ne doit jamais lever."""

    def test_un_identifiant_non_ascii_est_refuse_sans_lever(self):
        self._poser()
        for faux in ("ordré-accentué", "日本語", "\x00\x01", "é" * 200):
            ok, raison = self.machine._close_order(faux, "done")
            self.assertFalse(ok, faux)
            self.assertEqual(raison, "identifiant d'ordre inconnu")
        self.assertEqual(self.machine.wipe_state, "ordered")
        self.assertTrue(self.machine.active)


@tagged("post_install", "-at_install")
class TestDroitsParLesDonnees(TransactionCase):
    """Les droits de l'ordre passent par les DONNEES, et on l'eprouve avec de
    vrais roles.

    Ce que la suite ne faisait pas : un seul `with_user`. Tout passait en
    superutilisateur, ou ni les `groups=` des champs ni les regles d'acces ne
    mordent — et c'est precisement la que l'ordre etait creux. Un administrateur
    d'Odoo SANS le droit de gardien posait un vrai ordre d'effacement par un
    `write` ordinaire, et l'action « Archiver » de la liste defaisait le piege
    central de l'ordre de depart (une fiche archivee tombe en 401, donc l'ordre ne part
    jamais).
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env["res.company"].create({"name": "Doe Test Co."})
        cls.org = cls.env["bf.policy.org"].create({
            "company_id": cls.company.id, "domain": _HOST,
            "provision_mode": "any", "disk_escrow": True})
        # ⚠️ TOUS administrateurs d'Odoo : c'est le cas le plus favorable a un
        # contournement, et le seul role qui voit les fiches de postes.
        cls.jane, cls.richard, cls.sylvie = _users(
            cls.env, cls.company,
            ("Jane Doe", "jane.doe@example.test", "base.group_system"),
            ("Richard Roe", "richard.roe@example.test", "base.group_system"),
            ("Sylvie Roe", "sylvie.roe@example.test", "base.group_system"))
        gardien = cls.env.ref("bf_policy.group_machine_wipe")
        (cls.richard | cls.sylvie).write({"groups_id": [(4, gardien.id)]})
        cls.machine, _token = cls.env["bf.policy.machine"].with_context(
            active_test=False)._enrol(
                cls.org, cls.jane, "uuid-droits-0001", "bf-jane")
        cls.machine._touch("203.0.113.1", [CAPACITE_DEPART])
        # 🔴 CALCULE, ET PLUS ECRIT A LA MAIN. La liste en dur en comptait 13
        # pour 14 champs, et le manquant etait `wipe_refusals` — celui que le
        # tour precedent venait d'ajouter. Une liste d'essai qui se recopie a
        # la main derive au premier champ suivant, et c'est l'essai des DROITS
        # qui derive. On lit donc le modele, et un essai a part exige que TOUT
        # champ `wipe_*` porte le droit de gardien.
        cls._CHAMPS = tuple(sorted(
            nom for nom, champ in cls.env["bf.policy.machine"]._fields.items()
            if champ.groups == "bf_policy.group_machine_wipe"))
        cls.env.flush_all()

    def test_tout_champ_d_ordre_porte_le_droit_de_gardien(self):
        """L'invariant, plutot qu'une liste a recopier.

        Ce que l'ancienne liste en dur n'a pas vu : `wipe_refusals`, ajoute au
        tour precedent, n'etait eprouve par personne. Ici, un champ `wipe_*`
        ajoute demain sans `groups=` fait tomber cet essai.
        """
        champs = self.env["bf.policy.machine"]._fields
        sans_droit = sorted(
            nom for nom, champ in champs.items()
            if nom.startswith("wipe_")
            and champ.groups != "bf_policy.group_machine_wipe")
        self.assertEqual(sans_droit, [])
        self.assertIn("wipe_refusals", self._CHAMPS)
        self.assertEqual(
            len(self._CHAMPS),
            len([n for n in champs if n.startswith("wipe_")]))

    def _poser(self, par=None, mode="wipe"):
        par = par or self.richard
        self.machine.with_user(par).with_context(
            **{_WIPE_CTX: True})._order_departure(mode, "depart")
        self.machine.invalidate_recordset()

    def test_les_champs_de_l_ordre_sont_illisibles_sans_le_droit(self):
        vus = self.machine.with_user(self.jane).fields_get()
        for champ in self._CHAMPS:
            self.assertNotIn(champ, vus, champ)
        lu = self.machine.with_user(self.jane).read()[0]
        for champ in self._CHAMPS:
            self.assertNotIn(champ, lu, champ)
        for champ in self._CHAMPS:
            with self.assertRaises(AccessError, msg=champ):
                self.machine.with_user(self.jane).read([champ])
        with self.assertRaises(AccessError):
            self.machine.with_user(self.jane).export_data(
                ["hostname", "wipe_state"])

    def test_un_gardien_les_lit(self):
        vus = self.machine.with_user(self.richard).fields_get()
        for champ in self._CHAMPS:
            self.assertIn(champ, vus, champ)
        lu = self.machine.with_user(self.richard).read(["wipe_state"])[0]
        self.assertEqual(lu["wipe_state"], "none")
        exporte = self.machine.with_user(self.richard).export_data(
            ["hostname", "wipe_state"])["datas"]
        self.assertTrue(exporte)

    def test_sans_le_droit_un_write_ne_pose_pas_d_ordre(self):
        """Le refus est porte par les DONNEES, pas par le contexte.

        On fabrique meme le contexte des chemins de service — il voyage par
        RPC, donc il ne protege rien a lui seul — pour montrer que ce sont les
        `groups=` des champs qui refusent.
        """
        for contexte in ({}, {_WIPE_SRV_CTX: True}, {_WIPE_CTX: True}):
            with self.assertRaises(AccessError, msg=str(contexte)):
                self.machine.with_user(self.jane).with_context(
                    **contexte).write({"wipe_state": "ordered",
                                       "wipe_mode": "wipe"})
        # ⚠️ Pas de relecture apres les blocs : `assertRaises` roule un
        # savepoint en arriere, « l'etat n'a pas bouge » y est vrai meme avec
        # la garde desarmee. Ce qui prouve, c'est le type et le message.

    def test_meme_un_gardien_ne_pose_pas_d_ordre_hors_de_l_ecran(self):
        with self.assertRaises(AccessError) as capture:
            self.machine.with_user(self.richard).write(
                {"wipe_state": "ordered", "wipe_mode": "wipe"})
        self.assertIn("Depart de la personne", str(capture.exception))

    def test_archiver_une_fiche_qui_porte_un_ordre_est_refuse(self):
        """Le piege central de l'ordre de depart, par l'affordance standard d'Odoo.

        « Archiver » passe par `write({"active": False})` et contournait donc
        le refus de `action_revoke` : la fiche archivee tombait en 401 et
        l'ordre ne parvenait jamais au poste.
        """
        self._poser()
        for usager in (self.jane, self.richard):
            with self.assertRaises(UserError, msg=usager.login) as capture:
                self.machine.with_user(usager).write({"active": False})
            self.assertIn("L'archiver maintenant", str(capture.exception),
                          usager.login)
        with self.assertRaises(UserError) as capture:
            self.machine.with_user(self.richard).toggle_active()
        self.assertIn("L'archiver maintenant", str(capture.exception))

    def test_la_cle_de_l_ecran_seule_ne_pose_pas_un_ordre(self):
        """Le symetrique du precedent, sur la branche des CHAMPS d'ordre.

        `self.env.su` est exige EN PLUS de la cle de contexte dans les deux
        branches de `write`, parce qu'un contexte voyage par RPC alors que le
        mode superutilisateur ne s'obtient pas a distance. Sans cet essai, la
        branche des champs n'etait couverte que par des appels SANS cle, donc
        retirer `self.env.su` de cette ligne-la ne faisait rien tomber.
        """
        for usager in (self.jane, self.richard):
            with self.assertRaises(AccessError, msg=usager.login):
                self.machine.with_user(usager).with_context(
                    **{_WIPE_CTX: True}).write(
                        {"wipe_state": "ordered", "wipe_mode": "wipe"})

    def test_la_cle_de_contexte_seule_ne_desarme_pas_le_refus_d_archiver(self):
        """🔴 Le refus ne tenait qu'a une cle de CONTEXTE, qui voyage par
        RPC — `with_context(bf_policy_wipe_from_service=True).write({"active":
        False})` defaisait le piege central de l'ordre depuis n'importe quel
        client. Et `active` n'a pas de `groups=` derriere pour rattraper.

        Le refus exige donc maintenant `self.env.su` EN PLUS de la cle, comme
        `BfPolicyMachineDeparture.create` le faisait deja : le mode
        superutilisateur ne s'obtient pas a distance. Tous les appelants
        legitimes du module passent par `self.sudo()`.
        """
        self._poser()
        for usager in (self.jane, self.richard):
            with self.assertRaises(UserError, msg=usager.login) as capture:
                self.machine.with_user(usager).with_context(
                    **{_WIPE_SRV_CTX: True}).write({"active": False})
            self.assertIn("L'archiver maintenant", str(capture.exception),
                          usager.login)
        # La meme cle, avec le mode superutilisateur, reste le chemin du
        # compte rendu du poste : c'est ce qui archive apres un effacement.
        self.machine._close_order(self.machine.sudo().wipe_order_id, "done")
        self.machine.invalidate_recordset()
        self.assertFalse(self.machine.active)

    def test_revoquer_marche_pour_un_administrateur_SANS_le_droit(self):
        """🔴 « Revoquer » etait MORT pour tout le monde a la pose.

        `action_revoke` lisait `rec.wipe_state` sans `sudo()` alors que le
        champ est passe sous `groups=` — et `group_machine_wipe` est VIDE a
        l'installation, par construction. Le geste qu'on presse quand un
        portable est vole levait donc AccessError pour tout administrateur,
        gardien compris tant qu'il ne s'etait pas attribue le droit. Aucun
        essai ne le voyait : les sept appels tournaient en superutilisateur,
        ou ni les `groups=` ni les regles d'acces ne mordent.
        """
        jetable, _token = self.env["bf.policy.machine"]._enrol(
            self.org, self.jane, "uuid-droits-revoc", "bf-revoc")
        jetable.with_user(self.jane).action_revoke()
        jetable.invalidate_recordset()
        self.assertFalse(jetable.active)

    def test_revoquer_sous_un_ordre_refuse_PROPREMENT_sans_le_droit(self):
        """Le refus utile doit sortir, et pas un AccessError sur le champ."""
        self._poser()
        with self.assertRaises(UserError) as capture:
            self.machine.with_user(self.jane).action_revoke()
        self.assertNotIsInstance(capture.exception, AccessError)
        self.assertIn("Le revoquer maintenant", str(capture.exception))

    def test_l_uuid_et_le_nom_d_hote_ne_se_reecrivent_pas_sous_un_ordre(self):
        """🔴 Reecrire l'UUID NEUTRALISE l'ordre, en silence.

        La garde du poste compare l'UUID de l'ordre a celui de son propre
        /etc/bluefox/machine.json avant de toucher a quoi que ce soit : un UUID
        reecrit fait refuser cet ordre a CHAQUE synchronisation, pour toujours.
        C'est annuler un effacement sans porter le droit qui permet de
        l'annuler, et sans la ligne de journal qu'« Annuler l'ordre » laisse.
        Reecrire le nom d'hote detruit, lui, la valeur de preuve de la retape.
        Ni l'un ni l'autre n'a de `groups=`, a dessein : l'exploitation
        courante les lit et les corrige — mais pas sous un ordre en vol.
        """
        self._poser()
        for usager in (self.jane, self.richard):
            for vals in ({"machine_uuid": "uuid-vole-0001"},
                         {"hostname": "bf-autre-chose"},
                         {"machine_uuid": "x" * 12, "hostname": "bf-x"}):
                with self.assertRaises(UserError,
                                       msg=f"{usager.login} {vals}") as capture:
                    self.machine.with_user(usager).write(vals)
                self.assertIn("ne se reecrivent pas maintenant",
                              str(capture.exception))

    def test_l_uuid_et_le_nom_d_hote_restent_corrigeables_sans_ordre(self):
        """Le refus est ETROIT : il ne ferme pas la correction ordinaire."""
        self.machine.with_user(self.jane).write({"hostname": "bf-renomme"})
        self.machine.invalidate_recordset()
        self.assertEqual(self.machine.hostname, "bf-renomme")

    def test_le_marqueur_de_sequestre_ne_s_efface_pas_de_passage(self):
        """`disk_escrow_to_drop` ne porte pas le prefixe `wipe_`, donc il
        echappait a la garde de `write` : n'importe quel administrateur faisait
        disparaitre, sans trace, la seule chose qui dit qu'un geste humain
        attend sur un disque — et depuis cette garde, celle qui decide si « deja
        efface » vaut constate ou simple parole du poste."""
        self._poser()
        self.machine._close_order(self.machine.sudo().wipe_order_id, "done")
        self.machine.invalidate_recordset()
        self.assertTrue(self.machine.sudo().disk_escrow_to_drop)
        for usager in (self.jane, self.richard):
            with self.assertRaises(AccessError, msg=usager.login) as capture:
                self.machine.with_user(usager).write(
                    {"disk_escrow_to_drop": False})
            self.assertIn("disk_escrow_to_drop", str(capture.exception))

    def test_archiver_reste_possible_sans_ordre(self):
        """Le refus est etroit : il ne ferme pas la revocation ordinaire."""
        self.machine.with_user(self.jane).write({"active": False})
        self.machine.invalidate_recordset()
        self.assertFalse(self.machine.active)

    def test_l_ecran_et_le_compte_rendu_du_poste_passent(self):
        action = self.machine.with_user(self.richard).action_order_departure()
        ecran = self.env["bf.policy.machine.departure"].with_user(
            self.richard).browse(action["res_id"])
        # `mode` explicite : le defaut vient de l'organisation, qui propose
        # « verrouiller » — et un verrouillage n'archive pas la fiche.
        ecran.write({"mode": "wipe", "confirmation": "bf-jane"})
        ecran.action_confirm()
        self.machine.invalidate_recordset()
        self.assertEqual(self.machine.wipe_state, "ordered")
        self.assertEqual(self.machine.wipe_mode, "wipe")
        self.assertEqual(self.machine.wipe_ordered_by, self.richard)
        # Le chemin du poste : `_close_order` ecrit, et doit continuer.
        ok, raison = self.machine._close_order(
            self.machine.wipe_order_id, "done", "1 volume")
        self.assertTrue(ok, raison)
        self.assertEqual(self.machine.wipe_state, "done")
        self.assertFalse(self.machine.active)

    def test_la_remise_de_l_ordre_passe_aussi(self):
        self._poser()
        self.machine._mark_order_delivered()
        self.machine.invalidate_recordset()
        self.assertEqual(self.machine.wipe_state, "delivered")

    def test_create_uid_reste_l_usager_reel_sous_sudo(self):
        """`action_order_departure` cree l'ecran en `sudo()`.

        Si `create_uid` devenait OdooBot, la regle « ecrans ouverts par soi »
        ne separerait plus personne : tous les ecrans appartiendraient au meme
        auteur.
        """
        action = self.machine.with_user(self.richard).action_order_departure()
        ecran = self.env["bf.policy.machine.departure"].browse(action["res_id"])
        self.assertEqual(ecran.create_uid, self.richard)

    def test_l_ecran_d_un_collegue_ne_se_lit_pas(self):
        action = self.machine.with_user(self.richard).action_order_departure()
        ecran = self.env["bf.policy.machine.departure"].with_user(
            self.sylvie).browse(action["res_id"])
        with self.assertRaises(AccessError):
            ecran.read(["confirmation"])

    def test_l_ecran_d_un_collegue_ne_se_confirme_pas(self):
        """⚠️ Garde la FORME de `action_confirm` autant que la regle.

        Le cache de l'ORM est partage entre `self` et `self.sudo()` pour un
        champ ordinaire : lire `self.sudo().machine_id` AVANT
        `self.confirmation` prechargeait l'ecran et la lecture suivante rendait
        la valeur sans redeclencher le controle de la regle. L'ordre partait
        alors sous le nom de qui confirme, depuis l'ecran d'un collegue.
        """
        action = self.machine.with_user(self.richard).action_order_departure()
        self.env["bf.policy.machine.departure"].sudo().browse(
            action["res_id"]).write({"confirmation": "bf-jane"})
        self.env.invalidate_all()
        ecran = self.env["bf.policy.machine.departure"].with_user(
            self.sylvie).browse(action["res_id"])
        with self.assertRaises(AccessError):
            ecran.action_confirm()
        self.machine.invalidate_recordset()
        self.assertEqual(self.machine.wipe_state, "none")

    def test_supprimer_une_fiche_qui_porte_un_ordre_est_refuse(self):
        """Pire qu'« Archiver » : la suppression efface l'ordre ET sa trace.

        Qui l'a pose, quand, pourquoi, ce que le poste a repondu — tout part
        d'un seul geste, et il ne resterait que les lignes de journal du
        serveur, qui tournent.
        """
        self._poser()
        for usager in (self.jane, self.richard):
            with self.assertRaises(UserError, msg=usager.login) as capture:
                self.machine.with_user(usager).unlink()
            self.assertIn("Annulez l'ordre d'abord", str(capture.exception))

    def test_supprimer_l_USAGER_emporte_la_fiche_ET_SON_ORDRE(self):
        """🔴 CE QUI SE PASSE VRAIMENT, et ce n'est pas ce que le refus
        d'`unlink` laisse croire.

        `user_id` et `org_id` portent `ondelete="cascade"` : PostgreSQL
        supprime la ligne de la fiche avant que Python ne voie quoi que ce
        soit. Supprimer un `res.users` efface donc la fiche, l'ordre qu'elle
        portait, son auteur, son motif et son fil — SANS passer par le refus
        d'`unlink`, qui ne vaut que pour la suppression directe de la fiche.

        Assume et non repare : surcharger `res.users.unlink()` pour aller
        chercher les postes de chaque usager supprime coute plus que ça ne
        protege, sur un chemin qu'un administrateur emprunte deliberement. Cet
        essai est la pour que PERSONNE ne lise le contraire — ni dans le
        manifeste, ni dans la docstring d'`unlink`. Le geste sur est
        d'ARCHIVER un usager qui part.
        """
        (partant,) = _users(self.env, self.company,
                            ("Partant Doe", "partant@example.test",
                             "base.group_user"))
        fiche, _token = self.env["bf.policy.machine"]._enrol(
            self.org, partant, "uuid-cascade-0001", "bf-partant")
        fiche._touch("203.0.113.1", [CAPACITE_DEPART])
        fiche.with_user(self.richard).with_context(
            **{_WIPE_CTX: True})._order_departure("wipe", "depart")
        fiche_id = fiche.id
        self.assertTrue(fiche.sudo().wipe_order_id)
        self.env.flush_all()

        # La suppression de l'USAGER n'est PAS refusee, et la fiche part avec.
        partant.sudo().unlink()
        self.env.flush_all()
        self.env.invalidate_all()
        self.assertFalse(
            self.env["bf.policy.machine"].with_context(
                active_test=False).browse(fiche_id).exists(),
            "la cascade PostgreSQL ne s'est pas produite : le manifeste et la "
            "docstring d'unlink decrivent desormais autre chose que la "
            "realite, il faut les reprendre")
        # Et la cascade porte bien sur la LIGNE, pas sur un champ : rien ne
        # reste de l'ordre.
        self.env.cr.execute(
            "SELECT count(*) FROM bf_policy_machine WHERE id = %s", (fiche_id,))
        self.assertEqual(self.env.cr.fetchone()[0], 0)

    def test_supprimer_reste_possible_sans_ordre(self):
        """Le refus est etroit : il ne ferme pas le menage ordinaire."""
        jetable, _token = self.env["bf.policy.machine"]._enrol(
            self.org, self.jane, "uuid-droits-jetable", "bf-jetable")
        jetable.with_user(self.richard).unlink()
        self.assertFalse(jetable.exists())

    def test_sans_le_droit_l_ecran_n_existe_pas(self):
        action = self.machine.with_user(self.richard).action_order_departure()
        ecran = self.env["bf.policy.machine.departure"].with_user(
            self.jane).browse(action["res_id"])
        with self.assertRaises(AccessError):
            ecran.read(["hostname"])


@tagged("post_install", "-at_install")
class TestSequestreSurParoleDuPoste(_Base):
    """Le sequestre ne se detruit JAMAIS sur la parole du poste.

    Qui garde le portable, connait sa phrase LUKS et lit son `order_id` dans
    policy-public.json (0644) pouvait POSTer `{"result": "done"}` : Odoo
    affichait « Efface », archivait la fiche, et l'organisation avait perdu la cle de
    recuperation d'un disque parfaitement lisible. L'effacement qui n'a pas
    lieu est une limite assumee ; la perte de la cle, non.
    """

    def setUp(self):
        super().setUp()
        self.cle = patch.dict("os.environ", {escrow.ENV_VAR: _une_cle()})
        self.cle.start()
        self.addCleanup(self.cle.stop)
        ok, raison = self.machine._escrow_disk_passphrase(_PHRASE)
        self.assertTrue(ok, raison)

    def test_un_done_ne_touche_plus_a_la_cle(self):
        self._poser(mode="wipe")
        self.machine._close_order(self.machine.wipe_order_id, "done", "2/2")
        self.assertTrue(self.machine.disk_escrowed)
        self.assertEqual(self.machine._read_disk_passphrase(), _PHRASE)
        # Mais la fiche dit qu'il y a un geste a faire.
        self.assertTrue(self.machine.disk_escrow_to_drop)

    def test_le_bouton_retire_le_sequestre(self):
        self._poser(mode="wipe")
        self.machine._close_order(self.machine.wipe_order_id, "done")
        self.machine.action_drop_escrow()
        self.assertFalse(self.machine.disk_escrowed)
        self.assertFalse(self.machine.sudo().disk_passphrase_enc)
        self.assertFalse(self.machine.disk_escrow_to_drop)

    def test_sans_le_droit_de_gardien_le_bouton_refuse(self):
        self._poser(mode="wipe")
        self.machine._close_order(self.machine.wipe_order_id, "done")
        self.env.user.sudo().write({"groups_id": [(3, self.env.ref(_GROUPE).id)]})
        with self.assertRaises(AccessError) as capture:
            self.machine.action_drop_escrow()
        self.assertIn("ordonner le depart", str(capture.exception))

    def test_le_bouton_controle_LE_MARQUEUR_cote_serveur(self):
        """Il ne regardait que le depot, et seule la VUE cachait le bouton :
        un appel direct faisait donc disparaitre le marqueur. Or ce marqueur
        est la seule chose qui dit qu'un geste humain attend sur ce disque, et
        depuis cette garde c'est lui qui decide si « deja efface » vaut constate."""
        with self.assertRaises(UserError) as capture:
            self.machine.action_drop_escrow()
        self.assertIn("Rien a constater", str(capture.exception))
        # Et il passe des que le poste a rendu compte d'un effacement.
        self._poser(mode="wipe")
        self.machine._close_order(self.machine.wipe_order_id, "done")
        self.machine.action_drop_escrow()
        self.assertFalse(self.machine.disk_escrow_to_drop)

    def test_le_bouton_baisse_le_marqueur_meme_sans_depot(self):
        """Un poste SANS phrase sequestree porte quand meme le marqueur apres
        un « done » : sans ce chemin, son marqueur restait leve pour toujours
        et il restait reordonnable indefiniment — ce que la garde veut pour un faux
        compte rendu, pas pour un vrai."""
        nue, _token = self.Machine._enrol(
            self.org, self.jane, "uuid-sans-depot-1", "bf-nue")
        self._annoncer([CAPACITE_DEPART], machine=nue)
        self._poser(mode="wipe", machine=nue)
        nue._close_order(nue.wipe_order_id, "done")
        self.assertFalse(nue.disk_escrowed)
        self.assertTrue(nue.disk_escrow_to_drop)
        nue.action_drop_escrow()
        self.assertFalse(nue.disk_escrow_to_drop)

    def test_le_retrait_est_journalise(self):
        self._poser(mode="wipe")
        self.machine._close_order(self.machine.wipe_order_id, "done")
        with self.assertLogs("odoo.addons.bf_policy.models.bf_policy",
                             "WARNING") as logs:
            self.machine.action_drop_escrow()
        self.assertTrue(any("sequestre retire" in m for m in logs.output))


@tagged("post_install", "-at_install")
class TestVerrouillageNArchivePas(_Base):
    """Seul un EFFACEMENT confirme archive la fiche.

    Un verrouillage l'archivait aussi : le poste tombait en 401, `_enrol`
    refusait son UUID, et apres reactivation la garde « deja efface » refusait
    tout nouvel ordre. Cul-de-sac dont seul un `write` direct sortait — or le
    poste verrouille a un disque intact et doit continuer a recevoir sa
    politique.
    """

    def test_apres_un_verrouillage_la_fiche_reste_active(self):
        self._poser(mode="lock")
        self.machine._close_order(self.machine.wipe_order_id, "done", "cache purge")
        self.assertEqual(self.machine.wipe_state, "done")
        self.assertTrue(self.machine.active)

    def test_apres_un_verrouillage_un_nouvel_ordre_est_possible(self):
        self._poser(mode="lock")
        self.machine._close_order(self.machine.wipe_order_id, "done")
        self._poser(mode="wipe")
        self.assertEqual(self.machine.wipe_state, "ordered")
        self.assertEqual(self.machine.wipe_mode, "wipe")

    def test_apres_un_verrouillage_le_poste_recoit_encore_sa_politique(self):
        self._poser(mode="lock")
        self.machine._close_order(self.machine.wipe_order_id, "done")
        # La fiche est active, donc `_authenticate` la retrouve : c'est tout ce
        # qui separe un poste servi d'un poste en 401.
        self.assertTrue(self.Machine.search(
            [("id", "=", self.machine.id), ("active", "=", True)]))

    def test_apres_un_effacement_la_fiche_est_archivee(self):
        self._poser(mode="wipe")
        self.machine._close_order(self.machine.wipe_order_id, "done")
        self.assertFalse(self.machine.active)

    def test_apres_un_effacement_CONSTATE_un_nouvel_ordre_est_refuse(self):
        self._poser(mode="wipe")
        self.machine._close_order(self.machine.wipe_order_id, "done")
        self._forcer_actif()
        self._constater()
        with self.assertRaises(UserError) as capture:
            self._poser(mode="wipe")
        self.assertIn("emplacements de cles", str(capture.exception))
        self.assertIn("CONSTATE", str(capture.exception))

    def test_un_done_NON_CONSTATE_n_immunise_pas_le_poste(self):
        """🔴 Qui peut POSTer un faux « done » rendait son poste
        DEFINITIVEMENT inatteignable.

        Un `done` arrive sur la seule parole du poste. Qui garde le portable
        peut l'envoyer sans rien avoir efface : la fiche s'archivait, et la
        garde « deja efface » refusait ensuite tout nouvel ordre — plus aucun
        moyen de lui poser le VRAI. La garde est donc conditionnee au CONSTAT
        humain : tant que le marqueur « sequestre a retirer » est leve,
        personne n'a regarde le disque, et un nouvel ordre reste possible.
        """
        self._poser(mode="wipe")
        self.machine._close_order(self.machine.wipe_order_id, "done")
        self._forcer_actif()
        self.assertTrue(self.machine.disk_escrow_to_drop)
        # Le vrai ordre passe.
        self._poser(mode="wipe", reason="le premier compte rendu etait faux")
        self.assertEqual(self.machine.wipe_state, "ordered")
        self.assertEqual(self.machine.wipe_mode, "wipe")

    def _forcer_actif(self):
        """Reactive la fiche : sans ça, le refus teste serait celui du poste
        revoque et non celui de l'effacement deja fait."""
        self.machine.sudo().write({"active": True})
        self.machine.invalidate_recordset()


@tagged("post_install", "-at_install")
class TestTraceDuComptRenduHorsOrdre(_Base):
    """Un compte rendu tardif ou hors ordre laisse une TRACE.

    Le cas qui compte : l'operateur annule pendant que le poste efface. Le
    disque est detruit, le serveur repond 409 — et il ne restait AUCUNE trace
    cote Odoo. La fiche disait « annule », le sequestre etait conserve pour un
    volume qui ne s'ouvrirait plus, et personne ne pouvait savoir pourquoi.
    """

    def _notes(self):
        self.machine.invalidate_recordset()
        return self.machine.message_ids.filtered(
            lambda m: "HORS ORDRE" in (m.body or ""))

    def test_un_compte_rendu_apres_annulation_laisse_une_trace(self):
        self._poser(mode="wipe")
        identifiant = self.machine.wipe_order_id
        self.machine.action_cancel_departure()
        with self.assertLogs("odoo.addons.bf_policy.models.bf_policy",
                             "WARNING") as logs:
            ok, raison = self.machine._close_order(
                identifiant, "done", "2 volumes, 3 keyslots")
        # Le 409 ne change pas : le poste doit distinguer « on ne me reconnait
        # pas » de « cet ordre n'est plus d'actualite ».
        self.assertFalse(ok)
        self.assertEqual(raison, "aucun ordre en cours")
        # La fiche garde ce que le poste a dit.
        self.assertIn("2 volumes, 3 keyslots", self.machine.wipe_detail)
        self.assertIn("HORS ORDRE", self.machine.wipe_detail)
        # Le fil aussi, en note INTERNE (sous-type 2, `mail.mt_note` : le
        # sous-type 1 est public et notifierait les abonnes).
        note = self._notes()
        self.assertEqual(len(note), 1)
        self.assertIn("2 volumes, 3 keyslots", note.body)
        self.assertEqual(note.subtype_id, self.env.ref("mail.mt_note"))
        self.assertTrue(any("HORS ORDRE" in m for m in logs.output))

    def test_un_identifiant_inconnu_laisse_aussi_une_trace(self):
        self._poser(mode="wipe")
        ok, raison = self.machine._close_order(
            "pas-le-bon", "done", "efface quand meme")
        self.assertFalse(ok)
        self.assertEqual(raison, "identifiant d'ordre inconnu")
        self.assertIn("efface quand meme", self.machine.wipe_detail)
        self.assertEqual(len(self._notes()), 1)
        # ⚠️ L'ordre en cours n'est PAS ferme pour autant.
        self.assertEqual(self.machine.wipe_state, "ordered")
        self.assertTrue(self.machine.active)

    def test_une_trace_ne_transforme_pas_un_refus_en_500(self):
        """`_close_order` ne leve jamais, trace comprise."""
        self._poser(mode="wipe")
        self.machine.action_cancel_departure()
        with patch.object(type(self.machine), "message_post",
                          side_effect=RuntimeError("fil casse")):
            ok, raison = self.machine._close_order("x", "done", "detail")
        self.assertFalse(ok)
        self.assertEqual(raison, "aucun ordre en cours")


@tagged("post_install", "-at_install")
class TestCibleDeLOrdre(_Base):
    """L'ORDRE porte sa cible ; la politique ne la porte plus.

    Le poste deduisait la personne a purger de `policy["user"]["login"]`. Sur
    un poste PARTAGE cette cle vaut "", et un login vide faisait purger le
    cache de TOUS les emprunteurs : avec un annuaire injoignable, plus aucun
    compte d'annuaire n'ouvrait de session. L'inverse exact de ce qui etait
    annonce.
    """

    def test_le_bloc_porte_les_deux_cles(self):
        self._poser(mode="lock")
        bloc = self.machine._order_block()
        self.assertIn("seat_only", bloc)
        self.assertIn("target_login", bloc)
        self.assertIs(bloc["seat_only"], False)
        self.assertEqual(bloc["target_login"], "jane.doe@example.test")

    def test_le_defaut_est_la_purge_qui_FERME_la_fenetre(self):
        """⚠️ `seat_only` par defaut a FAUX, et ce n'est pas cosmetique.

        Coche, le poste s'en tient a `sss_cache -u <cible>` : ça invalide le
        cache, ça ne retire PAS le mot de passe hache, donc une session hors
        ligne reste ouvrable. Seul le chemin complet (invalidation, arret de
        sssd, retrait des bases) ferme la fenetre. Le poste PERSONNEL est le
        cas courant et la raison d'etre du mode « verrouiller » : avec un
        defaut a vrai, la personne qui part gardait une session ouvrable
        pendant tout `offline_max_days` — sept jours — et la fiche affichait
        « Execute et confirme par le poste ».
        """
        self.assertIs(self.machine._fields["wipe_seat_only"].default(
            self.machine), False)
        self._poser(mode="lock")
        self.assertIs(self.machine.wipe_seat_only, False)
        self.assertIs(self.machine._order_block()["seat_only"], False)

    def test_le_defaut_vient_de_l_usager_de_la_fiche(self):
        self._poser(mode="lock", target_login="")
        self.assertEqual(self.machine.wipe_target_login,
                         "jane.doe@example.test")

    def test_l_ecran_permet_de_viser_quelqu_un_d_autre(self):
        action = self.machine.action_order_departure()
        ecran = self.env["bf.policy.machine.departure"].browse(action["res_id"])
        # L'ecran PROPOSE l'usager d'enrolement…
        self.assertEqual(ecran.target_login, "jane.doe@example.test")
        # …et laisse viser l'emprunteur qui part, sur un poste partage.
        ecran.sudo().write({"mode": "lock", "seat_only": True,
                            "target_login": "emprunteur@example.test",
                            "confirmation": "bf-jane"})
        ecran.action_confirm()
        bloc = self.machine._order_block()
        self.assertEqual(bloc["target_login"], "emprunteur@example.test")
        self.assertIs(bloc["seat_only"], True)

    def test_l_ecran_propose_le_poste_personnel(self):
        """Le cas courant doit etre le defaut de l'ecran, pas une case a
        decocher : c'est la purge complete qui ferme la fenetre."""
        action = self.machine.action_order_departure()
        ecran = self.env["bf.policy.machine.departure"].browse(action["res_id"])
        self.assertIs(ecran.seat_only, False)

    def test_viser_une_seule_personne_se_dit_explicitement(self):
        self._poser(mode="lock", seat_only=True)
        self.assertIs(self.machine._order_block()["seat_only"], True)

    def test_la_cible_est_aplatie_puis_VALIDEE(self):
        """🔴 Le champ etait du texte libre, et une cible qui ne designe
        personne ne se voit nulle part.

        Cote poste, `sss_cache -u <cible>` rend 0 meme quand la cible ne
        correspond a aucun compte : l'ordre se serait dit « execute et
        confirme par le poste » sans avoir purge quoi que ce soit.
        """
        # Aplatie : un saut de ligne n'arrive pas jusqu'au journal.
        self._poser(mode="lock", target_login=" jane.doe@example.test\n")
        self.assertEqual(self.machine.wipe_target_login,
                         "jane.doe@example.test")
        self.machine.action_cancel_departure()
        # Validee : ce qui n'a pas la forme d'un identifiant est REFUSE.
        for faux in ("qui part", "a b@c.d", "jane doe", "-jane", "jane-",
                     "x" * 129, "jane;rm -rf /", "jane\tdoe"):
            with self.assertRaises(UserError, msg=repr(faux)) as capture:
                self._poser(mode="lock", target_login=faux)
            self.assertIn("forme d'un identifiant", str(capture.exception))

    def test_l_aide_dit_quel_identifiant_et_la_coupure_a_l_arobase(self):
        """Le refus ne suffit pas : il faut dire ce qu'on attend, ou on le
        retape au hasard. Et la coupure a l'arobase est une surprise si elle
        n'est pas ecrite : c'est le poste qui la fait, parce que sssd nomme en
        forme courte."""
        aide = self.machine._fields["wipe_target_login"].help
        self.assertIn("courriel", aide)
        self.assertIn("arobase", aide)
        self.assertIn("128", aide)
        ecran = self.env["bf.policy.machine.departure"]._fields["target_login"]
        self.assertIn("arobase", ecran.help)

    def test_un_ordre_cible_SANS_cible_est_refuse(self):
        """🔴 Un ordre `seat_only` sans cible boucle en
        echec toutes les heures, et rien n'empechait de le poser.

        Le poste n'a alors rien a purger : l'ordre echoue, il le retente a la
        synchronisation suivante, le compteur grimpe, et personne n'a mis cet
        ordre-la en etat de reussir un jour. On refuse donc avant de le poser.
        """
        # Un `res.users` porte toujours un login, donc le defaut de l'ecran
        # n'est jamais vide en pratique : on eprouve la garde la ou elle vit,
        # avec une fiche vide dont `user_id.login` est faux — l'etat qu'un
        # appelant interne ou une reprise de donnees peut produire.
        vide = self.Machine.browse()
        with self.assertRaises(UserError) as capture:
            self.machine._valider_cible("", True, vide)
        self.assertIn("ne nomme personne", str(capture.exception))
        self.assertIn("toutes les heures", str(capture.exception))
        # La purge COMPLETE, elle, n'a pas besoin d'un nom : le poste purge
        # tout son cache.
        self.assertEqual(self.machine._valider_cible("", False, vide), "")
        # Et un ordre cible avec une vraie cible passe.
        self._poser(mode="lock", seat_only=True,
                    target_login="emprunteur@example.test")
        self.assertIs(self.machine._order_block()["seat_only"], True)
        self.assertEqual(self.machine._order_block()["target_login"],
                         "emprunteur@example.test")


@tagged("post_install", "-at_install")
class TestLibellesParMode(_Base):
    """Rien ne dit « efface » d'un poste simplement VERROUILLE.

    Ruban, filtre et message de refus s'appliquaient a un poste dont le disque
    est intact : l'exploitation lisait « efface » sur un portable qu'elle
    aurait pu rendre a quelqu'un.
    """

    def _arche(self, xmlid):
        from lxml import etree
        return etree.fromstring(self.env.ref(xmlid).arch)

    def test_les_rubans_distinguent_le_disque_condamne_du_verrouillage(self):
        arche = self._arche("bf_policy.view_bf_policy_machine_form")
        conditions = [n.get("invisible") or ""
                      for n in arche.xpath("//widget[@name='web_ribbon']")]
        self.assertTrue(any("wipe_mode != 'wipe'" in c for c in conditions),
                        conditions)
        self.assertTrue(any("wipe_mode != 'lock'" in c for c in conditions),
                        conditions)
        # Aucun ruban ne se contente de l'etat : « done » seul ne dit pas si le
        # disque est condamne ou si le compte est verrouille.
        for condition in conditions:
            if "wipe_state" in condition:
                self.assertIn("wipe_mode", condition, condition)
        # Et « Disque condamne » ne s'affiche PAS sur un effacement incomplet,
        # qui a son propre ruban : jamais deux rubans de mode a la fois.
        from odoo.tools.safe_eval import safe_eval
        for mode in ("lock", "wipe"):
            for partiel in (False, True):
                valeurs = {"active": True, "wipe_state": "done",
                           "wipe_mode": mode, "wipe_incomplete": partiel}
                visibles = [c for c in conditions
                            if c and not safe_eval(c, dict(valeurs))]
                self.assertEqual(
                    len(visibles), 1, f"mode={mode} partiel={partiel}")

    def test_le_filtre_des_disques_condamnes_ecarte_un_poste_verrouille(self):
        from odoo.tools.safe_eval import safe_eval
        self._poser(mode="lock")
        self.machine._close_order(self.machine.wipe_order_id, "done")
        arche = self._arche("bf_policy.view_bf_policy_machine_search")
        (condamnes,) = arche.xpath("//filter[@name='filter_wiped']")
        self.assertIn("wipe_mode", condamnes.get("domain"))
        trouves = self.Machine.search(safe_eval(condamnes.get("domain")))
        self.assertNotIn(self.machine.id, trouves.ids)
        # Et il existe un filtre pour les comptes verrouilles, qui le trouve.
        (verrouilles,) = arche.xpath("//filter[@name='filter_locked']")
        self.assertIn(self.machine.id,
                      self.Machine.search(
                          safe_eval(verrouilles.get("domain"))).ids)

    def test_le_libelle_du_mode_ne_parle_d_effacement_que_pour_un_effacement(self):
        libelles = dict(self.machine._fields["wipe_mode"].selection)
        self.assertNotIn("ffac", libelles["lock"])
        self.assertIn("ffacer", libelles["wipe"])

    def test_le_filtre_des_disques_condamnes_RAMENE_LA_FICHE(self):
        """🔴 La regle etait implementee et INOPERABLE.

        Le domaine n'avait aucune feuille `active`, donc `active_test` lui
        ajoutait `active = True` — et un effacement confirme vient precisement
        d'ARCHIVER la fiche. Le filtre ne pouvait JAMAIS ramener une ligne.
        L'essai d'avant ne le voyait pas : il cherchait avec `self.Machine`,
        qui porte deja `active_test=False`. Il mesurait donc le domaine, pas ce
        que l'operateur voit. Celui-ci cherche SANS `active_test`.
        """
        from odoo.tools.safe_eval import safe_eval
        self._poser(mode="wipe")
        self.machine._close_order(self.machine.wipe_order_id, "done")
        self.assertFalse(self.machine.active, "la fiche devrait etre archivee")
        arche = self._arche("bf_policy.view_bf_policy_machine_search")
        (condamnes,) = arche.xpath("//filter[@name='filter_wiped']")
        domaine = safe_eval(condamnes.get("domain"))
        self.assertTrue(
            any(isinstance(f, (list, tuple)) and f[0] == "active"
                for f in domaine),
            "sans feuille `active` explicite, `active_test` rend ce filtre "
            "incapable de ramener une seule ligne")
        # LE contrôle : la recherche de l'operateur, sans active_test.
        vus = self.env["bf.policy.machine"].search(domaine)
        self.assertIn(self.machine.id, vus.ids)

    def test_un_filtre_dit_qu_un_sequestre_attend_un_geste(self):
        """🔴 L'autre moitie : `disk_escrow_to_drop` n'avait ni filtre, ni
        colonne, ni rien. La cle restait en depot indefiniment et personne ne
        savait qu'un geste attendait — sur une fiche archivee, donc invisible
        de la liste par defaut."""
        from odoo.tools.safe_eval import safe_eval
        self._poser(mode="wipe")
        self.machine._close_order(self.machine.wipe_order_id, "done")
        arche = self._arche("bf_policy.view_bf_policy_machine_search")
        (attente,) = arche.xpath("//filter[@name='filter_escrow_to_drop']")
        vus = self.env["bf.policy.machine"].search(
            safe_eval(attente.get("domain")))
        self.assertIn(self.machine.id, vus.ids)
        # Et la liste en porte une colonne, sinon il faut savoir que le filtre
        # existe pour voir qu'il y a quelque chose a voir.
        liste = self._arche("bf_policy.view_bf_policy_machine_list")
        self.assertTrue(
            liste.xpath("//field[@name='disk_escrow_to_drop']"),
            "aucune colonne ne dit qu'un geste attend")

    def test_le_bouton_de_depart_reste_la_apres_un_VERROUILLAGE_confirme(self):
        """🔴 Le nouvel ordre permis apres un verrouillage etait defait par la VUE.

        `invisible="... or wipe_state == 'done' or ..."` masquait « Depart de
        la personne » apres un `lock` confirme, alors que le Python autorise
        explicitement un nouvel ordre. Et depuis que `write` refuse tout
        `wipe_*` de passage, l'echappatoire par un `write` direct n'existe
        plus : le cul-de-sac avait simplement change de place.
        """
        arche = self._arche("bf_policy.view_bf_policy_machine_form")
        (bouton,) = arche.xpath("//button[@name='action_order_departure']")
        condition = bouton.get("invisible") or ""
        self.assertIn("wipe_mode", condition)
        # Evalue la condition de l'arche pour les deux etats qui comptent.
        from odoo.tools.safe_eval import safe_eval
        for etat, mode, attendu in (
                ("done", "lock", False),   # verrouille : le bouton RESTE
                ("done", "wipe", True),    # efface : plus rien a atteindre
                ("none", False, False),
                ("delivered", "wipe", True)):
            valeurs = {"active": True, "wipe_state": etat, "wipe_mode": mode,
                       "wipe_pending": etat in _WIPE_EN_COURS}
            self.assertIs(
                bool(safe_eval(condition, dict(valeurs))), attendu,
                f"etat={etat} mode={mode}")

    def test_jamais_deux_bandeaux_visibles_a_la_fois(self):
        """Deux alertes s'affichaient EN MEME TEMPS en se contredisant :
        « aucune confirmation n'est revenue » pendant que « LE POSTE REFUSE »
        citait ce qu'il venait de repondre."""
        from odoo.tools.safe_eval import safe_eval
        arche = self._arche("bf_policy.view_bf_policy_machine_form")
        alertes = [n.get("invisible") or ""
                   for n in arche.xpath("//div[contains(@class, 'alert')]")]
        self.assertGreaterEqual(len(alertes), 4, alertes)
        for etat in ("none", "ordered", "delivered", "failed", "refused",
                     "done"):
            for mode in ("lock", "wipe"):
                for partiel in (False, True):
                    valeurs = {"active": True, "wipe_state": etat,
                               "wipe_mode": mode,
                               "wipe_pending": etat in _WIPE_EN_COURS,
                               "wipe_delivered_on": etat != "ordered",
                               "wipe_detail": "x", "wipe_failures": 0,
                               "wipe_incomplete": partiel,
                               "disk_escrow_to_drop": False,
                               "disk_escrowed": False}
                    visibles = [c for c in alertes
                                if not safe_eval(c, dict(valeurs))]
                    self.assertLessEqual(
                        len(visibles), 1,
                        f"etat={etat} mode={mode} partiel={partiel} : "
                        f"{visibles}")


@tagged("post_install", "-at_install")
class TestEcranDeConfirmation(_Base):
    """Le nom d'hote retape ne discrimine pas tout seul.

    `_sql_constraints` ne porte que sur `machine_uuid`, et `_enrol` nomme
    « blue-fox-os » tout poste installe sans nom : dans un parc a homonymes, la
    retape etait satisfaisable sur la mauvaise fiche. L'ecran affiche donc
    l'UUID et l'organisation a cote du nom.
    """

    def test_le_nom_d_hote_n_est_pas_unique(self):
        contraintes = [contrainte[0]
                       for contrainte in self.Machine._sql_constraints]
        self.assertIn("machine_uuid_uniq", contraintes)
        self.assertEqual([c for c in contraintes if "hostname" in c], [])
        jumeau, _token = self.Machine._enrol(
            self.org, self.jane, "jane-uuid-depart-2", "bf-jane")
        self.assertEqual(jumeau.hostname, self.machine.hostname)

    def test_l_ecran_affiche_l_uuid_et_l_organisation(self):
        action = self.machine.action_order_departure()
        ecran = self.env["bf.policy.machine.departure"].browse(action["res_id"])
        self.assertEqual(ecran.machine_uuid, "jane-uuid-depart-1")
        self.assertEqual(ecran.org_id, self.org)
        from lxml import etree
        arche = etree.fromstring(self.env.ref(
            "bf_policy.view_bf_policy_machine_departure_form").arch)
        for champ in ("machine_uuid", "org_id"):
            noeuds = arche.xpath(f"//field[@name='{champ}']")
            self.assertTrue(noeuds, champ)
            self.assertNotEqual(noeuds[0].get("invisible"), "1", champ)

    def test_deux_homonymes_se_distinguent_sur_l_ecran(self):
        jumeau, _token = self.Machine._enrol(
            self.org, self.jane, "jane-uuid-depart-2", "bf-jane")
        Ecran = self.env["bf.policy.machine.departure"]
        premier = Ecran.browse(
            self.machine.action_order_departure()["res_id"])
        second = Ecran.browse(jumeau.action_order_departure()["res_id"])
        self.assertEqual(premier.hostname, second.hostname)
        self.assertNotEqual(premier.machine_uuid, second.machine_uuid)


@tagged("post_install", "-at_install")
class TestFormeDuChemin(_Base):
    """Les gardes de forme, chacune avec son essai."""

    def test_la_route_du_compte_rendu_ne_tient_pas_de_session(self):
        from odoo.addons.bf_policy.controllers.main import BfPolicyController
        routage = BfPolicyController.departure_done.original_routing
        self.assertIs(routage.get("save_session"), False)

    def test_un_detail_a_sauts_de_ligne_ne_forge_pas_de_ligne_de_journal(self):
        self._poser(mode="wipe")
        forgerie = ("bute\n2026-11-08 00:00:00,000 1 ERROR rep faux: "
                    "tout va bien\r\nsuite")
        with self.assertLogs("odoo.addons.bf_policy.models.bf_policy",
                             "WARNING") as logs:
            self.machine._close_order(
                self.machine.wipe_order_id, "failed", forgerie)
        self.assertNotIn("\n", self.machine.wipe_detail)
        self.assertNotIn("\r", self.machine.wipe_detail)
        self.assertIn("tout va bien", self.machine.wipe_detail)
        for ligne in logs.output:
            self.assertNotIn("\n", ligne)

    def test_un_motif_a_sauts_de_ligne_est_aplati_lui_aussi(self):
        self._poser(mode="wipe", reason="motif\nERROR rep faux: rien")
        self.assertNotIn("\n", self.machine.wipe_reason)


@tagged("post_install", "-at_install")
class TestRefusDuPoste(_Base):
    """Un REFUS n'est pas un ECHEC (cote serveur).

    Un echec se retente a la synchronisation suivante. Un refus de la garde du
    poste — l'ordre ne nomme pas SA machine, le cas courant etant une fiche
    restee sur l'ancien UUID d'un poste reinstalle — ne peut pas aboutir tant
    que sa cause n'est pas levee. Les confondre ferait lire « 4 echecs » la ou
    il faut lire « il y a quelque chose a corriger », et un refus muet se
    confondrait avec un poste simplement hors ligne.
    """

    def test_un_refus_ne_compte_pas_comme_un_echec(self):
        self._poser(mode="wipe")
        for attendu in (1, 2, 3):
            ok, raison = self.machine._close_order(
                self.machine.wipe_order_id, "refused", "uuid perime")
            self.assertTrue(ok, raison)
            self.assertEqual(raison, "refus enregistre")
            self.assertEqual(self.machine.wipe_refusals, attendu)
            # ⚠️ Le compteur d'echecs ne bouge PAS.
            self.assertEqual(self.machine.wipe_failures, 0)
            self.assertEqual(self.machine.wipe_state, "refused")

    def test_un_refus_ne_se_lit_pas_comme_un_echec_sur_la_fiche(self):
        self._poser(mode="wipe")
        self.machine._close_order(self.machine.wipe_order_id, "failed", "bute")
        self.assertEqual(self.machine.wipe_state, "failed")
        self.machine._close_order(
            self.machine.wipe_order_id, "refused", "uuid perime")
        self.assertEqual(self.machine.wipe_state, "refused")
        self.assertNotEqual(self.machine.wipe_state, "failed")
        libelles = dict(self.machine._fields["wipe_state"].selection)
        self.assertIn("refused", libelles)
        self.assertNotEqual(libelles["refused"], libelles["failed"])
        self.assertIn("uuid perime", self.machine.wipe_detail)
        # Les deux compteurs se lisent separement.
        self.assertEqual(self.machine.wipe_failures, 1)
        self.assertEqual(self.machine.wipe_refusals, 1)

    def test_un_refus_n_archive_rien_et_ne_touche_pas_au_sequestre(self):
        with patch.dict("os.environ", {escrow.ENV_VAR: _une_cle()}):
            self.machine._escrow_disk_passphrase(_PHRASE)
            self._poser(mode="wipe")
            self.machine._close_order(
                self.machine.wipe_order_id, "refused", "uuid perime")
        self.assertTrue(self.machine.active)
        self.assertTrue(self.machine.disk_escrowed)
        self.assertFalse(self.machine.disk_escrow_to_drop)

    def test_un_ordre_refuse_reste_en_vol_pour_tout_le_reste(self):
        """Il est « en cours » : donc pas de revocation, pas d'archivage, pas
        de second ordre par-dessus, et l'ordre continue d'etre servi."""
        self._poser(mode="wipe")
        self.machine._close_order(self.machine.wipe_order_id, "refused", "non")
        self.assertIn(self.machine.wipe_state, _WIPE_EN_COURS)
        self.assertTrue(self.machine.wipe_pending)
        self.assertTrue(self.machine._order_block())
        with self.assertRaises(UserError):
            self.machine.action_revoke()
        with self.assertRaises(UserError):
            self.machine.sudo().write({"active": False})
        with self.assertRaises(UserError):
            self._poser(mode="lock")
        # Et il s'annule, comme tout ordre pose.
        self.machine.action_cancel_departure()
        self.assertEqual(self.machine.wipe_state, "none")

    def test_un_refus_est_journalise_comme_un_refus(self):
        self._poser(mode="wipe")
        with self.assertLogs("odoo.addons.bf_policy.models.bf_policy",
                             "WARNING") as logs:
            self.machine._close_order(
                self.machine.wipe_order_id, "refused", "uuid perime")
        ligne = next(m for m in logs.output if "REFUSE PAR LE POSTE" in m)
        self.assertIn("jane-uuid-depart-1", ligne)
        self.assertIn("uuid perime", ligne)

    def test_un_refus_sans_motif_le_dit(self):
        self._poser(mode="wipe")
        self.machine._close_order(self.machine.wipe_order_id, "refused", "  ")
        self.assertEqual(self.machine.wipe_detail, "refus sans motif")

    def test_un_ordre_repose_remet_les_deux_compteurs_a_zero(self):
        self._poser(mode="wipe")
        self.machine._close_order(self.machine.wipe_order_id, "failed", "bute")
        self.machine._close_order(self.machine.wipe_order_id, "refused", "non")
        self.machine.action_cancel_departure()
        self._poser(mode="wipe")
        self.assertEqual(self.machine.wipe_failures, 0)
        self.assertEqual(self.machine.wipe_refusals, 0)

    def test_le_vocabulaire_du_compte_rendu_est_ferme(self):
        """Un vocabulaire ouvert ferait entrer des etats que la fiche ne sait
        pas afficher : le controleur compare a CETTE liste."""
        from odoo.addons.bf_policy.models.bf_policy import (
            RESULTATS_DE_COMPTE_RENDU)
        self.assertEqual(RESULTATS_DE_COMPTE_RENDU,
                         ("done", "failed", "refused"))
        etats = dict(self.machine._fields["wipe_state"].selection)
        for mot in RESULTATS_DE_COMPTE_RENDU:
            if mot != "done":
                self.assertIn(mot, etats, mot)


@tagged("post_install", "-at_install")
class TestFilSansAbonne(_Base):
    """`mail.thread` est la pour GARDER une trace, pas pour abonner personne.

    Ces fiches sont creees par une ROUTE PUBLIQUE (/enroll), ou l'usager
    courant est le compte de service. Sans garde, `mail.thread.create`
    l'abonnerait a CHAQUE fiche de poste du parc et lui notifierait ensuite
    tout ce qui s'y inscrit — un effet de bord que personne n'a demande en
    ajoutant un fil pour les comptes rendus hors ordre.
    """

    def test_une_fiche_fraichement_enrolee_n_a_aucun_abonne(self):
        neuve, _token = self.Machine._enrol(
            self.org, self.jane, "uuid-abonne-0001", "bf-neuve")
        self.assertFalse(neuve.message_follower_ids)
        self.assertFalse(neuve.message_partner_ids)
        # Et pas de message de suivi non plus : rien a tracer a l'enrolement.
        self.assertFalse(neuve.message_ids)

    def test_un_reenrolement_n_abonne_personne_non_plus(self):
        rejoue, _token = self.Machine._enrol(
            self.org, self.jane, "jane-uuid-depart-1", "bf-jane")
        self.assertEqual(rejoue, self.machine)
        self.assertFalse(rejoue.message_follower_ids)

    def test_la_trace_s_inscrit_sans_rien_envoyer(self):
        """La note interne ne doit produire AUCUNE notification."""
        self._poser(mode="wipe")
        self.machine.action_cancel_departure()
        self.machine._close_order("peu importe", "done", "2 volumes")
        self.machine.invalidate_recordset()
        note = self.machine.message_ids.filtered(
            lambda m: "HORS ORDRE" in (m.body or ""))
        self.assertEqual(len(note), 1)
        # Sous-type 2 : une note INTERNE, et le sous-type 1 serait public.
        self.assertEqual(note.subtype_id, self.env.ref("mail.mt_note"))
        # Aucun destinataire, aucune notification, aucun abonne fabrique.
        self.assertFalse(note.partner_ids)
        self.assertFalse(note.notification_ids)
        self.assertFalse(self.machine.message_follower_ids)

    def test_le_fil_ne_donne_pas_un_chemin_de_lecture_de_plus(self):
        """`mail.message` suit l'ACL du document, pas l'inverse.

        Un usager interne ordinaire n'a aucun droit sur bf.policy.machine : le
        fil ne doit pas devenir la porte par laquelle il lit ce qui s'ecrit sur
        les postes d'un locataire.
        """
        self._poser(mode="wipe")
        self.machine.action_cancel_departure()
        self.machine._close_order("peu importe", "done", "2 volumes")
        (passant,) = _users(self.env, self.company,
                            ("Passant Doe", "passant@example.test",
                             "base.group_user"))
        self.assertFalse(self.env["mail.message"].with_user(passant).search(
            [("model", "=", "bf.policy.machine")]))
        with self.assertRaises(AccessError):
            self.machine.with_user(passant).read(["hostname"])


@tagged("post_install", "-at_install")
class TestUnSeulCheminDOrdre(_HttpBase):
    """Des qu'un ordre attend, c'est la charge d'ordre qui part.

    Avant, la charge `bf-policy/order-v1` etait reservee au cas « usager plus
    autorise ». Sur un poste dont l'usager etait ENCORE autorise, Odoo servait
    la politique v2 complete avec `departure.order` en cle additive — et deux
    choses s'ensuivaient. L'ordre atterrissait dans `policy-public.json`
    (0644), ou la personne visee lisait qu'un effacement etait en route, et ou
    il etait reecrit a chaque passage tant que l'ordre echouait. Et l'agent du
    parc, qui ne connait pas ce bloc, l'IGNORAIT en sortant 0 avec une unite
    verte : la fiche affichait « Ordre remis au poste » pour toujours.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        (cls.jane,) = _users(cls.env, cls.company,
                             ("Jane Doe", "jane.doe@example.test",
                              "base.group_user"))
        cls.machine, cls.token = cls.env["bf.policy.machine"]._enrol(
            cls.org, cls.jane, "uuid-chemin-unique", "bf-jane")
        cls.env.user.sudo().write({"groups_id": [(4, cls.env.ref(_GROUPE).id)]})
        cls.env.flush_all()

    def _sync(self, capacites=CAPACITE_DEPART):
        entetes = {EN_TETE_CAPACITES: capacites} if capacites else None
        return self._call(_MACHINE, bearer=f"bfos-machine {self.token}",
                          extra_headers=entetes)

    def _poser(self, mode="wipe"):
        self.machine.with_context(**{_WIPE_CTX: True})._order_departure(
            mode, "depart")
        self.env.flush_all()

    def test_un_ordre_en_vol_fait_servir_order_v1_meme_si_l_usager_est_OK(self):
        self.assertTrue(self.org.is_user_authorized(self.jane))
        self._poser()
        charge = self._sync().json()
        self.assertEqual(charge["schema"], ORDER_SCHEMA)
        self.assertTrue(charge["order_only"])
        self.assertNotIn("install", charge)
        self.assertEqual(charge["departure"]["order"]["machine_uuid"],
                         "uuid-chemin-unique")
        self.assertEqual(self.machine.wipe_state, "delivered")

    def test_la_charge_v2_ne_porte_JAMAIS_departure_order(self):
        """Le controle sur le fil, pas seulement sur la methode."""
        charge = self._sync().json()
        self.assertEqual(charge["schema"], "bf-policy/v2")
        self.assertEqual(set(charge["departure"]),
                         {"on_revoke", "offline_max_days"})
        # Et avec un ordre en vol, cette charge-la ne sort meme plus : c'est la
        # charge d'ordre qui est servie. Il n'existe donc aucune reponse v2
        # qui porte un ordre.
        self._poser()
        self.assertEqual(self._sync().json()["schema"], ORDER_SCHEMA)

    def test_aucun_ordre_ne_peut_atterrir_dans_le_fichier_public(self):
        """Ce que le poste ecrit en 0644 vient de la charge v2 et d'elle
        seule : si elle ne peut pas porter d'ordre, l'ordre ne peut pas s'y
        trouver. On le mesure sur la charge servie, pas sur une intention."""
        self._poser(mode="lock")
        v2 = self.org.get_policy_json(self.jane)
        serialise = json.dumps(v2)
        self.assertNotIn(self.machine.wipe_order_id, serialise)
        self.assertNotIn("uuid-chemin-unique", serialise)
        self.assertNotIn("order", v2["departure"])

    def test_un_poste_qui_porte_un_ordre_ne_recoit_plus_sa_politique(self):
        """La consequence assumee du chemin unique de l'ordre, mesuree pour qu'elle ne
        surprenne personne : on ne configure pas un poste qu'on verrouille."""
        self._poser()
        charge = self._sync().json()
        for bloc in ("session", "apps", "services", "policies", "browser",
                     "org", "user", "install"):
            self.assertNotIn(bloc, charge, bloc)

    def test_le_schema_servi_decrit_les_cles_reellement_servies(self):
        """Le contrat de fil avec l'agent du poste, cle par cle.

        `order.v1.json` est ce que les deux bouts lisent : un schema qui decrit
        autre chose que ce que le serveur envoie ne sert a rien.
        """
        import os
        chemin = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "static", "schema", "order.v1.json")
        self.assertTrue(os.path.isfile(chemin),
                        "le schema que quatre docstrings designent est absent")
        with open(chemin, encoding="utf-8") as f:
            schema = json.load(f)
        self._poser(mode="lock")
        bloc = self.machine._order_block()
        decrit = schema["properties"]["departure"]["properties"]["order"]
        self.assertEqual(set(bloc), set(decrit["properties"]))
        for exige in decrit["required"]:
            self.assertIn(exige, bloc, exige)
        charge = self._sync().json()
        self.assertEqual(set(charge), set(schema["properties"]))
        self.assertEqual(set(charge["departure"]),
                         set(schema["properties"]["departure"]["properties"]))


@tagged("post_install", "-at_install")
class TestCapaciteAnnonceeParLePoste(_HttpBase):
    """« remis » n'est pas « remis a un agent qui sait le lire ».

    Le defaut : un poste du parc dont l'image ne porte pas encore l'assistant
    recevait l'ordre, l'ignorait en sortant 0 avec une unite VERTE, et la fiche
    affichait « Ordre remis au poste » pour toujours. Aucun des deux bouts ne
    pouvait le savoir, parce que le poste n'annoncait aucune version.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        (cls.jane,) = _users(cls.env, cls.company,
                             ("Jane Doe", "jane.doe@example.test",
                              "base.group_user"))
        cls.machine, cls.token = cls.env["bf.policy.machine"]._enrol(
            cls.org, cls.jane, "uuid-capacite-0001", "bf-jane")
        cls.env.user.sudo().write({"groups_id": [(4, cls.env.ref(_GROUPE).id)]})
        cls.env.flush_all()

    def _sync(self, entete=None):
        entetes = {EN_TETE_CAPACITES: entete} if entete is not None else None
        return self._call(_MACHINE, bearer=f"bfos-machine {self.token}",
                          extra_headers=entetes)

    def _ecran(self):
        action = self.machine.action_order_departure()
        ecran = self.env["bf.policy.machine.departure"].browse(action["res_id"])
        ecran.sudo().write({"mode": "lock", "confirmation": "bf-jane"})
        return ecran

    # --- l'en-tete, lu a la synchro ------------------------------------
    def test_la_synchro_inscrit_ce_que_le_poste_annonce(self):
        self._sync("departure, flatpak")
        self.assertEqual(self.machine.last_seen_capabilities,
                         "departure, flatpak")
        self.assertTrue(self.machine.agent_departure_capable)
        self.assertTrue(self.machine.capabilities_seen_on)

    def test_un_poste_qui_n_annonce_rien_n_est_pas_dit_capable(self):
        self._sync()
        self.assertFalse(self.machine.last_seen_capabilities)
        self.assertFalse(self.machine.agent_departure_capable)

    def test_l_annonce_est_rejouee_a_chaque_synchro_et_non_memorisee(self):
        """Un poste remis a une image d'avant doit CESSER d'etre dit capable :
        sinon l'ecran se fierait a une annonce perimee."""
        self._sync("departure")
        self.assertTrue(self.machine.agent_departure_capable)
        self._sync("flatpak")
        self.assertFalse(self.machine.agent_departure_capable)
        self.assertEqual(self.machine.last_seen_capabilities, "flatpak")

    def test_l_en_tete_est_normalise_et_borne(self):
        # ⚠️ Pas d'espace en TETE de la valeur : `requests` refuse de former
        # une requete avec un en-tete ainsi, et un vrai client aussi. On
        # eprouve donc le desordre que le fil accepte vraiment — casse
        # melangee, virgules vides, espaces internes, doublons.
        self._sync("DEPARTURE ,, Departure , flatpak")
        self.assertEqual(self.machine.last_seen_capabilities,
                         "departure, flatpak")
        self.assertTrue(self.machine.agent_departure_capable)
        self._sync("x" * 400)
        self.assertLessEqual(len(self.machine.last_seen_capabilities), 128)

    # --- l'ecran refuse, ou assume -------------------------------------
    def test_l_ecran_REFUSE_un_poste_sans_capacite_annoncee(self):
        self._sync()
        ecran = self._ecran()
        with self.assertRaises(UserError) as capture:
            ecran.action_confirm()
        message = str(capture.exception)
        self.assertIn("n'a pas annonce", message)
        self.assertIn("j'assume", message)

    def test_l_ecran_ACCEPTE_quand_la_capacite_est_la(self):
        self._sync("departure")
        self._ecran().action_confirm()
        self.assertEqual(self.machine.wipe_state, "ordered")

    def test_l_ecran_ACCEPTE_avec_la_case_et_le_journalise(self):
        """La sortie explicite : le jour ou l'image n'est pas encore partout
        est exactement celui ou l'on a besoin de verrouiller un poste."""
        self._sync()
        ecran = self._ecran()
        ecran.sudo().force_sans_capacite = True
        with self.assertLogs("odoo.addons.bf_policy.models.bf_policy",
                             "WARNING") as logs:
            ecran.action_confirm()
        self.assertEqual(self.machine.wipe_state, "ordered")
        self.assertTrue(any("SANS capacite annoncee" in m for m in logs.output))

    def test_la_case_ne_sert_a_rien_quand_le_poste_est_capable(self):
        """Elle est cachee par la vue : une case qui ne sert a rien se coche
        par habitude, et celle-ci doit rester un geste."""
        from lxml import etree
        arche = etree.fromstring(self.env.ref(
            "bf_policy.view_bf_policy_machine_departure_form").arch)
        (champ,) = arche.xpath("//field[@name='force_sans_capacite']")
        self.assertEqual(champ.get("invisible"), "agent_departure_capable")

    def test_l_ecran_affiche_ce_que_le_poste_a_annonce(self):
        from lxml import etree
        arche = etree.fromstring(self.env.ref(
            "bf_policy.view_bf_policy_machine_departure_form").arch)
        self.assertTrue(arche.xpath("//field[@name='agent_departure_capable']"))
        self._sync("departure")
        ecran = self._ecran()
        self.assertTrue(ecran.agent_departure_capable)
        self.assertEqual(ecran.last_seen_capabilities, "departure")

    def test_l_en_tete_ne_donne_aucun_droit(self):
        """Il ne porte pas de secret et n'authentifie rien : un jeton invalide
        avec l'en-tete reste un 401, et l'en-tete seul n'ouvre rien."""
        resp = self._call(_MACHINE, bearer="bfos-machine faux-jeton",
                          extra_headers={EN_TETE_CAPACITES: "departure"})
        self.assertEqual(resp.status_code, 401)
        self.assertFalse(self.machine.agent_departure_capable)


@tagged("post_install", "-at_install")
class TestRejeuDuCompteRendu(_HttpBase):
    """Un accuse perdu ne doit pas laisser le poste allume pour toujours.

    Le cas : le poste condamne son disque, rend compte, et la coupure Wi-Fi
    emporte l'accuse. Par contrat il ne redemarre pas avant d'avoir rendu
    compte — un poste redemarre ne reparle plus — donc il rejoue a la synchro
    suivante. Le rejeu recevait un refus, le poste ne redemarrait jamais, et
    tant qu'il tourne le volume est OUVERT et la cle maitresse est dans le
    noyau : la fenetre ou l'effacement est encore reversible restait ouverte,
    elle aussi, pour toujours.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        (cls.jane,) = _users(cls.env, cls.company,
                             ("Jane Doe", "jane.doe@example.test",
                              "base.group_user"))
        cls.machine, cls.token = cls.env["bf.policy.machine"]._enrol(
            cls.org, cls.jane, "uuid-rejeu-0001", "bf-jane")
        cls.env.user.sudo().write({"groups_id": [(4, cls.env.ref(_GROUPE).id)]})
        cls.env.flush_all()

    def _poser(self, mode="wipe"):
        self.machine.with_context(**{_WIPE_CTX: True})._order_departure(
            mode, "depart")
        self.env.flush_all()
        return self.machine.wipe_order_id

    def _rendre(self, order_id, result="done", detail="2 volumes"):
        return self._call(
            _DONE, body={"order_id": order_id, "result": result,
                         "detail": detail},
            bearer=f"bfos-machine {self.token}")

    def _notes(self):
        self.machine.invalidate_recordset()
        return self.machine.sudo().message_ids

    def test_deux_POST_identiques_rendent_200_puis_200(self):
        ordre = self._poser(mode="wipe")
        premier = self._rendre(ordre)
        self.assertEqual(premier.status_code, 200)
        self.assertEqual(premier.json(), {"accepted": True, "result": "done"})
        ferme_le = self.machine.sudo().wipe_closed_on
        notes = len(self._notes())

        second = self._rendre(ordre)
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(second.json(), {"accepted": True, "result": "done"})
        # UNE SEULE fermeture : la date ne bouge pas, rien ne se recompte.
        self.machine.invalidate_recordset()
        self.assertEqual(self.machine.sudo().wipe_closed_on, ferme_le)
        self.assertEqual(self.machine.sudo().wipe_failures, 0)
        self.assertEqual(self.machine.sudo().wipe_refusals, 0)
        # AUCUN doublon de trace : pas de note « HORS ORDRE » de plus.
        self.assertEqual(len(self._notes()), notes)
        self.assertFalse(self._notes().filtered(
            lambda m: "HORS ORDRE" in (m.body or "")))

    def test_le_rejeu_marche_meme_apres_l_archivage(self):
        """C'est LE cas : un effacement confirme archive la fiche, donc le
        poste qui rejoue ne se reconnaissait plus et recevait 401."""
        ordre = self._poser(mode="wipe")
        self.assertEqual(self._rendre(ordre).status_code, 200)
        self.machine.invalidate_recordset()
        self.assertFalse(self.machine.sudo().active)
        self.assertEqual(self._rendre(ordre).status_code, 200)

    def test_un_rejeu_d_un_verrouillage_passe_aussi(self):
        ordre = self._poser(mode="lock")
        self.assertEqual(self._rendre(ordre, detail="cache purge").status_code,
                         200)
        self.assertEqual(self._rendre(ordre, detail="cache purge").status_code,
                         200)
        self.machine.invalidate_recordset()
        self.assertTrue(self.machine.sudo().active)

    def test_un_MEME_identifiant_avec_un_AUTRE_mot_n_est_pas_un_rejeu(self):
        """Sinon n'importe quel compte rendu en retard se ferait accepter en
        changeant un mot, et le 409 de l'ordre perime disparaitrait."""
        ordre = self._poser(mode="lock")
        self.assertEqual(self._rendre(ordre).status_code, 200)
        resp = self._rendre(ordre, result="failed")
        self.assertEqual(resp.status_code, 409)
        self.assertTrue(self._notes().filtered(
            lambda m: "HORS ORDRE" in (m.body or "")))

    def test_un_AUTRE_identifiant_garde_son_409_et_sa_trace(self):
        ordre = self._poser(mode="lock")
        self._rendre(ordre)
        resp = self._rendre("un-ordre-qui-n-existe-pas")
        self.assertEqual(resp.status_code, 409)

    def test_une_fiche_revoquee_n_apprend_RIEN_et_ne_garde_aucune_trace(self):
        """La fiche archivee n'est retrouvee que pour un rejeu EXACT. Un poste
        revoque — un portable vole, par exemple — doit recevoir le 401 d'avant,
        mot pour mot, et ne doit pas pouvoir ecrire sur son fil."""
        self.machine.action_revoke()
        self.env.flush_all()
        notes = len(self._notes())
        resp = self._rendre("peu-importe")
        self.assertEqual(resp.status_code, 401)
        self.assertEqual(resp.json(), {"error": "invalid machine token"})
        self.assertEqual(len(self._notes()), notes)

    def test_un_corps_illisible_d_un_jeton_inconnu_reste_un_401(self):
        """L'ordre des refus : le 401 passe AVANT le 400, pour ne rien
        apprendre a qui essaie."""
        resp = self._call(_DONE, body={"result": "patate"},
                          bearer="bfos-machine faux-jeton")
        self.assertEqual(resp.status_code, 401)


@tagged("post_install", "-at_install")
class TestLeFilNeContournePasLeDroit(_Base):
    """Le fil rendait en clair ce que les 14 champs cachent.

    `mail.message` suit l'ACL du DOCUMENT : un `base.group_system` SANS le
    droit de gardien voit les fiches de poste, ne voit AUCUN champ `wipe_*`, et
    lisait l'identifiant de l'ordre dans la note « HORS ORDRE ». L'essai
    d'avant n'eprouvait qu'un `base.group_user`, qui n'a de toute facon aucun
    acces au modele : il ne mesurait rien.
    """

    def setUp(self):
        super().setUp()
        (self.passant,) = _users(
            self.env, self.company,
            ("Passant Admin", "passant.admin@example.test",
             "base.group_system"))
        self._poser(mode="wipe")
        self.ordre = self.machine.wipe_order_id
        self.machine.action_cancel_departure()
        self.machine._close_order(self.ordre, "done", "2 volumes, 3 keyslots")
        self.machine.invalidate_recordset()

    def _note(self):
        return self.machine.sudo().message_ids.filtered(
            lambda m: "HORS ORDRE" in (m.body or ""))

    def test_un_admin_sans_le_droit_ne_voit_aucun_champ_de_l_ordre(self):
        """Le point de depart : c'est bien le cas interessant."""
        vus = self.machine.with_user(self.passant).fields_get()
        self.assertNotIn("wipe_order_id", vus)
        self.assertNotIn("wipe_state", vus)
        # …et il lit pourtant la fiche, donc son fil.
        self.assertTrue(self.machine.with_user(self.passant).read(["hostname"]))

    def test_la_note_du_fil_n_ecrit_PLUS_l_identifiant_en_clair(self):
        """Ce qui ferme vraiment : `groups=` sur le fil retire la zone de
        l'ECRAN, pas du RPC — `mail.message` suit l'ACL du document. Donc on
        n'ecrit pas l'identifiant dans la note."""
        (note,) = self._note()
        self.assertNotIn(self.ordre, note.body)
        # L'amorce suffit a rapprocher deux lignes sans livrer la valeur.
        self.assertIn(self.ordre[:8], note.body)
        # Et le detail du poste, lui, reste en clair : c'est SA parole, pas un
        # identifiant, et c'est tout l'interet de la trace.
        self.assertIn("2 volumes, 3 keyslots", note.body)
        # La valeur complete reste sur le champ, qui est sous `groups=`.
        self.assertIn(self.ordre, self.machine.sudo().wipe_detail)

    def test_un_admin_sans_le_droit_ne_lit_pas_l_identifiant_par_le_fil(self):
        messages = self.env["mail.message"].with_user(self.passant).search(
            [("model", "=", "bf.policy.machine"),
             ("res_id", "=", self.machine.id)])
        self.assertTrue(messages, "le cas ne serait pas eprouve")
        for message in messages:
            self.assertNotIn(self.ordre, message.body or "")

    def test_le_fil_est_sous_le_droit_de_gardien_dans_la_vue(self):
        from lxml import etree
        arche = etree.fromstring(self.env.ref(
            "bf_policy.view_bf_policy_machine_form").arch)
        (fil,) = arche.xpath("//chatter")
        self.assertEqual(fil.get("groups"), "bf_policy.group_machine_wipe")
        # Et le postprocessing le retire pour qui n'a pas le droit.
        vue = self.env.ref("bf_policy.view_bf_policy_machine_form")
        rendue = self.env["bf.policy.machine"].with_user(
            self.passant).get_view(vue.id, "form")["arch"]
        self.assertNotIn("<chatter", rendue)
        gardien = self.env["bf.policy.machine"].get_view(
            vue.id, "form")["arch"]
        self.assertIn("<chatter", gardien)


@tagged("post_install", "-at_install")
class TestDiagnosticDUnRefus(_Base):
    """Le diagnostic decrivait un cas IMPOSSIBLE.

    « Un poste reinstalle dont la fiche porte encore l'ancien UUID » ne peut
    pas arriver : une reinstallation tire un UUID NEUF, donc `_enrol` cree une
    fiche neuve et l'ancienne reste « remis » a jamais — c'est un autre defaut,
    pas celui-la. Le seul cas qui produit un refus est un `machine.json` qui
    n'appartient pas au poste : image restauree sur un autre materiel, poste
    clone, disque deplace.
    """

    def test_une_reinstallation_tire_un_uuid_neuf_donc_une_fiche_neuve(self):
        """La preuve que le cas decrit avant etait impossible."""
        neuve, _token = self.Machine._enrol(
            self.org, self.jane, "uuid-apres-reinstallation", "bf-jane")
        self.assertNotEqual(neuve, self.machine)
        self.assertEqual(self.machine.machine_uuid, "jane-uuid-depart-1")

    def test_l_ecran_de_la_fiche_nomme_le_bon_cas_et_un_geste_qui_existe(self):
        from lxml import etree
        arche = etree.fromstring(self.env.ref(
            "bf_policy.view_bf_policy_machine_form").arch)
        (bandeau,) = [n for n in arche.xpath("//div")
                      if (n.get("invisible") or "") == "wipe_state != 'refused'"]
        texte = " ".join(bandeau.itertext())
        self.assertIn("clone", texte)
        self.assertIn("machine.json", texte)
        # Et il ne fait plus porter la faute a une reinstallation.
        self.assertIn("n'est PAS une reinstallation", texte)
        # Deux gestes qui existent, nommes : enroler a neuf, annuler l'ordre.
        self.assertIn("annuler", texte.lower())
        self.assertIn("enroler", texte.lower())

    def test_les_deux_schemas_decrivent_le_bon_cas(self):
        import os
        base = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "static", "schema")
        with open(os.path.join(base, "order.v1.json"), encoding="utf-8") as f:
            ordre = json.load(f)
        mot = ordre["$defs"]["departure_report"]["properties"]["result"][
            "description"]
        self.assertIn("NOT a reinstallation", mot)
        self.assertIn("clone", mot)
        # Et celui de la politique v2 ne decrit plus d'ordre du tout.
        with open(os.path.join(base, "policy.v2.json"), encoding="utf-8") as f:
            politique = json.load(f)
        depart = politique["properties"]["departure"]
        self.assertNotIn("order", depart["properties"])
        self.assertIn("NOT EVER", depart["description"])


@tagged("post_install", "-at_install")
class TestEffacementIncomplet(_Base):
    """Un « done » qui commence par INCOMPLET n'est PAS un effacement.

    🔴 LE DEFAUT COTE POSTE, DEPLACE SUR LA FICHE. Le poste pouvait
    rapporter « done, 1/1 volume(s) efface(s) » en ayant laisse INTACT un
    volume chiffre qui lui appartient : le denominateur comptait les volumes
    retenus, pas les volumes chiffres vus, donc un volume ecarte disparaissait
    des deux cotes de la fraction. Son correctif rapporte toujours `done` —
    rendre `failed` ferait echouer tout poste portant un disque de sauvegarde
    externe declare dans crypttab — mais prefixe son detail de « INCOMPLET ».

    Sans lecture de ce prefixe, Odoo archivait, affichait « Disque condamne »
    et levait `disk_escrow_to_drop` : un gardien retirait alors la phrase
    sequestree d'un disque dont un volume s'ouvre encore, et dans lequel se
    trouve l'emplacement de cle de la personne qui part — qui en connait la
    phrase.
    """

    _INCOMPLET = ("INCOMPLET : 1 volume(s) non traite(s) "
                  "(sdb3 ecarte : RM=1), 1/2 efface(s)")

    def setUp(self):
        super().setUp()
        self.cle = patch.dict("os.environ", {escrow.ENV_VAR: _une_cle()})
        self.cle.start()
        self.addCleanup(self.cle.stop)
        ok, raison = self.machine._escrow_disk_passphrase(_PHRASE)
        self.assertTrue(ok, raison)

    def _fermer(self, detail):
        self._poser(mode="wipe")
        ok, raison = self.machine._close_order(
            self.machine.wipe_order_id, "done", detail)
        self.assertTrue(ok, raison)
        self.machine.invalidate_recordset()

    # --- 1. le prefixe est lu, et il porte un champ ---------------------
    def test_le_prefixe_est_lu_sur_la_fiche(self):
        self._fermer(self._INCOMPLET)
        self.assertTrue(self.machine.wipe_incomplete)
        self.assertEqual(self.machine.wipe_state, "done")
        self.assertTrue(self.machine.wipe_detail.startswith("INCOMPLET"))

    def test_le_prefixe_est_lu_a_la_casse_et_aux_espaces_pres(self):
        """Insensible a la casse et aux espaces de tete : le detail vient d'un
        client, et `_close_order` est aussi appele hors de la route."""
        from odoo.addons.bf_policy.models.bf_policy import _dit_incomplet
        for detail in ("INCOMPLET : 1 volume", "incomplet: 1 volume",
                       "  Incomplet — 1 volume", "InCoMpLeT"):
            self.assertTrue(_dit_incomplet(detail), repr(detail))
        for detail in ("", "   ", "2/2 volumes effaces", "complet",
                       "1/1 volume(s) efface(s)", "rien n'est incomplet ici"):
            self.assertFalse(_dit_incomplet(detail), repr(detail))

    def test_un_done_complet_garde_le_comportement_d_avant(self):
        self._fermer("2/2 volume(s) efface(s), 3 keyslots")
        self.assertFalse(self.machine.wipe_incomplete)
        self.assertFalse(self.machine.active)
        self.assertTrue(self.machine.disk_escrow_to_drop)
        self.assertTrue(self.machine.disk_escrowed)

    # --- 2. le sequestre n'est PAS marque a retirer ---------------------
    def test_un_done_incomplet_ne_leve_PAS_le_marqueur_de_sequestre(self):
        """La seule chose qui compte vraiment ici : la cle reste, et personne
        n'est invite a la retirer."""
        self._fermer(self._INCOMPLET)
        self.assertFalse(self.machine.disk_escrow_to_drop)
        self.assertTrue(self.machine.disk_escrowed)
        self.assertEqual(self.machine._read_disk_passphrase(), _PHRASE)

    def test_le_bouton_de_constat_refuse_sur_un_effacement_incomplet(self):
        """Il n'y a rien a constater : le volume non traite s'ouvre encore."""
        self._fermer(self._INCOMPLET)
        with self.assertRaises(UserError) as capture:
            self.machine.action_drop_escrow()
        self.assertIn("Rien a constater", str(capture.exception))

    def test_un_effacement_incomplet_se_journalise_comme_tel(self):
        self._poser(mode="wipe")
        with self.assertLogs("odoo.addons.bf_policy.models.bf_policy",
                             "WARNING") as logs:
            self.machine._close_order(
                self.machine.wipe_order_id, "done", self._INCOMPLET)
        ligne = next(m for m in logs.output if "CONFIRME" in m)
        self.assertIn("INCOMPLET", ligne)
        self.assertIn("sequestre CONSERVE", ligne)

    # --- 4. la garde « deja efface » ne s'applique pas ------------------
    def test_un_done_incomplet_n_immunise_pas_le_poste(self):
        """Refuser un nouvel ordre la-dessus serait refuser d'effacer ce qui
        reste — le poste a dit lui-meme qu'il avait laisse un volume."""
        self._fermer(self._INCOMPLET)
        # Reactivation d'abord, comme pour tout poste revoque : les volumes
        # RETENUS ont bien perdu leurs cles, donc la fiche s'archive.
        self.machine.sudo().write({"active": True})
        self.machine.invalidate_recordset()
        self._poser(mode="wipe", reason="le second volume reste a faire")
        self.assertEqual(self.machine.wipe_state, "ordered")
        self.assertEqual(self.machine.wipe_mode, "wipe")
        # Et l'ardoise de l'ordre precedent ne se lit plus comme celle-ci.
        self.assertFalse(self.machine.wipe_incomplete)

    def test_un_done_complet_ET_CONSTATE_immunise_toujours(self):
        """Le contraire, pour que le refus ne disparaisse pas par distraction."""
        self._fermer("2/2 volume(s) efface(s)")
        self.machine.sudo().write({"active": True})
        self.machine.invalidate_recordset()
        self.machine.action_drop_escrow()
        with self.assertRaises(UserError) as capture:
            self._poser(mode="wipe")
        self.assertIn("CONSTATE", str(capture.exception))

    # --- 3. l'ecran le dit, et pas comme un effacement -----------------
    def test_le_ruban_n_annonce_pas_un_effacement_complet(self):
        from lxml import etree
        from odoo.tools.safe_eval import safe_eval
        arche = etree.fromstring(self.env.ref(
            "bf_policy.view_bf_policy_machine_form").arch)
        rubans = {n.get("title"): n.get("invisible") or ""
                  for n in arche.xpath("//widget[@name='web_ribbon']")}
        self.assertIn("Effacement incomplet", rubans)
        valeurs = {"active": True, "wipe_state": "done", "wipe_mode": "wipe",
                   "wipe_incomplete": True}
        self.assertTrue(safe_eval(rubans["Disque condamne"], dict(valeurs)),
                        "« Disque condamne » s'affiche sur un effacement "
                        "incomplet")
        self.assertFalse(
            safe_eval(rubans["Effacement incomplet"], dict(valeurs)))

    def test_un_bandeau_distinct_porte_le_detail_du_poste(self):
        from lxml import etree
        from odoo.tools.safe_eval import safe_eval
        arche = etree.fromstring(self.env.ref(
            "bf_policy.view_bf_policy_machine_form").arch)
        bandeaux = [n for n in arche.xpath("//div")
                    if "not wipe_incomplete" in (n.get("invisible") or "")]
        self.assertEqual(len(bandeaux), 1, "pas de bandeau dedie")
        (bandeau,) = bandeaux
        texte = " ".join(bandeau.itertext())
        self.assertIn("INCOMPLET", texte)
        self.assertIn("CONSERVEE", texte)
        # Il PORTE le detail du poste, il ne renvoie pas le lire ailleurs.
        self.assertTrue(bandeau.xpath(".//field[@name='wipe_detail']"))
        # Et il ne s'affiche que pour ce cas-la.
        self.assertFalse(safe_eval(
            bandeau.get("invisible"),
            {"wipe_state": "done", "wipe_mode": "wipe",
             "wipe_incomplete": True}))
        self.assertTrue(safe_eval(
            bandeau.get("invisible"),
            {"wipe_state": "done", "wipe_mode": "wipe",
             "wipe_incomplete": False}))

    # --- 5. on les retrouve -------------------------------------------
    def test_un_filtre_et_une_colonne_les_retrouvent(self):
        """Un effacement incomplet qui ne se voit pas est un effacement qu'on
        croit fait. Et il ne se voit PAS dans « Sequestre a retirer », puisque
        son marqueur reste volontairement baisse."""
        from odoo.tools.safe_eval import safe_eval
        self._fermer(self._INCOMPLET)
        arche = self._arche_recherche()
        (partiels,) = arche.xpath("//filter[@name='filter_wipe_incomplete']")
        # La recherche de l'operateur, SANS active_test : la fiche est archivee.
        vus = self.env["bf.policy.machine"].search(
            safe_eval(partiels.get("domain")))
        self.assertIn(self.machine.id, vus.ids)
        # Et il n'est pas couvert par les deux filtres voisins.
        for voisin in ("filter_escrow_to_drop", "filter_wiped"):
            (noeud,) = arche.xpath(f"//filter[@name='{voisin}']")
            self.assertNotIn(
                self.machine.id,
                self.env["bf.policy.machine"].search(
                    safe_eval(noeud.get("domain"))).ids,
                voisin)
        # Colonne dans la liste.
        from lxml import etree
        liste = etree.fromstring(self.env.ref(
            "bf_policy.view_bf_policy_machine_list").arch)
        self.assertTrue(liste.xpath("//field[@name='wipe_incomplete']"))

    def _arche_recherche(self):
        from lxml import etree
        return etree.fromstring(self.env.ref(
            "bf_policy.view_bf_policy_machine_search").arch)
