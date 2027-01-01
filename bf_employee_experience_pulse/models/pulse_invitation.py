"""Le registre des invitations : qui doit répondre, et qui a répondu.

🔴 Ce modèle sait QUI, et ne saura jamais QUOI. C'est la moitié nominative du
dispositif, et elle est volontairement pauvre : un jeton, et un drapeau.

`_log_access = False` retire les quatre colonnes automatiques d'Odoo
(`create_uid`, `create_date`, `write_uid`, `write_date`). Sans ça, le drapeau
« a répondu » porterait un horodatage à la microseconde, et la jointure avec
l'autre registre se ferait sur l'heure. Le module ne peut pas promettre
l'anonymat et laisser Odoo dater le geste.
"""

import secrets

from odoo import SUPERUSER_ID, api, fields, models

# La mise en page des courriels de la société, la première présente.
MISES_EN_PAGE = ("bluefox_branding.bf_mail_layout", "mail.mail_notification_light")
# Ce que seul l'ancien corps (avant 18.0.1.3.3) porte : sa propre coquille.
ANCIENNE_COQUILLE = ("marque['sombre']",)


class PulseInvitation(models.Model):
    _name = "bf.ex.pulse.invitation"
    _description = "Pulse invitation"
    _inherit = ["bf.ex.pulse.sans.journal"]
    _log_access = False
    _order = "id"

    campaign_id = fields.Many2one(
        "bf.ex.pulse.campaign", string="Wave", required=True,
        ondelete="cascade", index=True,
    )
    employee_id = fields.Many2one(
        "hr.employee", string="Invited person", required=True,
        ondelete="cascade", index=True,
    )
    # 🔴 Le jeton vaut une procuration : qui le lit répond à la place de la
    # personne. Ni l'agent ni le gestionnaire RH ne le lisent ; le
    # gabarit et le contrôleur l'atteignent sans passer par `read`.
    token = fields.Char(
        string="Token", required=True, index=True, copy=False,
        groups="base.group_system",
    )
    used = fields.Boolean(
        string="Has responded", default=False,
        help="No date. The module knows that you have responded, so it "
             "does not chase you for nothing. It does not know when, and "
             "it will never know what.",
    )
    segment_key = fields.Char(
        string="Segment",
        help="Copied onto the invitation when it is sent, so that a later "
             "change of department does not rewrite the past. A continuous "
             "campaign may list several nested segments, separated by "
             "spaces: the response counts in each of them.",
    )
    # Une vague invite une fois par personne : toutes ses invitations portent
    # « wave ». Une campagne continue invite une fois par ÉVÉNEMENT (une
    # rencontre, par exemple), d'où la clé d'occurrence dans l'unicité.
    occurrence_key = fields.Char(
        string="Occurrence", required=True, default="wave",
        help="What this invitation is about, for a continuous campaign "
             "(\"meeting.record,42\"). Always \"wave\" for a wave.",
    )
    period_start = fields.Date(
        string="Period",
        help="Continuous campaign: first day of the publication period of "
             "the event. A month or a quarter, never the day of the response.",
    )
    invited_on = fields.Date(
        string="Invited on",
        help="The day of the invitation, used to cap how often a person is "
             "asked. Not the day of the response, which nobody records.",
    )
    # 🔴 Le seuil des commentaires compte des PERSONNES. En continu, une
    # personne commente plusieurs rencontres : compter les lignes laisserait
    # une seule plume franchir le seuil. Le drapeau dit qu'elle a commenté,
    # jamais quoi, et se lit au même niveau que le jeton.
    commented = fields.Boolean(
        string="Wrote a comment", default=False,
        groups="base.group_system",
    )

    _sql_constraints = [
        ("token_uniq", "UNIQUE(token)", "This token already exists."),
        ("one_per_occurrence", "UNIQUE(campaign_id, employee_id, occurrence_key)",
         "This person is already invited to this wave or event."),
    ]

    def _segment_keys(self):
        """Les segments où compte cette invitation (un seul pour une vague)."""
        self.ensure_one()
        return (self.segment_key or "").split()

    @staticmethod
    def _new_token():
        """Jeton d'URL, 256 bits, tiré du générateur cryptographique."""
        return secrets.token_urlsafe(32)

    def _bf_pulse_send(self, template, lang):
        """Met le lien personnel à la file, hors de portée de tout autre.

        🔴 Le corps du courriel porte le jeton. Un `mail.message` se lit par
        qui l'a créé (`create_uid`), par son auteur, et par qui lit le
        document. Envoyé tel quel, il se lisait par l'organisatrice qui
        envoyait le compte rendu et par RH, tant qu'il attendait dans la file,
        et pour toujours s'il échouait : l'une ou l'autre pouvait répondre à la
        place de la personne. Ici : créé en
        superutilisateur, signé par la société, rattaché à aucun document.
        Seule la personne invitée le lit ; il s'efface à l'envoi.
        """
        self.ensure_one()
        societe = self.campaign_id.company_id or self.env.company
        # 🔴 `with_company` : la mise en page prend la société du document, et une
        # invitation n'a pas de `company_id` ; sans lui, le bandeau et le pied
        # seraient ceux de la société de la session.
        template.with_user(SUPERUSER_ID).with_company(societe).with_context(lang=lang).send_mail(
            self.id, force_send=False,
            email_values=self._bf_pulse_email_values(template, lang),
            email_layout_xmlid=self._bf_pulse_mise_en_page(template, lang))

    @api.model
    def _bf_pulse_mise_en_page(self, template, lang):
        """La mise en page des courriels de la société, ou rien.

        Le gabarit livré depuis 18.0.1.3.3 n'est plus qu'un corps. Un locataire
        qui a retouché l'ancien (la migration le garde) a encore un corps qui
        dessine sa propre coquille : l'habiller empilerait deux bandeaux.
        """
        source = template.with_context(lang=lang).body_html or ""
        if any(marque in source for marque in ANCIENNE_COQUILLE):
            return False
        for xmlid in MISES_EN_PAGE:
            if self.env.ref(xmlid, raise_if_not_found=False):
                return xmlid
        return False

    def _bf_pulse_email_values(self, template, lang):
        """Les valeurs d'envoi de l'invitation. Point d'accroche des ponts.

        Un pont qui ajoute au courriel (le renvoi au canal de signalement,
        par exemple) rend le corps et le complète ici : le gabarit est
        `noupdate`, on ne réécrit pas son corps. Un pont garde les quatre
        valeurs ci-dessous, qui tiennent le lien personnel hors de portée.
        """
        self.ensure_one()
        return {
            "model": False, "res_id": False,
            "author_id": self.campaign_id.company_id.partner_id.id,
            "auto_delete": True,
        }

