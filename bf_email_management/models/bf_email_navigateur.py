"""Ce que l'extension de navigateur demande, et que l'API mobile n'avait pas .

L'extension Brave et Firefox montre une pastille (le nombre de non-lus ou de
courriels à traiter) et un avis du système à l'arrivée d'un courriel. La
pastille n'a besoin de rien de neuf. L'avis, si.

🔴 **Un avis du navigateur obéit aux mêmes réglages que l'avis d'Odoo.** L'API
sait lister les non-lus (``/threads``), mais elle ne sait pas lesquels Odoo
aurait TUS : une règle qui pose ``bf_no_popup``, un envoi en masse sur un compte
qui a coché ``popup_skip_bulk`` (une part notable des entrants), un
compte dont l'avis est éteint (``popup_mode = none``), et le mode « ne pas
déranger ». Le choix de ce qui fait surface est donc celui de
``bf.email.popup._mode_for``, appelé tel quel : une seconde règle écrite ici
finirait par dire autre chose que la première.

⚠️ L'interrupteur d'INSTANCE (``bf_email.popup_enabled``) ne décide pas de ce
qui fait surface ici : il dit si Odoo pousse des avis dans ses onglets, pas si
la personne veut ceux de son navigateur. Il est RENDU (``odoo_popup``) : le
client ne se tait devant un onglet Odoo que si Odoo y affiche bien son avis.
Il n'est pas posé partout ; là où il manque, se taire devant l'onglet perdait
le courriel pour de bon.

**Des messages, pas des conversations.** Chaque geste de l'avis (Vu, Reporter,
Traité) vise UN message, comme l'avis d'Odoo. Les totaux sont donc comptés à
plat (``grouped=False``).

**Une fenêtre de temps, pas un repère d'identifiant.** Un identifiant est
attribué à l'insertion, mais la ligne ne devient visible qu'à la validation de
sa transaction ; le cron relève tous les comptes dans une seule transaction.
Un courriel inséré tôt et validé tard porte donc un identifiant plus petit que
d'autres déjà lus par le client. Une marge sous le plus grand identifiant vu
(50, par exemple) le perdrait pour de bon lors d'un rattrapage. Le serveur rend donc TOUT ce qui fait surface dans une fenêtre de
``FENETRE_JOURS`` (date d'insertion, ou de réveil d'un report), et le client
écarte ce qu'il a déjà décidé ; il garde sa mémoire plus longtemps que la
fenêtre, si bien que rien n'en sort avant d'y être oublié.

**Le report rappelle.** Un report échu repart en avis dans Odoo (le cron, avec
``wake=True``). Le réveil remet la ligne en boîte sous son ANCIEN identifiant :
sans trace, l'extension ne pouvait pas le voir. ``snooze_woken_at`` est cette
trace, posée par le cron au réveil.

**Le premier appel ne rend que le plancher** : une extension qu'on vient
d'apparier n'annonce pas d'un coup la boîte entière.
"""
from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import UserError

# Ce qu'un courriel validé en retard peut avoir de retard, au plus, pour être
# encore annoncé. Le client garde sa mémoire de ce qu'il a décidé PLUS longtemps
# (trois jours, `DEJA_JOURS` de l'extension) : rien ne sort de la fenêtre avant
# d'être sorti de sa mémoire, donc rien n'est annoncé deux fois.
FENETRE_JOURS = 2
# Les candidats lus par appel, PAR GENRE (neufs, réveils), les plus récents
# d'abord. Au-delà, ``truncated``. Deux bornes et non une : un réveil garde son
# ancien identifiant, et sous une borne commune triée par identifiant c'est lui
# que les neufs poussaient dehors.
CANDIDATS_MAX = 500
# Ce que ``_mode_for`` lit sur la ligne et son compte, en SQL : ce que l'avis
# d'Odoo tait n'occupe pas les places de la borne. Plus large ou égal à
# ``_mode_for`` (qui reste appelé ensuite, tel quel) : il ne doit jamais écarter
# une ligne que ``_mode_for`` garderait.
PREFILTRE = (
    "bf_email.bf_no_popup IS NOT TRUE AND EXISTS ("
    "SELECT 1 FROM bf_email_account compte WHERE compte.id = bf_email.account_id "
    "AND compte.popup_mode IN ('transient', 'sticky') "
    "AND (bf_email.is_bulk IS NOT TRUE OR compte.popup_skip_bulk IS NOT TRUE))"
)
# Les lignes détaillées par appel de ``/extension/rows``.
DETAILS_MAX = 50
# Combien d'avis encore affichés le client peut faire vérifier d'un coup.
OUVERTS_MAX = 100
LIBELLE_COMPTE_MAX = 80


def _entier_positif(valeur):
    """Un identifiant venu du réseau, ou None. Un booléen n'en est pas un
    (``True`` vaudrait 1 pour ``int``)."""
    if isinstance(valeur, bool):
        return None
    try:
        ident = int(str(valeur).strip())
    except (TypeError, ValueError):
        return None
    return ident if ident > 0 else None


class BfEmail(models.Model):
    _inherit = "bf.email"

    snooze_woken_at = fields.Datetime(
        string="Woken from snooze on",
        copy=False,
        index=True,
        readonly=True,
        help="Set by the cron when a snooze falls due and the email "
             "returns to the inbox. The browser extension uses it to "
             "bring the email back up, like Odoo's notice.",
    )

    # ------------------------------------------------------------ filtres

    @api.model
    def _navigateur_ids(self, valeur, borne):
        """Une liste d'identifiants venue d'un paramètre d'URL, sans lever.

        Le paramètre arrive en texte (« 12,13 ») ou en liste (corps JSON). Un
        élément qui n'est pas un entier est ignoré : c'est une liste de
        vérification, et un intrus ne doit pas faire échouer celle des autres.
        """
        if isinstance(valeur, str):
            valeur = valeur.split(",")
        if not isinstance(valeur, (list, tuple)):
            return []
        ids = []
        for brut in valeur:
            ident = _entier_positif(brut)
            if ident and ident not in ids:
                ids.append(ident)
        return ids[:borne]

    @api.model
    def _navigateur_filtres(self):
        """Les deux façons de mériter un avis, en SQL : ``(neuf, reveil)``.

        * **neuf** : non lu, non traité, compte actif, entrant, pas en
          sourdine. C'était le ``unread`` de ``_mobile_filter_sql`` ; celui-ci
          se borne désormais à la BOÎTE (comme le web), et l'avis doit
          rester plus large (voir plus bas) : la clause est donc écrite ici.
        * **réveil** : entrant, non traité, pas en sourdine, compte actif, LU
          OU NON. On a souvent ouvert un courriel avant de le reporter ; l'avis
          d'Odoo le rappelle quand même (``_notify_new_emails`` ne regarde pas
          le statut).

        ⚠️ Pas la définition de la BOÎTE (``inbox_unread``) : l'avis d'Odoo
        annonce aussi ce qu'une règle du serveur range dans un dossier suivi,
        c'est tout l'objet de ``popup_sticky_folders``.
        """
        live = ("(account_id IS NULL OR account_id NOT IN "
                "(SELECT id FROM bf_email_account WHERE active IS NOT TRUE))")
        neuf = ("status = 'new' AND is_handled IS NOT TRUE AND %s "
                "AND direction = 'in' AND is_muted IS NOT TRUE" % live, [])
        reveil = ("direction = 'in' AND is_handled IS NOT TRUE "
                  "AND is_muted IS NOT TRUE AND %s" % live, [])
        return neuf, reveil

    @api.model
    def _navigateur_fenetre(self, plancher):
        """Les candidats de la fenêtre : ``([(id, réveil ou None)], tronqué)``.

        Deux lectures bornées chacune à ``CANDIDATS_MAX`` :

        * les courriels neufs insérés au-dessus du plancher depuis
          ``FENETRE_JOURS``, les plus récents d'abord ;
        * les courriels réveillés de leur report depuis ``FENETRE_JOURS``, même
          sous le plancher (un report qui échoit après l'appariement est un
          rappel, pas la boîte d'avant), les plus récemment réveillés d'abord.

        Une ligne à la fois neuve et réveillée sort une seule fois, comme
        réveil. ⚠️ ``PREFILTRE`` écarte en SQL ce que l'avis d'Odoo tait, avant
        la borne.
        """
        self.env.flush_all()
        (neuf, p_neuf), (reveil, p_reveil) = self._navigateur_filtres()
        depuis = fields.Datetime.now() - timedelta(days=FENETRE_JOURS)
        base = "user_id = %%s AND active = true AND %s" % PREFILTRE
        self.env.cr.execute(
            "SELECT id, snooze_woken_at FROM bf_email WHERE %s "
            "AND snooze_woken_at >= %%s AND %s "
            "ORDER BY snooze_woken_at DESC, id DESC LIMIT %%s" % (base, reveil),
            [self.env.uid, depuis] + p_reveil + [CANDIDATS_MAX],
        )
        reveils = self.env.cr.fetchall()
        self.env.cr.execute(
            "SELECT id FROM bf_email WHERE %s "
            "AND id > %%s AND create_date >= %%s AND %s "
            "ORDER BY id DESC LIMIT %%s" % (base, neuf),
            [self.env.uid, plancher, depuis] + p_neuf + [CANDIDATS_MAX],
        )
        neufs = [row[0] for row in self.env.cr.fetchall()]
        tronque = len(reveils) >= CANDIDATS_MAX or len(neufs) >= CANDIDATS_MAX
        deja = {r[0] for r in reveils}
        return [(i, None) for i in neufs if i not in deja] + list(reveils), tronque

    @api.model
    def _navigateur_encore(self, ids):
        """Parmi ces lignes, celles qui méritent encore leur avis affiché :
        neuves (non lues) ou réveillées depuis moins de ``FENETRE_JOURS``."""
        if not ids:
            return []
        self.env.flush_all()
        (neuf, p_neuf), (reveil, p_reveil) = self._navigateur_filtres()
        depuis = fields.Datetime.now() - timedelta(days=FENETRE_JOURS)
        self.env.cr.execute(
            "SELECT id FROM bf_email WHERE user_id = %%s AND active = true "
            "AND id = ANY(%%s) AND ((%s) OR (snooze_woken_at >= %%s AND %s))"
            % (neuf, reveil),
            [self.env.uid, list(ids)] + p_neuf + [depuis] + p_reveil,
        )
        return [row[0] for row in self.env.cr.fetchall()]

    @api.model
    def _navigateur_ligne(self, rec, mode):
        data = rec._mobile_message_dict(full=False)
        account = rec.account_id.sudo()  # ligne confiée
        data.update({
            # Un dossier suivi tient l'avis Odoo les trente secondes pleines ;
            # côté navigateur, l'avis reste jusqu'à ce qu'on le ferme.
            "sticky": mode == "sticky",
            "color": account.popup_color or "" if account else "",
            "account_label": (account.display_name or "")[:LIBELLE_COMPTE_MAX]
            if account else "",
        })
        return data

    # ------------------------------------------------------------ routes

    @api.model
    def extension_arrivals(self, since=None, open_ids=None, top=None):
        """Ce qui fait surface dans la fenêtre, et ce qui ne mérite plus d'avis.

        Rend :

        * ``cursor`` : le plus grand identifiant de la personne. Le client le
          garde comme PLANCHER au premier appel, et le renvoie en ``since``.
        * ``reset`` : vrai au premier appel, ou quand ``since`` ou ``top`` (le
          plus grand identifiant que le client a vu) dépasse tout ce que la base
          contient (une autre base, une base restaurée) : le client
          repart de ``cursor``. ``items`` porte alors ce qui est DÉJÀ dans la
          fenêtre au-dessus de ce plancher, c'est-à-dire les reports réveillés
          avant l'appariement : le client les apprend sans les annoncer (un réveil d'avant l'appariement sortait en avis à la
          première relève).
        * ``items`` : ``[[id, réveil ISO ou null]]``, tout ce qui fait surface,
          les plus récents d'abord, même pendant « ne pas déranger » (le client
          en fait un résumé à la sortie du mode, comme Odoo). Sans détail : le
          client demande ``/extension/rows`` pour les seuls qu'il ne connaît pas.
        * ``total``, ``truncated`` (``CANDIDATS_MAX`` atteint), ``gone`` (parmi
          ``open_ids``, les avis à retirer), ``dnd``, ``odoo_popup``, ``counts``.
        """
        uid = self.env.uid
        self.env.flush_all()
        self.env.cr.execute(
            "SELECT COALESCE(MAX(id), 0) FROM bf_email WHERE user_id = %s",
            [uid])
        sommet = self.env.cr.fetchone()[0]
        plancher = None
        if since not in (None, "", False):
            plancher = _entier_positif(since)
            if plancher is None and str(since).strip() != "0":
                raise UserError(self.env._("Invalid marker."))
            plancher = plancher or 0

        ouverts = self._navigateur_ids(open_ids, OUVERTS_MAX)
        encore = set(self._navigateur_encore(ouverts))
        popup = self.env["bf.email.popup"]
        resultat = {
            "cursor": sommet,
            "reset": False,
            "items": [],
            "total": 0,
            "truncated": False,
            "gone": [i for i in ouverts if i not in encore],
            "dnd": bool(self.env["bf.dnd"]._active_for(self.env.user)),
            "odoo_popup": bool(popup._instance_enabled()),
            "counts": self._mobile_counts(grouped=False),
        }
        # Premier appel, ou plancher venu d'une autre base : on repart du
        # sommet, jamais la boîte entière.
        haut = _entier_positif(top) if top not in (None, "", False) else None
        if plancher is None or plancher > sommet or (haut and haut > sommet):
            resultat["reset"] = True
            plancher = sommet

        candidats, resultat["truncated"] = self._navigateur_fenetre(plancher)
        reveils = dict(candidats)
        # Sans précharger les corps : ``_mode_for`` ne lit que des drapeaux.
        lignes = self.with_context(prefetch_fields=False).browse([c[0] for c in candidats])
        for rec in lignes:
            if popup._mode_for(rec) != "none":
                quand = reveils.get(rec.id)
                resultat["items"].append(
                    [rec.id, fields.Datetime.to_string(quand) if quand else None])
        resultat["total"] = len(resultat["items"])
        return resultat

    @api.model
    def extension_rows(self, ids, detail=None):
        """Le détail de quelques lignes, pour leurs avis : seulement celles de
        la personne, et seulement si elles font encore surface.

        ``detail`` suit le réglage du poste (Loi 25, minimisation) : ``extrait``
        rend tout ; ``expediteur`` (défaut) tait l'extrait du corps ;
        ``discret`` ne rend que l'identifiant et la persistance.
        """
        detail = detail if detail in ("discret", "expediteur", "extrait") else "expediteur"
        demandes = self._navigateur_ids(ids, DETAILS_MAX)
        if not demandes:
            return {"rows": []}
        encore = set(self._navigateur_encore(demandes))
        popup = self.env["bf.email.popup"]
        lignes = []
        for rec in self.browse([i for i in demandes if i in encore]):
            mode = popup._mode_for(rec)
            if mode == "none":
                continue
            if detail == "discret":
                lignes.append({"id": rec.id, "sticky": mode == "sticky"})
                continue
            ligne = self._navigateur_ligne(rec, mode)
            if detail != "extrait":
                ligne.pop("preview", None)
            lignes.append(ligne)
        return {"rows": lignes}

    @api.model
    def extension_seen(self, email_ids):
        """« Vu » depuis l'avis du navigateur : écarter aussi l'avis d'Odoo.

        Le geste de l'avis Odoo, appelé tel quel (``popup_mark_seen``) : rien
        n'est écrit sur la ligne, les onglets Odoo ouverts retirent leur avis.
        ⚠️ Une LISTE d'entiers exigée : ``popup_mark_seen`` ferait ``list()``
        d'une chaîne, et « 12 » deviendrait les lignes 1 et 2.
        """
        if not isinstance(email_ids, (list, tuple)) or not email_ids:
            raise UserError(self.env._("Invalid emails."))
        ids = [_entier_positif(i) for i in email_ids]
        if None in ids:
            raise UserError(self.env._("Invalid emails."))
        return self.popup_mark_seen(ids)

    @api.model
    def extension_snooze(self, email_id):
        """« Reporter » depuis l'avis : la durée du compte, comme dans Odoo.

        ⚠️ Refusé sur une ligne déjà traitée : un avis reste affiché jusqu'à la
        relève suivante, et reporter un courriel rangé entre-temps sur le
        téléphone le ferait REVENIR en boîte à l'échéance.
        """
        ident = _entier_positif(email_id)
        if ident is None:
            raise UserError(self.env._("Invalid email."))
        rec = self._mobile_browse([ident])
        if rec.is_handled:
            raise UserError(self.env._("This email is already handled."))
        result = self.popup_snooze(ident)
        result["counts"] = self._mobile_counts(grouped=False)
        return result
