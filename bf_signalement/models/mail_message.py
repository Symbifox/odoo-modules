# -*- coding: utf-8 -*-
import ast
import logging

from odoo import _, api, models
from odoo.exceptions import AccessError

DOSSIER = "bf.signalement"
_logger = logging.getLogger(__name__)


# Les champs d'un message qui désignent des destinataires (`recipient_cc_ids` et
# `recipient_bcc_ids` viennent de `mail_composer_cc_bcc`, s'il est installé).
CHAMPS_DESTINATAIRES = ("partner_ids", "recipient_cc_ids", "recipient_bcc_ids")


def _bf_sig_verifier_destinataires(dossier, vals):
    permis = set(dossier._reception().partner_id.ids) if dossier else set()
    for champ in CHAMPS_DESTINATAIRES:
        if vals.get(champ) and set(_identifiants(vals[champ])) - permis:
            # `env._` : une fonction de module n'a pas de `self`, `_()` n'y trouve pas la langue.
            raise AccessError(dossier.env._("A message on a report goes to the reception only."))


def _identifiants(commandes):
    """Les identifiants d'une valeur x2many, quelle que soit sa forme."""
    if isinstance(commandes, int):
        return [commandes]
    identifiants = []
    for commande in commandes:
        if isinstance(commande, int):
            identifiants.append(commande)
        elif isinstance(commande, (list, tuple)) and commande and commande[0] == 4:
            identifiants.append(commande[1])
        elif isinstance(commande, (list, tuple)) and commande and commande[0] == 6:
            identifiants.extend(commande[2] or [])
        else:
            # Une commande qui CRÉE un partenaire, ou toute autre forme : refusée,
            # puisqu'on ne sait pas à qui elle écrit.
            identifiants.append(None)
    return identifiants


class MailMessage(models.Model):
    """La garde des messages d'un dossier vaut aussi hors de `message_post`.

    🔴 Trois chemins écrivent un message sur un dossier sans passer par ses
    droits d'écriture : `mail.message.create(...)` en direct,
    `message_notify` (publique, sans contrôle d'accès), et la passerelle
    courriel, qui poste en `with_user(...).sudo()` et en type `email`
    (une réponse à un courriel du système, ou un courriel forgé avec la bonne
    référence, entrerait au dossier).

    Ici : hors du superutilisateur, seule la réception du dossier y écrit, et
    seulement à des membres de la réception ; le type `email` est refusé même
    en superutilisateur. Le suivi des champs ne passe pas par ici en direct
    (`_message_log` en sudo) et n'est pas touché.
    """

    _inherit = "mail.message"

    @api.model_create_multi
    def create(self, vals_list):
        Dossier = self.env[DOSSIER]
        for vals in vals_list:
            if vals.get("model") != DOSSIER:
                continue
            if vals.get("message_type") == "email":
                raise AccessError(_("A report does not receive emails."))
            dossier = Dossier.sudo().browse(vals.get("res_id")).exists()
            if not dossier:
                raise AccessError(_("This report does not exist."))
            if not self.env.su:
                Dossier.browse(dossier.id).check_access("write")
            # 🔴 Même en superutilisateur : le chatter publie en `sudo()`, et une
            # mention de la personne visée lui ouvrirait la note.
            _bf_sig_verifier_destinataires(dossier, vals)
        return super().create(vals_list)

    def write(self, vals):
        """🔴 Modifier une note y ajoute des mentions (`_message_update_content`, en
        `sudo()`) : la même garde que la création."""
        if any(champ in vals for champ in CHAMPS_DESTINATAIRES):
            Dossier = self.env[DOSSIER].sudo()
            for message in self.sudo().filtered(lambda m: m.model == DOSSIER):
                _bf_sig_verifier_destinataires(Dossier.browse(message.res_id).exists(), vals)
        return super().write(vals)


class MailActivity(models.Model):
    """Une activité sur un dossier ne va qu'à qui peut le recevoir.

    🔴 L'activité porte le nom du dossier, un résumé et une note écrits par la
    réception, et se lit par la personne à qui elle est assignée. Assigner une
    activité à la personne visée ou à un gestionnaire lui ouvrait ce travail.
    Vérifié dossier par dossier, à la création comme au changement de personne.
    """

    _inherit = "mail.activity"

    @api.model_create_multi
    def create(self, vals_list):
        activites = super().create(vals_list)
        activites._bf_sig_verifier_destinataire()
        return activites

    def write(self, vals):
        res = super().write(vals)
        if {"user_id", "res_id", "res_model", "res_model_id"} & set(vals):
            self._bf_sig_verifier_destinataire()
        return res

    def _bf_sig_verifier_destinataire(self):
        Dossier = self.env[DOSSIER].sudo()
        for activite in self.sudo().filtered(lambda a: a.res_model == DOSSIER):
            dossier = Dossier.browse(activite.res_id).exists()
            if activite.user_id and activite.user_id not in dossier._reception():
                raise AccessError(_(
                    "An activity on a report goes to the reception only, never "
                    "to the person who reported nor to the person concerned."))


def _du_canal(mail):
    """Vrai si le `mail.mail` porte l'en-tête interne du canal (`X-BF-Signalement`)."""
    try:
        entetes = ast.literal_eval(mail.headers or "{}")
    except (ValueError, SyntaxError, TypeError, MemoryError, RecursionError):
        return False
    return isinstance(entetes, dict) and "X-BF-Signalement" in entetes


class MailMail(models.Model):
    """Effacer, à l'envoi, les relevés que `mail_tracking` crée pour un courriel du canal.

    🔴 Le module OCA `mail_tracking` crée un relevé par destinataire (objet, adresse,
    heure) juste avant l'envoi. Le courriel effacé, le relevé n'a plus de lien et se
    lit par tout le personnel : « Votre signalement a avancé → alix@… » disait qui a
    signalé, et quand. On l'efface ici, après l'envoi et
    avant l'effacement du courriel, pendant que `mail_id` le relie encore.

    Chemin privé (le RPC refuse les méthodes en `_`) ; ce qu'on efface est le relevé
    dont le `mail_id` est un courriel de ce lot, marqué par le canal. Ne lève jamais :
    l'envoi passe avant tout.
    """

    _inherit = "mail.mail"

    def _postprocess_sent_message(self, success_pids, failure_reason=False, failure_type=None):
        self._bf_sig_effacer_releves()
        return super()._postprocess_sent_message(
            success_pids, failure_reason=failure_reason, failure_type=failure_type)

    def _bf_sig_effacer_releves(self):
        if "mail.tracking.email" not in self.env:
            return
        try:
            with self.env.cr.savepoint():
                marques = self.sudo().filtered(_du_canal)
                if marques:
                    self.env["mail.tracking.email"].sudo().search(
                        [("mail_id", "in", marques.ids)]).unlink()
        except Exception:               # noqa: BLE001 — l'envoi passe avant tout
            _logger.exception("Canal de signalement : relevés de suivi non effacés")
