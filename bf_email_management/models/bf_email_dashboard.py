import logging
from datetime import datetime, timedelta

from odoo import _, api, fields, models

_logger = logging.getLogger(__name__)

# Fenêtre des « clients silencieux » : un client actif qui nous écrivait
# dans les 90 jours d'avant et plus rien depuis 30 jours.
SILENCE_JOURS = 30
SILENCE_AVANT_JOURS = 90


class BfEmailDashboard(models.AbstractModel):
    _name = "bf.email.dashboard"
    _description = "Email dashboard"
    # `AbstractModel` : ce modèle n'a ni champ ni table, il ne sert que de point
    # d'entrée RPC pour le composant OWL. Déclaré `models.Model` + `_auto = False`,
    # il entrait dans `Registry.check_tables_exist()`, qui ne dispense que
    # `_abstract` et les modèles à `_table_query` — d'où un `ERROR
    # odoo.modules.registry: Model <ce modèle> has no table.` journalisé à chaque
    # passe du chargeur sur une base neuve (BF).
    #
    # Les tuiles du haut ne recopient plus de domaine. Chacune reprend la
    # définition d'un DOSSIER de la boîte (`_inbox_folder_defs`) et son clic
    # ouvre la boîte sur ce dossier : le chiffre de la tuile est celui que le
    # clic affiche. Avant, sur une boîte réelle, la tuile « sans réponse »
    # comptait surtout des avis automatiques et des courriels hors de la boîte.

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    @api.model
    def get_dashboard_data(self, date_from=False, date_to=False, company_ids=False):
        """Return all dashboard KPIs for the OWL component.

        Args:
            date_from: Optional start date string (YYYY-MM-DD).
            date_to: Optional end date string (YYYY-MM-DD).
            company_ids: Optional list of res.company ids. Empty = all of
                the user's companies (filtre à part, « Toutes » par défaut ;
                ne suit PAS le sélecteur de sociétés d'Odoo).
        """
        company_ids = self._societes(company_ids)
        args = (date_from, date_to, company_ids)
        return {
            "companies": self._get_companies(),
            "volume": self._get_volume(*args),
            "previous": self._get_previous(*args),
            "status": self._get_status_counts(*args),
            "categories": self._get_category_counts(*args),
            "response_time": self._get_response_time(*args),
            "top_partners": self._get_top_partners(*args),
            "daily_volume": self._get_daily_volume(*args),
            "actionable": self._get_actionable(company_ids=company_ids),
            "handled_rate": self._get_handled_rate(*args),
            "insights": self._get_insights(*args),
        }

    # ------------------------------------------------------------------
    # Sociétés
    # ------------------------------------------------------------------

    @api.model
    def _societes(self, company_ids):
        """Les sociétés demandées, bornées à celles de l'usager.

        Rien de demandé = aucun filtre (False) : le courrier sans société
        (né avant le champ) reste compté, comme dans la boîte.
        """
        if not company_ids:
            return False
        permises = set(self.env.user.company_ids.ids)
        return [c for c in company_ids if c in permises] or False

    @api.model
    def _get_companies(self):
        """Sociétés offertes au filtre : celles de l'usager qui ont du courrier."""
        self.env["bf.email"].flush_model(["user_id", "company_id"])
        self.env.cr.execute(
            "SELECT DISTINCT company_id FROM bf_email "
            "WHERE user_id = %s AND company_id IS NOT NULL",
            [self.env.uid],
        )
        avec_courrier = {row[0] for row in self.env.cr.fetchall()}
        Compte = self.env["bf.email.account"]
        return [
            {"id": c.id, "name": c.name, "color": Compte._brand_colour_of(c)}
            for c in self.env.user.company_ids
            if c.id in avec_courrier
        ]

    # ------------------------------------------------------------------
    # Navigation : la boîte, ouverte sur un dossier
    # ------------------------------------------------------------------

    @api.model
    def _inbox_folder_action(self, folder, name, company_ids=False):
        """Ouvre la boîte (action cliente) sur ``folder``, et sur la société.

        ``domain`` n'est pas lu par l'action cliente : il est rendu pour que
        « la tuile égale son clic » se prouve en essai sans navigateur. La
        boîte reçoit les sociétés en ``params.company_ids`` et filtre par
        `societe:` : sans elles, la tuile d'une seule société ouvrait aussi
        les lignes des autres.
        """
        Email = self.env["bf.email"]
        societes = self._societes(company_ids)
        domain = Email._inbox_folder_domain(folder)
        params = {"folder": folder}
        if societes:
            domain = domain + [("company_id", "in", societes)]
            params["company_ids"] = societes
        return {
            "type": "ir.actions.client",
            "tag": "bf_email_inbox",
            "name": name,
            "params": params,
            "domain": domain,
        }

    @api.model
    def action_view_unread(self, company_ids=False):
        return self._inbox_folder_action("unread", _("Unread"), company_ids)

    @api.model
    def action_view_inbox_active(self, company_ids=False):
        return self._inbox_folder_action("inbox", _("Inbox"), company_ids)

    @api.model
    def action_view_awaiting_reply(self, company_ids=False):
        return self._inbox_folder_action("to_reply", _("To reply"), company_ids)

    @api.model
    def action_view_followups(self, company_ids=False):
        return self._inbox_folder_action("awaiting", _("Follow-up due"), company_ids)

    @api.model
    def action_view_unrouted_orphans(self, company_ids=False):
        return self._inbox_folder_action("unrouted", _("Unfiled"), company_ids)

    @api.model
    def action_view_clients_waiting(self, company_ids=False):
        return self._inbox_folder_action("clients", _("Clients waiting"), company_ids)

    @api.model
    def action_view_invitations(self):
        """Les invitations reçues à venir, encore provisoires, à l'agenda."""
        return {
            "type": "ir.actions.act_window",
            "name": _("Unanswered invitations"),
            "res_model": "calendar.event",
            "views": [[False, "list"], [False, "form"]],
            "domain": self._invitations_domain(),
        }

    @api.model
    def action_view_received(self, date_from=False, date_to=False, company_ids=False):
        domain = [("direction", "=", "in")] + self._date_domain(
            date_from, date_to, self._societes(company_ids))
        return {
            "type": "ir.actions.act_window",
            "name": _("Received"),
            "res_model": "bf.email",
            "views": [[False, "list"], [False, "form"]],
            "domain": domain,
        }

    @api.model
    def action_view_sent(self, date_from=False, date_to=False, company_ids=False):
        domain = [("direction", "=", "out")] + self._date_domain(
            date_from, date_to, self._societes(company_ids))
        return {
            "type": "ir.actions.act_window",
            "name": _("Sent"),
            "res_model": "bf.email",
            "views": [[False, "list"], [False, "form"]],
            "domain": domain,
        }

    @api.model
    def action_view_sender(self, sender, date_from=False, date_to=False,
                           company_ids=False):
        """Les courriels reçus d'un expéditeur bruyant, dans MA boîte.

        Côté serveur pour porter `user_id` : l'administrateur courriel lit
        toutes les boîtes, un domaine bâti dans le navigateur lui listait
        celles des collègues.
        """
        # Le clic liste ce que la carte compte : la même adresse EXACTE tirée
        # de l'en-tête, le même bruit (`ilike` prenait aussi `jimbob@` pour `bob@`, et `_` est un joker).
        date_clause, params = self._sql_date_clause(
            date_from, date_to, "be", self._societes(company_ids))
        self.env.cr.execute(f"""
            SELECT be.id FROM bf_email be
             WHERE be.active = TRUE AND be.direction = 'in'
               AND (be.is_bulk IS TRUE
                    OR be.category IN ('notification', 'monitoring', 'marketing')
                    OR be.category IS NULL)
               AND {date_clause}
               AND lower(substring(be.email_from from
                       '([A-Za-z0-9._%%+\\-]+@[A-Za-z0-9.\\-]+)')) = %s
        """, params + [(sender or "").lower()])
        domain = [("id", "in", [r[0] for r in self.env.cr.fetchall()])]
        return {
            "type": "ir.actions.act_window",
            "name": sender,
            "res_model": "bf.email",
            "views": [[False, "list"], [False, "form"]],
            "domain": domain,
        }

    @api.model
    def action_view_partner(self, partner_id, date_from=False, date_to=False,
                            company_ids=False):
        """Les courriels d'un contact, dans MA boîte (porte `user_id` : voir
        `action_view_sender`)."""
        domain = [("partner_id", "=", partner_id)] + self._date_domain(
            date_from, date_to, self._societes(company_ids))
        return {
            "type": "ir.actions.act_window",
            "name": _("Emails"),
            "res_model": "bf.email",
            "views": [[False, "list"], [False, "form"]],
            "domain": domain,
        }

    @api.model
    def action_view_by_category(self, category, date_from=False, date_to=False,
                                company_ids=False, direction=False):
        labels = {
            "client": _("Client emails"),
            "internal": _("Internal emails"),
            "vendor": _("Vendor emails"),
            "notification": _("Notification emails"),
            "monitoring": _("Monitoring emails"),
            "marketing": _("Marketing emails"),
            "uncategorized": _("Uncategorized emails"),
        }
        domain = self._date_domain(date_from, date_to, self._societes(company_ids))
        if category == "uncategorized":
            domain.append(("category", "=", False))
        else:
            domain.append(("category", "=", category))
        # « Sans catégorie » de la carte Classement compte les REÇUS.
        if direction in ("in", "out"):
            domain.append(("direction", "=", direction))
        return {
            "type": "ir.actions.act_window",
            "name": labels.get(category, category),
            "res_model": "bf.email",
            "views": [[False, "list"], [False, "form"]],
            "domain": domain,
        }

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    @api.model
    def _date_domain(self, date_from, date_to, company_ids=False):
        """Build ORM domain clauses for a date range.

        Always carries a ``user_id`` leaf so ORM-based KPIs stay pinned to
        the current user even for group_email_admin members (whose read-all
        ir.rule would otherwise blend everyone into the dashboard, while
        the raw-SQL KPIs stay per-user — inconsistent numbers).
        """
        domain = [("user_id", "=", self.env.uid)]
        if date_from:
            domain.append(("date", ">=", date_from))
        if date_to:
            domain.append(("date", "<=", date_to + " 23:59:59"))
        if company_ids:
            domain.append(("company_id", "in", company_ids))
        return domain

    @api.model
    def _sql_date_clause(self, date_from, date_to, table_alias="be", company_ids=False):
        """Build SQL WHERE clause and params for a date range.

        Always appends a ``{alias}.user_id = %s`` filter scoped to the
        current user so direct-SQL aggregates respect per-user isolation
        (record rules don't apply to raw cr.execute calls).
        """
        if not table_alias.isidentifier():
            raise ValueError("Invalid table alias")
        # Le SQL brut ne voit pas les écritures encore en attente dans l'ORM
        # (vu en essai : une médiane calculée sur zéro réponse).
        self.env["bf.email"].flush_model()
        clauses = []
        params = []
        if date_from:
            clauses.append(f"{table_alias}.date >= %s")
            params.append(date_from)
        if date_to:
            clauses.append(f"{table_alias}.date <= %s")
            params.append(date_to + " 23:59:59")
        if company_ids:
            clauses.append(f"{table_alias}.company_id IN %s")
            params.append(tuple(company_ids))
        clauses.append(f"{table_alias}.user_id = %s")
        params.append(self.env.uid)
        return (" AND ".join(clauses), params)

    @api.model
    def _get_volume(self, date_from=False, date_to=False, company_ids=False):
        """Email counts for the selected period."""
        BfEmail = self.env["bf.email"]
        dd = self._date_domain(date_from, date_to, company_ids)
        return {
            "received": BfEmail.search_count([("direction", "=", "in")] + dd),
            "sent": BfEmail.search_count([("direction", "=", "out")] + dd),
            "total": BfEmail.search_count(dd),
        }

    @api.model
    def _periode_precedente(self, date_from, date_to):
        """La période de même longueur juste avant, ou (False, False)."""
        if not (date_from and date_to):
            return False, False
        debut = fields.Date.from_string(date_from)
        fin = fields.Date.from_string(date_to)
        longueur = (fin - debut).days + 1
        if longueur <= 0:
            return False, False
        return (str(debut - timedelta(days=longueur)),
                str(debut - timedelta(days=1)))

    @api.model
    def _get_previous(self, date_from=False, date_to=False, company_ids=False):
        """Les mêmes chiffres sur la période précédente, pour les écarts."""
        avant_de, avant_a = self._periode_precedente(date_from, date_to)
        if not avant_de:
            return False
        return {
            "date_from": avant_de,
            "date_to": avant_a,
            "volume": self._get_volume(avant_de, avant_a, company_ids),
            "response_time": self._get_response_time(avant_de, avant_a, company_ids),
        }

    @api.model
    def _get_status_counts(self, date_from=False, date_to=False, company_ids=False):
        """Count by status. ``handled`` mirrors the legacy ``archived`` slot
        (rows traited via the new is_handled boolean)."""
        BfEmail = self.env["bf.email"]
        dd = self._date_domain(date_from, date_to, company_ids)
        return {
            "new": BfEmail.search_count([("status", "=", "new")] + dd),
            "read": BfEmail.search_count([("status", "=", "read")] + dd),
            "replied": BfEmail.search_count([("status", "=", "replied")] + dd),
            "handled": BfEmail.search_count([("is_handled", "=", True)] + dd),
        }

    @api.model
    def _get_actionable(self, date_from=False, date_to=False, company_ids=False):
        """Les tuiles du haut : ce qui est à faire MAINTENANT.

        ⚠️ Pas de période : « à faire » ne se borne pas à « reçu ce mois-ci ».
        Un courriel de client d'octobre qui attend encore est le PREMIER à
        montrer. ``date_from``/``date_to`` restent acceptés (appelants
        existants) et sont ignorés.

        Chaque chiffre compte le domaine d'un dossier de la boîte, le même
        que son clic ouvre (`_inbox_folder_action`).
        """
        Email = self.env["bf.email"]
        societes = self._societes(company_ids)
        societe = [("company_id", "in", societes)] if societes else []
        # UNE lecture des définitions : `_inbox_folder_domain` les relit à
        # chaque appel, et « attend ma réponse » est une requête coûteuse.
        # Même portée que `_inbox_folder_domain` (usager d'abord).
        defs = {d["key"]: d["domain"] for d in Email._inbox_folder_defs()}

        def domaine(folder):
            return [("user_id", "=", self.env.uid)] + defs[folder] + societe

        def compte(folder):
            return Email.search_count(domaine(folder))

        # Le plus vieux sans charger les corps de toute la liste.
        plus_vieux_ligne = Email.search_fetch(
            domaine("to_reply"), ["date"], order="date asc", limit=1)
        plus_vieux = False
        if plus_vieux_ligne and plus_vieux_ligne.date:
            attente = fields.Datetime.now() - plus_vieux_ligne.date
            plus_vieux = round(attente.total_seconds() / 3600, 1)
        return {
            "inbox_active": compte("inbox"),
            "awaiting_reply": compte("to_reply"),
            "awaiting_oldest_hours": plus_vieux,
            "followups": compte("awaiting"),
            "clients_waiting": compte("clients"),
            "unrouted_orphans": compte("unrouted"),
            "invitations": self.env["calendar.event"].search_count(
                self._invitations_domain()),
        }

    @api.model
    def _invitations_domain(self):
        """Invitations REÇUES à venir que je n'ai pas encore confirmées.

        Une invitation reçue naît provisoire, « libre », avec l'UID iMIP de
        l'organisateur (`bf.email._imip_create_vals`). Elle cesse d'attendre
        quand je la passe confirmée (ou occupée), ou qu'elle est passée.
        """
        Event = self.env["calendar.event"]
        domain = [
            ("user_id", "=", self.env.uid),
            ("x_imip_uid", "!=", False),
            ("start", ">=", fields.Datetime.now()),
        ]
        if "bf_event_status" in Event._fields:
            domain.append(("bf_event_status", "=", "tentative"))
        else:
            domain.append(("show_as", "=", "free"))
        return domain

    @api.model
    def _get_handled_rate(self, date_from=False, date_to=False, company_ids=False):
        """Handled / total ratio for the selected period."""
        BfEmail = self.env["bf.email"]
        dd = self._date_domain(date_from, date_to, company_ids)
        total = BfEmail.search_count(dd)
        if not total:
            return {"total": 0, "handled": 0, "rate": 0}
        handled = BfEmail.search_count([("is_handled", "=", True)] + dd)
        return {
            "total": total,
            "handled": handled,
            "rate": round(100.0 * handled / total, 1),
        }

    @api.model
    def _get_category_counts(self, date_from=False, date_to=False, company_ids=False):
        """Count by category (active emails only)."""
        date_clause, params = self._sql_date_clause(
            date_from, date_to, company_ids=company_ids)
        self.env.cr.execute(f"""
            SELECT
                COALESCE(category, 'uncategorized') AS category,
                COUNT(*) AS cnt
            FROM bf_email be
            WHERE be.active = TRUE AND {date_clause}
            GROUP BY category
            ORDER BY cnt DESC
        """, params)
        return {
            row["category"]: row["cnt"]
            for row in self.env.cr.dictfetchall()
        }

    @api.model
    def _get_response_time(self, date_from=False, date_to=False, company_ids=False):
        """Temps de réponse : médiane et 90e centile, clients à part.

        Sur une boîte réelle, la moyenne d'avant valait près de dix fois la
        médiane : quelques réponses tardives
        suffisaient à la tirer. La médiane dit le cas ordinaire, le 90e
        centile la queue. « Clients » se lit sur le message D'ORIGINE : la
        catégorie d'un envoi est presque toujours « interne ».
        """
        date_clause, params = self._sql_date_clause(
            date_from, date_to, company_ids=company_ids)
        # La catégorie de l'origine en sous-requête et non en jointure : la
        # contrainte d'unicité porte aussi la société, une jointure pourrait
        # doubler une réponse.
        self.env.cr.execute(f"""
            WITH r AS (
                SELECT be.response_time_hours AS h,
                       (SELECT o.category FROM bf_email o
                         WHERE o.message_id_header = be.in_reply_to
                           AND o.user_id = be.user_id
                         LIMIT 1) AS cat_origine
                  FROM bf_email be
                 WHERE be.response_time_hours > 0
                   AND be.active = TRUE
                   AND {date_clause}
            )
            SELECT
                percentile_cont(0.5) WITHIN GROUP (ORDER BY h) AS med,
                percentile_cont(0.9) WITHIN GROUP (ORDER BY h) AS p90,
                AVG(h) AS moy,
                COUNT(*) AS n,
                percentile_cont(0.5) WITHIN GROUP (ORDER BY h)
                    FILTER (WHERE cat_origine = 'client') AS med_client,
                COUNT(*) FILTER (WHERE cat_origine = 'client') AS n_client
              FROM r
        """, params)
        row = self.env.cr.dictfetchone()

        def arrondi(valeur):
            return round(float(valeur or 0), 1)

        return {
            "median_hours": arrondi(row["med"]),
            "p90_hours": arrondi(row["p90"]),
            "avg_hours": arrondi(row["moy"]),
            "sample_count": row["n"] or 0,
            "client_median_hours": arrondi(row["med_client"]),
            "client_sample_count": row["n_client"] or 0,
        }

    @api.model
    def _get_top_partners(self, date_from=False, date_to=False, company_ids=False,
                          limit=10):
        """Top partners by email volume."""
        date_clause, params = self._sql_date_clause(
            date_from, date_to, company_ids=company_ids)
        params.append(limit)
        self.env.cr.execute(f"""
            SELECT
                rp.id AS partner_id,
                rp.name AS partner_name,
                COUNT(*) AS email_count,
                COUNT(*) FILTER (WHERE be.direction = 'in') AS received,
                COUNT(*) FILTER (WHERE be.direction = 'out') AS sent
            FROM bf_email be
            JOIN res_partner rp ON rp.id = be.partner_id
            WHERE be.active = TRUE
              AND {date_clause}
            GROUP BY rp.id, rp.name
            ORDER BY email_count DESC
            LIMIT %s
        """, params)
        return self.env.cr.dictfetchall()

    @api.model
    def _get_daily_volume(self, date_from=False, date_to=False, company_ids=False):
        """Daily email volume for the selected range (capped at 366 days).

        When neither bound is provided (preset 'Tout'), derive the range
        from the actual data — ``min(date)`` of bf.email rows to today.
        Falls back to last 14 days only if the table is empty.
        """
        if date_from and date_to:
            start = date_from
            end = date_to
        else:
            end = str(fields.Date.today())
            self.env.cr.execute(
                "SELECT MIN(date)::date FROM bf_email WHERE active = TRUE AND user_id = %s",
                [self.env.uid],
            )
            row = self.env.cr.fetchone()
            min_date = row[0] if row and row[0] else None
            if min_date:
                start = str(min_date)
            else:
                start = str(fields.Date.today() - timedelta(days=14))
        # Cap range to prevent DoS via unbounded generate_series
        max_days = 366
        start_dt = datetime.strptime(start, "%Y-%m-%d")
        end_dt = datetime.strptime(end, "%Y-%m-%d")
        if (end_dt - start_dt).days > max_days:
            start = str((end_dt - timedelta(days=max_days)).date())

        societe_sql = ""
        params = [start, end, self.env.uid]
        if company_ids:
            societe_sql = "AND be.company_id IN %s"
            params.append(tuple(company_ids))
        self.env.cr.execute(f"""
            SELECT
                d::date AS day,
                COUNT(*) FILTER (WHERE be.direction = 'in') AS received,
                COUNT(*) FILTER (WHERE be.direction = 'out') AS sent
            FROM generate_series(
                %s::date,
                %s::date,
                '1 day'
            ) AS d
            LEFT JOIN bf_email be
                ON be.date::date = d::date
                AND be.active = TRUE
                AND be.user_id = %s
                {societe_sql}
            GROUP BY d::date
            ORDER BY d::date
        """, params)
        rows = self.env.cr.dictfetchall()
        return [
            {
                "day": str(r["day"]),
                "received": r["received"] or 0,
                "sent": r["sent"] or 0,
            }
            for r in rows
        ]

    # ------------------------------------------------------------------
    # Indicateurs
    # ------------------------------------------------------------------

    @api.model
    def _get_insights(self, date_from=False, date_to=False, company_ids=False):
        date_clause, params = self._sql_date_clause(
            date_from, date_to, company_ids=company_ids)
        self.env.cr.execute(f"""
            SELECT
                COUNT(*) AS recus,
                COUNT(*) FILTER (
                    WHERE be.is_bulk IS TRUE
                       OR be.category IN ('notification', 'monitoring', 'marketing')) AS bruit,
                COUNT(*) FILTER (WHERE be.res_model IS NOT NULL) AS ranges,
                COUNT(*) FILTER (WHERE be.category IS NULL) AS sans_categorie,
                COUNT(*) FILTER (
                    WHERE be.is_handled IS TRUE
                      AND be.handled_at IS NOT NULL
                      AND be.handled_at - be.create_date > interval '2 minutes'
                      AND (be.is_bulk IS TRUE
                           OR be.category IN ('notification', 'monitoring', 'marketing')
                           OR be.category IS NULL)
                ) AS bruit_traite_a_la_main
            FROM bf_email be
            WHERE be.active = TRUE AND be.direction = 'in' AND {date_clause}
        """, params)
        totaux = self.env.cr.dictfetchone()

        self.env.cr.execute(f"""
            SELECT lower(substring(be.email_from from
                       '([A-Za-z0-9._%%+\\-]+@[A-Za-z0-9.\\-]+)')) AS sender,
                   COUNT(*) AS n,
                   COUNT(*) FILTER (WHERE be.status = 'new') AS jamais_lus
            FROM bf_email be
            WHERE be.active = TRUE AND be.direction = 'in'
              AND (be.is_bulk IS TRUE
                   OR be.category IN ('notification', 'monitoring', 'marketing')
                   OR be.category IS NULL)
              AND be.email_from ~ '@'
              AND {date_clause}
            GROUP BY 1
            HAVING lower(substring(be.email_from from
                       '([A-Za-z0-9._%%+\\-]+@[A-Za-z0-9.\\-]+)')) IS NOT NULL
            ORDER BY n DESC
            LIMIT 5
        """, params)
        bruyants = self.env.cr.dictfetchall()

        def part(n):
            recus = totaux["recus"] or 0
            return round(100.0 * (n or 0) / recus, 1) if recus else 0

        return {
            "received": totaux["recus"] or 0,
            "noise_rate": part(totaux["bruit"]),
            "routed_rate": part(totaux["ranges"]),
            "uncategorized": totaux["sans_categorie"] or 0,
            "uncategorized_rate": part(totaux["sans_categorie"]),
            "noise_handled_by_hand": totaux["bruit_traite_a_la_main"] or 0,
            "noisy_senders": bruyants,
            "silent_clients": self._get_silent_clients(company_ids),
        }

    @api.model
    def _get_silent_clients(self, company_ids=False, limit=5):
        """Clients actifs qui nous écrivaient et se sont tus.

        Actif = partenaire commercial d'un projet actif ou d'une opportunité
        ouverte (`bf.email._bf_partenaires_actifs`). Indépendant de la
        période choisie : « depuis 30 jours », c'est maintenant.
        """
        actifs = self.env["bf.email"]._bf_partenaires_actifs()
        if not actifs:
            return []
        self.env["bf.email"].flush_model()
        societe_sql = ""
        params = [self.env.uid, SILENCE_AVANT_JOURS + SILENCE_JOURS, tuple(actifs)]
        if company_ids:
            societe_sql = "AND be.company_id IN %s"
            params.append(tuple(company_ids))
        params += [SILENCE_JOURS, limit]
        self.env.cr.execute(f"""
            SELECT rp.commercial_partner_id AS partner_id,
                   MAX(be.date) AS dernier,
                   COUNT(*) AS n
              FROM bf_email be
              JOIN res_partner rp ON rp.id = be.partner_id
             WHERE be.user_id = %s
               AND be.active = TRUE
               -- Ce qu'ILS écrivent : une relance de notre part sans réponse
               -- ne fait pas d'un client un client qui parle.
               AND be.direction = 'in'
               AND be.date > (now() at time zone 'UTC') - (%s || ' days')::interval
               AND rp.commercial_partner_id IN %s
               {societe_sql}
             GROUP BY rp.commercial_partner_id
            HAVING MAX(be.date) < (now() at time zone 'UTC') - (%s || ' days')::interval
             ORDER BY n DESC
             LIMIT %s
        """, params)
        rows = self.env.cr.dictfetchall()
        # sudo : le partenaire est tiré du courrier de l'usager lui-même; lu sous
        # ses droits, celui d'une société hors de son contexte ferait tomber
        # tout le tableau de bord sur une AccessError.
        noms = {p.id: p.display_name for p in
                self.env["res.partner"].sudo().browse([r["partner_id"] for r in rows])}
        return [
            {"partner_id": r["partner_id"], "name": noms.get(r["partner_id"], ""),
             "last": fields.Datetime.to_string(r["dernier"]), "count": r["n"]}
            for r in rows
        ]
