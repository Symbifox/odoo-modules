"""Les gestes du bureau sur une rencontre, au téléphone.

Annuler, prévenir les invités, POKE, dupliquer, mettre à la corbeille : chacun
existe déjà au bureau, dans `bf_calendar_invite` et `bf_calendar_trash`. Ce
fichier les APPELLE, il ne les recopie pas. Deux copies d'une règle d'envoi
dérivent, et le jour où elles dérivent, l'une des deux écrit à un client.

Trois règles commandent la forme de tout ce qui suit.

1. **Les mêmes boîtes de dialogue que le bureau.** Annuler et prévenir passent
   par les assistants du bureau (`bf.calendar.event.cancel`,
   `bf.calendar.event.change.notice`), créés avec les droits de la personne.
   Le POKE passe par le compositeur que le bouton du bureau ouvre, avec le
   même contexte : le téléphone n'a pas de compositeur à montrer, il montre
   l'objet, le texte et les destinataires, puis envoie ce que « Envoyer »
   aurait envoyé.

2. **Un aperçu ne laisse rien.** Les assistants et le compositeur sont des
   tables réelles : un aperçu les crée dans un point de reprise qu'il défait
   ensuite. Rien n'en reste, pas même une pièce jointe rendue par le gabarit.

3. **Lien mou.** `bf_calendar_invite` et `bf_calendar_trash` ne sont pas des
   dépendances : le module tourne aussi là où ils manquent (une instance
   sans la corbeille). Chaque geste se tait alors, `features` le dit à l'app, et
   une route appelée quand même rend un refus lisible.
"""

import re
from datetime import datetime, timezone

from odoo import _, api, models
from odoo.exceptions import AccessError, UserError

from . import texte_simple
from .calendar_event import iso

#: Les trois réponses à « quelles rencontres d'une série ? », celles de
#: l'assistant d'annulation du bureau.
PORTEES = ("self_only", "future_events", "all_events")

GESTES = ("cancel", "notice", "poke", "duplicate", "trash")

_GABARIT_POKE = "bf_calendar_invite.mail_template_calendar_poke"


# Un instant ISO 8601 du téléphone. Lu par une expression plutôt que confié
# tel quel à `fromisoformat` : sous Python 3.10 (la cible du dépôt public),
# celui-ci refuse une fraction qui n'a pas 3 ou 6 chiffres et un décalage
# sans « : », que Python 3.11 et plus acceptent.
_INSTANT = re.compile(
    r"(\d{4}-\d{2}-\d{2})"
    r"(?:[T ](\d{2}:\d{2})(:\d{2})?(?:[.,](\d+))?)?"
    r"\s*(?:([Zz])|([+-])(\d{2}):?(\d{2}))?"
)


def instant_iso(texte):
    """La forme que `fromisoformat` lit sous toute version de Python, ou None.

    Fraction ramenée à 6 chiffres, secondes ajoutées au besoin, ``Z`` et
    ``+0200`` écrits ``+00:00`` et ``+02:00``. Un décalage sans heure n'a pas
    de sens et rend None.
    """
    m = _INSTANT.fullmatch(texte.strip())
    if not m:
        return None
    jour, hm, sec, frac, zulu, signe, dh, dm = m.groups()
    if not hm:
        return None if (zulu or signe) else f"{jour}T00:00:00"
    forme = f"{jour}T{hm}{sec or ':00'}"
    if frac:
        forme += "." + frac[:6].ljust(6, "0")
    if zulu:
        forme += "+00:00"
    elif signe:
        forme += f"{signe}{dh}:{dm}"
    return forme


class _Apercu(Exception):
    """Porte la valeur d'un aperçu hors du point de reprise qu'on défait."""

    def __init__(self, valeur):
        super().__init__()
        self.valeur = valeur


class CalendarEvent(models.Model):
    _inherit = "calendar.event"

    # ------------------------------------------------------------------
    # Ce que le serveur sait faire, et ce que la personne peut faire ici
    # ------------------------------------------------------------------

    @api.model
    def _mobile_gestes_offerts(self):
        """Les gestes que CE serveur porte : le modèle ou la méthode existe.

        `duplicate` est toujours vrai : c'est le `copy` du cœur.
        """
        env = self.env
        poke = hasattr(self, "action_bf_poke") and bool(
            env["ir.model.data"]._xmlid_to_res_id(
                _GABARIT_POKE, raise_if_not_found=False))
        return {
            "cancel": "bf.calendar.event.cancel" in env,
            "notice": "bf.calendar.event.change.notice" in env,
            "poke": poke,
            "duplicate": True,
            "trash": hasattr(self, "_bf_trash"),
        }

    def _mobile_peut_modifier(self):
        """La condition des boutons du bureau : `user_can_edit`.

        Plus le droit d'écriture lui-même : `user_can_edit` regarde qui est
        invité, pas ce que les droits d'accès permettent. Un invité au compte
        portail est « éditeur » pour le cœur et ne peut rien écrire ; lui
        offrir le geste, c'est offrir un refus.
        """
        self.ensure_one()
        if not self.user_can_edit:
            return False
        try:
            self.check_access("write")
        except AccessError:
            return False
        return True

    def _mobile_refus(self, geste):
        """Pourquoi le geste n'est pas offert ici, ou ``None`` s'il l'est.

        Les conditions sont celles des boutons du bureau
        (`bf_calendar_invite/views/calendar_event_views.xml`, la bulle de
        `calendar_status_popover.js`, et `bf_calendar_hold`), écrites une
        fois ici pour que la fiche (`actions`) et la route répondent la même
        chose.

        Rend ``(classe d'exception, message)``.
        """
        self.ensure_one()
        if not self._mobile_gestes_offerts()[geste]:
            return UserError, _("This action is not available on this server.")
        if not self.active:
            # `_mobile_resolve` retrouve aussi une rencontre archivée par son
            # identifiant : à la corbeille, elle n'est plus dans l'agenda du
            # bureau, et aucun de ses boutons non plus.
            return UserError, _("This meeting is in the trash.")
        statut = self.bf_event_status if "bf_event_status" in self._fields else False
        if geste == "duplicate":
            if not self.env["calendar.event"].has_access("create"):
                return AccessError, _("You cannot create meetings.")
            if statut == "cancelled":
                # Le `copy` du cœur recopie le statut : le double d'une
                # rencontre annulée naîtrait annulée, et son invitation
                # partirait quand même. Refusé plutôt que de deviner un
                # statut que le bureau ne pose pas.
                return UserError, _("A cancelled meeting cannot be duplicated: "
                                    "create a new meeting instead.")
            return None
        if not self._mobile_peut_modifier():
            return AccessError, _("You cannot change this meeting.")
        if geste == "cancel":
            if statut == "cancelled":
                return UserError, _("This meeting is already cancelled.")
            if "bf_hold_for_id" in self._fields and self.bf_hold_for_id:
                return UserError, _("A held slot is released, not cancelled.")
        elif geste == "notice":
            if not self.bf_change_notice_due:
                return UserError, _("There is nothing to tell the guests about "
                                    "this meeting.")
        elif geste == "trash":
            if statut != "cancelled":
                return UserError, _("Cancel the meeting before moving it to "
                                    "the trash.")
            refus = self._bf_trash_refusal()
            if refus:
                return UserError, refus
        return None

    def _mobile_actions(self):
        """Les boutons du bureau, calculés ici : ``{geste: bool}``.

        Plus `duplicate_guests` : le double peut-il inviter les invités de
        l'original ? Faux sur une invitation REÇUE (voir `mobile_duplicate`),
        pour que l'app cache la case « inviter ».
        """
        self.ensure_one()
        actions = {geste: self._mobile_refus(geste) is None for geste in GESTES}
        actions["duplicate_guests"] = (
            actions["duplicate"] and not self._mobile_invitation_recue())
        return actions

    def _mobile_invitation_recue(self):
        """Notre copie d'une invitation REÇUE : ses invités sont
        ceux de quelqu'un d'autre.

        Le test du bureau quand `bf_calendar_invite` est là
        (`_bf_est_une_invitation_recue`), sinon les deux mêmes champs de
        `bf_email_management`, lus seulement s'ils existent.
        """
        self.ensure_one()
        if hasattr(self, "_bf_est_une_invitation_recue"):
            return self._bf_est_une_invitation_recue()
        return bool(
            ("x_imip_uid" in self._fields and self.x_imip_uid)
            or ("x_imip_organizer" in self._fields and self.x_imip_organizer)
        )

    def _mobile_exiger(self, geste):
        """Lève le refus du geste, s'il y en a un."""
        refus = self._mobile_refus(geste)
        if refus:
            classe, message = refus
            raise classe(message)

    def _mobile_exiger_module(self, geste):
        """Le module et le droit, sans la condition d'état : un aperçu doit
        pouvoir dire POURQUOI le geste n'est pas dû (le `blocker` du bureau)."""
        self.ensure_one()
        if not self._mobile_gestes_offerts()[geste]:
            raise UserError(_("This action is not available on this server."))
        if not self.active:
            raise UserError(_("This meeting is in the trash."))
        if not self._mobile_peut_modifier():
            raise AccessError(_("You cannot change this meeting."))

    def _mobile_sans_trace(self, lire):
        """`lire()` dans un point de reprise défait ensuite : un aperçu.

        🔴 Le cache de l'ORM ne revient pas avec la base : il est vidé après,
        sans écrire, sinon un assistant défait resterait lisible en mémoire
        jusqu'à la fin de la requête.
        """
        try:
            with self.env.cr.savepoint():
                raise _Apercu(lire())
        except _Apercu as fin:
            valeur = fin.valeur
        self.env.invalidate_all(flush=False)
        return valeur

    @api.model
    def _mobile_personnes(self, partenaires):
        return [
            {"name": p.name or p.display_name or "", "email": p.email or ""}
            for p in partenaires
        ]

    # ------------------------------------------------------------------
    # Annuler
    # ------------------------------------------------------------------

    @api.model
    def _mobile_portee(self, portee):
        if not isinstance(portee, str):
            portee = "self_only"
        portee = portee.strip() or "self_only"
        if portee not in PORTEES:
            raise UserError(_("Unknown scope: %s.", portee))
        return portee

    def _mobile_assistant_annulation(self, vals):
        return self.env["bf.calendar.event.cancel"].create(
            dict(vals, event_ids=[(6, 0, self.ids)]))

    def mobile_cancel_preview(self, portee=None):
        """Ce que l'assistant du bureau afficherait, sans rien annuler."""
        self.ensure_one()
        self._mobile_exiger("cancel")
        portee = self._mobile_portee(portee)

        def lire():
            assistant = self._mobile_assistant_annulation({"scope": portee})
            cibles = assistant.target_ids.sorted("start")
            return {
                "ok": True,
                "has_series": bool(assistant.has_series),
                # Sans série, la portée n'a pas de sens : l'assistant annule
                # cette rencontre, quoi qu'on lui demande.
                "scope": portee if assistant.has_series else "self_only",
                "count": len(cibles),
                "first": iso(cibles[:1].start),
                "last": iso(cibles[-1:].start),
                "summary": assistant.target_summary or "",
                "recipients": self._mobile_personnes(assistant.recipient_ids),
                "warning": assistant.recipient_warning or "",
            }
        return self._mobile_sans_trace(lire)

    def mobile_cancel(self, portee=None, notify=False, reason=None, trash=False):
        """« Annuler la rencontre » du bureau : l'assistant, puis « Appliquer ».

        `notify` faux par défaut, comme la case du bureau. `trash` coche
        « Mettre à la corbeille » de l'assistant, là où `bf_calendar_trash`
        l'ajoute ; ailleurs, il est refusé plutôt qu'ignoré.
        """
        self.ensure_one()
        self._mobile_exiger("cancel")
        vals = {
            "scope": self._mobile_portee(portee),
            "notify": bool(notify),
            "reason": (reason or "").strip() or False,
        }
        if trash:
            if "bf_trash" not in self.env["bf.calendar.event.cancel"]._fields:
                raise UserError(_("The trash is not available on this server."))
            vals["bf_trash"] = True
        assistant = self._mobile_assistant_annulation(vals)
        compte = len(assistant.target_ids)
        assistant.action_apply()
        reponse = {"ok": True, "cancelled": compte, "trashed": bool(trash and compte)}
        if self.exists() and self.active:
            reponse["event"] = self.mobile_detail()
        return reponse

    # ------------------------------------------------------------------
    # Prévenir les invités
    # ------------------------------------------------------------------

    def _mobile_assistant_avis(self, note=None):
        return self.env["bf.calendar.event.change.notice"].create({
            "event_ids": [(6, 0, self.ids)],
            "note": (note or "").strip() or False,
        })

    def mobile_notice_preview(self):
        """« Prévenir les invités » : ce qui a changé, à qui, ou pourquoi rien."""
        self.ensure_one()
        self._mobile_exiger_module("notice")

        def lire():
            assistant = self._mobile_assistant_avis()
            return {
                "ok": True,
                # Les lignes que l'assistant met en tableau, telles quelles.
                "lines": [
                    {"label": ligne["label"], "before": ligne["before"],
                     "after": ligne["after"]}
                    for ligne in self.bf_change_lines()
                ],
                "recipients": self._mobile_personnes(assistant.recipient_ids),
                "warning": assistant.recipient_warning or "",
                "blocker": assistant.blocker or "",
            }
        return self._mobile_sans_trace(lire)

    def mobile_notice(self, note=None):
        """L'assistant du bureau, puis « Envoyer ». Son refus (`blocker`) remonte."""
        self.ensure_one()
        self._mobile_exiger_module("notice")
        self._mobile_assistant_avis(note).action_apply()
        # `_bf_send_change_notice` rattrape un échec de rendu dans son propre
        # point de reprise et laisse l'avis dû : « envoyé » se RELIT sur la
        # rencontre, il ne se déduit pas d'un retour sans erreur.
        self.invalidate_recordset()
        return {"ok": True, "sent": not self.bf_change_notice_due,
                "event": self.mobile_detail()}

    # ------------------------------------------------------------------
    # POKE
    # ------------------------------------------------------------------

    def _mobile_compositeur_poke(self):
        """Le compositeur que le bouton POKE du bureau ouvre, avec son contexte.

        `action_bf_poke` rend l'action du bureau ; son contexte est celui que
        le client web passe au compositeur, et de là au bouton « Envoyer ». Le
        gabarit, la langue (`bf_mail_lang` : celle des invités quand ils en
        partagent une, celle de l'organisateur sinon) et les destinataires
        viennent donc de là, et de nulle part ailleurs.

        `mail_notify_force_send` faux : l'envoi passe par la file, comme les
        avis d'annulation et de changement. Un serveur de courriel en panne
        retarde le message au lieu de faire échouer le geste au téléphone.
        """
        self.ensure_one()
        action = self.action_bf_poke()
        contexte = dict(action.get("context") or {}, mail_notify_force_send=False)
        return self.env["mail.compose.message"].with_context(**contexte).create({})

    def _mobile_destinataires_poke(self, compositeur):
        """Qui le message atteindra : les invités du compositeur et les abonnés
        à « Discussions », moins l'auteur, que `message_post` n'avise jamais."""
        commentaire = self.env.ref("mail.mt_comment")
        abonnes = self.message_follower_ids.filtered(
            lambda f: commentaire in f.subtype_ids).partner_id
        return (compositeur.partner_ids | abonnes) - self.env.user.partner_id

    def mobile_poke_preview(self):
        self.ensure_one()
        self._mobile_exiger("poke")

        def lire():
            compositeur = self._mobile_compositeur_poke()
            destinataires = self._mobile_destinataires_poke(compositeur)
            return {
                "ok": True,
                "subject": compositeur.subject or "",
                "body": texte_simple.html_vers_texte(compositeur.body or ""),
                "lang": compositeur.lang or "",
                "recipients": self._mobile_personnes(destinataires),
                "warning": "" if destinataires.filtered("email") else _(
                    "Nobody would be written to: this meeting has no guest with "
                    "an email address besides you."),
                "join_url": self._bf_poke_join_url() or "",
            }
        return self._mobile_sans_trace(lire)

    def mobile_poke(self):
        """« Envoyer » du compositeur, sans le compositeur à l'écran."""
        self.ensure_one()
        self._mobile_exiger("poke")
        compositeur = self._mobile_compositeur_poke()
        if not self._mobile_destinataires_poke(compositeur).filtered("email"):
            raise UserError(_("Nobody would be written to: this meeting has no "
                              "guest with an email address besides you."))
        _mails, messages = compositeur._action_send_mail()
        envoyes = messages.sudo().notification_ids.filtered(
            lambda n: n.notification_type == "email")
        return {"ok": True, "sent": len(envoyes)}

    @api.model
    def _mobile_instant(self, valeur):
        """Un instant du téléphone, rendu en UTC naïf.

        « AAAA-MM-JJ HH:MM:SS » ou ISO 8601 (``T``, fractions, ``Z`` ou un
        décalage ``±HH:MM``, converti en UTC).

        Rend ``None`` pour une valeur absente ; lève pour une valeur illisible,
        plutôt que de poser une rencontre à une heure devinée.
        """
        if valeur in (None, False, ""):
            return None
        if not isinstance(valeur, str):
            raise UserError(_("Unreadable date or time."))
        forme = instant_iso(valeur)
        try:
            if forme is None:
                raise ValueError(valeur)
            moment = datetime.fromisoformat(forme)
        except ValueError:
            raise UserError(_("Unreadable date or time.")) from None
        # Un décalage est CONVERTI, jamais coupé : « 10:00+02:00 » est
        # 08:00 UTC, et le lire 10:00 poserait la rencontre deux heures trop
        # tard. Sans décalage, l'instant est déjà en UTC (le contrat de l'app).
        if moment.tzinfo is not None:
            moment = moment.astimezone(timezone.utc).replace(tzinfo=None)
        return moment.replace(microsecond=0)

    # ------------------------------------------------------------------
    # Dupliquer
    # ------------------------------------------------------------------

    def mobile_duplicate(self, start=None, stop=None, allday=None, notify=False):
        """« Dupliquer » du bureau (`copy`), à la date choisie au téléphone.

        Sans `notify`, le double n'est qu'à la personne qui duplique : aucun
        invité, donc rien ne leur part, ni maintenant ni plus tard. Avec
        `notify`, il garde les invités de l'original et le cœur leur envoie
        son invitation (avec son `.ics`), déjà à la nouvelle heure. Au bureau,
        le `copy` garde les invités et l'invitation part d'office, à l'heure
        de l'ORIGINAL ; au téléphone, aucune route n'écrit à personne sans
        qu'on le lui demande (en-tête du contrôleur).

        🔴 Sur une invitation REÇUE, le double ne garde que la
        personne qui duplique et `notify` est ignoré. Les champs qui la
        disent reçue (`x_imip_uid`, `x_imip_organizer`) sont en `copy=False` :
        le double ne serait plus « reçu », la garde de `bf_email_management`
        ne le retiendrait plus, et les invités du client recevraient une
        invitation au nom de la personne qui duplique.

        Les autres écarts au `copy` nu, chacun pour ne pas fabriquer une
        rencontre que personne n'a demandée :

        * une occurrence est copiée seule, hors de sa série (`recurrence_id`
          se recopie dans le cœur : le double rejoindrait la série) ;
        * la personne qui duplique organise le double. Le `copy` garde
          l'organisateur de l'original, souvent OdooBot sur une rencontre
          tirée de Nextcloud ;
        * la durée suit la nouvelle heure (`duration` posé avec `start` et
          `stop`, pour que le calcul de `stop` du cœur ne la reprenne pas) ;
        * l'agenda Nextcloud de l'original est gardé quand il est à elle
          (`copy=False` dans la synchro), sinon la synchro le choisit comme
          pour toute création.

        Rend la fiche du double et `invited`, le nombre de courriels
        d'invitation réellement mis en file (notifications de type courriel).
        """
        self.ensure_one()
        self._mobile_exiger("duplicate")
        debut = self._mobile_instant(start)
        fin = self._mobile_instant(stop)
        if not debut or not fin:
            raise UserError(_("A meeting needs a start and an end."))
        # Une fin avant le début : le cœur la refuse lui-même à la création
        # (ValidationError), le geste entier est défait par `_sauf_echec`.
        jour_entier = self.allday if allday is None else bool(allday)
        recue = self._mobile_invitation_recue()
        inviter = bool(notify) and not recue
        defaut = {
            "start": debut,
            "stop": fin,
            "duration": self._get_duration(debut, fin),
            "allday": jour_entier,
            "recurrency": False,
            "recurrence_id": False,
            "follow_recurrence": False,
            "user_id": self.env.uid,
        }
        if "x_nc_calendar_id" in self._fields and self.x_nc_calendar_id:
            agenda = self.x_nc_calendar_id.sudo().filtered_domain(
                self._mobile_calendar_domain())
            if agenda:
                defaut["x_nc_calendar_id"] = agenda.id
        # ⚠️ Posé dans les DEUX sens, comme pour les participants : un
        # enregistrement garde le contexte de qui l'a lu, et un
        # `no_mail_to_attendees` venu d'ailleurs déciderait à la place de la
        # personne.
        source = self.with_context(no_mail_to_attendees=not inviter)
        # 🔴 Sans `notify`, le double n'est qu'à la personne qui duplique. Des
        # invités gardés sans invitation recevraient quand même, plus tard, ce
        # que d'autres chemins leur écrivent : le rappel courriel du cœur
        # (`alarm_ids` se recopient), le rappel de confirmation de
        # `bf_calendar_invite` (l'étiquette se recopie), le consentement
        # d'enregistrement, et leurs ATTENDEE poussés vers Nextcloud.
        reduire = recue or not inviter
        if reduire:
            # Le `copy` du cœur réécrit les participants de l'original APRÈS la
            # création : sans ce drapeau, cette écriture pousserait leurs
            # ATTENDEE vers Nextcloud avant qu'on les retire.
            source = source.with_context(skip_nc_sync=True)
        double = source.copy(defaut)
        if reduire:
            double.with_context(no_mail_to_attendees=True, skip_nc_sync=True).write(
                {"partner_ids": [(6, 0, self.env.user.partner_id.ids)]})
            double = double.with_context(skip_nc_sync=False)
            double._mobile_pousser_creation()
        envois = self.env["mail.notification"]
        if inviter:
            # Les courriels de l'invitation, comme `mobile_poke` les compte : un
            # usager interne qui lit dans Odoo n'en reçoit pas.
            envois = self.env["mail.message"].sudo().search([
                ("model", "=", "calendar.event"), ("res_id", "=", double.id),
                ("message_type", "=", "user_notification"),
            ]).notification_ids.filtered(lambda n: n.notification_type == "email")
        double.message_post(
            body=_("%(who)s duplicated “%(name)s” from the mobile app.",
                   who=self.env.user.display_name, name=self.name or ""),
            subtype_xmlid="mail.mt_note",
        )
        return {"ok": True, "invited": len(envois), "event": double.mobile_detail()}

    def _mobile_pousser_creation(self):
        """La poussée de création que `calendar_nextcloud_sync` fait dans son
        `create`, faite UNE fois, après la réduction des participants.

        Mêmes conditions que la sienne (un agenda, pas de série, le transport
        selon le type d'agenda), avec ses propres méthodes. Lien mou : sans le
        module, rien.
        """
        self.ensure_one()
        if "x_nc_calendar_id" not in self._fields or not self.x_nc_calendar_id \
                or self.recurrency:
            return
        if self.x_nc_calendar_id.sudo().backend_type == "google":
            if hasattr(self, "_trigger_google_sync") \
                    and not self.env.context.get("skip_google_sync"):
                self._trigger_google_sync("create")
        elif hasattr(self, "_trigger_sync_webhook"):
            self._trigger_sync_webhook("create")

    # ------------------------------------------------------------------
    # Corbeille
    # ------------------------------------------------------------------

    def mobile_trash(self):
        """« Supprimer » de la bulle, qui n'apparaît qu'après l'annulation.

        La porte de `bf_calendar_trash` pour une rencontre vivante, cette
        rencontre seule (`self_only`). Une série annulée en entier va à la
        corbeille par l'annulation elle-même (`trash` sur `/event/cancel`),
        avec la portée de l'annulation.
        """
        self.ensure_one()
        self._mobile_exiger("trash")
        jetees = self._bf_trash("self_only")
        return {"ok": True, "trashed": len(jetees)}
