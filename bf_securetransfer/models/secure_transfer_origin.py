"""La fiche d'où un envoi est parti, et ce qu'on en dit à son fil.

Un envoi composé depuis une fiche d'Odoo (une tâche, un projet, un contact, un
billet…) garde cette fiche : ``origin_model`` et ``origin_res_id``. Le
transfert la montre, et chaque moment qui compte pour qui suit la fiche y
dépose une note interne : l'envoi, l'ouverture par le destinataire, chaque
fichier téléchargé une première fois, et la fin de vie du lien.

⚠ Ces notes sont un MIROIR, jamais la preuve. La preuve est le journal chaîné
(``secure.transfer.access.log``), qui ne dépend de rien d'ici : une note qui
échoue (fiche effacée, droit retiré, module désinstallé) ne doit ni bloquer un
téléchargement ni annuler une écriture du journal. D'où le point de sauvegarde
et l'exception avalée, puis consignée, dans ``_origin_mirror``.

⚠ Une note interne (``_message_log``) n'avise personne, et le portail ne la
voit pas : le client ne lit jamais ce que son ouverture a écrit au fil.

⚠ Le fan-out recopie l'origine sur chaque jumeau (recopie par défaut des champs
stockés, ``_fanout_child_vals``) : chaque lien individuel rapporte ses
ouvertures et ses téléchargements à la même fiche. La note d'envoi, elle, part
une fois, du parent, et nomme tout le lot.
"""
import logging

from markupsafe import Markup

from odoo import api, fields, models
from odoo.exceptions import AccessError
from odoo.tools import email_normalize, format_date

_logger = logging.getLogger(__name__)

# Les entrées du journal recopiées au fil de la fiche d'origine, en plus de
# l'ouverture (`audience_joined`, `message_revealed`) et des téléchargements.
# L'envoi lui-même n'y est pas : `_activate` l'écrit, il connaît tout le lot.
ORIGIN_LIFECYCLE = (
    "expired", "extended", "suspended", "reactivated",
    "audience_resent", "audience_reminded", "emailed", "zk_link_failed",
)
# Ces deux acteurs ne sont personne : la machine elle-même.
SYSTEM_ACTORS = ("system", "abuse_report")
# Des modèles qui ont un fil, mais où une note d'origine n'aurait aucun sens :
# le transfert lui-même et ses satellites.
ORIGIN_EXCLUDED_PREFIXES = ("secure.transfer",)


def origin_model_ok(env, model_name):
    """Vrai quand ``model_name`` peut porter l'origine d'un envoi : un modèle
    connu, persistant, avec un fil (``mail.thread``), hors du module."""
    if not model_name or model_name not in env:
        return False
    if model_name.startswith(ORIGIN_EXCLUDED_PREFIXES):
        return False
    Model = env[model_name]
    return (
        not Model._transient
        and not Model._abstract
        and isinstance(Model, env.registry["mail.thread"])
    )


class SecureTransfer(models.Model):
    _inherit = "secure.transfer"

    # Pas de `copy=False` qui servirait à quelque chose : la recopie du
    # fan-out lit tous les champs stockés, et c'est voulu (voir l'en-tête).
    origin_model = fields.Char(
        string="Origin model",
        readonly=True,
        copy=False,
        index=True,
        help="Technical name of the record this transfer was sent from.",
    )
    origin_res_id = fields.Many2oneReference(
        string="Origin record ID",
        model_field="origin_model",
        readonly=True,
        copy=False,
        index=True,
    )
    origin_ref = fields.Reference(
        string="Sent from",
        selection="_selection_origin_model",
        compute="_compute_origin_ref",
        help="The record this transfer was composed from. Every step of the "
             "transfer (send, opening, downloads, end) is noted on its "
             "chatter.",
    )

    @api.model
    def _selection_origin_model(self):
        models_ = self.env["ir.model"].sudo().search([("is_mail_thread", "=", True)])
        return [(m.model, m.name) for m in models_]

    # 🔴 `readonly` ne vaut que pour la vue : un gestionnaire (ACL complète)
    # pourrait viser par RPC une fiche qu'il ne lit pas, et y faire écrire des
    # notes en sudo. L'origine ne se pose que par le code (l'assistant crée en
    # sudo ; le fan-out recopie en sudo).
    _ORIGIN_FIELDS = ("origin_model", "origin_res_id")

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su and any(
                f in vals for vals in vals_list for f in self._ORIGIN_FIELDS):
            raise AccessError(
                self.env._("The origin of a transfer is set by Odoo only."))
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.su and any(f in vals for f in self._ORIGIN_FIELDS):
            raise AccessError(
                self.env._("The origin of a transfer is set by Odoo only."))
        return super().write(vals)

    @api.depends("origin_model", "origin_res_id")
    @api.depends_context("uid")
    def _compute_origin_ref(self):
        # Montrée à qui peut LIRE la fiche, et à personne d'autre : un champ
        # Reference rendu à un usager sans droit lèverait à l'ouverture du
        # formulaire, et un nom de fiche est déjà une information.
        for rec in self:
            record = rec._origin_record()
            rec.origin_ref = (
                f"{record._name},{record.id}"
                if record and record.with_env(self.env).has_access("read")
                else False
            )

    # ------------------------------------------------------------------ origin
    def _origin_record(self):
        """La fiche d'origine (en sudo), ou None : aucune, modèle disparu,
        fiche effacée."""
        self.ensure_one()
        rec = self.sudo()
        if not rec.origin_res_id or not origin_model_ok(self.env, rec.origin_model):
            return None
        record = self.env[rec.origin_model].sudo().browse(rec.origin_res_id)
        return record.exists() or None

    def _origin_lang(self):
        """Les notes se lisent dans la langue de qui a composé l'envoi : un
        téléchargement arrive par la page publique, dans la langue du client,
        et la note doit pourtant parler à l'équipe."""
        self.ensure_one()
        rec = self.sudo()
        admin = self.env.ref("base.user_admin").sudo()
        return rec.operator_id.lang or admin.lang or "en_US"

    def _origin_author(self):
        """L'auteur d'une note : l'usager interne qui agit, sinon OdooBot (un
        client sur la page publique, une tâche planifiée)."""
        user = self.env.user
        if user._is_internal() and not user._is_superuser():
            return user.partner_id
        return self.env.ref("base.partner_root")

    def _origin_link(self):
        self.ensure_one()
        return Markup(
            '<a href="#" data-oe-model="secure.transfer" data-oe-id="%s">%s</a>'
        ) % (self.id, self.sudo().name)

    def _origin_post(self, body, author=None):
        """Déposer ``body`` au fil de la fiche d'origine, en note interne.
        Toujours appelée sous `_origin_safely`."""
        self.ensure_one()
        record = self._origin_record()
        if not record:
            return False
        record.with_context(mail_create_nosubscribe=True)._message_log(
            body=body,
            author_id=(author or self._origin_author()).id,
        )
        return True

    def _origin_env(self):
        return self.with_context(lang=self._origin_lang()).env

    def _origin_actor(self, actor):
        """Qui a agi, en clair pour l'équipe : l'identité du journal, sinon le
        seul destinataire possible de ce lien, sinon « un destinataire »."""
        env = self._origin_env()
        if actor and actor not in SYSTEM_ACTORS:
            return actor
        rec = self.sudo()
        if rec.fanout_recipient:
            return rec.fanout_recipient
        emails = [e for e in (rec.recipient_emails or "").replace(";", ",").split(",")
                  if e.strip()]
        if len(emails) == 1:
            return email_normalize(emails[0]) or emails[0].strip()
        return env._("A recipient")

    def _origin_first(self, entry, same_file=False):
        """Vrai quand ``entry`` est la PREMIÈRE de son espèce pour cet acteur
        (et ce fichier) : un client qui télécharge trois fois le même PDF
        n'écrit qu'une note."""
        domain = [
            ("transfer_id", "=", self.id),
            ("action", "=", entry.action),
            ("actor", "=", entry.actor or False),
            ("id", "<", entry.id),
        ]
        if same_file:
            domain.append(("file_id", "=", entry.file_id.id or False))
        Log = self.env["secure.transfer.access.log"].sudo()
        return not Log.search_count(domain, limit=1)

    # ------------------------------------------------------------------ mirror
    def _log(self, action, file=None, ip=None, ua=None, actor=None, note=None):
        entry = super()._log(action, file=file, ip=ip, ua=ua, actor=actor, note=note)
        if entry and self.sudo().origin_model:
            self._origin_safely(self._origin_mirror, entry)
        return entry

    def _origin_safely(self, method, *args):
        """Appeler ``method`` sans que rien n'en remonte : la note est un
        miroir, le geste qui l'a fait naître (un téléchargement, une écriture
        du journal, un envoi) ne doit jamais tomber avec elle."""
        cr = self.env.cr
        # Hors du `try`, et c'est voulu. En Odoo 18, `cr.flush()` écrit ce qui
        # attend ET exécute les hooks de pré-commit (le suivi des champs, ceux
        # des autres modules) ; le point de sauvegarde le referait en entrant.
        # Fait ici, une erreur du geste lui-même remonte au lieu d'être avalée
        # comme un échec de la note. Et l'annulation du point de sauvegarde
        # (`cr.clear()`) ne vide plus que ce que la note a posé.
        # ⚠ Ne pas « remettre » les hooks après un échec : ils ont déjà tourné,
        # ils tourneraient une seconde fois au commit (suivi en double).
        cr.flush()
        try:
            with cr.savepoint():
                return method(*args)
        except Exception:  # un miroir ne bloque jamais la preuve
            _logger.exception(
                "bf_securetransfer : note d'origine non déposée pour %s (%s,%s)",
                self.sudo().name, self.sudo().origin_model, self.sudo().origin_res_id)
            return False

    def _origin_mirror(self, entry):
        """La note d'une entrée du journal, quand elle en mérite une."""
        self.ensure_one()
        action = entry.action
        env = self._origin_env()
        link = self._origin_link()
        who = self._origin_actor(entry.actor)
        body = None
        if action == "audience_joined":
            body = Markup(env._(
                "%(who)s entered their code and opened %(transfer)s."
            )) % {"who": who, "transfer": link}
        elif action == "message_revealed":
            if self._origin_first(entry):
                body = Markup(env._("%(who)s read the message of %(transfer)s.")) % {
                    "who": who, "transfer": link}
        elif action == "download":
            if self._origin_first(entry, same_file=True):
                body = Markup(env._(
                    "%(who)s downloaded “%(file)s” (%(transfer)s)."
                )) % {
                    "who": who,
                    "file": entry.file_id.filename or entry.note or "?",
                    "transfer": link,
                }
        elif action in ORIGIN_LIFECYCLE:
            # Un `emailed` sans acteur est l'envoi lui-même, déjà annoncé par
            # `_activate` ; par « system », la remise du lien complet d'un
            # message seul, qui suit cet envoi. Seul un renvoi à la main (un
            # usager) mérite une note. Un lien NON remis (`zk_link_failed`),
            # lui, s'écrit toujours : le fil annonçait « envoyé ».
            # ⚠ Pas de dédoublonnage de `expired` : une prolongation rouvre un
            # lien expiré, et sa seconde expiration doit se lire au fil.
            if action == "emailed" and (
                    not entry.actor or entry.actor in SYSTEM_ACTORS):
                return
            label = dict(
                self.env["secure.transfer.access.log"]._fields["action"]
                ._description_selection(env)
            ).get(action, action)
            body = Markup(env._("%(transfer)s: %(event)s")) % {
                "transfer": link, "event": label}
            if entry.note:
                body += Markup(" (%s)") % entry.note
            body += Markup(".")
        if body:
            self._origin_post(body)

    # ------------------------------------------------------------------ send
    def _activate(self):
        # Le lot complet, lu AVANT la fente : elle réécrit qui ce lien sert.
        recipients = self.sudo().recipient_emails
        res = super()._activate()
        if self.sudo().origin_model:
            self._origin_safely(self._origin_note_sent, recipients)
        return res

    def _origin_note_sent(self, recipients):
        self.ensure_one()
        rec = self.sudo()
        env = self._origin_env()
        link = self._origin_link()
        user = self.env.user if self.env.user._is_internal() else rec.operator_id
        what = []
        files = len(rec.file_ids)
        if files:
            what.append(env._("%s file(s)", files))
        if rec.message_zk or (rec.message or "").strip():
            what.append(env._("a message"))
        # La date du lieu de qui a envoyé : en UTC, un lien qui expire à
        # 20 h à Montréal s'annoncerait pour le lendemain.
        expiry = "-"
        if rec.expiry_date:
            local = fields.Datetime.context_timestamp(
                rec.with_context(tz=rec.operator_id.tz or self.env.user.tz or "UTC"),
                rec.expiry_date)
            expiry = format_date(env, local.date(), lang_code=env.lang)
        if rec.audience_mode == "open":
            body = Markup(env._(
                "%(transfer)s sent by %(user)s as an open link (%(what)s), "
                "available until %(expiry)s: the link goes back to the sender, "
                "who shares it; each visitor identifies themselves with a "
                "code.")) % {
                "transfer": link, "user": user.name or rec.sender_name,
                "what": ", ".join(what) or "-", "expiry": expiry}
        elif rec.zk_delivery == "manual":
            body = Markup(env._(
                "%(transfer)s prepared by %(user)s for %(to)s (%(what)s), "
                "available until %(expiry)s: no email, the sender hands the "
                "link over.")) % {
                "transfer": link, "user": user.name or rec.sender_name,
                "to": recipients or "-", "what": ", ".join(what) or "-",
                "expiry": expiry}
        else:
            sms = rec.recipient_otp_channel == "sms"
            channel = env._("by SMS") if sms else env._("by email")
            body = Markup(env._(
                "%(transfer)s sent securely to %(to)s by %(user)s (%(what)s), "
                "available until %(expiry)s. The recipient opens it with a "
                "code sent %(channel)s.")) % {
                "transfer": link, "to": recipients or "-",
                "user": user.name or rec.sender_name,
                "what": ", ".join(what) or "-", "expiry": expiry,
                "channel": channel}
            rec.invalidate_recordset(["fanout_count"])
            if rec.fanout_count:
                body += Markup(" ") + env._(
                    "Each recipient has their own link (%s links).", rec.fanout_count)
        self._origin_post(body, author=user.partner_id or None)

    def action_keep_draft(self, actor=None):
        # Une fois : rappeler la méthode sur un brouillon déjà gardé ne fait
        # rien au journal, et ne doit rien écrire au fil non plus.
        already = self.sudo().draft_kept
        res = super().action_keep_draft(actor=actor)
        if not already and self.sudo().origin_model:
            self._origin_safely(self._origin_note_draft)
        return res

    def _origin_note_draft(self):
        self.ensure_one()
        env = self._origin_env()
        return self._origin_post(Markup(env._(
            "%(transfer)s prepared as a draft for %(to)s: nothing has left "
            "yet.")) % {
            "transfer": self._origin_link(),
            "to": self.sudo().recipient_emails or "-"})
