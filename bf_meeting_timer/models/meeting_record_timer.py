# -*- coding: utf-8 -*-
"""Le temps par sujet au compte rendu : formulaire, PDF et courriel.

Le chronomètre écrit ses temps sur les sujets de l'ORDRE DU JOUR. Le compte rendu
n'en a pas de copie : il lit l'ordre du jour qui l'a produit (`agenda_id`), une
fois la course terminée. Ses propres sujets, écrits par le modèle depuis l'audio,
ne s'apparient pas à ceux de l'ordre du jour (voir le gabarit du rapport).

Un seul rendu HTML à styles en ligne, comme le temps de parole de `bf_meeting` :
wkhtmltopdf et les clients de courriel ne lisent ni flexbox ni CSS externe. Au
courriel, une carte par sujet, pour tenir sur un téléphone.

Le courriel n'a pas de point d'ancrage à lui : son corps se traduit en bloc et
appartient à `bf_meeting`. La section s'ajoute donc derrière celle du temps de
parole, au seul appel que le gabarit fait déjà (`_bf_speaking_time_html`,
surface 'mail'), sans réécrire le corps dans chaque langue.
"""

from markupsafe import Markup, escape

from odoo import api, fields, models

# Au-delà, un nom de sujet coupe la carte sur un téléphone.
NOM_MAX = 90


class MeetingRecordTimer(models.Model):
    _inherit = 'meeting.record'

    timer_topics_html = fields.Html(
        string="Time per topic",
        compute='_compute_timer_topics_html',
        sanitize=False,
    )

    @api.depends('agenda_ids.timer_state', 'agenda_ids.topic_ids.timer_seconds',
                 'agenda_ids.topic_ids.duration_planned')
    @api.depends_context('lang')
    def _compute_timer_topics_html(self):
        for rec in self:
            rec.timer_topics_html = rec._bf_timer_topics_html(surface='form')

    # ------------------------------------------------------------------ données

    def _bf_timer_agenda(self):
        """L'ordre du jour dont la course est terminée, ou un enregistrement vide.

        Une course en cours n'a pas de temps final ; une course jamais lancée n'a
        rien à dire. Dans les deux cas, rien ne s'affiche.
        """
        self.ensure_one()
        agenda = self.agenda_id
        if not agenda or agenda.timer_state != 'done':
            return agenda.browse()
        return agenda

    def _bf_timer_lines(self):
        agenda = self._bf_timer_agenda()
        return agenda._timer_recap_lines() if agenda else []

    # ------------------------------------------------------------------- rendu

    def _bf_timer_topics_html(self, surface='form'):
        """Le temps réel de chaque sujet contre le plan, ou '' s'il n'y a rien.

        `surface` : 'form' (langue de l'usager), 'pdf' ou 'mail' (langue d'envoi).
        Le courriel porte son titre ; le PDF met le sien dans le gabarit.
        """
        self.ensure_one()
        lignes = self._bf_timer_lines()
        if not lignes:
            return ''
        rec = self.with_context(lang=self._bf_langue_envoi()) if surface in ('pdf', 'mail') else self
        env = rec.env
        _ = env._
        agenda = self._bf_timer_agenda().with_env(env)
        fmt = agenda._timer_fmt_min
        company = self.company_id or self.env.company
        couleur = company.report_brand_primary or '#714B67'
        sombre = company.report_brand_dark or '#212529'
        rouge = '#B42318'
        gris = '#C9CED6'

        # Une même échelle pour tous les sujets : la plus longue des deux barres.
        echelle = max([max(l['planned_minutes'] or 0, l['minutes'] or 0) for l in lignes] + [0])

        def largeur(minutes):
            if not echelle or not minutes:
                return 0.0
            return max(0.5, min(100.0, 100.0 * minutes / echelle))

        def barre(minutes, teinte):
            w = largeur(minutes)
            if not w:
                return Markup('<div style="height:7px; font-size:1px; line-height:1px;">&#160;</div>')
            return Markup(
                '<table cellpadding="0" cellspacing="0" style="width:100%%; border-collapse:collapse;">'
                '<tr><td style="width:%(w)s%%; background-color:%(c)s; height:7px; font-size:1px; '
                'line-height:1px;">&#160;</td><td style="height:7px; font-size:1px; line-height:1px;">'
                '&#160;</td></tr></table>'
            ) % {'w': '%.1f' % w, 'c': escape(teinte)}

        def barres(ligne):
            depasse = (ligne['minutes'] or 0) > (ligne['planned_minutes'] or 0)
            return Markup(
                '<div style="margin:0 0 2px 0;">%s</div>%s'
            ) % (barre(ligne['planned_minutes'], gris),
                 barre(ligne['minutes'], rouge if depasse else couleur))

        def ecart(ligne):
            e = round((ligne['minutes'] or 0) - (ligne['planned_minutes'] or 0), 1) + 0.0
            signe = '+' if e > 0 else ''
            return _('%(e)s min', e=signe + fmt(e))

        def mention(ligne):
            if not ligne['covered']:
                return _('not covered')
            if ligne['state'] == 'skipped':
                return _('skipped')
            if ligne['visits'] > 1:
                return _('%(n)s visits', n=ligne['visits'])
            return ''

        def nom(ligne):
            n = ligne['name'] or ''
            n = n if len(n) <= NOM_MAX else n[:NOM_MAX - 1] + '…'
            m = mention(ligne)
            corps = escape(n)
            if m:
                # Insécable : wkhtmltopdf avalait l'espace ordinaire devant la mention.
                corps += Markup('&#160;<span style="color:#6B7280;">(%s)</span>') % m
            return corps

        total_prevu = sum(l['planned_minutes'] or 0 for l in lignes)
        total_reel = sum(l['seconds'] or 0 for l in lignes) / 60.0
        legende = Markup(
            '<p style="margin:6px 0 0 0; font-size:11px; line-height:16px; color:#6B7280;">'
            '<span style="display:inline-block; width:10px; height:7px; background-color:%(g)s;"></span> '
            '%(p)s &#160; '
            '<span style="display:inline-block; width:10px; height:7px; background-color:%(c)s;"></span> '
            '%(r)s &#160; '
            '<span style="display:inline-block; width:10px; height:7px; background-color:%(rouge)s;"></span> '
            '%(d)s<br/>%(t)s</p>'
        ) % {
            'g': gris, 'c': escape(couleur), 'rouge': rouge,
            'p': _('Planned time'), 'r': _('Actual time'), 'd': _('Over the plan'),
            't': _('Total: %(reel)s min run, %(prevu)s min planned. Measured by the meeting '
                   'timer of the agenda, pauses excluded.',
                   reel=fmt(total_reel), prevu=fmt(total_prevu)),
        }

        if surface == 'mail':
            cartes = Markup('').join(Markup(
                '<div style="margin:0 0 10px 0;">'
                '<table cellpadding="0" cellspacing="0" style="width:100%%; border-collapse:collapse;">'
                '<tr><td style="font-size:14px; color:#374151; padding:0 0 3px 0; '
                'word-break:break-word; overflow-wrap:anywhere;">%(nom)s</td>'
                '<td style="font-size:13px; color:#374151; padding:0 0 3px 6px; text-align:right; '
                'white-space:nowrap;">%(chiffres)s</td></tr></table>%(barres)s</div>'
            ) % {
                'nom': nom(l), 'barres': barres(l),
                'chiffres': _('%(reel)s of %(prevu)s min (%(ecart)s)',
                              reel=fmt(l['minutes']), prevu=fmt(l['planned_minutes']),
                              ecart=ecart(l)),
            } for l in lignes)
            titre = Markup(
                '<h3 style="color:%(c)s; font-size:16px; font-weight:600; margin:24px 0 10px 0; '
                'padding-left:10px; border-left-width:4px; border-left-style:solid; '
                'border-left-color:%(b)s;">%(t)s</h3>'
            ) % {'c': escape(sombre), 'b': escape(couleur), 't': _('Time per agenda topic')}
            return Markup(
                '%(titre)s<div class="bf-timer-topics" style="margin:0 0 20px 0;">%(cartes)s%(legende)s</div>'
            ) % {'titre': titre, 'cartes': cartes, 'legende': legende}

        th = ('text-align:%s; padding:4px 6px; font-size:11px; font-weight:600; '
              'color:#6B7280; border-bottom:1px solid #D8DEE4;')
        td = 'padding:4px 6px; font-size:12px; color:#374151; border-bottom:1px solid #EEF1F4;'
        entete = Markup(
            '<tr><th style="%(g)s">%(s)s</th><th style="%(g)s"></th><th style="%(d)s">%(p)s</th>'
            '<th style="%(d)s">%(r)s</th><th style="%(d)s">%(e)s</th></tr>'
        ) % {'g': th % 'left', 'd': th % 'right', 's': _('Topic'), 'p': _('Planned time'),
             'r': _('Actual time'), 'e': _('Gap')}
        rangees = Markup('').join(Markup(
            '<tr><td style="%(td)s word-break:break-word; overflow-wrap:anywhere;">%(nom)s</td>'
            '<td style="%(td)s width:28%%;">%(barres)s</td>'
            '<td style="%(td)s text-align:right; white-space:nowrap;">%(prevu)s</td>'
            '<td style="%(td)s text-align:right; white-space:nowrap;">%(reel)s</td>'
            '<td style="%(td)s text-align:right; white-space:nowrap;">%(ecart)s</td></tr>'
        ) % {
            'td': td, 'nom': nom(l), 'barres': barres(l),
            'prevu': _('%(e)s min', e=fmt(l['planned_minutes'])),
            'reel': _('%(e)s min', e=fmt(l['minutes'])),
            'ecart': ecart(l),
        } for l in lignes)
        return Markup(
            '<div class="bf-timer-topics" style="margin:0 0 20px 0;">'
            '<table cellpadding="0" cellspacing="0" style="width:100%%; border-collapse:collapse;">'
            '%(entete)s%(rangees)s</table>%(legende)s</div>'
        ) % {'entete': entete, 'rangees': rangees, 'legende': legende}

    def _bf_speaking_time_html(self, surface='form'):
        """Le courriel ajoute le temps par sujet derrière le temps de parole.

        C'est le seul appel que le corps du courriel (traduit en bloc, propriété de
        `bf_meeting`) fait vers une section calculée : s'y greffer évite de réécrire
        ce corps dans chaque langue. La section suit la règle du PDF, qui l'imprime
        sans interrupteur dès que la course est terminée ; elle ne dépend pas de
        celui du temps de parole.
        """
        html = super()._bf_speaking_time_html(surface=surface)
        if surface != 'mail':
            return html
        return Markup('').join([html or '', self._bf_timer_topics_html(surface='mail')])
