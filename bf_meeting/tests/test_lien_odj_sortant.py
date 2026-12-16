"""Le lien vers l'ordre du jour dans ce qui SORT d'Odoo.

Constaté sur le code : aucun gabarit d'invitation,
d'avis de changement ou de rappel ne nommait l'ordre du jour, et aucun `.ics`
sortant ne portait de propriété `URL`. Un collègue dont l'agenda est Nextcloud,
Thunderbird ou son téléphone n'avait aucun chemin vers l'OdJ de sa rencontre.

Deux portes, deux essais chacune :

- `partner` donné, le chemin de l'invitation du cœur, qui rédige un message par
  invité : la ligne ne part qu'aux collègues;
- `partner` absent, le chemin d'un message unique pour toute la liste et celui
  du `.ics`, qui est un seul fichier : il faut que TOUTE la rencontre soit
  interne.
"""

from datetime import timedelta
from unittest import SkipTest

from markupsafe import escape

from odoo import fields
from odoo.tests import TransactionCase, tagged


@tagged('post_install', '-at_install')
class TestLienOdjSortant(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Users = cls.env['res.users'].with_context(no_reset_password=True)
        cls.collegue = Users.create({
            'name': 'Collègue sortant essai',
            'login': 'essai_sortant_collegue',
            'email': 'essai_sortant_collegue@example.org',
            'groups_id': [(6, 0, (cls.env.ref('base.group_user')
                                  + cls.env.ref('bf_meeting.group_meeting_manager')).ids)],
        })
        cls.externe = cls.env['res.partner'].create({
            'name': 'Cliente du dehors essai',
            'email': 'cliente.essai@example.org',
        })
        cls.projet = cls.env['project.project'].create({'name': 'Projet lien OdJ essai'})
        cls.base = cls.env['ir.config_parameter'].sudo().get_param('web.base.url', '')

        debut = fields.Datetime.now() + timedelta(days=2)
        Event = cls.env['calendar.event'].with_context(
            no_mail_to_attendees=True, mail_create_nolog=True)
        cls.interne = Event.create({
            'name': "Rencontre d'équipe essai",
            'start': debut,
            'stop': debut + timedelta(hours=1),
            'user_id': cls.env.user.id,
            'partner_ids': [(6, 0, (cls.env.user.partner_id + cls.collegue.partner_id).ids)],
        })
        cls.mixte = Event.create({
            'name': "Rencontre avec une cliente essai",
            'start': debut,
            'stop': debut + timedelta(hours=1),
            'user_id': cls.env.user.id,
            'partner_ids': [(6, 0, (cls.env.user.partner_id + cls.externe).ids)],
        })
        Agenda = cls.env['meeting.agenda'].with_context(
            skip_auto_refine=True, mail_create_nolog=True, tracking_disable=True)
        cls.odj_interne = Agenda.create({
            'name': "OdJ d'équipe essai",
            'project_id': cls.projet.id,
            'date': debut,
            'calendar_event_id': cls.interne.id,
        })
        cls.odj_mixte = Agenda.create({
            'name': "OdJ de la rencontre cliente essai",
            'project_id': cls.projet.id,
            'date': debut,
            'calendar_event_id': cls.mixte.id,
        })

    def _attendu(self, agenda):
        return '%s/odoo/meeting.agenda/%s' % (self.base.rstrip('/'), agenda.id)

    # ------------------------------------------------------------------
    # Le lien lui-même
    # ------------------------------------------------------------------
    def test_rencontre_entierement_interne(self):
        self.assertEqual(self.interne._bf_agenda_link(),
                         self._attendu(self.odj_interne))

    def test_un_seul_invite_du_dehors_ferme_la_porte(self):
        self.assertFalse(
            self.mixte._bf_agenda_link(),
            "le .ics est un seul fichier : une cliente dans la liste et le "
            "lien interne partait chez elle")

    def test_par_destinataire_le_collegue_a_le_lien(self):
        self.assertEqual(self.mixte._bf_agenda_link(self.env.user.partner_id),
                         self._attendu(self.odj_mixte))

    def test_par_destinataire_la_cliente_ne_l_a_pas(self):
        self.assertFalse(self.mixte._bf_agenda_link(self.externe))

    def test_sans_odj_pas_de_ligne(self):
        nue = self.env['calendar.event'].with_context(no_mail_to_attendees=True).create({
            'name': 'Rencontre sans OdJ essai',
            'start': fields.Datetime.now() + timedelta(days=2),
            'stop': fields.Datetime.now() + timedelta(days=2, hours=1),
            'partner_ids': [(6, 0, self.collegue.partner_id.ids)],
        })
        self.assertFalse(nue._bf_agenda_link())

    def test_odj_annule_ne_compte_pas(self):
        self.odj_interne.with_context(skip_auto_refine=True).write({'state': 'cancelled'})
        self.interne.invalidate_recordset(['meeting_agenda_ids'])
        self.assertFalse(self.interne._bf_agenda_link())

    def test_odj_archive_ne_compte_pas(self):
        self.odj_interne.with_context(skip_auto_refine=True).write({'active': False})
        self.interne.invalidate_recordset(['meeting_agenda_ids'])
        self.assertFalse(self.interne._bf_agenda_link())

    def test_collegue_archive_reste_un_collegue(self):
        """⚠️ `user_ids` masque les comptes archivés : un collègue PARTI
        redevenait un invité du dehors, et la rencontre d'équipe cessait d'en
        être une. Même piège que `_bf_outside_guests`."""
        self.collegue.active = False
        self.interne.invalidate_recordset(['partner_ids'])
        self.assertEqual(self.interne._bf_agenda_link(),
                         self._attendu(self.odj_interne))

    # ------------------------------------------------------------------
    # Le .ics et les corps de courriel (bf_calendar_invite)
    # ------------------------------------------------------------------
    def _exige_bf_calendar_invite(self):
        if 'bf_ics_sequence' not in self.env['calendar.event']._fields:
            self.skipTest('bf_calendar_invite n\'est pas installé')

    def _exige_corps(self, corps, marque):
        """Le corps STOCKÉ en base porte-t-il la surface qu'on mesure ?

        🔴 Le piège qui a fait passer la production pour cassée :
        ces essais-ci lisent un corps de courriel de
        `bf_calendar_invite`, et pas du code de ce module-ci. Sur une base
        d'essai où `bf_calendar_invite` précède sa 18.0.7.0.1, la
        vue en base ne porte **ni** le lien **ni** la consigne : les essais du
        corps rougissaient, et le rapport annonçait un défaut de production
        qui n'existait pas.

        `bf_ics_sequence` ne suffit donc pas : le module peut être installé
        dans une version plus ancienne que la surface mesurée. Même patron que
        `_gabarit_du_coeur`, qui le fait déjà pour `bluefox_branding`. Un
        essai qui dépend d'un AUTRE module se mesure sur ce que cet autre
        module a vraiment posé, jamais sur sa seule présence.
        """
        self._exige_bf_calendar_invite()
        vue = self.env.ref('bf_calendar_invite.' + corps, raise_if_not_found=False)
        if not vue or marque not in (vue.arch_db or ''):
            self.skipTest(
                "`%s` ne porte pas `%s` sur cette base : bf_calendar_invite y "
                "est plus ancien que 18.0.7.2.0" % (corps, marque))
        return vue

    def test_le_garde_fou_discrimine(self):
        """Le contrôle du garde-fou lui-même, les deux sens.

        Un garde-fou qu'on ne mesure pas est un garde-fou qu'on croit. Celui-ci
        existe parce qu'il a manqué une fois : on vérifie donc qu'il **passe**
        quand la marque est là, et qu'il **saute** quand elle n'y est pas.

        La vue est réécrite dans la transaction de l'essai, qui est annulée :
        rien n'en sort.
        """
        self._exige_bf_calendar_invite()
        vue = self.env.ref('bf_calendar_invite.mail_body_calendar_invite',
                           raise_if_not_found=False)
        if not vue:
            self.skipTest('bf_calendar_invite n\'a pas ce corps')
        self.assertEqual(self._exige_corps('mail_body_calendar_invite', 'agenda_url'),
                         vue, "la marque est là : le garde-fou doit laisser passer")
        vue.sudo().arch_db = (vue.arch_db or '').replace(
            'agenda_url', 'marque_retiree_pour_le_controle')
        vue.invalidate_recordset(['arch_db'])
        with self.assertRaises(SkipTest):
            self._exige_corps('mail_body_calendar_invite', 'agenda_url')

    def test_ics_porte_url_sur_une_rencontre_interne(self):
        self._exige_bf_calendar_invite()
        # ⚠️ Les lignes d'un .ics se replient (CRLF + espace) : on déplie
        # avant de chercher, sinon une URL longue est coupée en deux.
        ics = self.interne._get_ics_file()[self.interne.id].decode().replace('\r\n ', '')
        self.assertIn('URL:' + self._attendu(self.odj_interne), ics)

    def test_ics_sans_url_quand_une_cliente_est_invitee(self):
        self._exige_bf_calendar_invite()
        ics = self.mixte._get_ics_file()[self.mixte.id].decode()
        self.assertNotIn('URL:', ics)

    def test_le_lien_ne_fait_pas_monter_la_revision(self):
        """Un lien n'est pas un déplacement : faire monter SEQUENCE pour lui
        apprendrait aux clients d'agenda à redemander une réponse aux invités
        pour rien."""
        self._exige_bf_calendar_invite()
        avant = self.interne.bf_ics_sequence
        self.interne._get_ics_file()
        self.assertEqual(self.interne.bf_ics_sequence, avant)

    def test_le_corps_de_l_invitation_porte_le_lien(self):
        self._exige_corps('mail_body_calendar_invite', 'agenda_url')
        gabarit = self.env.ref('bf_calendar_invite.mail_template_calendar_invite_en')
        rendu = gabarit._render_field('body_html', self.interne.ids)[self.interne.id]
        self.assertIn(self._attendu(self.odj_interne), rendu)
        self.assertIn('Open the agenda', rendu)

    def test_le_corps_de_l_invitation_porte_la_consigne_de_preparation(self):
        """Le collègue lit ce qu'il doit préparer sans rien ouvrir."""
        self._exige_corps('mail_body_calendar_invite', 'agenda_brief')
        self.odj_interne.write({
            'objectives': 'Trancher le budget',
            'preparation_html': '<p>Relire le devis v3.</p>',
        })
        self.interne.invalidate_recordset()
        gabarit = self.env.ref('bf_calendar_invite.mail_template_calendar_invite_en')
        rendu = gabarit._render_field('body_html', self.interne.ids)[self.interne.id]
        self.assertIn('Trancher le budget', rendu)
        self.assertIn('Relire le devis v3.', rendu)

    def test_le_rappel_de_la_veille_porte_aussi_la_consigne(self):
        """C'est la veille qu'une consigne de préparation sert le plus."""
        self._exige_corps('mail_body_calendar_confirm', 'agenda_brief')
        self.odj_interne.preparation_html = '<p>Relire le devis v3.</p>'
        self.interne.invalidate_recordset()
        gabarit = self.env.ref(
            'bf_calendar_invite.mail_template_calendar_confirm_en',
            raise_if_not_found=False)
        if not gabarit:
            self.skipTest("rappel de la veille absent de cette version")
        rendu = gabarit._render_field('body_html', self.interne.ids)[self.interne.id]
        self.assertIn('Relire le devis v3.', rendu)

    def test_l_avis_de_changement_ne_porte_PAS_la_consigne(self):
        """Un avis de changement dit ce qui a changé, pas ce qu'il faut préparer."""
        self._exige_corps('mail_body_calendar_change', 'agenda_url')
        self.odj_interne.preparation_html = '<p>Relire le devis v3.</p>'
        self.interne.invalidate_recordset()
        gabarit = self.env.ref(
            'bf_calendar_invite.mail_template_calendar_change_en',
            raise_if_not_found=False)
        if not gabarit:
            self.skipTest("avis de changement absent de cette version")
        rendu = gabarit._render_field('body_html', self.interne.ids)[self.interne.id]
        self.assertNotIn('Relire le devis v3.', rendu)
        self.assertIn('Open the agenda', rendu, "mais le LIEN y reste")

    def test_la_consigne_ne_part_pas_quand_une_externe_est_invitee(self):
        """🔴 Le bloc porte du contexte de projet."""
        self._exige_bf_calendar_invite()
        self.odj_mixte.preparation_html = '<p>Relire le devis interne.</p>'
        self.mixte.invalidate_recordset()
        gabarit = self.env.ref('bf_calendar_invite.mail_template_calendar_invite_en')
        rendu = gabarit._render_field('body_html', self.mixte.ids)[self.mixte.id]
        self.assertNotIn('Relire le devis interne.', rendu)

    def test_le_corps_de_l_invitation_se_tait_avec_une_externe(self):
        self._exige_bf_calendar_invite()
        gabarit = self.env.ref('bf_calendar_invite.mail_template_calendar_invite_en')
        rendu = gabarit._render_field('body_html', self.mixte.ids)[self.mixte.id]
        self.assertNotIn('Open the agenda', rendu)

    def test_le_corps_francais_porte_la_phrase_traduite(self):
        """Le corps est anglais à la source : le français vient du `.po`.

        Un terme neuf qui ne serait pas chargé sortirait en anglais sans que
        rien ne casse, et personne ne le verrait avant un client.

        Le français est chargé ici, dans la transaction de l'essai : une base
        neuve (la CI) n'a aucune langue française active, et le gabarit
        retombait sur l'anglais sans que le `.po` soit en cause.
        """
        self._exige_corps('mail_body_calendar_invite', 'agenda_url')
        self.env['res.lang']._activate_lang('fr_CA')
        self.env['ir.module.module']._load_module_terms(
            ['bf_calendar_invite', 'bf_meeting'], ['fr_CA'])
        self.interne.invalidate_recordset()
        gabarit = self.env.ref('bf_calendar_invite.mail_template_calendar_invite_fr')
        rendu = gabarit._render_field(
            'body_html', self.interne.ids, compute_lang=True)[self.interne.id]
        self.assertIn("Ouvrir l'ordre du jour", rendu)

    def test_un_interne_sans_les_rencontres_n_empeche_pas_l_envoi(self):
        """🔴 Le cas qui ferait taire TOUS les courriels d'invitation.

        Une lecture sur un modèle sans ACL lève, elle ne rend pas vide. Sans la
        garde `has_access`, le rendu du corps échouait pour un interne qui n'a
        pas les Rencontres, et le courriel ne partait plus du tout, à personne.
        """
        self._exige_bf_calendar_invite()
        nu = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'Interne sans Rencontres (sortant) essai',
            'login': 'essai_sortant_nu',
            'email': 'essai_sortant_nu@example.org',
            'groups_id': [(6, 0, self.env.ref('base.group_user').ids)],
        })
        self.env.invalidate_all()
        gabarit = self.env.ref('bf_calendar_invite.mail_template_calendar_invite_en')
        rendu = gabarit.with_user(nu)._render_field(
            'body_html', self.interne.ids)[self.interne.id]
        self.assertNotIn('NoneType', rendu)
        self.assertNotIn('Open the agenda', rendu, "fermé, mais sans casser l'envoi")
        # ⚠️ Le titre sort échappé dans le HTML rendu (l'apostrophe devient
        # `&#39;`) : comparer au nom brut faisait échouer l'essai alors que le
        # corps était parfaitement sorti.
        self.assertIn(str(escape(self.interne.name)), rendu,
                      "le reste du message doit sortir")

    # ------------------------------------------------------------------
    # L'invitation que le cœur envoie tout seul (corps de bluefox_branding)
    # ------------------------------------------------------------------
    def _gabarit_du_coeur(self):
        gabarit = self.env.ref('calendar.calendar_template_meeting_invitation',
                               raise_if_not_found=False)
        if not gabarit or 'agenda_url' not in (gabarit.body_html or ''):
            self.skipTest("le corps brandé de l'invitation du cœur n'est pas posé "
                          "sur cette base (bluefox_branding)")
        return gabarit

    def test_invitation_du_coeur_le_collegue_a_le_lien(self):
        """Rendu une fois PAR INVITÉ : la ligne suit le destinataire.

        D'où une rencontre MIXTE ici : c'est le seul chemin où le lien peut
        partir à un collègue sans partir à la cliente.
        """
        gabarit = self._gabarit_du_coeur()
        invite = self.interne.attendee_ids.filtered(
            lambda a: a.partner_id == self.collegue.partner_id)
        self.assertTrue(invite, "l'invité interne doit exister")
        rendu = gabarit._render_field('body_html', invite.ids)[invite.id]
        self.assertIn(self._attendu(self.odj_interne), rendu)

    def test_invitation_du_coeur_la_cliente_ne_l_a_pas(self):
        gabarit = self._gabarit_du_coeur()
        invitee = self.mixte.attendee_ids.filtered(
            lambda a: a.partner_id == self.externe)
        self.assertTrue(invitee)
        rendu = gabarit._render_field('body_html', invitee.ids)[invitee.id]
        self.assertNotIn('/odoo/meeting.agenda/', rendu)

    def test_le_champ_de_l_invite_suit_la_meme_regle(self):
        """Le champ que lit le corps du cœur, mesuré directement."""
        interne = self.mixte.attendee_ids.filtered(
            lambda a: a.partner_id == self.env.user.partner_id)
        externe = self.mixte.attendee_ids.filtered(
            lambda a: a.partner_id == self.externe)
        self.assertEqual(interne.bf_agenda_url, self._attendu(self.odj_mixte))
        self.assertFalse(externe.bf_agenda_url)

    def test_la_chaine_complete_d_envoi_porte_le_lien(self):
        """Le vrai chemin : inviter quelqu'un fait partir l'invitation du cœur.

        🔴 Un essai qui ne rend que le gabarit ne prouve pas que le lien
        survit à la chaîne : `message_notify`, la mise en page de courriel et
        `mail_debrand` passent après lui. C'est le reproche que le module
        voisin s'était déjà fait (`test_calendar_change_notice`).

        ⚠️ On mesure le `mail.message` posté, pas un `mail.mail` : les
        notifications sont DIFFÉRÉES sur cette base (Odoo 18), le courriel est
        fabriqué plus tard par un cron, et les crons sont coupés à l'essai.
        Chercher un `mail.mail` ici rendait zéro et faisait croire à un envoi
        manquant alors que le message, lui, était bien écrit avec son lien.
        """
        self._gabarit_du_coeur()
        nouveau = self.env['res.users'].with_context(no_reset_password=True).create({
            'name': 'Collègue invité en cours de route essai',
            'login': 'essai_sortant_tardif',
            'email': 'essai_sortant_tardif@example.org',
            'groups_id': [(6, 0, (self.env.ref('base.group_user')
                                  + self.env.ref('bf_meeting.group_meeting_user')).ids)],
        })
        deja = self.env['mail.message'].search(
            [('model', '=', 'calendar.event'), ('res_id', '=', self.interne.id)]).ids
        # ⚠️ `no_mail_to_attendees=False` explicitement : les rencontres de
        # `setUpClass` ont été créées avec ce drapeau dans leur CONTEXTE, et un
        # recordset le traîne. Sans ce retrait, le `write` ne notifiait
        # personne et l'essai accusait la chaîne d'envoi d'un silence qui
        # venait de lui.
        self.interne.with_context(no_mail_to_attendees=False).write(
            {'partner_ids': [(4, nouveau.partner_id.id)]})
        self.env.flush_all()
        messages = self.env['mail.message'].search([
            ('model', '=', 'calendar.event'), ('res_id', '=', self.interne.id),
            ('id', 'not in', deja)])
        pour_lui = messages.filtered(lambda m: nouveau.partner_id in m.partner_ids)
        self.assertTrue(pour_lui, "l'invitation du cœur doit être écrite au collègue")
        corps = ' '.join(pour_lui.mapped('body'))
        self.assertIn(self._attendu(self.odj_interne), corps,
                      "le lien doit survivre à la mise en page et au nettoyage")
