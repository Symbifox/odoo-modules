from odoo import api, fields, models

from .linkify import is_bare_url, linkify_html, linkify_text, place_without_links

# Les modes où une adresse est une salle virtuelle. En présentiel ou au
# téléphone, une adresse seule au lieu est un plan d'accès ou une page de
# réservation : elle reste au lieu.
MODES_VISIO = ('video', 'hybrid')


class BfMeetingLinkMixin(models.AbstractModel):
    """Adresses web d'une rencontre : le lien de visio, et les liens du texte.

    Partagé par ``meeting.agenda`` et ``meeting.record``.

    **Lieu et lien de visio sont deux champs**, comme sur ``calendar.event``
    (``location`` et ``videocall_location``). Avant, l'OdJ et le compte rendu
    n'avaient que le lieu : l'adresse de la visio s'y écrivait à la main,
    parfois mêlée à du texte, et se perdait quand la fiche naissait d'une
    rencontre dont le lien était au champ visio (constaté sur une base
    réelle). Le champ ``videocall_location`` est déclaré par chaque
    modèle ; son calcul et ses règles vivent ici.

    Les règles :

    * le lien de la rencontre liée fait foi : il remplit le champ, et le
      remplace quand il change, parce que c'est lui qui part dans
      l'invitation ; une rencontre qui PERD son lien ne vide pas celui de la
      fiche ;
    * changer de rencontre emporte le lien de l'ancienne : la nouvelle donne
      le sien, ou aucun ; un lien tapé à la main (qui n'était pas celui de
      l'ancienne rencontre) reste ;
    * en visio ou en hybride, une adresse SEULE écrite au lieu, par l'écran, le
      pont, XML-RPC ou la prise de rendez-vous, est un lien de visio et passe à
      son champ ; ailleurs elle reste au lieu. Un lieu qui mêle texte et
      adresse reste tel quel (on ne devine pas lequel des deux morceaux est
      l'endroit).
    """

    _name = 'bf.meeting.link.mixin'
    _description = 'Adresses web de rencontre (socle)'

    # La page du rendez-vous : une page par rencontre, qui réunit le
    # lien de visio, l'OdJ et le compte rendu. Elle vient de bf_meeting_landing,
    # qui surcharge `_bf_meeting_page_url` ; sans lui, le champ reste vide et les
    # courriels gardent le lien de visio. Jamais stockée : elle suit la rencontre
    # liée et l'interrupteur de la page, et une série ne la recopie pas.
    # Qui lit l'OdJ ou le compte rendu est réputé invité : la page s'affiche donc à quiconque lit la fiche.
    meeting_page_url = fields.Char(
        string='Page du rendez-vous',
        compute='_compute_meeting_page_url',
        help="La page de la rencontre : lien de visio, ordre du jour et compte rendu "
             "une fois produit. Les courriels d'ordre du jour et de compte rendu y "
             "renvoient.",
    )

    # ------------------------------------------------------------------ rendu

    def _bf_meeting_page_url(self):
        """L'adresse de la page du rendez-vous, ou False (surchargée par
        bf_meeting_landing)."""
        self.ensure_one()
        return False

    @api.depends('calendar_event_id')
    def _compute_meeting_page_url(self):
        for rec in self:
            rec.meeting_page_url = (rec.id and rec._bf_meeting_page_url()) or False

    def _bf_meeting_place(self):
        """Le lieu des courriels et du PDF, sans la salle ni la page qu'ils montrent
        déjà à côté."""
        self.ensure_one()
        return place_without_links(
            self.location, [self.videocall_location, self._bf_meeting_page_url()])

    @staticmethod
    def _bf_is_bare_url(text):
        """Vrai si le texte n'est qu'une adresse web (gabarits)."""
        return is_bare_url(text)

    def _bf_linkify(self, text):
        """Le texte, échappé, ses adresses web devenues des liens (gabarits)."""
        return linkify_text(text)

    def _bf_linkify_html(self, value):
        """Un HTML assaini, ses adresses écrites en clair devenues des liens."""
        return linkify_html(value)

    # -------------------------------------------------------- lien de visio

    @staticmethod
    def _bf_event_video_link(event, meeting_type='video'):
        """Le lien de visio d'une rencontre du calendrier, ou False.

        Son champ visio d'abord. À défaut, et en visio ou en hybride seulement,
        son lieu s'il n'est qu'une adresse : c'est là que l'agenda Nextcloud et
        les invitations reçues l'écrivent (une bonne part des rencontres liées
        d'une base réelle).

        ⚠️ Lue en sudo : la fiche est liée à CETTE rencontre, et son lien part
        déjà dans l'invitation à ceux qui y sont conviés.
        """
        if not event:
            return False
        event = event.sudo()
        link = (event.videocall_location or '').strip()
        if link:
            return link
        if meeting_type not in MODES_VISIO:
            return False
        lieu = (event.location or '').strip()
        return lieu if is_bare_url(lieu) else False

    @api.depends('calendar_event_id.videocall_location', 'calendar_event_id.location',
                 'meeting_type')
    def _compute_videocall_location(self):
        for rec in self:
            link = rec._bf_event_video_link(rec.calendar_event_id, rec.meeting_type)
            rec.videocall_location = link or rec.videocall_location

    @staticmethod
    def _bf_split_video_vals(vals, current_link=None, meeting_type=None):
        """Les valeurs, une adresse seule passée du lieu au lien de visio.

        ``current_link`` est le lien que la fiche porte déjà (à l'écriture) :
        une adresse différente de lui reste au lieu plutôt que de l'écraser.
        ``meeting_type`` est le mode de la fiche quand ``vals`` ne le dit pas.
        """
        lieu = vals.get('location')
        if not is_bare_url(lieu):
            return vals
        mode = vals.get('meeting_type') or meeting_type or 'video'
        if mode not in MODES_VISIO:
            return vals
        url = lieu.strip()
        explicite = (vals.get('videocall_location') or '').strip() \
            if 'videocall_location' in vals else None
        cible = explicite if explicite is not None else (current_link or '')
        if cible and cible != url:
            return vals
        vals = dict(vals, location=False)
        if not explicite:
            vals['videocall_location'] = url
        return vals

    @api.model_create_multi
    def create(self, vals_list):
        vals_list = [self._bf_split_video_vals(vals) for vals in vals_list]
        return super().create(vals_list)

    def write(self, vals):
        if is_bare_url(vals.get('location')):
            liens = {(rec.videocall_location or '').strip() for rec in self}
            modes = set(self.mapped('meeting_type'))
            # Une seule écriture pour tout le lot : si les fiches ne portent pas
            # le même lien ou le même mode, le lieu reste tel qu'on l'a écrit.
            if len(liens) <= 1 and len(modes) <= 1:
                vals = self._bf_split_video_vals(
                    vals, next(iter(liens), ''), next(iter(modes), None))
        change_rencontre = 'calendar_event_id' in vals and 'videocall_location' not in vals
        if change_rencontre:
            # Le lien que chaque fiche tenait de son ANCIENNE rencontre.
            herites = {
                rec.id: rec.videocall_location
                for rec in self
                if rec.videocall_location and rec.videocall_location == self._bf_event_video_link(
                    rec.calendar_event_id, rec.meeting_type)
            }
        res = super().write(vals)
        if change_rencontre and herites:
            for rec in self.filtered(lambda r: r.id in herites):
                nouveau = rec._bf_event_video_link(rec.calendar_event_id, rec.meeting_type)
                if nouveau != rec.videocall_location:
                    rec.videocall_location = nouveau or False
        return res
