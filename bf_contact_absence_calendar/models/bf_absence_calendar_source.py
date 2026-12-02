"""Lire un calendrier tenu à la main, et en proposer les absences.

Avant d'avoir un module, on note les vacances de ses clients quelque part. Le
calendrier réel qui a servi de modèle porte six entrées sous deux formes, et
c'est de là que viennent toutes les règles d'ici :

    🌴 Prénom - Société                 un marqueur seul, au jour du départ
    Prénom (Société) - vacances         idem
    Vacances - Prénom Nom               un départ...
    Retour de vacances Prénom           ...et son retour, quelques jours plus loin
    Vacances - Société - Lieu           un départ, avec une précision de plus
    Retour de vacances Société          son retour

⚠️ Le module ne CRÉE aucun contact et n'écrit rien dans le calendrier. Une
entrée dont le nom ne correspond à personne est rapportée telle quelle :
appeler « David » le mauvais David enverrait le courrier d'un client à un autre.

🔴 Aucune variable locale d'ici ne s'appelle `uid`, `user`, `cr`, `cursor` ni
`context`, et l'identifiant d'un événement s'appelle donc `uid_ics`. Ce n'est
pas de la coquetterie : quand le contexte ne porte pas de langue — le cas d'un
travail planifié, jamais celui d'un bouton — `_()` devine la langue en
FOUILLANT LES VARIABLES LOCALES DE CELUI QUI L'APPELLE (`tools/translate.py`,
`_get_uid`) et prend `uid` tel quel comme identifiant d'usager. Un `uid` de
calendrier est un UUID, qu'Odoo est alors allé chercher dans `res_users.id` :
`invalid input syntax for type integer`, et le travail planifié tombe. Le
bouton, lui, passait.
"""

import logging
import re
import unicodedata
from datetime import date, timedelta

import requests

from odoo import _, api, fields, models
from odoo.exceptions import UserError, ValidationError

_logger = logging.getLogger(__name__)

# Ce qui marque un RETOUR plutôt qu'un départ.
RX_RETOUR = re.compile(r"^\s*(retour(\s+de\s+vacances)?|de\s+retour|back)\b", re.I)
# Les préfixes qui n'appartiennent pas au nom de la personne.
RX_PREFIXE = re.compile(r"^\s*(vacances|conges?|absence|absent[e]?|fermeture|holidays?)\s*[-:]?\s*", re.I)
# Une entrée peut commencer par une frimousse : elle n'est pas un nom.
RX_ORNEMENT = re.compile(r"^[\W_]+", re.UNICODE)
# 🔴 Le mot qui dit la nature peut être en SUFFIXE autant qu'en préfixe :
# « Société - vacances » autant que « Vacances - Société ». Sans ça, « vacances »
# devient un indice de société et empêche l'appariement. Vu en lisant le vrai
# calendrier, pas en imaginant ses formes.
NATURES = {
    "vacances": "vacation", "vacance": "vacation", "conge": "leave",
    "conges": "leave", "absence": "other", "absent": "other",
    "absente": "other", "fermeture": "closure", "formation": "training",
    "congres": "training", "holidays": "vacation", "holiday": "vacation",
}
# 🔴 Au-delà de cette distance, un retour n'appartient plus au départ qu'il
# suit : c'est un autre voyage. Sans cette borne, un unique « Retour de
# vacances X » fermait TROIS départs du même raccourci, dont un vieux de
# quatorze mois. Vu en apprenant un raccourci au module, pas avant.
JOURS_MAX_ENTRE_DEPART_ET_RETOUR = 70
# La société notée entre parenthèses : « Prénom (Société) ».
RX_PARENTHESE = re.compile(r"^(?P<nom>[^(]+)\((?P<societe>[^)]+)\)\s*$")


def _sansaccent(texte):
    texte = unicodedata.normalize("NFD", texte or "")
    return "".join(c for c in texte if unicodedata.category(c) != "Mn").lower().strip()


class BfAbsenceCalendarSource(models.Model):
    _name = "bf.absence.calendar.source"
    _description = "Absence calendar to read"
    _order = "sequence, id"

    name = fields.Char(string="Name", required=True,
                       help="For you. For example \"Client holidays\".")
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    source_kind = fields.Selection(
        selection=[("nextcloud", "Nextcloud calendar (CalDAV)"),
                   ("odoo", "Odoo calendar")],
        string="Calendar kind", default="nextcloud", required=True,
        help="Where the calendar lives. A calendar moved from Nextcloud into "
             "Odoo keeps its entries and their identifiers.")
    odoo_calendar_key = fields.Selection(
        selection="_selection_odoo_calendars",
        string="Odoo calendar",
        help="An Odoo calendar served by the CalDAV server of Odoo.")
    odoo_calendar_user_id = fields.Many2one(
        "res.users", string="Odoo calendar picked by", readonly=True,
        copy=False, ondelete="set null",
        help="Whoever picked the Odoo calendar. Each read checks that this "
             "person can still open it.")
    config_key = fields.Selection(
        selection="_selection_config",
        string="Nextcloud connection",
        # ⚠️ Pas obligatoire à la création : on doit pouvoir poser le
        # calendrier et ses raccourcis avant d'avoir choisi la connexion. Le
        # manque est dit clairement au moment de lire, pas au moment d'écrire.
        help="The synchronisation already in place provides the address, "
             "the account and the app password. No new credential is "
             "asked for.")
    calendar_slug = fields.Char(
        string="Calendar identifier",
        help="The last part of the calendar address, for example "
             "\"migrated-vacances-cts\".")
    days_back = fields.Integer(
        string="Look back (days)", default=120, required=True,
        help="An absence noted more than four months ago is already over.")
    days_ahead = fields.Integer(
        string="Look ahead (days)", default=400, required=True)
    nature = fields.Selection(
        selection=[
            ("vacation", "Holiday"),
            ("leave", "Leave"),
            ("closure", "Shutdown"),
            ("training", "Training or conference"),
            ("other", "Other"),
        ],
        string="Default nature", default="vacation", required=True)
    alias_ids = fields.One2many(
        comodel_name="bf.absence.calendar.alias",
        inverse_name="source_id",
        string="Shortcuts",
        help="What gets written in the calendar that is nobody's name: "
             "initials, a nickname, a file name.")
    last_run = fields.Datetime(string="Last read", readonly=True)
    last_message = fields.Char(string="Result", readonly=True)

    # ------------------------------------------------------------------
    # La connexion, retrouvée sans en dépendre
    # ------------------------------------------------------------------
    MODELE_CONFIG = "nextcloud.calendar.sync.config"

    @api.model
    def _configs(self):
        """Les connexions Nextcloud disponibles, ou rien.

        🔴 Le modèle est cherché dans le registre plutôt qu'exigé au manifeste :
        le module qui le porte réclame `googleapiclient`, que toutes les images
        ne portent pas.
        """
        if self.MODELE_CONFIG not in self.env:
            return self.env["base"].browse()
        return self.env[self.MODELE_CONFIG].sudo().search([])

    @api.model
    def _selection_config(self):
        try:
            return [(str(c.id), "%s (%s)" % (c.name or c.id, c.nextcloud_user or "?"))
                    for c in self._configs()]
        except Exception:  # noqa: BLE001 - une liste vide vaut mieux qu'un écran mort
            return []

    def _config(self):
        self.ensure_one()
        if self.MODELE_CONFIG not in self.env:
            raise UserError(_(
                "Nextcloud calendar synchronisation is not installed: it "
                "is what holds the server address and the app password."))
        config = self.env[self.MODELE_CONFIG].sudo().browse(
            int(self.config_key or 0)).exists()
        if not self.config_key:
            raise UserError(_(
                "Pick the Nextcloud connection before reading the calendar."))
        if not config:
            raise UserError(_("The chosen Nextcloud connection no longer "
                              "exists."))
        return config

    # ------------------------------------------------------------------
    # L'agenda Odoo, trouvé sans en dépendre
    # ------------------------------------------------------------------
    MODELE_AGENDA_ODOO = "bf.dav.calendar"

    @api.model
    def _selection_odoo_calendars(self):
        """Les agendas Odoo servis en CalDAV que l'usager voit lui-même, ou rien.

        🔴 Comme la connexion Nextcloud : cherché dans le registre, pas exigé
        au manifeste. bf_dav_server n'est pas posé partout.

        🔴 SANS sudo : bf_dav_server réserve chaque agenda à son propriétaire
        (l'administrateur les voit tous). Lister en sudo donnait à tout usager
        interne le nom de tous les agendas de la base, et le moyen d'en lire
        les titres d'événements privés par une source.
        """
        if self.MODELE_AGENDA_ODOO not in self.env:
            return []
        try:
            return [(str(a.id), "%s (%s)" % (a.name, a.owner_id.name or "?"))
                    for a in self.env[self.MODELE_AGENDA_ODOO].search([])]
        except Exception:  # noqa: BLE001 - une liste vide vaut mieux qu'un écran mort
            return []

    # 🔴 Qui a choisi l'agenda ne s'écrit jamais à la main : c'est sous son
    # nom que chaque lecture revérifie l'accès, et l'écrire soi-même (le
    # superusager, par exemple) ferait sauter la revérification.
    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not self.env.su or "odoo_calendar_user_id" not in vals:
                vals["odoo_calendar_user_id"] = (
                    self.env.uid if vals.get("odoo_calendar_key") else False)
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.su:
            vals = {k: v for k, v in vals.items() if k != "odoo_calendar_user_id"}
        if "odoo_calendar_key" in vals and "odoo_calendar_user_id" not in vals:
            vals = dict(vals, odoo_calendar_user_id=(
                self.env.uid if vals["odoo_calendar_key"] else False))
        return super().write(vals)

    @api.model
    def _odoo_calendar_from_key(self, key):
        """L'agenda d'une clé, vide si la clé n'en désigne aucun."""
        Agenda = self.env[self.MODELE_AGENDA_ODOO]
        if not key or not str(key).isdigit() or int(key) > 2147483647:
            return Agenda
        return Agenda.browse(int(key)).exists()

    @api.constrains("source_kind", "odoo_calendar_key")
    def _check_odoo_calendar_access(self):
        """On ne branche une source que sur un agenda qu'on ouvre soi-même.

        🔴 Une sélection tirée d'une méthode n'est PAS validée à l'écriture
        (Odoo 18 : `Selection._selection` vaut None) : sans cette garde, une
        clé tapée à la main, par l'API, passait. La lecture, elle, tourne en
        sudo (le travail planifié n'a pas d'usager) : c'est donc ici, au choix
        de l'agenda, que se tient la frontière.
        """
        if self.env.su or self.MODELE_AGENDA_ODOO not in self.env:
            return
        for source in self:
            # 🔴 Quel que soit le type : une clé rangée sous « Nextcloud »
            # serait déjà choisie le jour où l'on bascule le type.
            if not source.odoo_calendar_key:
                continue
            agenda = self._odoo_calendar_from_key(source.odoo_calendar_key)
            if not agenda or not agenda.has_access("read"):
                raise ValidationError(_(
                    "You can only read an Odoo calendar you can open yourself."))

    def _entries(self):
        """Les entrées (uid_ics, jour, titre), d'où que vienne le calendrier."""
        self.ensure_one()
        if self.source_kind == "odoo":
            return self._odoo_entries()
        return self._parse_ics(self._fetch())

    def _odoo_entries(self):
        """Les événements d'un agenda Odoo, sous la forme que rend _parse_ics.

        ⚠️ Lecture seule. L'identifiant gardé est l'UID iCalendar de
        l'événement (bf_dav_uid) : un agenda versé depuis Nextcloud garde ses
        UID, et les suggestions déjà faites ne reviennent donc pas en double.
        🔴 Une occurrence de série n'a pas d'UID à elle : chaque occurrence
        générée reçoit un uuid neuf, et la série reconstruite en reçoit
        d'autres. L'UID iCalendar est celui de la série (calendar.recurrence),
        suivi du jour d'origine de l'occurrence (RECURRENCE-ID).
        🔴 Le jour d'un événement minuté se lit dans le fuseau de sa série
        (event_tz n'existe que pour une série en Odoo 18), sinon dans celui du
        propriétaire de l'agenda, jamais dans celui de qui lit : le
        travail planifié lit en UTC, le bouton dans le fuseau de l'usager, et
        la première lecture fige la date.
        🔴 Aucune variable locale ne s'appelle uid, user, cr ni context (voir
        l'en-tête du fichier).
        """
        self.ensure_one()
        if self.MODELE_AGENDA_ODOO not in self.env:
            raise UserError(_(
                "Odoo calendars are not installed here (CalDAV server of "
                "Odoo): choose a Nextcloud calendar instead."))
        agenda = self.sudo()._odoo_calendar_from_key(self.odoo_calendar_key)
        if not agenda:
            raise UserError(_("Pick the Odoo calendar to read."))
        # 🔴 La garde de l'écriture ne suffit pas : un agenda peut changer de
        # propriétaire après avoir été choisi. On revérifie donc à chaque
        # lecture, sous l'usager qui l'a choisi (l'administrateur technique
        # passe : c'est lui qui a posé les sources d'avant ce champ).
        choisi_par = self.sudo().odoo_calendar_user_id or self.sudo().create_uid
        if (not choisi_par or not choisi_par._is_superuser()) and not (
                choisi_par and agenda.with_user(choisi_par).has_access("read")):
            raise UserError(_(
                "The person who picked this Odoo calendar can no longer open "
                "it: pick it again."))
        today = fields.Date.context_today(self)
        debut = today - timedelta(days=max(0, self.days_back))
        fin = today + timedelta(days=max(1, self.days_ahead))
        evenements = self.env["calendar.event"].sudo().with_context(active_test=False).search([
            ("bf_dav_calendar_id", "=", agenda.id),
            ("active", "=", True),
            ("start", "<=", fields.Datetime.to_datetime(fin) + timedelta(days=1)),
            ("stop", ">=", fields.Datetime.to_datetime(debut)),
        ])
        sorties = []
        for ev in evenements:
            # 🔴 Le privé reste privé : la lecture tourne en sudo, et ce
            # qu'elle trouve (titres non reconnus, suggestions) est lisible
            # par les usagers internes. Odoo l'afficherait « Occupé ».
            if ev.privacy == "private" or (
                    not ev.privacy
                    and getattr(ev.user_id, "calendar_default_privacy", False) == "private"):
                continue
            if ev.allday and ev.start_date:
                jour = ev.start_date
            else:
                # event_tz d'un événement retombe sur le fuseau de qui lit
                # quand sa série n'en a pas : lire celui de la série même.
                fuseau = (ev.recurrence_id.event_tz or agenda.owner_id.tz
                          or ev.user_id.tz or "UTC")
                lecteur = self.with_context(tz=fuseau) if fuseau else self
                jour = fields.Datetime.context_timestamp(lecteur, ev.start).date()
            if not (debut <= jour <= fin):
                continue
            serie = ev.recurrence_id.bf_dav_uid if ev.recurrence_id else False
            uid_ics = serie or ev.bf_dav_uid or "odoo-calendar-event-%s" % ev.id
            if ev.bf_dav_recurrence_id:
                uid_ics = "%s/%s" % (uid_ics, ev.bf_dav_recurrence_id.strftime("%Y%m%dT%H%M%SZ"))
            titre = (ev.name or "").strip()
            if titre:
                sorties.append((uid_ics, jour, titre))
        return sorted(sorties, key=lambda t: t[1])

    # ------------------------------------------------------------------
    # La lecture CalDAV
    # ------------------------------------------------------------------
    def _url(self):
        self.ensure_one()
        if not (self.calendar_slug or "").strip():
            raise UserError(_(
                "Give the calendar identifier: the last part of its "
                "Nextcloud address."))
        config = self._config()
        base = (config.nextcloud_base_url or "").rstrip("/")
        compte = config.nextcloud_user or ""
        if not base or not compte:
            raise UserError(_(
                "The Nextcloud connection has neither an address nor an "
                "account."))
        return "%s/remote.php/dav/calendars/%s/%s/" % (
            base, compte, (self.calendar_slug or "").strip("/"))

    def _fetch(self):
        """Rend le texte des VEVENT du calendrier sur la fenêtre demandée.

        ⚠️ Lecture seule, et une seule requête : un REPORT CalDAV borné aux
        dates. Rien n'est écrit, et le calendrier n'entre pas dans l'agenda
        d'Odoo.
        """
        self.ensure_one()
        config = self._config()
        mdp = config._decrypt_value(config.nextcloud_app_password_encrypted)
        if not mdp:
            raise UserError(_(
                "The Nextcloud connection has no app password."))
        today = fields.Date.context_today(self)
        debut = (today - timedelta(days=max(0, self.days_back))).strftime("%Y%m%dT000000Z")
        fin = (today + timedelta(days=max(1, self.days_ahead))).strftime("%Y%m%dT235959Z")
        corps = (
            '<?xml version="1.0" encoding="utf-8" ?>'
            '<c:calendar-query xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">'
            '<d:prop><d:getetag/><c:calendar-data/></d:prop>'
            '<c:filter><c:comp-filter name="VCALENDAR">'
            '<c:comp-filter name="VEVENT">'
            '<c:time-range start="%s" end="%s"/>'
            '</c:comp-filter></c:comp-filter></c:filter>'
            '</c:calendar-query>' % (debut, fin)
        )
        rep = requests.request(
            "REPORT", self._url(),
            data=corps.encode("utf-8"),
            headers={"Depth": "1", "Content-Type": "application/xml; charset=utf-8"},
            auth=(config.nextcloud_user, mdp),
            timeout=60,
        )
        if rep.status_code >= 300:
            raise UserError(_(
                "The calendar answered %(code)s. Check the calendar "
                "identifier and the connection.", code=rep.status_code))
        return rep.text

    @api.model
    def _parse_ics(self, texte):
        """Les entrées du calendrier : (uid_ics, jour, titre), toutes journées."""
        sorties = []
        for bloc in re.findall(r"BEGIN:VEVENT(.*?)END:VEVENT", texte or "", re.S):
            # ⚠️ Une ligne ICS se replie sur la suivante avec une espace en
            # tête : sans ce recollage, un titre long est tronqué en silence.
            plat = re.sub(r"\r?\n[ \t]", "", bloc)
            uid_ics = re.search(r"^UID:(.+)$", plat, re.M)
            titre = re.search(r"^SUMMARY[^:]*:(.+)$", plat, re.M)
            debut = re.search(r"^DTSTART[^:]*:(\d{8})", plat, re.M)
            if not (uid_ics and titre and debut):
                continue
            brut = debut.group(1)
            try:
                jour = date(int(brut[:4]), int(brut[4:6]), int(brut[6:8]))
            except ValueError:
                continue
            propre = titre.group(1).replace("\\,", ",").replace("\\;", ";").strip()
            sorties.append((uid_ics.group(1).strip(), jour, propre))
        return sorted(sorties, key=lambda t: t[1])

    # ------------------------------------------------------------------
    # La lecture des titres
    # ------------------------------------------------------------------
    @api.model
    def _cle_personne(self, titre):
        """(clé de la personne, indices, est_un_retour) tirés d'un titre."""
        propre = RX_ORNEMENT.sub("", titre or "").strip()
        retour = bool(RX_RETOUR.match(propre))
        if retour:
            propre = RX_RETOUR.sub("", propre, count=1).strip(" -:")
        else:
            propre = RX_PREFIXE.sub("", propre, count=1).strip(" -:")
        morceaux = [m.strip() for m in re.split(r"\s+-\s+", propre) if m.strip()]
        # Les mots de nature, où qu'ils soient, ne sont pas des indices.
        morceaux = [m for m in morceaux if _sansaccent(m) not in NATURES]
        if not morceaux:
            return "", [], retour
        tete, indices = morceaux[0], morceaux[1:]
        entre = RX_PARENTHESE.match(tete)
        if entre:
            tete = entre.group("nom").strip()
            indices = [entre.group("societe").strip()] + indices
        return tete, indices, retour

    @api.model
    def _nature_du_titre(self, titre, defaut):
        """La nature nommée dans le titre, sinon celle de la source."""
        mots = re.split(r"[\s\-:()]+", _sansaccent(titre))
        for mot in mots:
            if mot in NATURES:
                return NATURES[mot]
        return defaut

    def _apparier(self, cle, indices):
        """Le contact qui porte ce nom, ou rien. Ne crée jamais personne.

        ⚠️ On refuse une correspondance ambiguë. « David » tout seul peut
        désigner trois personnes, et se tromper enverrait le courrier d'un
        client à un autre.

        🔴 Les raccourcis appris passent EN PREMIER. Un sigle ne ressemble à
        aucun nom : ce sont des initiales, et rapprocher des initiales d'un nom
        qui commence pareil serait exactement l'erreur qu'on refuse ailleurs.
        """
        Partner = self.env["res.partner"]
        cle_n = _sansaccent(cle)
        if not cle_n:
            return Partner
        for alias in self.alias_ids:
            if _sansaccent(alias.label) == cle_n:
                return alias.partner_id
        exact = Partner.search([("name", "=ilike", cle)], limit=2)
        if len(exact) == 1:
            return exact
        candidats = Partner.search([("name", "ilike", cle)], limit=20)
        candidats = candidats.filtered(
            lambda p: _sansaccent(p.name).split() and
            _sansaccent(p.name).startswith(cle_n.split()[0]))
        if indices:
            indice_n = _sansaccent(indices[0])
            serres = candidats.filtered(
                lambda p: indice_n in _sansaccent(p.parent_id.name or "")
                or indice_n in _sansaccent(p.name))
            if len(serres) == 1:
                return serres
            candidats = serres or candidats
        return candidats if len(candidats) == 1 else Partner

    # ------------------------------------------------------------------
    # La passe
    # ------------------------------------------------------------------
    def action_read(self):
        """Lit le calendrier et propose ce qu'il y trouve."""
        Suggestion = self.env["bf.partner.absence.suggestion"]
        total_poses = 0
        for source in self:
            entrees = source._entries()
            departs, retours = [], []
            for uid_ics, jour, titre in entrees:
                cle, indices, est_retour = source._cle_personne(titre)
                if not cle:
                    continue
                if est_retour:
                    retours.append((_sansaccent(cle), jour))
                else:
                    departs.append((uid_ics, jour, titre, cle, indices))

            poses, sans_contact, deja = 0, [], 0
            # 🔴 Un retour se consomme UNE fois. Il ferme le départ qu'il suit
            # de plus près, pas tous ceux d'avant. Les départs sont donc
            # parcourus dans l'ordre, et le retour retenu est retiré du lot.
            departs.sort(key=lambda d: d[1])
            restants = list(retours)
            for uid_ics, jour, titre, cle, indices in departs:
                if Suggestion.search_count([("calendar_uid", "=", uid_ics)]):
                    deja += 1
                    continue
                partner = source._apparier(cle, indices)
                if not partner:
                    sans_contact.append(titre)
                    continue
                # 🔴 Le retour le plus proche APRÈS le départ, apparié sur un
                # PRÉFIXE : « Retour de vacances Prénom » ne répète pas le
                # nom de famille de « Vacances - Prénom Nom ». L'appariement
                # à l'identique laissait la période sans fin.
                depart_n = _sansaccent(cle)
                candidats = [
                    (k, d) for k, d in restants
                    if d > jour
                    and (d - jour).days <= JOURS_MAX_ENTRE_DEPART_ET_RETOUR
                    and (depart_n.startswith(k) or k.startswith(depart_n))
                ]
                fin = False
                if candidats:
                    retenu = min(candidats, key=lambda kd: kd[1])
                    restants.remove(retenu)
                    fin = retenu[1] - timedelta(days=1)
                if self.env["bf.partner.absence"].search_count([
                    ("partner_id", "=", partner.id),
                    ("date_from", "<=", fin or jour),
                    ("date_to", ">=", jour),
                ]):
                    deja += 1
                    continue
                Suggestion.create({
                    "partner_id": partner.id,
                    "date_from": jour,
                    "date_to": fin or False,
                    "nature": source._nature_du_titre(titre, source.nature),
                    "detected_by": "calendrier",
                    "read_by": "calendrier" if fin else False,
                    "calendar_uid": uid_ics,
                    "calendar_label": titre[:120],
                })
                poses += 1
            total_poses += poses
            message = _(
                "%(poses)s proposed, %(deja)s already known, %(sans)s "
                "with no recognised contact.",
                poses=poses, deja=deja, sans=len(sans_contact))
            if sans_contact:
                message += " " + _("Not recognised: %s") % ", ".join(sans_contact[:5])
            source.write({"last_run": fields.Datetime.now(),
                          "last_message": message[:250]})
            _logger.info("bf_contact_absence_calendar: %s -> %s",
                         source.name, message)
        if not total_poses:
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {"type": "info", "sticky": False,
                           "message": self[:1].last_message or _("Nothing new.")},
            }
        return {
            "type": "ir.actions.act_window",
            "name": _("Proposed absences"),
            "res_model": "bf.partner.absence.suggestion",
            "view_mode": "list,form",
            "domain": [("calendar_uid", "!=", False), ("state", "=", "pending")],
        }

    @api.model
    def _cron_read_all(self):
        """Chaque source à part : une source en erreur ne fait plus tomber
        les autres, et son erreur se lit dans son résultat."""
        sources = self.search([])
        for source in sources:
            try:
                with self.env.cr.savepoint():
                    source.action_read()
            except UserError as erreur:
                _logger.warning("bf_contact_absence_calendar: %s -> %s",
                                source.name, erreur)
                source.write({"last_run": fields.Datetime.now(),
                              "last_message": str(erreur)[:250]})
        return len(sources)
