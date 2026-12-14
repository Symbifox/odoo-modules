import base64
import csv
import io
import logging
import operator
import re
import unicodedata
from datetime import timezone
from xml.etree.ElementTree import Element, SubElement, tostring

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

from .sms_societe import refuser_la_societe

_logger = logging.getLogger(__name__)


class SmsArchiveThread(models.Model):
    _name = "sms.archive.thread"
    _description = "SMS conversation thread"
    _order = "last_message_date desc nulls last, id desc"

    phone_raw = fields.Char(
        string="Original number",
        help="Number as read in the export XML file",
    )
    phone_normalized = fields.Char(
        string="Phone (E.164)",
        required=True,
        index=True,
        help="Normalized number used as the grouping key",
    )
    contact_name = fields.Char(
        string="Contact name",
        help="Last known name from the XML file",
    )
    partner_id = fields.Many2one(
        comodel_name="res.partner",
        string="Odoo contact",
        help="Link to an Odoo contact (automatic matching by phone)",
    )
    owner_id = fields.Many2one(
        comodel_name="res.users",
        string="Owner",
        required=True,
        default=lambda self: self.env.uid,
        index=True,
    )
    line_id = fields.Many2one(
        comodel_name="sms.archive.line",
        string="Origin line",
        index=True,
        ondelete="set null",
        help="Line (DID) on which this conversation was opened. It "
             "decides the sharing: users of this line see the thread, "
             "unless it is marked \"Confidential\".",
    )
    # La société de la ligne d'origine, suivie quand elle change
    # (champ lié stocké, index pour la règle multi-sociétés). Vide pour un fil
    # sans ligne (archive Android importée) : visible quelle que soit la société
    # cochée, toujours sous les règles de propriétaire. Un fil importé qui reçoit
    # une ligne au premier texto prend sa société ; ses vieux messages, eux,
    # restent sans société. Un fil est aussi visible sous une société cochée
    # dont il porte au moins un message (règle sms_thread_rule_company).
    company_id = fields.Many2one(
        related="line_id.company_id",
        store=True,
        index=True,
        string="Company",
        help="Company of the origin line. Empty for a conversation without a "
             "line (imported archive): it shows whatever company is selected. "
             "A conversation also shows under a selected company that one of "
             "its messages belongs to.",
    )
    # La feuille de la
    # règle du fil « un de ses messages est d'une société cochée ». Elle était
    # écrite ('message_ids.company_id', 'in', company_ids) : la recherche la
    # traduit en une sous-requête SQL, mais la LECTURE d'un fil
    # (``_check_access`` d'Odoo, appelé par ``fetch``) l'évalue en Python par
    # ``filtered_domain`` : tous les messages des fils lus sont chargés, puis
    # leur société, un par un (de quelques dixièmes de seconde à plusieurs
    # secondes par page de liste quand les fils portent des dizaines de
    # milliers de messages, la feuille presque à elle seule). Même sens, autre forme : ce champ NON stocké rend
    # les sociétés des messages du fil, toutes lignes confondues, sans les
    # règles de qui lit (comme ``filtered_domain``, qui tourne en sudo), en UNE
    # requête par lot de fils ; sa recherche rend le domaine d'avant, donc la
    # même sous-requête SQL. Non stocké, il n'a rien à tenir à jour : il se
    # relit de la table à chaque transaction, et l'ORM l'invalide dans la
    # transaction quand un message est créé, déplacé, supprimé ou change de
    # société (dépendance ``message_ids.company_id``).
    message_company_ids = fields.Many2many(
        comodel_name="res.company",
        string="Companies of its messages",
        compute="_compute_message_company_ids",
        search="_search_message_company_ids",
        # Il ne sert qu'à la règle (évaluée en mode sudo, que les groupes d'un
        # champ n'arrêtent pas) : un usager n'a pas à lire par RPC les sociétés
        # de messages qu'il ne lit pas.
        groups="base.group_system",
        help="Companies of the messages of this conversation, whatever their line "
             "(the conversation also shows under these companies).",
    )
    active = fields.Boolean(
        string="Active",
        default=True,
    )
    is_hidden = fields.Boolean(
        string="Confidential",
        default=False,
        help="Hide this thread from MCP searches and lists, and keep it "
             "for its owner only even when the line is shared.",
    )
    is_pinned = fields.Boolean(
        string="Pinned",
        default=False,
        help="Keep this thread at the top of the Messaging list.",
    )
    message_ids = fields.One2many(
        comodel_name="sms.archive.message",
        inverse_name="thread_id",
        string="Messages",
    )
    task_ids = fields.Many2many(
        comodel_name="project.task",
        relation="sms_thread_task_rel",
        column1="thread_id",
        column2="task_id",
        string="Linked tasks",
    )
    # Pluriel depuis la 5.13.0 : une conversation peut concerner plusieurs
    # dossiers à la fois (le même client écrit pour deux mandats en cours), et
    # le suivi ne pouvait en nourrir qu'un seul. Chaque nouveau message part
    # dans le chatter de CHACUNE des tâches listées ici.
    auto_post_task_ids = fields.Many2many(
        comodel_name="project.task",
        relation="sms_thread_auto_task_rel",
        column1="thread_id",
        column2="task_id",
        string="Followed in tasks",
        help="Each new message in this conversation is automatically "
             "relayed to the chatter of these tasks. Only applies to "
             "messages that arrive afterwards, never to a retroactive "
             "import.",
    )
    call_ids = fields.One2many(
        comodel_name="call.archive.call",
        inverse_name="thread_id",
        string="Calls",
    )
    link_ids = fields.One2many(
        comodel_name="sms.archive.link",
        inverse_name="thread_id",
        string="Links",
        help="Which message (or which call) of this conversation went to "
             "which record.",
    )

    # Agrégat stocké de TOUT le fil (toutes lignes, toutes
    # sociétés). Il sert au code (liste de la Messagerie, messages cachés), plus
    # aux vues de gestion, qui lisent visible_message_count.
    message_count = fields.Integer(
        string="Number of messages (whole thread)",
        compute="_compute_message_stats",
        store=True,
    )
    last_message_date = fields.Datetime(
        string="Last message",
        compute="_compute_message_stats",
        store=True,
    )
    # Calculé POUR LA PERSONNE qui lit, jamais stocké. Stocké, il porterait
    # le dernier message du fil quelle que soit sa ligne, lignes privées et
    # imports privés compris.
    last_message_preview = fields.Char(
        string="Preview",
        compute="_compute_last_message_preview",
    )

    call_count = fields.Integer(
        string="Number of calls",
        compute="_compute_call_stats",
        store=True,
    )
    last_call_date = fields.Datetime(
        string="Last call",
        compute="_compute_call_stats",
        store=True,
    )
    unread_count = fields.Integer(
        string="Unread (whole thread)",
        compute="_compute_unread_count",
        store=True,
    )
    # Ce que les vues de
    # gestion affichent (colonnes « Non lus » et « Messages », lignes en gras,
    # filtre « Non lus », bouton « Messages » de la fiche) suit le sélecteur de
    # société, avec la frontière de la Messagerie et du tableau de bord : les
    # règles de qui lit, un message prend la société de SA ligne, un message
    # sans société se voit partout. Les agrégats stockés ci-dessus comptaient
    # tout le fil, messages d'une société décochée compris. Un champ stocké ne
    # peut pas dépendre du contexte : calcul NON stocké (deux agrégats SQL par
    # page de liste) et recherche par méthode (filtre « Non lus »). Non stockés,
    # ils ne se trient pas : la liste garde son ordre (dernier message).
    # Libellés distincts de ``message_ids`` (« Messages ») : Odoo avertit à
    # chaque chargement de deux champs au même libellé. Les colonnes et le
    # bouton gardent « Messages » et « Non lus » par l'attribut ``string`` des vues.
    visible_message_count = fields.Integer(
        string="Visible messages",
        compute="_compute_visible_counts",
        search="_search_visible_message_count",
        compute_sudo=False,
        help="Messages of this conversation you can read under the selected companies.",
    )
    visible_unread_count = fields.Integer(
        string="Visible unread",
        compute="_compute_visible_counts",
        search="_search_visible_unread_count",
        compute_sudo=False,
        help="Unread incoming messages of this conversation you can read under the "
             "selected companies.",
    )

    display_name = fields.Char(
        compute="_compute_display_name",
    )

    _sql_constraints = [
        (
            "phone_owner_uniq",
            "UNIQUE(phone_normalized, owner_id)",
            "A thread already exists for this number and this owner.",
        ),
    ]

    @api.depends("message_ids", "message_ids.date_sent", "message_ids.body")
    def _compute_message_stats(self):
        for thread in self:
            messages = thread.message_ids.sorted("date_sent", reverse=True)
            thread.message_count = len(messages)
            thread.last_message_date = messages[0].date_sent if messages else False

    @api.depends("message_ids", "message_ids.body")
    # Les sociétés cochées décident aussi de ce qu'on lit.
    @api.depends_context("uid", "allowed_company_ids")
    def _compute_last_message_preview(self):
        """Le dernier message que la personne courante peut LIRE (ses règles)."""
        reels = self.filtered("id")
        stats = self._scoped_thread_stats(reels) if reels else {}
        for thread in self:
            thread.last_message_preview = (stats.get(thread.id) or {}).get("preview") or False

    @api.depends("call_ids", "call_ids.date")
    def _compute_call_stats(self):
        for thread in self:
            calls = thread.call_ids.sorted("date", reverse=True)
            thread.call_count = len(calls)
            thread.last_call_date = calls[0].date if calls else False

    @api.depends("message_ids.is_read", "message_ids.direction")
    def _compute_unread_count(self):
        for thread in self:
            thread.unread_count = len(thread.message_ids.filtered(
                lambda m: m.direction == "in" and not m.is_read
            ))

    # Tout ce que lit la règle des messages (propriétaire, collègues de la
    # ligne, fil confidentiel, société) : sans ces dépendances, un compte relu
    # dans la même transaction après un changement de partage restait l'ancien.
    @api.depends("message_ids", "message_ids.is_read", "message_ids.direction",
                 "message_ids.company_id", "message_ids.owner_id",
                 "message_ids.line_id.user_ids", "is_hidden")
    @api.depends_context("uid", "allowed_company_ids")
    def _compute_visible_counts(self):
        """Comptes LISIBLES par qui lit, sous ses règles et ses sociétés cochées."""
        reels = self.filtered("id")
        comptes = self._comptes_visibles(reels) if reels else {}
        for thread in self:
            visibles, non_lus = comptes.get(thread.id, (0, 0))
            thread.visible_message_count = visibles
            thread.visible_unread_count = non_lus

    @api.depends("message_ids.company_id")
    def _compute_message_company_ids(self):
        """Sociétés des messages de chaque fil, lues en une requête (sans règles)."""
        reels = self.filtered("id")
        par_fil = {}
        if reels:
            # La société d'un message est un calcul stocké (sa ligne) : ce qui
            # attend encore d'être calculé ou écrit doit être en base avant la
            # requête.
            self.env["sms.archive.message"].flush_model(["thread_id", "company_id"])
            self.env.cr.execute(
                "SELECT thread_id, array_agg(DISTINCT company_id) FROM sms_archive_message"
                " WHERE thread_id = ANY(%s) AND company_id IS NOT NULL GROUP BY thread_id",
                [reels.ids])
            par_fil = dict(self.env.cr.fetchall())
        for thread in self:
            thread.message_company_ids = [(6, 0, par_fil.get(thread.id) or [])]

    def _search_message_company_ids(self, operateur, valeur):
        """La feuille de la règle, telle qu'elle était : même sous-requête SQL.
        Seuls « in » et « = » (une société ou une liste) ont le même sens en SQL
        et en Python ; les autres sont refusés plutôt que traduits à moitié."""
        if operateur not in ("in", "=") or isinstance(valeur, bool) or valeur is None:
            raise UserError(self.env._(
                'The companies of the messages of a conversation can only be searched '
                'with "in" or "=" and a company.'))
        # Écrite « message_ids.company_id » dans la règle, la feuille faisait
        # vider par Odoo (``_flush_search``) les sociétés de messages en
        # attente avant la requête ; un champ non stocké ne le déclenche pas.
        # Sans ce vidage, un texto tout juste reçu (société pas encore écrite)
        # ne rendait pas son fil visible dans la même transaction.
        self.env["sms.archive.message"].flush_model(["thread_id", "company_id"])
        return [("message_ids.company_id", operateur, valeur)]

    _COMPARER_UN_COMPTE = {
        "=": operator.eq, "!=": operator.ne, "<": operator.lt,
        "<=": operator.le, ">": operator.gt, ">=": operator.ge,
    }

    def _search_visible_message_count(self, operateur, valeur):
        return self._domaine_par_compte_visible(operateur, valeur, non_lus=False)

    def _search_visible_unread_count(self, operateur, valeur):
        return self._domaine_par_compte_visible(operateur, valeur, non_lus=True)

    def _domaine_par_compte_visible(self, operateur, valeur, non_lus):
        """Domaine sur ``id`` des fils dont le compte LISIBLE vérifie la
        comparaison. Un agrégat des messages lisibles (règles et sociétés
        cochées de qui cherche) ; un fil absent de l'agrégat compte 0, d'où
        « id not in » quand 0 répond lui-même (« = 0 », « < 3 »)."""
        comparer = self._COMPARER_UN_COMPTE.get(operateur)
        if comparer is None or isinstance(valeur, bool) \
                or not isinstance(valeur, (int, float)):
            raise UserError(self.env._(
                "This count can only be compared with a number (=, !=, <, <=, >, >=)."))
        domaine = [("thread_id", "!=", False)]
        if non_lus:
            domaine += [("direction", "=", "in"), ("is_read", "=", False)]
        comptes = {
            fil.id: n for fil, n in self.env["sms.archive.message"]._read_group(
                domaine, ["thread_id"], ["__count"])
        }
        if comparer(0, valeur):
            return [("id", "not in", [i for i, n in comptes.items() if not comparer(n, valeur)])]
        return [("id", "in", [i for i, n in comptes.items() if comparer(n, valeur)])]

    @api.depends("contact_name", "partner_id", "phone_normalized")
    def _compute_display_name(self):
        for thread in self:
            name = thread.contact_name or (
                thread.partner_id.name if thread.partner_id else False
            )
            if name:
                thread.display_name = f"{name} ({thread.phone_normalized})"
            else:
                thread.display_name = thread.phone_normalized or "?"

    # Champs qu'un lecteur partagé ne doit pas pouvoir toucher : ils décident de
    # QUI voit le fil. Sans ce garde-fou, un collègue ayant accès en écriture au
    # fil (pour marquer lu, archiver, épingler) pourrait s'en déclarer
    # propriétaire et hériter de tout l'historique.
    _OWNER_ONLY_FIELDS = ("owner_id", "line_id", "is_hidden")

    def _verifier_la_ligne(self, vals_list, creation=False):
        """Hors mode sudo, la ligne
        d'un fil n'est qu'une ligne que son PROPRIÉTAIRE peut employer
        (``_is_usable_by`` : la sienne, une ligne qui lui est partagée, ou toute
        ligne d'une société qu'il a s'il est gestionnaire). La société du fil
        est celle de sa ligne (champ lié) : le propriétaire, par RPC, posait son
        fil sur la ligne d'un autre usager ou d'une autre société, et le fil en
        prenait la société. Retirer la ligne d'un fil qui en a une change aussi
        sa société : refusé de même. Réécrire la ligne qu'un fil porte déjà ne
        change rien : permis.

        À la création, le propriétaire est celui des valeurs, sinon le défaut ;
        à l'écriture, celui des valeurs s'il change avec la ligne, sinon celui
        de chaque fil. Webhook, ingestion, envoi, livraison locale et
        ``_get_or_create`` passent en sudo après avoir jugé la ligne pour
        l'appelant ; l'import crée ses fils sans ligne."""
        if self.env.su:
            return
        Line = self.env["sms.archive.line"].sudo()
        Users = self.env["res.users"].sudo()
        for vals in vals_list:
            if "line_id" not in vals:
                continue
            ligne = Line.browse(vals["line_id"] or ()).exists()
            if creation:
                if not vals["line_id"]:
                    continue  # un fil sans ligne (import) : sans société
                owner = vals.get("owner_id") or self.default_get(["owner_id"]).get("owner_id")
                proprietaires = Users.browse(owner or self.env.uid)
            else:
                fils = self.sudo().filtered(lambda f, ligne=ligne: f.line_id != ligne)
                if not fils:
                    continue  # la ligne ne change pas
                proprietaires = (Users.browse(vals["owner_id"]) if vals.get("owner_id")
                                 else fils.owner_id)
            if not ligne or any(not ligne._is_usable_by(u) for u in proprietaires):
                raise AccessError(self.env._(
                    "A conversation can only be held on a line its owner can use: "
                    "the conversation takes the company of its line."))

    @api.model_create_multi
    def create(self, vals_list):
        refuser_la_societe(self, vals_list)
        # Les défauts du contexte (default_line_id, ir.default) ne sont
        # pas dans vals_list ; la garde les lit (sans rien écrire).
        defauts = {} if self.env.su else self.default_get(["line_id"])
        self._verifier_la_ligne(
            [vals if "line_id" in vals else {**vals, **defauts} for vals in vals_list],
            creation=True)
        threads = super().create(vals_list)
        # Un fil neuf sans fiche ni nom prend celui que lui donnent les carnets
        # personnels de son propriétaire (bf_dav_server), s'il en a. Ici et non
        # dans _get_or_create : l'import XML crée ses fils directement.
        # Seul le propriétaire, ou le serveur (ingestion, en sudo), fait lire SES
        # carnets : qui crée un fil au nom d'un autre n'y lit pas son carnet.
        a_nommer = threads
        if not self.env.su:
            a_nommer = threads.filtered(lambda t: t.owner_id == self.env.user)
        a_nommer._fill_name_from_dav_books()
        return threads

    def write(self, vals):
        """Auto-update contact_name when partner_id is set."""
        refuser_la_societe(self, [vals])
        self._verifier_la_ligne([vals])
        locked = [f for f in self._OWNER_ONLY_FIELDS if f in vals]
        if locked and not self.env.su:
            uid = self.env.uid
            if not self.env.user.has_group("bf_sms_archive.group_sms_manager"):
                foreign = self.sudo().filtered(lambda t: t.owner_id.id != uid)
                if foreign:
                    raise UserError(self.env._(
                        "Only a conversation's owner can change its "
                        "owner, line or confidentiality."
                    ))
        res = super().write(vals)
        if "partner_id" in vals and vals["partner_id"]:
            for thread in self:
                if thread.partner_id and thread.partner_id.name:
                    super(SmsArchiveThread, thread).write(
                        {"contact_name": thread.partner_id.name}
                    )
            self._push_phone_to_partner()
        return res

    # ── Report du numéro vers la fiche contact ─────────────────────

    #: Champs de res.partner qui peuvent déjà porter le numéro du fil.
    _PARTNER_PHONE_FIELDS = ("mobile", "phone")

    @staticmethod
    def _phone_key(raw):
        """Clé de comparaison de deux numéros : les 10 derniers chiffres.

        Même règle que l'appariement automatique du module — elle rapproche
        « +1 514 555-0101 », « (514) 555-0101 » et « 5145550101 ».
        """
        digits = re.sub(r"\D", "", raw or "")
        return digits[-10:] if len(digits) >= 10 else digits

    def _push_phone_to_partner(self):
        """Inscrit le numéro du fil dans la fiche du contact rattaché (Mobile).

        Rattacher un fil à un contact, c'est affirmer « ce numéro, c'est lui ».
        L'information doit donc vivre dans la fiche : autrement le numéro reste
        introuvable depuis le CRM, et le prochain fil ouvert sur ce numéro ne se
        rattache pas tout seul. Un numéro qui échange des SMS est un mobile,
        d'où le champ.

        Trois cas, un seul écrit :
        - le contact ne porte pas le numéro et son Mobile est libre → on l'inscrit ;
        - il le porte déjà (Mobile ou Téléphone, quel que soit le formatage) → rien ;
        - son Mobile porte un AUTRE numéro → on n'écrase jamais, on laisse une
          note au chatter pour qu'un humain tranche.

        Le report est un service rendu, pas une condition du rattachement : un
        utilisateur sans droit d'écriture sur les contacts lie quand même son
        fil, le report est simplement sauté.
        """
        for thread in self:
            partner = thread.partner_id
            key = self._phone_key(thread.phone_normalized)
            if not partner or not key:
                continue
            if any(self._phone_key(partner[f]) == key for f in self._PARTNER_PHONE_FIELDS):
                continue
            # Point de reprise : ni un refus de droits ni une contrainte posée par
            # un autre module sur res.partner ne doit faire échouer le
            # rattachement lui-même, ni laisser la transaction en plan.
            try:
                with self.env.cr.savepoint():
                    if partner.mobile:
                        partner.message_post(
                            body=Markup(self.env._(
                                "<p>SMS conversation linked from the "
                                "number <strong>%s</strong>, which is not "
                                "on this record (the mobile on file is "
                                "<strong>%s</strong>). Number not copied "
                                "so as not to overwrite anything.</p>"
                            )) % (thread.phone_normalized, partner.mobile),
                            subtype_xmlid="mail.mt_note",
                        )
                    else:
                        partner.write({"mobile": thread.phone_normalized})
                        partner.message_post(
                            body=Markup(self.env._(
                                "<p>Mobile <strong>%s</strong> added from "
                                "SMS Messaging.</p>"
                            )) % thread.phone_normalized,
                            subtype_xmlid="mail.mt_note",
                        )
            except AccessError:
                _logger.info(
                    "Report du numéro du fil %s vers le contact %s sauté : droits insuffisants.",
                    thread.id, partner.id,
                )
            except Exception:  # noqa: BLE001 — voir le commentaire ci-dessus
                _logger.warning(
                    "Report du numéro du fil %s vers le contact %s échoué.",
                    thread.id, partner.id, exc_info=True,
                )

    def action_view_messages(self):
        """Open messages for this thread."""
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Messages: %s", self.display_name),
            "res_model": "sms.archive.message",
            "views": [[False, "list"], [False, "form"]],
            "domain": [("thread_id", "=", self.id)],
            "context": {"default_thread_id": self.id},
        }

    def action_view_calls(self):
        """Open calls for this thread."""
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Calls: %s", self.display_name),
            "res_model": "call.archive.call",
            "views": [[False, "list"], [False, "form"]],
            "domain": [("thread_id", "=", self.id)],
            "context": {"default_thread_id": self.id},
        }

    def action_match_partner(self):
        """Try to match this thread's phone number to an Odoo contact."""
        self.ensure_one()
        phone = self.phone_normalized
        if not phone:
            return
        partner = self._match_partner(phone)
        if partner:
            self.partner_id = partner

    @api.model
    def _match_partner(self, phone):
        """Le contact qui porte ce numéro, ou rien s'il n'y en a pas UN seul.

        Les fiches gardent le numéro tel qu'on l'a tapé (« 418 555-0101 ») :
        un ``ilike`` sur les dix chiffres ne le trouvait jamais. On compare donc
        les dix derniers chiffres de chaque côté, comme ``_phone_key``.

        Un rattachement affirme « ce numéro, c'est lui » : plusieurs fiches pour
        un même numéro ne désignent personne, sauf quand c'est le standard d'une
        entreprise inscrit sur sa fiche et sur celles de ses employés. Le fil va
        alors à l'entreprise.

        Seules les fiches actives comptent : une fiche archivée garde souvent un
        numéro réattribué depuis. L'unicité se juge sur TOUTES les fiches
        actives, pas sur celles que l'appelant voit : sinon deux fiches de deux
        sociétés deviendraient « une seule » pour qui n'en voit qu'une. La fiche
        retenue n'est rendue que si l'appelant peut la lire (le chemin
        d'ingestion passe par sudo)."""
        Partner = self.env["res.partner"]
        key = self._phone_key(phone)
        if len(key) < 10:
            return Partner
        Partner.flush_model(["phone", "mobile", "active"])
        self.env.cr.execute(
            """SELECT id FROM res_partner
                WHERE active
                  AND (right(regexp_replace(coalesce(mobile, ''), '\\D', '', 'g'), 10) = %s
                       OR right(regexp_replace(coalesce(phone, ''), '\\D', '', 'g'), 10) = %s)""",
            (key, key),
        )
        partners = Partner.sudo().browse([r[0] for r in self.env.cr.fetchall()])
        if len(partners) > 1:
            company = partners.commercial_partner_id
            if not (len(company) == 1 and company in partners):
                return Partner
            partners = company
        if not partners:
            return Partner
        return Partner.with_context(active_test=True).search([("id", "in", partners.ids)])

    # ── Nom tiré des carnets personnels (bf_dav_server, facultatif) ──

    #: Noms qui n'en sont pas : l'export XML du téléphone écrit « (Unknown) »
    #: pour un numéro absent de ses contacts.
    _PLACEHOLDER_NAMES = ("(Unknown)",)

    def _has_real_name(self):
        """Vrai si le fil porte un nom, et pas le bouche-trou de l'export XML."""
        self.ensure_one()
        nom = (self.contact_name or "").strip()
        return bool(nom) and nom not in self._PLACEHOLDER_NAMES

    def _dav_name_allowed(self):
        """Vrai si le fil n'est lu que par son propriétaire (et les gestionnaires).

        Le nom vient d'un carnet PERSONNEL. Il ne s'écrit donc pas sur un fil
        que lisent les collègues d'une ligne partagée (même lecteurs que la règle
        d'enregistrement : le propriétaire du fil, plus ``line_id.user_ids`` tant
        que le fil n'est pas confidentiel) : ils liraient, un numéro à la fois,
        le carnet d'un autre. ``bf_sms_sans_carnets`` : posé quand c'est un
        autre que le propriétaire qui ouvre le fil (_fil_sur_la_ligne_d_autrui)."""
        self.ensure_one()
        if not self.owner_id or self.env.context.get("bf_sms_sans_carnets"):
            return False
        autres = self.line_id.user_ids - self.owner_id
        return bool(self.is_hidden or not autres)

    @api.model
    def _dav_books_available(self):
        """Vrai si les carnets d'adresses de bf_dav_server sont installés.

        Pas de dépendance au manifeste : bf_sms_archive est posé chez des
        locataires qui n'ont pas bf_dav_server. Sans lui, rien ne change."""
        return "bf.dav.card" in self.env and "bf.dav.addressbook" in self.env

    @staticmethod
    def _vcard_phone_keys(vcard):
        """Les clés (10 derniers chiffres) des lignes TEL d'une vCard.

        Lecture minimale, sans le parseur de bf_dav_server : déplier les lignes
        repliées, garder les propriétés TEL (avec ou sans groupe « item1. »),
        réduire la valeur à ses chiffres. Ni le nom ni le reste de la carte.

        La valeur est coupée au poste (« x12 », « ext. 12 », « poste 12 »,
        « ;ext=12 », « ,12 », « #12 ») : sinon ses chiffres décaleraient la clé
        et le numéro ne serait jamais reconnu."""
        keys = set()
        texte = re.sub(r"\r?\n[ \t]", "", vcard or "")
        for ligne in texte.splitlines():
            tete, sep, valeur = ligne.partition(":")
            if not sep:
                continue
            nom = tete.split(";", 1)[0].rsplit(".", 1)[-1].strip().upper()
            if nom != "TEL":
                continue
            valeur = valeur.strip()
            if valeur[:4].lower() == "tel:":
                valeur = valeur[4:]
            valeur = re.split(r"[^\W\d_]|[;,#]", valeur, maxsplit=1)[0]
            chiffres = re.sub(r"\D", "", valeur)
            if len(chiffres) >= 10:
                keys.add(chiffres[-10:])
        return keys

    @api.model
    def _dav_books_of(self, owner):
        """(carnets à soi, carnets partagés avec soi) : personnels et actifs.

        Seuls ceux-là sont lus pour nommer un fil de ``owner`` : jamais le carnet
        d'un collègue qui ne le lui a pas partagé, ni le carnet de l'entreprise
        (ses fiches sont des res.partner, que _match_partner trouve déjà).

        « Actif » est écrit dans le domaine : la montée appelle ce chemin avec
        active_test=False, qui rendrait sinon les carnets archivés. Le partage
        est celui que bf_dav_server sert aux appareils (_bf_dav_shared_for),
        pas une seconde définition tenue ici."""
        Book = self.env["bf.dav.addressbook"].sudo()
        own = Book.search([
            ("kind", "=", "personal"), ("owner_id", "=", owner.id),
            ("active", "=", True),
        ])
        shared = Book.browse()
        if hasattr(Book, "_bf_dav_shared_for"):
            partages = Book._bf_dav_shared_for(owner)
            shared = Book.browse([book.id for book, _niveau in partages]) - own
        return own, shared

    @api.model
    def _name_from_dav_books(self, phone, owner):
        """Le nom que les carnets personnels de ``owner`` donnent à ``phone``.

        Ses propres carnets d'abord, puis ceux qu'on lui partage. Un nom n'est
        rendu que s'il est UNIQUE dans le premier groupe qui connaît le numéro :
        deux cartes au même numéro sous deux noms différents ne désignent
        personne (même règle que _match_partner). Rien trouvé : chaîne vide.

        La réponse est gardée le temps du curseur (un import de milliers de
        messages redemande le même numéro à chaque message), et jetée dès que
        les cartes de ces carnets changent : compte, dernier id et somme des
        etags (l'etag est le sha1 de la vCard ; write_date ne suffirait pas, il
        ne bouge pas entre deux écritures d'une même transaction)."""
        if not owner or not self._dav_books_available():
            return ""
        key = self._phone_key(phone)
        if len(key) < 10:
            return ""
        owner_id = owner.id if hasattr(owner, "id") else owner
        owner = self.env["res.users"].sudo().browse(owner_id)
        own, shared = self._dav_books_of(owner)
        if not (own or shared):
            return ""
        cr = self.env.cr
        self.env["bf.dav.card"].flush_model()
        cr.execute(
            "SELECT count(*), coalesce(max(id), 0),"
            " coalesce(sum(hashtext(etag)::bigint), 0)"
            " FROM bf_dav_card WHERE book_id = ANY(%s)",
            ((own | shared).ids,),
        )
        empreinte = (tuple(own.ids), tuple(shared.ids)) + tuple(cr.fetchone())
        memo = cr.cache.setdefault("bf_sms_archive.dav_names", {})
        connu = memo.get((owner.id, key))
        if connu and connu[0] == empreinte:
            return connu[1]
        nom = self._dav_lookup(key, own, shared)
        memo[(owner.id, key)] = (empreinte, nom)
        return nom

    @api.model
    def _dav_lookup(self, key, own, shared):
        """Cherche ``key`` dans les cartes : ``own`` d'abord, ``shared`` ensuite.

        Présélection en SQL sur les quatre derniers chiffres, séparés d'au plus
        trois caractères qui ne sont ni chiffre ni lettre (« 01 01 », « 01-01 »,
        une ligne repliée) : un carnet peut porter des milliers de cartes avec
        photo, et les rapatrier toutes à chaque message coûterait trop. Les
        cartes retenues sont ensuite vérifiées ligne TEL par ligne TEL, donc
        des chiffres trouvés dans une photo ou une note ne comptent pas."""
        motif = "[^0-9A-Za-z]{0,3}".join(key[-4:])
        for books in (own, shared):
            if not books:
                continue
            self.env.cr.execute(
                # ORDER BY id : deux cartes d'un même nom à la
                # casse près, la plus ancienne donne sa graphie. Sans ordre,
                # l'ordre physique de la table décidait.
                "SELECT name, vcard FROM bf_dav_card"
                " WHERE book_id = ANY(%s) AND vcard ~ %s ORDER BY id",
                (books.ids, motif),
            )
            noms = {}
            for nom, vcard in self.env.cr.fetchall():
                nom = (nom or "").strip()
                if nom and key in self._vcard_phone_keys(vcard):
                    noms.setdefault(nom.casefold(), nom)
            if len(noms) == 1:
                return next(iter(noms.values()))
            if noms:
                return ""  # ambigu : on ne choisit pas
        return ""

    def _fill_name_from_dav_books(self):
        """Nomme, depuis les carnets de leur propriétaire, les fils qui n'ont ni
        contact Odoo ni nom (« (Unknown) » de l'export XML n'en est pas un).
        Rend le nombre de fils nommés. Ne touche jamais un nom déjà connu ni un
        fil rattaché à une fiche, ni un fil que d'autres que son propriétaire
        lisent (_dav_name_allowed).

        La lecture des carnets se fait sous un point de reprise : une erreur SQL
        y laisserait sinon la transaction de l'ingestion en échec, et le message
        en cours serait perdu pour un nom qu'on n'a pas su lire."""
        nommes = 0
        if not self._dav_books_available():
            return nommes
        for thread in self.sudo():
            if thread.partner_id or thread._has_real_name():
                continue
            if not thread._dav_name_allowed():
                continue
            try:
                with self.env.cr.savepoint():
                    nom = self._name_from_dav_books(
                        thread.phone_normalized, thread.owner_id)
            except Exception:
                # Un carnet illisible ne bloque pas l'ingestion. Ni le numéro ni
                # le nom au journal : renseignements personnels (Loi 25).
                _logger.warning(
                    "bf_sms_archive : carnets illisibles pour le fil %s", thread.id)
                _logger.debug("détail", exc_info=True)
                continue
            if nom:
                thread.contact_name = nom
                nommes += 1
        return nommes

    # ── Suggestions de destinataires (nouveau message) ──────────

    # Lecture maximale d'une source de suggestions avant le tri sans accents.
    _SUGGESTIONS_PLAFOND = 500

    @api.model
    def messenger_contact_suggestions(self, term, limit=20):
        """Les destinataires proposés quand on tape ``term`` dans « À : ».

        Rend une liste de ``{"id", "name", "phone", "mobile"}`` où ``phone`` et
        ``mobile`` sont TOUJOURS des chaînes (jamais ``False`` : Symbifox Mobile
        affichait « false » sous chaque contact sans numéro, et le choisir en
        faisait le destinataire). ``id`` est la fiche res.partner,
        0 pour une carte de carnet.

        Deux sources, sans rien verser de l'une dans l'autre :
        - les fiches res.partner que l'usager peut lire, qui ont un numéro ;
        - ses carnets personnels (bf_dav_server, s'il est posé) : les siens,
          puis ceux qu'on lui partage (_dav_books_of, la même frontière que le
          nom des fils). Une carte rend une suggestion par numéro.
        Un même numéro (10 derniers chiffres) n'est proposé qu'une fois : la
        fiche Odoo d'abord, puis ses carnets, puis les carnets partagés."""
        term = (term or "").strip()
        limit = max(1, min(int(limit or 20), 50))
        if len(term) < 2:
            return []
        digits = re.sub(r"\D", "", term)
        out, seen = [], set()

        def ajouter(pid, name, phone, mobile):
            phone, mobile = self._numero_sans_poste(phone), self._numero_sans_poste(mobile)
            numero = mobile or phone
            key = self._phone_key(numero)
            if not numero or (key and key in seen):
                return
            if key:
                seen.add(key)
            out.append({"id": pid, "name": name or "", "phone": phone or "",
                        "mobile": mobile or ""})

        domain = ["|", "|", ("name", "ilike", term),
                  ("phone", "ilike", term), ("mobile", "ilike", term)]
        a_un_numero = ["|", ("phone", "!=", False), ("mobile", "!=", False)]
        domain = ["&", *a_un_numero, *domain]
        # La coupe se fait APRÈS le tri sans accents. Coupé en SQL
        # (« order=name », limit), l'ordre est celui de la collation de la
        # base : en collation C, « Éric » passe après « Zoé » et c'est lui que
        # la limite retirait. Le plafond borne la lecture, pas le résultat.
        fiches = self.env["res.partner"].search_read(
            domain, ["name", "phone", "mobile"],
            limit=self._SUGGESTIONS_PLAFOND, order="name, id")
        fiches.sort(key=lambda p: (self._cle_de_tri(p["name"]), p["id"]))
        for p in fiches:
            ajouter(p["id"], p["name"], p["phone"], p["mobile"])

        if self._dav_books_available():
            try:
                with self.env.cr.savepoint():
                    cartes = self._dav_card_suggestions(term, digits, limit)
            except Exception:
                # Un carnet illisible ne prive pas des fiches Odoo. Ni le terme
                # ni un nom au journal : renseignements personnels (Loi 25).
                _logger.warning(
                    "bf_sms_archive : carnets illisibles pour la recherche")
                _logger.debug("détail", exc_info=True)
                cartes = []
            for name, numero in cartes:
                ajouter(0, name, "", numero)

        out.sort(key=lambda c: (self._cle_de_tri(c["name"]),
                                c["mobile"] or c["phone"]))
        return out[:limit]

    @staticmethod
    def _numero_sans_poste(valeur):
        """Le numéro sans son poste (« x22 », « poste 22 », « ;ext=22 »,
        « ,22 », « #22 »), ou "" s'il lui reste moins de 7 chiffres.

        Sans cette coupe, normalize_phone collait les chiffres du poste au
        numéro et le texto partait vers un numéro étranger (« (514) 555-0121
        poste 22 » devenait +514555012122). Même coupe que _vcard_phone_keys."""
        valeur = (valeur or "").strip()
        if valeur[:4].lower() == "tel:":
            valeur = valeur[4:]
        valeur = re.split(r"[^\W\d_]|[;,#]", valeur, maxsplit=1)[0].strip()
        return valeur if len(re.sub(r"\D", "", valeur)) >= 7 else ""

    @staticmethod
    def _cle_de_tri(nom):
        """Clé de tri sans accents : « Éric » se range avec les E, pas après Z
        (et n'est donc pas le premier coupé par la limite)."""
        nom = unicodedata.normalize("NFKD", (nom or "").casefold())
        return "".join(c for c in nom if not unicodedata.combining(c))

    @api.model
    def _dav_card_suggestions(self, term, digits, limit):
        """(nom, numéro) des cartes des carnets de l'usager qui répondent à
        ``term`` par le nom ou, avec trois chiffres et plus, par le numéro.
        Ses carnets d'abord, puis ceux qu'on lui partage ; jamais ceux d'un
        collègue qui ne les lui a pas partagés, ni le carnet de l'entreprise
        (ses fiches sont les res.partner déjà lus)."""
        own, shared = self._dav_books_of(self.env.user)
        Card = self.env["bf.dav.card"].sudo()
        rendus = []
        for books in (own, shared):
            if not books:
                continue
            domain = [("book_id", "in", books.ids), ("phones", "!=", False)]
            if len(digits) >= 3:
                # « +1 514 555-0121 » : les clés des cartes n'ont pas toujours
                # l'indicatif, les 10 derniers chiffres suffisent (même règle
                # que la recherche de bf_dav_server).
                cle = digits[-10:] if len(digits) > 10 else digits
                domain += ["|", ("name", "ilike", term),
                           ("phone_keys", "like", cle)]
            else:
                domain += [("name", "ilike", term)]
            # Même coupe qu'aux fiches : après le tri sans accents.
            cartes = Card.search_read(
                domain, ["name", "phones"],
                limit=self._SUGGESTIONS_PLAFOND, order="name, id")
            cartes.sort(key=lambda c: (self._cle_de_tri(c["name"]), c["id"]))
            for card in cartes[:limit]:
                for numero in (card["phones"] or "").split(" ; "):
                    numero = numero.strip()
                    if numero:
                        rendus.append(((card["name"] or "").strip(), numero))
        return rendus

    # ── Exports ────────────────────────────────────────────────

    def action_export_csv(self):
        """Export conversation as CSV and download."""
        self.ensure_one()
        return self._build_csv_download(
            self.message_ids,
            filename=f"sms_{self.phone_normalized}_{fields.Date.today()}.csv",
            res_id=self.id,
        )

    def action_export_xml(self):
        """Export conversation as SMS Backup & Restore compatible XML."""
        self.ensure_one()
        return self._build_xml_download(
            self.message_ids,
            filename=f"sms_{self.phone_normalized}_{fields.Date.today()}.xml",
            res_id=self.id,
        )

    def action_print_pdf(self):
        """Print the conversation as a branded PDF."""
        self.ensure_one()
        return self.env.ref(
            "bf_sms_archive.action_report_sms_thread"
        ).report_action(self)

    @api.model
    def _build_csv_download(self, messages, filename, res_id=False):
        """Build a CSV attachment for an arbitrary message recordset."""
        output = io.StringIO()
        writer = csv.writer(output)
        # En-têtes dans la langue de l'usager qui exporte.
        writer.writerow([
            self.env._("Conversation"), self.env._("Date"), self.env._("Direction"),
            self.env._("Contact"), self.env._("Content"), self.env._("MMS"),
        ])
        for msg in messages.sorted("date_sent"):
            writer.writerow([
                msg.thread_id.display_name or "",
                str(msg.date_sent) if msg.date_sent else "",
                msg.direction,
                msg.contact_name or "",
                msg.body or "",
                self.env._("Yes") if msg.is_mms else self.env._("No"),
            ])
        data = base64.b64encode(output.getvalue().encode("utf-8-sig"))
        att = self.env["ir.attachment"].create({
            "name": filename,
            "type": "binary",
            "datas": data,
            "mimetype": "text/csv",
            # Jamais rattachée au fil. Un fil se lit par tous ceux
            # qui partagent sa ligne, alors que l'export porte TOUT ce que son
            # auteur voit, lignes privées comprises. Sans res_model, la pièce ne
            # se lit que par qui l'a créée (et l'administrateur).
            "res_model": False,
            "res_id": False,
        })
        return {
            "type": "ir.actions.act_url",
            "url": f"/web/content/{att.id}?download=true",
            "target": "new",
        }

    @api.model
    def _build_xml_download(self, messages, filename, res_id=False):
        """Build an SMS Backup & Restore compatible XML attachment for a message recordset."""
        messages = messages.sorted("date_sent")
        direction_map = {"in": "1", "out": "2", "draft": "3"}

        root = Element("smses", count=str(len(messages)), type="full")
        for msg in messages:
            thread = msg.thread_id
            SubElement(root, "sms",
                       protocol="0",
                       address=thread.phone_raw or thread.phone_normalized or "",
                       date=msg.date_sent_ms or str(int(msg.date_sent.timestamp() * 1000)),
                       type=direction_map.get(msg.direction, "1"),
                       body=msg.body or "",
                       contact_name=msg.contact_name or thread.contact_name or "",
                       readable_date=str(msg.date_sent) if msg.date_sent else "")

        xml_bytes = b'<?xml version="1.0" encoding="UTF-8" standalone="yes" ?>\n'
        xml_bytes += tostring(root, encoding="unicode").encode("utf-8")
        data = base64.b64encode(xml_bytes)
        att = self.env["ir.attachment"].create({
            "name": filename,
            "type": "binary",
            "datas": data,
            "mimetype": "application/xml",
            # Jamais rattachée au fil. Un fil se lit par tous ceux
            # qui partagent sa ligne, alors que l'export porte TOUT ce que son
            # auteur voit, lignes privées comprises. Sans res_model, la pièce ne
            # se lit que par qui l'a créée (et l'administrateur).
            "res_model": False,
            "res_id": False,
        })
        return {
            "type": "ir.actions.act_url",
            "url": f"/web/content/{att.id}?download=true",
            "target": "new",
        }

    # MIME types that wkhtmltopdf (Qt WebKit) can render inline
    _PDF_RENDERABLE_TYPES = {"image/png", "image/jpeg", "image/jpg", "image/gif"}

    # wkhtmltopdf 0.12.6 cannot render supplementary plane Unicode (U+10000+).
    # Map common emoji to their closest BMP equivalents.
    _EMOJI_BMP_MAP = {
        "\U0001F642": "\u263A",  # 🙂 → ☺
        "\U0001F600": "\u263A",  # 😀 → ☺
        "\U0001F601": "\u263A",  # 😁 → ☺
        "\U0001F603": "\u263A",  # 😃 → ☺
        "\U0001F604": "\u263A",  # 😄 → ☺
        "\U0001F60A": "\u263A",  # 😊 → ☺
        "\U0001F60E": "\u263A",  # 😎 → ☺
        "\U0001F609": "\u263A",  # 😉 → ☺
        "\U0001F60D": "\u2665",  # 😍 → ♥
        "\U0001F622": "\u2639",  # 😢 → ☹
        "\U0001F62D": "\u2639",  # 😭 → ☹
        "\U0001F621": "\u2639",  # 😡 → ☹
        "\U0001F614": "\u2639",  # 😔 → ☹
        "\U0001F44D": "\u2713",  # 👍 → ✓
        "\U0001F44E": "\u2717",  # 👎 → ✗
        "\U0001F525": "\u2605",  # 🔥 → ★
        "\U0001F4AA": "\u2605",  # 💪 → ★
        "\U0001F389": "\u2605",  # 🎉 → ★
        "\U0001F44B": "\u263A",  # 👋 → ☺
        "\U0001F64F": "\u263A",  # 🙏 → ☺
    }

    # BMP emoji characters used as replacements
    _BMP_EMOJI = set("\u263A\u2639\u2665\u2605\u2713\u2717\u2726")

    @staticmethod
    def _sanitize_body_for_pdf(text):
        """Replace supplementary plane emoji with BMP equivalents for wkhtmltopdf.

        Also strips trailing lines that contain only emoji (e.g. a lone ☺ on the last line).
        """
        if not text:
            return text
        result = []
        for ch in text:
            if ord(ch) > 0xFFFF:
                mapped = SmsArchiveThread._EMOJI_BMP_MAP.get(ch)
                if mapped:
                    result.append(mapped)
                # else: silently drop (same as wkhtmltopdf would do)
            else:
                result.append(ch)
        sanitized = "".join(result).rstrip()
        # Strip trailing lines that are only emoji (e.g. "\nsome text\n☺" → "\nsome text")
        lines = sanitized.split("\n")
        while lines and all(
            ch in SmsArchiveThread._BMP_EMOJI or ch == " "
            for ch in lines[-1]
        ):
            lines.pop()
        return "\n".join(lines)

    @staticmethod
    def _convert_image_for_pdf(datas_b64, content_type):
        """Convert HEIC/WEBP image to JPEG data URI for wkhtmltopdf.

        Returns a data:image/jpeg;base64,... string, or empty string on failure.
        """
        try:
            # Register HEIC opener if available
            try:
                import pillow_heif
                pillow_heif.register_heif_opener()
            except ImportError:
                if "heic" in content_type:
                    return ""

            from PIL import Image
            Image.MAX_IMAGE_PIXELS = 25_000_000
            raw = base64.b64decode(datas_b64)
            try:
                img = Image.open(io.BytesIO(raw))
            except Image.DecompressionBombError:
                _logger.warning("Decompression bomb detected for %s image", content_type)
                return ""
            # Resize if very large (max 800px wide for PDF)
            if img.width > 800:
                ratio = 800 / img.width
                img = img.resize((800, int(img.height * ratio)), Image.LANCZOS)
            buf = io.BytesIO()
            img.convert("RGB").save(buf, format="JPEG", quality=80)
            jpeg_b64 = base64.b64encode(buf.getvalue()).decode()
            return f"data:image/jpeg;base64,{jpeg_b64}"
        except Exception:
            _logger.warning("Failed to convert %s image for PDF", content_type, exc_info=True)
            return ""

    @staticmethod
    def _get_emoji_font_data_uri():
        """Return NotoEmoji font as base64 data URI for embedding in CSS."""
        import os
        font_path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "static", "fonts", "NotoEmoji-Regular.ttf",
        )
        try:
            with open(font_path, "rb") as f:
                import base64 as b64mod
                return "data:font/truetype;base64," + b64mod.b64encode(f.read()).decode()
        except FileNotFoundError:
            _logger.warning("NotoEmoji-Regular.ttf not found at %s", font_path)
            return ""

    @staticmethod
    def _build_report_css(brand_primary, brand_dark):
        """Return report CSS with interpolated brand colours as ``Markup``."""
        from markupsafe import Markup
        # Escape values (hex colours are safe, but be defensive)
        p = Markup.escape(brand_primary)
        d = Markup.escape(brand_dark)
        return Markup(
            f".sms-page {{"
            f"  font-family: 'Lexend', 'NotoEmoji', 'Noto Color Emoji', system-ui, sans-serif;"
            f"  font-size: 9pt; color: #333;"
            f"}}"
            f".sms-banner {{"
            f"  background: {d}; padding: 18pt 24pt 16pt 24pt;"
            f"  display: table; width: 100%;"
            f"}}"
            f".sms-banner-logo {{"
            f"  display: table-cell; vertical-align: middle; width: 90pt;"
            f"}}"
            f".sms-banner-logo img {{ max-width: 80pt; max-height: 40pt; }}"
            f".sms-banner-content {{"
            f"  display: table-cell; vertical-align: middle;"
            f"}}"
            f".sms-banner .doc-type {{"
            f"  font-size: 8pt; font-weight: 600; text-transform: uppercase;"
            f"  letter-spacing: 1pt; color: {p}; margin-bottom: 3pt;"
            f"}}"
            f".sms-banner h1 {{"
            f"  font-size: 16pt; font-weight: 600; color: #ffffff;"
            f"  margin: 0; line-height: 1.2;"
            f"}}"
            f".sms-banner .doc-subtitle {{"
            f"  font-size: 9pt; color: rgba(255,255,255,0.7); margin-top: 3pt;"
            f"}}"
            f".sms-accent-bar {{"
            f"  height: 3px; background: {p}; margin: 0; width: 100%;"
            f"}}"
            f".sms-meta {{"
            f"  background: #f8f9fb; padding: 8pt 24pt; display: table;"
            f"  width: 100%; font-size: 8pt; color: #666;"
            f"  border-bottom: 1px solid #e8e8e8;"
            f"}}"
            f".sms-meta-item {{ display: table-cell; padding-right: 24pt; }}"
            f".sms-meta-label {{"
            f"  font-weight: 600; color: #999; text-transform: uppercase;"
            f"  font-size: 7pt; letter-spacing: 0.5pt;"
            f"}}"
            f".sms-meta-value {{ color: #333; font-size: 9pt; }}"
            f".sms-messages {{ padding: 8pt 24pt; }}"
            f".sms-row {{ margin-bottom: 2pt; overflow: hidden; }}"
            f".sms-row-left {{ text-align: left; }}"
            f".sms-row-right {{ text-align: right; }}"
            f".sms-bubble {{"
            f"  display: inline-block; max-width: 85%; text-align: left;"
            f"  padding: 5pt 10pt; border-radius: 8pt; font-size: 9pt;"
            f"  line-height: 1.35; word-wrap: break-word; white-space: pre-line;"
            f"  font-family: 'Lexend', 'NotoEmoji', 'Noto Color Emoji', system-ui, sans-serif;"
            f"}}"
            f".sms-bubble-in {{ background: #f0f0f0; color: #333; }}"
            f".sms-bubble-out {{ background: {p}; color: #ffffff; }}"
            f".sms-bubble-draft {{"
            f"  background: #fef3cd; color: #664d03; border: 1px dashed #ccc;"
            f"}}"
            f".sms-ts {{ font-size: 7pt; color: #999; margin-top: 2pt; white-space: nowrap; }}"
            f".sms-bubble-out .sms-ts {{ color: rgba(255,255,255,0.65); }}"
            f".sms-img {{"
            f"  max-width: 100%; max-height: 200pt; border-radius: 4pt;"
            f"  margin-top: 4pt; display: block;"
            f"}}"
            f".sms-img-placeholder {{"
            f"  font-size: 7pt; color: #999; font-style: italic; margin-top: 4pt;"
            f"}}"
            f".sms-bubble-out .sms-img-placeholder {{ color: rgba(255,255,255,0.6); }}"
            f".sms-date-sep {{"
            f"  text-align: center; font-size: 7pt; font-weight: 600; color: #999;"
            f"  text-transform: uppercase; letter-spacing: 0.5pt; margin: 6pt 0 4pt 0;"
            f"}}"
            f".sms-footer {{"
            f"  font-size: 7pt; color: #999; text-align: center;"
            f"  border-top: 1px solid #ddd; padding-top: 4pt; margin-top: 8pt;"
            f"}}"
        )

    def _get_report_data(self):
        """Prepare data for the per-thread PDF report (binding_model: sms.archive.thread)."""
        data = self._build_shared_report_data()
        data["groups"] = [self._build_thread_group(self, self.message_ids)]
        group = data["groups"][0]
        data.update({
            "thread": self,
            "messages": group["messages"],
            "msg_bodies": group["msg_bodies"],
            "msg_images": group["msg_images"],
            "contact": group["contact"],
            "phone": group["phone"],
            "count": group["count"],
        })
        return data

    @api.model
    def _build_shared_report_data(self):
        """Brand/CSS/font payload shared across thread and message reports."""
        from odoo.tools.image import image_data_uri

        company = self.env.company
        brand_primary = getattr(company, 'report_brand_primary', None) or '#714B67'
        brand_dark = getattr(company, 'report_brand_dark', None) or '#212529'

        has_lexend = bool(
            self.env['ir.module.module'].sudo().search(
                [('name', '=', 'bf_lexend'), ('state', '=', 'installed')],
                limit=1,
            )
        )

        company_logo = ""
        if company.logo:
            company_logo = image_data_uri(company.logo)

        return {
            "emoji_font_uri": self._get_emoji_font_data_uri(),
            "report_css": self._build_report_css(brand_primary, brand_dark),
            "has_lexend": has_lexend,
            "company_name": company.name or "",
            "company_logo": company_logo,
        }

    @api.model
    def _build_thread_group(self, thread, messages):
        """Build a per-thread rendering block (used by thread and message reports)."""
        from odoo.tools.image import image_data_uri

        messages = messages.sorted("date_sent")

        msg_bodies = {msg.id: self._sanitize_body_for_pdf(msg.body) for msg in messages}

        msg_images = {}
        for msg in messages:
            if msg.is_mms and msg.mms_part_ids:
                images = []
                for part in msg.mms_part_ids:
                    if part.is_image and part.attachment_id and part.attachment_id.datas:
                        ct = (part.content_type or "").lower()
                        if ct in self._PDF_RENDERABLE_TYPES:
                            images.append({
                                "data_uri": image_data_uri(part.attachment_id.datas),
                                "filename": part.filename or "image",
                                "content_type": ct,
                                "renderable": True,
                            })
                        else:
                            converted = self._convert_image_for_pdf(
                                part.attachment_id.datas, ct,
                            )
                            if converted:
                                images.append({
                                    "data_uri": converted,
                                    "filename": part.filename or "image",
                                    "content_type": "image/jpeg",
                                    "renderable": True,
                                })
                            else:
                                images.append({
                                    "data_uri": "",
                                    "filename": part.filename or "image",
                                    "content_type": ct,
                                    "renderable": False,
                                })
                if images:
                    msg_images[msg.id] = images

        return {
            "thread": thread,
            "messages": messages,
            "msg_bodies": msg_bodies,
            "msg_images": msg_images,
            "contact": thread.contact_name or thread.phone_normalized,
            "phone": thread.phone_normalized,
            "count": len(messages),
        }

    @staticmethod
    def normalize_phone(raw):
        """Normalize a phone number to E.164-ish format."""
        digits = re.sub(r"[^\d+]", "", raw or "")
        if digits.startswith("+"):
            return digits
        digits = re.sub(r"\D", "", digits)
        if len(digits) == 10:
            return f"+1{digits}"
        if len(digits) == 11 and digits.startswith("1"):
            return f"+{digits}"
        return f"+{digits}" if digits else ""

    @api.model
    def _get_or_create(self, phone_normalized, owner_id, phone_raw=None,
                       contact_name=None, line_id=None, for_call=False):
        """Idempotent thread upsert by (phone_normalized, owner_id).

        ``line_id`` marque la ligne d'origine du fil (partage). Il n'est posé qu'à
        la création ou pour compléter un fil qui n'en portait pas : la ligne
        d'origine ne bascule jamais d'elle-même, sinon le partage d'un fil
        changerait au gré des réponses.

        ``for_call`` dit que le fil n'est demandé que pour porter le NUMÉRO d'un
        appel : ``call.archive.call`` n'a pas de champ téléphone à lui, et son
        ``thread_id`` est obligatoire. Un appel n'est pas une conversation. Il ne
        ramène donc pas dans la boîte un fil qu'on a archivé, et le fil qu'il
        doit ouvrir naît archivé. Seul un message désarchive."""
        # active_test=False : retrouver aussi les fils archivés (sinon la contrainte
        # d'unicité (phone, owner) bloquerait la recréation).
        thread = self.sudo().with_context(active_test=False).search([
            ("phone_normalized", "=", phone_normalized),
            ("owner_id", "=", owner_id),
        ], limit=1)
        if thread:
            vals = {}
            if contact_name and not thread.contact_name:
                vals["contact_name"] = contact_name
            if not thread.active and not for_call:
                vals["active"] = True  # un nouveau message désarchive le fil
            if line_id and not thread.line_id:
                vals["line_id"] = line_id
            if vals:
                thread.sudo().write(vals)
            if not thread.partner_id and not thread._has_real_name():
                # Une carte ajoutée depuis l'ouverture du fil le nomme au
                # message suivant.
                thread._fill_name_from_dav_books()
            return thread
        thread = self.sudo().create({
            "phone_normalized": phone_normalized,
            "phone_raw": phone_raw or phone_normalized,
            "contact_name": contact_name or "",
            "owner_id": owner_id,
            "line_id": line_id or False,
            "active": not for_call,
        })
        # Best-effort: auto-match an Odoo contact by phone so names/avatars populate.
        if not thread.partner_id and phone_normalized:
            try:
                # Juger la lisibilité pour le PROPRIÉTAIRE du fil, pas pour sudo :
                # une fiche qu'il ne peut pas lire ferait tomber sa Messagerie
                # (partner_id.name lu sous son identité, _messenger_thread_dict).
                juge = self.with_user(owner_id) if owner_id else self.sudo()
                partner = juge._match_partner(phone_normalized)
                if partner:
                    thread.partner_id = partner.id
            except Exception:  # noqa: BLE001 — un échec de matching ne doit pas bloquer l'ingestion
                # Pas le numéro dans le journal : c'est un renseignement personnel (Loi 25).
                _logger.debug("auto-match partner échoué pour le fil %s", thread.id, exc_info=True)
        return thread

    # ── Archivage (boutons formulaire) ─────────────────────────────

    def action_archive_thread(self):
        self.write({"active": False})
        return True

    def action_unarchive_thread(self):
        self.write({"active": True})
        return True

    # ── API « Messagerie » (SPA OWL) ───────────────────────────────

    @staticmethod
    def _dt_to_ms(dt):
        if not dt:
            return 0
        return int(dt.replace(tzinfo=timezone.utc).timestamp() * 1000)

    def _check_messenger_access(self):
        """Limite l'accès au propriétaire, aux utilisateurs de la ligne partagée
        (hors fils confidentiels) et aux gestionnaires.

        D'abord les règles du fil,
        sociétés cochées comprises, GESTIONNAIRE COMPRIS. Il sortait tôt sans
        rien lire du fil, et un fil que le sélecteur lui cache s'ouvrait et se
        marquait lu par son id (l'en-tête se lit par un cache rempli en sudo).
        Tous les points d'entrée de la Messagerie qui prennent un fil par id
        passent par ici (web, appli, pont optionnel des carnets). En mode sudo, rien
        n'est contrôlé.

        Les règles se lisent par leur requête SQL (comme la lecture d'un
        champ), puis ``check_access("read")`` lève l'AccessError d'Odoo sur les
        seuls fils refusés : appelé sur tout le fil, ``check_access`` évalue la
        règle du fil en Python sur TOUS ses messages (sur un fil de quelques
        milliers de messages : plus de cent millisecondes par geste, contre
        environ une milliseconde en SQL)."""
        if not self.env.su:
            refuses = self - self.with_context(active_test=False).search([("id", "in", self.ids)])
            if refuses:
                refuses.check_access("read")
                # Si l'évaluation Python de la règle laissait passer ce que le
                # SQL refuse, on refuse quand même.
                raise AccessError(self.env._("Access to this conversation denied."))
        is_manager = self.env.user.has_group("bf_sms_archive.group_sms_manager")
        if is_manager:
            return
        uid = self.env.uid
        for thread in self:
            if thread.owner_id.id == uid:
                continue
            line = thread.sudo().line_id
            if line and uid in line.user_ids.ids and not thread.is_hidden:
                continue
            raise UserError(self.env._("Access to this conversation denied."))

    def _notify_users(self):
        """Utilisateurs à prévenir pour ce fil : propriétaire + partagés de la
        ligne. Un fil confidentiel ne sort jamais de chez son propriétaire."""
        users = self.env["res.users"].browse()
        for thread in self.sudo():
            users |= thread.owner_id
            if thread.line_id and not thread.is_hidden:
                users |= thread.line_id.user_ids
        return users.filtered(lambda u: u.active)

    @api.model
    def _shared_line_ids(self, user=None):
        """Lignes partagées AVEC ``user`` par quelqu'un d'autre."""
        user = user or self.env.user
        return self.env["sms.archive.line"].sudo().search([
            ("user_ids", "in", [user.id]), ("owner_id", "!=", user.id),
        ]).ids

    @api.model
    def _accessible_thread_domain(self, user=None):
        """Domaine « fils lisibles » pour la Messagerie : les miens, plus ceux
        tenus sur une ligne qui m'est partagée (fils confidentiels exclus).

        Volontairement explicite plutôt que de s'en remettre à la règle d'accès :
        un gestionnaire verrait sinon les conversations de toute l'entreprise
        dans sa propre messagerie."""
        user = user or self.env.user
        shared_ids = self._shared_line_ids(user)
        if not shared_ids:
            return [("owner_id", "=", user.id)]
        return [
            "|", ("owner_id", "=", user.id),
            "&", ("line_id", "in", shared_ids), ("is_hidden", "=", False),
        ]

    @api.model
    def _accessible_message_domain(self, user=None):
        """Messages lisibles : les miens, plus ceux qui ont VOYAGÉ sur une ligne
        qui m'est partagée. Miroir exact de ``sms_message_rule_user``.

        La portée se prend sur la ligne du message et non sur celle du fil : un
        fil peut mêler plusieurs lignes, et l'historique tenu ailleurs (archive
        Android importée, autre numéro du propriétaire) n'a pas à suivre le
        partage d'un numéro."""
        user = user or self.env.user
        shared_ids = self._shared_line_ids(user)
        if not shared_ids:
            return [("owner_id", "=", user.id)]
        return [
            "|", ("owner_id", "=", user.id),
            "&", ("line_id", "in", shared_ids), ("thread_id.is_hidden", "=", False),
        ]

    def _ping_unread(self, users):
        """Ping temps réel « lu » (sans bip) → rafraîchit le compteur systray et
        les badges de la liste dans tous les onglets/appareils du propriétaire."""
        Bus = self.env["bus.bus"]
        for usr in users:
            if usr and usr.partner_id:
                Bus._sendone(usr.partner_id, "sms.archive/read", {"kind": "read"})

    def _scoped_thread_stats(self, threads):
        """Aperçu, non-lus et volume RÉELLEMENT lisibles par l'utilisateur courant.

        Les agrégats stockés sur le fil (``last_message_preview``,
        ``unread_count``) comptent tout l'historique du propriétaire. Pour un
        lecteur partagé, ils diraient donc quelque chose des messages qu'il n'a
        pas le droit de lire. On les recalcule ici sous ses propres règles.

        Sous ses règles ET sous les sociétés cochées, pour le
        propriétaire aussi (un fil croisé porte des messages d'une autre
        société) : la Messagerie ne compte jamais un non-lu qu'on ne peut pas
        ouvrir. Trois agrégats SQL plutôt que la lecture de tous les messages
        des fils listés (jusqu'à 200 fils, des milliers de corps)."""
        stats = {t.id: {"preview": "", "unread": 0, "hidden": 0, "visible": 0} for t in threads}
        if not threads:
            return stats
        Msg = self.env["sms.archive.message"]
        base = [("thread_id", "in", threads.ids)]
        comptes = self._comptes_visibles(threads)
        visible = {tid: n for tid, (n, _non_lus) in comptes.items()}
        for tid, (n, non_lus) in comptes.items():
            stats[tid]["visible"] = n
            stats[tid]["unread"] = non_lus
        # Le dernier message lisible qui a un corps (« != False » exclut aussi le
        # corps vide), comme le premier corps non vide en ordre décroissant d'id.
        derniers = Msg._read_group(
            base + [("body", "!=", False)], ["thread_id"], ["id:max"])
        corps = {row["id"]: row["body"] for row in Msg.search_read(
            [("id", "in", [ident for _fil, ident in derniers])], ["body"])}
        for fil, ident in derniers:
            stats[fil.id]["preview"] = (corps.get(ident) or "")[:100]
        for thread in threads.sudo():
            stats[thread.id]["hidden"] = max(
                0, thread.message_count - visible.get(thread.id, 0),
            )
        return stats

    def _comptes_visibles(self, threads):
        """{id du fil: (messages lisibles, entrants non lus lisibles)} pour qui
        lit (``self.env``) : ses règles et ses sociétés cochées, comme la
        Messagerie. Deux agrégats SQL, quel que soit le nombre de fils."""
        Msg = self.env["sms.archive.message"]
        base = [("thread_id", "in", threads.ids)]
        visibles = {fil.id: n for fil, n in Msg._read_group(base, ["thread_id"], ["__count"])}
        non_lus = {fil.id: n for fil, n in Msg._read_group(
            base + [("direction", "=", "in"), ("is_read", "=", False)],
            ["thread_id"], ["__count"])}
        return {tid: (visibles.get(tid, 0), non_lus.get(tid, 0)) for tid in threads.ids}

    def _messenger_thread_dict(self, line_label=None, scoped=None):
        self.ensure_one()
        # Non-lus, aperçu et messages cachés toujours comptés
        # sous les règles et les sociétés cochées de qui lit, propriétaire
        # compris ; jamais les agrégats stockés, qui comptent tout le fil.
        if scoped is None:
            scoped = self._scoped_thread_stats(self).get(self.id)
        if line_label is None:
            last = self.env["sms.archive.message"].search(
                [("thread_id", "=", self.id), ("line_id", "!=", False)],
                order="id desc", limit=1,
            )
            line_label = last.line_id.label if last else ""
        return {
            "id": self.id,
            "contact_name": self.contact_name or "",
            "phone": self.phone_normalized or "",
            "phone_raw": self.phone_raw or "",
            "partner_id": self.partner_id.id or False,
            "partner_name": self.partner_id.name or "",
            "last_message_date": self._dt_to_ms(self.last_message_date),
            "last_preview": scoped["preview"],
            "unread_count": scoped["unread"],
            # Messages du fil que ce lecteur ne peut pas voir (historique tenu
            # sur une autre ligne, archive importée, ou société décochée) : la
            # Messagerie le dit plutôt que de laisser croire à une conversation
            # complète.
            "hidden_count": scoped["hidden"],
            # Pour le propriétaire, un message caché ne l'est que
            # par le sélecteur de société ; la Messagerie le dit autrement.
            "is_mine": self.owner_id.id == self.env.uid,
            "active": self.active,
            "is_hidden": self.is_hidden,
            "is_pinned": self.is_pinned,
            "line_label": line_label or "",
            "line_id": self.line_id.id or False,
            "owner_name": self.owner_id.name or "",
            "is_shared": bool(self.line_id.sudo().user_ids)
                         or self.owner_id.id != self.env.uid,
        }

    @api.model
    def get_messenger_config(self):
        """Préférences d'affichage de la SPA. ``tz`` = fuseau de l'utilisateur
        (via bf_timezone si présent), sinon False → l'horloge du navigateur."""
        tz = False
        if "bf.timezone" in self.env:
            tz = self.env["bf.timezone"].sudo().resolve([self.env.user.tz]) \
                or self.env.user.tz or False
        return {
            "tz": tz or False,
            # Clé publique VAPID (application server key) pour l'abonnement Web
            # Push côté navigateur — générée à l'installation, idempotent ici.
            "vapid_public_key":
                self.env["sms.archive.push.subscription"]._ensure_vapid_keys(),
        }

    @api.model
    def push_subscribe(self, endpoint, p256dh, auth, ua=None):
        """Enregistre (ou réactive) l'abonnement Web Push du navigateur courant
        pour l'utilisateur connecté. Appelé par la SPA après ``pushManager``."""
        if not (endpoint and p256dh and auth):
            return False
        # Un refus (endpoint d'un autre usager) se dit au client.
        return bool(self.env["sms.archive.push.subscription"]._upsert(
            self.env.uid, endpoint, p256dh, auth, ua,
        ))

    @api.model
    def push_unsubscribe(self, endpoint):
        """Désactive l'abonnement Web Push correspondant (déconnexion propre)."""
        subs = self.env["sms.archive.push.subscription"].sudo().search([
            ("endpoint", "=", endpoint), ("user_id", "=", self.env.uid),
        ])
        subs.write({"active": False})
        return True

    @api.model
    def get_lines(self):
        """Lignes (DID) disponibles : les siennes d'abord, puis les partagées.

        ``is_default`` n'est rendu vrai que pour une ligne dont on est
        propriétaire — une ligne partagée ne doit jamais devenir le numéro
        d'envoi par défaut de quelqu'un d'autre sans un geste explicite."""
        Line = self.env["sms.archive.line"]
        user = self.env.user
        lines = Line._lines_for_user(user)
        if not lines and user.has_group("bf_sms_archive.group_sms_manager"):
            lines = Line.sudo().search([])
        # Les lignes des sociétés cochées seulement (lues en sudo,
        # elles échappent à la règle). Sans contexte de sociétés (appli mobile,
        # XML-RPC), env.companies = toutes celles de l'usager.
        lines = lines.filtered(lambda line: line.company_id in self.env.companies)
        return [{
            "id": line.id,
            "label": line.label,
            "did": line.did_normalized or line.did,
            "sms_enabled": line.sms_enabled,
            "mms_enabled": line.mms_enabled,
            "is_default": line.is_default and line.owner_id.id == user.id,
            "is_shared": line.owner_id.id != user.id,
            "owner_name": line.owner_id.name or "",
        } for line in lines]

    @api.model
    def get_messenger_threads(self, archived=False, search=None, line_id=None, limit=200):
        """Liste des fils (volet gauche) : épinglés d'abord, puis par dernier message."""
        domain = self._accessible_thread_domain() + [("active", "=", not archived)]
        # Un appel n'est pas une conversation. Comme le journal
        # d'appels n'a pas de champ téléphone, tout appel réserve un fil pour
        # porter le numéro ; ces fils-là n'ont rien à montrer ici, la Messagerie
        # n'affichant que des messages, et ils s'ouvraient vides. Un fil qu'on
        # vient d'ouvrir pour composer (0 message, 0 appel) reste visible, lui.
        domain += ["|", ("message_count", ">", 0), ("call_count", "=", 0)]
        if search:
            term = search.strip()
            domain += [
                "|", "|",
                ("contact_name", "ilike", term),
                ("phone_normalized", "ilike", term),
                ("partner_id.name", "ilike", term),
            ]
        if line_id:
            domain.append(("message_ids.line_id", "=", int(line_id)))
        threads = self.with_context(active_test=False).search(
            domain, limit=limit,
            order="is_pinned desc, last_message_date desc nulls last, id desc",
        )
        # Étiquette de ligne par fil (dernier message portant une ligne) — une requête.
        label_map = {}
        if threads.ids:
            rows = self.env["sms.archive.message"].search_read(
                [("thread_id", "in", threads.ids), ("line_id", "!=", False)],
                ["thread_id", "line_id"], order="id desc",
            )
            for r in rows:
                tid = r["thread_id"][0]
                if tid not in label_map:
                    label_map[tid] = r["line_id"][1]
        # Tous les fils, les siens compris (sociétés cochées).
        scoped_map = self._scoped_thread_stats(threads)
        # « Un fil est visible si l'un de ses messages l'est », pour CE lecteur. La
        # règle du fil l'ouvre dès qu'il porte un message d'une société cochée,
        # même un message que ce lecteur ne lit pas (co-usager : un message de la
        # ligne privée du propriétaire, dans un fil de la ligne partagée) ; la
        # Messagerie ne liste pas ce fil-là, vide pour lui sous cette sélection.
        cochees = self.env.companies
        threads = threads.filtered(
            lambda t: not t.company_id or t.company_id in cochees
            or scoped_map[t.id]["visible"])
        return [
            t._messenger_thread_dict(
                line_label=label_map.get(t.id, ""), scoped=scoped_map.get(t.id),
            )
            for t in threads
        ]

    @api.model
    def get_conversation(self, thread_id, before_id=None, limit=50):
        """Messages d'un fil (volet droit), pagination par ``before_id`` (défilement infini)."""
        thread = self.with_context(active_test=False).browse(int(thread_id))
        if not thread.exists():
            raise UserError(self.env._("Conversation not found."))
        thread._check_messenger_access()
        Msg = self.env["sms.archive.message"]
        domain = [("thread_id", "=", thread.id)]
        if before_id:
            domain.append(("id", "<", int(before_id)))
        found = Msg.search(domain, order="id desc", limit=limit)
        link_map = self.env["sms.archive.link"]._targets_for(found)
        messages = [m._messenger_dict(link_map=link_map) for m in found.sorted("id")]
        # Marque les entrants comme lus à l'ouverture
        unread = found.filtered(lambda m: m.direction == "in" and not m.is_read)
        if unread:
            unread.write({"is_read": True})
            self._ping_unread(thread._notify_users())
            self._up_clear(thread.owner_id, thread.id)
        return {
            "thread": thread._messenger_thread_dict(),
            "messages": messages,
            "has_more": len(found) == limit,
        }

    def _up_clear(self, owner, thread_id=None):
        """Sync lu → efface la notification correspondante sur l'app mobile
        (UnifiedPush). Défensif : ne perturbe jamais la lecture."""
        try:
            UP = self.env["sms.archive.unifiedpush"]
            if thread_id is None:
                UP._notify_clear_all(owner)
            else:
                UP._notify_clear(owner, thread_id)
        except Exception:  # noqa: BLE001
            pass

    def _visible_inbound(self, thread, unread=False):
        """Les entrants du fil que la personne courante peut lire (ses règles et
        les sociétés cochées) ; ``unread`` : les non lus seuls."""
        domain = [("thread_id", "=", thread.id), ("direction", "=", "in")]
        if unread:
            domain.append(("is_read", "=", False))
        return self.env["sms.archive.message"].search(domain, order="id")

    @api.model
    def mark_thread_read(self, thread_id):
        thread = self.with_context(active_test=False).browse(int(thread_id))
        thread._check_messenger_access()
        self._visible_inbound(thread, unread=True).write({"is_read": True})
        self._ping_unread(thread._notify_users())
        self._up_clear(thread.owner_id, thread.id)
        return self.get_unread_summary()

    @api.model
    def messenger_set_archived(self, thread_id, archived):
        thread = self.with_context(active_test=False).browse(int(thread_id))
        thread._check_messenger_access()
        thread.write({"active": not archived})
        return True

    @api.model
    def messenger_bulk_archive(self, thread_ids, archived):
        """Archive/désarchive plusieurs fils d'un coup (sélection multiple)."""
        threads = self.with_context(active_test=False).browse(
            [int(t) for t in thread_ids]
        ).exists()
        threads._check_messenger_access()
        threads.write({"active": not archived})
        return True

    @api.model
    def messenger_link_partner(self, thread_id, partner_id):
        """Rattache un fil (numéro inconnu) à un contact Odoo existant."""
        thread = self.with_context(active_test=False).browse(int(thread_id))
        thread._check_messenger_access()
        partner = self.env["res.partner"].browse(int(partner_id))
        mobile_before = partner.mobile
        thread.write({"partner_id": partner.id})  # write() reporte le nom ET le numéro
        data = thread._messenger_thread_dict()
        # La Messagerie annonce le report : une écriture dans la fiche d'un contact
        # ne doit pas se faire dans le dos de qui clique.
        data["mobile_added"] = bool(partner.mobile) and partner.mobile != mobile_before
        return data

    @api.model
    def messenger_create_partner(self, thread_id, name=None):
        """Crée un nouveau contact Odoo depuis un numéro inconnu et l'y rattache."""
        thread = self.with_context(active_test=False).browse(int(thread_id))
        thread._check_messenger_access()
        partner = self.env["res.partner"].create({
            "name": (name or "").strip() or thread.contact_name or thread.phone_normalized,
            # Mobile et non Téléphone : le numéro vient d'une conversation SMS.
            "mobile": thread.phone_normalized,
        })
        thread.write({"partner_id": partner.id})
        return thread._messenger_thread_dict()

    # ── Poster sur une tâche depuis la Messagerie ──────────────────

    @api.model
    def messenger_task_targets(self, thread_id):
        """Tâches proposables pour ce fil, du plus probable au moins probable.

        Sert au bouton « → Tâche » : quand une seule tâche sort, la Messagerie poste
        directement sans ouvrir le sorcier — c'est ce qui fait passer le geste de six
        clics à un."""
        thread = self.with_context(active_test=False).browse(int(thread_id))
        thread._check_messenger_access()
        linked = thread.task_ids.filtered(lambda t: t.active)
        followed = thread.auto_post_task_ids.filtered(lambda t: t.active)
        return {
            "auto_task_ids": followed.ids,
            "auto_task_names": [t.name or "" for t in followed],
            "tasks": [{
                "id": t.id,
                "name": t.name,
                "project_name": t.project_id.name or "",
                "followed": t.id in followed.ids,
            } for t in linked],
        }

    @api.model
    def messenger_search_tasks(self, term, limit=8):
        """Recherche de tâches pour le sélecteur inline de la Messagerie."""
        domain = [("name", "ilike", term)] if term else []
        tasks = self.env["project.task"].search(domain, limit=int(limit), order="write_date desc")
        return [{
            "id": t.id,
            "name": t.name,
            "project_name": t.project_id.name or "",
        } for t in tasks]

    @api.model
    def messenger_post_to_task(self, thread_id, task_id, message_ids=None, call_ids=None):
        """Poste une sélection (ou toute la conversation chargée) sur une tâche.

        Délègue à `messenger_post_to_target`, qui vise n'importe quelle fiche.
        Ce point d'entrée-ci reste parce que la Messagerie déployée chez un
        locataire dont les assets sont encore en cache l'appelle toujours, et
        parce que « tâche » est le cas courant."""
        task = self.env["project.task"].browse(int(task_id)).exists()
        if not task:
            raise UserError(self.env._("Task not found."))
        res = self.messenger_post_to_target(
            thread_id, "project.task", task.id,
            message_ids=message_ids, call_ids=call_ids,
        )
        res["task_name"] = task.name
        res["project_name"] = task.project_id.name or ""
        return res

    # ── Rattachement d'un message à n'importe quelle fiche ─────────

    @api.model
    def messenger_search_targets(self, term, limit=5):
        """Fiches proposables pour rattacher un message, groupées par modèle.

        Délègue au socle `bf.chatter.target`, le même résolveur que le sorcier :
        donc une URL collée, `task:42` ou `INV/2026/00017` fonctionnent
        depuis la bulle comme depuis le sorcier."""
        return self.env["bf.chatter.target"].search_targets(term, limit=limit)

    @api.model
    def messenger_post_to_target(self, thread_id, res_model, res_id,
                                 message_ids=None, call_ids=None):
        """Poste une sélection sur n'importe quelle fiche à chatter, et enregistre
        le rattachement de chaque élément.

        Un seul point d'entrée sert la bulle (un message) et le mode sélection
        (plusieurs) : deux chemins auraient fini par produire deux notes de
        formes différentes selon le geste, ce que `_render_task_post_body` avait
        justement été remonté sur le modèle pour éviter.

        Les identifiants reçus du client sont réduits au fil visé avant tout
        envoi : on ne poste jamais un message qu'un appelant aurait glissé dans
        la charge utile."""
        thread = self.with_context(active_test=False).browse(int(thread_id))
        thread._check_messenger_access()
        record = self.env["bf.chatter.target"]._browse_if_allowed(
            str(res_model), int(res_id),
        )
        if not record:
            raise UserError(self.env._("Record not found or not accessible."))
        # `_browse_if_allowed` ne garantit que la LECTURE ; poser une note dans
        # un chatter est une écriture, et le sorcier exige déjà ce droit-là.
        try:
            record.check_access("write")
        except AccessError as exc:
            raise UserError(self.env._(
                "Access denied on %(model)s #%(id)s: %(error)s",
                model=res_model, id=res_id, error=exc,
            )) from exc

        messages, calls = thread._messenger_selection(message_ids, call_ids)
        if not messages and not calls:
            raise UserError(self.env._("Nothing to post."))

        bodies = []
        if messages:
            bodies.append(messages._render_task_post_body())
        if calls:
            bodies.append(calls._render_task_post_body())
        note = record.message_post(
            body=Markup("").join(b for b in bodies if b),
            message_type="comment",
            subtype_xmlid="mail.mt_note",
        )
        Link = self.env["sms.archive.link"]
        if messages:
            Link._register_links(messages, record, note=note)
        if calls:
            Link._register_links(calls, record, note=note)
        if record._name == "project.task" and record.id not in thread.task_ids.ids:
            thread.write({"task_ids": [(4, record.id, 0)]})
        return {
            "count": len(messages) + len(calls),
            "name": record.display_name,
            # Clés en CHAÎNES : un dictionnaire à clés entières traverse JSON-RPC
            # (le navigateur les relit indifféremment) mais fait échouer XML-RPC
            # à la sérialisation, et ce même point d'entrée sert les deux.
            "links": Link._targets_for_rpc(messages) if messages else {},
        }

    def _messenger_selection(self, message_ids=None, call_ids=None):
        """Réduit au fil courant les identifiants venus du client.

        Listes vides = tout le fil, comme `messenger_post_to_task` l'a toujours
        fait : le bouton « → Tâche » hors mode sélection poste la conversation
        chargée."""
        self.ensure_one()
        if message_ids:
            messages = self.message_ids.filtered(lambda m: m.id in set(message_ids))
        elif call_ids:
            messages = self.env["sms.archive.message"]
        else:
            messages = self.message_ids
        calls = (self.call_ids.filtered(lambda c: c.id in set(call_ids))
                 if call_ids else self.env["call.archive.call"])
        return messages, calls

    @api.model
    def messenger_unlink_message(self, thread_id, message_id, link_id):
        """Défait un rattachement : la ligne s'en va, et la note du chatter avec
        elle quand plus aucun rattachement ne la vise."""
        thread = self.with_context(active_test=False).browse(int(thread_id))
        thread._check_messenger_access()
        message = thread.message_ids.filtered(lambda m: m.id == int(message_id))
        if not message:
            raise UserError(self.env._("Message not found in this conversation."))
        link = message.link_ids.filtered(lambda l: l.id == int(link_id))
        if not link:
            raise UserError(self.env._("Link not found."))
        removed = link.action_undo()
        return {
            "links": self.env["sms.archive.link"]._targets_for(message).get(message.id, []),
            "note_removed": bool(removed),
        }


    @api.model
    def messenger_set_auto_task(self, thread_id, task_id, follow=None):
        """Ajoute ou retire une tâche du suivi automatique du fil.

        `follow` à None = bascule. `task_id` à faux coupe tout le suivi, ce qui
        garde le geste « arrêter de suivre » accessible en un clic quand
        plusieurs tâches sont branchées."""
        thread = self.with_context(active_test=False).browse(int(thread_id))
        thread._check_messenger_access()
        if not task_id:
            thread.write({"auto_post_task_ids": [(5, 0, 0)]})
        else:
            task_id = int(task_id)
            already = task_id in thread.auto_post_task_ids.ids
            add = (not already) if follow is None else bool(follow)
            thread.write({
                "auto_post_task_ids": [(4 if add else 3, task_id, 0)],
            })
        followed = thread.auto_post_task_ids.filtered(lambda t: t.active)
        return {
            "auto_task_ids": followed.ids,
            "auto_task_names": [t.name or "" for t in followed],
        }

    @api.model
    def messenger_toggle_pin(self, thread_id):
        thread = self.with_context(active_test=False).browse(int(thread_id))
        thread._check_messenger_access()
        thread.is_pinned = not thread.is_pinned
        return thread.is_pinned

    @api.model
    def mark_all_read(self):
        """Marque tous les SMS entrants non lus de l'utilisateur comme lus."""
        # Lu en sudo, donc hors de la règle multi-sociétés : la
        # portée des sociétés cochées s'écrit ici, sinon « tout marquer lu »
        # viderait le compteur d'une société cachée.
        # Seulement les messages lisibles (règles, donc sociétés cochées) des
        # fils lisibles : une archive sans société dans le fil d'une société
        # décochée ne se marque pas lue d'ici. Écrits en sudo, comme avant.
        unread = self.env["sms.archive.message"].search(
            self._accessible_message_domain() + [
                ("direction", "=", "in"),
                ("is_read", "=", False),
                ("thread_id", "in", self._visible_thread_query()),
            ]
        ).sudo()
        touched = unread.thread_id
        unread.write({"is_read": True})
        # « Lu » est un état de fil, pas de personne : sur une ligne partagée, le
        # compteur des collègues doit retomber avec le nôtre.
        self._ping_unread(self.env.user | touched._notify_users())
        self._up_clear(self.env.user)
        return self.get_unread_summary()

    @api.model
    def messenger_set_thread_read(self, thread_id, read):
        """Bascule l'état lu/non-lu d'un fil (pour « marquer non lu »)."""
        thread = self.with_context(active_test=False).browse(int(thread_id))
        thread._check_messenger_access()
        if read:
            self._visible_inbound(thread, unread=True).write({"is_read": True})
        else:
            inbound = self._visible_inbound(thread)
            if inbound:
                inbound[-1].is_read = False
        self._ping_unread(thread._notify_users())
        return self.get_unread_summary()

    @api.model
    def start_conversation(self, line_id, phone, contact_name=None):
        """Ouvre (ou crée) un fil pour composer un nouveau message."""
        line = self.env["sms.archive.line"].sudo().browse(int(line_id))
        if line.exists() and not line._is_usable_by():
            raise UserError(self.env._("This line is not accessible to you."))
        owner = line.owner_id.id if line.exists() else self.env.uid
        phone_norm = self.normalize_phone(phone)
        if not phone_norm:
            raise UserError(self.env._("Invalid number."))
        if owner != self.env.uid and not self.env.su:
            return self._fil_sur_la_ligne_d_autrui(
                line, owner, phone_norm, phone, contact_name).id
        thread = self._get_or_create(
            phone_norm, owner, phone, contact_name,
            line_id=line.id if line.exists() else None,
        )
        return thread.id

    @api.model
    def _fil_sur_la_ligne_d_autrui(self, line, owner, phone_norm, phone, contact_name=None):
        """Le fil où atterrit un appelant qui n'est pas propriétaire
        de la ligne (ouvrir une conversation, envoyer).

        * le fil du propriétaire existe et l'appelant peut déjà le LIRE (cette
          ligne, non confidentiel) : c'est lui, mais on ne le désarchive ni ne
          le rattache (fil d'autrui) ;
        * il existe mais l'appelant ne peut pas le lire (ligne privée, import,
          fil confidentiel) : on ne l'atteint JAMAIS ; l'appelant reçoit SON
          propre fil pour ce numéro sur cette ligne (créé au besoin) ;
        * il n'existe pas : comportement normal, fil du propriétaire sur cette
          ligne.
        ⚠️ Reste un bit : que le fil rendu appartienne à l'appelant plutôt qu'au
        propriétaire dit qu'un fil illisible existe (fils uniques par numéro et
        propriétaire). Jamais l'id, le contenu ni l'état de ce fil.
        """
        existant = self.sudo().with_context(active_test=False).search([
            ("phone_normalized", "=", phone_norm), ("owner_id", "=", owner),
        ], limit=1)
        if not existant:
            # Ouvrir un fil au nom du propriétaire ne fait pas lire SON carnet
            # personnel à l'appelant : le fil se nommera, s'il y a
            # lieu, au premier message reçu.
            fil = self.with_context(bf_sms_sans_carnets=True)._get_or_create(
                phone_norm, owner, phone, contact_name, line_id=line.id)
            return fil.with_context(self.env.context)
        lisible = self.with_context(active_test=False).search([("id", "=", existant.id)])
        if lisible and existant.line_id == line and not existant.is_hidden:
            return existant
        return self._get_or_create(phone_norm, self.env.uid, phone, contact_name, line_id=line.id)

    @api.model
    def _visible_thread_query(self):
        """Sous-requête des fils lisibles par la personne courante (règles du fil,
        donc sociétés cochées), archivés compris."""
        return self.with_context(active_test=False)._search([])

    @api.model
    def get_unread_summary(self):
        """Total + ventilation par fil des entrants non lus (compteur systray)."""
        Msg = self.env["sms.archive.message"]
        # Les messages lisibles (règles, sociétés cochées) des
        # fils lisibles ; le résumé ne liste jamais un fil qu'on ne peut ouvrir.
        domain = self._accessible_message_domain() + [
            ("direction", "=", "in"),
            ("is_read", "=", False),
            ("thread_id", "in", self._visible_thread_query()),
        ]
        total = Msg.search_count(domain)
        groups = Msg.read_group(domain, ["thread_id"], ["thread_id"], limit=20)
        # Un seul jeu : l'aperçu (calculé sous les règles) se lit pour tous en un lot.
        lot = self.browse([g["thread_id"][0] for g in groups if g.get("thread_id")])
        threads = []
        for g in groups:
            if not g.get("thread_id"):
                continue
            tid = g["thread_id"][0]
            thread = lot.browse(tid).with_prefetch(lot._prefetch_ids)
            threads.append({
                "id": tid,
                "contact": thread.contact_name or thread.phone_normalized or "",
                "count": g.get("__count") or g.get("thread_id_count") or 0,
                "preview": thread.last_message_preview or "",
            })
        return {"total": total, "threads": threads}
