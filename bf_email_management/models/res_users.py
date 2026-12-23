"""Réglages courriel portés par la personne, pas par un de ses comptes.

`bf.email.account` décrit une boîte IMAP ; une personne peut en avoir
plusieurs. Une absence, elle, concerne la personne. Ce qui suit vit donc ici,
y compris le mode « ne pas déranger », qui fait taire des
avis de deux modules et n'appartient à aucun compte.
"""

import logging
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import AccessError

# ⚠️ `_tz_get` est une FONCTION DE MODULE, pas une méthode de modèle.
# `self.env["res.partner"]._tz_get()` lève `AttributeError` — et comme la
# sélection n'est évaluée qu'au `fields_get`, la page ENTIÈRE des Préférences
# refuse de s'ouvrir, pas seulement ce champ. Signalé le 2026-09-09.
from odoo.addons.base.models.res_partner import _tz_get

_logger = logging.getLogger(__name__)


class ResUsers(models.Model):
    _inherit = "res.users"

    bf_absence_from_calendar = fields.Boolean(
        string="Detect my absences in the calendar",
        help="An event in your calendar whose title mentions vacation, "
             "leave or absence turns the auto-responder on for its "
             "duration, and off at the end. Requires a \"template\": that "
             "is what gets copied.\n\nThis is the flaw it fixes: a badly "
             "set auto-responder gets noticed, but one you forgot to turn "
             "off keeps replying for weeks to people who know you are "
             "back.",
    )

    # Les réglages de l'extension Thunderbird, pour qu'un deuxième
    # poste reprenne ceux du premier. Un objet JSON que seule l'extension
    # interprète ; jamais de jeton dedans (le poste n'en envoie pas, et la
    # route refuse une clé qui en a l'air). Lu et écrit par les routes du
    # jeton, en sudo sur l'appelant : réservé ici aux administrateurs, il ne
    # s'affiche à personne d'autre.
    bf_email_extension_settings = fields.Text(
        string="Email extension settings",
        copy=False, groups="base.group_system",
    )
    bf_email_extension_settings_date = fields.Datetime(
        string="Extension settings changed on",
        copy=False, groups="base.group_system",
    )

    # ------------------------------------------------------------------
    # Ne pas déranger
    # ------------------------------------------------------------------
    bf_dnd_meetings = fields.Boolean(
        string="Silence notices during my meetings",
        help="A meeting is a busy event, with more than one attendee, "
             "that does not take up the whole day. \"Busy\" alone is not "
             "enough: that is how you block a slot for yourself, and it "
             "says nothing about anyone else being there.",
    )
    bf_dnd_manual_until = fields.Datetime(
        string="Do not disturb until",
        help="The manual switch. It adds to arming by the calendar, it "
             "does not replace it.",
    )
    bf_dnd_manual_forever = fields.Boolean(
        string="Do not disturb, with no end",
        help="The mode stays on until you turn it off. ⚠️ A boolean "
             "rather than a distant date: \"until December 31, 2099\" "
             "reads like an accidental setting, and the exit summary "
             "would never come.",
    )
    bf_dnd_manual_off_until = fields.Datetime(
        string="Disturb me anyway until",
        help="The reverse: take back control over automatic arming, for "
             "the length of a demo or an on-call shift. Overrides "
             "everything else.",
    )
    bf_dnd_quiet_enabled = fields.Boolean(
        string="Quiet hours",
        help="A daily time range during which no notice is shown.",
    )
    bf_dnd_quiet_tz = fields.Selection(
        selection=_tz_get,
        string="Quiet hours timezone",
        help="The time zone in which the range below is read. ⚠️ "
             "Deliberately separate from the contact record's time zone: "
             "this one follows the actual place of work, not the "
             "account's. Written as a tzdata name, never as an offset, so "
             "that it follows daylight saving changes on its own.",
    )
    bf_dnd_quiet_start = fields.Float(
        string="Quiet hours start",
        help="Local time in the timezone above. A range that crosses "
             "midnight is normal: 10 pm to 8 am reads as is.",
    )
    bf_dnd_quiet_end = fields.Float(string="Quiet hours end")

    # Témoin de bascule, écrit par le cron. ⚠️ Ne décide de rien : l'état se
    # recalcule à chaque lecture. Il sert uniquement à reconnaître qu'une
    # rencontre vient de commencer ou de finir, ce que personne n'annonce.
    bf_dnd_last_state = fields.Boolean(
        string="Last known state", default=False, copy=False,
    )

    # La préférence est PAR USAGER, et le
    # réglage d'instance reste le défaut de qui n'a rien choisi. Une valeur
    # absente vaut « instance » : un `-u` ne change rien pour personne.
    # ------------------------------------------------------------------
    # Le dépôt des avis dans sa propre boîte
    # ------------------------------------------------------------------
    bf_depot_imap_avis = fields.Boolean(
        string="File my Odoo notices in my mailbox",
        default=False,
        help="You read your notices in Odoo and therefore no longer "
             "receive an email for them. Check this so that a copy is "
             "still filed in a folder of your mailbox, already read: "
             "nothing rings, but you find the notice where you usually "
             "look. No email is sent: the copy is written directly into "
             "the folder.",
    )

    bf_email_remote_images = fields.Selection(
        selection=[
            ("instance", "Follow the company setting"),
            ("always", "Always show"),
            ("block", "Always block"),
        ],
        string="Remote images in emails",
        default="instance",
        help="An image loaded from the sender's server tells them the "
             "message was read, when, and from which IP "
             "address.\n\"Always block\" also ignores your allowed "
             "senders; \"Always show\" makes them unnecessary.",
    )

    bf_dnd_active = fields.Boolean(
        string="Right now", compute="_compute_bf_dnd_now",
    )
    bf_dnd_reason = fields.Char(
        string="Why", compute="_compute_bf_dnd_now",
    )
    bf_dnd_until = fields.Datetime(
        string="Until", compute="_compute_bf_dnd_now",
    )

    @api.depends("bf_dnd_meetings", "bf_dnd_manual_until",
                 "bf_dnd_manual_forever",
                 "bf_dnd_manual_off_until", "bf_dnd_quiet_enabled",
                 "bf_dnd_quiet_tz", "bf_dnd_quiet_start", "bf_dnd_quiet_end")
    # ------------------------------------------------------------------

    @api.model
    def bf_depot_avis_state(self):
        """Ce que le menu usager a besoin de savoir, en un appel.

        ⚠️ `enabled` est faux quand la personne n'a aucune boîte IMAP propre :
        lui montrer un interrupteur qui ne rangerait rien serait pire que de ne
        rien montrer (même décision que « Ne pas déranger », qui se cache chez
        un locataire qui ne l'a pas allumé).
        """
        usager = self.env.user
        compte = self.env["bf.email.account"].sudo().search_count([
            ("user_id", "=", usager.id),
            ("own_inbox", "=", True),
            ("active", "=", True),
        ])
        return {
            "enabled": bool(compte) and not usager.share,
            "active": bool(usager.bf_depot_imap_avis),
            "inbox": usager.notification_type == "inbox",
        }

    def action_bf_depot_avis_toggle(self):
        """Bascule le dépôt pour SOI, et rend le nouvel état.

        ⚠️ `sudo` sur l'écriture, mais jamais sur le choix de la cible : on ne
        bascule que son propre compte. Un champ de préférence que son
        propriétaire ne peut pas écrire serait un interrupteur décoratif, et
        l'écrire pour quelqu'un d'autre serait une porte ouverte.
        """
        for usager in self:
            if usager.id != self.env.uid:
                raise AccessError(
                    _("You can only change your own preferences."))
            usager.sudo().bf_depot_imap_avis = not usager.bf_depot_imap_avis
        return self.bf_depot_avis_state()

    def _compute_bf_dnd_now(self):
        """L'état, à l'instant où l'écran s'affiche.

        Non stocké : il dépend de l'heure, et un champ stocké dépendant de
        l'heure ment dès la minute suivante.
        """
        labels = {
            "manual": _("manual switch"),
            "meeting": _("meeting in progress"),
            "quiet": _("quiet hours"),
        }
        Dnd = self.env["bf.dnd"]
        for user in self:
            state = Dnd._state_for(user)
            user.bf_dnd_active = state["active"]
            user.bf_dnd_reason = labels.get(state["reason"], "") or False
            user.bf_dnd_until = state["until"] or False

    # ------------------------------------------------------------------
    # Les boutons
    # ------------------------------------------------------------------
    def _bf_dnd_set(self, vals):
        """Écrire un réglage du mode, sur son propre compte.

        ⚠️ La bascule elle-même n'est PAS annoncée ici : ``write`` s'en charge
        déjà pour tous les chemins, formulaire des préférences compris. La
        poser aussi ici enverrait deux messages de bus pour un seul geste, et
        rendrait deux fois le résumé de sortie.

        ⚠️ ``sudo`` sur l'écriture, mais la borne est explicite juste avant :
        ``res.users`` n'accepte les champs de ``SELF_WRITEABLE_FIELDS`` que
        sur soi, et un bouton qui échouerait là se lirait comme un défaut du
        mode plutôt que comme un refus de droits.
        """
        self.ensure_one()
        if self.id != self.env.uid and not self.env.user._is_admin():
            raise AccessError(
                _("Do not disturb is set on your own account only."))
        self.sudo().write(vals)
        return self.env["bf.dnd"]._state_for(self)

    def action_bf_dnd_for_minutes(self, minutes=None):
        """Se faire taire pour un moment. Sans argument, une demi-heure.

        ⚠️ La durée arrive par le CONTEXTE quand l'appel vient d'un bouton de
        formulaire : un ``context="{'minutes': 30}"`` ne devient pas un
        argument nommé, Odoo ne passe que le contexte. Un bouton qui aurait
        compté sur le paramètre aurait silencieusement posé trente minutes
        partout, ce qui ressemble à un réglage plutôt qu'à un défaut.
        """
        if minutes is None:
            minutes = self.env.context.get("minutes")
        try:
            minutes = int(minutes or 30)
        except (TypeError, ValueError):
            minutes = 30
        minutes = max(1, min(minutes, 60 * 24))
        self._bf_dnd_set({
            "bf_dnd_manual_until": fields.Datetime.now() + timedelta(
                minutes=minutes),
            "bf_dnd_manual_forever": False,
            "bf_dnd_manual_off_until": False,
        })
        return True

    def action_bf_dnd_forever(self):
        """Se faire taire jusqu'à nouvel ordre.

        ⚠️ On efface l'échéance en même temps : laisser les deux réglages
        rendrait l'écran ambigu, et éteindre plus tard n'aurait pas l'air
        d'avoir tout éteint.
        """
        self._bf_dnd_set({
            "bf_dnd_manual_forever": True,
            "bf_dnd_manual_until": False,
            "bf_dnd_manual_off_until": False,
        })
        return True

    def action_bf_dnd_until_meeting_end(self):
        """Jusqu'à la fin de la rencontre en cours, ou une heure à défaut."""
        self.ensure_one()
        event = self.env["bf.dnd"]._meeting_now(self)
        until = event.stop if event else (
            fields.Datetime.now() + timedelta(hours=1))
        self._bf_dnd_set({
            "bf_dnd_manual_until": until,
            "bf_dnd_manual_forever": False,
            "bf_dnd_manual_off_until": False,
        })
        return True

    def action_bf_dnd_off(self):
        """Éteindre le mode, y compris l'armement automatique, pour une heure.

        Éteindre l'interrupteur manuel ne suffit pas quand c'est l'agenda qui
        arme : sans le « me déranger quand même », le mode se rallumerait à la
        minute suivante et le geste passerait pour un défaut.
        """
        self.ensure_one()
        state = self.env["bf.dnd"]._state_for(self)
        vals = {"bf_dnd_manual_until": False, "bf_dnd_manual_forever": False}
        if state["active"] and state["reason"] in ("meeting", "quiet"):
            vals["bf_dnd_manual_off_until"] = (
                fields.Datetime.now() + timedelta(hours=1))
        self._bf_dnd_set(vals)
        return True

    @api.model
    def bf_dnd_state(self):
        """L'état du mode pour la personne connectée, pour la barre du haut.

        ⚠️ Ne lit QUE ``self.env.user`` et ne prend aucun identifiant : une
        méthode publique est appelable par RPC avec n'importe quel argument,
        donc celle-ci n'en accepte aucun plutôt que d'avoir à refuser le
        compte d'autrui.

        ``enabled`` est l'interrupteur d'instance : chez un locataire qui ne
        s'en sert pas, l'entrée du menu ne s'affiche pas du tout.
        """
        labels = {
            "manual": _("manual switch"),
            "meeting": _("meeting in progress"),
            "quiet": _("quiet hours"),
        }
        Dnd = self.env["bf.dnd"]
        state = Dnd._state_for(self.env.user)
        return {
            "enabled": Dnd._instance_enabled(),
            "active": bool(state["active"]),
            "reason": labels.get(state["reason"], "") or False,
            "until": fields.Datetime.to_string(state["until"])
            if state["until"] else False,
        }

    # ------------------------------------------------------------------
    # Réglages personnels
    # ------------------------------------------------------------------
    BF_DND_SELF_FIELDS = [
        "bf_dnd_meetings", "bf_dnd_manual_until", "bf_dnd_manual_forever",
        "bf_dnd_manual_off_until",
        "bf_dnd_quiet_enabled", "bf_dnd_quiet_tz", "bf_dnd_quiet_start",
        "bf_dnd_quiet_end",
    ]

    @property
    def SELF_READABLE_FIELDS(self):
        return super().SELF_READABLE_FIELDS + [
            "bf_absence_from_calendar",
            "bf_dnd_active", "bf_dnd_reason", "bf_dnd_until",
            "bf_dnd_last_state",
            "bf_email_remote_images",
            "bf_depot_imap_avis",
        ] + self.BF_DND_SELF_FIELDS

    @property
    def SELF_WRITEABLE_FIELDS(self):
        return super().SELF_WRITEABLE_FIELDS + [
            "bf_absence_from_calendar",
            "bf_email_remote_images",
            "bf_depot_imap_avis",
        ] + self.BF_DND_SELF_FIELDS

    # ------------------------------------------------------------------
    # Annoncer une bascule décidée depuis le formulaire
    # ------------------------------------------------------------------
    def write(self, vals):
        """Le formulaire des préférences doit basculer aussi vite qu'un bouton.

        ⚠️ Le test porte sur les clés écrites, pas sur l'état : ``write`` est
        appelé à chaque connexion (``login_date``) et recalculer l'état du
        mode à ce moment-là ferait une requête d'agenda par ouverture de
        session.
        """
        # ── Coupe-circuit au départ ─────────────────────────────────────────
        # ⚠️ Relevé AVANT le ``super()``, réveillé APRÈS : réveillé pendant que
        # le compte est encore actif, le téléphone rappellerait, recevrait un
        # 200 et repartirait tranquille. Et la bascule se mesure sur la VALEUR
        # écrite, pas sur la présence de la clé : ``write`` passe ici à chaque
        # connexion, et un test sur la seule clé réveillerait aussi à la
        # RÉACTIVATION d'un compte.
        bascule = self.env["res.users"]
        if "active" in vals and not vals["active"]:
            bascule = self.filtered("active")

        touched = [f for f in self.BF_DND_SELF_FIELDS if f in vals]
        if not touched:
            result = super().write(vals)
            self._reveiller_si_archive(bascule)
            return result
        Dnd = self.env["bf.dnd"]
        before = {u.id: Dnd._state_for(u)["active"] for u in self}
        result = super().write(vals)
        self._reveiller_si_archive(bascule)
        for user in self:
            state = Dnd._state_for(user)
            if bool(state["active"]) == bool(before.get(user.id)):
                continue
            user.sudo().write({"bf_dnd_last_state": state["active"]})
            Dnd._push_state(user, state)
            if not state["active"]:
                Dnd._release(user)
        return result

    def _reveiller_si_archive(self, bascule):
        """Sonne chez les téléphones des personnes qu'on vient d'archiver.

        Archiver le compte fait déjà refuser le jeton
        (``_resolve``), mais le refus n'arrive qu'au PROCHAIN appel du
        téléphone, et rien ne dit quand. Ceci est le coup de sonnette : le
        téléphone rappelle, reçoit son 401, et efface ce qu'il garde.

        Jumeau de celui de ``bf_sms_archive`` : les deux modules s'installent
        l'un sans l'autre, et chacun ne réveille que SES appareils.
        """
        if not bascule:
            return
        # Rater un réveil ne doit pas faire rater l'archivage, qui est LE geste
        # utile. ``_send`` est déjà défensif ; ceci est sa ceinture.
        try:
            self.env["bf.email.unifiedpush"].sudo()\
                ._reveiller_les_appareils_de(bascule)
        except Exception:
            _logger.warning("Coupe-circuit : réveil raté à l'archivage de %s.",
                            bascule.ids, exc_info=True)
