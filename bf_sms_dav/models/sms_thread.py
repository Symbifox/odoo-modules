"""Le nom d'un fil SMS suit les carnets personnels de son propriétaire.

``bf_sms_archive`` (18.0.5.28.0) nomme un fil sans fiche Odoo depuis les
carnets de son propriétaire, mais seulement quand le fil naît ou reçoit un
message, et il ne touche plus jamais un nom déjà posé. Ici, le nom SUIT la
carte : l'écouteur de ``bf_dav_server`` (``models/dav_addressbook.py``) appelle
``_bf_sms_dav_follow`` sur les fils que le changement concerne.

Provenance du nom : ``dav_contact_name`` garde le nom que les carnets ont donné
au fil. Le nom vient d'un carnet tant que ``contact_name`` lui est ÉGAL, et
tout autre écrivain du nom ou de la fiche efface la marque (``write``) : un
nom venu de l'export XML, de VoIP.ms, d'une fiche ou d'une retouche à la main
n'est plus jamais touché, même retapé à l'identique.

🔴 AUCUNE clé de contexte venue d'un client ne
pilote le suivi. Le contexte d'un appel RPC est sérialisable (JSON) : ce que le
pont se passe d'une méthode à l'autre (adoption par le geste, bénéficiaires
d'un carnet supprimé, écriture par le pont) voyage dans des OBJETS Python
(``Adoption``, ``Beneficiaires``, ``_PAR_LE_PONT``), qu'aucun client ne peut
fabriquer. Le suivi se juge dans un contexte neuf (``_bf_sms_dav_propre``) :
``bf_sms_sans_carnets``, ``active_test`` ou une clé inventée par l'appelant n'y
entrent pas. Inventaire des clés lues par le pont : celles-là seules, par
``isinstance`` ou ``is``.
"""

import logging
import re

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.service.model import PG_CONCURRENCY_EXCEPTIONS_TO_RETRY

_logger = logging.getLogger(__name__)

#: Fils nommés par la migration 18.0.5.28.0 de bf_sms_archive, en attente du pont.
CLE_A_SUIVRE = "bf_sms_dav.fils_a_suivre"

#: Clés de contexte du pont. Leurs VALEURS sont des objets Python : un client
#: RPC peut poser la clé, jamais la valeur attendue.
CLE_ADOPTION = "bf_sms_dav_adoption"
CLE_ECRITURE = "bf_sms_dav_ecriture"
CLE_BENEFICIAIRES = "bf_sms_dav_beneficiaires"
_PAR_LE_PONT = object()


class Adoption:
    """Le geste « Ajouter à un carnet » : le fil ``thread_id`` de l'usager
    ``uid`` prend le nom de la carte ``nom`` qu'il vient d'ajouter, même s'il
    portait un nom venu d'ailleurs, mais seulement si c'est bien ce nom que
    rendent ses carnets."""

    __slots__ = ("thread_id", "uid", "nom")

    def __init__(self, thread_id, uid, nom):
        self.thread_id, self.uid, self.nom = thread_id, uid, nom


class Beneficiaires(frozenset):
    """Les bénéficiaires d'un carnet qu'on supprime, relevés avant la cascade."""


def nom_de_carte(nom):
    """Le nom tel que ``_bf_dav_add_simple_card`` l'écrit (espaces réduits)."""
    return " ".join(re.sub(r"[\x00-\x1f\x7f]", " ", nom or "").split())


class SmsArchiveThread(models.Model):
    _inherit = "sms.archive.thread"

    dav_contact_name = fields.Char(
        string="Name given by an address book",
        readonly=True,
        copy=False,
        # Le nom d'une carte personnelle : seul le serveur le lit (en sudo).
        groups="base.group_system",
        help="The name the owner's personal address books gave this "
             "conversation. While the contact name is equal to it, the name "
             "follows the card; any other name is never changed.",
    )

    # ── Contexte neuf et provenance ────────────────────────────────

    def _bf_sms_dav_propre(self):
        """Ces fils en sudo, dans un contexte NEUF : rien de l'appelant ne juge."""
        return self.with_env(self.env(context={"active_test": False}, su=True))

    def _bf_sms_dav_from_books(self):
        """Vrai si le nom affiché du fil est celui qu'un carnet lui a donné."""
        self.ensure_one()
        fil = self.sudo()
        return bool(fil.dav_contact_name) and fil.contact_name == fil.dav_contact_name

    def _bf_sms_dav_ecrire(self, vals):
        """Écriture du nom PAR LE PONT (seule à garder la marque)."""
        return self.sudo().with_context(**{CLE_ECRITURE: _PAR_LE_PONT}).write(vals)

    # ── Qui lit le fil change ; qui écrit le nom ───────────────────

    #: Champs du fil qui décident qui le lit (voir ``_dav_name_allowed``).
    _BF_SMS_DAV_READERS = ("line_id", "is_hidden", "owner_id")

    def write(self, vals):
        # Un nom ou une fiche écrits par un autre que le pont
        # effacent la marque. La marque se lit AVANT, l'effacement se fait
        # APRÈS (en sudo : le champ est réservé aux administrateurs).
        autre_ecrivain = ({"contact_name", "partner_id"} & set(vals)
                          and self.env.context.get(CLE_ECRITURE) is not _PAR_LE_PONT)
        marques = self.sudo().filtered("dav_contact_name") if autre_ecrivain else None
        res = super().write(vals)
        if marques:
            marques.with_context(**{CLE_ECRITURE: _PAR_LE_PONT}).write({"dav_contact_name": False})
        if set(self._BF_SMS_DAV_READERS) & set(vals):
            self._bf_sms_dav_readers_changed([("id", "in", self.ids)])
        return res

    @api.model
    def _bf_sms_dav_readers_changed(self, domain):
        """Les lecteurs de ces fils ont changé : leur nom suit (``_bf_sms_dav_follow``
        efface le nom d'un carnet qu'un collègue lirait désormais, et nomme de
        nouveau un fil redevenu à son seul propriétaire). Jamais d'échec pour
        l'appelant, SAUF un conflit d'écriture : Odoo rejoue alors la requête
        entière (voir ``_bf_sms_dav_verrouiller``)."""
        self.env.flush_all()
        try:
            with self.env.cr.savepoint():
                fils = self._bf_sms_dav_propre().search(domain + [("partner_id", "=", False)])
                if fils:
                    # Un fil nommé par une transaction concurrente
                    # (après notre instantané) fait échouer ce verrou, et la
                    # requête est rejouée sur l'état à jour.
                    self.env.cr.execute(
                        "SELECT id FROM sms_archive_thread WHERE id = ANY(%s) FOR UPDATE",
                        (fils.ids,))
                fils._bf_sms_dav_follow()
        except PG_CONCURRENCY_EXCEPTIONS_TO_RETRY:
            raise
        except Exception as err:  # noqa: BLE001 - le type seul : l'erreur peut citer un nom
            _logger.warning("bf_sms_dav: following a change of readers failed (%s)", type(err).__name__)

    def _bf_sms_dav_verrouiller(self):
        """Verrou PARTAGÉ sur la ligne de ces fils avant de les
        nommer. Une ligne partagée par une transaction concurrente (verrou de
        son écriture, ou écriture validée après notre instantané) fait attendre
        puis échouer ce verrou en conflit de sérialisation : Odoo rejoue la
        requête, qui voit la ligne partagée et ne nomme pas. Coût : une
        requête par nomination ; les lignes ne s'écrivent presque jamais (ni
        le webhook ni l'ingestion n'y touchent), donc aucun conflit ordinaire."""
        lignes = self.sudo().line_id.ids
        if lignes:
            self.env.cr.execute(
                "SELECT id FROM sms_archive_line WHERE id = ANY(%s) FOR SHARE", (lignes,))

    def _fill_name_from_dav_books(self):
        """La nomination de ``bf_sms_archive`` (naissance du fil, message
        entrant, migration 18.0.5.28.0) marque désormais ce qu'elle nomme : un
        fil qu'elle a nommé n'avait ni fiche ni nom avant l'appel."""
        avant = self.sudo().filtered(
            lambda fil: not fil.partner_id and not fil._has_real_name())
        avant._bf_sms_dav_verrouiller()
        nommes = super()._fill_name_from_dav_books()
        if nommes:
            for fil in avant:
                if not fil.partner_id and fil._has_real_name():
                    fil._bf_sms_dav_ecrire({"dav_contact_name": fil.contact_name})
        return nommes

    # ── Le nom suit la carte ───────────────────────────────────────

    @api.model
    def _bf_sms_dav_threads_for(self, user_ids, phone_keys):
        """Fils des usagers ``user_ids`` dont le numéro est l'une des
        ``phone_keys`` (chiffres d'une carte, indicatif compris ou non : on
        compare les 10 derniers, comme ``_phone_key``). Archivés compris : un
        fil qu'on désarchive porte le bon nom. Les fils rattachés à une fiche
        sont écartés par ``_bf_sms_dav_follow``, pas ici : une seule garde."""
        cles = sorted({cle[-10:] for cle in phone_keys or () if len(cle) >= 10})
        ids = sorted({int(u) for u in user_ids or () if u})
        if not (cles and ids):
            return self._bf_sms_dav_propre().browse()
        self.flush_model(["owner_id", "phone_normalized"])
        self.env.cr.execute(
            "SELECT id FROM sms_archive_thread"
            " WHERE owner_id = ANY(%s)"
            " AND right(regexp_replace(phone_normalized, '[^0-9]', '', 'g'), 10) = ANY(%s)",
            (ids, cles),
        )
        return self._bf_sms_dav_propre().browse([row[0] for row in self.env.cr.fetchall()])

    def _bf_sms_dav_follow(self, adoption=None):
        """Recalcule le nom de ces fils depuis les carnets de leur propriétaire.

        * fil rattaché à une fiche : jamais touché ;
        * nom qui ne vient pas d'un carnet : jamais touché, sauf le fil d'où
          son propriétaire vient d'ajouter une carte (``adoption``, un objet
          ``Adoption`` passé par l'écouteur, jamais une clé de contexte), et
          seulement si c'est le nom de CETTE carte que rendent ses carnets ;
        * sinon le nom est ce que rendent les carnets : nouveau nom, ou fil
          sans nom quand la carte est partie ou que le numéro est ambigu ;
        * fil que d'autres que son propriétaire lisent (``_dav_name_allowed``) :
          jamais nommé par un carnet, et le nom d'un carnet qu'il portait part.

        Jugé dans un contexte neuf (``bf_sms_sans_carnets`` de l'appelant n'y
        entre pas). Rend le nombre de fils changés ; le propriétaire est
        prévenu par le bus (la Messagerie ouverte relit sa liste)."""
        fils = self._bf_sms_dav_propre()
        if not isinstance(adoption, Adoption):
            adoption = None
        Thread = fils.browse()
        changes = Thread
        for fil in fils:
            if fil.partner_id:
                continue
            du_carnet = fil._bf_sms_dav_from_books()
            adopte = bool(adoption and fil.id == adoption.thread_id
                          and fil.owner_id.id == adoption.uid)
            if fil._has_real_name() and not du_carnet and not adopte:
                continue
            nom = ""
            if fil._dav_name_allowed():
                nom = Thread._name_from_dav_books(fil.phone_normalized, fil.owner_id)
            if adopte and not du_carnet and fil._has_real_name():
                # Le nom venu d'ailleurs ne cède qu'au nom de la
                # carte ajoutée, jamais à une autre carte que le geste réveille.
                if not nom or nom.casefold() != adoption.nom.casefold():
                    continue
            if nom:
                if fil.contact_name != nom or fil.dav_contact_name != nom:
                    fil._bf_sms_dav_verrouiller()
                    fil._bf_sms_dav_ecrire({"contact_name": nom, "dav_contact_name": nom})
                    changes |= fil
            elif du_carnet:
                fil._bf_sms_dav_ecrire({"contact_name": "", "dav_contact_name": False})
                changes |= fil
        changes._bf_sms_dav_ping()
        return len(changes)

    def _bf_sms_dav_ping(self):
        """Prévient le propriétaire : sa Messagerie ouverte relit ses fils.
        Les identifiants seulement, jamais le nom."""
        par_proprio = {}
        for fil in self.sudo():
            if fil.owner_id.partner_id:
                par_proprio.setdefault(fil.owner_id.partner_id, []).append(fil.id)
        Bus = self.env["bus.bus"].sudo()
        for partner, ids in par_proprio.items():
            Bus._sendone(partner, "sms.archive/renamed", {"thread_ids": ids})

    @api.model
    def _bf_sms_dav_mark_existing(self):
        """Rattrapage à la pose : marque les fils que la migration 18.0.5.28.0
        de ``bf_sms_archive`` a nommés depuis les carnets, puis nomme ceux
        restés sans nom. Rend (fils listés, marqués, nommés).

        La liste vient de ``bf_sms_dav.fils_a_suivre`` (posée par cette
        migration, ou par le script de pose là où elle a déjà tourné), et
        chaque fil est revérifié : sans fiche, lu par son seul propriétaire, et
        nom toujours égal à ce que rendent ses carnets. Un nom égal à la carte
        ne suffit PAS à lui seul : des fils peuvent porter le nom de l'export du
        téléphone, égal à la carte, et ne doivent jamais être effacés."""
        ICP = self.env["ir.config_parameter"].sudo()
        brut = ICP.get_param(CLE_A_SUIVRE) or ""
        # ``isdecimal`` et non ``isdigit`` (comme la route mobile) :
        # « ² » est un chiffre pour ``isdigit``, mais ``int()``
        # le refuse, et l'exception emportait le crochet d'installation.
        ids = sorted({int(i) for i in brut.split(",") if i.strip().isdecimal()})
        Thread = self._bf_sms_dav_propre()
        marques = 0
        for fil in Thread.browse(ids).exists():
            if (fil.partner_id or fil.dav_contact_name or not fil._has_real_name()
                    or not fil._dav_name_allowed()):
                continue
            nom = Thread._name_from_dav_books(fil.phone_normalized, fil.owner_id)
            if nom and nom == fil.contact_name:
                fil._bf_sms_dav_ecrire({"dav_contact_name": nom})
                marques += 1
        if brut:
            ICP.set_param(CLE_A_SUIVRE, False)
        sans_nom = Thread.search([
            ("partner_id", "=", False), ("phone_normalized", "!=", False),
            ("dav_contact_name", "=", False),
        ]).filtered(lambda fil: not fil._has_real_name())
        nommes = sans_nom._fill_name_from_dav_books()
        return len(ids), marques, nommes

    # ── Messagerie : le geste « Ajouter à un carnet » ──────────────

    def _bf_sms_dav_numero_nommable(self):
        """Vrai si une carte peut nommer ce fil par son numéro.

        La nomination de ``bf_sms_archive``
        (``_name_from_dav_books``) ne reconnaît un numéro qu'à sa clé complète
        de 10 chiffres (``_phone_key``) ; un code court (3 à 9 chiffres) n'est
        jamais nommé par un carnet. Une seule règle, lue par le drapeau de la
        Messagerie et par le geste."""
        self.ensure_one()
        return len(self._phone_key(self.sudo().phone_normalized)) >= 10

    def _bf_sms_dav_suit_une_carte(self):
        """Vrai si ce fil suit déjà une carte de carnet : son nom affiché est
        celui qu'un carnet lui a donné (``_bf_sms_dav_from_books``).

        Le geste « Ajouter à un
        carnet » n'est plus offert, et il est refusé côté serveur, pour qu'un
        client ancien ou forgé ne crée pas une 2e carte. La carte retirée, le
        pont efface la marque et le geste revient ; un nom venu d'ailleurs
        (import, VoIP.ms, retouche) ne porte pas la marque et garde le geste.
        Une seule règle, lue par le drapeau de la Messagerie et par le geste.

        On ne refuse
        que si la personne peut MODIFIER la carte qui nomme le fil (un carnet à
        soi, ou partagé en lecture et écriture). Nommé par un carnet partagé en
        LECTURE seule, le fil garde le geste : la carte ajoutée dans un carnet à
        soi passe devant (les carnets à soi sont lus d'abord) et le fil la suit."""
        self.ensure_one()
        if not self._bf_sms_dav_from_books():
            return False
        return bool(self._bf_sms_dav_cartes_modifiables_qui_nomment())

    def _bf_sms_dav_cartes_modifiables_qui_nomment(self):
        """Les carnets (ids) où le propriétaire du fil peut modifier une carte
        qui donne au fil son nom : même numéro (lignes TEL, comme
        ``_dav_lookup``) et même nom. Comptes et identifiants seulement."""
        self.ensure_one()
        fil = self.sudo()
        owner = fil.owner_id
        cle = fil._phone_key(fil.phone_normalized)
        if not owner or len(cle) < 10:
            return []
        own, shared = fil._dav_books_of(owner)
        livres = own | shared
        if not livres:
            return []
        nom = (fil.dav_contact_name or "").strip().casefold()
        self.env["bf.dav.card"].flush_model()
        self.env.cr.execute(
            "SELECT DISTINCT book_id, name, vcard FROM bf_dav_card"
            " WHERE book_id = ANY(%s) AND vcard ~ %s",
            (livres.ids, "[^0-9A-Za-z]{0,3}".join(cle[-4:])))
        modifiables = []
        for book_id, nom_carte, vcard in self.env.cr.fetchall():
            if (nom_carte or "").strip().casefold() != nom or cle not in fil._vcard_phone_keys(vcard):
                continue
            livre = livres.browse(book_id)
            if livre in own or livre._bf_dav_can_edit(owner):
                modifiables.append(book_id)
        return sorted(set(modifiables))

    def _messenger_thread_dict(self, line_label=None, scoped=None):
        data = super()._messenger_thread_dict(line_label=line_label, scoped=scoped)
        fil = self.sudo()
        # Le geste n'a de sens que là où une carte nommerait le fil : un fil à
        # soi, sans fiche, que personne d'autre ne lit, à un numéro complet.
        data["can_add_to_book"] = bool(
            fil.owner_id.id == self.env.uid and not fil.partner_id
            and fil._bf_sms_dav_numero_nommable()
            and not fil._bf_sms_dav_suit_une_carte()
            and fil.with_context(bf_sms_sans_carnets=False)._dav_name_allowed())
        return data

    @api.model
    def get_messenger_config(self):
        config = super().get_messenger_config()
        config["add_to_book"] = True
        return config

    @api.model
    def _bf_sms_dav_books_payload(self, user=None):
        """Les carnets où ``user`` peut ajouter une carte, pour le sélecteur :
        les siens d'abord, puis ceux qu'on lui partage en lecture et écriture.

        ``default_book_id`` : le premier carnet dont la personne est
        propriétaire, sinon le premier offert.
        Une seule règle, lue par le web et par l'appli."""
        user = user or self.env.user
        Book = self.env["bf.dav.addressbook"].sudo().with_context(active_test=True)
        a_soi = Book.search([
            ("kind", "=", "personal"), ("owner_id", "=", user.id), ("active", "=", True),
        ], order="id")
        # Le niveau du partage est jugé par ``_bf_dav_can_edit`` (une seule garde).
        partages = Book.browse([livre.id for livre, _niveau in Book._bf_dav_shared_for(user)]) - a_soi
        partages = partages.sorted(lambda b: ((b.owner_id.name or "").casefold(),
                                              (b.name or "").casefold(), b.id))
        livres = [b for b in a_soi | partages if b._bf_dav_can_edit(user)]
        a_moi = [b for b in livres if b.owner_id == user]
        defaut = a_moi[0].id if a_moi else (livres[0].id if livres else False)
        return {
            "books": [{
                "id": b.id,
                "name": b.name or "",
                "is_mine": b.owner_id == user,
                "owner_name": b.owner_id.name or "",
            } for b in livres],
            "default_book_id": defaut,
        }

    @api.model
    def messenger_dav_books(self):
        """Carnets offerts au geste « Ajouter à un carnet » (Messagerie web)."""
        return self._bf_sms_dav_books_payload()

    def _bf_sms_dav_introuvable(self):
        """Une seule réponse pour « n'existe pas » et « pas à vous ».
        Ni le fil ni le carnet d'un autre ne se devinent à la réponse."""
        return AccessError(self.env._(
            "This conversation or this address book is not available to you."))

    @api.model
    def messenger_add_to_book(self, thread_id, book_id, name):
        """Ajoute le numéro du fil, sous ``name``, au carnet ``book_id``.

        Le nom du fil n'est PAS écrit ici : la carte créée passe par l'écouteur
        des carnets, qui nomme le fil comme pour une carte venue d'un appareil.
        Seul le propriétaire du fil fait ce geste, dans un carnet qui lui est
        offert ; la brique de ``bf_dav_server`` le juge encore sous son
        identité (jamais en sudo). Ses refus remontent tels quels."""
        if not isinstance(name, str) or isinstance(thread_id, bool) or isinstance(book_id, bool):
            raise UserError(self.env._("Invalid request."))
        try:
            thread_id, book_id = int(thread_id), int(book_id)
        except (TypeError, ValueError):
            raise UserError(self.env._("Invalid request.")) from None
        user = self.env.user
        thread = self.with_context(active_test=False).browse(thread_id).exists()
        fil = thread.sudo()
        if not thread or fil.owner_id != user:
            raise self._bf_sms_dav_introuvable()
        thread._check_messenger_access()
        offerts = {b["id"] for b in self._bf_sms_dav_books_payload(user)["books"]}
        if book_id not in offerts:
            raise self._bf_sms_dav_introuvable()
        if fil.partner_id:
            raise UserError(self.env._(
                "This conversation is linked to an Odoo contact: it takes its name from there."))
        if fil._bf_sms_dav_suit_une_carte():
            # Refusé AVANT toute carte ; le message ne nomme ni
            # la carte ni le carnet (le nom du fil, l'usager le voit déjà).
            raise UserError(self.env._(
                "This conversation already takes its name from an address book card. "
                "Edit that card instead of adding a second one."))
        if not fil._bf_sms_dav_numero_nommable():
            # Refusé AVANT toute carte (sinon, à 9 chiffres, la carte se
            # créait et le fil ne prenait jamais son nom).
            raise UserError(self.env._(
                "This number has fewer than 10 digits (a short code): an address book "
                "card would not name this conversation."))
        if not fil.with_context(bf_sms_sans_carnets=False)._dav_name_allowed():
            raise UserError(self.env._(
                "Colleagues read this conversation through a shared line: an address "
                "book card does not name it. Link it to an Odoo contact instead."))
        book = self.env["bf.dav.addressbook"].browse(book_id)
        adoption = Adoption(fil.id, user.id, nom_de_carte(name))
        carte = book.with_user(user).with_context(
            **{CLE_ADOPTION: adoption})._bf_dav_add_simple_card(name, fil.phone_normalized)
        data = thread._messenger_thread_dict()
        nom_carte = (carte.sudo().name or "").strip()
        res = self._bf_sms_dav_books_payload(user)
        res["thread"] = data
        # Faux quand une autre carte donne un autre nom au même numéro (carnet
        # à soi prioritaire, ou ambiguïté) : la Messagerie le dit.
        res["named"] = bool(nom_carte) and (
            (data.get("contact_name") or "").casefold() == nom_carte.casefold())
        return res
