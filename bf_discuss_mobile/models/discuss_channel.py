"""Les conversations entre collègues, vues de Symbifox Mobile.

Le message vit dans Discuss d'Odoo : cette couche ne stocke rien, elle lit et
écrit par les mêmes gestes que le client web (``channel_get``,
``create_group``, ``message_post``, ``_mark_as_read``, ``_message_reaction``).

Portée : les conversations directes (``chat``), de groupe (``group``) et les
canaux (``channel``, depuis 18.0.1.3.0) dont l'usager est MEMBRE. Un
canal dont il n'est pas membre n'est pas servi, et les fils (sous-canaux) non plus.
La LISTE ne montre les canaux qu'à une app qui les demande (``canaux=1``) : une app
plus ancienne les aurait comptés dans sa pastille et mêlés à ses tête-à-tête.
L'appartenance est vérifiée ici, à chaque geste, avant toute
lecture en ``sudo`` : c'est elle, et non une règle d'accès, qui borne ce que
l'app voit.

⚠️ Toutes les méthodes commencent par ``_`` : une méthode publique d'un modèle
est appelable par RPC, et ces lectures en ``sudo`` n'ont rien à y faire.

La poussée vers le téléphone passe par une file (``bf.discuss.mobile.push``)
et une tâche planifiée : jamais dans la requête de celui qui écrit (voir
``push_queue.py``).
"""

import logging
import unicodedata
from datetime import timedelta

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import html2plaintext, plaintext2html

_logger = logging.getLogger(__name__)

#: Les types de conversation servis : tête-à-tête, groupes et canaux.
TYPES = ("chat", "group", "channel")

#: Les types que montre la liste d'une app qui ne demande pas les canaux.
TYPES_ANCIENS = ("chat", "group")

#: Niveau de notification d'un canal quand ni le membre ni l'usager n'ont rien
#: réglé : celui d'Odoo (`res.users.settings.channel_notifications`, « Mentions
#: only if not specified »).
NIVEAU_CANAL_DEFAUT = "mentions"

#: Les types de message montrés : ce que des personnes ont écrit. Les avis
#: système (« X a rejoint ») restent au client web.
MESSAGE_TYPES = ("comment", "email")

BODY_MAX = 200

PIECE_EN_ATTENTE = "bf_discuss_mobile:pending"

PAGE_MAX = 100
PAGE_DEFAUT = 30

#: Un groupe créé depuis Mobile ne dépasse pas ça : au-delà, c'est un canal
#: (qui se crée au bureau), et chaque message y déclencherait une salve de poussées.
GROUPE_MAX = 50


def _repli(texte):
    """Pour comparer des noms : sans accents, sans casse, espaces réduites."""
    nfkd = unicodedata.normalize("NFKD", texte or "")
    return " ".join("".join(c for c in nfkd if not unicodedata.combining(c)).casefold().split())


def _dt(value):
    return fields.Datetime.to_string(value) if value else ""


class DiscussChannel(models.Model):
    _inherit = "discuss.channel"

    # ------------------------------------------------------------------
    # Appartenance
    # ------------------------------------------------------------------

    @api.model
    def _bf_mobile_member_of(self, channel_id):
        """Le membre de l'usager courant dans cette conversation, ou lève.

        Une conversation inexistante, archivée, fermée par une règle d'accès
        (groupe autorisé d'un canal, canal d'équipe) ou dont l'usager n'est pas
        membre donnent la MÊME erreur : l'app n'apprend rien de ce qui existe
        ailleurs.

        🔴 ``channel_id`` est en ``auto_join`` sur le membre : le domaine
        ``channel_id.…`` est une jointure SANS filtre d'archivage, d'où
        ``channel_id.active`` explicite. Et l'adhésion ne suffit pas : Odoo ne
        désinscrit pas d'un canal réservé à un groupe la personne qu'on retire du
        groupe ; la règle d'accès, elle, la ferme. On la demande à Odoo
        (``has_access``) plutôt que de la recopier.
        """
        try:
            channel_id = int(channel_id)
        except (TypeError, ValueError):
            raise UserError(_("Invalid conversation."))
        member = self.env["discuss.channel.member"].sudo().search([
            ("channel_id", "=", channel_id),
            ("partner_id", "=", self.env.user.partner_id.id),
            ("channel_id.channel_type", "in", TYPES),
            # Les fils d'un canal ne sont pas servis : ils suivent leur canal au
            # bureau, et l'app n'a pas d'écran pour eux.
            ("channel_id.parent_channel_id", "=", False),
            ("channel_id.active", "=", True),
        ], limit=1)
        if not member or not member.channel_id.with_user(self.env.user).has_access("read"):
            raise AccessError(_("You are not a member of this conversation."))
        return member

    @api.model
    def _bf_mobile_message_of(self, message_id):
        """Le message et le membre de l'usager dans sa conversation, ou lève."""
        try:
            message_id = int(message_id)
        except (TypeError, ValueError):
            raise UserError(_("Invalid message."))
        message = self.env["mail.message"].sudo().browse(message_id).exists()
        if not message or message.model != "discuss.channel":
            raise AccessError(_("You are not a member of this conversation."))
        return message, self._bf_mobile_member_of(message.res_id)

    # ------------------------------------------------------------------
    # Lecture
    # ------------------------------------------------------------------

    def _bf_mobile_title(self, partner):
        """Le nom qu'affiche la liste : l'autre personne pour un tête-à-tête."""
        self.ensure_one()
        if self.channel_type == "channel":
            # Sans charger les membres : un canal peut compter toute la maison.
            return self.name or ""
        autres = self.sudo().channel_member_ids.partner_id - partner
        if self.channel_type == "chat":
            return (autres[:1] or partner).name or ""
        if self.name:
            return self.name
        return ", ".join(p.name or "" for p in autres.sorted("name")) or partner.name or ""

    def _bf_mobile_last_message(self):
        self.ensure_one()
        return self.env["mail.message"].sudo().search([
            ("model", "=", "discuss.channel"),
            ("res_id", "=", self.id),
            ("message_type", "in", MESSAGE_TYPES),
        ], order="id desc", limit=1)

    @staticmethod
    def _bf_mobile_preview(message):
        texte = html2plaintext(message.body or "").strip() if message else ""
        if not texte and message and message.attachment_ids:
            texte = "📎 " + ", ".join(message.attachment_ids.mapped("name"))
        return texte[:BODY_MAX]

    def _bf_mobile_niveau(self, member, usager=None, sourdine_generale=True):
        """Ce qui sonne pour ce membre : « all », « mentions » ou « none ».

        La règle d'Odoo : le réglage du membre, sinon (canaux seulement) celui de
        l'usager, sinon « mentions » pour un canal et « all » ailleurs. La
        sourdine à durée (du membre ou de tout Discuss) vaut « none ».
        """
        self.ensure_one()
        now = fields.Datetime.now()
        if member.mute_until_dt and member.mute_until_dt > now:
            return "none"
        usager = usager or member.partner_id.user_ids.filtered(lambda u: not u.share)[:1]
        reglages = usager.res_users_settings_id if usager else False
        if sourdine_generale and reglages and reglages.mute_until_dt and reglages.mute_until_dt > now:
            return "none"
        niveau = member.custom_notifications
        if not niveau and self.channel_type == "channel":
            niveau = (reglages.channel_notifications if reglages else False) or NIVEAU_CANAL_DEFAUT
        niveau = niveau or "all"
        return "none" if niveau == "no_notif" else niveau

    def _bf_mobile_mentions(self, member):
        """Les messages non lus qui nomment la personne. ⚠️ Pas
        `message_needaction_counter` : dans un canal, une mention ne crée pas de
        notification « à traiter » (mesuré : 0 après une mention)."""
        self.ensure_one()
        return self.env["mail.message"].sudo().search_count([
            ("model", "=", "discuss.channel"),
            ("res_id", "=", self.id),
            ("message_type", "in", MESSAGE_TYPES),
            ("id", ">", member.seen_message_id.id or 0),
            ("partner_ids", "in", member.partner_id.ids),
        ])

    def _bf_mobile_card(self, member):
        """Une rangée de la liste des conversations."""
        self.ensure_one()
        partner = self.env.user.partner_id
        last = self._bf_mobile_last_message()
        membres = []
        seen = {}
        canal = self.channel_type == "channel"
        # Un canal peut compter toute la maison : ni la liste de ses membres (son
        # NOMBRE suffit à l'en-tête), ni leur « vu », qu'Odoo ne montre pas pour
        # un canal au bureau non plus.
        for m in (self.browse() if canal else self.sudo()).channel_member_ids:
            if not m.partner_id:
                continue
            usager = m.partner_id.user_ids.filtered(lambda u: not u.share)[:1]
            membres.append({
                "partner_id": m.partner_id.id,
                "user_id": usager.id or False,
                "name": m.partner_id.name or "",
                # Le fuseau sert l'heure locale du destinataire.
                "tz": m.partner_id.tz or "",
            })
            seen[str(m.partner_id.id)] = m.seen_message_id.id or 0
        # La sourdine de TOUT Discuss (« ne pas déranger ») coupe les poussées,
        # pas l'icône de chaque rangée : la liste montre le réglage de la conversation.
        niveau = self._bf_mobile_niveau(member, self.env.user, sourdine_generale=False)
        return {
            "id": self.id,
            "type": self.channel_type,
            "name": self._bf_mobile_title(partner),
            "members": membres,
            "member_count": self.sudo().member_count,
            # Ce qui sonne : « all », « mentions » ou « none ». La pastille de
            # l'app compte les non-lus si « all », les mentions si « mentions ».
            "notify": niveau,
            # Compté seulement là où il sonne (« mentions ») ; la requête passe par
            # le lien message-partenaire, bornée par les mentions de la personne.
            "mentions": self._bf_mobile_mentions(member) if niveau == "mentions" else 0,
            # « Vu par » : Odoo le tient pour chat et group seulement.
            "seen": seen,
            "unread": member.message_unread_counter,
            "muted": niveau == "none",
            "pinned": bool(member.is_pinned),
            "last_message": {
                "id": last.id,
                "author": last.author_id.name or "",
                "author_id": last.author_id.id or False,
                "preview": self._bf_mobile_preview(last),
                "date": _dt(last.date),
            } if last else None,
            "last_activity": _dt(self.last_interest_dt),
        }

    @api.model
    def _bf_mobile_conversations(self, canaux=False):
        partner = self.env.user.partner_id
        members = self.env["discuss.channel.member"].sudo().search([
            ("partner_id", "=", partner.id),
            ("channel_id.channel_type", "in", TYPES if canaux else TYPES_ANCIENS),
            ("channel_id.parent_channel_id", "=", False),
            ("channel_id.active", "=", True),
        ])
        # Les règles d'accès d'Odoo (voir `_bf_mobile_member_of`), en une requête.
        ouverts = set(members.channel_id.with_user(self.env.user)._filtered_access("read").ids)
        members = members.filtered(lambda m: m.channel_id.id in ouverts)
        # Une conversation détachée (« unpin ») sans rien de neuf ne revient
        # pas dans la liste, comme au client web ; un message non lu la ramène.
        members = members.filtered(lambda m: m.is_pinned or m.message_unread_counter)
        cards = [m.channel_id._bf_mobile_card(m) for m in members]
        cards.sort(key=lambda c: c["last_activity"] or "", reverse=True)
        # Ce qui est en sourdine descend sous le reste : un canal de veille qui
        # reçoit cent messages par jour enterrerait sinon les tête-à-tête.
        cards.sort(key=lambda c: c["muted"])
        return {"ok": True, "conversations": cards}

    def _bf_mobile_serialize(self, message, partner):
        reactions = {}
        for r in message.sudo().reaction_ids:
            row = reactions.setdefault(r.content, {"content": r.content, "count": 0, "mine": False})
            row["count"] += 1
            if r.partner_id == partner:
                row["mine"] = True
        return {
            "id": message.id,
            "author_id": message.author_id.id or False,
            "author": message.author_id.name or "",
            "mine": message.author_id == partner,
            "date": _dt(message.date),
            "body_html": str(message.body or ""),
            "text": html2plaintext(message.body or "").strip(),
            "parent_id": message.parent_id.id or False,
            "pinned": bool(message.pinned_at),
            "attachments": [{
                "id": a.id,
                "name": a.name or "",
                "mimetype": a.mimetype or "",
                "size": a.file_size or 0,
            } for a in message.sudo().attachment_ids],
            "reactions": list(reactions.values()),
        }

    @api.model
    def _bf_mobile_messages(self, channel_id, before=None, limit=None):
        member = self._bf_mobile_member_of(channel_id)
        try:
            limit = min(max(int(limit or PAGE_DEFAUT), 1), PAGE_MAX)
        except (TypeError, ValueError):
            limit = PAGE_DEFAUT
        domain = [
            ("model", "=", "discuss.channel"),
            ("res_id", "=", member.channel_id.id),
            ("message_type", "in", MESSAGE_TYPES),
        ]
        if before:
            try:
                domain.append(("id", "<", int(before)))
            except (TypeError, ValueError):
                raise UserError(_("Invalid cursor."))
        # Une ligne de plus que la page : dit à l'app s'il en reste, sans
        # compter toute la conversation.
        found = self.env["mail.message"].sudo().search(domain, order="id desc", limit=limit + 1)
        partner = self.env.user.partner_id
        page = found[:limit]
        return {
            "ok": True,
            "conversation": member.channel_id._bf_mobile_card(member),
            "messages": [self._bf_mobile_serialize(m, partner) for m in page],
            "has_more": len(found) > limit,
        }

    # ------------------------------------------------------------------
    # Écriture
    # ------------------------------------------------------------------

    @api.model
    def _bf_mobile_post(self, channel_id, body=None, attachment_ids=None, parent_id=None):
        member = self._bf_mobile_member_of(channel_id)
        channel = member.channel_id
        texte = (body or "").strip() if isinstance(body, str) else ""
        attachments = self.env["ir.attachment"]
        if attachment_ids:
            if not isinstance(attachment_ids, list):
                raise UserError(_("Invalid attachments."))
            try:
                ids = [int(a) for a in attachment_ids]
            except (TypeError, ValueError):
                raise UserError(_("Invalid attachments."))
            attachments = self.env["ir.attachment"].sudo().browse(ids).exists()
            # 🔴 Seules les pièces que CETTE personne a déposées dans CETTE
            # conversation : sinon un identifiant deviné rattacherait au
            # message la pièce d'une autre fiche, lisible ensuite par tous
            # les membres.
            if (len(attachments) != len(set(ids))
                    or any(a.res_model != "discuss.channel" or a.res_id != channel.id
                           or a.create_uid != self.env.user for a in attachments)):
                raise AccessError(_("These attachments cannot be sent here."))
        if not texte and not attachments:
            raise UserError(_("The message is empty."))
        parent = False
        if parent_id:
            parent_msg, parent_member = self._bf_mobile_message_of(parent_id)
            if parent_member.channel_id != channel:
                raise UserError(_("The quoted message is not in this conversation."))
            parent = parent_msg.id
        mentionnes, tous = channel._bf_mobile_mentions_du_texte(texte)
        message = channel.message_post(
            body=plaintext2html(texte) if texte else Markup(""),
            message_type="comment",
            subtype_xmlid="mail.mt_comment",
            attachment_ids=attachments.ids,
            parent_id=parent,
            partner_ids=mentionnes.ids,
            **({"special_mentions": ["everyone"]} if tous else {}),
        )
        # Écrire, c'est avoir lu jusque-là : `message_post` de Discuss le pose
        # déjà pour l'auteur (`_set_last_seen_message`), rien à refaire ici.
        # Les pièces sont maintenant portées par le message : plus « en attente ».
        attachments.write({"description": False})
        return {"ok": True, "message": self._bf_mobile_serialize(message, self.env.user.partner_id)}

    def _bf_mobile_ouvert_a(self, usager):
        """La règle d'accès d'Odoo laisse-t-elle ``usager`` lire ce canal ?

        Sans les sociétés de l'appelant : un envoi fait sous ``with_company``
        portait des sociétés que le destinataire n'a pas, et `env.companies`
        levait pour tout le plan.
        """
        self.ensure_one()
        return self.with_user(usager).with_context(allowed_company_ids=False).has_access("read")

    def _bf_mobile_mentions_du_texte(self, texte):
        """Les membres que le texte nomme par « @ », et si « @everyone » y est.

        Le bureau tire les mentions de son sélecteur ; le téléphone n'en a pas,
        et un canal ne sonne par défaut QUE sur mention : sans cela, « @Bruno »
        écrit au téléphone ne faisait sonner personne.

        Ne se nomment que les MEMBRES qui sont des collègues internes actifs et
        que la règle d'accès laisse encore lire la conversation : une mention
        envoie aussi le message par courriel, et ne doit pas l'envoyer à un
        invité ni à qui a quitté le groupe d'un canal réservé. « @Nom complet »
        d'abord ; « @Prénom » seulement s'il ne désigne qu'UN collègue de toute
        la maison (« @Marie Verval », absente du canal, nommait l'autre Marie).
        Le « @ » doit ouvrir un mot : « info@dora.ca » ne nomme personne.
        Accents, casse et espaces ne comptent pas (« @chloe » nomme Chloé).
        """
        self.ensure_one()
        partners = self.env["res.partner"]
        if self.channel_type == "chat" or "@" not in (texte or ""):
            return partners, False
        bas = _repli(texte)

        def nomme(fragment):
            fragment = _repli(fragment)
            if not fragment:
                return False
            debut = 0
            while (i := bas.find("@" + fragment, debut)) >= 0:
                fin = i + 1 + len(fragment)
                avant_ok = i == 0 or not (bas[i - 1].isalnum() or bas[i - 1] in "._-+")
                apres_ok = fin >= len(bas) or not (bas[fin].isalnum() or bas[fin] in "_-")
                if avant_ok and apres_ok:
                    return True
                debut = i + 1
            return False

        tous = nomme("everyone")
        auteur = self.env.user.partner_id
        candidats = {}
        for m in self.sudo().channel_member_ids:
            p = m.partner_id
            if not p or p == auteur or not (p.name or "").strip():
                continue
            usager = p.user_ids.filtered(lambda u: not u.share and u.active)[:1]
            if usager and (self.channel_type != "channel" or self._bf_mobile_ouvert_a(usager)):
                candidats[p] = p.name.split()[0]
        prenoms = None
        for p, prenom in candidats.items():
            if nomme(p.name):
                partners |= p
            elif nomme(prenom):
                if prenoms is None:
                    # Compté seulement si un « @Prénom » est candidat.
                    prenoms = {}
                    for nom in self.env["res.users"].sudo().search([("share", "=", False)]).partner_id.mapped("name"):
                        if (nom or "").split():
                            cle = _repli(nom.split()[0])
                            prenoms[cle] = prenoms.get(cle, 0) + 1
                if prenoms.get(_repli(prenom), 0) == 1:
                    partners |= p
        return partners, tous

    @api.model
    def _bf_mobile_replay_post(self, message_id):
        """La réponse d'un envoi rejoué, reconstruite AU REJEU.

        L'accusé ne garde que l'identifiant : garder le corps du message dans
        une table lisible par les administrateurs, 30 jours, même après sa
        suppression dans Discuss, n'avait aucune raison d'être (Loi 25).
        """
        try:
            message, _member = self._bf_mobile_message_of(message_id)
        except AccessError:
            return {"ok": True, "message": None}
        return {"ok": True, "message": self._bf_mobile_serialize(message, self.env.user.partner_id)}

    @api.model
    def _bf_mobile_replay_group(self, channel_id):
        try:
            member = self._bf_mobile_member_of(channel_id)
        except AccessError:
            return {"ok": True, "conversation": None}
        return {"ok": True, "conversation": member.channel_id._bf_mobile_card(member)}

    @api.model
    def _bf_mobile_upload(self, channel_id, filename, content, mimetype=None):
        """Dépose une pièce dans la conversation, avant l'envoi du message.

        Même geste que ``/mail/attachment/upload`` d'Odoo : en ``sudo`` APRÈS
        la vérification d'appartenance, parce qu'un membre n'a pas le droit
        d'écrire sur ``discuss.channel``. Le ``create_uid`` reste la personne
        (``sudo()`` garde l'usager), c'est lui que ``_bf_mobile_post`` vérifie.
        """
        member = self._bf_mobile_member_of(channel_id)
        vals = {
            "name": (filename or "fichier")[:255],
            "raw": content,
            "res_model": "discuss.channel",
            "res_id": member.channel_id.id,
            # Repère des pièces déposées et jamais envoyées : le ménage ne
            # touche qu'à elles (`_gc_bf_mobile_uploads`).
            "description": PIECE_EN_ATTENTE,
        }
        if mimetype:
            vals["mimetype"] = mimetype
        attachment = self.env["ir.attachment"].sudo().create(vals)
        return {"ok": True, "attachment": {
            "id": attachment.id,
            "name": attachment.name,
            "mimetype": attachment.mimetype or "",
            "size": attachment.file_size or 0,
        }}

    @api.model
    def _bf_mobile_attachment(self, message_id, attachment_id):
        """La pièce d'un message d'une conversation dont on est membre, ou lève.

        Nommée par le couple (message, pièce) : l'espace des identifiants de
        pièces est global, un identifiant seul ouvrirait tout le stockage.
        """
        message, _member = self._bf_mobile_message_of(message_id)
        try:
            attachment_id = int(attachment_id)
        except (TypeError, ValueError):
            raise UserError(_("Invalid attachment."))
        attachment = message.sudo().attachment_ids.filtered(lambda a: a.id == attachment_id)
        if not attachment:
            raise AccessError(_("You are not a member of this conversation."))
        return attachment

    @api.model
    def _bf_mobile_mark_read(self, channel_id, message_id=None):
        member = self._bf_mobile_member_of(channel_id)
        if message_id:
            try:
                last_id = int(message_id)
            except (TypeError, ValueError):
                raise UserError(_("Invalid message."))
        else:
            last_id = member.channel_id._bf_mobile_last_message().id
        if last_id:
            member._mark_as_read(last_id)
        return {"ok": True, "unread": member.message_unread_counter}

    @api.model
    def _bf_mobile_react(self, message_id, content, action="add"):
        if action not in ("add", "remove"):
            raise UserError(_("Invalid action."))
        if not isinstance(content, str) or not content.strip() or len(content) > 16:
            raise UserError(_("Invalid reaction."))
        message, _member = self._bf_mobile_message_of(message_id)
        message._message_reaction(content.strip(), action, self.env.user.partner_id,
                                  self.env["mail.guest"])
        return {"ok": True, "message": self._bf_mobile_serialize(message, self.env.user.partner_id)}

    # ------------------------------------------------------------------
    # Collègues et nouvelles conversations
    # ------------------------------------------------------------------

    @api.model
    def _bf_mobile_colleague_domain(self):
        # Collègues = usagers INTERNES actifs, pas le portail ni les robots
        # inactifs. `share` est calculé et stocké sur res.users.
        return [("share", "=", False), ("active", "=", True),
                ("id", "!=", self.env.user.id)]

    @api.model
    def _bf_mobile_colleagues(self, query=None, limit=50):
        domain = self._bf_mobile_colleague_domain()
        if query:
            domain = domain + ["|", ("name", "ilike", query), ("login", "ilike", query)]
        users = self.env["res.users"].sudo().search(domain, order="name", limit=min(int(limit or 50), 100))
        return {"ok": True, "colleagues": [{
            "user_id": u.id,
            "partner_id": u.partner_id.id,
            "name": u.name or "",
            "tz": u.tz or "",
        } for u in users]}

    @api.model
    def _bf_mobile_colleague_partners(self, user_ids):
        if not isinstance(user_ids, list) or not user_ids:
            raise UserError(_("Choose at least one colleague."))
        if len(user_ids) > GROUPE_MAX:
            raise UserError(_("A group holds at most %s colleagues.", GROUPE_MAX))
        try:
            ids = {int(u) for u in user_ids}
        except (TypeError, ValueError):
            raise UserError(_("Invalid colleague."))
        users = self.env["res.users"].sudo().search(
            self._bf_mobile_colleague_domain() + [("id", "in", list(ids))])
        # Un identifiant hors des collègues (portail, archivé, inconnu) refuse
        # TOUT le geste plutôt que de créer une conversation amputée.
        if len(users) != len(ids):
            raise AccessError(_("Only active colleagues can be added."))
        return users.partner_id

    @api.model
    def _bf_mobile_open_chat(self, user_id):
        partner = self._bf_mobile_colleague_partners([user_id])
        channel = self.channel_get(partners_to=partner.ids, pin=True)
        member = self._bf_mobile_member_of(channel.id)
        return {"ok": True, "conversation": channel._bf_mobile_card(member)}

    @api.model
    def _bf_mobile_create_group(self, user_ids, name=None):
        partners = self._bf_mobile_colleague_partners(user_ids)
        nom = (name or "").strip()[:100] if isinstance(name, str) else ""
        channel = self.create_group(partners_to=partners.ids, name=nom)
        member = self._bf_mobile_member_of(channel.id)
        return {"ok": True, "conversation": channel._bf_mobile_card(member)}

    # ------------------------------------------------------------------
    # Poussée vers Mobile
    # ------------------------------------------------------------------

    def _notify_thread(self, message, msg_vals=False, **kwargs):
        rdata = super()._notify_thread(message, msg_vals=msg_vals, **kwargs)
        try:
            plan = self._bf_mobile_push_plan(message)
            # Une seule fois par message, même si `_notify_thread` repasse
            # (notifications différées : voir `bf.discuss.mobile.sent`).
            if plan and self.env["bf.discuss.mobile.sent"]._premiere_fois(message.id):
                self.env["bf.discuss.mobile.push"]._enfiler(plan)
        except Exception:  # noqa: BLE001
            # Une poussée ratée ne doit jamais faire échouer l'envoi.
            _logger.warning("Discussions mobiles : plan de poussée en échec.", exc_info=True)
        return rdata

    def _bf_mobile_push_plan(self, message):
        """Qui doit sonner, avec quoi. Rend ``[(user_id, payload), ...]``.

        Tous les membres sauf l'auteur, s'ils sont des collègues internes
        actifs et n'ont pas mis la conversation (ni tout Discuss) en sourdine.
        « Mentions seulement » sonne si la personne est mentionnée ; c'est le
        défaut d'un canal (`_bf_mobile_niveau`).
        """
        self.ensure_one()
        if self.channel_type not in TYPES or message.message_type not in MESSAGE_TYPES:
            return []
        if self.parent_channel_id or not self.active:
            return []
        auteur = message.author_id
        plan = []
        for m in self.sudo().channel_member_ids:
            partner = m.partner_id
            if not partner or partner == auteur:
                continue
            usager = partner.user_ids.filtered(lambda u: not u.share and u.active)[:1]
            if not usager:
                continue
            # Canal : « mentions seulement » si rien n'est réglé (règle d'Odoo).
            niveau = self._bf_mobile_niveau(m, usager)
            if niveau == "none":
                continue
            if niveau == "mentions" and partner not in message.partner_ids:
                continue
            # Un canal réservé à un groupe que la personne a quitté reste dans
            # ses adhésions (voir `_bf_mobile_member_of`) : la règle d'accès
            # tranche. APRÈS le niveau : sur un canal de quarante membres en
            # « mentions », presque tous sont déjà écartés.
            if self.channel_type == "channel" and not self._bf_mobile_ouvert_a(usager):
                continue
            if self.channel_type == "chat":
                titre = auteur.name or ""
            else:
                # Le nom du groupe VU PAR le destinataire : sans nom, c'est la
                # liste des autres, qui diffère d'un membre à l'autre.
                # Jamais d'auteur vide : l'app coupe au DERNIER « · », et un nom de
                # canal en porte déjà un (« Flux · News »).
                titre = "%s · %s" % (self._bf_mobile_title(partner), auteur.name or "—")
            plan.append((usager.id, {
                "type": "discuss",
                "channel_id": self.id,
                "channel_type": self.channel_type,
                "message_id": message.id,
                "author_id": auteur.id or False,
                "title": titre[:BODY_MAX],
                "body": self._bf_mobile_preview(message),
            }))
        return plan

    @api.autovacuum
    def _gc_bf_mobile_uploads(self):
        """Retire les pièces déposées depuis Mobile et jamais envoyées."""
        limite = fields.Datetime.now() - timedelta(days=1)
        self.env["ir.attachment"].sudo().search([
            ("description", "=", PIECE_EN_ATTENTE),
            ("res_model", "=", "discuss.channel"),
            ("create_date", "<", limite),
        ]).unlink()
