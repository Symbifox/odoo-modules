# -*- coding: utf-8 -*-
"""Socle commun des tests.

⚠️ Créer une `base.automation` déclenche `_register_hook`, qui greffe `create`,
`write` et `_compute_field_value` sur la classe du modèle surveillé. Ces
attributs survivent au rollback du test (ils sont sur la CLASSE, pas en base),
et le cadre de test d'Odoo les signale à la sortie : « Found unexpected
attributes on res.partner ».

⛔ Pas `_unregister_hook()` pour dégreffer : il supprime ces noms de TOUTES les
classes, y compris `_onchange_methods`, cache paresseux qu'Odoo pose lui-même.
La classe d'essai suivante (d'un autre module, dans la même base) photographie
alors une classe sans ce cache, son premier onchange le recrée, et c'est elle
qui échoue sur « Found unexpected attributes … _onchange_methods ». On remet
donc chaque nom exactement comme il était avant l'essai.
"""
from datetime import timedelta

from odoo import fields
from odoo.tests import TransactionCase


# Les noms que `base.automation._register_hook` greffe (et que `_unregister_hook` retire).
GREFFES = ("create", "write", "_compute_field_value", "unlink", "_onchange_methods", "message_post")


def photographier_les_greffes(registry):
    """Rend une fonction qui remet ces noms, sur chaque classe du registre, tels
    qu'ils étaient au moment de la photo."""
    photo = {Model: {nom: vars(Model)[nom] for nom in GREFFES if nom in vars(Model)}
             for Model in registry.values()}

    def restaurer():
        for Model in registry.values():
            avant = photo.get(Model, {})
            for nom in GREFFES:
                if nom in avant:
                    if vars(Model).get(nom) is not avant[nom]:
                        setattr(Model, nom, avant[nom])
                elif nom in vars(Model):
                    delattr(Model, nom)
    return restaurer


class SocleAutomation(TransactionCase):

    def setUp(self):
        super().setUp()
        # Ajouté après `super().setUp()` : passe AVANT le contrôle d'attributs d'Odoo.
        self.addCleanup(photographier_les_greffes(self.registry))

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.modele_partenaire = cls.env["ir.model"]._get("res.partner")

    def creer_regle(self, avec_action=True, code="pass", **valeurs):
        valeurs.setdefault("name", "Sonde")
        valeurs.setdefault("model_id", self.modele_partenaire.id)
        valeurs.setdefault("trigger", "on_create_or_write")
        regle = self.env["base.automation"].create(valeurs)
        regle.action_server_ids.unlink()
        if avec_action:
            self.env["ir.actions.server"].create({
                "name": "Sonde : action",
                "model_id": valeurs["model_id"],
                "base_automation_id": regle.id,
                "state": "code",
                "code": code,
            })
        return regle

    def tracer(self, regle=None, modele=None):
        return self.env["bf.automation.trace"].create({
            "name": "Trace de test",
            "automation_id": regle.id if regle else False,
            "model_id": modele.id if modele else False,
            "date_debut": fields.Datetime.now() - timedelta(minutes=1),
            "date_fin": fields.Datetime.now() + timedelta(hours=1),
        })

    def vider_suivi(self):
        """Écrit tout de suite les messages de suivi, différés au précommit.

        ⚠️ `mail.thread` n'écrit pas ses lignes de suivi pendant le `write` : il
        empile un rappel dans `cr.precommit`, qui ne part qu'au commit. Un test
        qui lit `message_ids` juste après une écriture ne voit donc rien, et
        conclut à tort que le suivi ne marche pas.
        """
        self.env.flush_all()
        self.env.cr.precommit.run()

    def messages_apres(self, regle, ids_connus):
        """Les messages du fil de `regle` apparus depuis le relevé d'`ids_connus`."""
        self.vider_suivi()
        return regle.message_ids.filtered(lambda m: m.id not in ids_connus)

    def runs(self, regle):
        return self.env["bf.automation.run"].search(
            [("automation_id", "=", regle.id)], order="id"
        )
