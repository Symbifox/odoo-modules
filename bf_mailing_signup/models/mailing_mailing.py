# -*- coding: utf-8 -*-
"""Les mailings de la liste partent par le serveur réglé du module.

Le serveur d'un mailing vient d'un réglage GLOBAL de mass_mailing
(`mass_mailing.mail_server_id`), le même pour toutes les listes : rien dans le cœur
ne permet d'envoyer une liste par un relais et le reste par un autre. On l'impose
donc au moment de l'envoi, là où passent l'envoi immédiat, la file planifiée
(`_process_mass_mailing_queue` appelle `action_send_mail`), la relance des échecs et
le mailing final d'un test A/B ; et l'envoi d'essai, qui sinon prouverait le mauvais
chemin.

🔴 Le serveur n'est imposé QUE le temps de l'envoi, puis le précédent est remis. Le
laisser écrit sur le mailing (ce que faisait une première version) le
faisait suivre une copie redirigée vers une autre liste, survivre à un réglage vidé,
et bloquer l'envoi si le relais était archivé. Les `mail.mail` créés pendant l'envoi
gardent, eux, le serveur imposé : c'est lui qui décide par où ils partent.

⚠️ `email_from` est un champ calculé qui dépend de `mail_server_id` : changer le serveur
le recalcule, et le remettre sur un serveur dont le filtre ne couvre pas l'expéditeur
le remplacerait par l'adresse de l'instance. On l'écrit donc dans le même `write`, ce
qui le protège du recalcul.

Un mailing qui vise la liste du module ET d'autres listes passe aussi en entier par
ce serveur : le serveur se règle par mailing, pas par destinataire. Un mailing adressé
aux contacts par un domaine, sans liste, n'est pas reconnu.
"""

import logging
from contextlib import contextmanager

from odoo import models

from ..controllers.main import ICP_MAIL_SERVER, _list_id, _serveur_d_envoi

_logger = logging.getLogger(__name__)


class MailingMailing(models.Model):
    _inherit = "mailing.mailing"

    def _bf_vise_la_liste(self):
        liste = _list_id(self.env)
        return self.filtered(lambda m: liste and m.mailing_type == "mail"
                             and m.mailing_on_mailing_list
                             and liste in m.contact_list_ids.ids)

    def _bf_serveur_par_defaut(self):
        """Le serveur par défaut des mailings, jamais un serveur archivé. `copy` tourne en
        `active_test=False` : le défaut du cœur y trouverait un serveur archivé."""
        return self.with_context(active_test=True)._get_default_mail_server_id()

    def _bf_serveur_a_remettre(self, serveur):
        """Le serveur à remettre après l'envoi. Un mailing qui porte DÉJÀ le relais est un
        reste d'incident (worker tué, retour défait par un rollback, copie lue pendant
        l'envoi : le cœur commet à l'intérieur de l'envoi, avant notre retour) : on le
        remet sur le serveur par défaut des mailings, sinon il garderait le relais pour
        de bon et ses copies avec lui."""
        if self.mail_server_id and self.mail_server_id != serveur:
            return self.mail_server_id.id
        if self.mail_server_id == serveur:
            return self._bf_serveur_par_defaut()
        return False

    @contextmanager
    def _bf_serveur_de_la_liste_impose(self):
        serveur = _serveur_d_envoi(self.env)
        vises = self._bf_vise_la_liste() if serveur else self.browse()
        avant = [(m, m._bf_serveur_a_remettre(serveur), m.email_from) for m in vises.sudo()]
        for mailing, _ancien, email_from in avant:
            _logger.info("bf_mailing_signup : mailing %s envoyé par le serveur %s (%s)",
                         mailing.id, serveur.id, ICP_MAIL_SERVER)
            mailing.write({"mail_server_id": serveur.id, "email_from": email_from})
        try:
            yield
        finally:
            for mailing, ancien, email_from in avant:
                if mailing.exists():
                    mailing.write({"mail_server_id": ancien, "email_from": email_from})

    def copy_data(self, default=None):
        """Une copie ne reprend jamais le relais du module : il ne vit sur un mailing que
        le temps de son envoi, et la copie peut viser une autre liste."""
        valeurs = super().copy_data(default=default)
        serveur = _serveur_d_envoi(self.env)
        if serveur and not (default or {}).get("mail_server_id"):
            for vals in valeurs:
                if vals.get("mail_server_id") == serveur.id:
                    vals["mail_server_id"] = self._bf_serveur_par_defaut()
        return valeurs

    def _action_send_mail(self, res_ids=None):
        with self._bf_serveur_de_la_liste_impose():
            return super()._action_send_mail(res_ids)


class MailingMailingTest(models.TransientModel):
    _inherit = "mailing.mailing.test"

    def send_mail_test(self):
        with self.mass_mailing_id._bf_serveur_de_la_liste_impose():
            return super().send_mail_test()
