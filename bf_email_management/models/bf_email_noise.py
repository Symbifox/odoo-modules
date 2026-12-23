"""Le bruit : un courriel qu'on ne lit pas vraiment, gardé pour une revue.

La demande : marquer un courriel « je ne le lis pas vraiment, c'est du
bruit », en faire une liste, et revoir cette liste une fois par semaine.

Sur une boîte réelle, près de la moitié des courriels reçus en une semaine
sont traités sans avoir été ouverts. Le geste « Traité » les sort de la boîte
et n'en garde aucune trace : la semaine suivante, les mêmes reviennent. La
sourdine vise un FIL, pas un expéditeur ; le panneau des abonnements ne voit
que ce qui porte `List-Unsubscribe`, une petite partie du lot. Et le premier
bruit traité sans lecture, ce sont souvent les avis de l'instance elle-même.

Ce qui a été retenu :

- le bouton marque CE courriel et le sort de la boîte, comme « Traité » ;
  « Remettre en boîte » défait le marquage ;
- la revue regroupe par expéditeur : Garder, Créer une règle, À retravailler
  (une tâche avec des liens vers trois exemples), puis « Revue faite », qui
  remet la liste à zéro sans rien effacer ;
- une activité « Revoir le bruit » le lundi, seulement si la liste n'est pas
  vide.

⚠️ Deux horodatages et pas de booléen. Un booléen neuf vaut NULL dans les lignes
anciennes, et le SQL écrit à la main du téléphone lit `= false` autrement que
l'ORM. Une date nulle
dit « jamais marqué » sans ambiguïté, et la revue garde QUAND chaque courriel
est entré dans la liste et quand il en est sorti.
"""
import logging
from datetime import datetime, time, timedelta

import pytz
from markupsafe import Markup, escape

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

# La même normalisation que le panneau des abonnements : une adresse se
# regroupe pareil des deux côtés, sinon « Garder » ne retrouverait pas ce que
# la liste a montré.
ADRESSE_SQL = "lower(substring(email_from from '[^<> ]+@[^<> ]+'))"
EXEMPLES = 3
MAX_EXPEDITEURS = 200
# Projet où « À retravailler » dépose sa tâche. Sans lui, le geste n'est pas
# offert : un projet deviné serait souvent le mauvais.
PARAM_PROJET = "bf_email.noise_rework_project_id"
# « Bruit » servi au téléphone. 1 : `/noise`, le filtre `noise` de `/threads` et
# `counts.noise`. Absent (0) d'une instance plus ancienne : l'appli n'offre rien.
NOISE_API = 1
# Heure locale à partir de laquelle l'activité du lundi peut naître.
HEURE_DU_RAPPEL = 6


class BfEmailNoise(models.Model):
    _inherit = "bf.email"

    noise_marked_at = fields.Datetime(
        string="Marked as noise on",
        index=True,
        readonly=True,
        copy=False,
        help="Set by the \"Noise\" button. The email waits for the weekly "
             "review as long as \"Noise reviewed on\" is empty.",
    )
    noise_reviewed_at = fields.Datetime(
        string="Noise reviewed on",
        readonly=True,
        copy=False,
        help="Set by \"Review done\": the email leaves the noise list and "
             "stays in \"All emails\".",
    )

    @api.model
    def _noise_domain(self):
        """Ce que « dans la liste du bruit » veut dire, sans la portée usager."""
        return [("noise_marked_at", "!=", False),
                ("noise_reviewed_at", "=", False)]

    def _is_noise_pending(self):
        self.ensure_one()
        return bool(self.noise_marked_at and not self.noise_reviewed_at)

    # ------------------------------------------------------------------
    # Le geste
    # ------------------------------------------------------------------
    def action_mark_noise(self):
        """Marque comme bruit et sort de la boîte, comme « Traité ».

        Un envoi n'est pas du bruit qu'on reçoit : il est écarté, et si la
        sélection n'en contient que, on le dit plutôt que de ne rien faire.
        """
        recus = self._noise_stamp()
        # Un report qui se réveillerait ramènerait en boîte un courriel qu'on
        # vient de dire ne pas vouloir lire.
        reportes = recus.filtered(lambda r: r.is_handled and r.snoozed_until)
        if reportes:
            reportes.write({"snoozed_until": False})
        a_sortir = recus.filtered(lambda r: not r.is_handled)
        if a_sortir:
            a_sortir.action_archive()
        return False

    def _noise_stamp(self):
        """Pose le marquage sur les reçus de ces lignes ; refuse s'il n'y en a pas."""
        recus = self.filtered(lambda r: r.direction == "in")
        if not recus:
            raise UserError(_(
                "\"Noise\" applies to a received email: a sent one cannot "
                "go on the noise list."))
        recus.write({
            "noise_marked_at": fields.Datetime.now(),
            "noise_reviewed_at": False,
        })
        return recus

    def action_undo_noise(self):
        """Défait « Bruit », ligne par ligne.

        Ce que le geste a rangé (traité dans la même seconde ou après le
        marquage) revient en boîte, marquage compris ; une ligne déjà traitée
        avant ne perd que son marquage. Le choix se fait ici et non dans le
        navigateur : une liste de dossiers en dur y oubliait les boîtes par
        compte, où Z laissait le courriel traité en disant « Action annulée ».
        """
        ranges = self.filtered(
            lambda r: r._is_noise_pending() and r.is_handled and r.handled_at
            and r.handled_at >= r.noise_marked_at)
        if ranges:
            ranges.action_unhandle()
        (self - ranges).action_unmark_noise()
        return False

    def action_unmark_noise(self):
        """Ce n'est pas du bruit : retire de la liste, sans remettre en boîte."""
        self.filtered(lambda r: r._is_noise_pending()).write(
            {"noise_marked_at": False})
        return False

    def action_unhandle(self):
        # « Remettre en boîte » défait le bruit. Un
        # courriel déjà revu garde sa trace : la revue a eu lieu.
        en_attente = self.filtered(lambda r: r._is_noise_pending())
        en_attente.write({"noise_marked_at": False})
        res = super().action_unhandle()
        for user in en_attente.mapped("user_id"):
            self.env["bf.email.noise.review"]._close_if_empty(user)
        return res

    # ------------------------------------------------------------------
    # La boîte web
    # ------------------------------------------------------------------
    @api.model
    def inbox_run_action(self, action, email_ids):
        # Hors de la liste blanche `_INBOX_ACTIONS` : ces deux noms sont
        # tranchés ici, avant elle, et rien d'autre ne passe par ce chemin.
        if action in ("noise", "unnoise", "noise_undo"):
            if isinstance(email_ids, int):
                email_ids = [email_ids]
            records = self.browse([int(i) for i in email_ids or []]).exists()
            if not records:
                raise UserError(_("No email selected."))
            if action == "noise":
                # Comme « Traité » depuis la boîte web, l'écriture
                # IMAP part au cron et ne retient pas la réponse.
                return records.with_context(
                    bf_email_defer_writeback=True).action_mark_noise()
            if action == "noise_undo":
                return records.action_undo_noise()
            return records.action_unmark_noise()
        return super().inbox_run_action(action, email_ids)

    def _inbox_row(self, with_thread=False):
        row = super()._inbox_row(with_thread=with_thread)
        row["is_noise"] = self._is_noise_pending()
        return row

    @api.model
    def _inbox_folder_defs(self):
        defs = super()._inbox_folder_defs()
        dossier = {
            "key": "noise", "label": _("Noise"),
            "icon": "fa-volume-off", "parent": False,
            "domain": self._noise_domain(),
            "unread": False,
        }
        # Sous la sourdine, sa voisine : deux façons de dire « pas pour moi ».
        at = next((i + 1 for i, d in enumerate(defs) if d["key"] == "muted"),
                  len(defs))
        defs[at:at] = [dossier]
        return defs

    # ------------------------------------------------------------------
    # La revue
    # ------------------------------------------------------------------
    @api.model
    def _noise_rework_project(self):
        brut = self.env["ir.config_parameter"].sudo().get_param(PARAM_PROJET)
        try:
            projet_id = int(brut or 0)
        except ValueError:
            return self.env["project.project"]
        if not projet_id:
            return self.env["project.project"]
        projet = self.env["project.project"].browse(projet_id).exists()
        # L'usager doit pouvoir y créer une tâche : une tâche qu'on ne peut
        # pas créer ne doit pas avoir de bouton (un usager sans droit sur
        # Projet levait une AccessError au clic).
        # `has_access("create")` sur project.task ne suffit pas : l'ACL passe
        # pour un simple usager interne et c'est la règle d'enregistrement qui
        # refuse, à la création seulement.
        if (not projet or not projet.active or not projet.has_access("read")
                or not self.env.user.has_group("project.group_project_user")):
            return self.env["project.project"]
        return projet

    @api.model
    def _noise_ids_for(self, address):
        """Les lignes en attente de revue de cet expéditeur, pour l'usager."""
        address = (address or "").strip().lower()
        if not address:
            raise UserError(_("Missing sender."))
        self.env.flush_all()
        self.env.cr.execute(
            f"""
            SELECT id FROM bf_email
             WHERE user_id = %s
               AND active
               AND noise_marked_at IS NOT NULL
               AND noise_reviewed_at IS NULL
               AND {ADRESSE_SQL} = %s
             ORDER BY noise_marked_at DESC, id DESC
            """,
            [self.env.uid, address],
        )
        lignes = self.browse([r[0] for r in self.env.cr.fetchall()]).exists()
        # Le SQL a borné à l'usager ; la lecture passe quand même par ses
        # droits, règles comprises.
        lignes.check_access("read")
        return lignes

    @api.model
    def inbox_noise_review(self):
        """La liste du bruit, par expéditeur, du plus marqué au moins marqué."""
        self.env.flush_all()
        self.env.cr.execute(
            f"""
            WITH bruit AS (
                SELECT {ADRESSE_SQL} AS adresse, id, noise_marked_at
                  FROM bf_email
                 WHERE user_id = %(uid)s
                   AND active
                   AND noise_marked_at IS NOT NULL
                   AND noise_reviewed_at IS NULL
            ), parexp AS (
                SELECT adresse, COUNT(*) AS marques,
                       MAX(noise_marked_at) AS dernier,
                       (array_agg(id ORDER BY noise_marked_at DESC, id DESC))[1:%(ex)s]
                           AS exemples
                  FROM bruit
                 GROUP BY adresse
            ), recus AS (
                SELECT {ADRESSE_SQL} AS adresse, COUNT(*) AS recus
                  FROM bf_email
                 WHERE user_id = %(uid)s
                   AND direction = 'in'
                   AND date > now() - interval '30 days'
                   AND {ADRESSE_SQL} IN (SELECT adresse FROM parexp)
                 GROUP BY 1
            )
            SELECT p.adresse, p.marques, p.dernier, p.exemples,
                   COALESCE(r.recus, 0) AS recus
              FROM parexp p
              LEFT JOIN recus r ON r.adresse IS NOT DISTINCT FROM p.adresse
             ORDER BY p.marques DESC, p.dernier DESC
             LIMIT %(max)s
            """,
            {"uid": self.env.uid, "ex": EXEMPLES, "max": MAX_EXPEDITEURS},
        )
        lignes = self.env.cr.dictfetchall()
        ids = [i for ligne in lignes for i in (ligne["exemples"] or [])]
        exemples = {r.id: r for r in self.browse(ids).exists()}
        tz = pytz.timezone(self.env.user.tz or "UTC")
        expediteurs = []
        for ligne in lignes:
            vus = [exemples[i] for i in ligne["exemples"] or [] if i in exemples]
            if not vus:
                continue
            expediteurs.append({
                "address": ligne["adresse"] or "",
                "name": self._inbox_display_name(vus[0].email_from or ""),
                "marked": ligne["marques"],
                "received_30d": ligne["recus"],
                "examples": [{
                    "id": r.id,
                    "subject": r.subject or _("(No subject)"),
                    "date": r.date and pytz.utc.localize(r.date).astimezone(tz)
                    .strftime("%Y-%m-%d %H:%M") or "",
                    "opened": r.status != "new",
                } for r in vus],
            })
        return {
            "senders": expediteurs,
            "total": sum(s["marked"] for s in expediteurs),
            "rework_available": bool(self._noise_rework_project()),
        }

    @api.model
    def inbox_noise_keep(self, address):
        """« Garder » : ce n'est pas du bruit, l'expéditeur quitte la liste."""
        lignes = self._noise_ids_for(address)
        lignes.action_unmark_noise()
        self.env["bf.email.noise.review"]._close_if_empty(self.env.user)
        return len(lignes)

    @api.model
    def inbox_noise_rule(self, address):
        """« Créer une règle » sur le dernier courriel marqué de l'expéditeur."""
        lignes = self._noise_ids_for(address)
        if not lignes:
            raise UserError(_("Nothing left from this sender in the list."))
        action = lignes[0].action_create_rule_here()
        action.setdefault("views", [[False, "form"]])
        return action

    @api.model
    def inbox_noise_rework(self, address):
        """« À retravailler » : une tâche avec des liens vers trois exemples.

        Idempotent : une tâche ouverte du même nom dans le projet est rendue
        au lieu d'en créer une deuxième, parce qu'un double clic pendant la
        revue en ferait deux.
        """
        projet = self._noise_rework_project()
        if not projet:
            raise UserError(_(
                "No project is set for emails to rework (parameter %s).", PARAM_PROJET))
        lignes = self._noise_ids_for(address)
        if not lignes:
            raise UserError(_("Nothing left from this sender in the list."))
        address = address.strip().lower()
        # Traduit dans la langue de la SOCIÉTÉ du projet, jamais de l'usager :
        # traduit par usager, le même expéditeur ferait une tâche par langue,
        # et l'idempotence se lit au nom.
        langue = (projet.company_id or self.env.company).partner_id.lang
        actives = [code for code, _nom in self.env["res.lang"].get_installed()]
        # Langue de partenaire désactivée depuis : env.lang lèverait.
        if langue not in actives:
            langue = self.env.lang
        nom = self.with_context(lang=langue or self.env.lang).env._(
            "Noise to rework: %s", address)
        # Une tâche ouverte AVANT le passage à la source anglaise porte le nom
        # français d'alors, littéral : retrouvée aussi par une société en
        # anglais SEUL.
        noms = {nom, "Bruit à retravailler : %s" % address}
        Task = self.env["project.task"]
        tache = Task.search([
            ("project_id", "=", projet.id),
            ("name", "in", sorted(noms)),
            ("state", "not in", ("1_done", "1_canceled")),
        ], limit=1)
        if not tache:
            items = Markup("").join(
                Markup('<li><a href="/odoo/bf.email/%s">%s</a> (%s)</li>') % (
                    r.id, r.subject or _("(No subject)"),
                    fields.Date.to_string(r.date) if r.date else "")
                for r in lignes[:EXEMPLES])
            description = (
                Markup("<p>%s</p><ul>%s</ul><p>%s</p>") % (
                    _("%(n)s emails from %(adresse)s marked as noise, "
                      "awaiting review. Examples:",
                      n=len(lignes), adresse=address),
                    items,
                    _("To review: the format, frequency and usefulness of "
                      "these emails. Born from the noise review."),
                ))
            tache = Task.create({
                "name": nom,
                "project_id": projet.id,
                "user_ids": [(4, self.env.uid)],
                "description": description,
            })
        return {
            "task_id": tache.id,
            "task_name": tache.display_name,
            "url": f"/odoo/project.task/{tache.id}",
        }

    @api.model
    def inbox_noise_review_done(self):
        """« Revue faite » : la liste repart à zéro ; rien n'est effacé."""
        # `active_test=False` : une ligne marquée puis jetée (corbeille,
        # pourriel) quitte la liste avec les autres, sinon sa trace traînerait
        # jusqu'à une remise en boîte.
        lignes = self.with_context(active_test=False).search(
            [("user_id", "=", self.env.uid)] + self._noise_domain())
        if lignes:
            lignes.write({"noise_reviewed_at": fields.Datetime.now()})
        self.env["bf.email.noise.review"]._close_open(self.env.user)
        return len(lignes)

    # ------------------------------------------------------------------
    # Le téléphone
    # ------------------------------------------------------------------
    @api.model
    def mobile_mark_noise(self, email_ids, grouped=True):
        """« Bruit » depuis Symbifox Mobile : même geste que la boîte web.

        🔴 En vue par conversation, l'appli n'envoie que le dernier message de
        la ligne : marquer lui seul laissait le fil revenir avec le message
        précédent, le défaut déjà corrigé pour « Archiver ». Le fil est
        donc élargi de la même façon (`_mobile_fil_a_ranger`). Ses reçus vont
        dans la liste du bruit ; tout ce qui tenait la ligne en boîte (notre
        copie « Sent » comprise) sort par UN seul `action_archive`, pour que
        « Annuler » (`/handle` à faux, `_mobile_fil_a_restaurer`) relise la
        même seconde de rangement et défasse aussi le marquage.
        """
        records = self._mobile_browse(email_ids)
        etendus = (records._mobile_fil_a_ranger() - records
                   if grouped else self.browse())
        tous = records | etendus
        tous._noise_stamp()
        a_sortir = tous.filtered(lambda r: not r.is_handled)
        if a_sortir:
            a_sortir.with_context(with_undo_redirect=False).action_archive()
        records._mobile_effacer_avis(etendus)
        return self._mobile_counts(grouped=grouped)

    @api.model
    def mobile_unmark_noise(self, email_ids, grouped=True):
        """« Pas du bruit » depuis le téléphone : quitte la liste, reste traité."""
        self._mobile_browse(email_ids).action_unmark_noise()
        return self._mobile_counts(grouped=grouped)

    @api.model
    def get_mobile_config(self):
        config = super().get_mobile_config()
        # Voir NOISE_API.
        config["noise_api"] = NOISE_API
        return config

    @api.model
    def _mobile_filter_sql(self, name):
        if name == "noise":
            return ("noise_marked_at IS NOT NULL AND noise_reviewed_at IS NULL", [])
        return super()._mobile_filter_sql(name)

    @api.model
    def _mobile_counts(self, grouped=True):
        counts = super()._mobile_counts(grouped=grouped)
        # Un compte de plus, à plat : la liste du bruit se revoit courriel par
        # courriel, et ses sections par boîte n'ont pas lieu d'être.
        where, params = self._mobile_filter_sql("noise")
        self.env.cr.execute(
            "SELECT COUNT(*) FROM bf_email WHERE user_id = %%s AND active = true "
            "AND %s" % where, [self.env.uid] + list(params))
        counts["noise"] = self.env.cr.fetchone()[0]
        return counts


class BfEmailNoiseReview(models.Model):
    """Une revue hebdomadaire du bruit : le support de l'activité du lundi.

    Une activité doit vivre sur une fiche. Celle-ci ouvre la revue d'un bouton,
    et l'historique des revues tient dans la liste des fiches.
    """
    _name = "bf.email.noise.review"
    _description = "Noise review"
    # `mail.thread` aussi : la création d'une activité abonne son destinataire
    # à la fiche (`message_subscribe`).
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "date desc, id desc"
    _rec_name = "date"

    user_id = fields.Many2one(
        "res.users", string="Owner", required=True, index=True,
        ondelete="cascade", default=lambda self: self.env.user)
    date = fields.Date(string="Week of", required=True, index=True)
    marked_count = fields.Integer(
        string="Emails in the list when opened", readonly=True)
    done_at = fields.Datetime(string="Review done on", readonly=True)

    _sql_constraints = [
        ("bf_email_noise_review_uniq", "unique(user_id, date)",
         "Only one noise review per week."),
    ]

    @api.depends("date")
    def _compute_display_name(self):
        for rec in self:
            rec.display_name = _("Noise review of %s", rec.date or "")

    def action_open_review(self):
        self.ensure_one()
        return {
            "type": "ir.actions.client",
            "tag": "bf_email_inbox",
            "params": {"noise_review": True},
        }

    @api.model
    def _close_open(self, user):
        """Ferme la revue ouverte de l'usager et son activité."""
        ouvertes = self.sudo().search([
            ("user_id", "=", user.id), ("done_at", "=", False)])
        if not ouvertes:
            return
        activites = ouvertes.activity_ids
        if activites:
            # `sudo` : l'appelant peut être un autre usager ou le miroir ; la
            # fiche et son activité appartiennent au propriétaire.
            activites.sudo().action_feedback(
                feedback=_("Noise review done."))
        ouvertes.write({"done_at": fields.Datetime.now()})

    @api.model
    def _close_if_empty(self, user):
        """Ferme la revue ouverte quand la liste s'est vidée sans « Revue faite »."""
        if not self.env["bf.email"].sudo().search_count(
                [("user_id", "=", user.id)] + self.env["bf.email"]._noise_domain()):
            self._close_open(user)

    @api.model
    def _close_orphans(self, comptes):
        """Ferme les revues ouvertes qui n'attendent plus rien.

        Sans elle, une revue dont l'activité a été marquée « Fait » depuis la
        cloche, ou dont la liste a été vidée par « Garder », restait ouverte, et
        la règle « pas de deuxième revue tant que la première est ouverte »
        coupait l'activité du lundi POUR TOUJOURS.
        """
        ouvertes = self.sudo().search([("done_at", "=", False)])
        for revue in ouvertes:
            if revue.activity_ids and comptes.get(revue.user_id.id):
                continue
            # Une revue qui lève (usager passé au portail, droits) ne doit pas
            # faire tomber le cron de tout le monde : Odoo le désactive après
            # cinq échecs.
            try:
                with self.env.cr.savepoint():
                    if revue.activity_ids:
                        # Dans la langue de la personne, pas du cron.
                        revue.activity_ids.sudo().action_feedback(
                            feedback=self.with_context(
                                lang=revue.user_id.lang or self.env.lang,
                            ).env._("The noise list is empty."))
                    revue.done_at = fields.Datetime.now()
            except Exception:
                _logger.exception("bf.email.noise.review %s : fermeture impossible", revue.id)

    @api.model
    def _cron_noise_weekly(self):
        """Toutes les heures : l'activité du lundi, à l'heure locale de chacun.

        Le cron tourne à l'heure parce qu'un lundi matin n'a pas la même heure
        UTC à Montréal et à Tokyo. Chaque usager reçoit au plus une revue
        par lundi (contrainte d'unicité), et seulement si sa liste n'est pas
        vide et qu'aucune revue n'est encore ouverte.
        """
        # Du SQL : ce que l'ORM n'a pas encore écrit ne s'y verrait pas.
        self.env.flush_all()
        self.env.cr.execute(
            """
            SELECT user_id, COUNT(*) FROM bf_email
             WHERE noise_marked_at IS NOT NULL AND noise_reviewed_at IS NULL
               AND user_id IS NOT NULL AND active
             GROUP BY user_id
            """)
        comptes = dict(self.env.cr.fetchall())
        self._close_orphans(comptes)
        if not comptes:
            return
        maintenant = pytz.utc.localize(fields.Datetime.now())
        Review = self.sudo()
        for user in self.env["res.users"].sudo().browse(list(comptes)).exists():
            if not user.active or user.share:
                continue
            local = maintenant.astimezone(pytz.timezone(user.tz or "UTC"))
            if local.weekday() != 0 or local.hour < HEURE_DU_RAPPEL:
                continue
            lundi = local.date()
            if Review.search_count([
                    ("user_id", "=", user.id),
                    "|", ("date", "=", lundi), ("done_at", "=", False)]):
                continue
            revue = Review.create({
                "user_id": user.id, "date": lundi,
                "marked_count": comptes[user.id],
            })
            # `mail_activity_quick_update` : pas de courriel « on vous a
            # assigné une activité ». Un rappel de réduire le bruit qui
            # arriverait par courriel serait du bruit.
            revue.with_context(mail_activity_quick_update=True).activity_schedule(
                "mail.mail_activity_data_todo",
                date_deadline=lundi,
                # Cron sans langue : le résumé suit la langue de la personne.
                summary=self.with_context(lang=user.lang or self.env.lang).env._(
                    "Review noise (%s emails)", comptes[user.id]),
                user_id=user.id,
            )
