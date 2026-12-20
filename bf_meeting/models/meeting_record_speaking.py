"""Temps de parole d'un compte rendu.

Calculé depuis le verbatim (`speaking_time.analyser`), gardé en JSON sur le compte rendu,
et rendu en un seul tableau HTML à styles intégrés : le même au formulaire, au PDF et au
courriel. Un PDF (wkhtmltopdf) et un client de courriel ne lisent ni flexbox ni CSS
externe, d'où le tableau et les styles en ligne.

Le chiffre hérite des erreurs de la diarisation : une étiquette restée générique
(« Intervenant 3 ») ou deux voix inversées dans un 1-1. Le tableau le dit.
"""

import json

from markupsafe import Markup, escape

from odoo import api, fields, models
from odoo.tools.misc import formatLang

from .speaking_time import analyser, exact, signature_tours


class MeetingRecordSpeaking(models.Model):
    _inherit = 'meeting.record'

    # Le processeur de rencontres envoie les segments de parole (locuteur,
    # début, fin) qui ont produit le verbatim. Le temps de parole en devient EXACT tant
    # que les noms des segments répondent à ceux du verbatim (`speaking_time.exact`).
    speaking_segments_json = fields.Text(
        string='Segments de parole',
        copy=False,
        readonly=True,
        help="Écrit par le processeur de rencontres : qui parle, de quand à quand, "
             "en secondes depuis le début de l'enregistrement.",
    )
    # Empreinte de la suite des locuteurs du verbatim, prise à l'arrivée des segments
    # (`speaking_time.signature_tours`) : un verbatim retouché ensuite n'y répond plus.
    speaking_turns_sig = fields.Char(
        string='Empreinte des tours',
        copy=False,
        readonly=True,
    )
    speaking_stats_json = fields.Text(
        string='Statistiques de parole',
        compute='_compute_speaking_stats',
        store=True,
        readonly=True,
        help="Temps de parole, interventions, monologue le plus long et questions "
             "par personne, tirés du verbatim.",
    )
    speaking_time_source = fields.Selection(
        [('exact', 'Exact, d’après les segments de l’enregistrement'),
         ('approx', 'Approché, d’après les heures du verbatim'),
         ('words', 'Estimé, d’après les mots du verbatim')],
        string='Source du temps de parole',
        compute='_compute_speaking_stats',
        store=True,
        readonly=True,
    )
    speaking_time_html = fields.Html(
        string='Temps de parole',
        compute='_compute_speaking_time_html',
        sanitize=False,
    )

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records.filtered('speaking_segments_json')._bf_prendre_signature_tours()
        return records

    def write(self, vals):
        res = super().write(vals)
        if 'speaking_segments_json' in vals:
            self._bf_prendre_signature_tours()
        return res

    def _bf_prendre_signature_tours(self):
        for rec in self:
            sig = signature_tours(rec.verbatim) if rec.speaking_segments_json else False
            if rec.speaking_turns_sig != sig:
                rec.speaking_turns_sig = sig

    @api.depends('verbatim', 'speaking_segments_json', 'speaking_turns_sig')
    def _compute_speaking_stats(self):
        for rec in self:
            stats = exact(rec.speaking_segments_json, rec.verbatim,
                          signature=rec.speaking_turns_sig or '') if rec.speaking_segments_json else None
            if not stats:
                stats = analyser(rec.verbatim) if rec.verbatim else None
            rec.speaking_stats_json = json.dumps(stats, ensure_ascii=False) if stats else False
            rec.speaking_time_source = stats['source'] if stats else False

    @api.depends('speaking_stats_json')
    @api.depends_context('lang')
    def _compute_speaking_time_html(self):
        for rec in self:
            rec.speaking_time_html = rec._bf_speaking_time_html(surface='form')

    # ------------------------------------------------------------------ données

    def _bf_speaking_stats(self):
        """Les statistiques gardées, vérifiées et typées ; None si elles ne tiennent pas.

        Le champ est calculé mais reste inscriptible par RPC : une valeur écrite à la
        main (`"share": "abc"`) faisait planter le formulaire, le PDF et le courriel.
        Ce qui ne se lit pas ne s'affiche pas.
        """
        self.ensure_one()
        if not self.speaking_stats_json:
            return None
        try:
            brut = json.loads(self.speaking_stats_json)
            personnes = [{
                'name': str(p.get('name') or ''),
                'seconds': float(p.get('seconds') or 0),
                'share': float(p.get('share') or 0),
                'turns': int(p.get('turns') or 0),
                'longest_s': float(p.get('longest_s') or 0),
                'questions': int(p.get('questions') or 0),
                'generic': bool(p.get('generic')),
            } for p in brut['speakers']]
            source = brut.get('source') if brut.get('source') in ('exact', 'approx', 'words') else 'words'
            stats = {
                'source': source,
                'origin': (brut.get('origin') if source == 'exact'
                           and brut.get('origin') in ('diarization', 'tracks') else None),
                'turns': int(brut.get('turns') or 0),
                'generic_turns': int(brut.get('generic_turns') or 0),
                'untimed_turns': int(brut.get('untimed_turns') or 0),
                'speakers': personnes,
            }
        except (ValueError, TypeError, KeyError, AttributeError):
            return None
        return stats if personnes else None

    def _bf_speaking_time_in_report(self):
        """Au PDF et au courriel : seulement si la société le veut et qu'il y a de quoi."""
        self.ensure_one()
        company = self.company_id or self.env.company
        return bool(company.meeting_speaking_time_in_report and self._bf_speaking_stats())

    # ------------------------------------------------------------------- rendu

    def _bf_speaking_time_html(self, surface='form'):
        """Le tableau du temps de parole, ou '' s'il n'y a rien à montrer.

        `surface` : 'form' (langue de l'usager), 'pdf' ou 'mail' (langue d'envoi du
        compte rendu, et l'interrupteur de la société). Le courriel porte son titre ;
        le PDF met le sien dans le gabarit, à son style de section.
        """
        self.ensure_one()
        stats = self._bf_speaking_stats()
        if not stats:
            return ''
        if surface in ('pdf', 'mail'):
            if not self._bf_speaking_time_in_report():
                return ''
            rec = self.with_context(lang=self._bf_langue_envoi())
        else:
            rec = self
        env = rec.env
        _ = env._
        company = self.company_id or self.env.company
        couleur = company.report_brand_primary or '#714B67'
        sombre = company.report_brand_dark or '#212529'

        def minutes(secondes):
            m = round((secondes or 0.0) / 60.0, 1) + 0.0
            if secondes and m == 0:
                # Quelques secondes ne sont pas « 0 min ».
                return '< ' + formatLang(env, 0.1, digits=1)
            return formatLang(env, m, digits=0 if m == int(m) else 1)

        # Accord : en français, 0 et 1 sont au singulier ; en anglais, 1 seulement.
        francais = (env.lang or '').startswith('fr')

        def singulier(n):
            return n < 2 if francais else n == 1

        def nom_affiche(nom):
            return nom if len(nom) <= 60 else nom[:59] + '…'

        # Sans heures, les minutes estimées aux mots sont sous-estimées (entre la moitié et
        # les trois quarts de la durée, selon la base) ; les parts tiennent. On ne montre qu'elles.
        aux_mots = stats.get('source') not in ('approx', 'exact')
        pistes = stats.get('source') == 'exact' and stats.get('origin') == 'tracks'

        def temps(secondes, pct):
            if aux_mots:
                return Markup('%s %%') % pct
            return Markup('%s min · %s %%') % (minutes(secondes), pct)

        def mmss(secondes):
            s = round(secondes or 0)
            return '%d:%02d' % (s // 60, s % 60)

        th = ('text-align:%s; padding:4px 6px; font-size:11px; font-weight:600; '
              'color:#6B7280; border-bottom:1px solid #D8DEE4;')
        td = 'padding:4px 6px; font-size:12px; color:#374151; border-bottom:1px solid #EEF1F4;'
        lignes = []
        for s in stats['speakers']:
            part = max(0.0, min(100.0, s.get('share') or 0.0))
            barre = Markup(
                '<table cellpadding="0" cellspacing="0" style="width:100%%; border-collapse:collapse;">'
                '<tr><td style="width:%(w)s%%; background-color:%(c)s; height:10px; font-size:1px; '
                'line-height:1px;">&#160;</td><td style="background-color:#EEF1F4; height:10px; '
                'font-size:1px; line-height:1px;">&#160;</td></tr></table>'
            ) % {'w': '%.1f' % max(part, 0.5), 'c': escape(couleur)}
            nom = escape(nom_affiche(s.get('name') or ''))
            if s.get('generic'):
                nom = Markup('<span style="color:#9CA3AF; font-style:italic;">%s</span>') % nom
            pct = formatLang(env, part, digits=0 if part == int(part) else 1)
            tours = s.get('turns') or 0
            questions = s.get('questions') or 0
            if surface == 'mail':
                # Un courriel se lit sur un téléphone : 272 px de contenu à 360 px. Six
                # colonnes y prenaient 386 px et la barre s'écrasait. Une carte par
                # personne, empilée, tient à toute largeur.
                lignes.append(Markup(
                    '<div style="margin:0 0 10px 0;">'
                    '<table cellpadding="0" cellspacing="0" style="width:100%%; border-collapse:collapse;">'
                    '<tr><td style="font-size:14px; color:#374151; padding:0 0 3px 0; '
                    'word-break:break-word; overflow-wrap:anywhere;">%(nom)s</td>'
                    '<td style="font-size:13px; color:#374151; padding:0 0 3px 6px; text-align:right; '
                    'white-space:nowrap;">%(temps)s</td></tr></table>'
                    '%(barre)s'
                    '<div style="font-size:12px; line-height:18px; color:#6B7280; margin:3px 0 0 0;">%(detail)s</div>'
                    '</div>'
                ) % {
                    'nom': nom, 'barre': barre, 'temps': temps(s.get('seconds'), pct),
                    'detail': ' · '.join(x for x in (
                        _('%(n)s turn', n=tours) if singulier(tours) else _('%(n)s turns', n=tours),
                        None if aux_mots else _('longest %(t)s', t=mmss(s.get('longest_s'))),
                        _('%(n)s question', n=questions) if singulier(questions)
                        else _('%(n)s questions', n=questions),
                    ) if x),
                })
                continue
            lignes.append(Markup(
                '<tr><td style="%(td)s word-break:break-word; overflow-wrap:anywhere; max-width:160px;">%(nom)s</td>'
                '<td style="%(td)s width:30%%;">%(barre)s</td>'
                '<td style="%(td)s text-align:right; white-space:nowrap;">%(temps)s</td>'
                '<td style="%(td)s text-align:right;">%(tours)s</td>'
                '%(mono)s'
                '<td style="%(td)s text-align:right;">%(q)s</td></tr>'
            ) % {
                'td': td, 'nom': nom, 'barre': barre,
                'temps': temps(s.get('seconds'), pct),
                'tours': tours,
                'mono': '' if aux_mots else Markup(
                    '<td style="%s text-align:right;">%s</td>') % (td, mmss(s.get('longest_s'))),
                'q': questions,
            })
        entete = Markup(
            '<tr><th style="%(g)s">%(p)s</th><th style="%(g)s"></th><th style="%(d)s">%(t)s</th>'
            '<th style="%(d)s">%(i)s</th>%(m)s<th style="%(d)s">%(q)s</th></tr>'
        ) % {
            'g': th % 'left', 'd': th % 'right',
            'p': _('Participant'), 't': _('Speaking time'), 'i': _('Turns'),
            'm': '' if aux_mots else Markup('<th style="%s">%s</th>') % (
                th % 'right', _('Longest turn')),
            'q': _('Questions'),
        }
        if pistes:
            source_note = _('Exact: measured on the recording, one audio track per connection: two people on the same device share one track.')
        elif stats.get('source') == 'exact':
            source_note = _('Exact: measured on the voice segments of the recording.')
        elif stats.get('source') == 'approx':
            source_note = _('Approximate: each turn runs from its start time in the transcript to the '
                            'next one, without long silences.')
        else:
            source_note = _('Shares estimated from the number of words: the transcript has no timestamps.')
        notes = [source_note]
        if stats.get('generic_turns'):
            n, total = stats['generic_turns'], stats.get('turns') or 0
            notes.append(
                _('%(n)s of %(total)s turns is not attributed to a named person.', n=n, total=total)
                if singulier(n) else
                _('%(n)s of %(total)s turns are not attributed to a named person.', n=n, total=total))
        if stats.get('untimed_turns'):
            n = stats['untimed_turns']
            notes.append(
                _('%(n)s turn without a time is estimated from its words.', n=n)
                if singulier(n) else
                _('%(n)s turns without a time are estimated from their words.', n=n))
        if not pistes:
            # Une piste par participant ne confond pas deux voix ; la diarisation, si.
            notes.append(_('Speakers are recognized automatically and can be mixed up.'))
        pied = Markup('<p style="margin:6px 0 0 0; font-size:11px; line-height:16px; color:#6B7280;">%s</p>') % (
            Markup(' ').join(escape(n) for n in notes))
        titre = ''
        if surface == 'mail':
            titre = Markup(
                '<h3 style="color:%(c)s; font-size:16px; font-weight:600; margin:24px 0 10px 0; '
                'padding-left:10px; border-left-width:4px; border-left-style:solid; '
                'border-left-color:%(b)s;">%(t)s</h3>'
            ) % {'c': escape(sombre), 'b': escape(couleur), 't': _('Speaking time')}
        if surface == 'mail':
            return Markup(
                '%(titre)s<div class="bf-speaking-time" style="margin:0 0 20px 0;">%(lignes)s%(pied)s</div>'
            ) % {'titre': titre, 'lignes': Markup('').join(lignes), 'pied': pied}
        return Markup(
            '%(titre)s<div class="bf-speaking-time" style="margin:0 0 20px 0;">'
            '<table cellpadding="0" cellspacing="0" style="width:100%%; border-collapse:collapse;">'
            '%(entete)s%(lignes)s</table>%(pied)s</div>'
        ) % {'titre': titre, 'entete': entete, 'lignes': Markup('').join(lignes), 'pied': pied}
