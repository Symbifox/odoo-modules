"""Le composeur de courriel : identité d'expédition, groupes de destinataires,
abonnés retirables, brouillons et re-ciblage depuis la boîte.

Le Cc et le Cci ne sont PAS ici. Ils viennent du module OCA
``mail_composer_cc_bcc`` (AGPL-3), que ce module (BUSL) n'étend plus : le pont
``bf_email_management_cc_bcc`` le fait. Le cœur ne connaît que les champs que
``_bf_champs_destinataires`` lui nomme, « À » seul quand le pont manque.
"""

import json
import re

from dateutil.relativedelta import relativedelta
from lxml import html

from odoo import _, api, exceptions, fields, models

from .bf_recipient_group import PARAM_ENABLED

# Ce qui, dans un corps, annonce une pièce jointe. Volontairement court : un
# motif qui attrape « joint » tout seul se déclencherait sur « nous avons
# joint nos efforts », et un rappel qui crie pour rien s'apprend à ignorer.
_ANNONCE_PJ = re.compile(
    r"\b(ci[-\s]?joints?|ci[-\s]?jointes?|en\s+pi[eè]ce[s]?\s+jointe[s]?"
    r"|vous\s+joins|je\s+joins|veuillez\s+trouver\s+ci"
    r"|attached\s+(you|is|are|please)|please\s+find\s+attached"
    r"|see\s+attached|in\s+the\s+attachment)\b",
    re.IGNORECASE,
)


class MailComposeMessage(models.TransientModel):
    _name = "mail.compose.message"
    _inherit = ["mail.compose.message", "bf.chatter.target.mixin"]

    # Renseigné par ``bf.email.inbox_compose`` : c'est le seul marqueur qui
    # distingue « je compose depuis la boîte de réception » de n'importe quel
    # composeur de chatter de l'instance. Le champ cible n'est montré, et le
    # re-ciblage n'a lieu, que dans ce cas.
    bf_compose_shell_id = fields.Integer(
        string="Brouillon bf.email",
        default=lambda self: self.env.context.get(
            "bf_email_compose_shell_id", 0),
    )

    def _bf_retarget_to_chatter(self):
        """Repointer le composeur sur la fiche choisie, avant tout envoi.

        Le courriel composé depuis la boîte part d'une ligne ``bf.email`` qui
        se sert de fil à elle-même, faute de savoir où le classer. Quand
        l'usager désigne une fiche, autant poster directement sur son chatter :
        le message y naît au bon endroit, avec ses abonnés et son fil, plutôt
        que d'être déplacé après coup.

        ⚠️ ``subject``, ``body`` ET **les destinataires** sont des calculs
        stockés qui dépendent de ``model`` / ``res_ids``. Toucher à la cible
        **efface le corps** (``_compute_body`` remet False en l'absence de
        gabarit), réécrit l'objet, et — le plus coûteux —
        ``_compute_partner_ids`` repasse à ``False`` : sans gabarit ni parent,
        il ne recalcule pas les destinataires, **il les vide**. On les relit
        donc avant, et on les réécrit après : une écriture explicite sur un
        champ calculé le retire de la file de recalcul, ce qu'un simple
        `write` groupé ne garantit pas.

        🔴 Sans la reprise des destinataires, le courriel partait **à
        personne** : le message naissait bien sur la fiche choisie, visible
        dans le chatter comme n'importe quel envoi, mais sans un seul
        ``mail.notification``. Rien ne le signalait, ni à l'écran ni au
        journal. Relevé le 2026-08-31 : sept messages en trois mois, dont
        quatre vrais courriels — le plus récent demandait à quelqu'un s'il
        était toujours disponible pour une rencontre qui commençait.
        """
        for wizard in self:
            if not wizard.bf_compose_shell_id or not wizard.target_reference:
                continue
            target = wizard._get_chatter_target("write")
            if target._name == wizard.model and target.id in (
                    wizard._evaluate_res_ids() or []):
                continue
            keep = {
                "subject": wizard.subject,
                "body": wizard.body,
            }
            # « À », et le Cc / Cci quand le pont les apporte : tous sont des
            # calculs que le changement de cible remet à zéro.
            for champ in wizard._bf_champs_destinataires().values():
                keep[champ] = [(6, 0, wizard[champ].ids)]
            wizard.write({
                "model": target._name,
                "res_ids": repr([target.id]),
            })
            wizard.write(keep)

    # ------------------------------------------------------------------
    # Identité d'expédition
    # ------------------------------------------------------------------
    bf_identity_id = fields.Many2one(
        "bf.email.identity",
        # « De » et non « Envoyer en tant que » : c'est le nom que la
        # personne cherche des yeux, et Odoo cache son propre `email_from` en
        # mode commentaire, donc la place est libre.
        string="De",
        domain="[('id', 'in', bf_identity_allowed_ids)]",
        help="L'adresse qui apparaîtra dans le « De ». Seules vos identités "
             "vérifiées sont proposées.",
    )
    bf_identity_allowed_ids = fields.Many2many(
        "bf.email.identity",
        compute="_compute_bf_identity_allowed_ids",
        string="Identités disponibles",
    )
    # ⚠️ L'évaluateur Python du client web ne connaît pas ``len``. Une vue qui
    # écrit ``len(bf_identity_allowed_ids) < 2`` lève un EvalError et le
    # composeur ne s'affiche plus du tout — la boîte de dialogue meurt au
    # rendu, sur toute l'instance. Le compte doit donc arriver côté client
    # comme un entier déjà calculé, qu'une simple comparaison suffit à lire.
    bf_identity_count = fields.Integer(
        compute="_compute_bf_identity_allowed_ids",
        string="Nombre d'identités disponibles",
    )
    # ⚠️ `depends_context` NE SUFFIT PAS, et le défaut est silencieux.
    # Un calcul sans AUCUNE dépendance de champ n'est jamais déclenché pendant
    # un `onchange` : le client reçoit la valeur par défaut, zéro. La condition
    # `invisible="bf_identity_count < 2"` était donc vraie à l'ouverture du
    # composeur, et le sélecteur « Envoyer en tant que » restait invisible pour
    # tout le monde, depuis qu'il existe. Rien ne se voyait côté serveur : une
    # lecture directe et un `new()` rendent le bon compte, seul le chemin
    # `onchange` mentait. Mesuré le 2026-09-03 : lecture 3, onchange 0.
    # `composition_mode` est le porteur choisi parce qu'il est toujours dans la
    # vue et toujours renseigné ; la valeur ne dépend pas de lui, c'est
    # l'accroche qui fait courir le calcul.
    @api.depends("composition_mode")
    @api.depends_context("uid")
    def _compute_bf_identity_allowed_ids(self):
        usable = self.env["bf.email.identity"]._usable_for(self.env.user)
        count = len(usable)
        for composer in self:
            composer.bf_identity_allowed_ids = usable
            composer.bf_identity_count = count

    # ------------------------------------------------------------------
    # Aperçu de la signature
    # ------------------------------------------------------------------
    bf_signature_preview = fields.Html(
        string="Signature",
        compute="_compute_bf_signature_preview",
        sanitize=False,
        readonly=True,
        help="Ce qui sera ajouté au bas du courriel à l'envoi. En lecture "
             "seule : la signature n'entre pas dans le corps, sinon le "
             "destinataire en recevrait deux.",
    )

    @api.depends("bf_identity_id", "email_add_signature", "template_id")
    @api.depends_context("uid")
    def _compute_bf_signature_preview(self):
        """Montrer la signature que l'envoi posera — sans l'écrire dans le corps.

        Le composeur s'ouvre nu depuis la 18.0.11.9.0, et c'est voulu : la
        signature est ajoutée une seule fois au rendu du courriel. Restait
        qu'à l'écran plus rien ne disait qu'elle partirait. Ce champ le dit,
        en rejouant la MÊME résolution que
        ``mail_thread._notify_by_email_prepare_rendering_context`` :

        1. rien du tout quand ``email_add_signature`` est faux — c'est le cas
           dès qu'un gabarit est choisi, Odoo coupe alors la signature ;
        2. la signature de l'identité d'expédition si elle en a une ;
        3. sinon celle de la personne (déjà rendue aux couleurs de sa société
           par ``bf_multi_company_email``) ;
        4. en dernier ressort le repli de société, quand rien d'autre n'existe.

        ⚠️ Un aperçu qui mentirait serait pire que pas d'aperçu : toute
        divergence avec l'ordre ci-dessus est un défaut, pas un détail
        cosmétique.
        """
        # En mode « brouillon » la signature est DANS le corps, sous les yeux :
        # un aperçu la montrerait deux fois à l'écran.
        if self.env["bf.email"]._signature_placement() == "brouillon":
            for composer in self:
                composer.bf_signature_preview = False
            return
        Identity = (self.env["bf.email.identity"]
                    if "bf.email.identity" in self.env else None)
        company = self.env.company
        repli = ""
        if "brand_email_signature_default" in company._fields:
            repli = company.sudo().brand_email_signature_default or ""
        for composer in self:
            signature = ""
            if composer.email_add_signature:
                identity = composer.bf_identity_id
                if not identity and Identity is not None:
                    identity = Identity.sudo()._for_sender(
                        composer.email_from, self.env.user)
                # Même cascade que le brouillon et que l'envoi : identité,
                # puis société du compte de l'identité, puis la signature de
                # la société principale.
                signature = self.env["bf.email"]._signature_for_identity(
                    identity)
            if not (signature or "").strip():
                signature = repli
            composer.bf_signature_preview = signature or False

    @api.onchange("bf_identity_id")
    def _onchange_bf_identity_id(self):
        """Suivre l'identité choisie : le « De », et la signature du corps.

        ⚠️ **L'hypothèse d'hier n'est plus vraie.** Ce raccord avait été retiré
        en 18.0.11.9.0, quand le composeur s'ouvrait nu : la signature n'entrait
        pas dans le corps, elle était posée à l'envoi, donc rien n'était à
        échanger ici. La 18.0.11.13.0 l'a **remise dans le brouillon** et ce
        raccord n'a jamais été rétabli : depuis, changer d'adresse changeait le
        « De » et laissait la signature de l'adresse précédente juste en
        dessous.

        La substitution d'alors était dite fragile parce qu'elle cherchait dans
        un corps **assaini** le bloc exact qu'elle avait posé **non assaini**.
        Celle-ci ne compare plus des chaînes : elle localise le bloc par sa
        **classe** et ne remplace que du texte à texte.
        """
        if not self.bf_identity_id:
            return
        self.email_from = self.bf_identity_id.email_formatted
        self._bf_swap_body_signature()

    @staticmethod
    def _bf_signature_text(el):
        """Le texte d'un bloc, espaces normalisés — insensible à l'assainissement."""
        return " ".join((el.text_content() or "").split())

    def _bf_swap_body_signature(self):
        """Remplacer le bloc signature du corps par celui de l'identité choisie.

        Ne fait rien, et c'est voulu, dans trois cas :

        - la signature ne vit pas dans le corps (réglage « à l'envoi ») ;
        - le corps ne porte pas le marqueur, ou en porte plusieurs — on ne
          devine pas lequel est le bon ;
        - le texte du bloc ne correspond à la signature d'**aucune** des
          identités de la personne, ce qui veut dire qu'elle l'a modifié. Un
          échange silencieux effacerait alors son travail : mieux vaut laisser
          une signature à corriger à la main qu'en emporter une réécrite.
        """
        self.ensure_one()
        Bf = self.env["bf.email"]
        if Bf._signature_placement() != "brouillon":
            return
        corps = self.body or ""
        if Bf.SIGNATURE_MARKER not in corps:
            return
        try:
            racine = html.fragment_fromstring(corps, create_parent="div")
        except Exception:  # pragma: no cover - corps illisible, on s'abstient
            return
        blocs = racine.find_class(Bf.SIGNATURE_MARKER)
        if len(blocs) != 1:
            return
        bloc = blocs[0]

        connus = set()
        for ident in self.bf_identity_allowed_ids | self.bf_identity_id:
            brut = Bf._compose_signature_block_for_user(identity=ident)
            if not brut:
                continue
            try:
                connus.add(self._bf_signature_text(
                    html.fragment_fromstring(brut, create_parent="div")))
            except Exception:  # pragma: no cover
                continue
        # La signature de la personne, sans identité : c'est celle qu'un
        # composeur ouvert avant tout choix a pu poser.
        brut_defaut = Bf._compose_signature_block_for_user()
        if brut_defaut:
            try:
                connus.add(self._bf_signature_text(
                    html.fragment_fromstring(brut_defaut, create_parent="div")))
            except Exception:  # pragma: no cover
                pass
        if self._bf_signature_text(bloc) not in connus:
            return

        neuf_brut = Bf._compose_signature_block_for_user(
            identity=self.bf_identity_id)
        parent = bloc.getparent()
        if not neuf_brut:
            parent.remove(bloc)
        else:
            neuf = html.fragment_fromstring(neuf_brut)
            parent.replace(bloc, neuf)
        self.body = "".join(
            [racine.text or ""]
            + [html.tostring(enfant, encoding="unicode") for enfant in racine]
        )

    def _prepare_mail_values(self, res_ids):
        """Faire descendre l'identité jusqu'au message, après la fusion.

        ⚠️ Le raccord ne peut PAS être ``_prepare_mail_values_static``.
        ``_prepare_mail_values`` construit ``dict(base_values, **additional)``,
        et pour le mode « commentaire » ``additional`` vient de
        ``_prepare_mail_values_rendered``, qui pose son propre ``email_from``
        (le champ du composeur). Un ``email_from`` déposé côté statique est
        donc **écrasé sans un mot** : le courriel repart sous l'adresse du
        compte Odoo et rien ne le signale. Mesuré sur banc avant de le
        corriger.

        On stampe donc après la fusion, ce qui couvre du même geste le chemin
        commentaire, le rendu et le publipostage.

        Uniquement si une identité a été **explicitement** choisie : imposer un
        ``email_from`` partout changerait le « De » de tous les composeurs de
        l'instance, y compris ceux qui postent au nom d'un autre auteur.
        ``_message_compute_author`` retourne ``author_id`` et ``email_from``
        inchangés dès que les deux sont fournis, donc un défaut mal calculé
        s'imposerait en silence.
        """
        values_all = super()._prepare_mail_values(res_ids)
        # 🔴 Un envoi PROGRAMMÉ ne garde de son composeur que ces valeurs, en
        # JSON (``notification_parameters``) : le contexte, lui, meurt avec
        # l'assistant. La portée « destinataires saisis seulement » du
        # téléphone doit donc y être écrite, sinon le cron la perd et notifie
        # les abonnés de la fiche, portail compris (S-M6,). Seulement en
        # programmant : à l'envoi immédiat, le contexte suffit.
        scope = self.env.context.get("bf_notify_explicit_only")
        if scope and self.env.context.get("bf_scheduling"):
            for values in values_all.values():
                values["bf_notify_explicit_only"] = list(scope)
        # Même raison pour le retrait d'abonnés du poste : programmer
        # tue le contexte, et le cron reposterait aux abonnés qu'on venait de
        # retirer. Ici le composeur vit encore, donc on relit la liste.
        if self.env.context.get("bf_scheduling"):
            garde = self._bf_garde_abonnes()
            if garde:
                for values in values_all.values():
                    values["bf_abonnes_retires"] = garde["bf_abonnes_retires"]
        # Une réponse garde le fil du courriel qu'elle cite. Le champ
        # descend jusqu'au `mail.message` à l'envoi immédiat, et dort dans le
        # JSON d'un envoi programmé ou d'un brouillon, dont la liste blanche le
        # relit au moment de poster.
        chaine = self._bf_chaine_de_reponse()
        if chaine:
            for values in values_all.values():
                values["bf_references_reponse"] = chaine
        identity = self.bf_identity_id
        if not identity:
            return values_all
        for values in values_all.values():
            values["email_from"] = identity.email_formatted
            if identity.mail_server_id:
                values["mail_server_id"] = identity.mail_server_id.id
        return values_all

    # ------------------------------------------------------------------
    # Le courriel auquel on répond
    # ------------------------------------------------------------------
    bf_reponse_a_id = fields.Many2one(
        "bf.email",
        string="Répond au courriel",
        readonly=True,
        ondelete="set null",
        help="Posé par « Répondre » et « Répondre à tous » : la réponse part "
             "dans le fil de ce courriel (In-Reply-To, References).",
    )

    bf_reponse_a_message_id = fields.Many2one(
        "mail.message",
        string="Répond au message",
        readonly=True,
        ondelete="set null",
        help="Posé par « Répondre » du chatter (pont bf_email_management_cc_bcc) : "
             "la réponse part dans le fil de ce message.",
    )

    @api.model
    def default_get(self, fields_list):
        """Un courriel ou un message supprimé entre l'ouverture et l'envoi ne
        doit pas faire refuser l'envoi par une clé étrangère morte :
        la réponse part alors hors du fil, comme avant."""
        valeurs = super().default_get(fields_list)
        for champ, modele in (("bf_reponse_a_id", "bf.email"),
                              ("bf_reponse_a_message_id", "mail.message")):
            ident = valeurs.get(champ)
            if ident and not self.env[modele].sudo().browse(ident).exists():
                valeurs[champ] = False
        return valeurs

    def _bf_chaine_de_reponse(self):
        """Le fil du courriel ou du message répondu, ``""`` sinon.

        Rien pour une NOTE (elle ne répond à aucun courriel, et si elle notifie
        un collègue par courriel, ce n'est pas dans le fil du client), ni hors
        du mode commentaire.

        🔴 Lu SOUS l'usager qui compose : la garde de propriété de ``bf.email``
        décide. Un identifiant forcé vers le courriel d'un autre ne doit pas
        recopier ses Message-ID dans nos en-têtes.
        """
        self.ensure_one()
        if self.composition_mode != "comment" or self.subtype_is_log:
            return ""
        if self.bf_reponse_a_id:
            return self.bf_reponse_a_id._bf_chaine_lisible_par(self.env.user)
        if self.bf_reponse_a_message_id:
            return self.bf_reponse_a_message_id.with_user(
                self.env.user)._bf_chaine_de_reponse()
        return ""

    bf_attachment_hint = fields.Char(
        string="Rappel",
        compute="_compute_bf_attachment_hint",
        help="« Ci-joint » écrit dans le corps, aucune pièce jointe posée. "
             "Un avertissement, jamais un refus : on transfère parfois un "
             "message qui, lui, en portait une.",
    )

    @api.depends("body", "subject", "attachment_ids")
    def _compute_bf_attachment_hint(self):
        """Le rappel de pièce jointe oubliée.

        Mesuré sur les aperçus des 3 746 envois de `une base réelle` : 107
        annoncent une pièce jointe et **7 n'en portent aucune**. La mesure
        sous-estime, elle ne lit que 300 caractères.
        """
        for composer in self:
            if composer.attachment_ids:
                composer.bf_attachment_hint = False
                continue
            texte = "%s %s" % (composer.subject or "", composer.body or "")
            texte = html.fromstring(texte).text_content() if "<" in texte else texte
            composer.bf_attachment_hint = (
                _("Le message annonce une pièce jointe et n'en porte aucune.")
                if _ANNONCE_PJ.search(texte or "") else False
            )

    def _action_send_mail(self, auto_commit=False):
        self._bf_refuser_si_oca_sans_pont()
        self._bf_check_identity()
        # ⚠️ AVANT le re-ciblage : celui-ci relit et réécrit les destinataires,
        # et une fiche-groupe qui lui échapperait partirait telle quelle, sans
        # adresse, donc à personne. Le dépliage applique aussi le plafond, la
        # seule barrière contre l'envoi de masse involontaire.
        self._bf_expand_recipient_groups()
        self._bf_retarget_to_chatter()
        # ⚠️ APRÈS le re-ciblage, jamais avant : celui-ci change la fiche visée,
        # et la garde nomme cette fiche. Posée trop tôt, elle désignerait
        # l'ancienne et ne filtrerait rien, un retrait qui s'écrit comme un
        # succès.
        self._bf_verser_les_abonnes_ajoutes()
        garde = self._bf_garde_abonnes()
        composeur = self.with_context(**garde) if garde else self
        resultat = super(MailComposeMessage, composeur)._action_send_mail(
            auto_commit=auto_commit)
        self._bf_handle_source_row()
        return resultat

    def _bf_handle_source_row(self):
        """« Envoyer et classer » : la ligne d'origine sort de la boîte.

        Le contexte est posé par le bouton « Répondre et classer » de la boîte,
        et par personne d'autre : un composeur ordinaire ne doit rien traiter
        derrière le dos de qui écrit. Équivalent du « Send & Archive » de
        Gmail, à ceci près que chez nous « classer » veut dire sortir de la
        boîte sans rien marquer comme lu.
        """
        ids = self.env.context.get("bf_handle_source_ids")
        if not ids:
            return
        lignes = self.env["bf.email"].browse(
            [int(i) for i in ids]).exists()
        lignes = lignes._filtered_access("write")
        if lignes:
            lignes.action_archive()

    def _bf_check_identity(self):
        """Une identité qu'on n'a pas le droit de porter ne part pas.

        Le domaine du champ borne déjà la liste dans l'écran, mais un appel
        RPC ne passe pas par l'écran. La garde est ici, sous l'envoi mais
        avant lui — au-delà, le ``mail.mail`` existe et un rollback ne
        rappelle pas un courriel.
        """
        for composer in self.filtered("bf_identity_id"):
            identity = composer.bf_identity_id.sudo()
            if identity.user_id != self.env.user:
                raise exceptions.UserError(_(
                    "« %s » n'est pas une de vos identités d'expédition.",
                    identity.display_name))
            if not identity.verified or not identity.active:
                raise exceptions.UserError(_(
                    "« %s » n'est pas vérifiée : un administrateur courriel "
                    "doit l'autoriser avant qu'elle puisse servir.",
                    identity.display_name))

    def action_schedule_message(self, scheduled_date=False):
        # Le report lit lui aussi `model` / `res_ids` pour bâtir la
        # mail.scheduled.message : sans ce crochet, un envoi programmé
        # atterrirait sur le brouillon et non sur la fiche choisie.
        # Et le dépliage doit avoir lieu MAINTENANT : la programmation fige les
        # destinataires, un groupe non déplié partirait vide dans trois jours.
        self._bf_refuser_si_oca_sans_pont()
        self._bf_expand_recipient_groups()
        self._bf_retarget_to_chatter()
        self._bf_verser_les_abonnes_ajoutes()
        return super(MailComposeMessage, self.with_context(
            bf_scheduling=True)).action_schedule_message(
                scheduled_date=scheduled_date)

    # ------------------------------------------------------------------
    # « Enregistrer comme brouillon »
    # ------------------------------------------------------------------
    # Années d'avance de la sentinelle. Le noyau EXIGE une date d'envoi et la
    # refuse dans le passé : un brouillon doit donc en porter une. On la met
    # assez loin pour qu'aucun cron ne la rattrape de notre vivant
    # professionnel — et `bf_is_draft` fait le vrai travail, la date n'est
    # qu'une formalité imposée par le schéma.
    _BF_DRAFT_SENTINEL_YEARS = 5

    def action_bf_save_as_draft(self):
        """Garder le courriel sans l'envoyer, et fermer le composeur.

        Il n'existait aucun « Enregistrer » : le composeur est un
        ``TransientModel``, le refermer perdait tout, et la seule façon de
        garder un texte était de le PROGRAMMER en saisissant une date lointaine
        à la main. Ce bouton fait ce geste-là en un clic.

        Le brouillon atterrit dans le dossier « Brouillons » de la boîte, d'où
        « Envoyer maintenant » le fait partir. Rien ne part d'ici.
        """
        self.ensure_one()
        # Même garde que l'envoi : une identité qu'on n'a pas le droit de
        # porter ne doit pas plus s'écrire dans un brouillon, sinon le refus
        # n'arrive qu'au moment de l'envoi, des jours plus tard.
        self._bf_check_identity()
        sentinelle = fields.Datetime.now() + relativedelta(
            years=self._BF_DRAFT_SENTINEL_YEARS)
        # ⚠️ `bf_save_as_draft` et non `default_bf_is_draft` : `create` du
        # noyau passe par `clean_context`, qui efface les clés `default_*`.
        return self.with_context(bf_save_as_draft=True).action_schedule_message(
            scheduled_date=sentinelle)

    # ==================================================================
    # Groupes de destinataires
    # ==================================================================
    # Le geste visé : taper « Équipe projet » dans « À » et voir les vingt
    # personnes apparaître, comme une liste de distribution Outlook. Trois
    # chemins mènent au même endroit, et c'est voulu :
    #
    #   1. l'onchange, pour que le dépliage se voie À L'ÉCRAN (on ne signe pas
    #      un envoi dont on ne connaît pas les destinataires) ;
    #   2. les calculs de `partner_ids` (et du Cc / Cci, dans le pont), parce qu'un
    #      gabarit choisi APRÈS le groupe les remet à zéro — le champ
    #      `bf_recipient_group_ids` n'est PAS calculé, il sert de mémoire ;
    #   3. l'envoi, dernier filet : un appel RPC ne passe ni par l'écran ni
    #      par l'onchange, et une fiche-groupe restée dans la liste écrirait
    #      à personne.
    @api.model
    def _bf_champs_destinataires(self):
        """{clé de ``bf.recipient.group.recipient_field`` : champ du composeur}.

        Le cœur ne connaît que le « À ». Le Cc et le Cci sont des champs de
        ``mail_composer_cc_bcc`` (AGPL-3) : le pont ``bf_email_management_cc_bcc``
        les ajoute ici, et c'est par cette table, jamais par leur nom, que le
        cœur les lit.
        """
        return {"to": "partner_ids"}

    @api.model
    def _bf_contexte_copies(self, cc_ids=(), bcc_ids=()):
        """Les défauts de Cc et de Cci à passer au composeur qu'on ouvre.

        Une liste vide compte aussi : elle fait taire le recalcul du module OCA,
        qui remettrait sinon la copie par défaut de la société. Sans le pont, il
        n'y a rien à passer, et une copie demandée est refusée.
        """
        ctx = {}
        champs = self._bf_champs_destinataires()
        for cle, ids in (("cc", cc_ids), ("bcc", bcc_ids)):
            ids = list(ids or [])
            if cle in champs:
                ctx["default_" + champs[cle]] = [(6, 0, ids)]
            elif ids:
                self._bf_refuser_copie_sans_pont(cle)
        return ctx

    @api.model
    def _bf_oca_cc_charge(self):
        """Le module OCA du Cc est-il chargé dans ce registre ?"""
        return "mail_composer_cc_bcc" in self.env.registry._init_modules

    def _bf_refuser_si_oca_sans_pont(self):
        """🔴 Refuser tout envoi quand le Cc de l'OCA est là et le pont non.

        L'état arrive si le pont est désinstallé, ou si le cœur est monté sans
        lui. La vue de ``mail_composer_cc_bcc`` offre encore le Cc et le Cci,
        mais leurs correctifs vivent dans le pont : l'adresse cachée repartirait
        dans chaque copie, un Cc saisi serait effacé au re-ciblage, un
        groupe versé en copie partirait à personne. On ne nomme que le MODULE,
        jamais son code.
        """
        if self._bf_oca_cc_charge() \
                and "cc" not in self._bf_champs_destinataires():
            raise exceptions.UserError(_(
                "Le module de copie conforme et cachée est installé sans son "
                "raccord à la Gestion des courriels : rien ne part, pour ne "
                "perdre ni exposer aucune copie. Un administrateur installe "
                "« Gestion des courriels : copie conforme et cachée » "
                "(bf_email_management_cc_bcc)."))

    def _bf_destinataires_saisis(self):
        """Tous les destinataires saisis du composeur : « À », Cc et Cci."""
        self.ensure_one()
        saisis = self.env["res.partner"]
        for champ in self._bf_champs_destinataires().values():
            saisis |= self[champ]
        return saisis

    def _bf_refuser_copie_sans_pont(self, cle):
        """🔴 Une copie demandée sans le pont est refusée, jamais perdue.

        Sans ``bf_email_management_cc_bcc``, le composeur n'a ni Cc ni Cci. Les
        verser en silence ailleurs, ou les laisser tomber, ferait partir un
        courriel à moins de gens que ce qui a été demandé, et rien ne le dirait.
        """
        raise exceptions.UserError(_(
            "La copie %(type)s n'est pas installée sur cette instance : le "
            "courriel ne part pas sans elle. Un administrateur installe le "
            "module « Gestion des courriels : copie conforme et cachée » "
            "(bf_email_management_cc_bcc).",
            type={"cc": _("conforme (Cc)"), "bcc": _("cachée (Cci)")}.get(cle, cle)))

    bf_recipient_group_ids = fields.Many2many(
        "bf.recipient.group",
        "bf_compose_recipient_group_rel", "wizard_id", "group_id",
        string="Groupes de destinataires",
    )
    # ⚠️ Ancré sur `composition_mode` et non sur le seul `depends_context` :
    # un calcul sans AUCUNE dépendance de champ n'est jamais déclenché pendant
    # un `onchange`, le client reçoit le défaut (faux) et la ligne reste
    # cachée pour tout le monde. C'est exactement ce qui est arrivé au
    # sélecteur « De » en 11.18.0.
    bf_recipient_groups_enabled = fields.Boolean(
        string="Groupes en service",
        compute="_compute_bf_recipient_groups_enabled",
    )

    @api.depends("composition_mode")
    def _compute_bf_recipient_groups_enabled(self):
        enabled = self.env["bf.recipient.group"]._groups_enabled()
        for composer in self:
            composer.bf_recipient_groups_enabled = enabled

    def _bf_expand_recipient_groups(self):
        """Remplacer les fiches-groupes par leurs membres. Plafond appliqué.

        Rend le nombre total de destinataires, pour que l'appelant puisse
        avertir quand la liste devient grande.

        ⚠️ Ne pas essayer de compter les AJOUTS pour ne prévenir qu'une fois :
        la première lecture de ``partner_ids`` déclenche son calcul, donc
        ``_bf_restore_groups``, donc le dépliage a DÉJÀ eu lieu quand on
        mesure. Le compte d'ajouts rend zéro et l'avertissement ne part
        jamais. Mesuré le 2026-09-03, deux tests rouges.
        """
        Group = self.env["bf.recipient.group"]
        total = 0
        for composer in self:
            if not Group._groups_enabled():
                # Fonction dormante : on ne déplie pas, et surtout on ne
                # laisse pas passer une fiche-groupe qui partirait sans
                # adresse. Le refus est explicite, il ne se devine pas.
                if composer.bf_recipient_group_ids or \
                        composer._bf_destinataires_saisis().filtered(
                            "bf_recipient_group_id"):
                    raise exceptions.UserError(_(
                        "Les groupes de destinataires ne sont pas encore en "
                        "service sur cette instance. Un administrateur les "
                        "active dans les paramètres système "
                        "(%s).", PARAM_ENABLED))
                continue
            champs = composer._bf_champs_destinataires()
            buckets = {key: composer[field] for key, field in champs.items()}
            groups = composer.bf_recipient_group_ids
            # Une fiche-groupe déposée dans « À », « Cc » ou « Cci » vaut
            # sélection du groupe : c'est le geste Outlook.
            for key, recs in list(buckets.items()):
                proxies = recs.filtered("bf_recipient_group_id")
                if proxies:
                    buckets[key] = recs - proxies
                    groups |= proxies.bf_recipient_group_id
            if not groups:
                continue
            if composer.composition_mode == "mass_mail":
                raise exceptions.UserError(_(
                    "Les groupes de destinataires ne servent pas à l'envoi de "
                    "masse : celui-ci écrit à chaque personne séparément et "
                    "n'a pas besoin d'eux. Passez par Marketing par courriel."))

            resolved = self.env["res.partner"].browse()
            for group in groups:
                if group.recipient_field not in buckets:
                    composer._bf_refuser_copie_sans_pont(group.recipient_field)
                members = group._resolve_partners()
                resolved |= members
                buckets[group.recipient_field] |= members
            # ⚠️ Le plafond vaut aussi pour l'UNION : trois groupes de
            # quarante passent chacun leur contrôle et font cent vingt
            # destinataires.
            maximum = Group._max_recipients()
            if len(resolved) > maximum:
                raise exceptions.UserError(_(
                    "Ces groupes désignent ensemble %(nb)s destinataires, "
                    "au-delà de la limite de %(max)s.",
                    nb=len(resolved), max=maximum))

            composer.bf_recipient_group_ids = groups
            for key, field in champs.items():
                if composer[field] != buckets[key]:
                    composer[field] = buckets[key]
            total = max(total, len(composer._bf_destinataires_saisis()))
        return total

    def _bf_restore_groups(self, keys):
        """Recoller les membres après un recalcul qui a vidé les destinataires.

        ⚠️ Appelé depuis un CALCUL : il ne doit rien lever. Un groupe devenu
        trop gros est laissé de côté ici, et c'est l'envoi qui refusera, avec
        son message. Taire l'erreur ne fait donc jamais partir un courriel.
        """
        if not self.env["bf.recipient.group"]._groups_enabled():
            return
        champs = self._bf_champs_destinataires()
        for composer in self:
            for group in composer.bf_recipient_group_ids:
                # Un groupe versé en Cc ou en Cci sans le pont : rien à recoller
                # ici, c'est l'envoi qui refusera (_bf_expand_recipient_groups).
                if group.recipient_field not in keys \
                        or group.recipient_field not in champs:
                    continue
                try:
                    members = group._resolve_partners()
                except (exceptions.UserError, exceptions.ValidationError):
                    continue
                field = champs[group.recipient_field]
                composer[field] |= members

    # Le pont ajoute le même raccord sur le Cc et le Cci.
    @api.onchange("bf_recipient_group_ids", "partner_ids")
    def _onchange_bf_recipient_groups(self):
        total = self._bf_expand_recipient_groups()
        seuil = self.env["bf.recipient.group"]._confirm_above()
        if self.bf_recipient_group_ids and total > seuil:
            # Pas une erreur : un avertissement, au moment où la liste vient
            # d'apparaître et où la corriger ne coûte rien. Le composeur envoie
            # UN courriel, où chaque destinataire lit l'adresse des autres.
            return {"warning": {
                "title": _("Beaucoup de destinataires"),
                "message": _(
                    "Ce courriel partira à %(nb)s personnes, et chacune verra "
                    "l'adresse de toutes les autres. Relisez la liste, ou "
                    "versez le groupe en Cci.", nb=total),
            }}

    @api.depends("composition_mode", "model", "parent_id", "res_domain",
                 "res_ids", "template_id")
    def _compute_partner_ids(self):
        super()._compute_partner_ids()
        self._bf_restore_groups(("to",))

    # ------------------------------------------------------------------
    # Les abonnés de la fiche, montrés et retirables avant l'envoi
    # ------------------------------------------------------------------
    # 🔴 Un message écrit depuis une fiche part aussi à ses abonnés, portail
    # compris, et ce n'est pas seulement une copie de plus : le composeur
    # regroupe tout le monde dans UN courriel, et chaque copie sort avec le
    # même « À ». Le fournisseur y lit l'adresse du client, et l'inverse.
    # Mesuré sur une base réelle, sur trois mois : 149 messages sur
    # 68 fiches ont envoyé une copie à un abonné non saisi, 144 avis à 35
    # personnes hors de l'organisation. Deux cas : une réponse adressée
    # à un fournisseur de délivrabilité, copiée à la cliente ; une réponse à un
    # prestataire sur un ticket, copiée au portail du client.
    #
    # Le téléphone, lui, coupe tout (``bf_notify_explicit_only``, S-M6 de
    # l'audit du 2026-09-08). Arbitrage de l'opérateur au questionnaire du
    # 2026-09-18 : au poste, les abonnés restent COCHÉS, ils reçoivent comme
    # avant, mais ils sont montrés en pastilles retirables, et ce qu'on retire
    # ne part pas.
    #
    # ⚠️ C'est une liste NOIRE, pas une liste blanche : on ne coupe que les
    # abonnés effectivement retirés à l'écran. Une liste blanche couperait par
    # accident quiconque s'abonne ENTRE l'ouverture du composeur et l'envoi, 
    # et un destinataire perdu s'écrit exactement comme un envoi réussi.
    bf_abonnes_ids = fields.Many2many(
        "res.partner",
        "bf_compose_abonne_rel", "wizard_id", "partner_id",
        string="Abonnés de la fiche",
        default=lambda self: self._bf_defaut_abonnes(),
        help="Les abonnés de la fiche qui recevront ce message en plus des "
             "destinataires saisis. Retirez-en un et il ne le recevra pas, "
             "il reste abonné à la fiche pour autant. Ajoutez quelqu'un et il "
             "devient destinataire, dans le « À » du courriel.",
    )
    # La même liste, telle qu'elle était à l'ouverture. C'est la différence
    # entre les deux qui fait le retrait ; sans elle, impossible de distinguer
    # « retiré » de « jamais proposé ».
    bf_abonnes_initiaux_ids = fields.Many2many(
        "res.partner",
        "bf_compose_abonne_initial_rel", "wizard_id", "partner_id",
        string="Abonnés à l'ouverture",
        default=lambda self: self._bf_defaut_abonnes(),
    )

    @api.model
    def _bf_defaut_abonnes(self):
        fiche = self._bf_fiche_visee()
        if not fiche:
            return [(6, 0, [])]
        return [(6, 0, self._bf_abonnes_notifiables(fiche).ids)]

    @api.model
    def _bf_fiche_visee(self):
        """La fiche unique que ce composeur vise, ou ``False``.

        ⚠️ ``default_res_ids`` voyage tantôt en liste, tantôt en chaîne JSON
        (le champ du noyau est un ``Text``) : le composeur plein écran du
        chatter pose la chaîne, ``bf.email._open_composer`` pose la liste.
        """
        ctx = self.env.context
        modele = ctx.get("default_model") or ctx.get("active_model")
        if not modele or modele not in self.env:
            return False
        brut = ctx.get("default_res_ids")
        if brut is None:
            brut = ctx.get("active_ids") or ctx.get("active_id")
        if isinstance(brut, str):
            try:
                brut = json.loads(brut)
            except (ValueError, TypeError):
                return False
        if isinstance(brut, int):
            brut = [brut]
        if not isinstance(brut, (list, tuple)) or len(brut) != 1:
            return False
        try:
            res_id = int(brut[0])
        except (TypeError, ValueError):
            return False
        fiche = self.env[modele].browse(res_id)
        if "message_follower_ids" not in fiche._fields:
            return False
        return fiche.exists() or False

    @api.model
    def _bf_abonnes_notifiables(self, fiche):
        """Les abonnés de ``fiche`` qui recevraient un COURRIEL de ce message.

        On reproduit le tri du noyau sans lui demander un message qui n'existe
        pas encore : les abonnés au sous-type « Discussion » (les autres ne
        sont pas notifiés d'un commentaire), qui ont une adresse, moins la
        personne qui écrit, qui ne s'écrit pas à elle-même, et moins les
        internes qui lisent leurs avis dans Odoo plutôt que par courriel.
        """
        Partner = self.env["res.partner"]
        if not fiche or "message_follower_ids" not in fiche._fields:
            return Partner
        sous_type = self.env.ref("mail.mt_comment", raise_if_not_found=False)
        abonnes = fiche.sudo().message_follower_ids
        if sous_type:
            abonnes = abonnes.filtered(lambda f: sous_type in f.subtype_ids)
        moi = self.env.user.partner_id
        retenus = Partner
        for partenaire in abonnes.partner_id.sudo():
            if partenaire == moi or not partenaire.email:
                continue
            internes = partenaire.user_ids.filtered(lambda u: not u.share)
            if internes and all(u.notification_type == "inbox"
                                for u in internes):
                continue
            retenus |= partenaire
        return retenus.with_env(self.env)

    @api.onchange("target_reference")
    def _onchange_bf_abonnes_de_la_cible(self):
        """Composer depuis la boîte : les abonnés arrivent avec la fiche.

        🔴 Le composeur de la boîte s'ouvre sur le brouillon ``bf.email``, pas
        sur une fiche : à l'ouverture il n'y a aucun abonné à montrer, et la
        cible est choisie APRÈS, dans « Classer dans ». Sans ce raccord, les
        pastilles restaient vides alors que la fiche choisie avait des abonnés,
        et ``_bf_retarget_to_chatter`` repointait ensuite le composeur sur
        elle, si bien que l'envoi partait à des gens que l'écran n'avait
        jamais nommés. La promesse « les abonnés sont montrés » ne tenait pas
        sur ce chemin-là.

        Les deux listes sont réécrites ensemble : recalculer les retenus sans
        les initiaux ferait lire un retrait là où il n'y a qu'un changement de
        fiche.
        """
        for composeur in self:
            if not composeur.bf_compose_shell_id:
                continue
            try:
                cible = composeur._get_chatter_target("read")
            except exceptions.UserError:
                # Cible vide, supprimée, sans chatter ou hors droits : c'est
                # l'état normal d'un champ en cours de saisie. On n'attrape
                # QUE celle-là, un `except Exception` avalerait aussi une
                # vraie erreur, et le composeur s'ouvrirait sans abonnés sans
                # que rien ne le dise.
                cible = False
            abonnes = self._bf_abonnes_notifiables(cible) if cible \
                else self.env["res.partner"]
            composeur.bf_abonnes_initiaux_ids = [(6, 0, abonnes.ids)]
            composeur.bf_abonnes_ids = [(6, 0, abonnes.ids)]

    def _bf_abonnes_retires(self):
        """Les abonnés retirés à l'écran, et eux seuls.

        Un abonné retiré puis saisi dans le « À », le Cc ou le Cci reste
        destinataire : le geste explicite gagne sur le retrait.
        """
        self.ensure_one()
        retires = self.bf_abonnes_initiaux_ids - self.bf_abonnes_ids
        return retires - self._bf_destinataires_saisis()

    def _bf_verser_les_abonnes_ajoutes(self):
        """Qui est ajouté aux pastilles devient un destinataire pour de vrai.

        🔴 Le champ est modifiable : rien n'empêche d'y déposer quelqu'un qui
        ne suit pas la fiche. Sans ce versement, l'ajout n'aurait AUCUN effet, 
        la garde ne sait que retirer, et l'écran promettrait un destinataire
        que le courriel n'aurait jamais. Un champ qui ment est pire qu'un champ
        absent : on ne relit pas ce qu'on croit avoir déjà fait.

        Versé dans le « À », donc visible dans l'en-tête du courriel, comme
        n'importe quelle personne à qui on écrit.
        """
        for composeur in self:
            ajoutes = (composeur.bf_abonnes_ids
                       - composeur.bf_abonnes_initiaux_ids
                       - composeur._bf_destinataires_saisis())
            if ajoutes:
                composeur.partner_ids = [(4, partenaire.id) for partenaire in ajoutes]

    def _bf_garde_abonnes(self):
        """Le contexte qui porte le retrait jusqu'à la notification.

        Rien à poser quand personne n'est retiré : la garde ne doit rien
        changer à un envoi où on n'a touché à rien.
        """
        if len(self) != 1 or self.composition_mode != "comment" \
                or self.subtype_is_log:
            return {}
        res_ids = self._evaluate_res_ids() or []
        if len(res_ids) != 1 or not self.model:
            return {}
        retires = self._bf_abonnes_retires()
        if not retires:
            return {}
        return {"bf_abonnes_retires": [self.model, res_ids[0], retires.ids]}
