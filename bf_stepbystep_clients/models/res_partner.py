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

18.0.2.13.0 : la fiche du CLIENT du mandat (ou du bénéficiaire, par
le pont) est suivie aussi. La rattacher à une autre société, la basculer en
société, la supprimer ou la fusionner dans une autre change la partie que la
page nomme : l'adresse de la page est alors remplacée, et les appareils et les
codes oubliés (`project.project._progression_renouveler_si_la_partie_a_change`).

⚠️ Ce qui n'est pas suivi : une fiche INTERMÉDIAIRE entre le contact choisi et
la partie nommée (un contact parent du contact choisi) rattachée ailleurs,
quand la partie nommée, elle, ne change pas. Le code ne part plus chez lui (le
choix est revérifié à chaque envoi), mais ses appareils restent reconnus. Le
bouton « Oublier les appareils et les codes » du mandat s'en charge.
"""
from odoo import models

# Les seuls champs d'une fiche qui décident si le choix vaut, et de l'adresse.
# ⚠️ `is_company` en est : basculée en « Société », la fiche devient son propre
# partenaire commercial sans que `parent_id` bouge, et le contact n'est plus de
# la partie que la page nomme. Le bouton radio de la fiche (`company_type`)
# l'écrit par son inverse, qui repasse par `write`.
CHAMPS_DU_DESTINATAIRE = {"active", "email", "is_company", "parent_id"}

# Les champs d'une fiche qui changent son partenaire commercial, donc la partie
# que nomme la page d'un mandat dont elle est le client. Ceux d'une
# fiche PARENTE comptent aussi : ses contacts changent de partenaire commercial
# avec elle, d'où `child_of` dans la recherche des mandats.
CHAMPS_DE_LA_PARTIE = {"is_company", "parent_id"}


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

    def _progression_mandats_touches(self):
        """Les mandats à adresse dont la partie nommée peut descendre de ces
        fiches, relevés AVANT le geste."""
        return self.env["project.project"]._progression_mandats_de(self)

    def write(self, vals):
        # 🔴 Chemin chaud de tout le système : on sort tout de suite quand
        # aucun des champs suivis n'est écrit, puis quand aucun mandat ne pointe
        # vers ces fiches (une recherche par famille de champs).
        if not self:
            return super().write(vals)
        du_destinataire = CHAMPS_DU_DESTINATAIRE & vals.keys()
        de_la_partie = CHAMPS_DE_LA_PARTIE & vals.keys()
        if not du_destinataire and not de_la_partie:
            return super().write(vals)
        mandats, avant = (self._progression_otp_releve() if du_destinataire
                          else (self.env["project.project"], {}))
        touches = (self._progression_mandats_touches() if de_la_partie
                   else self.env["project.project"])
        if not mandats and not touches:
            return super().write(vals)
        resultat = super().write(vals)
        if mandats:
            self._progression_otp_oublier_si_l_adresse_a_change(mandats, avant)
        if touches:
            touches._progression_renouveler_si_la_partie_a_change(activite=True)
        return resultat

    def unlink(self):
        # 🔴 Le champ du mandat est en `ondelete="set null"` : la base le vide
        # sans passer par `project.project.write`, donc sans la purge qui s'y
        # trouve. Les mandats se relèvent AVANT la suppression ; après, plus
        # rien ne dit lesquels pointaient vers la fiche. Même chose pour le
        # client du projet : la base le vide, la partie nommée change.
        if not self:
            return super().unlink()
        mandats, avant = self._progression_otp_releve()
        touches = self._progression_mandats_touches()
        resultat = super().unlink()
        if mandats:
            self._progression_otp_oublier_si_l_adresse_a_change(mandats, avant)
        if touches:
            # L'ORM invalide son cache après la suppression (les colonnes que
            # la base a vidées comprises) : la comparaison relit l'état réel.
            touches._progression_renouveler_si_la_partie_a_change(activite=True)
        return resultat


class MergePartnerAutomatic(models.TransientModel):
    """La fusion de contacts déplace les clients des mandats EN SQL.

    `_update_foreign_keys` réécrit chaque colonne qui pointe vers une fiche
    absorbée, `partner_id` des projets compris, sans passer par aucun `write`.
    Le client d'un mandat change donc sans que son adresse change. On relève
    les mandats touchés avant la fusion, et on compare après : la partie pour
    qui l'adresse a été émise est un entier, que la fusion ne réécrit pas.

    Souvent, la recopie des valeurs (`_update_values`) écrit déjà `parent_id`
    ou `is_company` sur la fiche gardée, et le crochet de `write` renouvelle en
    route ; la comparaison finale ne fait alors rien. Elle sert quand la
    recopie ne touche aucun de ces champs. Renouveler deux fois ne double rien :
    une adresse émise pour la partie nommée est valide, la seconde comparaison
    la laisse.
    """

    _inherit = "base.partner.merge.automatic.wizard"

    def _merge(self, partner_ids, dst_partner=None, extra_checks=True):
        fiches = self.env["res.partner"].browse(partner_ids).exists()
        touches = fiches._progression_mandats_touches()
        resultat = super()._merge(partner_ids, dst_partner=dst_partner,
                                  extra_checks=extra_checks)
        if touches:
            self.env.invalidate_all()
            touches._progression_renouveler_si_la_partie_a_change(activite=True)
        return resultat
