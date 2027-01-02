# -*- coding: utf-8 -*-
"""Les gestes : « est-ce que je lui ai déjà souhaité ? ».

Une carte collective (`bf.celebration.board`) est organisée par quelqu'un pour
quelqu'un. Un GESTE, c'est autre chose : moi, envers une personne, une fois.
Bonne année à une cliente, joyeux anniversaire à un partenaire, condoléances à
un fournisseur. La question qu'il règle tient en une ligne, et elle revient
chaque janvier : est-ce que je l'ai déjà fait ?

Trois décisions commandent le reste :

* **Un geste appartient à la personne qui le fait.** La règle d'enregistrement
  est globale, sans groupe : ni un organisateur ni un administrateur ne lit les
  vœux d'un collègue. Seul le cron, en sudo, écrit pour tout le monde.
* **Aucune date de naissance n'est demandée ni tenue pour un contact.** Le
  module ne garde la date d'un employé qu'avec son consentement ; noter celle
  d'un client parce qu'on la connaît romprait la règle. On note le GESTE, quand
  il arrive : un vœu d'anniversaire porte la date du courriel, que seule la
  personne qui l'a écrit ou reçu lit (elle l'a déjà dans sa boîte), et rien ne
  le ramène l'année suivante. Entre collègues, rien n'est gardé.
* **Les occasions se configurent** (`bf.celebration.gesture.occasion`) : nom,
  période, formules à reconnaître. La liste fixe des cartes (`TYPES`) ne bouge
  pas : aucune migration des cartes, du cron ni des gabarits.

La détection lit `mail.message`, que le module a déjà en dépendance : chaque
courriel envoyé ou archivé y a son message, avec ses destinataires. Elle ne lit
que ce que la personne a ÉCRIT : le texte cité (Odoo le marque
`data-o-mail-quote`) et ce qui suit « a écrit : » sont retirés d'abord, sinon
la relance d'un vieux courriel ou la citation d'un « Bonne année ! » reçu
compterait comme un vœu donné. Sur une boîte réelle, c'était le cas de
quelques courriels sortants qui portaient une formule de bonne année.
"""

import logging
import re
import threading
import unicodedata
from datetime import timedelta

import pytz
from lxml import etree, html as lhtml

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, ValidationError
from odoo.modules import module as odoo_module
from odoo.tools import html2plaintext

_logger = logging.getLogger(__name__)

MOIS = [(str(n), str(n)) for n in range(1, 13)]

CANAUX = [
    ("email", "Email"),
    ("sms", "Text message"),
    ("phone", "Phone call"),
    ("video", "Video call"),
    ("in_person", "In person"),
    ("card", "Card or gift"),
    ("other", "Other"),
]

SENS = [
    ("given", "I wished them"),
    ("received", "They wished me"),
    ("skipped", "Not for this person"),
]

# Le paramètre qui retient le dernier message lu. Sans lui (installation,
# montée), la détection repart de `SCAN_JOURS` jours en arrière : assez pour
# couvrir la période du Nouvel An et celle des Fêtes.
PARAM_CURSEUR = "bf_celebrations.gesture_last_message_id"
PARAM_JOURS = "bf_celebrations.gesture_scan_since_days"
SCAN_JOURS = 45
LOT = 2000
LOTS_PAR_PASSE = 10
# Relecture à chaque passage de ce qui est né depuis RELIRE_HEURES, dans les
# RELIRE_FENETRE derniers `id` au plus (le balayage reste sur la clé primaire).
RELIRE_HEURES = 2
RELIRE_FENETRE = 20000

# Ce qu'Odoo marque comme cité à la réception d'un courriel, et ce que les
# clients de courriel courants posent autour d'une citation.
XPATH_CITATIONS = (
    "//*[@data-o-mail-quote] | //*[@data-o-mail-quote-node] | //blockquote"
    " | //*[contains(concat(' ', normalize-space(@class), ' '), ' gmail_quote ')]"
    " | //*[contains(concat(' ', normalize-space(@class), ' '), ' moz-cite-prefix ')]"
    " | //*[@id='divRplyFwdMsg'] | //*[@id='appendonsend']"
)

# Outlook (web et bureau) ne met pas la citation DANS un nœud : il pose un
# repère (`appendonsend`, puis l'en-tête « De : / Envoyé : » dans
# `divRplyFwdMsg`), et le courriel d'avant SUIT, en frères. Tout ce qui vient
# après le repère, dans l'ordre du document, est cité.
XPATH_REPERES_OUTLOOK = "//*[@id='appendonsend'] | //*[@id='divRplyFwdMsg']"

# L'en-tête d'une réponse, une fois le texte plié (minuscules, sans accents).
# Tout ce qui le suit est le courriel d'avant. Longueurs bornées : « le … a
# ecrit : » ne doit pas avaler un paragraphe entier.
ENTETES_REPONSE = re.compile(
    r"(?:\ble\s[^\n]{0,40}?\d{4}[^\n]{0,160}?a\s+ecrit\s*:"
    r"|\bon\s[^\n]{0,40}?\d{4}[^\n]{0,160}?wrote\s*:"
    r"|-{2,}\s*(?:original message|message d'origine|forwarded message|message transfere)"
    r"|^\s*(?:de|from)\s*:[^\n]*\n\s*(?:envoye|sent|date)\s*:"
    r"|_{10,})",
    re.MULTILINE,
)

# Un expéditeur automatique n'a pas souhaité quoi que ce soit à personne.
AUTOMATES = re.compile(
    r"(?:^|[._+-])(?:no-?reply|ne-?pas-?repondre|donotreply|mailer-daemon|"
    r"notifications?|newsletters?|bounces?)(?:[._+-]|@)",
    re.IGNORECASE,
)

# Une réponse d'absence n'est un vœu pour personne, ni dans un sens ni dans
# l'autre : la mienne partirait à chaque personne qui m'écrit en décembre.
# Par exemple : « Réponse automatique : … Joyeuses fêtes ».
REPONSES_AUTO = re.compile(
    r"^\s*(?:reponse automatique|automatic reply|auto(?:matic)?[- ]?reply|autoreply"
    r"|auto\s*:|out of (?:the )?office|absent|absence|abwesend)(?![a-z])",
)


def plier(texte):
    """Minuscules, sans accents ni ligatures, apostrophes droites : « Meilleurs
    Vœux » et « meilleurs voeux » se lisent pareil."""
    texte = (texte or "").replace("œ", "oe").replace("Œ", "oe")
    texte = texte.replace("æ", "ae").replace("Æ", "ae")
    texte = texte.replace("’", "'").replace("‘", "'").replace(" ", " ")
    texte = unicodedata.normalize("NFKD", texte)
    texte = "".join(c for c in texte if not unicodedata.combining(c))
    return texte.lower()


def _couper_apres(racine, noeud):
    """Retire `noeud` et tout ce qui le suit dans le document, texte compris."""
    courant = noeud
    while courant is not None and courant is not racine:
        parent = courant.getparent()
        for frere in list(courant.itersiblings()):
            parent.remove(frere)
        courant.tail = None
        courant = parent
    parent = noeud.getparent()
    if parent is not None:
        parent.remove(noeud)


def texte_ecrit(body):
    """Le texte que l'auteur a écrit, plié : sans citation ni courriel d'avant."""
    if not body:
        return ""
    texte = ""
    try:
        # Sous un parent : une citation à la RACINE du corps (un courriel qui
        # ne contient qu'elle) n'a pas de parent, et `drop_tree` la laissait.
        racine = lhtml.fragment_fromstring(str(body), create_parent="div")
    except (etree.ParserError, ValueError):
        racine = None
    if racine is not None:
        reperes = racine.xpath(XPATH_REPERES_OUTLOOK)
        if reperes:
            _couper_apres(racine, reperes[0])
        for noeud in racine.xpath(XPATH_CITATIONS):
            if noeud.getparent() is not None:
                noeud.drop_tree()
        # `itertext` garde les sauts de ligne des <br> et des blocs à peu près :
        # on en ajoute un après chaque bloc pour que les en-têtes de réponse
        # commencent une ligne.
        for noeud in racine.iter("br", "p", "div", "tr", "li"):
            noeud.tail = "\n" + (noeud.tail or "")
        texte = "".join(racine.itertext())
    else:
        try:
            texte = html2plaintext(str(body))
        except Exception:  # un corps que ni lxml ni Odoo ne lisent : rien d'écrit
            texte = ""
    texte = plier(texte)
    coupe = ENTETES_REPONSE.search(texte)
    if coupe:
        texte = texte[:coupe.start()]
    return texte


def motif_de(formule):
    """Une formule devient un motif à frontières de mot, espaces souples."""
    mots = plier(formule).split()
    if not mots:
        return None
    corps = r"\s+".join(re.escape(m) for m in mots)
    return re.compile(r"(?<![a-z0-9])" + corps + r"(?![a-z0-9])")


class CelebrationGestureOccasion(models.Model):
    _name = "bf.celebration.gesture.occasion"
    _description = "Occasion for a personal gesture"
    _order = "sequence, id"

    name = fields.Char(string="Occasion", required=True, translate=True)
    emoji = fields.Char(string="Emoji", default="✨")
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one(
        "res.company", string="Company",
        help="Empty: the occasion is offered in every company.")

    start_month = fields.Selection(MOIS, string="From month")
    start_day = fields.Integer(string="From day", default=1)
    end_month = fields.Selection(MOIS, string="To month")
    end_day = fields.Integer(string="To day", default=31)
    yearly = fields.Boolean(
        string="Once a year", default=True,
        help="Once a year per person: a second wish in the same season is "
             "not recorded twice. Off for the moments of life "
             "(congratulations, condolences), which can come back any time.")
    auto_detect = fields.Boolean(
        string="Detect in emails", default=True,
        help="Reads the emails sent and received during the period and records "
             "the gesture when one of the phrases below is in what the author "
             "wrote (quoted text is ignored).")
    keywords = fields.Text(
        string="Phrases to recognise",
        help="One per line. Case, accents and ligatures do not matter.")
    exclusions = fields.Text(
        string="Phrases that do not count",
        help="One per line. Removed from the text before the phrases above "
             "are looked for: \"fête nationale\" keeps \"Bonne fête "
             "nationale!\" from counting as a birthday.")
    audience_days = fields.Integer(
        string="People written to in the last (days)", default=120,
        help="The \"to greet\" list: the people you wrote to in this many "
             "days, minus those already greeted this season.")

    # Tableau de bord : propres à l'usager qui regarde.
    in_period = fields.Boolean(
        string="In period", compute="_compute_tableau")
    season = fields.Integer(string="Season", compute="_compute_tableau")
    season_label = fields.Char(string="Season label", compute="_compute_tableau")
    given_count = fields.Integer(string="Greeted", compute="_compute_tableau")
    to_greet_count = fields.Integer(string="To greet", compute="_compute_tableau")
    to_return_count = fields.Integer(
        string="To return", compute="_compute_tableau")

    @api.constrains("start_month", "start_day", "end_month", "end_day")
    def _check_periode(self):
        for occ in self:
            if bool(occ.start_month) != bool(occ.end_month):
                raise ValidationError(_(
                    "A period needs both a start and an end month, or "
                    "neither (all year)."))
            for jour in (occ.start_day, occ.end_day):
                if occ.start_month and not 1 <= (jour or 0) <= 31:
                    raise ValidationError(_("A day of the month goes from 1 to 31."))

    CHAMPS_SAISON = ("yearly", "start_month", "start_day", "end_month", "end_day")

    def write(self, vals):
        if set(self.CHAMPS_SAISON) & set(vals):
            self._fusionner_gestes_de_meme_saison(vals)
        return super().write(vals)

    def _fusionner_gestes_de_meme_saison(self, vals):
        """🔴 Cocher « Une fois par année » ou déplacer la période recalcule la
        saison des gestes de TOUS les usagers : deux félicitations de 2027 à la
        même cliente tombaient dans la même saison, l'index unique refusait
        l'enregistrement, et la personne qui configure ne voit pas les gestes
        des autres pour réparer. On garde le plus ancien de
        chaque saison, avec les notes des autres, et on retire les doublons."""
        Geste = self.env["bf.celebration.gesture"].sudo()
        retires = Geste
        for occ in self:
            virtuelle = self.new({
                champ: vals[champ] if champ in vals else occ[champ]
                for champ in self.CHAMPS_SAISON
            })
            groupes = {}
            for g in Geste.search([("occasion_id", "=", occ.id)], order="date, id"):
                saison = virtuelle._saison(g.date) or 0
                if saison:
                    cle = (g.user_id.id, g.partner_id.id, g.direction, saison)
                    groupes.setdefault(cle, []).append(g)
            for gestes in groupes.values():
                garde, autres = gestes[0], gestes[1:]
                if not autres:
                    continue
                notes = [n for n in [garde.note] + [a.note for a in autres] if n]
                if len(notes) > 1:
                    garde.note = "\n".join(notes)
                for a in autres:
                    retires |= a
        if retires:
            _logger.info("bf_celebrations: %s geste(s) fusionné(s) dans leur saison", len(retires))
            retires.unlink()

    # ------------------------------------------------------------------
    # Période et saison
    # ------------------------------------------------------------------

    def _bornes(self):
        self.ensure_one()
        return ((int(self.start_month), self.start_day or 1),
                (int(self.end_month), self.end_day or 31))

    def _dans_la_periode(self, jour):
        """Vrai si `jour` tombe dans la période. Une période qui enjambe le
        31 décembre (du 15 décembre au 31 janvier) se lit en deux morceaux."""
        self.ensure_one()
        if not self.start_month:
            return True
        debut, fin = self._bornes()
        cle = (jour.month, jour.day)
        if debut <= fin:
            return debut <= cle <= fin
        return cle >= debut or cle <= fin

    def _saison(self, jour):
        """L'année que porte un geste fait ce `jour`, ou False hors récurrence.
        Une période qui enjambe le 31 décembre porte l'année de sa FIN : un
        « bonne année » du 28 décembre 2026 compte pour le Nouvel An 2027."""
        self.ensure_one()
        if not self.yearly or not jour:
            return False
        if self.start_month:
            debut, fin = self._bornes()
            if debut > fin and (jour.month, jour.day) >= debut:
                return jour.year + 1
        return jour.year

    def _motifs(self):
        self.ensure_one()
        return [m for m in (motif_de(l) for l in (self.keywords or "").splitlines()) if m]

    def _reconnait(self, texte_plie):
        self.ensure_one()
        for exclu in (motif_de(l) for l in (self.exclusions or "").splitlines()):
            if exclu:
                texte_plie = exclu.sub(" ", texte_plie)
        return any(m.search(texte_plie) for m in self._motifs())

    # ------------------------------------------------------------------
    # Tableau de bord
    # ------------------------------------------------------------------

    def _aujourdhui(self):
        jour = self.env.context.get("bf_gesture_today")
        if jour:
            return fields.Date.to_date(jour)
        return fields.Date.context_today(self)

    def _partenaires_exclus(self):
        """Ni la société, ni OdooBot, ni soi-même ne sont des gens à souhaiter."""
        exclus = set(self.env["res.company"].sudo().search([]).partner_id.ids)
        racine = self.env.ref("base.partner_root", raise_if_not_found=False)
        if racine:
            exclus.add(racine.id)
        exclus.add(self.env.user.partner_id.id)
        return exclus

    def _auditoire_ids(self, jours):
        """Les contacts à qui l'usager a écrit (courriel ou message public) dans
        les `jours` derniers jours, du plus récent au plus ancien."""
        depuis = fields.Datetime.now() - timedelta(days=jours or 0)
        # 🔴 Avant l'execute : une recherche ORM entre l'execute et le fetchall
        # passe par le même curseur et remplace le résultat qu'on allait lire.
        exclus = self._partenaires_exclus()
        # 🔴 SQL brut : ce que l'ORM garde en mémoire n'est pas encore en base.
        self.env.flush_all()
        self.env.cr.execute("""
            SELECT rel.res_partner_id, MAX(m.date)
              FROM mail_message m
              JOIN mail_message_res_partner_rel rel ON rel.mail_message_id = m.id
         LEFT JOIN mail_message_subtype st ON st.id = m.subtype_id
             WHERE m.author_id = %s
               AND m.date >= %s
               AND m.message_type IN ('email', 'comment', 'email_outgoing')
               AND COALESCE(m.is_internal, FALSE) = FALSE
               AND COALESCE(st.internal, FALSE) = FALSE
          GROUP BY rel.res_partner_id
          ORDER BY MAX(m.date) DESC
        """, (self.env.user.partner_id.id, depuis))
        ids = [pid for pid, _d in self.env.cr.fetchall() if pid not in exclus]
        # Par la recherche normale : les contacts archivés ou hors des règles
        # de l'usager sortent ici.
        lisibles = set(self.env["res.partner"].search([("id", "in", ids)]).ids)
        return [pid for pid in ids if pid in lisibles]

    def _gestes_de_saison(self, saison):
        self.ensure_one()
        domaine = [("occasion_id", "=", self.id), ("user_id", "=", self.env.uid)]
        if self.yearly:
            domaine.append(("season", "=", saison or 0))
        return self.env["bf.celebration.gesture"].search(domaine)

    def _listes(self):
        """(à souhaiter, à rendre) pour l'usager, en ids de contacts."""
        self.ensure_one()
        saison = self._saison(self._aujourdhui())
        gestes = self._gestes_de_saison(saison)
        faits = set(gestes.filtered(
            lambda g: g.direction in ("given", "skipped")).partner_id.ids)
        recus = gestes.filtered(lambda g: g.direction == "received").partner_id
        a_souhaiter = [pid for pid in self._auditoire_ids(self.audience_days)
                       if pid not in faits]
        a_rendre = [pid for pid in recus.ids if pid not in faits]
        return a_souhaiter, a_rendre, gestes

    @api.depends_context("uid", "bf_gesture_today")
    def _compute_tableau(self):
        jour = self._aujourdhui()
        for occ in self:
            occ.in_period = bool(occ.start_month) and occ._dans_la_periode(jour)
            occ.season = occ._saison(jour) or 0
            occ.season_label = str(occ.season) if occ.season else ""
            if not occ.id:
                occ.given_count = occ.to_greet_count = occ.to_return_count = 0
                continue
            # Hors période, ou sans période (anniversaire, moments de vie), la
            # liste « à souhaiter » ne veut rien dire : on ne la calcule pas.
            if occ.in_period:
                a_souhaiter, a_rendre, gestes = occ._listes()
            else:
                a_souhaiter, a_rendre = [], []
                gestes = occ._gestes_de_saison(occ._saison(jour))
            occ.given_count = len(gestes.filtered(
                lambda g: g.direction == "given").partner_id)
            occ.to_greet_count = len(a_souhaiter)
            occ.to_return_count = len(a_rendre)

    def _action_contacts(self, liste, titre):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": titre,
            "res_model": "res.partner",
            "view_mode": "list,form",
            "views": [
                (self.env.ref("bf_celebrations.view_partner_list_bf_gesture").id, "list"),
                (False, "form"),
            ],
            "domain": [("bf_gesture_pending", "=", True)],
            "context": {
                "bf_gesture_occasion_id": self.id,
                "bf_gesture_list": liste,
                "create": False,
            },
        }

    def action_to_greet(self):
        return self._action_contacts("greet", _("%(occ)s: to greet", occ=self.name))

    def action_to_return(self):
        return self._action_contacts(
            "return", _("%(occ)s: they wished me, not answered yet", occ=self.name))

    def action_gestures(self):
        self.ensure_one()
        saison = self._saison(self._aujourdhui())
        domaine = [("occasion_id", "=", self.id)]
        if self.yearly:
            domaine.append(("season", "=", saison or 0))
        return {
            "type": "ir.actions.act_window",
            "name": self.name,
            "res_model": "bf.celebration.gesture",
            "view_mode": "list,form",
            "domain": domaine,
            "context": {"default_occasion_id": self.id},
        }

    # ------------------------------------------------------------------
    # Détection
    # ------------------------------------------------------------------

    @api.model
    def _cron_detecter(self):
        """Lit les messages arrivés depuis le dernier passage, par lots.

        🔴 Chaque lot est COMMIS avant le suivant, avec son curseur : un passage
        tué (délai, mémoire) garde ce qu'il a fait, et le suivant reprend où il
        s'est arrêté. Sans ça, tout repartait en arrière à chaque plantage, et
        Odoo éteint un cron après cinq échecs de suite sur sept jours. Pas de
        commit sous les essais : leur curseur ne se commet pas.
        """
        param = self.env["ir.config_parameter"].sudo()
        self.env.flush_all()
        curseur = self._lire_curseur()
        if curseur is None:
            # Pas de curseur (installation, montée) : on repart de N jours. Le
            # curseur 0 est une valeur légitime (base dont le premier message a
            # moins de N jours) ; il s'écrit tout de suite pour n'être plus
            # confondu avec « absent ».
            jours = int(param.get_param(PARAM_JOURS, SCAN_JOURS) or SCAN_JOURS)
            self.env.cr.execute(
                "SELECT MIN(id) FROM mail_message WHERE date >= %s",
                (fields.Datetime.now() - timedelta(days=jours),))
            premier = self.env.cr.fetchone()[0]
            if premier is None:
                self.env.cr.execute("SELECT COALESCE(MAX(id), 0) FROM mail_message")
                curseur = self.env.cr.fetchone()[0]
            else:
                curseur = premier - 1
            self._ecrire_curseur(curseur)
        # 🔴 La séquence des `id` n'est pas transactionnelle : un envoi groupé
        # validé après un courriel plus récent a des `id` PLUS PETITS que le
        # curseur, et ne serait jamais lu. On relit ce qui est né depuis
        # RELIRE_HEURES ; la création est idempotente (`_creer_nouveaux`, index).
        self.env.cr.execute("""
            SELECT MIN(id) FROM mail_message
             WHERE id > %s AND id <= %s
               AND create_date >= (now() AT TIME ZONE 'utc') - make_interval(hours => %s)
        """, (curseur - RELIRE_FENETRE, curseur, RELIRE_HEURES))
        recent = self.env.cr.fetchone()[0]
        depart = recent - 1 if recent else curseur
        commettre = not (odoo_module.current_test
                         or getattr(threading.current_thread(), "testing", False))
        crees = 0
        for _i in range(LOTS_PAR_PASSE):
            self.env.cr.execute("""
                SELECT id FROM mail_message
                 WHERE id > %s
                   AND message_type IN ('email', 'comment', 'email_outgoing')
                 ORDER BY id LIMIT %s
            """, (depart, LOT))
            ids = [r[0] for r in self.env.cr.fetchall()]
            if not ids:
                break
            crees += self.sudo()._detecter(self.env["mail.message"].sudo().browse(ids))
            depart = ids[-1]
            if depart > curseur:
                curseur = depart
                self._ecrire_curseur(curseur)
            if commettre:
                self.env.cr.commit()
                # Les corps lus ne servent plus : on ne les traîne pas d'un lot à l'autre.
                self.env.invalidate_all()
            if len(ids) < LOT:
                break
        if crees:
            _logger.info("bf_celebrations: %s geste(s) reconnu(s) dans les messages", crees)
        return crees

    # 🔴 Le curseur se lit et s'écrit en SQL, pas par `set_param` : celui-ci vide
    # les caches du registre de TOUS les processus (`clear_cache`), à chaque lot
    # commis. Conséquence : `get_param` peut en rendre une
    # valeur périmée ; le lire par `_lire_curseur`.
    @api.model
    def _lire_curseur(self):
        """Le curseur, ou None s'il est absent ou illisible (0 est une valeur)."""
        self.env["ir.config_parameter"].flush_model(["key", "value"])
        self.env.cr.execute(
            "SELECT value FROM ir_config_parameter WHERE key = %s", (PARAM_CURSEUR,))
        ligne = self.env.cr.fetchone()
        if not ligne:
            return None
        try:
            return int(ligne[0])
        except (TypeError, ValueError):
            _logger.warning("bf_celebrations: curseur illisible (%r), repris de %s jours",
                            ligne[0], SCAN_JOURS)
            return None

    @api.model
    def _ecrire_curseur(self, valeur):
        self.env["ir.config_parameter"].flush_model(["key", "value"])
        self.env.cr.execute("""
            INSERT INTO ir_config_parameter (key, value, create_uid, write_uid,
                                             create_date, write_date)
            VALUES (%s, %s, 1, 1, now() AT TIME ZONE 'utc', now() AT TIME ZONE 'utc')
            ON CONFLICT (key) DO UPDATE
               SET value = EXCLUDED.value, write_date = EXCLUDED.write_date
        """, (PARAM_CURSEUR, str(valeur)))
        self.env["ir.config_parameter"].invalidate_model(["value"])

    def _responsable(self, modele, res_id, internes):
        """L'usager interne actif du champ `user_id` de l'enregistrement, s'il en a un."""
        if not modele or not res_id or modele not in self.env:
            return set()
        champ = self.env[modele]._fields.get("user_id")
        if not champ or champ.type != "many2one" or champ.comodel_name != "res.users":
            return set()
        usager = self.env[modele].browse(res_id).exists().user_id
        if not (usager and usager in internes and usager.active):
            return set()
        # `hr.employee.user_id`, c'est l'employé lui-même : le geste, et son
        # lien au message, ne vont qu'à qui peut lire l'enregistrement.
        if not self.env[modele].with_user(usager).browse(res_id).has_access("read"):
            return set()
        return {usager}

    @staticmethod
    def _jour_local(moment, tz):
        """Le jour de `moment` (UTC naïf) dans le fuseau `tz` : un « Joyeuses
        fêtes » du 31 décembre 19 h 30 à Montréal est du 31, pas du 1er."""
        try:
            zone = pytz.timezone(tz or "UTC")
        except pytz.UnknownTimeZoneError:
            zone = pytz.utc
        return pytz.utc.localize(moment).astimezone(zone).date()

    def _cle(self, occ, usager_id, partenaire_id, sens, jour):
        """La clé d'unicité d'un geste : la saison pour une occasion annuelle,
        le jour pour les autres (deux condoléances à deux ans d'écart sont
        deux gestes ; deux courriels du même jour, un seul)."""
        return (usager_id, partenaire_id, occ.id, sens, occ._saison(jour) or jour)

    def _detecter(self, messages):
        """Reconnaît les gestes dans `messages` (sudo) ; rend le nombre créé.

        Chaque message est lu à part : un message qui plante est journalisé et
        sauté, il n'arrête ni le lot ni le curseur."""
        occasions = self.search([("auto_detect", "=", True)])
        if not occasions or not messages:
            return 0
        internes = self.env["res.users"].search([("share", "=", False)])
        contexte = {
            "usager_de": {u.partner_id.id: u for u in internes},
            "internes": internes,
            "exclus": set(self.env["res.company"].search([]).partner_id.ids),
            "tz_societe": self.env.company.partner_id.tz or "UTC",
        }
        racine = self.env.ref("base.partner_root", raise_if_not_found=False)
        if racine:
            contexte["exclus"].add(racine.id)
        a_creer, vus = [], set()
        for msg in messages:
            try:
                # Un savepoint par message : une erreur SQL n'empoisonne pas la
                # transaction pour les suivants.
                with self.env.cr.savepoint():
                    a_creer += self._gestes_du_message(msg, occasions, contexte, vus)
            except Exception:
                _logger.exception("bf_celebrations: message %s illisible, sauté", msg.id)
        return self._creer_nouveaux(a_creer, occasions)

    def _gestes_du_message(self, msg, occasions, ctx, vus):
        usager_de, exclus = ctx["usager_de"], ctx["exclus"]
        if not msg.author_id or msg.author_id.id in exclus or not msg.date:
            return []
        if msg.is_internal or (msg.subtype_id and msg.subtype_id.internal):
            return []
        if msg.model and msg.model.startswith("bf.celebration."):
            return []
        auteur = usager_de.get(msg.author_id.id)
        if auteur and not auteur.active:
            return []
        jour = self._jour_local(msg.date, (auteur.tz if auteur else None) or ctx["tz_societe"])
        candidates = occasions.filtered(lambda o: o._dans_la_periode(jour))
        if not candidates:
            return []
        sujet = plier(msg.subject or "")
        if REPONSES_AUTO.search(sujet):
            return []
        texte = texte_ecrit(msg.body)
        # Le sujet d'une réponse est celui de l'autre, et le composeur d'Odoo
        # reprend le nom de l'enregistrement : ni l'un ni l'autre n'est écrit
        # par l'auteur.
        if (sujet and not re.match(r"\s*(?:re|tr|fw|fwd|ref)\s*:", sujet)
                and sujet.strip() != plier(msg.record_name or "").strip()):
            texte = sujet + "\n" + texte
        reconnues = candidates.filtered(lambda o: o._reconnait(texte))
        if not reconnues:
            return []
        if auteur:
            paires = [(auteur, p, "given") for p in msg.partner_ids
                      if p.id not in exclus and p.id != auteur.partner_id.id
                      and not AUTOMATES.search(p.email or "")]
            directs = paires
        else:
            if msg.message_type != "email" or AUTOMATES.search(
                    msg.author_id.email or msg.email_from or ""):
                return []
            directs = [(usager_de[pid], msg.author_id, "received") for pid in msg.partner_ids.ids
                       if pid in usager_de and usager_de[pid].active]
            if not directs:
                directs = [(u, msg.author_id, "received") for u in self._responsable(
                    msg.model, msg.res_id, ctx["internes"])]
            destinataires = set(msg.partner_ids.ids)
            if msg.model and msg.res_id:
                destinataires |= set(self.env["mail.followers"].search([
                    ("res_model", "=", msg.model), ("res_id", "=", msg.res_id),
                ]).partner_id.ids)
            usagers = {usager_de[pid] for pid in destinataires
                       if pid in usager_de and usager_de[pid].active}
            if not usagers:
                # Personne d'interne ni en destinataire ni en abonné : le vœu
                # revient à qui porte l'enregistrement. C'est le cas d'un
                # courriel archivé (`bf.email`, son `user_id`), sans qu'on
                # dépende du module qui l'archive.
                usagers = self._responsable(msg.model, msg.res_id, ctx["internes"])
            paires = [(u, msg.author_id, "received") for u in usagers]
        sortie = []
        # Sans période (l'anniversaire), un vœu reçu ne va qu'à son destinataire
        # direct, ou au responsable de l'enregistrement : un abonné du fil n'a
        # pas eu sa fête ce jour-là.
        for occ in reconnues:
            sans_periode = not occ.start_month
            for usager, partenaire, sens in (directs if sans_periode else paires):
                # 🔴 Sans période (l'anniversaire), un geste daté EST une date de
                # naissance. Pour un collègue, le module ne la garde qu'avec son
                # consentement : aucun geste entre internes.
                if sans_periode and partenaire.id in usager_de:
                    continue
                if occ.company_id and occ.company_id not in usager.company_ids:
                    continue
                cle = self._cle(occ, usager.id, partenaire.id, sens, jour)
                if cle in vus:
                    continue
                vus.add(cle)
                sortie.append({
                    "user_id": usager.id,
                    "partner_id": partenaire.id,
                    "occasion_id": occ.id,
                    "direction": sens,
                    "date": jour,
                    "channel": "email",
                    "message_id": msg.id,
                    "origin": "auto",
                    "company_id": usager.company_id.id,
                })
        return sortie

    def _creer_nouveaux(self, a_creer, occasions):
        """Crée ce qui n'existe pas encore ; ce qui existe (une saisie à la
        main, un passage précédent) gagne."""
        if not a_creer:
            return 0
        Geste = self.env["bf.celebration.gesture"]
        existants = set()
        for g in Geste.search([
            ("user_id", "in", list({v["user_id"] for v in a_creer})),
            ("partner_id", "in", list({v["partner_id"] for v in a_creer})),
            ("occasion_id", "in", list({v["occasion_id"] for v in a_creer})),
        ]):
            existants.add(self._cle(g.occasion_id, g.user_id.id, g.partner_id.id,
                                    g.direction, g.date))
        nouveaux = []
        for v in a_creer:
            cle = self._cle(occasions.browse(v["occasion_id"]), v["user_id"],
                            v["partner_id"], v["direction"], v["date"])
            if cle not in existants:
                existants.add(cle)
                nouveaux.append(v)
        crees = 0
        for v in nouveaux:
            # Un à un, chacun dans son savepoint : une saisie à la main faite au
            # même instant (course) ne fait pas tomber les autres.
            try:
                with self.env.cr.savepoint():
                    Geste.create(v)
                crees += 1
            except Exception:
                _logger.warning("bf_celebrations: geste non créé %s", v, exc_info=True)
        return crees


class CelebrationGesture(models.Model):
    _name = "bf.celebration.gesture"
    _description = "Personal gesture"
    _order = "date desc, id desc"

    # 🔴 Lecture seule, et forcé à l'usager courant hors sudo (create, write) :
    # la règle d'enregistrement se vérifie APRÈS l'INSERT d'un create et AVANT
    # l'écriture d'un write. Un `user_id` libre laissait déduire les gestes d'un
    # collègue (l'unicité répondait avant la règle) et lui en fabriquer.
    user_id = fields.Many2one(
        "res.users", string="By", required=True, index=True, readonly=True,
        ondelete="cascade", default=lambda self: self.env.user)
    partner_id = fields.Many2one(
        "res.partner", string="Contact", required=True, index=True,
        ondelete="cascade")
    occasion_id = fields.Many2one(
        "bf.celebration.gesture.occasion", string="Occasion", required=True,
        ondelete="restrict", index=True,
        default=lambda self: self._occasion_par_defaut())
    direction = fields.Selection(
        SENS, string="Direction", required=True, default="given")
    date = fields.Date(
        string="Date", required=True, default=fields.Date.context_today)
    season = fields.Integer(
        string="Season", compute="_compute_season", store=True, index=True)
    channel = fields.Selection(CANAUX, string="Channel", default="email")
    message_id = fields.Many2one(
        "mail.message", string="Message", ondelete="set null", readonly=True,
        index="btree_not_null")
    origin = fields.Selection(
        [("manual", "Recorded by hand"), ("auto", "Detected in an email")],
        string="Origin", default="manual", required=True, readonly=True)
    note = fields.Text(string="Note")
    company_id = fields.Many2one(
        "res.company", string="Company", default=lambda self: self.env.company)

    def init(self):
        # 🔴 Un index PARTIEL, pas `_sql_constraints` : un Integer vide se
        # stocke 0, et une contrainte pleine refusait un deuxième geste de
        # condoléances au même contact, à vie. Seules les saisons comptent.
        self.env.cr.execute("""
            CREATE UNIQUE INDEX IF NOT EXISTS bf_celebration_gesture_saison_uniq
                ON bf_celebration_gesture (user_id, partner_id, occasion_id, direction, season)
             WHERE season <> 0
        """)

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            for vals in vals_list:
                vals["user_id"] = self.env.uid
                # 🔴 Seul le cron lie un message : un `message_id` fabriqué se
                # relit en sudo (`web_read` calcule le `display_name` d'un
                # many2one ainsi) et livrerait le nom du document de N'IMPORTE
                # QUEL message de la base.
                vals.pop("message_id", None)
                vals["origin"] = "manual"
        for vals in vals_list:
            self._refuser_doublon(vals)
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.su:
            if "user_id" in vals and any(g.user_id.id != vals["user_id"] for g in self):
                raise AccessError(_("A gesture belongs to whoever made it."))
            if {"message_id", "origin"} & set(vals):
                raise AccessError(_("Only the detection links a gesture to an email."))
        if {"partner_id", "occasion_id", "direction", "date", "user_id"} & set(vals):
            for g in self:
                self._refuser_doublon({
                    "user_id": vals.get("user_id", g.user_id.id),
                    "partner_id": vals.get("partner_id", g.partner_id.id),
                    "occasion_id": vals.get("occasion_id", g.occasion_id.id),
                    "direction": vals.get("direction", g.direction),
                    "date": vals.get("date", g.date),
                }, exclure=g.id)
        return super().write(vals)

    def _refuser_doublon(self, vals, exclure=None):
        """Le message clair, avant que l'index ne réponde en erreur de base."""
        occ = self.env["bf.celebration.gesture.occasion"].browse(vals.get("occasion_id"))
        jour = fields.Date.to_date(vals.get("date")) or fields.Date.context_today(self)
        saison = occ._saison(jour) if occ else False
        if not saison:
            return
        if self.search_count([
            ("user_id", "=", vals.get("user_id") or self.env.uid),
            ("partner_id", "=", vals.get("partner_id")),
            ("occasion_id", "=", occ.id),
            ("direction", "=", vals.get("direction") or "given"),
            ("season", "=", saison),
            ("id", "!=", exclure or 0),
        ]):
            raise ValidationError(_(
                "This gesture is already recorded for this person and this season."))

    @api.model
    def _occasion_par_defaut(self):
        """L'occasion en cours, s'il y en a une ; sinon rien."""
        occ_id = self.env.context.get("bf_gesture_occasion_id")
        if occ_id:
            return occ_id
        Occ = self.env["bf.celebration.gesture.occasion"]
        jour = Occ._aujourdhui()
        en_cours = Occ.search([("start_month", "!=", False)]).filtered(
            lambda o: o._dans_la_periode(jour))
        return en_cours[:1].id

    @api.depends("occasion_id", "occasion_id.yearly", "occasion_id.start_month",
                 "occasion_id.start_day", "occasion_id.end_month", "occasion_id.end_day",
                 "date")
    def _compute_season(self):
        for g in self:
            g.season = (g.occasion_id._saison(g.date) or 0) if g.occasion_id else 0

    @api.depends("occasion_id", "partner_id", "season")
    def _compute_display_name(self):
        for g in self:
            occ = g.occasion_id.name or ""
            if g.season:
                occ = f"{occ} {g.season}"
            g.display_name = " — ".join(x for x in (occ, g.partner_id.name) if x)

    def action_open_message(self):
        """Ouvre l'enregistrement où le courriel a été écrit."""
        self.ensure_one()
        msg = self.message_id
        if not msg or not msg.model or not msg.res_id:
            return False
        return {
            "type": "ir.actions.act_window",
            "res_model": msg.model,
            "res_id": msg.res_id,
            "view_mode": "form",
        }
