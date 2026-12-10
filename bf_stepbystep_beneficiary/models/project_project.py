from odoo import api, models
from odoo.osv import expression

# Les deux champs qui décident de qui la page nomme et de l'adresse où part le code.
CHAMPS_DU_LECTEUR = {"bf_beneficiary_id", "partner_id"}


class ProjectProject(models.Model):
    _inherit = "project.project"

    def _bf_lecteur_du_code(self):
        """Qui lit la page et reçoit le code : (partie nommée, contact qui reçoit).

        La partie nommée est le partenaire commercial. Le contact ne compte que
        si cette société n'a pas d'adresse : c'est alors lui qui reçoit le code
        (le contact bénéficiaire par le pont, le contact donneur d'ordre par le
        module porteur), et changer de contact change de lecteur.
        """
        self.ensure_one()
        nommee = self.bf_beneficiary_effective_id
        # 18.0.1.1.0 : un destinataire CHOISI sur le mandat est le
        # lecteur, tant qu'il vaut encore. Changer le contact bénéficiaire sous
        # lui ne déconnecte donc personne ; changer le choix lui-même, c'est le
        # module porteur qui purge.
        choisi = self._progression_otp_destinataire_choisi(nommee)
        if choisi:
            return nommee, choisi
        if nommee.email:
            return nommee, False
        beneficiaire = self.bf_beneficiary_id
        if beneficiaire.active and beneficiaire.email:
            return nommee, beneficiaire
        return nommee, self.partner_id

    # ------------------------------------------------------------------
    # Le destinataire choisi du code : la partie nommée est ICI le
    # bénéficiaire. Le module porteur borne le choix à ses contacts, le
    # revérifie à chaque envoi et purge quand il change ; le pont lui dit
    # seulement QUI la page nomme, et quand le recontrôler.
    # ------------------------------------------------------------------

    def _progression_partie_nommee(self):
        """Le bénéficiaire quand il est nommé, comme le contrôleur du pont le
        pose dans `portal_client` ; sinon, la réponse du module porteur."""
        self.ensure_one()
        projet = self.sudo()
        if projet.bf_beneficiary_id:
            return projet.bf_beneficiary_effective_id
        return super()._progression_partie_nommee()

    @api.depends("bf_beneficiary_id", "bf_beneficiary_effective_id")
    def _compute_progression_named_party_id(self):
        return super()._compute_progression_named_party_id()

    @api.constrains("bf_beneficiary_id")
    def _bf_controler_le_destinataire_du_code(self):
        """Nommer, changer ou retirer le bénéficiaire change la partie nommée :
        un destinataire choisi qui n'en est plus est refusé, jamais gardé.

        Le contrôle de la PARTIE du module porteur, pas celui du destinataire
        écrit : un choix périmé (contact archivé, sans adresse) resté chez le
        bénéficiaire ne bloque pas le passage à un autre de ses contacts."""
        self._progression_controler_la_partie_du_destinataire()

    @api.onchange("bf_beneficiary_id")
    def _onchange_bf_beneficiaire_et_destinataire(self):
        # Rend l'avertissement du module porteur : l'adresse de la page sera
        # remplacée si la partie nommée change.
        return self._onchange_progression_partie_nommee()

    # ------------------------------------------------------------------
    # L'adresse de la page appartient à la partie nommée : nommer,
    # changer ou retirer le bénéficiaire la remplace. Le module porteur
    # compare la partie avant et après ; le pont lui dit de quels champs et de
    # quelles fiches elle dépend ICI.
    # ------------------------------------------------------------------

    def _progression_champs_de_la_partie(self):
        return super()._progression_champs_de_la_partie() | {"bf_beneficiary_id"}

    @api.model
    def _progression_domaine_des_mandats_de(self, partenaires):
        return expression.OR([
            [("bf_beneficiary_id", "child_of", partenaires.ids)],
            super()._progression_domaine_des_mandats_de(partenaires)])

    def _progression_auteur_des_notes(self):
        """Quand un bénéficiaire est nommé, c'est lui qui lit la page et qui y
        agit : ses dépôts et ses « rien à fournir » sont consignés à SON nom.
        Sous celui du donneur d'ordre, le fil disait d'un organisme qui n'a rien
        cliqué qu'il n'avait rien à fournir. Le bénéficiaire TEL QUE SAISI (un
        contact signe lui-même), comme le client du projet au module porteur."""
        self.ensure_one()
        return self.sudo().bf_beneficiary_id or super()._progression_auteur_des_notes()

    def write(self, vals):
        """Changer de lecteur oublie les codes et les appareils du mandat.

        Un code en vol et un appareil reconnu (90 jours) sont liés au MANDAT, pas
        à la personne qui lit. Sans cette purge, le payeur — ou le détonateur de
        liens d'un antivirus de courriel — qui avait ouvert la page avant qu'on
        nomme le bénéficiaire restait reconnu sur une page qui en nomme un autre,
        et le vrai lecteur lisait « code envoyé à p***@ » jusqu'à l'expiration.

        Le déclencheur porte sur le bénéficiaire ET le donneur d'ordre : sans
        bénéficiaire, c'est le donneur d'ordre que la page nomme. On compare le
        lecteur (`_bf_lecteur_du_code`) avant et après : passer d'un contact à un
        autre d'une société qui a son adresse ne déconnecte personne ; sous une
        société sans adresse, c'est le contact qui reçoit, et le changer purge.

        Rattacher un contact à une autre société (`parent_id` sur la fiche du
        partenaire) change aussi la partie nommée, sans passer par ici : le
        module porteur le suit depuis la fiche (18.0.2.13.0), remplace
        l'adresse de la page et oublie les appareils et les codes.

        La purge est celle de ce bouton, sans son contrôle de droit : seul un
        administrateur de projets écrit `project.project` en Odoo 18, le même
        groupe que le bouton. Elle exige un nouveau code ; elle remet aussi à
        zéro les plafonds d'envoi du mandat, comme le bouton.
        """
        if not CHAMPS_DU_LECTEUR & vals.keys():
            return super().write(vals)
        avant = {p.id: p._bf_lecteur_du_code() for p in self.sudo()}
        resultat = super().write(vals)
        changes = self.sudo().filtered(lambda p: p._bf_lecteur_du_code() != avant[p.id])
        # La purge du module porteur (18.0.2.12.0), la même que celle du bouton.
        changes._progression_otp_oublier()
        return resultat
