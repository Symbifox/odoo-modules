"""Réglages d'organisation de la gestion des courriels.

Avant 18.0.4.0.0 ce fichier portait l'unique compte IMAP global de la base.
Le pivot vers des comptes par usager (``bf.email.account``) l'a vidé, et il
n'a longtemps servi qu'à garder l'xmlid historique
``bf_email_management.action_bf_email_settings`` résolvable.

Il reprend du service en 18.0.11.1.0 pour ce qui n'appartient à personne en
particulier : l'affichage des dossiers IMAP dans la boîte de réception est
une décision d'organisation, pas une préférence d'affichage.
"""

from odoo import _, api, fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    bf_email_show_imap_folders = fields.Boolean(
        string="Dossiers IMAP dans la boîte de réception",
        default=True,
        help="Ajoute les vrais dossiers du serveur de courriel sous la "
             "boîte de réception. Le contenu affiché reste des lignes de "
             "cette base : chaque message garde ses actions Traité, Router "
             "et Ajouter, ainsi que son lien vers la fiche où il est classé.\n"
             "Décocher retire le groupe pour tout le monde — utile si "
             "l'organisation juge que naviguer par dossier de serveur "
             "détourne du classement dans les fiches.",
    )
    bf_email_folder_cache_minutes = fields.Integer(
        string="Fraîcheur de l'arborescence (minutes)",
        default=60,
        help="Durée pendant laquelle la liste des dossiers relevée sur le "
             "serveur est réutilisée sans le rappeler. 0 = relire à chaque "
             "affichage (déconseillé : un aller-retour IMAP par ouverture).",
    )

    bf_email_signature_placement = fields.Selection(
        [("brouillon", "Dans le brouillon, visible en écrivant"),
         ("envoi", "À l'envoi seulement")],
        string="Où vit la signature",
        default="brouillon",
        help="**Dans le brouillon** : la signature est écrite dans le corps "
             "dès l'ouverture du composeur. On la voit en écrivant, on peut "
             "la couper pour un mot bref, et la copie gardée au chatter "
             "montre le courriel tel qu'il est parti.\n\n"
             "**À l'envoi seulement** : le corps reste nu et la signature est "
             "posée au rendu du courriel, juste avant la citation. Un seul "
             "endroit la pose, donc aucun doublon possible même si un chemin "
             "d'envoi l'oublie ; en échange, à l'écran et au chatter le "
             "message paraît non signé.\n\n"
             "Dans les deux cas le destinataire en reçoit une seule.",
    )

    bf_email_popup_enabled = fields.Boolean(
        string="Avis à l'arrivée d'un courriel",
        default=False,
        help="Autorise l'avis qui s'affiche dans Odoo quand un courriel "
             "entre, pour toute la base. Chacun règle ensuite le sien sur "
             "ses propres comptes IMAP : éphémère, persistant, ou aucun.\n\n"
             "Décoché par défaut, y compris sur une base qui vient de "
             "recevoir la mise à jour : personne ne découvre un avis qu'il "
             "n'a pas demandé. L'avis reste dans le navigateur ; la poussée "
             "vers le téléphone est un transport distinct.",
    )

    bf_email_block_remote_images = fields.Boolean(
        string="Bloquer les images distantes à la lecture",
        default=True,
        help="Une image chargée depuis le serveur de l'expéditeur lui dit que "
             "le message a été lu, quand, et depuis quelle adresse IP. Le "
             "téléphone les parque depuis toujours ; cette case fait de même "
             "au poste, avec un bouton « Afficher les images » par message.\n\n"
             "C'est le défaut de l'entreprise : chaque personne peut choisir "
             "autrement dans ses Préférences, et autoriser des expéditeurs ou "
             "des domaines un à un.\n\n"
             "⚠️ Contrairement aux autres réglages du module, l'absence de la "
             "clé vaut OUI : le défaut d'une protection est la protection.",
    )

    bf_email_gen_enabled = fields.Boolean(
        string="Assistance de Gen dans la boîte",
        default=False,
        help="Ajoute « Résumer le fil » et « Proposer une réponse » dans la "
             "boîte de réception. Le texte est rendu à l'écran et n'est "
             "JAMAIS écrit sur la ligne : il ne va ni dans la recherche, ni "
             "dans les sauvegardes, ni au calendrier de conservation.\n\n"
             "⚠️ Décoché par défaut, y compris après la mise à jour. Le "
             "courrier contient du renseignement personnel de clients, et "
             "l'envoyer à un modèle est une communication à un tiers : c'est "
             "une décision, pas un réglage d'affichage.",
    )

    # Plaintes de pourriel, par société.
    bf_email_complaints_enabled = fields.Boolean(
        related="company_id.bf_email_complaints_enabled", readonly=False)
    bf_email_complaint_project_id = fields.Many2one(
        related="company_id.bf_email_complaint_project_id", readonly=False)

    bf_email_dnd_enabled = fields.Boolean(
        string="Mode « ne pas déranger »",
        default=False,
        help="Autorise le mode qui retient les avis pendant les rencontres, "
             "pour toute la base. Chacun choisit ensuite ce qui l'arme : ses "
             "rencontres, un interrupteur manuel avec une durée, des heures "
             "calmes.\n\n"
             "Le mode ne jette rien et ne pousse rien vers le téléphone : ce "
             "qui n'a pas fait surface est rendu en un seul résumé à la "
             "sortie.\n\n"
             "Décoché par défaut, y compris sur une base qui vient de "
             "recevoir la mise à jour : personne ne découvre un silence qu'il "
             "n'a pas demandé.",
    )

    # ------------------------------------------------------------------
    # ⚠️ Lecture et écriture explicites plutôt que `config_parameter`.
    #
    # `res.config.settings.set_values` appelle `set_param(clé, False)` quand
    # une case est décochée, et `ir.config_parameter.set_param` SUPPRIME la
    # rangée sur une valeur fausse. Le paramètre absent retomberait alors sur
    # le défaut du code — « 1 » — et la case ne pourrait jamais rester
    # décochée : on la décoche, on enregistre, elle revient cochée. Écrire
    # « 0 » explicitement est la seule façon de rendre le « non » persistant.
    # ------------------------------------------------------------------
    bf_email_extension_web_session = fields.Boolean(
        string="Ouvrir Symbifox depuis Thunderbird sans se reconnecter",
        default=False,
        help="Le bouton Symbifox de la barre de Thunderbird ouvre la boîte "
             "avec le jeton de l'appareil apparié, sans mot de passe ni "
             "second facteur. Tout jeton d'appareil (Thunderbird, téléphone) "
             "devient alors une clé de tout Symbifox : qui copie le profil "
             "de la personne ouvre son compte. Éteint par défaut. Révoquer "
             "l'appareil dans « Mes appareils » ferme aussi les sessions "
             "qu'il a ouvertes.",
    )

    @api.model
    def get_values(self):
        res = super().get_values()
        ICP = self.env["ir.config_parameter"].sudo()
        res["bf_email_show_imap_folders"] = (
            self.env["bf.email"]._inbox_imap_folders_enabled()
        )
        try:
            minutes = int(ICP.get_param("bf_email.folder_cache_minutes", 60))
        except (TypeError, ValueError):
            minutes = 60
        res["bf_email_folder_cache_minutes"] = minutes
        res["bf_email_signature_placement"] = (
            self.env["bf.email"]._signature_placement()
        )
        res["bf_email_popup_enabled"] = (
            self.env["bf.email.popup"]._instance_enabled()
        )
        res["bf_email_dnd_enabled"] = self.env["bf.dnd"]._instance_enabled()
        res["bf_email_gen_enabled"] = self.env["bf.email"]._gen_enabled()
        res["bf_email_block_remote_images"] = (
            self.env["bf.email"]._block_remote_images_enabled()
        )
        res["bf_email_extension_web_session"] = (
            self.env["bf.email.mobile.device"]._web_session_enabled()
        )
        return res

    def set_values(self):
        super().set_values()
        ICP = self.env["ir.config_parameter"].sudo()
        ICP.set_param(
            "bf_email.show_imap_folders",
            "1" if self.bf_email_show_imap_folders else "0",
        )
        ICP.set_param(
            "bf_email.folder_cache_minutes",
            str(max(0, self.bf_email_folder_cache_minutes or 0)),
        )
        # Une Selection n'est jamais vide ici : ``set_param`` ne supprimera
        # donc pas la rangée, contrairement au piège des cases à cocher
        # documenté plus haut.
        ICP.set_param(
            "bf_email.signature_placement",
            self.bf_email_signature_placement or "brouillon",
        )
        ICP.set_param(
            "bf_email.popup_enabled",
            "1" if self.bf_email_popup_enabled else "0",
        )
        ICP.set_param(
            "bf_email.gen_enabled",
            "1" if self.bf_email_gen_enabled else "0",
        )
        ICP.set_param(
            "bf_email.block_remote_images",
            "1" if self.bf_email_block_remote_images else "0",
        )
        ICP.set_param(
            "bf_email.dnd_enabled",
            "1" if self.bf_email_dnd_enabled else "0",
        )
        ICP.set_param(
            "bf_email.extension_web_session",
            "1" if self.bf_email_extension_web_session else "0",
        )

    # ------------------------------------------------------------------
    # Inscriptions d'application OAuth
    # ------------------------------------------------------------------
    # ⚠️ Un seul jeu d'identifiants par instance, comme chez Odoo : c'est
    # notre inscription qui apparaîtra dans l'écran de consentement de
    # chaque personne. La décision « la nôtre, multi-locataire, ou une par
    # client » n'est pas technique, elle se prend avant de remplir ceci.
    bf_email_oauth_microsoft_client_id = fields.Char(
        string="Microsoft : identifiant d'application",
        config_parameter="bf_email.oauth_microsoft_client_id",
        help="Inscription Entra avec les autorisations déléguées "
             "IMAP.AccessAsUser.All, SMTP.Send et offline_access. Sans elle, "
             "aucune boîte Microsoft ne peut être branchée : leur serveur "
             "refuse tout mot de passe.",
    )
    bf_email_oauth_microsoft_client_secret = fields.Char(
        string="Microsoft : secret d'application",
        config_parameter="bf_email.oauth_microsoft_client_secret",
    )
    bf_email_oauth_google_client_id = fields.Char(
        string="Google : identifiant d'application",
        config_parameter="bf_email.oauth_google_client_id",
        help="Facultatif : chez Google, le mot de passe d'application "
             "fonctionne toujours. L'OAuth exige en plus une évaluation de "
             "sécurité CASA annuelle, parce que la portée mail.google.com "
             "est restreinte.",
    )
    bf_email_oauth_google_client_secret = fields.Char(
        string="Google : secret d'application",
        config_parameter="bf_email.oauth_google_client_secret",
    )
    # 🔴 Un `compute` non stocké reste VIDE dans cet écran. Le formulaire des
    # réglages travaille sur un enregistrement jamais créé : le client lit
    # `default_get`, qui ne déclenche aucun calcul. La valeur se lisait
    # parfaitement en `web_read` et ne s'affichait nulle part. Un `default`,
    # lui, passe par `default_get`.
    bf_email_oauth_redirect_uri = fields.Char(
        string="URL de retour à déclarer",
        readonly=True,
        default=lambda self: self.env["bf.email.oauth"]._uri_de_retour(),
        help="À coller telle quelle dans l'inscription d'application. Une "
             "URL de retour qui ne correspond pas au caractère près fait "
             "échouer le consentement avant même l'écran de connexion.",
    )

    def action_bf_email_refresh_imap_folders(self):
        """Relever tout de suite les dossiers de mes comptes IMAP.

        Un dossier créé dans le webmail n'apparaît ici qu'au prochain
        rafraîchissement du cache. Ce bouton n'attend pas.
        """
        self.ensure_one()
        accounts = self.env["bf.email"]._inbox_imap_accounts()
        total = sum(len(a._get_imap_folders(force=True)) for a in accounts)
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "type": "success",
                "title": _("Dossiers relevés"),
                "message": _(
                    "%(f)s dossier(s) sur %(a)s compte(s) IMAP.",
                    f=total, a=len(accounts),
                ),
                "sticky": False,
            },
        }
