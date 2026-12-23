"""Le chatter : la réponse citée de ``mail_quoted_reply`` et « Répondre à tous ».

Extrait de ``bf_email_management`` 18.0.11.77.5. ``reply_message`` et
``_prep_quoted_reply_body`` sont des méthodes du module OCA ``mail_quoted_reply``
(AGPL-3) : les surcharger, c'est l'étendre, d'où ce pont sous AGPL-3.
"""
from odoo import _, models

from odoo.addons.bf_email_management.models.bf_email import split_address_list
from odoo.addons.bf_email_management.models.subject_utils import (
    dedup_subject_prefix,
)


class MailMessage(models.Model):
    _inherit = "mail.message"

    def reply_message(self):
        """Collapse stacked Re: on the standard chatter quoted-reply button.

        ``mail_quoted_reply.reply_message`` sets ``default_subject`` to
        ``f"Re: {subject}"`` unconditionally, so replying to an already-"Re:"
        thread yields "Re: Re: …". Normalize it the same way bf.email's own
        reply flow does.
        """
        action = super().reply_message()
        ctx = dict(action.get("context") or {})
        if ctx.get("default_subject"):
            ctx["default_subject"] = dedup_subject_prefix(
                ctx["default_subject"], force="Re:"
            )
        # La réponse part dans le fil de CE message (In-Reply-To,
        # References), et non en nouvelle conversation chez le correspondant.
        # Le composeur de bf_email_management en tire la chaîne à l'envoi ;
        # une version plus ancienne, sans le champ, ignore la clé.
        ctx["default_bf_reponse_a_message_id"] = self.id
        action["context"] = ctx
        return action

    def _prep_quoted_reply_body(self):
        """La citation du module tiers, sa signature marquée ou retirée.

        ``mail_quoted_reply`` insère ``self.env.user.signature`` en clair
        au-dessus de la citation. Selon le réglage « Où vit la signature » :

        - en mode **brouillon**, on la garde et on l'enveloppe du marqueur,
          pour que l'envoi sache que le corps en porte déjà une ;
        - en mode **envoi**, on la retire : elle sera posée au rendu, et la
          laisser ici la ferait partir en double.

        On agit sur le rendu du tiers plutôt que d'en recopier le gabarit :
        la signature y est insérée telle quelle, donc retrouvable telle
        quelle, et la mise en page de la citation reste la sienne — une copie
        divergerait à sa prochaine mise à jour.
        """
        body = super()._prep_quoted_reply_body()
        signature = self.env.user.signature or ""
        # ⚠️ Sans cette garde, ``replace("", ...)`` s'insère entre chaque
        # caractère du corps.
        if not signature.strip() or signature not in body:
            return body
        BfEmail = self.env["bf.email"]
        if BfEmail._signature_placement() != "brouillon":
            return body.replace(signature, "", 1)
        marque = f'<div class="{BfEmail.SIGNATURE_MARKER}">{signature}</div>'
        return body.replace(signature, marque, 1)


    # ------------------------------------------------------------------
    # « Répondre à tous » depuis le chatter
    # ------------------------------------------------------------------
    def _bf_reply_all_addresses(self):
        """Retourne ``(direction, email_from, to_addrs, cc_addrs)``.

        🔴 **Le chatter d'Odoo ne garde pas les en-têtes ``To:`` et ``Cc:``
        d'un courriel entrant.** ``_message_route_process`` ne conserve que
        les ``partner_ids`` que ``_mail_find_partner_from_emails`` a su
        reconnaître, et il écarte les adresses de l'instance : un
        courriel adressé au seul catchall repart avec une liste vide. Mesuré
        le 2026-09-09 sur une base réelle : sur les 25 derniers messages
        de type ``email``, 19 n'avaient aucun ``To:`` et 23 aucun ``Cc:``.

        Trois sources, et on les **additionne** au lieu d'en élire une :

        1. **le miroir ``bf.email``** : la projection de la passerelle garde
           les en-têtes tels quels. Les 80 derniers messages de type ``email``
           en avaient un, tous ;
        2. **``mail.message.email_to`` / ``email_cc``** (ajoutés par
           ``mail_tracking``), remplis de façon irrégulière ;
        3. **``partner_ids`` et ``recipient_cc_ids``**, fidèles pour ce que
           NOUS avons envoyé, puisque c'est Odoo qui a composé la liste.

        ⚠️ Élire une seule source perd des gens, et le premier essai le
        faisait : le message 100564 d'une base réelle porte deux
        partenaires en ``recipient_cc_ids`` que son miroir, projeté depuis le
        chatter, ne connaît pas, parce que ``_prepare_email_vals`` ne lit pas ce
        champ. Préférer le miroir « parce qu'il a des en-têtes » supprimait
        donc deux destinataires sans rien dire. Le dédoublonnage se fait plus
        loin, par partenaire, ce qui rend l'union sans danger.

        Le miroir est cherché en ``sudo`` et sans filtre d'usager : ce qu'on y
        lit, ce sont les en-têtes d'un message que l'usager a déjà sous les
        yeux dans ce chatter, jamais l'état personnel d'une boîte.
        """
        self.ensure_one()
        BfEmail = self.env["bf.email"]

        mirror = BfEmail.browse()
        if self.message_id:
            mirror = BfEmail.sudo().with_context(active_test=False).search(
                [("message_id_header", "=", self.message_id)], order="id asc",
            ).filtered(lambda r: r.email_to or r.email_cc)[:1]

        # ⚠️ ``email_to`` / ``email_cc`` sur mail.message viennent de
        # ``mail_tracking`` (OCA), qui n'est PAS une dépendance de ce module :
        # ils existent sur certaines instances et manquent ailleurs. Y toucher sans garde
        # lève un AttributeError chez le locataire qui ne l'a pas. C'est une
        # base neuve, sans mail_tracking, qui l'a attrapé.
        to_addrs = (split_address_list(self.email_to)
                    if "email_to" in self._fields else [])
        cc_addrs = (split_address_list(self.email_cc)
                    if "email_cc" in self._fields else [])
        if mirror:
            to_addrs += split_address_list(mirror.email_to)
            cc_addrs += split_address_list(mirror.email_cc)
        to_addrs += [(p.name or "", p.email) for p in self.partner_ids if p.email]
        if "recipient_cc_ids" in self._fields:
            cc_addrs += [
                (p.name or "", p.email)
                for p in self.recipient_cc_ids if p.email
            ]

        direction = mirror.direction if mirror else BfEmail._detect_direction(self)
        email_from = self.email_from or (mirror.email_from if mirror else "") or ""
        return direction, email_from, to_addrs, cc_addrs

    def _bf_reply_all_recipients(self):
        """Retourne ``(to_ids, cc_ids)`` pour un « Répondre à tous ».

        Même partage que ``bf.email`` : « À » = qui a écrit (ou, sur un
        message sortant, qui on visait), « Cc » = tout le reste du fil, moins
        nos propres adresses et celles qui reviennent dans cet Odoo.
        """
        self.ensure_one()
        BfEmail = self.env["bf.email"]
        direction, email_from, to_addrs, cc_addrs = self._bf_reply_all_addresses()

        if direction == "in":
            to_source = split_address_list(email_from)
            rest = to_addrs + cc_addrs
        else:
            to_source = to_addrs
            rest = cc_addrs

        # 🔴 Deux ensembles, pas un. Celui du « À » n'écarte que nos propres
        # adresses et celles qui reviennent dans cet Odoo ; celui du « Cc » y
        # ajoute l'expéditeur, qu'on vient de mettre dans le « À ». Confondre
        # les deux vide la ligne « À » d'un entrant (l'expéditeur s'excluait
        # lui-même), et le repli sur l'auteur adressait alors OdooBot.
        exclude_to = BfEmail._bf_reply_exclusion_set()
        exclude_cc = set(exclude_to)
        for _display_name, bare in to_source:
            if bare:
                exclude_cc.add(bare.lower())

        to_ids = BfEmail._bf_partner_ids_from_addresses(to_source, exclude_to)
        # ⚠️ Le repli sur l'auteur ne vaut QUE pour un entrant. Sur un message
        # que nous avons envoyé, l'auteur c'est nous : le repli ouvrirait un
        # composeur adressé à soi-même, ce qui a l'air de marcher et ne
        # prévient personne.
        if not to_ids and direction == "in" and self.author_id.email:
            to_ids = [self.author_id.id]
        cc_ids = BfEmail._bf_partner_ids_from_addresses(
            rest, exclude_cc, skip_ids=to_ids,
        )
        return to_ids, cc_ids

    def action_bf_reply_all(self):
        """Bouton « Répondre à tous » du menu « … » du chatter.

        Le corps cité, l'objet dédoublonné et le traitement de la signature
        viennent de ``reply_message``, celui de ``mail_quoted_reply``, déjà
        rectifié plus haut dans ce fichier. Ce qui change ici, et seulement
        ça : la liste des destinataires.
        """
        self.ensure_one()
        self.check_access_rule("read")
        to_ids, cc_ids = self._bf_reply_all_recipients()
        # 🔴 Un composeur ouvert sans un seul destinataire part « à personne » :
        # le message naît bien dans le chatter, visible comme n'importe quel
        # envoi, sans un seul mail.notification. Le module a déjà payé ce
        # défaut une fois (voir _bf_retarget_to_chatter). On le dit tout haut
        # plutôt que d'ouvrir une fenêtre qui ment.
        if not to_ids and not cc_ids:
            return self._bf_chatter_notification(
                _("Personne à qui répondre"),
                _("Ce message ne porte aucun destinataire hors de l'instance. "
                  "Le bouton « Envoyer un message » du chatter écrit aux "
                  "abonnés de la fiche."),
                "warning",
            )
        action = self.reply_message()
        ctx = dict(action.get("context") or {})
        ctx["default_partner_ids"] = [(6, 0, to_ids)]
        ctx["default_partner_cc_ids"] = [(6, 0, cc_ids)]
        ctx["default_partner_bcc_ids"] = [(6, 0, [])]
        action["context"] = ctx
        return action
