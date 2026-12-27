from odoo import http
from odoo.exceptions import AccessError, MissingError
from odoo.http import request, content_disposition
from odoo.tools import format_datetime

from odoo.addons.portal.controllers.portal import CustomerPortal

STATE_LABELS = {
    'pending': 'En attente de votre accusé',
    'acknowledged': 'Accusé reçu',
    'superseded': 'Remplacé par une version plus récente',
    'recalled': 'Rappelé',
}


def _fmt(value):
    if not value:
        return ''
    return format_datetime(request.env, value, dt_format='d MMMM y')


def _brand():
    """Palette de marque, comme les rapports: rien codé en dur."""
    company = request.env.company
    if hasattr(company, '_pkm_brand'):
        b = company._pkm_brand()
        return {'primary': b['primary'], 'dark': b['dark'], 'name': b['company_name']}
    return {'primary': '#714B67', 'dark': '#212529', 'name': company.name}


class DocumentPortal(CustomerPortal):

    # ------------------------------------------------------------------
    # Décompte sur l'accueil du portail (utilisateurs portail seulement)
    # ------------------------------------------------------------------

    def _document_dist_domain(self):
        """Distributions adressées à l'utilisateur portail courant.

        Lui-même ou sa société: une politique adressée à « Client inc. » reste
        visible de ses contacts. Les distributions « employé » ne passent que si
        l'utilisateur EST cet employé.
        """
        partner = request.env.user.partner_id
        pids = list({partner.id, partner.commercial_partner_id.id})
        return [
            '|',
            ('partner_id', 'in', pids),
            ('user_id', '=', request.env.user.id),
        ]

    def _prepare_home_portal_values(self, counters):
        values = super()._prepare_home_portal_values(counters)
        if 'document_ack_count' in counters:
            values['document_ack_count'] = request.env[
                'project.document.distribution'].sudo().search_count(
                self._document_dist_domain() + [('state', '=', 'pending')]
            ) if not request.env.user._is_public() else 0
        return values

    # ------------------------------------------------------------------
    # Rendu en liste blanche
    # ------------------------------------------------------------------

    def _dist_ctx(self, dist, avec_jeton=False):
        """Dictionnaire remis au gabarit. Jamais l'enregistrement lui-même.

        ``avec_jeton`` : la liste de « Mes documents » ne montre que les
        distributions du destinataire ; leur lien porte donc le jeton, sans
        quoi un usager portail (qui n'a aucun droit ORM) était renvoyé à /my.
        """
        doc = dist.document_id
        version = dist.version_id
        servie = dist._portal_version_servie()
        return {
            'id': dist.id,
            'doc_name': doc.name or '',
            'doc_code': doc.code or '',
            'doc_type': doc.type_id.name or 'Document',
            'version': version.version_number or '',
            'state': dist.state,
            'state_label': STATE_LABELS.get(dist.state, dist.state),
            'is_pending': dist.state == 'pending',
            'is_outdated': dist.is_outdated,
            'distributed_on': _fmt(dist.distribution_date),
            'distributed_by': dist.distributed_by_id.name or '',
            'acknowledged_on': _fmt(dist.acknowledged_date),
            'recipient': dist.recipient_name or '',
            'url': dist.get_portal_url() if avec_jeton else dist.access_url,
            'has_body': bool(self._corps_servi(dist)),
            'has_file': bool(servie.attachment_id),
            'is_recalled': dist.state == 'recalled',
        }

    def _corps_servi(self, dist):
        """Les sections du corps de la version servie, SANS les crochets
        d'affichage. La route du document décide par elle s'il faut rendre le
        PDF du corps : un module qui masque le corps sur la PAGE (mandat
        protégé) ne doit pas faire servir le fichier joint à sa place."""
        doc = dist.document_id
        version = dist._portal_version_servie(corps=True)
        if doc.body_source != 'internal' or not version:
            return []
        return doc._report_sections(version=version)

    def _body_sections(self, dist):
        """Corps rédigé, rendu, pour lecture inline. Liste blanche stricte.

        On ne rend le corps interne que lorsqu'il existe. Les documents à
        fichier externe sont proposés en téléchargement, pas inline.
        """
        return [
            {'title': s['title'], 'html': s['html']}
            for s in self._corps_servi(dist)
        ]

    # ------------------------------------------------------------------
    # Accès: login OU jeton, puis sudo
    # ------------------------------------------------------------------

    def _dist_access(self, dist_id, access_token):
        return self._document_check_access(
            'project.document.distribution', dist_id, access_token,
        )

    # ------------------------------------------------------------------
    # Liste (utilisateurs portail)
    # ------------------------------------------------------------------

    @http.route(['/my/documents'], type='http', auth='user', website=True)
    def portal_my_documents(self, **kw):
        dists = request.env['project.document.distribution'].sudo().search(
            self._document_dist_domain(), order='distribution_date desc',
        )
        values = self._prepare_portal_layout_values()
        values.update({
            'distributions': [self._dist_ctx(d, avec_jeton=True) for d in dists],
            'page_name': 'documents',
            'default_url': '/my/documents',
        })
        return request.render('bf_document_portal.portal_my_documents', values)

    # ------------------------------------------------------------------
    # Détail + accusé (login ou jeton)
    # ------------------------------------------------------------------

    @http.route(['/my/documents/<int:dist_id>'], type='http',
                auth='public', website=True)
    def portal_document_detail(self, dist_id, access_token=None, **kw):
        try:
            dist = self._dist_access(dist_id, access_token)
        except (AccessError, MissingError):
            return request.redirect('/my')
        values = {
            'dist': self._dist_ctx(dist),
            'sections': self._body_sections(dist),
            'brand': _brand(),
            'page_name': 'document',
            'token_q': ('?access_token=%s' % access_token) if access_token else '',
            # 🔴 Le jeton REÇU, jamais celui de l'enregistrement : un collègue
            # qui ouvre la page par son droit de lecture recevait sinon le
            # jeton du destinataire dans le formulaire, et son clic devenait
            # l'accusé de l'autre.
            'access_token': access_token or '',
        }
        return request.render('bf_document_portal.portal_document_detail', values)

    @http.route(['/my/documents/<int:dist_id>/acknowledge'], type='http',
                auth='public', methods=['POST'], website=True)
    def portal_document_acknowledge(self, dist_id, access_token=None, **kw):
        try:
            dist = self._dist_access(dist_id, access_token)
        except (AccessError, MissingError):
            return request.redirect('/my')
        if not dist._portal_peut_accuser(request.env.user, access_token):
            return request.redirect('/my')
        partner = None
        if not request.env.user._is_public():
            partner = request.env.user.partner_id
        dist._portal_acknowledge(partner=partner)
        suffix = ('?access_token=%s' % access_token) if access_token else ''
        return request.redirect('/my/documents/%s%s' % (dist_id, suffix))

    # ------------------------------------------------------------------
    # Document lui-même: PDF brandé (corps interne) ou fichier joint
    # ------------------------------------------------------------------

    @http.route(['/my/documents/<int:dist_id>/document'], type='http',
                auth='public', website=True)
    def portal_document_file(self, dist_id, access_token=None, **kw):
        try:
            dist = self._dist_access(dist_id, access_token)
        except (AccessError, MissingError):
            return request.redirect('/my')
        doc = dist.document_id
        version = dist._portal_version_servie()
        if self._corps_servi(dist):
            # La version distribuée, sous son numéro : jamais le document
            # « en vigueur » (voir ``_portal_version_servie``).
            pdf, _dummy = request.env['ir.actions.report'].sudo()._render_qweb_pdf(
                'project_knowledge_matrix.report_document_version_body', [version.id],
            )
            filename = '%s.pdf' % (doc.code or doc.name or 'document').replace(' ', '_')
            return request.make_response(pdf, headers=[
                ('Content-Type', 'application/pdf'),
                ('Content-Length', len(pdf)),
                ('Content-Disposition', content_disposition(filename)),
            ])
        attachment = version.attachment_id
        if attachment:
            data = attachment.raw
            return request.make_response(data, headers=[
                ('Content-Type', attachment.mimetype or 'application/octet-stream'),
                ('Content-Length', len(data)),
                ('Content-Disposition', content_disposition(attachment.name)),
            ])
        return request.redirect('/my/documents/%s%s' % (
            dist_id, ('?access_token=%s' % access_token) if access_token else ''))
