import logging
from datetime import timedelta

from markupsafe import Markup, escape

from odoo import _, api, fields, models, tools
from odoo.tools import SQL
from odoo.exceptions import AccessError, UserError

_logger = logging.getLogger(__name__)


class MeetingDashboard(models.AbstractModel):
    """Modèle d'agrégation pour le tableau de bord OWL des rencontres.

    Pas de table : sert d'entrée RPC pour le composant client `meeting_dashboard`
    qui consomme `get_dashboard_data()`. Toutes les lignes proviennent de la
    vue SQL `meeting.dashboard.line` ; on agrège ici en tuiles KPI + tableau
    de complétion.
    """

    _name = 'meeting.dashboard'
    _description = "Tableau de bord des rencontres"
    # `AbstractModel` : ce modèle n'a ni champ ni table, il ne sert que de point
    # d'entrée RPC pour le composant OWL. Déclaré `models.Model` + `_auto = False`,
    # il entrait dans `Registry.check_tables_exist()`, qui ne dispense que
    # `_abstract` et les modèles à `_table_query` — d'où un `ERROR
    # odoo.modules.registry: Model <ce modèle> has no table.` journalisé à chaque
    # passe du chargeur sur une base neuve.

    @api.model
    def _check_dashboard_access(self):
        """Réserver les entrées RPC du tableau de bord à `group_meeting_user`.

        Une méthode publique `@api.model` s'appelle par RPC sans contrôle des
        droits du modèle ; le SQL brut de `get_dashboard_data()` reproduit les
        règles de société et de projet, mais pas l'appartenance au groupe. Sans
        ce contrôle, un usager portail ou un interne hors groupe lisait les
        rencontres de tous les projets sans abonné. Le
        superutilisateur (sudo) passe.
        """
        if not self.env.su and not self.env.user.has_group('bf_meeting.group_meeting_user'):
            raise AccessError(_("Le tableau de bord des rencontres est réservé aux utilisateurs Rencontres."))

    # ------------------------------------------------------------------
    # Tableau « à faire »
    # ------------------------------------------------------------------

    # Colonnes du tableau, par étape courante : 1-3 = préparer l'OdJ,
    # 5-6 = rédiger ou réviser le CR, 7 = l'envoyer.
    COLUMNS = ('prepare', 'write', 'send')

    # La prochaine action d'une carte, par étape courante : (clé, libellé).
    NEXT_ACTIONS = {
        1: ('create_agenda', "Créer l'OdJ"),
        2: ('open_agenda', "Réviser l'OdJ"),
        3: ('open_agenda', "Envoyer l'OdJ"),
        5: ('create_record', "Créer le CR"),
        6: ('open_record', "Réviser le CR"),
        7: ('open_record', "Envoyer le CR"),
    }

    LINE_FIELDS = [
        'event_id', 'agenda_id', 'record_id', 'series_id', 'date', 'name',
        'project_id', 'partner_id', 'is_past', 'is_upcoming',
        'has_agenda_drafted', 'has_agenda_reviewed', 'has_agenda_sent',
        'is_waiting_for_meeting', 'has_minutes_drafted',
        'has_minutes_reviewed', 'has_minutes_sent', 'completion_score',
        'skipped_steps', 'agenda_resp_id', 'minutes_resp_id',
    ]

    @api.model
    def get_dashboard_data(self, limit=60):
        """Le tableau « à faire » : trois colonnes, une carte par série.

        Lecture par l'ORM sur ``meeting.dashboard.line`` : les règles de
        société et de projet (``security/meeting_security.xml``) s'appliquent
        d'office. Jusqu'à la 18.0.3.82.0, un SQL brut les recopiait à la main,
        et le taux d'envoi sur 30 jours, lu ailleurs, ne les recopiait pas.
        Les noms (projet, client, responsables) arrivent aussi
        dans la langue du lecteur au lieu du JSON brut d'un champ traduisible.

        Horizons, préférences de l'usager : à venir
        ``bf_meeting_dashboard_lookahead_days`` (14 jours par défaut, au plus
        90), passé ``bf_meeting_dashboard_lookback_days`` (au plus 180). Les
        rencontres à préparer au-delà de l'horizon ne font qu'un compteur.

        Une série récurrente (``calendar.recurrence``) ne donne qu'une carte
        par colonne : sa prochaine occurrence à préparer, ou sa dernière
        occurrence dont le compte rendu reste à faire, avec les autres
        repliées dessous.
        """
        self._check_dashboard_access()
        user = self.env.user
        lookahead = max(1, min(user.bf_meeting_dashboard_lookahead_days or 14, 90))
        lookback = max(1, min(user.bf_meeting_dashboard_lookback_days or 180, 180))
        now = fields.Datetime.now()
        upper = now + timedelta(days=lookahead)
        lower = now - timedelta(days=lookback)

        rows = self.env['meeting.dashboard.line'].search_read(
            ['|', ('date', '=', False), ('date', '>=', lower)],
            self.LINE_FIELDS,
            order='date asc, id asc',
        )

        columns = {key: [] for key in self.COLUMNS}
        beyond = set()
        for r in rows:
            card = self._build_card(r, now)
            if not card:
                continue
            column = card['column']
            if column == 'prepare' and r['date'] and r['date'] > upper:
                # Au-delà de l'horizon : compté, pas affiché. Une série n'y
                # compte qu'une fois.
                beyond.add(card['series_id'] and ('s', card['series_id']) or ('e', card['id']))
                continue
            columns[column].append(card)

        for key in self.COLUMNS:
            columns[key] = self._fold_series(columns[key], newest_first=key != 'prepare')
        for card in columns['write'] + columns['send']:
            self._attach_link_choices(card)
            for item in card['series_items']:
                self._attach_link_choices(item)

        kpis = {
            'to_prepare': len(columns['prepare']),
            'to_write': len(columns['write']),
            'to_send': len(columns['send']),
            'beyond_horizon': len(beyond),
            'total_open': sum(len(columns[k]) for k in self.COLUMNS),
        }
        kpis.update(self._kpi_delay_to_sent(now))

        per_column = max(limit // len(self.COLUMNS), 10)
        # Réponses attendues : les rencontres que l'usager
        # organise, où un invité obligatoire a refusé ou tarde à répondre.
        rsvp = []
        if user._bf_rsvp_prefs()['show_dashboard']:
            rsvp = [
                dict(row, date=fields.Datetime.to_string(row['date']))
                for row in self.env['calendar.event']._bf_rsvp_rows(user, lookahead)
            ]
        return {
            'kpis': kpis,
            'horizon_days': lookahead,
            'columns': {k: columns[k][:per_column] for k in self.COLUMNS},
            'column_totals': {k: len(columns[k]) for k in self.COLUMNS},
            'rsvp': rsvp,
        }

    @api.model
    def _build_card(self, r, now):
        """Une ligne du tableau devenue carte, ou False si rien n'y est à faire."""
        steps = self._build_steps(r)
        current = next((s for s in steps if s['status'] == 'current'), None)
        if not current or current['idx'] not in self.NEXT_ACTIONS:
            return False
        idx = current['idx']
        if idx >= 4 and not r.get('is_past'):
            # OdJ prêt, rencontre à venir : rien à faire avant qu'elle ait lieu
            # (elle tombait dans « À rédiger » avec
            # « Créer le CR » pour une rencontre pas encore tenue).
            return None
        column = 'prepare' if idx <= 3 else ('write' if idx <= 6 else 'send')
        action_key, action_label = self.NEXT_ACTIONS[idx]
        if action_key == 'create_agenda' and not r['event_id']:
            action_key = 'open_agenda' if r['agenda_id'] else 'open_record'
        if action_key == 'create_record' and not r['event_id']:
            action_key, action_label = 'open_agenda', "Ouvrir l'OdJ"

        def m2o(value):
            return (value[0], value[1]) if value else (False, '')

        project_id, project_name = m2o(r['project_id'])
        partner_id, partner_name = m2o(r['partner_id'])
        agenda_resp_id, agenda_resp_name = m2o(r['agenda_resp_id'])
        minutes_resp_id, minutes_resp_name = m2o(r['minutes_resp_id'])
        resp_id, resp_name = ((agenda_resp_id, agenda_resp_name) if column == 'prepare'
                              else (minutes_resp_id, minutes_resp_name))
        date = r['date']
        days_overdue = max((now - date).days, 0) if (r['is_past'] and date) else 0
        days_until = max((date - now).days, 0) if (r['is_upcoming'] and date) else 0
        return {
            'id': r['id'],
            'event_id': m2o(r['event_id'])[0],
            'agenda_id': m2o(r['agenda_id'])[0],
            'record_id': m2o(r['record_id'])[0],
            'series_id': m2o(r['series_id'])[0],
            'date': fields.Datetime.to_string(date) if date else False,
            'name': r['name'] or _("(sans nom)"),
            'project_id': project_id,
            'project_name': project_name,
            'partner_id': partner_id,
            'partner_name': partner_name,
            'resp_id': resp_id,
            'resp_name': resp_name,
            'is_past': bool(r['is_past']),
            'is_upcoming': bool(r['is_upcoming']),
            'days_overdue': days_overdue,
            'days_until': days_until,
            'column': column,
            'steps': steps,
            'current_step': idx,
            'next_action': action_key,
            'next_action_label': action_label,
            'series_more': 0,
            'series_items': [],
        }

    @api.model
    def _attach_link_choices(self, card):
        """Les rattachements possibles d'une carte.

        - Rencontre sans compte rendu : les CR sans rencontre qui pourraient
          être les siens. La prochaine action devient « Rattacher le CR » :
          créer un CR neuf ferait un doublon de celui du processeur.
        - Compte rendu sans rencontre : les rencontres qui pourraient être la
          sienne, proposées sous la carte.
        """
        Record = self.env['meeting.record']
        choices = []
        if card.get('event_id') and not card.get('record_id'):
            event = self.env['calendar.event'].browse(card['event_id'])
            for cand in self._readable_candidates(
                    Record._bf_record_candidates_for_event(event), 'record')[:5]:
                rec = cand['record']
                choices.append({
                    'kind': 'record', 'id': rec.id, 'name': rec.name or '',
                    'date': fields.Datetime.to_string(rec.date) if rec.date else False,
                    'sure': cand['sure'],
                })
            if choices and choices[0]['sure']:
                card['next_action'] = 'link_record'
                card['next_action_label'] = _("Rattacher le CR")
                card['link_record_id'] = choices[0]['id']
        elif card.get('record_id') and not card.get('event_id'):
            record = Record.browse(card['record_id'])
            for cand in self._readable_candidates(record._bf_event_candidates(), 'event')[:5]:
                event = cand['event']
                choices.append({
                    'kind': 'event', 'id': event.id, 'name': event.name or '',
                    'date': fields.Datetime.to_string(event.start),
                    'sure': cand['sure'],
                })
        card['link_choices'] = choices
        return card

    def _readable_candidates(self, candidates, key):
        """Les candidats que l'usager peut lire, relus avec SES droits.

        La recherche des candidats se fait en sudo (le processeur ne lit pas
        tous les agendas). Ce qu'on montre, non : une rencontre privée d'un
        autre usager garde son titre caché et n'est pas proposée.
        """
        out = []
        for cand in candidates:
            rec = cand[key].with_env(self.env)
            try:
                rec.check_access('read')
            except AccessError:
                continue
            # Le test du cœur : privé, OU sans confidentialité propre chez un
            # organisateur « privé par défaut ».
            if key == 'event' and rec._check_private_event_conditions():
                continue
            out.append(dict(cand, **{key: rec}))
        return out

    @staticmethod
    def _fold_series(cards, newest_first):
        """Une carte par série : la plus proche, les autres repliées dessous.

        À préparer, c'est la prochaine occurrence (``newest_first`` faux, les
        cartes arrivent par date croissante) ; côté compte rendu, la plus
        récente. Les autres occurrences d'une même série restent listées
        (``series_items``) pour qu'on puisse les ouvrir une à une.
        """
        ordered = sorted(
            cards, key=lambda c: c['date'] or '', reverse=newest_first,
        )
        kept, heads = [], {}
        for card in ordered:
            sid = card['series_id']
            head = heads.get(sid) if sid else None
            if head is None:
                if sid:
                    heads[sid] = card
                kept.append(card)
                continue
            head['series_more'] += 1
            head['series_items'].append({
                'id': card['id'],
                'date': card['date'],
                'event_id': card['event_id'],
                'agenda_id': card['agenda_id'],
                'record_id': card['record_id'],
                'next_action': card['next_action'],
                'next_action_label': card['next_action_label'],
                'series_items': [],
            })
        return kept

    @api.model
    def _kpi_delay_to_sent(self, now):
        """Délai médian entre la rencontre et l'envoi de son CR, sur 90 jours.

        Lu par l'ORM : seuls les comptes rendus que le lecteur peut lire
        comptent. Un CR marqué envoyé sans date d'envoi (une bonne part des
        anciens) ne compte pas : on ne sait pas quand il est parti.
        """
        records = self.env['meeting.record'].search_read([
            ('report_state', '=', 'sent'),
            ('report_sent_date', '!=', False),
            ('processing_state', '=', False),
            ('date', '>=', now - timedelta(days=90)),
            ('date', '<', now),
        ], ['date', 'report_sent_date'])
        hours = sorted(
            max((r['report_sent_date'] - r['date']).total_seconds() / 3600.0, 0.0)
            for r in records if r['date'] and r['report_sent_date']
        )
        if not hours:
            return {'median_hours_to_sent_90d': False, 'median_sample_90d': 0}
        mid = len(hours) // 2
        median = hours[mid] if len(hours) % 2 else (hours[mid - 1] + hours[mid]) / 2
        return {
            'median_hours_to_sent_90d': round(median, 1),
            'median_sample_90d': len(hours),
        }

    @staticmethod
    def _days_overdue(r):
        if not r['is_past'] or not r['date']:
            return 0
        delta = (fields.Datetime.now() - r['date']).days
        return max(delta, 0)

    @staticmethod
    def _parse_skipped(s):
        if not s:
            return set()
        return {int(x) for x in s.split(',') if x.strip().isdigit()}

    @classmethod
    def _build_steps(cls, r):
        """Build the 7-step progression for the OWL stepper.

        Steps that the user has marked as non-required (via `skipped_steps`)
        render with status='skipped' and do not block lifecycle progression —
        a card disappears from the dashboard once every pending step is
        either done or skipped.
        """
        flags = [
            r['has_agenda_drafted'],
            r['has_agenda_reviewed'],
            r['has_agenda_sent'],
            r['is_waiting_for_meeting'] or r['is_past'],
            r['has_minutes_drafted'],
            r['has_minutes_reviewed'],
            r['has_minutes_sent'],
        ]
        labels = [
            ('OdJ', "Rédiger l'OdJ",      'fa-pencil-square-o'),
            ('OdJ', "Réviser l'OdJ",      'fa-check'),
            ('OdJ', "Envoyer l'OdJ",      'fa-paper-plane-o'),
            ('Renc.', 'Tenir la rencontre', 'fa-users'),
            ('CR', 'Rédiger le CR',       'fa-file-text-o'),
            ('CR', 'Réviser le CR',       'fa-search'),
            ('CR', 'Envoyer le CR',       'fa-paper-plane'),
        ]
        skipped = cls._parse_skipped(r.get('skipped_steps') or '')
        # Une rencontre passée ne réclame plus son OdJ : une étape d'OdJ non
        # faite y est « sans objet » (`na`), jamais « courante ». Jusqu'à la
        # 18.0.3.82.0, presque toutes les rencontres passées du tableau
        # demandaient encore « Rédiger l'OdJ ».
        moot = {i for i in range(3) if r.get('is_past') and not flags[i]}
        # First step that is neither done, skipped nor moot = "current"
        next_idx = None
        for i, f in enumerate(flags):
            if not f and (i + 1) not in skipped and i not in moot:
                next_idx = i
                break
        steps = []
        for i, ((short, full, icon), done) in enumerate(zip(labels, flags)):
            if (i + 1) in skipped:
                status = 'skipped'
            elif done:
                status = 'done'
            elif i in moot:
                status = 'na'
            elif i == next_idx:
                status = 'current'
            else:
                status = 'pending'
            steps.append({
                'idx': i + 1,
                'short': short,
                'full': full,
                'icon': icon,
                'status': status,
            })
        return steps

    # ---- Click-through actions returned to the OWL component ----

    @api.model
    def open_filtered_list(self, filter_key):
        """Return an act_window action with the given dashboard filter applied."""
        self._check_dashboard_access()
        ctx = {'search_default_' + filter_key: 1} if filter_key else {}
        return {
            'type': 'ir.actions.act_window',
            'name': 'Rencontres',
            'res_model': 'meeting.dashboard.line',
            'view_mode': 'list',
            'views': [[False, 'list']],
            'context': ctx,
            'target': 'current',
        }

    @api.model
    def dismiss_event(self, event_id):
        """Mark a calendar.event as excluded from the dashboard."""
        self._check_dashboard_access()
        if not event_id:
            return False
        event = self.env['calendar.event'].browse(event_id)
        if event.exists():
            event.bf_skip_dashboard = True
        return True

    @api.model
    def dismiss_events(self, event_ids):
        """Bulk version of dismiss_event."""
        self._check_dashboard_access()
        if not event_ids:
            return 0
        events = self.env['calendar.event'].browse(event_ids).exists()
        events.write({'bf_skip_dashboard': True})
        return len(events)

    @api.model
    def dismiss_series(self, recurrence_id):
        """Masquer toute une série récurrente, occurrences futures comprises.

        Le drapeau vit sur `calendar.recurrence`, que la vue lit : une
        occurrence que la série crée plus tard reste masquée. Il se lève dans
        Rencontres > Tableau de bord > Exclusions > Séries exclues.
        """
        self._check_dashboard_access()
        if not recurrence_id:
            return False
        recurrence = self.env['calendar.recurrence'].browse(int(recurrence_id)).exists()
        if not recurrence:
            return False
        recurrence.bf_skip_dashboard = True
        return True

    @api.model
    def run_card_action(self, action_key, event_id=False, agenda_id=False, record_id=False):
        action = self._run_card_action(action_key, event_id=event_id,
                                       agenda_id=agenda_id, record_id=record_id)
        if isinstance(action, dict) and action.get('type') == 'ir.actions.act_window' \
                and not action.get('views'):
            # Un bouton de formulaire passe par /web/dataset/call_button, qui
            # complète `views` ; le tableau appelle la méthode par call_kw, et le
            # client plantait sur `action.views.map`.
            modes = (action.get('view_mode') or 'form').split(',')
            action = dict(action, views=[[False, m.strip()] for m in modes])
        return action

    def _run_card_action(self, action_key, event_id=False, agenda_id=False, record_id=False):
        """La prochaine action d'une carte : créer ou ouvrir l'OdJ ou le CR.

        Tout passe par les droits de l'usager : rien n'est lu ni créé en
        `sudo`. Une clé inconnue est refusée, pas devinée.
        """
        self._check_dashboard_access()
        event = self.env['calendar.event'].browse(event_id).exists() if event_id else False
        if action_key == 'create_agenda':
            if event and event.meeting_agenda_id:
                return self.open_record('meeting.agenda', event.meeting_agenda_id.id)
            if event:
                return event.action_create_meeting_agenda()
            action_key = 'open_agenda'
        if action_key == 'rsvp_relance':
            if not event:
                raise UserError(_("Cette rencontre n'existe plus."))
            event.action_bf_rsvp_relancer()
            return False
        if action_key in ('link_record', 'link_event'):
            if not (event and record_id):
                raise UserError(_("Rattacher demande une rencontre et un compte rendu."))
            record = self.env['meeting.record'].browse(int(record_id)).exists()
            if not record:
                raise UserError(_("Ce compte rendu n'existe plus."))
            # Seulement une paire que le tableau a pu proposer.
            allowed = self._readable_candidates(record._bf_event_candidates(), 'event')
            if event not in [c['event'] for c in allowed]:
                raise UserError(_("Cette rencontre n'est pas l'une de celles proposées "
                                  "pour ce compte rendu."))
            record.action_bf_link_event(event.id)
            return self.open_record('meeting.record', record.id)
        if action_key in ('create_record', 'create_record_new'):
            if event and event.meeting_record_id:
                return self.open_record('meeting.record', event.meeting_record_id.id)
            if event and action_key == 'create_record' and any(
                    c['sure'] for c in self.env['meeting.record']._bf_record_candidates_for_event(event)):
                # Un CR sans rencontre est probablement le sien : le créer
                # ferait un doublon. « Créer un nouveau CR », au
                # menu de la carte, passe outre.
                raise UserError(_(
                    "Un compte rendu sans rencontre ressemble à celui de cette "
                    "rencontre : rattachez-le, ou choisissez « Créer un nouveau CR » "
                    "dans le menu de la carte."))
            if event:
                return event.action_create_meeting_record()
            action_key = 'open_record'
        if action_key == 'open_agenda':
            if agenda_id:
                return self.open_record('meeting.agenda', agenda_id)
            return self.open_record('calendar.event', event.id) if event else False
        if action_key == 'open_record':
            if record_id:
                return self.open_record('meeting.record', record_id)
            if agenda_id:
                return self.open_record('meeting.agenda', agenda_id)
            return self.open_record('calendar.event', event.id) if event else False
        raise ValueError(f"Action de carte inconnue : {action_key!r}")

    @api.model
    def toggle_step_skip(self, event_id, step_idx):
        """Toggle whether a given step (1-7) is marked as skipped on this event.

        Skip cascade: when marking a step as skipped, also skip any previous
        pending steps (not Done) so the user doesn't have to click each. Done
        steps are preserved. Unskip is per-step only.
        """
        self._check_dashboard_access()
        if not event_id or not (1 <= int(step_idx) <= 7):
            return False
        event = self.env['calendar.event'].browse(event_id)
        if not event.exists():
            return False
        skipped = MeetingDashboard._parse_skipped(event.bf_dashboard_skipped_steps or '')
        step_idx = int(step_idx)
        if step_idx in skipped:
            skipped.discard(step_idx)
        else:
            # Cascade : also skip previous pending (non-Done) steps.
            done_flags = self._compute_done_flags(event)
            for i in range(1, step_idx + 1):
                if not done_flags[i - 1]:
                    skipped.add(i)
        new_val = ','.join(str(i) for i in sorted(skipped))
        event.bf_dashboard_skipped_steps = new_val
        return new_val

    # ---- Daily digest ----

    @api.model
    def _get_digest_buckets(self, user_ids=None):
        """Pour chaque uid demandé, retourne ``{'odj': [...], 'cr': [...]}``.

        Pulls one pass on `meeting_dashboard_line` and buckets rows by user
        responsibility. ``odj`` = upcoming meetings (≤7d) where the user owns
        the agenda and at least one OdJ step (1-3) is pending. ``cr`` = past
        meetings where the user owns the minutes and at least one CR step
        (5-7) is pending. Skipped steps (per `bf_dashboard_skipped_steps`)
        suppress their own pending status.

        Used by the standalone cron AND by `daily_todo_digest` which embeds
        the meeting section into "Votre journée".
        """
        now = fields.Datetime.now()
        horizon_7d = now + timedelta(days=7)

        self.env.cr.execute("""
            SELECT
                dl.event_id, dl.agenda_id, dl.record_id, dl.series_id, dl.name, dl.date,
                dl.has_agenda_drafted, dl.has_agenda_reviewed, dl.has_agenda_sent,
                dl.is_waiting_for_meeting,
                dl.has_minutes_drafted, dl.has_minutes_reviewed, dl.has_minutes_sent,
                dl.is_past, dl.is_upcoming,
                COALESCE(dl.skipped_steps, '') AS skipped_steps,
                dl.agenda_resp_id, dl.minutes_resp_id,
                -- project.project.name is translate=True in Odoo 18 (jsonb).
                -- Raw SQL returns the whole {'en_US': ..., 'fr_CA': ...} dict,
                -- which then leaks verbatim into the digest. Extract a single
                -- language here (fr_CA → en_CA → en_US source fallback).
                COALESCE(p.name->>'fr_CA', p.name->>'en_CA', p.name->>'en_US') AS project_name,
                rp.name AS partner_name
            FROM meeting_dashboard_line dl
            LEFT JOIN project_project p ON p.id  = dl.project_id
            LEFT JOIN res_partner rp    ON rp.id = dl.partner_id
        """)
        rows = self.env.cr.dictfetchall()

        wanted = set(user_ids) if user_ids else None
        per_user = {}
        for r in rows:
            skipped = self._parse_skipped(r['skipped_steps'])
            if r['is_upcoming'] and r['date'] and r['date'] <= horizon_7d:
                # Un OdJ parti n'a plus rien « à préparer ». Sans ce garde-fou,
                # un OdJ envoyé mais laissé en brouillon revenait chaque matin
                # par l'étape « révisé » : une ligne que le destinataire ne
                # pouvait pas faire disparaître en faisant son travail, puisque
                # le travail était fait. La confirmation d'un OdJ déjà envoyé
                # reste visible au tableau de bord, où elle est à sa place.
                agenda_flags = [r['has_agenda_drafted'], r['has_agenda_reviewed'], r['has_agenda_sent']]
                if not r['has_agenda_sent'] and any(
                        not f and (i + 1) not in skipped for i, f in enumerate(agenda_flags)):
                    uid = r['agenda_resp_id']
                    if uid and (wanted is None or uid in wanted):
                        per_user.setdefault(uid, {'odj': [], 'cr': []})['odj'].append(r)
            if r['is_past']:
                minutes_flags = [r['has_minutes_drafted'], r['has_minutes_reviewed'], r['has_minutes_sent']]
                if any(not f and (i + 5) not in skipped for i, f in enumerate(minutes_flags)):
                    uid = r['minutes_resp_id']
                    if uid and (wanted is None or uid in wanted):
                        per_user.setdefault(uid, {'odj': [], 'cr': []})['cr'].append(r)

        # Réponses attendues, pour ceux qui les veulent dans le résumé.
        Users = self.env['res.users'].sudo()
        Event = self.env['calendar.event'].sudo()
        candidates = Users.browse(sorted(wanted)) if wanted else Users.search([
            ('share', '=', False), ('bf_rsvp_show_digest', '=', True)])
        for user in candidates.exists():
            if not user._bf_rsvp_prefs()['show_digest']:
                continue
            rows_rsvp = Event._bf_rsvp_rows(user, 7)
            if rows_rsvp:
                per_user.setdefault(user.id, {'odj': [], 'cr': []})['rsvp'] = [
                    {'event_id': r['event_id'], 'agenda_id': False, 'record_id': False,
                     'name': r['name'], 'date': r['date'], 'project_name': False,
                     'partner_name': r['detail']}
                    for r in rows_rsvp]

        for bucket in per_user.values():
            bucket.setdefault('rsvp', [])
            bucket['odj'].sort(key=lambda r: r['date'] or now)
            bucket['cr'].sort(key=lambda r: r['date'] or now, reverse=True)
            bucket['odj'] = self._fold_digest_series(bucket['odj'], _("à venir"))
            bucket['cr'] = self._fold_digest_series(bucket['cr'], _("sans compte rendu"))
        return per_user

    @staticmethod
    def _fold_digest_series(rows, what):
        """Une ligne par série dans le résumé du matin.

        Les lignes arrivent triées : la première d'une série reste, les
        suivantes s'y comptent. Le nombre va dans le nom, que les deux
        rendus du résumé (celui-ci et « Votre journée ») affichent déjà.
        """
        kept, heads = [], {}
        for r in rows:
            sid = r.get('series_id')
            if sid and sid in heads:
                heads[sid]['_more'] += 1
                continue
            r = dict(r, _more=0)
            if sid:
                heads[sid] = r
            kept.append(r)
        for r in kept:
            if r['_more']:
                r['name'] = f"{r['name']} (+{r['_more']} {what})"
        return kept

    @api.model
    def _cron_send_daily_digest(self):
        """Standalone "Rencontres — votre digest du jour" email.

        Kept available but inactive by default since `daily_todo_digest`
        ("🌄 Votre journée") now embeds the meeting section directly.
        """
        group = self.env.ref('bf_meeting.group_meeting_user', raise_if_not_found=False)
        if not group:
            return
        users_by_id = {u.id: u for u in group.users if u.active and u.email}
        if not users_by_id:
            return

        per_user = self._get_digest_buckets(user_ids=list(users_by_id.keys()))

        sent = 0
        for uid, bucket in per_user.items():
            user = users_by_id[uid]
            body = self._render_digest_html(user, bucket['odj'], bucket['cr'])
            if not body:
                continue
            self.env['mail.mail'].sudo().create({
                'subject': "Rencontres — votre digest du jour",
                'body_html': body,
                'email_from': self.env.company.email or 'noreply@example.com',
                'email_to': user.email,
                'auto_delete': True,
            }).send()
            sent += 1
        _logger.info("Meeting daily digest : %d utilisateurs notifiés.", sent)
        return sent

    @api.model
    def _render_digest_html(self, user, odj_rows, cr_rows):
        """Render the per-user HTML digest body. Returns '' if both lists empty."""
        if not odj_rows and not cr_rows:
            return ''
        base_url = self.env['ir.config_parameter'].sudo().get_param('web.base.url', '').rstrip('/')

        def _row_html(r, kind):
            dt = fields.Datetime.context_timestamp(self.with_context(tz=user.tz or 'America/Toronto'), r['date'])
            date_str = dt.strftime('%a %d %b %Y, %H:%M') if dt else ''
            project = f' — <span style="color:#666;">{escape(r["project_name"])}</span>' if r['project_name'] else ''
            partner = f' — <span style="color:#666;">{escape(r["partner_name"])}</span>' if r['partner_name'] else ''
            # Link priority : record > agenda > calendar event
            if base_url:
                if r.get('record_id'):
                    url = f'{base_url}/odoo/meeting.record/{r["record_id"]}'
                elif r.get('agenda_id'):
                    url = f'{base_url}/odoo/meeting.agenda/{r["agenda_id"]}'
                elif r.get('event_id'):
                    url = f'{base_url}/odoo/calendar/{r["event_id"]}'
                else:
                    url = '#'
            else:
                url = '#'
            return (
                f'<li style="margin: 0.5em 0;">'
                f'<a href="{url}" style="color:#29ABE2; text-decoration:none;"><strong>{escape(r["name"])}</strong></a>'
                f'{project}{partner}<br/>'
                f'<small style="color:#666;">{date_str}</small>'
                f'</li>'
            )

        odj_html = ''.join(_row_html(r, 'odj') for r in odj_rows)
        cr_html  = ''.join(_row_html(r, 'cr')  for r in cr_rows)

        dashboard_url = f'{base_url}/odoo/action-meeting_dashboard_client_action' if base_url else ''
        link_to_dash = (
            f'<p style="margin-top: 1.5em;">'
            f'<a href="{dashboard_url}" style="color:#29ABE2;">Ouvrir le tableau de bord →</a></p>'
        ) if dashboard_url else ''

        odj_section = (
            f'<h3 style="color:#29ABE2; margin-bottom:0.25em;">📋 OdJ à préparer (7 prochains jours)</h3>'
            f'<ul style="padding-left:1.25em; margin-top:0;">{odj_html}</ul>'
        ) if odj_rows else ''

        cr_section = (
            f'<h3 style="color:#29ABE2; margin-bottom:0.25em;">📝 CR à compléter</h3>'
            f'<ul style="padding-left:1.25em; margin-top:0;">{cr_html}</ul>'
        ) if cr_rows else ''

        return (
            f'<div style="font-family: -apple-system, BlinkMacSystemFont, sans-serif; max-width: 640px;">'
            f'<p>Bonjour {escape(user.name.split()[0] if user.name else "")},</p>'
            f'<p>Voici votre récapitulatif quotidien des rencontres à traiter :</p>'
            f'{odj_section}'
            f'{cr_section}'
            f'{link_to_dash}'
            f'<hr style="border:none; border-top:1px solid #eee; margin: 1.5em 0;"/>'
            f'<p style="color:#999; font-size:0.85em;">'
            f'Vous recevez ce courriel parce que vous êtes responsable d\'au moins un OdJ ou CR. '
            f'Pour retirer une rencontre de ce suivi, ouvrez son événement calendrier et cochez '
            f'« Exclure du tableau de bord ».'
            f'</p>'
            f'</div>'
        )

    @staticmethod
    def _compute_done_flags(event):
        """7-element list of bools : which lifecycle steps are already done."""
        agenda = event.meeting_agenda_id
        record = event.meeting_record_id
        return [
            bool(agenda),                                                       # 1 OdJ drafted
            bool(agenda) and agenda.state in ('confirmed', 'done'),             # 2 OdJ reviewed
            bool(agenda) and bool(agenda.email_sent_date),                      # 3 OdJ sent
            bool(event.start) and event.start < fields.Datetime.now(),          # 4 meeting happened
            bool(record),                                                       # 5 CR drafted
            bool(record) and record.report_state in ('reviewed', 'sent'),       # 6 CR reviewed
            bool(record) and record.report_state == 'sent',                     # 7 CR sent
        ]

    @api.model
    def open_record(self, model, res_id):
        self._check_dashboard_access()
        if not res_id:
            return False
        return {
            'type': 'ir.actions.act_window',
            'res_model': model,
            'res_id': res_id,
            'view_mode': 'form',
            'views': [[False, 'form']],
            'target': 'current',
        }


class MeetingDashboardLine(models.Model):
    """Vue SQL : une ligne par `calendar.event` dans le périmètre dashboard.

    Filtre : événement actif, non all-day, ni dispensé (`bf_skip_agenda`) ni
    écarté (`bf_skip_dashboard`), qui a au moins deux participants OU porte
    déjà un OdJ ou un CR, et soit (a) date future ≤ +90 j, soit (b) date passée
    de moins de 180 j dont le compte rendu n'a pas encore été envoyé.

    ⚠️ Deux participants, pas « des participants externes » : une rencontre
    d'équipe y entre comme une rencontre client (constaté sur le code
    servi en 18.0.3.77.2). Seule une rencontre à un seul participant, sans OdJ
    ni CR, reste dehors.

    Colonnes booléennes = cases à cocher du tableau de suivi (OdJ rédigé /
    révisé / envoyé, En attente de la rencontre, CR rédigé / révisé / envoyé).
    """

    _name = 'meeting.dashboard.line'
    _description = "Tableau de bord des rencontres"
    _auto = False
    _order = 'date desc, name'

    name = fields.Char(string='Rencontre', readonly=True)
    date = fields.Datetime(string='Date', readonly=True)
    event_id = fields.Many2one('calendar.event', string='Événement', readonly=True)
    project_id = fields.Many2one('project.project', string='Projet', readonly=True)
    partner_id = fields.Many2one('res.partner', string='Client', readonly=True)
    company_id = fields.Many2one('res.company', string='Société', readonly=True)
    agenda_id = fields.Many2one('meeting.agenda', string='Ordre du jour', readonly=True)
    record_id = fields.Many2one('meeting.record', string='Compte rendu', readonly=True)

    is_past = fields.Boolean(string='Passée', readonly=True)
    is_upcoming = fields.Boolean(string='À venir', readonly=True)

    has_agenda_drafted = fields.Boolean(string='OdJ rédigé', readonly=True)
    has_agenda_reviewed = fields.Boolean(string='OdJ révisé', readonly=True)
    has_agenda_sent = fields.Boolean(string='OdJ envoyé', readonly=True)
    is_waiting_for_meeting = fields.Boolean(
        string='En attente de la rencontre', readonly=True,
    )
    has_minutes_drafted = fields.Boolean(string='CR rédigé', readonly=True)
    has_minutes_reviewed = fields.Boolean(string='CR révisé', readonly=True)
    has_minutes_sent = fields.Boolean(string='CR envoyé', readonly=True)

    # Score 0-7 : utile pour le tri "rencontres les plus en retard"
    completion_score = fields.Integer(string='Score complétion', readonly=True)
    skipped_steps = fields.Char(string='Étapes ignorées', readonly=True)

    agenda_resp_id = fields.Many2one('res.users', string="Responsable OdJ", readonly=True)
    minutes_resp_id = fields.Many2one('res.users', string='Responsable CR', readonly=True)
    series_id = fields.Many2one('calendar.recurrence', string='Série', readonly=True)

    def init(self):
        # Ensure the columns this view depends on exist BEFORE creating it.
        # init() can run before calendar.event's own _auto_init when the
        # ordering of init_models places this view first.
        self.env.cr.execute("""
            ALTER TABLE calendar_event
                ADD COLUMN IF NOT EXISTS bf_skip_agenda BOOLEAN DEFAULT FALSE,
                ADD COLUMN IF NOT EXISTS bf_skip_dashboard BOOLEAN DEFAULT FALSE,
                ADD COLUMN IF NOT EXISTS bf_dashboard_skipped_steps VARCHAR,
                ADD COLUMN IF NOT EXISTS bf_agenda_responsible_id INTEGER,
                ADD COLUMN IF NOT EXISTS bf_minutes_responsible_id INTEGER
        """)
        self.env.cr.execute("""
            ALTER TABLE project_project
                ADD COLUMN IF NOT EXISTS bf_skip_dashboard BOOLEAN DEFAULT FALSE
        """)
        self.env.cr.execute("""
            ALTER TABLE calendar_recurrence
                ADD COLUMN IF NOT EXISTS bf_skip_dashboard BOOLEAN DEFAULT FALSE
        """)
        self.env.cr.execute("""
            ALTER TABLE res_partner
                ADD COLUMN IF NOT EXISTS bf_skip_dashboard BOOLEAN DEFAULT FALSE
        """)
        # Same guard as the three above, and for the same reason: `init()` runs
        # per model right after that model's `_auto_init()`, so on a *fresh*
        # install this view can be initialised before `res.users` has been given
        # the columns bf_meeting adds to it. Without this, the lookahead backfill
        # below aborted the whole installation with
        # `column "bf_meeting_dashboard_lookahead_days" does not exist`.
        self.env.cr.execute("""
            ALTER TABLE res_users
                ADD COLUMN IF NOT EXISTS bf_meeting_dashboard_lookahead_days INTEGER
        """)
        # Backfill responsible fields from the event's user_id (organizer).
        # Idempotent : only fills NULL values, plus the rows pointing at a user
        # who cannot be a responsible.
        #
        # Le `WHERE IS NULL` seul ne suffisait pas : à la création de la colonne,
        # l'ORM y applique le défaut du champ pour les lignes existantes, et ce
        # défaut tournait sous OdooBot pendant la mise à jour. Résultat, les
        # lignes valaient déjà `1` (OdooBot) et le backfill ne les voyait jamais.
        # On rattrape ici tout responsable non interne / inactif (OdooBot, compte
        # public du site, utilisateur désactivé depuis).
        # Même règle que `_bf_resolve_responsibles` côté Python : on ne recale que
        # vers un organisateur qui est lui-même un interne actif, sinon on ne
        # ferait que remplacer un mauvais responsable par un autre.
        for _fname in ('bf_agenda_responsible_id', 'bf_minutes_responsible_id'):
            self.env.cr.execute(SQL("""
                UPDATE calendar_event ce
                SET %(col)s = ce.user_id
                WHERE EXISTS (
                          SELECT 1 FROM res_users o
                          WHERE o.id = ce.user_id
                            AND o.active = true
                            AND o.share = false
                      )
                  AND %(ce_col)s IS DISTINCT FROM ce.user_id
                  AND (
                      %(ce_col)s IS NULL
                      OR EXISTS (
                          SELECT 1 FROM res_users u
                          WHERE u.id = %(ce_col)s
                            AND (u.share = true OR u.active = false)
                      )
                  )
            """, col=SQL.identifier(_fname), ce_col=SQL.identifier("ce", _fname)))
        # Jusqu'à la 18.0.3.82.0, chaque passage ici remontait à 90 un horizon
        # de 30 jours : un usager qui choisissait 30 le perdait au `-u` suivant.
        # Le défaut est 14 jours depuis la 18.0.3.83.0 (migration).
        # Partial index that matches the dashboard's calendar.event filter —
        # turns the previous 17k-row seq scan into a tiny index scan.
        self.env.cr.execute("""
            CREATE INDEX IF NOT EXISTS bf_meeting_dashboard_calevent_idx
            ON calendar_event (start)
            WHERE active = true AND allday = false AND bf_skip_agenda = false
        """)
        tools.drop_view_if_exists(self.env.cr, self._table)
        self._bf_create_view(self._bf_has_event_status())

    def _bf_has_event_status(self):
        """La colonne `bf_event_status` existe-t-elle sur `calendar_event` ?

        ⚠️ Elle vient de `bf_calendar_invite`, que ce module ne requiert pas
        (même règle que `meeting.agenda._bf_dead_event_domain`). On lit la
        table, pas `_fields` : c'est la colonne que la vue citera.
        """
        self.env.cr.execute("""
            SELECT 1 FROM information_schema.columns
            WHERE table_schema = current_schema()
              AND table_name = 'calendar_event'
              AND column_name = 'bf_event_status'
        """)
        return bool(self.env.cr.fetchone())

    def _register_hook(self):
        """Refaire la vue quand la colonne d'annulation apparaît ou disparaît.

        `init()` ne tourne qu'à la pose de ce module. Deux cas lui échappent :
        - `bf_calendar_invite` posé APRÈS : la vue ne lirait pas l'annulation,
          et une rencontre annulée reviendrait au tableau de bord et au digest
          jusqu'au prochain `-u bf_meeting` ;
        - `bf_calendar_invite` désinstallé : Odoo retire la colonne par
          `DROP COLUMN … CASCADE` (ir_model.py), ce qui EMPORTE la vue. Le
          tableau de bord et le bloc « Rencontres » du digest tomberaient sur
          une relation absente.
        Le rechargement du registre suit chaque installation et
        désinstallation : on compare la vue à la table et on ne refait la vue
        qu'en cas d'écart. La vue garde les mêmes colonnes, donc le
        `CREATE OR REPLACE` suffit, sans `DROP`.
        """
        super()._register_hook()
        cr = self.env.cr
        try:
            with cr.savepoint():
                has_status = self._bf_has_event_status()
                # NULL quand la vue manque (ou n'est pas une vue) : on la refait.
                cr.execute("SELECT pg_get_viewdef(to_regclass(%s))", [self._table])
                definition = cr.fetchone()[0]
                if definition and ('bf_event_status' in definition) == has_status:
                    return
                self._bf_create_view(has_status)
            _logger.info("meeting_dashboard_line refaite (annulation lue : %s)", has_status)
        except Exception:
            # Le registre doit se charger quand même : lever ici arrêterait
            # tout Odoo pour un tableau de bord. Deux processus qui démarrent
            # ensemble peuvent se croiser sur le catalogue, ou attendre un
            # verrou au-delà du `lock_timeout` du chargement.
            cr.execute("SELECT to_regclass(%s)", [self._table])
            if cr.fetchone()[0]:
                _logger.warning("meeting_dashboard_line non refaite : "
                                "l'ancienne vue reste servie", exc_info=True)
            else:
                _logger.error("meeting_dashboard_line ABSENTE et non refaite : "
                              "tableau de bord et digest en erreur jusqu'au "
                              "prochain démarrage ou `-u bf_meeting`", exc_info=True)

    def _bf_create_view(self, has_event_status):
        """Écrire la vue. Rencontre annulée = absente du tableau de bord.

        Annulée, c'est un OdJ `cancelled` (« Rencontre annulée », voir
        `meeting.agenda.action_cancel`) ou un événement que le calendrier dit
        annulé (`bf_event_status`, que bf_calendar_invite pose sans archiver
        l'événement). La source 2 (OdJ orphelins) écartait déjà l'OdJ
        annulé, mais pas la source 1 : la rencontre revenait chaque matin au
        digest, dans « CR à compléter ».
        """
        status = SQL("ce.bf_event_status") if has_event_status else SQL("NULL::varchar")
        self.env.cr.execute(SQL("""
            CREATE OR REPLACE VIEW %s AS
            -- ============================================================
            -- Source 1 : rencontres ancrées sur calendar.event
            -- ============================================================
            WITH event_anchored AS (
                SELECT
                    ce.id                                       AS event_id,
                    ce.name                                     AS name,
                    ce.start                                    AS date,
                    -- Un OdJ vivant passe devant un OdJ annulé : l'OdJ retenu
                    -- n'est annulé que si tous ceux de la rencontre le sont.
                    (SELECT id FROM meeting_agenda ma
                       WHERE ma.calendar_event_id = ce.id
                         AND ma.active = true
                       ORDER BY (ma.state = 'cancelled'), ma.id
                       LIMIT 1)                                 AS agenda_id,
                    (SELECT id FROM meeting_record mr
                       WHERE mr.calendar_event_id = ce.id
                         AND mr.active = true
                       ORDER BY mr.id LIMIT 1)                  AS record_id,
                    ce.bf_skip_agenda                           AS skip_agenda,
                    ce.bf_skip_dashboard                        AS skip_dashboard,
                    ce.bf_dashboard_skipped_steps               AS skipped_steps,
                    ce.bf_agenda_responsible_id                 AS agenda_resp_id,
                    ce.bf_minutes_responsible_id                AS minutes_resp_id,
                    ce.allday                                   AS allday,
                    ce.active                                   AS active,
                    ce.recurrence_id                            AS series_id,
                    %s                                          AS event_status,
                    (
                        (SELECT COUNT(*) FROM calendar_event_res_partner_rel cerp
                         WHERE cerp.calendar_event_id = ce.id) >= 2
                        OR EXISTS (SELECT 1 FROM meeting_agenda ma_e
                                   WHERE ma_e.calendar_event_id = ce.id AND ma_e.active = true)
                        OR EXISTS (SELECT 1 FROM meeting_record mr_e
                                   WHERE mr_e.calendar_event_id = ce.id AND mr_e.active = true)
                    )                                           AS has_partner
                FROM calendar_event ce
            ),
            event_rows AS (
                SELECT
                    b.event_id                                  AS id,
                    b.event_id                                  AS event_id,
                    b.name                                      AS name,
                    b.date                                      AS date,
                    b.agenda_id, b.record_id,
                    COALESCE(mr.project_id, ma.project_id)      AS project_id,
                    COALESCE(mr.partner_id, ma.partner_id)      AS partner_id,
                    COALESCE(mr.company_id, ma.company_id)      AS company_id,
                    b.agenda_resp_id, b.minutes_resp_id,
                    COALESCE(b.skipped_steps, '')               AS skipped_steps,
                    ma.state                                    AS agenda_state,
                    ma.email_sent_date                          AS agenda_sent_date,
                    mr.report_state                             AS record_state,
                    b.series_id                                 AS series_id
                FROM event_anchored b
                LEFT JOIN meeting_agenda ma ON ma.id = b.agenda_id
                LEFT JOIN meeting_record mr ON mr.id = b.record_id
                WHERE b.active = true
                  AND b.allday IS NOT TRUE
                  AND b.skip_agenda IS NOT TRUE
                  AND b.skip_dashboard IS NOT TRUE
                  -- Série masquée en entier : ses occurrences
                  -- futures aussi, celles que la série créera plus tard.
                  AND NOT EXISTS (
                      SELECT 1 FROM calendar_recurrence crec
                      WHERE crec.id = b.series_id
                        AND crec.bf_skip_dashboard IS TRUE)
                  AND b.has_partner = true
                  -- Annulée = hors du tableau de bord, sauf si un CR existe :
                  -- une rencontre tenue malgré l'annulation (absence notée,
                  -- OdJ annulé puis CR rédigé) a encore un CR à finir.
                  AND (b.record_id IS NOT NULL OR (
                      b.event_status IS DISTINCT FROM 'cancelled'
                      AND (ma.state IS NULL OR ma.state != 'cancelled')))
                  AND (
                      (b.date >= NOW() AT TIME ZONE 'UTC'
                       AND b.date <= (NOW() AT TIME ZONE 'UTC') + INTERVAL '90 days')
                      OR
                      (b.date < NOW() AT TIME ZONE 'UTC'
                       AND b.date >= (NOW() AT TIME ZONE 'UTC') - INTERVAL '180 days'
                       AND (mr.report_state IS NULL OR mr.report_state != 'sent'))
                  )
            ),
            -- ============================================================
            -- Source 2 : OdJ orphelins (sans calendar_event_id)
            -- ============================================================
            orphan_agenda_rows AS (
                SELECT
                    10000000 + ma.id                            AS id,
                    NULL::int                                   AS event_id,
                    ma.name                                     AS name,
                    ma.date                                     AS date,
                    ma.id                                       AS agenda_id,
                    ma.meeting_record_id                        AS record_id,
                    ma.project_id, ma.partner_id,
                    COALESCE(ma.company_id, mr.company_id)      AS company_id,
                    ma.organizer_id                             AS agenda_resp_id,
                    ma.organizer_id                             AS minutes_resp_id,
                    ''::varchar                                 AS skipped_steps,
                    ma.state                                    AS agenda_state,
                    ma.email_sent_date                          AS agenda_sent_date,
                    mr.report_state                             AS record_state,
                    NULL::int                                   AS series_id
                FROM meeting_agenda ma
                LEFT JOIN meeting_record mr ON mr.id = ma.meeting_record_id
                WHERE ma.calendar_event_id IS NULL
                  AND ma.active = true
                  AND ma.state != 'cancelled'
                  AND ma.date IS NOT NULL
                  AND (
                      (ma.date >= NOW() AT TIME ZONE 'UTC'
                       AND ma.date <= (NOW() AT TIME ZONE 'UTC') + INTERVAL '90 days')
                      OR
                      (ma.date < NOW() AT TIME ZONE 'UTC'
                       AND ma.date >= (NOW() AT TIME ZONE 'UTC') - INTERVAL '180 days'
                       AND (mr.report_state IS NULL OR mr.report_state != 'sent'))
                  )
            ),
            -- ============================================================
            -- Source 3 : CR orphelins (sans calendar_event_id NI agenda)
            -- ============================================================
            orphan_record_rows AS (
                SELECT
                    20000000 + mr.id                            AS id,
                    NULL::int                                   AS event_id,
                    mr.name                                     AS name,
                    mr.date                                     AS date,
                    NULL::int                                   AS agenda_id,
                    mr.id                                       AS record_id,
                    mr.project_id, mr.partner_id,
                    mr.company_id                               AS company_id,
                    mr.organizer_id                             AS agenda_resp_id,
                    mr.organizer_id                             AS minutes_resp_id,
                    ''::varchar                                 AS skipped_steps,
                    NULL::varchar                               AS agenda_state,
                    NULL::timestamp                             AS agenda_sent_date,
                    mr.report_state                             AS record_state,
                    NULL::int                                   AS series_id
                FROM meeting_record mr
                WHERE mr.calendar_event_id IS NULL
                  AND mr.active = true
                  AND mr.processing_state IS NULL
                  AND (mr.report_state IS NULL OR mr.report_state != 'sent')
                  AND mr.date IS NOT NULL
                  AND mr.date >= (NOW() AT TIME ZONE 'UTC') - INTERVAL '180 days'
                  AND NOT EXISTS (
                      SELECT 1 FROM meeting_agenda a2
                      WHERE a2.meeting_record_id = mr.id
                        AND a2.calendar_event_id IS NULL
                        AND a2.active = true
                  )
            ),
            -- ============================================================
            -- UNION + projection finale
            -- ============================================================
            all_sources AS (
                SELECT * FROM event_rows
                UNION ALL
                SELECT * FROM orphan_agenda_rows
                UNION ALL
                SELECT * FROM orphan_record_rows
            )
            SELECT
                s.id, s.event_id, s.name, s.date,
                s.agenda_id, s.record_id,
                s.project_id, s.partner_id,
                -- Une rencontre porte sa propre société ; à défaut (événement
                -- calendrier nu, `calendar_event` n'ayant pas de company_id),
                -- on retombe sur celle du projet. Reste NULL si ni l'un ni
                -- l'autre : traité comme un enregistrement sans société.
                COALESCE(s.company_id, pj.company_id)           AS company_id,
                s.agenda_resp_id, s.minutes_resp_id,
                s.skipped_steps,
                (s.date < NOW() AT TIME ZONE 'UTC')             AS is_past,
                (s.date >= NOW() AT TIME ZONE 'UTC')            AS is_upcoming,
                (s.agenda_id IS NOT NULL)                       AS has_agenda_drafted,
                (s.agenda_state IN ('confirmed', 'done')
                 OR s.agenda_sent_date IS NOT NULL)            AS has_agenda_reviewed,
                (s.agenda_sent_date IS NOT NULL)                AS has_agenda_sent,
                (
                    s.agenda_sent_date IS NOT NULL
                    AND s.date >= NOW() AT TIME ZONE 'UTC'
                    AND s.record_id IS NULL
                )                                               AS is_waiting_for_meeting,
                (s.record_id IS NOT NULL)                       AS has_minutes_drafted,
                (s.record_state IN ('reviewed', 'sent'))        AS has_minutes_reviewed,
                (s.record_state = 'sent')                       AS has_minutes_sent,
                (
                    CASE WHEN s.agenda_id IS NOT NULL THEN 1 ELSE 0 END +
                    CASE WHEN s.agenda_state IN ('confirmed', 'done')
                              OR s.agenda_sent_date IS NOT NULL THEN 1 ELSE 0 END +
                    CASE WHEN s.agenda_sent_date IS NOT NULL THEN 1 ELSE 0 END +
                    CASE WHEN s.record_id IS NOT NULL THEN 1 ELSE 0 END +
                    CASE WHEN s.record_state IN ('reviewed', 'sent') THEN 1 ELSE 0 END +
                    CASE WHEN s.record_state = 'sent' THEN 1 ELSE 0 END
                )                                               AS completion_score,
                -- En dernier : `CREATE OR REPLACE VIEW` (dans `_register_hook`)
                -- n'accepte une colonne neuve qu'à la fin.
                s.series_id                                     AS series_id
            FROM all_sources s
            LEFT JOIN project_project pj ON pj.id = s.project_id
            LEFT JOIN res_partner rp     ON rp.id = s.partner_id
            WHERE COALESCE(pj.bf_skip_dashboard, FALSE) = FALSE
              AND COALESCE(rp.bf_skip_dashboard, FALSE) = FALSE
        """, SQL.identifier(self._table), status))

    def action_open_event(self):
        self.ensure_one()
        if not self.event_id:
            return False
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'calendar.event',
            'res_id': self.event_id.id,
            'view_mode': 'form',
            'views': [[False, 'form']],
            'target': 'current',
        }

    def action_open_agenda(self):
        self.ensure_one()
        if not self.agenda_id:
            return self.action_open_event()
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'meeting.agenda',
            'res_id': self.agenda_id.id,
            'view_mode': 'form',
            'views': [[False, 'form']],
            'target': 'current',
        }

    def action_open_record(self):
        self.ensure_one()
        if not self.record_id:
            return self.action_open_event()
        return {
            'type': 'ir.actions.act_window',
            'res_model': 'meeting.record',
            'res_id': self.record_id.id,
            'view_mode': 'form',
            'views': [[False, 'form']],
            'target': 'current',
        }
