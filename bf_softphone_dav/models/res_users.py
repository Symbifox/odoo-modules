import logging
import re

from odoo import api, models

_logger = logging.getLogger(__name__)


class ResUsers(models.Model):
    _inherit = "res.users"

    @api.model
    def softphone_search_contacts(self, term, limit=8):
        """Les fiches res.partner de bf_softphone, PLUS les cartes des carnets
        personnels de l'usager.

        bf_softphone a déjà contrôlé le groupe et l'étranglement (une
        AccessError ou un refus passent tels quels) et lu les fiches sous les
        règles de l'appelant. On ajoute les cartes que
        ``sms.archive.thread._dav_card_suggestions`` rend pour CET usager : ses
        carnets personnels actifs, puis ceux qu'on lui partage (la frontière
        que bf_dav_server sert aux appareils) ; jamais le carnet d'un collègue
        qui ne le lui a pas partagé, ni le carnet de l'entreprise. Le modèle :
        la recherche de destinataires de la Messagerie (bf_sms_archive
        18.0.5.30.2).

        Le contrat du clavier ne change pas : ``{"id", "name", "number"}``.
        Pour une carte, ``id`` est NÉGATIF et unique dans la réponse : le
        clavier web (``t-key``) et l'appli (clé de la liste) s'en servent comme
        clé, et deux suggestions à 0 les feraient tomber. ``name`` et
        ``number`` sont toujours du texte, jamais ``false``. Le numéro d'une
        carte perd son poste (« poste 22 », « ext. 9 ») ; il lui faut au moins
        7 chiffres. Un même numéro (10 derniers chiffres) n'est proposé qu'une
        fois : la fiche Odoo d'abord, puis ses carnets, puis les carnets
        partagés."""
        rows = super().softphone_search_contacts(term, limit=limit)
        term = (term or "").strip()
        Thread = self.env["sms.archive.thread"]
        if len(term) < 2 or not Thread._dav_books_available():
            return rows
        limit = max(1, min(int(limit or 8), 20))
        out, seen = [], set()
        for row in rows:
            numero = row.get("number") or ""
            cle = Thread._phone_key(Thread._numero_sans_poste(numero) or numero)
            if cle:
                seen.add(cle)
            out.append(dict(row, name=row.get("name") or "", number=numero))
        try:
            with self.env.cr.savepoint():
                cartes = Thread._dav_card_suggestions(term, re.sub(r"\D", "", term), limit)
        except Exception:
            # Un carnet illisible ne prive pas des fiches Odoo. Ni le terme ni
            # un nom au journal : renseignements personnels (Loi 25).
            _logger.warning("bf_softphone_dav : carnets illisibles pour le clavier")
            _logger.debug("détail", exc_info=True)
            cartes = []
        rang = 0
        for nom, brut in cartes:
            numero = Thread._numero_sans_poste(brut)
            cle = Thread._phone_key(numero)
            if not numero or (cle and cle in seen):
                continue
            if cle:
                seen.add(cle)
            rang += 1
            out.append({"id": -rang, "name": nom or "", "number": numero})
        out.sort(key=lambda c: (Thread._cle_de_tri(c["name"]), c["number"]))
        return out[:limit]
