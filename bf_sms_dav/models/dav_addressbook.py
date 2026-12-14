"""Écouter les carnets de ``bf_dav_server`` pour les noms des fils SMS.

Contrat de ``bf_dav_server`` 18.0.1.7.0 : ``bf.dav.card._bf_dav_cards_changed``
est appelé après chaque changement de cartes personnelles (création, réécriture
de ``vcard``/``name``/``book_id``, retrait) et de carnet (archivé, restauré,
cédé, supprimé), sous point de sauvegarde : ce qui lève ici annule le travail de
l'écouteur seulement, la carte tient. Il reçoit l'env de l'appelant (sudo côté
appareil, l'usager côté écran) : tout se lit et s'écrit ici en sudo, borné aux
fils des usagers que le changement concerne.

Ce que le contrat ne couvre pas, et que le pont ajoute de son côté :
* un partage créé, activé, coupé, changé de bénéficiaire ou retiré : les
  cartes n'ont pas bougé, mais ce que lit le bénéficiaire, oui ;
* un carnet supprimé : ses partages partent avec lui dans la cascade SQL, ses
  bénéficiaires sont donc relevés AVANT, et passés à l'écouteur dans un objet
  ``Beneficiaires`` (jamais une liste qu'un client RPC pourrait poser au
  contexte).
"""

import logging

from odoo import api, models
from odoo.service.model import PG_CONCURRENCY_EXCEPTIONS_TO_RETRY

from .sms_thread import CLE_ADOPTION, CLE_BENEFICIAIRES, Adoption, Beneficiaires

_logger = logging.getLogger(__name__)


class BfDavCard(models.Model):
    _inherit = "bf.dav.card"

    @api.model
    def _bf_dav_cards_changed(self, book_ids, owner_ids, phone_keys):
        super()._bf_dav_cards_changed(book_ids, owner_ids, phone_keys)
        usagers = set(owner_ids or ())
        usagers |= self._bf_sms_dav_grantees(book_ids)
        # Seuls des OBJETS du pont comptent : une liste ou un nombre posés au
        # contexte par un client RPC ne sont ni des bénéficiaires ni une adoption.
        beneficiaires = self.env.context.get(CLE_BENEFICIAIRES)
        if isinstance(beneficiaires, Beneficiaires):
            usagers |= beneficiaires
        adoption = self.env.context.get(CLE_ADOPTION)
        if not isinstance(adoption, Adoption) or adoption.uid != self.env.uid:
            adoption = None
        Thread = self.env["sms.archive.thread"]
        Thread._bf_sms_dav_threads_for(usagers, phone_keys)._bf_sms_dav_follow(adoption=adoption)

    @api.model
    def _bf_sms_dav_grantees(self, book_ids):
        """Les usagers à qui ces carnets sont partagés, partage actif ou non :
        relire un fil de trop ne change rien, en oublier un laisse un nom faux."""
        if not book_ids:
            return set()
        partages = self.env["bf.dav.addressbook.share"].with_env(
            self.env(context={"active_test": False}, su=True)).search([("book_id", "in", list(book_ids))])
        return set(partages.grantee_id.ids)

    @api.model
    def _bf_sms_dav_read_by_changed(self, books, user_ids):
        """Ce que ``user_ids`` lisent de ``books`` a changé (partage) : leurs
        fils aux numéros de ces carnets suivent. Jamais d'échec pour
        l'appelant, comme l'écouteur de ``bf_dav_server`` : un partage se pose
        même si la Messagerie ne sait pas suivre."""
        livres = books.sudo().exists().filtered(lambda b: b.kind == "personal")
        if not (livres and user_ids):
            return
        self.env.flush_all()
        try:
            with self.env.cr.savepoint():
                cles = livres._bf_dav_cards_scope()[2]
                Thread = self.env["sms.archive.thread"]
                Thread._bf_sms_dav_threads_for(user_ids, cles)._bf_sms_dav_follow()
        except PG_CONCURRENCY_EXCEPTIONS_TO_RETRY:
            raise
        except Exception as err:  # noqa: BLE001 - le type seul : l'erreur peut citer une carte
            _logger.warning("bf_sms_dav: following a share change failed (%s)", type(err).__name__)


class BfDavAddressbook(models.Model):
    _inherit = "bf.dav.addressbook"

    def unlink(self):
        # La cascade SQL emporte les partages avant que l'écouteur ne soit
        # appelé : leurs bénéficiaires lui sont passés dans un objet du pont.
        beneficiaires = self.env["bf.dav.card"]._bf_sms_dav_grantees(self.ids)
        if not beneficiaires:
            return super().unlink()
        return super(BfDavAddressbook, self.with_context(
            **{CLE_BENEFICIAIRES: Beneficiaires(beneficiaires)})).unlink()


class BfDavAddressbookShare(models.Model):
    _inherit = "bf.dav.addressbook.share"

    @api.model_create_multi
    def create(self, vals_list):
        partages = super().create(vals_list)
        for partage in partages.sudo():
            self.env["bf.dav.card"]._bf_sms_dav_read_by_changed(
                partage.book_id, partage.grantee_id.ids)
        return partages

    def write(self, vals):
        if not {"active", "grantee_id"} & set(vals):
            return super().write(vals)
        avant = [(p.book_id, p.grantee_id.id) for p in self.sudo()]
        res = super().write(vals)
        for (livre, ancien), partage in zip(avant, self.sudo(), strict=True):
            self.env["bf.dav.card"]._bf_sms_dav_read_by_changed(
                livre, {ancien, partage.grantee_id.id})
        return res

    def unlink(self):
        avant = [(p.book_id, p.grantee_id.id) for p in self.sudo()]
        res = super().unlink()
        for livre, beneficiaire in avant:
            self.env["bf.dav.card"]._bf_sms_dav_read_by_changed(livre, {beneficiaire})
        return res
