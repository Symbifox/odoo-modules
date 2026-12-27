from odoo import fields, models
from odoo.tools import consteq

# Une version encore en préparation n'est jamais lue par un destinataire.
VERSIONS_EN_PREPARATION = ('draft', 'review', 'approved')


class ProjectDocumentDistribution(models.Model):
    """Distribution exposée au portail via un jeton d'accès.

    On greffe `portal.mixin` sur le modèle existant: il apporte `access_token`,
    `access_url` et `_portal_ensure_token()`, le même socle que les factures et
    devis. Le lien envoyé au destinataire porte le jeton, donc un contact sans
    compte peut ouvrir la page et accuser réception.
    """
    _name = 'project.document.distribution'
    _inherit = ['project.document.distribution', 'portal.mixin']

    def _compute_access_url(self):
        super()._compute_access_url()
        for dist in self:
            dist.access_url = '/my/documents/%s' % dist.id

    def _portal_version_servie(self, corps=False):
        """La version dont le portail sert le texte, ou un recordset vide.

        🔴 La version DISTRIBUÉE, jamais « le document tel qu'il est
        aujourd'hui » : le destinataire accuse réception de ce qu'on lui a
        envoyé. Sans version (le défaut de ``_report_sections()``), une version
        publiée sans instantané figé, avec une version en préparation, faisait
        lire le BROUILLON de travail par le lien du portail.

        Rien du tout pour une distribution rappelée : le document est retiré à
        ce destinataire. ``corps`` : la version sert son corps RÉDIGÉ, figé
        dans son instantané ; jamais le brouillon vivant (version en
        préparation, ou version sans instantané qui n'est plus celle du corps
        vivant). Son fichier joint, figé, se sert toujours.
        """
        self.ensure_one()
        version = self.version_id
        if self.state == 'recalled' or not version:
            return version.browse()
        if corps:
            if version.state in VERSIONS_EN_PREPARATION:
                return version.browse()
            # 🔴 Sans instantané figé, le corps d'une version est le corps
            # VIVANT du document. Il n'est le sien que si elle est la version
            # publiée en vigueur ET qu'aucune autre n'est en préparation (le
            # cas hérité de ``_report_print_context``) ; sinon, c'est le
            # brouillon d'une autre version qui s'imprimerait sous son numéro.
            if not version.section_ids:
                document = version.document_id
                if version != document.latest_version_id \
                        or document._pkm_pending_version():
                    return version.browse()
        return version

    def _portal_destinataire(self, user):
        """Vrai quand ``user`` est le destinataire de la distribution.

        Même règle que la liste du portail : l'usager lui-même, ou son contact
        et la société de son contact.
        """
        self.ensure_one()
        if not user or user._is_public():
            return False
        if self.user_id and self.user_id == user:
            return True
        partenaires = user.partner_id | user.partner_id.commercial_partner_id
        return bool(self.partner_id) and self.partner_id in partenaires

    def _portal_peut_accuser(self, user, access_token=None):
        """Qui peut accuser réception par le portail.

        🔴 Le porteur du lien (jeton), ou le destinataire lui-même. PAS un
        employé qui a seulement le droit de LIRE la distribution : la règle
        d'accès des distributions ouvre à tout le groupe documentaire celles
        des documents sans projet, et la route accusait alors au nom du
        destinataire (``acknowledged_by_user_id`` = le collègue) sur le clic de
        quelqu'un d'autre. Un accusé pour autrui se fait au back-office, où il
        se voit.
        """
        self.ensure_one()
        if access_token and self.access_token \
                and consteq(str(access_token), self.access_token):
            return True
        return self._portal_destinataire(user)

    def _portal_acknowledge(self, partner=None):
        """Passe la distribution à « accusé reçu » depuis le portail.

        Idempotent: seul l'état `pending` bascule, pour qu'un rafraîchissement
        de page ou un double clic ne réécrive pas la date ni ne renvoie de
        notification. Rend True si l'accusé vient d'être posé, False sinon.
        """
        self.ensure_one()
        if self.state != 'pending':
            return False
        vals = {
            'state': 'acknowledged',
            'acknowledged_date': fields.Datetime.now(),
        }
        if self.recipient_type == 'employee' and self.user_id:
            vals['acknowledged_by_user_id'] = self.user_id.id
        elif partner:
            vals['acknowledged_by_partner_id'] = partner.id
        elif self.partner_id:
            vals['acknowledged_by_partner_id'] = self.partner_id.id
        self.write(vals)
        who = (partner and partner.name) or self.recipient_name or 'le destinataire'
        self.message_post(
            body="Accusé de réception enregistré via le portail par %s." % who
        )
        return True
