"""« À répondre » qui veut dire quelque chose.

Sur une boîte réelle, la tuile « sans réponse » du tableau de bord ne
comptait aucun courriel de client : des sauvegardes, la CI, du marketing, une
alerte de supervision, et la plupart n'étaient même plus dans l'INBOX du
serveur. Le dossier « À répondre » avait le même défaut.

La définition retenue : un courriel attend MA réponse quand

1. il est entrant, ni en masse ni « notification » ni « marketing », sans
   `Auto-Submitted` automatique (RFC 3834 : Gen, les robots) et n'est pas une
   invitation ou une réponse d'agenda ;
2. mon adresse est dans « À » (pas seulement en copie), et il n'est pas de moi.
   OU c'est la réponse d'un client à un message que J'AI envoyé d'un chatter
   que je suis : elle arrive par l'alias de l'enregistrement, pas à mon
   adresse. Un correspondant qui met l'alias en copie d'un échange avec un
   tiers, lui, ne m'attend pas ;
3. il est le DERNIER message actif de son fil : personne n'a écrit depuis,
   sauf un COLLÈGUE. Ferment l'attente : ma réponse (`is_from_me`), ou un
   nouveau message du MÊME expéditeur ou de l'extérieur, qui prend alors la
   place du candidat (le fil ne compte qu'une fois ; pour un assistant qui
   écrit au nom de l'usager, l'usager est à la fois « chez nous » et le
   correspondant : sans le « même expéditeur », ses fils comptaient deux
   fois). La réponse d'un collègue, adresse « chez nous » (`_bf_nos_adresses`)
   qui n'est pas la mienne, ne la ferme PAS : les réponses du chatter et des
   brouillons sont rattachées au courriel cité. ⚠️ Un envoi d'un collègue par un
   alias que je partage (info@, par exemple) est « de moi » : on ne sait pas qui a
   écrit, et il ferme l'attente ;
4. son expéditeur est quelqu'un à qui j'ai déjà écrit. C'est ce filtre qui
   sépare les humains des automates sans catégorie : sur une boîte réelle,
   il retire les quatre cinquièmes des candidats, et ce qui reste est humain
   (clients, collègues, demandes d'accès à l'information) ;
5. il est encore dans la boîte (`_inbox_domain`) : la tuile et le dossier ne
   recopient plus la boîte, ils en partent.

⚠️ « Le dernier message du fil » n'est pas une expression qu'un domaine Odoo
sait dire (même raison que `bf_email_awaiting`). Ici on le calcule à la
demande en SQL, borné au titulaire : des dizaines de milliers de lignes, une
seule requête. Pas de drapeau stocké posé par un cron toutes les six heures :
un courriel de client doit paraître à la minute où il arrive, pas au prochain
passage.
"""
import logging
import re
import time

from odoo import _, api, models

_logger = logging.getLogger(__name__)

# Une adresse dans un champ d'en-tête ; même motif que le reste du module.
_RE_ADRESSE = r"([A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+)"

# Domaines qui ne sont jamais un destinataire réel (essais, exemples).
_DOMAINES_FICTIFS = ("example.com", "example.org", "example.net", "example.invalid")

# La requête coûte une centaine de millisecondes sur une boîte réelle, et l'accueil comme la
# liste des dossiers la payaient à CHAQUE affichage. Le résultat se garde une
# minute par base et par usager, dans le processus. Une minute : un courriel
# de client doit paraître à la minute où il arrive. Ce qui SORT de la boîte
# (traité, archivé) en sort tout de suite quand même : la boîte se pose par
# domaine ORM par-dessus ces ids (`_bf_attend_ma_reponse_domain`).
# ⚠️ Toute écriture sur `bf.email` dans ce processus vide le cache de sa base :
# une réponse envoyée, un courriel relevé ici se voient sans attendre. Un
# autre processus (la relève du cron) attend au plus la minute.
_ATTENTE_TTL = 60
_attente_cache = {}


class BfEmailAttente(models.Model):
    _inherit = "bf.email"

    # ------------------------------------------------------------------
    # Nos adresses
    # ------------------------------------------------------------------
    @api.model
    def _bf_nos_adresses(self):
        """Adresses EXACTES qui sont « chez nous », lues et non codées en dur.

        Comptes (identifiant et alias), identités d'envoi, usagers internes
        actifs et sociétés. Un envoi qui ne vise que ces adresses n'attend pas
        de relance : c'est un collègue, un alias, ou soi-même.

        ⚠️ Des adresses et PAS des domaines : un compte Gmail relevé par
        quelqu'un ferait de `gmail.com` un domaine « à nous », et tous les
        envois vers Gmail cesseraient d'être des relances (l'essai des
        relances de l'administrateur courriel le montre).
        """
        adresses = set()
        comptes = self.env["bf.email.account"].sudo().with_context(
            active_test=False).search([])
        for compte in comptes:
            if compte.login:
                adresses.add(compte.login)
            for morceau in re.split(r"[,;\s]+", compte.email_aliases or ""):
                if morceau:
                    adresses.add(morceau)
        if "bf.email.identity" in self.env:
            identites = self.env["bf.email.identity"].sudo().with_context(
                active_test=False).search([])
            adresses.update(i.email for i in identites if i.email)
        internes = self.env["res.users"].sudo().search([("share", "=", False)])
        adresses.update(u.partner_id.email for u in internes if u.partner_id.email)
        societes = self.env["res.company"].sudo().search([])
        adresses.update(c.email for c in societes if c.email)
        return {a.strip().lower() for a in adresses if a and a.strip()}

    # ------------------------------------------------------------------
    # Attend ma réponse
    # ------------------------------------------------------------------
    @api.model
    def _bf_attente_oublier(self):
        """Vide le cache « attend ma réponse » de cette base (ce processus)."""
        base = self.env.cr.dbname
        for cle in [c for c in _attente_cache if c[0] == base]:
            _attente_cache.pop(cle, None)

    @api.model_create_multi
    def create(self, vals_list):
        self._bf_attente_oublier()
        return super().create(vals_list)

    def write(self, vals):
        self._bf_attente_oublier()
        return super().write(vals)

    def unlink(self):
        self._bf_attente_oublier()
        return super().unlink()

    @api.model
    def _bf_attend_ma_reponse_ids(self, user=None):
        """Ids des courriels qui attendent la réponse de ``user``.

        Gardés une minute (voir `_ATTENTE_TTL`). Le contexte
        ``bf_attente_frais`` force le calcul.
        """
        user = user or self.env.user
        cle = (self.env.cr.dbname, user.id)
        vu = _attente_cache.get(cle)
        if (vu and time.monotonic() - vu[0] < _ATTENTE_TTL
                and not self.env.context.get("bf_attente_frais")):
            return list(vu[1])
        ids = self._bf_attend_ma_reponse_ids_sql(user)
        _attente_cache[cle] = (time.monotonic(), tuple(ids))
        return ids

    @api.model
    def _bf_attend_ma_reponse_ids_sql(self, user):
        """Points 1 à 4 de la docstring du module, en une requête. Le point 5
        (encore en boîte) se pose par-dessus en domaine ORM, pour rester la
        définition unique de `_inbox_domain`.
        """
        self.env["bf.email"].flush_model()
        self.env["mail.followers"].flush_model()
        self.env["mail.message"].flush_model(["parent_id", "author_id"])
        # Candidats d'abord, puis « personne n'a écrit depuis » : plus de
        # deux fois plus rapide qu'un `DISTINCT ON` sur toutes les lignes du
        # titulaire, pour le même résultat.
        # « Non traité » est aussi dans `_inbox_domain` : le poser ici borne
        # les candidats sans changer la réponse.
        self.env.cr.execute(
            """
            WITH correspondants AS (
                SELECT DISTINCT lower(m[1]) AS adresse
                  FROM bf_email e,
                       regexp_matches(
                           coalesce(e.email_to, '') || ',' || coalesce(e.email_cc, ''),
                           %s, 'g') AS m
                 WHERE e.user_id = %s AND e.direction = 'out'
            ),
            candidats AS (
                SELECT be.id, be.date,
                       coalesce(be.thread_root_id, be.message_id_header) AS fil,
                       lower(substring(be.email_from from %s)) AS adresse
                  FROM bf_email be
                 WHERE be.user_id = %s
                   AND be.active = TRUE
                   AND be.direction = 'in'
                   AND be.is_handled IS NOT TRUE
                   AND (be.is_to_me IS TRUE OR (
                       -- Point 2, c : la réponse d'un client à MON message,
                       -- sur un chatter que je suis, arrivée par son alias.
                       be.source = 'gateway'
                       AND EXISTS (
                           SELECT 1 FROM mail_message m
                             JOIN mail_message p ON p.id = m.parent_id
                            WHERE m.id = be.mail_message_id
                              AND p.author_id = %s)
                       AND EXISTS (
                           SELECT 1 FROM mail_followers f
                            WHERE f.res_model = be.res_model
                              AND f.res_id = be.res_id
                              AND f.partner_id = %s)))
                   AND be.is_from_me IS NOT TRUE
                   AND be.is_bulk IS NOT TRUE
                   AND be.is_invitation IS NOT TRUE
                   AND coalesce(be.category, '') NOT IN ('notification', 'monitoring', 'marketing')
                   AND coalesce(be.raw_headers, '')
                       !~* '(^|\\n)auto-submitted:[ \\t]*auto-'
            )
            SELECT c.id
              FROM candidats c
             WHERE c.adresse IN (SELECT adresse FROM correspondants)
               AND NOT EXISTS (
                   SELECT 1 FROM bf_email o
                    WHERE o.user_id = %s
                      AND o.active = TRUE
                      -- Un avis (`notice`) capté plus tard dans le fil n'est
                      -- pas une réponse : seul un échange ferme l'attente.
                      AND o.direction IN ('in', 'out')
                      AND o.id <> c.id
                      AND coalesce(o.thread_root_id, o.message_id_header) = c.fil
                      AND (o.date > c.date OR (o.date = c.date AND o.id > c.id))
                      -- Point 3 : ma réponse, le même expéditeur qui récrit,
                      -- ou l'extérieur. Un AUTRE collègue ne ferme pas mon
                      -- attente.
                      AND (o.is_from_me IS TRUE OR (
                          o.direction = 'in'
                          AND (lower(coalesce(substring(o.email_from from %s), ''))
                               = c.adresse
                               OR NOT (lower(coalesce(substring(o.email_from from %s), ''))
                                       = ANY(%s)))))
               )
            """,
            [_RE_ADRESSE, user.id, _RE_ADRESSE, user.id,
             user.partner_id.id, user.partner_id.id, user.id,
             _RE_ADRESSE, _RE_ADRESSE, sorted(self._bf_nos_adresses())],
        )
        return [row[0] for row in self.env.cr.fetchall()]

    @api.model
    def _bf_attend_ma_reponse_domain(self, user=None):
        """Domaine du dossier « À répondre » et de la tuile du tableau de bord."""
        ids = self._bf_attend_ma_reponse_ids(user)
        return [("id", "in", ids)] + self._inbox_domain()

    # ------------------------------------------------------------------
    # Relances : seulement ce qu'une personne externe nous doit
    # ------------------------------------------------------------------
    @api.model
    def _bf_relance_exclues_ids(self, candidats):
        """Parmi ``candidats`` (ids), ceux qui ne sont pas une vraie relance.

        Sur une boîte réelle, près des deux tiers des « relances » étaient des
        notifications du chatter (invitations, liens d'envoi sécurisé, paliers
        de banque d'heures) ou des envois vers nos propres adresses. Une
        relance est un envoi à au moins UN destinataire externe réel, qui
        n'est ni une notification ni une invitation (adresses exactes, voir
        `_bf_nos_adresses`).
        """
        if not candidats:
            return set()
        self.env["bf.email"].flush_model(
            ["category", "is_invitation", "email_to", "email_cc"])
        nos_adresses = self._bf_nos_adresses()
        self.env.cr.execute(
            """
            SELECT id, category, is_invitation,
                   coalesce(email_to, '') || ',' || coalesce(email_cc, '')
              FROM bf_email WHERE id IN %s
            """,
            [tuple(candidats)],
        )
        exclus = set()
        for rid, categorie, invitation, destinataires in self.env.cr.fetchall():
            # Une alerte de surveillance sortante n'attend pas de réponse non
            # plus.
            if categorie in ("notification", "monitoring") or invitation:
                exclus.add(rid)
                continue
            externes = [
                a for a in (x.lower() for x in re.findall(_RE_ADRESSE, destinataires))
                if a not in nos_adresses
                and a.rpartition("@")[2] not in _DOMAINES_FICTIFS
                and not a.endswith(".invalid")
            ]
            if not externes:
                exclus.add(rid)
        return exclus

    # ------------------------------------------------------------------
    # Clients actifs
    # ------------------------------------------------------------------
    @api.model
    def _bf_partenaires_actifs(self):
        """Partenaires commerciaux avec un projet actif ou une opportunité ouverte.

        Remplace la tuile « VIP », qui comptait la `priority` posée
        par les règles : sur une boîte réelle, des réponses d'agenda vieilles
        de deux mois et une alerte de supervision. Lus sous sudo : la tuile dit « ce client attend », pas
        « ce projet m'est ouvert ».
        """
        actifs = set()
        if "project.project" in self.env:
            # Un projet dans une étape repliée (fini, annulé) n'est plus actif.
            # Sans étape (fonction désactivée), il l'est tant qu'il n'est pas
            # archivé.
            projets = self.env["project.project"].sudo().search([
                ("partner_id", "!=", False),
                "|", ("stage_id", "=", False), ("stage_id.fold", "=", False)])
            actifs.update(projets.partner_id.commercial_partner_id.ids)
        if "crm.lead" in self.env:
            Lead = self.env["crm.lead"].sudo()
            domaine = [("type", "=", "opportunity"), ("partner_id", "!=", False),
                       ("probability", "<", 100)]
            if "is_won" in self.env["crm.stage"]._fields:
                domaine.append(("stage_id.is_won", "=", False))
            actifs.update(Lead.search(domaine).partner_id.commercial_partner_id.ids)
        actifs.discard(False)
        # Nos propres sociétés ne sont pas des clients.
        actifs -= set(self.env["res.company"].sudo().search([]).partner_id.ids)
        return actifs

    # ------------------------------------------------------------------
    # Dossiers
    # ------------------------------------------------------------------
    @api.model
    def _inbox_folder_defs(self):
        """« À répondre » et « Non lus » partent de la boîte; « Clients en attente ».

        Sur une boîte réelle, la plupart des « À répondre » et des « Non lus »
        n'étaient plus dans l'INBOX du serveur. Les deux dossiers
        recopiaient leur propre domaine au lieu de partir de `_inbox_domain`.
        """
        defs = super()._inbox_folder_defs()
        inbox = self._inbox_domain()
        if self.env.context.get("bf_attente_paresseux"):
            # Un AUTRE dossier est demandé (voir `_inbox_folder_domain`) :
            # ces deux domaines ne seront pas lus, on ne les calcule pas.
            attente, actifs = [("id", "in", [])], set()
        else:
            attente = [("id", "in", self._bf_attend_ma_reponse_ids())] + inbox
            actifs = self._bf_partenaires_actifs()
        for d in defs:
            if d["key"] == "unread":
                d["domain"] = inbox + [("status", "=", "new"), ("direction", "=", "in")]
            elif d["key"] == "to_reply":
                d["domain"] = attente
                d["title"] = _(
                    "Someone you have already written to is waiting for "
                    "your reply: you are in \"To\", their message is the "
                    "last in the thread, and it is neither a notification "
                    "nor bulk mail.")
        clients = {
            "key": "clients", "label": _("Clients waiting"),
            "icon": "fa-handshake-o", "parent": False,
            "title": _("To reply, from a client with an open project or "
                       "opportunity."),
            "domain": attente + [
                ("partner_id.commercial_partner_id", "in", list(actifs))],
        }
        at = next((i + 1 for i, d in enumerate(defs) if d["key"] == "to_reply"),
                  len(defs))
        defs[at:at] = [clients]
        return defs

    @api.model
    def _inbox_folder_domain(self, folder):
        """Le domaine d'UN dossier, sans payer celui des autres.

        `_inbox_folder_domain` parcourt toutes les définitions, et il sert à
        chaque page, chaque rafraîchissement, chaque geste : la requête
        « attend ma réponse » et le parcours des projets partaient alors à
        chaque page de « Envoyés ».
        """
        if folder in ("to_reply", "clients"):
            return super()._inbox_folder_domain(folder)
        return super(BfEmailAttente, self.with_context(
            bf_attente_paresseux=True))._inbox_folder_domain(folder)

    # ------------------------------------------------------------------
    # Réponses d'agenda
    # ------------------------------------------------------------------
    def _bf_reponse_agenda_traitee(self):
        """Classe traité l'avis « Accepté : … » dont la réponse est appliquée.

        Sur une boîte réelle, des avis de réponse restaient en boîte depuis
        des semaines, alors que la ligne d'invité de la rencontre portait déjà
        la réponse. Ils gonflaient aussi l'ancienne
        tuile « VIP ». Même chemin que le geste « Traité », écriture IMAP
        différée au cron : on est au milieu d'une relève.
        """
        # Une ligne confiée se traite dans Odoo, par le collègue.
        # La relève applique la réponse APRÈS les règles et la relève
        # d'absence, qui ont pu confier la ligne : l'agenda du titulaire ne la
        # range pas.
        a_traiter = self.filtered(
            lambda r: r.direction == "in" and not r.is_handled
            and r._bf_compte_du_proprietaire())
        if a_traiter:
            a_traiter.with_context(bf_email_defer_writeback=True).action_archive()

    # ------------------------------------------------------------------
    # Filtre de société de la boîte
    # ------------------------------------------------------------------
    @api.model
    def inbox_get_companies(self):
        """Sociétés offertes au filtre de la boîte : les mêmes que le tableau
        de bord. Moins de deux = pas de filtre à montrer."""
        return self.env["bf.email.dashboard"]._get_companies()
