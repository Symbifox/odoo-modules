"""Rattraper au routage les réponses qui visent la boîte plutôt qu'un dossier.

``bf.email`` hérite de ``mail.thread`` : la passerelle sait donc déposer un
message sur une rangée de la boîte, et elle le fait dès qu'un correspondant
répond à un envoi parti de la boîte avant que la rangée soit classée — son
Message-ID porte alors ``openerp-<id>-bf.email``. Le fil quitte le dossier, et
il n'y revient pas tout seul : chaque réponse suivante cite le même en-tête.

``bf.email._composer_target`` empêche les nouveaux cas. Cette garde-ci sert les
fils DÉJÀ partis : le Message-ID est chez le correspondant, on ne peut pas le
reprendre, mais on peut lire où la rangée visée est classée et y rediriger le
message. Une réécriture de route, pas un second envoi.
"""

import ast
import logging

from markupsafe import Markup

from odoo import api, models

from . import fil_de_reponse

_logger = logging.getLogger(__name__)


class MailThread(models.AbstractModel):
    _inherit = "mail.thread"

    # ------------------------------------------------------------------
    # Envois du téléphone : les destinataires saisis, et personne d'autre
    # ------------------------------------------------------------------
    def _get_notify_valid_parameters(self):
        """Déclarer la portée de la garde comme paramètre de notification.

        🔴 Le noyau refuse tout paramètre inconnu
        (``_raise_for_invalid_parameters``, appelé en tête de
        ``_notify_thread``) : sans cette déclaration, faire voyager la portée
        fait lever ``ValueError`` sur TOUT envoi gardé, y compris ceux qui
        marchaient avant. Mesuré au banc le 2026-09-15 : cinq essais en erreur.
        """
        return super()._get_notify_valid_parameters() | {
            "bf_notify_explicit_only", "bf_abonnes_retires"}

    # ------------------------------------------------------------------
    # Une réponse reste dans le fil du courriel qu'elle cite
    # ------------------------------------------------------------------
    def _get_message_create_valid_field_names(self):
        """``message_notify`` n'accepte que les champs de cette liste."""
        return super()._get_message_create_valid_field_names() | {
            "bf_references_reponse"}

    def _notify_by_email_get_base_mail_values(self, message, additional_values=None):
        """``In-Reply-To`` et ``References`` du courriel cité, quand l'envoi l'a retenu.

        🔴 Le noyau ne pose jamais d'``In-Reply-To``, et son ``References`` est
        fait des trois derniers messages publics de la FICHE. Une réponse postée
        sur la fiche d'un contact citait d'autres échanges du dossier, et Gmail
        l'ouvrait en nouvelle conversation.

        Le propre Message-ID du message reste en queue du ``References``, comme
        le fait le noyau : c'est le repli de la passerelle quand un serveur
        réécrit l'``In-Reply-To`` de la réponse qui nous reviendra.
        """
        valeurs = super()._notify_by_email_get_base_mail_values(
            message, additional_values=additional_values)
        chaine = fil_de_reponse.ids_surs(message.sudo().bf_references_reponse)
        if not chaine:
            return valeurs
        propre = fil_de_reponse.ids_surs(message.sudo().message_id)
        valeurs["references"] = " ".join(
            chaine + [m for m in propre[:1] if m not in chaine])
        entetes = {}
        if valeurs.get("headers"):
            try:
                entetes = ast.literal_eval(valeurs["headers"])
            except (ValueError, SyntaxError):
                entetes = None
            if not isinstance(entetes, dict):
                # Ne jamais jeter le Return-Path du noyau pour poser le nôtre.
                _logger.warning("En-têtes illisibles sur le message %s : "
                                "In-Reply-To non posé", message.id)
                return valeurs
        entetes["In-Reply-To"] = chaine[-1]
        valeurs["headers"] = repr(entetes)
        return valeurs

    def _notify_thread(self, message, msg_vals=False, **kwargs):
        """Faire suivre la portée de la garde jusqu'au RENVOI différé.

        🔴 Quand l'envoi est différé — ``mail_post_defer`` le fait par défaut
        sur tout ce qui ne force pas l'envoi — Odoo JETTE la liste de
        destinataires qu'on vient de filtrer : il ne garde que
        ``notification_parameters``, et le cron rappelle ``_notify_thread``
        depuis SON environnement, sans notre contexte et avec
        ``msg_vals=False``. La garde ressortait donc sans rien filtrer, et les
        abonnés recevaient trente secondes plus tard ce que l'envoi immédiat
        leur avait refusé. Mesuré au banc le 2026-09-15 : deux abonnés notifiés
        après le cron, zéro avant.

        Les ``kwargs``, eux, sont sérialisés avec la programmation et rendus au
        cron : la portée voyage là, et ``_notify_get_recipients`` la relit des
        deux côtés. Les deux chemins du téléphone forcent l'envoi aujourd'hui
        (le composeur pose ``force_send`` en fiche unique), donc rien ne change
        pour eux — c'est la garantie qui devient inconditionnelle.
        """
        scope = self.env.context.get("bf_notify_explicit_only")
        if scope and "bf_notify_explicit_only" not in kwargs:
            kwargs["bf_notify_explicit_only"] = list(scope)
        # Même voyage pour le retrait d'abonnés du poste : sans lui,
        # `mail_post_defer` rendrait trente secondes plus tard ce que l'envoi
        # venait de retirer.
        retrait = self.env.context.get("bf_abonnes_retires")
        if retrait and "bf_abonnes_retires" not in kwargs:
            kwargs["bf_abonnes_retires"] = list(retrait)
        return super()._notify_thread(message, msg_vals=msg_vals, **kwargs)

    def _notify_thread_by_inbox(self, message, recipients_data, msg_vals=False,
                                **kwargs):
        """Le courriel qu'on ne reçoit plus, rangé quand même.

        Ce point d'accroche est exactement le bon, et c'est ce qui fait la
        définition du lot : le noyau passe ici les destinataires dont l'avis
        reste **dans Odoo**, c'est-à-dire précisément ceux qui auraient reçu un
        courriel si leur préférence était « par courriel ». Le dépôt range donc
        ce qui ne part plus, et rien d'autre.

        ⚠️ On met en FILE, on ne dépose pas : un `APPEND` est un aller-retour
        réseau, et le faire ici ferait attendre l'auteur du message, voire
        échouer un commentaire au chatter si le serveur IMAP se tait.
        """
        res = super()._notify_thread_by_inbox(
            message, recipients_data, msg_vals=msg_vals, **kwargs)
        try:
            ids = [r["id"] for r in recipients_data
                   if r.get("notif") == "inbox" and not r.get("ushare")]
            if ids:
                self.env["bf.email.depot"]._bf_mettre_en_file(
                    message, self.env["res.partner"].browse(ids))
        except Exception as e:  # noqa: BLE001 - journalisé, jamais bloquant
            _logger.warning("Dépôt IMAP non mis en file : %s", e)
        return res

    def _notify_get_recipients(self, message, msg_vals, **kwargs):
        """Sous ``bf_notify_explicit_only``, ne garder que les destinataires
        EXPLICITES du message : ses ``partner_ids`` (le « À ») et le Cc / Cci
        du composeur.

        🔴 Posé par ``bf.email._mobile_post`` et ``bf.email.mobile_draft_send``,
        et par eux seuls. Une réponse, un brouillon ou
        un nouveau courriel écrit au téléphone sur une fiche partait aussi à
        ses abonnés, portail compris : le client qui suit une tâche recevait
        la réponse destinée à un fournisseur, et le fournisseur voyait
        l'adresse du client dans le « À », puisque le composeur (et le module
        OCA du Cc, quand il est là) regroupe tous les destinataires en un seul
        courriel. Le poste montre
        ces abonnés avant l'envoi ; le téléphone, non. Audit du 2026-09-08
        (S-M6).

        ⚠️ La portée nomme la fiche visée ``(modèle, id)`` : un autre
        message posté pendant l'envoi, ailleurs, garde ses destinataires.
        """
        recipients = super()._notify_get_recipients(message, msg_vals, **kwargs)
        explicit = self._bf_destinataires_explicites(message, msg_vals)
        scope = (self.env.context.get("bf_notify_explicit_only")
                 or kwargs.get("bf_notify_explicit_only"))
        if scope and self and len(self) == 1 \
                and (self._name, self.id) == tuple(scope):
            return [r for r in recipients if r.get("id") in explicit]
        # 🔴 Le retrait d'abonnés du poste vit DANS la même méthode, pas dans
        # une seconde surcharge : deux ``def`` du même nom dans une classe, et
        # Python garde la dernière sans un mot, la garde du téléphone
        # disparaîtrait, et rien ne le dirait.
        # Le ``- explicit`` n'est PAS la même garde que celle du composeur :
        # celui-ci a déjà purgé sa liste avant d'écrire la portée, si bien que
        # le retrait qui arrive ici ne contient jamais un destinataire saisi.
        # Mesuré par mutation le 2026-09-18 : retirer cette soustraction ne
        # fait tomber aucun essai passant par le composeur. Elle tient pour
        # tout AUTRE appelant, la portée est un simple contexte, n'importe
        # quel code peut la poser, et ``test_la_garde_posee_a_la_main_...``
        # est l'essai qui la mesure pour elle-même.
        retires = self._bf_abonnes_retires(**kwargs) - explicit
        if retires:
            return [r for r in recipients if r.get("id") not in retires]
        return recipients

    def _bf_destinataires_explicites(self, message, msg_vals):
        """Les destinataires SAISIS : le « À » du message.

        Le pont ``bf_email_management_cc_bcc`` y ajoute le Cc et le Cci, qui
        voyagent dans le contexte.
        """
        if msg_vals and "partner_ids" in msg_vals:
            return set(msg_vals.get("partner_ids") or [])
        return set(message.sudo().partner_ids.ids)

    def _bf_abonnes_retires(self, **kwargs):
        """Les abonnés que le composeur du poste a retirés pour CETTE fiche.

        La garde voyage en trois morceaux, modèle, identifiant, abonnés, et
        elle passe par le JSON de ``notification_parameters`` quand l'envoi est
        programmé : le tuple en ressort en liste, d'où la normalisation.

        ⚠️ La fiche est nommée pour que le retrait ne déborde pas. Sans elle,
        un message posté ailleurs pendant l'envoi, un journal d'activité, une
        note automatique, perdrait les mêmes destinataires.
        """
        brut = (self.env.context.get("bf_abonnes_retires")
                or kwargs.get("bf_abonnes_retires"))
        if not brut or len(brut) != 3 or not self or len(self) != 1:
            return set()
        modele, res_id, ids = brut
        try:
            if (self._name, self.id) != (modele, int(res_id)):
                return set()
        except (TypeError, ValueError):
            return set()
        return {int(i) for i in (ids or [])}



    # ------------------------------------------------------------------
    # Signature : posée ici, jamais dans le corps
    # ------------------------------------------------------------------
    def _notify_by_email_prepare_rendering_context(
            self, message, msg_vals=False, model_description=False,
            force_email_company=False, force_email_lang=False):
        """Signer de l'identité qui expédie, quand elle a sa propre signature.

        Odoo signe de ``res.users.signature`` : une personne, une signature.
        Ce module lui donne plusieurs adresses d'envoi vérifiées, chacune
        pouvant porter la sienne. L'identité est résolue par l'adresse du
        « De » du message — le composeur, transitoire, n'existe plus à
        l'instant du rendu, et le « De » est de toute façon ce que le
        destinataire lit.

        ⚠️ C'est aussi ici que se décide s'il faut en poser une : quand le
        corps en porte DÉJÀ une — mode « brouillon », le défaut — le marqueur
        ``data-bf-signature`` le dit, et le gabarit n'en ajoute pas une
        seconde. C'est la seule garde qui tienne quel que soit le chemin
        d'envoi ; sans elle le destinataire en reçoit deux.

        On ne touche à rien quand l'identité n'a pas de signature propre : la
        valeur calculée plus haut reste, y compris celle que
        ``bf_multi_company_email`` substitue quand le message parle pour une
        autre société que celle de son auteur.
        """
        values = super()._notify_by_email_prepare_rendering_context(
            message,
            msg_vals=msg_vals,
            model_description=model_description,
            force_email_company=force_email_company,
            force_email_lang=force_email_lang,
        )
        if not values.get("email_add_signature"):
            return values
        # Le corps porte déjà sa signature : ne pas en ajouter une deuxième.
        corps = (msg_vals or {}).get("body") or message.body or ""
        if self.env["bf.email"].SIGNATURE_MARKER in corps:
            values["email_add_signature"] = False
            return values
        author_user = values.get("author_user")
        if not author_user or author_user.share:
            return values
        email_from = (msg_vals or {}).get("email_from") or message.email_from
        identity = self.env["bf.email.identity"].sudo()._for_sender(
            email_from, author_user)
        if not identity:
            return values
        # Même cascade que le brouillon et que l'aperçu du composeur : la
        # signature de l'identité, puis celle de la société de son COMPTE,
        # puis rien (Odoo pose alors `res.users.signature`). Sans le deuxième
        # temps, une identité d'une autre société sans signature propre
        # repartait signée de la société principale de la personne.
        signature = self.env["bf.email"].with_user(
            author_user)._signature_for_identity(identity)
        if (signature or "").strip():
            values["signature"] = signature
        return values

    # Ce qui ouvre une citation, dans les trois chemins du module : la réponse
    # depuis la boîte et le bouton Répondre du chatter posent un
    # ``<blockquote>``, le transfert pose son entête « Forwarded message ».
    # ⚠️ Pas ``data-o-mail-quote`` : cet attribut décore aussi les signatures
    # elles-mêmes, l'ancre tomberait n'importe où.
    _BF_QUOTE_MARKERS = ("<blockquote", "---------- forwarded message")

    def _bf_quote_offset(self, body):
        """Où commence la citation dans ce corps, -1 s'il n'y en a pas.

        La PREMIÈRE occurrence, donc la citation la plus externe : dans un fil
        qui s'empile, la signature doit passer au-dessus de tout le bloc cité,
        pas se glisser entre deux niveaux.
        """
        minuscule = (body or "").lower()
        positions = [p for p in (minuscule.find(m) for m in self._BF_QUOTE_MARKERS) if p >= 0]
        return min(positions) if positions else -1

    # ------------------------------------------------------------------
    # Courriel rédigé : sans habillage pour l'externe
    # ------------------------------------------------------------------
    _BF_LAYOUT_REDIGE = "bf_email_management.mail_layout_redige"
    _BF_PARAM_REDIGE = "bf_email.courriel_redige_sans_habillage"

    def _bf_courriel_redige(self, message, recipients_group, msg_vals=False,
                            render_values=None):
        """Ce groupe reçoit-il un courriel RÉDIGÉ, à envoyer sans habillage ?

        Ce qu'une personne écrit dans le chatter part chez un client comme un
        courriel ordinaire, le corps et la signature ; l'habillage de la
        société (bandeau, logo, devise, pied) reste aux avis automatiques. Sans
        cela, un client recevait chaque réponse écrite à la main dans
        l'enveloppe des avis.

        Rédigé veut dire, tout ensemble :

        * aucune mise en page imposée. Les avis des modules, les gabarits et
          le billet de soutien en posent une (``bf_onboarding_base``,
          ``bluefox_branding``, ``bf_helpdesk`` qui substitue la sienne AVANT
          d'arriver ici) : ils gardent l'habillage. Sans mise en page, ce sont
          les messages tapés par une personne et les courriels entrants relayés
          aux correspondants en copie ;
        * sous-type Discussions, de type commentaire ou courriel : une note,
          un suivi de champ ou un avis système ne passe pas par ici ;
        * aucun suivi de valeurs à afficher ;
        * au moins un destinataire EXTERNE dans le groupe. Le cœur range les
          comptes internes dans le groupe « user », qui garde la mise en page
          d'Odoo et son bouton vers le dossier. Le composeur Cc/Cci
          (``mail_composer_cc_bcc``) fond tous les destinataires en UN seul
          courriel : un collègue en copie ne doit pas habiller ce que reçoit
          le client. Un ancien employé archivé compte
          comme externe, comme pour le cœur.

        Le paramètre ``bf_email.courriel_redige_sans_habillage`` à « 0 »
        rend l'habillage à tous, sans montée.

        ⚠️ ``msg_vals`` fourni fait foi pour la mise en page : le cœur n'y
        relit pas le message (il ne le fait que pour quelques clés comme le
        sous-type). Un ``msg_vals`` partiel sans mise en page conclurait donc
        « rédigé » sur le seul message_type/sous-type qu'il porte ; absent,
        on lit le message stocké (envoi différé de ``mail_post_defer``).
        """
        param = self.env["ir.config_parameter"].sudo().get_param(
            self._BF_PARAM_REDIGE, "1")
        if (param or "").strip() in ("0", "false", "False"):
            return False
        if msg_vals:
            layout = msg_vals.get("email_layout_xmlid")
            message_type = msg_vals.get("message_type")
            subtype_id = msg_vals.get("subtype_id")
        else:
            layout = message.email_layout_xmlid
            message_type = message.message_type
            subtype_id = message.subtype_id.id
        if layout:
            return False
        if message_type not in ("comment", "email"):
            return False
        if not subtype_id or subtype_id != self.env["ir.model.data"]._xmlid_to_res_id(
                "mail.mt_comment", raise_if_not_found=False):
            return False
        if (render_values or {}).get("tracking_values"):
            return False
        # Le cœur y met des id de partenaires ; un appelant qui rejoue le rendu
        # y met parfois les fiches de `_notify_get_recipients` (des dict).
        partner_ids = [
            r.get("id") if isinstance(r, dict) else r
            for r in ((recipients_group or {}).get("recipients") or [])
        ]
        partner_ids = [p for p in partner_ids if p]
        if not partner_ids:
            return False
        internes = self.env["res.users"].sudo().search([
            ("partner_id", "in", partner_ids),
            ("share", "=", False),
        ]).partner_id.ids
        return bool(set(partner_ids) - set(internes))

    def _notify_by_email_render_layout(self, message, recipients_group,
                                       msg_vals=False, render_values=None):
        """Poser la signature au-dessus de la citation, pas sous elle.

        Le gabarit d'Odoo rend ``message.body`` d'un bloc puis ajoute la
        signature dessous : dans une réponse, elle se retrouve **après** tout
        le fil cité. Avant que la signature quitte le corps, elle tombait au
        bon endroit parce qu'elle était écrite là — au prix du doublon que la
        18.0.11.9.0 a supprimé.

        On garde donc l'unicité et on récupère l'ordre de lecture : le gabarit
        n'ajoute rien, et la signature est insérée dans le rendu juste avant
        l'ouverture de la citation.

        ⚠️ Trois cas retombent volontairement sur le comportement d'Odoo, la
        signature en fin de courriel : pas de citation (un courriel neuf n'a
        rien au-dessus de quoi passer), une citation qui commence au tout
        début du corps (personne n'a écrit au-dessus), et un corps qui ne
        ressort pas tel quel du rendu. Ce dernier repli compte : perdre la
        signature parce qu'on n'a pas retrouvé son ancre serait pire que la
        poser trop bas.
        """
        if self._bf_courriel_redige(message, recipients_group, msg_vals, render_values):
            msg_vals = dict(msg_vals or {}, email_layout_xmlid=self._BF_LAYOUT_REDIGE)
        valeurs = dict(render_values or {})
        signature = valeurs.get("signature") or ""
        # 🔴 L'ancre se cherche dans le corps que le gabarit REND :
        # `message.body`, stocké donc nettoyé (le nettoyeur ajoute
        # `data-o-mail-quote` au <blockquote>). Le corps de `msg_vals` est
        # celui d'avant : sur un envoi immédiat (composeur, Cc/Cci), l'ancre
        # ne se retrouvait jamais et la signature tombait SOUS la citation,
        # habillage ou pas (mesuré).
        corps = message.body or (msg_vals or {}).get("body") or ""
        depart = self._bf_quote_offset(corps)
        if not (valeurs.get("email_add_signature") and signature.strip() and depart > 0):
            return super()._notify_by_email_render_layout(
                message, recipients_group, msg_vals=msg_vals,
                render_values=render_values)

        valeurs["email_add_signature"] = False
        rendu = super()._notify_by_email_render_layout(
            message, recipients_group, msg_vals=msg_vals, render_values=valeurs)
        rendu = Markup(rendu if isinstance(rendu, str) else (rendu or b"").decode())
        # ⚠️ ``Markup.replace`` échappe tout argument qui n'est pas déjà du
        # Markup : un bloc en ``str`` ressortait en clair dans le courriel,
        # `&lt;div style=…` au lieu de la signature. Les deux côtés doivent
        # donc être déclarés sûrs — ils le sont, c'est le HTML que le gabarit
        # aurait rendu tel quel.
        ancre = Markup(corps[depart:depart + 120])
        if ancre not in rendu:
            _logger.info(
                "bf_email_management: ancre de citation introuvable dans le "
                "rendu du message %s, signature laissée en fin de courriel",
                message.id)
            return super()._notify_by_email_render_layout(
                message, recipients_group, msg_vals=msg_vals,
                render_values=render_values)
        bloc = Markup('<div style="font-size: 13px;">%s</div>') % Markup(signature)
        return rendu.replace(ancre, bloc + ancre, 1)

    @api.model
    def message_route(self, message, message_dict, model=None,
                      thread_id=None, custom_values=None):
        routes = super().message_route(
            message, message_dict, model=model, thread_id=thread_id,
            custom_values=custom_values,
        )
        return [self._bf_email_redirect_route(route) for route in routes]

    @api.model
    def _bf_email_redirect_route(self, route):
        """Réécrire une route qui vise la boîte vers le dossier du fil.

        ``route`` est le 5-uplet d'Odoo ``(modèle, id, valeurs, usager,
        alias)``. Seuls les deux premiers changent : l'alias et les valeurs
        par défaut que la passerelle a choisis restent ceux qu'elle a choisis.
        """
        if not isinstance(route, (list, tuple)) or len(route) < 2:
            return route
        if route[0] != "bf.email" or not route[1]:
            return route
        row = self.env["bf.email"].sudo().browse(route[1]).exists()
        if not row:
            return route
        target = row._filing_target()
        if not target:
            return route
        _logger.info(
            "bf.email : message routé sur la rangée #%s redirigé vers %s/%s",
            row.id, target[0], target[1],
        )
        return (target[0], target[1]) + tuple(route[2:])
