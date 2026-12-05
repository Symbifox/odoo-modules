# -*- coding: utf-8 -*-
"""La fiche du contact choisi pour recevoir le code d'accès.

Le destinataire du code se choisit sur le mandat, et changer ce choix oublie les
appareils reconnus et les codes en vol (`project.project.write`). Mais ce qui
fait qu'un choix ne vaut plus se passe ICI, sur la fiche du contact, sans
passer par le mandat : on l'archive, on la supprime, on change son adresse, on
la rattache à une autre société, on la bascule en « Société ». Le code part
alors ailleurs (le choix est revérifié à chaque envoi), mais l'appareil de la
personne qui vient de quitter le client ouvrait encore la page pendant 90 jours.

La règle est celle du mandat : quand l'adresse où part le code change, les
appareils et les codes sont oubliés. Le champ du projet n'est PAS vidé : la
fiche du mandat continue de montrer qui avait été choisi, et un contact
désarchivé reprend sa place (en oubliant de nouveau).

⚠️ Ce qui n'est pas suivi : ce qui change sur une AUTRE fiche que celle du
contact choisi (sa société mère rattachée ailleurs ou supprimée ; le client du
projet, ou le bénéficiaire, lui-même un contact, rattaché ailleurs ou
supprimé), ni la fusion de deux contacts. Le bouton « Oublier les appareils et
les codes » du mandat s'en charge.
"""
from odoo import models

# Les seuls champs d'une fiche qui décident si le choix vaut, et de l'adresse.
# ⚠️ `is_company` en est : basculée en « Société », la fiche devient son propre
# partenaire commercial sans que `parent_id` bouge, et le contact n'est plus de
# la partie que la page nomme. Le bouton radio de la fiche (`company_type`)
# l'écrit par son inverse, qui repasse par `write`.
CHAMPS_DU_DESTINATAIRE = {"active", "email", "is_company", "parent_id"}


class ResPartner(models.Model):
    _inherit = "res.partner"

    def _progression_otp_releve(self):
        """Les mandats dont une de ces fiches est le destinataire choisi, et
        l'adresse où part leur code MAINTENANT : `(mandats, {id: adresse})`.

        🔴 En sudo et sans filtre d'archivage. Qui modifie une fiche de contact
        n'a pas forcément le droit de lire les projets, et le champ porte un
        `groups` ; un mandat archivé garde ses appareils reconnus, et on le
        désarchive.

        """
        Projet = self.env["project.project"].sudo().with_context(active_test=False)
        mandats = Projet.search(
            [("progression_otp_recipient_id", "in", self.ids)], order="id")
        return mandats, {m.id: m._progression_otp_adresse_choisie() for m in mandats}

    def _progression_otp_oublier_si_l_adresse_a_change(self, mandats, avant):
        """Oublie les appareils et les codes des mandats dont l'adresse du
        destinataire choisi n'est plus celle du relevé `avant`.

        🔴 SANS filet : la purge fait partie de l'écriture de la fiche, dans la
        même transaction. Si elle échoue, l'écriture échoue avec elle, et on le
        voit. Un filet qui avalerait l'échec laisserait l'appareil reconnu
        pendant 90 jours sans que personne le sache, alors que la fiche se
        montrerait archivée. Ce chemin ne se prend que pour les fiches qui SONT
        le destinataire choisi d'un mandat : les autres sont sorties plus haut.
        """
        changes = mandats.exists().filtered(
            lambda m: m._progression_otp_adresse_choisie() != avant[m.id])
        changes._progression_otp_oublier()

    def write(self, vals):
        # 🔴 Chemin chaud de tout le système : on sort tout de suite quand
        # aucun des champs suivis n'est écrit, puis quand aucun mandat ne pointe
        # vers ces fiches (une requête, sur un index partiel).
        if not self or not CHAMPS_DU_DESTINATAIRE & vals.keys():
            return super().write(vals)
        mandats, avant = self._progression_otp_releve()
        if not mandats:
            return super().write(vals)
        resultat = super().write(vals)
        self._progression_otp_oublier_si_l_adresse_a_change(mandats, avant)
        return resultat

    def unlink(self):
        # 🔴 Le champ du mandat est en `ondelete="set null"` : la base le vide
        # sans passer par `project.project.write`, donc sans la purge qui s'y
        # trouve. Les mandats se relèvent AVANT la suppression ; après, plus
        # rien ne dit lesquels pointaient vers la fiche.
        if not self:
            return super().unlink()
        mandats, avant = self._progression_otp_releve()
        resultat = super().unlink()
        if mandats:
            self._progression_otp_oublier_si_l_adresse_a_change(mandats, avant)
        return resultat
