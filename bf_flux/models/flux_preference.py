# -*- coding: utf-8 -*-
"""La préférence d'une personne pour une liste : désabonnement et résumé.

L'appartenance vient du service ou du projet, jamais d'une saisie. Ce que la
personne règle, c'est seulement ce qu'elle en reçoit.
"""
import logging
from collections import defaultdict
from datetime import datetime, time, timedelta

import pytz

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, ValidationError
from odoo.modules import module as odoo_module

from .flux_categorie import verifier_heures

_logger = logging.getLogger(__name__)

# Délai minimal entre deux résumés. Un peu moins d'un jour ou d'une semaine,
# pour qu'un cron qui glisse de quelques minutes ne saute pas un envoi.
# Un résumé de 300 titres ne se lit pas : au-delà, le lien mène au reste.
PAR_LISTE = 25
# La mise en page de la maison quand `bluefox_branding` est installé ; sinon
# celle d'Odoo. Ni l'une ni l'autre n'est une dépendance.
MISES_EN_PAGE = ("bluefox_branding.bf_mail_layout", "mail.mail_notification_light")

DELAIS = {"biquotidien": timedelta(hours=12), "quotidien": timedelta(hours=20),
          "hebdomadaire": timedelta(days=6, hours=20)}


class FluxPreference(models.Model):
    _name = "bf.flux.preference"
    _description = "Préférence de réception d'une liste de flux"
    _order = "liste_id"

    liste_id = fields.Many2one(
        "bf.flux.liste", string="Liste", required=True, ondelete="cascade",
        index=True)
    user_id = fields.Many2one(
        "res.users", string="Personne", required=True, ondelete="cascade",
        index=True, default=lambda s: s.env.user)
    desabonne = fields.Boolean(
        "Désabonné", help="Ne reçoit plus rien de cette liste, ni au canal ni "
                          "par courriel, sans quitter son service ni son projet.")
    frequence = fields.Selection(
        [("biquotidien", "Deux fois par jour"), ("quotidien", "Chaque jour"),
         ("hebdomadaire", "Chaque semaine"), ("aucun", "Pas de résumé (canal seulement)")],
        string="Résumé courriel", default="quotidien", required=True)
    categorie_id = fields.Many2one(
        "bf.flux.categorie", string="Catégorie", ondelete="set null", index=True,
        domain="['|', ('groupe_id', '=', False), ('groupe_id', 'in', user_groupe_ids)]",
        help="Ce que le courriel prend de cette liste et comment il se lit. "
             "Vide : le résumé simple.")
    categorie_description = fields.Text(related="categorie_id.description")
    user_groupe_ids = fields.Many2many(related="user_id.groups_id", string="Groupes de la personne")
    heure_1 = fields.Float(
        "Premier envoi", default=7.0,
        help="Deux fois par jour : heure du premier envoi, dans votre fuseau.")
    heure_2 = fields.Float(
        "Second envoi", default=16.0,
        help="Deux fois par jour : heure du second envoi, dans votre fuseau.")
    dernier_envoi = fields.Datetime("Dernier résumé", readonly=True)

    _sql_constraints = [
        ("liste_user_unique", "UNIQUE(liste_id, user_id)",
         "Une seule préférence par personne et par liste."),
    ]

    @api.constrains("categorie_id", "frequence", "heure_1", "heure_2", "liste_id")
    def _check_categorie(self):
        for pref in self:
            if pref.frequence == "biquotidien":
                verifier_heures(pref.heure_1, pref.heure_2)
            cat = pref.categorie_id
            if not cat:
                continue
            if cat.groupe_id and cat.groupe_id not in pref.user_id.groups_id:
                raise ValidationError(_(
                    "La catégorie « %(cat)s » est réservée au groupe « %(groupe)s ».",
                    cat=cat.name, groupe=cat.groupe_id.full_name))
            if pref.frequence != "aucun" and pref.frequence not in cat._flux_frequences():
                raise ValidationError(_(
                    "La catégorie « %(cat)s » ne se livre pas à cette fréquence.", cat=cat.name))
            if cat.liste_ids and pref.liste_id not in cat.liste_ids:
                raise ValidationError(_(
                    "La catégorie « %(cat)s » ne livre pas la liste « %(liste)s ».",
                    cat=cat.name, liste=pref.liste_id.name))

    @api.onchange("categorie_id")
    def _onchange_categorie(self):
        cat = self.categorie_id
        if not cat:
            return
        if self.frequence != "aucun" and self.frequence not in cat._flux_frequences():
            self.frequence = cat.frequence_defaut
        if cat.permet_biquotidien:
            self.heure_1, self.heure_2 = cat.heure_1, cat.heure_2

    def write(self, vals):
        # La règle d'enregistrement se vérifie AVANT l'écriture : sans cette
        # garde, on pouvait réattribuer sa préférence à un collègue, désabonné.
        if {"user_id", "liste_id"} & set(vals) and not (
                self.env.su or self.env.user.has_group("bf_flux.group_flux_gestion")):
            raise AccessError(_("Une préférence reste à la personne et à la liste qui l'ont créée."))
        res = super().write(vals)
        if "desabonne" in vals:
            self.liste_id.sudo()._flux_synchroniser_canal()
        return res

    @api.model
    def _flux_preference(self, liste, user):
        pref = self.sudo().search(
            [("liste_id", "=", liste.id), ("user_id", "=", user.id)], limit=1)
        return pref or self.sudo().create({"liste_id": liste.id, "user_id": user.id})

    @api.model
    def action_mes_abonnements(self):
        """Ouvre les préférences de l'usager, en créant celles qui manquent."""
        listes = self.env["bf.flux.liste"].sudo().search([("active", "=", True)])
        for liste in listes:
            desabonnes = liste.preference_ids.filtered("desabonne").user_id
            if self.env.user in (liste.membre_user_ids | desabonnes):
                self._flux_preference(liste, self.env.user)
        return {
            "type": "ir.actions.act_window",
            "name": _("Mes abonnements"),
            "res_model": "bf.flux.preference",
            "view_mode": "list",
            "domain": [("user_id", "=", self.env.uid)],
        }

    # ------------------------------------------------------------------ résumé

    @api.model
    def _cron_resume(self):
        """Une livraison par personne et par catégorie, qui regroupe ses listes dues.

        Le résumé simple d'avant est une catégorie comme les autres : une
        préférence sans catégorie le reçoit, au même format.
        """
        maintenant = fields.Datetime.now()
        Categorie = self.env["bf.flux.categorie"].sudo()
        defaut = Categorie._flux_defaut()
        lots = defaultdict(list)
        for liste in self.env["bf.flux.liste"].sudo().search([("active", "=", True)]):
            for user in liste.membre_user_ids:
                pref = self._flux_preference(liste, user)
                if pref.desabonne or pref.frequence == "aucun":
                    continue
                if not pref._flux_due(maintenant):
                    continue
                categorie = pref.categorie_id or defaut
                if not categorie._flux_permise_a(user):
                    continue
                depuis = pref.dernier_envoi or (maintenant - pref._flux_delai())
                retenues = self.env["bf.flux.retenue"].sudo().search([
                    ("liste_id", "=", liste.id), ("etat", "=", "retenu"),
                    ("rattrapage", "=", False), ("create_date", ">", depuis),
                ], order="date_publication desc")
                # Ce que la personne a déjà lu (dans Odoo, Discuss ou un résumé
                # précédent) ne revient pas dans le suivant.
                lus = set(self.env["bf.flux.lecture"].sudo().search([
                    ("user_id", "=", user.id), ("element_id", "in", retenues.element_id.ids),
                ]).element_id.ids)
                retenues = retenues.filtered(lambda r: r.element_id.id not in lus)
                lots[(user, categorie)].append((pref, retenues))
        mise_en_page = self._flux_mise_en_page()
        en_essai = bool(odoo_module.current_test)
        for (user, categorie), blocs in lots.items():
            prefs = self.browse([p.id for p, _r in blocs])
            retenues = self.env["bf.flux.retenue"].sudo().browse()
            for _p, rets in blocs:
                retenues |= rets
            # Chaque livraison est à elle seule : une synthèse lente ou un bloc qui
            # lève n'annule ni ne retarde les autres, et ce qui est parti reste parti.
            try:
                with self.env.cr.savepoint():
                    retenues = categorie._flux_filtrer(retenues)
                    periode = prefs._flux_periode(user, maintenant)
                    prefs.write({"dernier_envoi": maintenant})
                    if user.partner_id.email:
                        self._flux_livrer(user, categorie, retenues, periode, mise_en_page)
            except Exception:  # une livraison cassée ne bloque pas les autres
                _logger.exception("Flux : livraison « %s » de %s en échec", categorie.name, user.login)
                continue
            if not en_essai:
                self.env.cr.commit()
        self._flux_programmer_creneaux(maintenant)
        return True

    def _flux_livrer(self, user, categorie, retenues, periode, mise_en_page):
        """Rend la catégorie et met le courriel en file. Rend le courriel ou False."""
        sujet, corps = categorie._flux_rendre(user, retenues, periode, PAR_LISTE)
        if not corps:
            return False
        gabarit = self.env.ref("bf_flux.mail_template_livraison").sudo()
        mail_id = gabarit.with_context(
            lang=user.lang, flux_corps=corps, flux_sujet=sujet,
        ).send_mail(
            user.id, force_send=False,
            email_values={"recipient_ids": [(6, 0, user.partner_id.ids)], "email_to": False},
            email_layout_xmlid=mise_en_page,
        )
        return self.env["mail.mail"].sudo().browse(mail_id)

    # --------------------------------------------------------------- échéances

    def _flux_delai(self):
        self.ensure_one()
        return DELAIS.get(self.frequence) or DELAIS["quotidien"]

    def _flux_creneaux(self, jour, fuseau):
        """Les deux heures d'envoi d'un jour local, en UTC naïf."""
        self.ensure_one()
        sortie = []
        for heure in (self.heure_1, self.heure_2):
            minutes = min(round((heure or 0) * 60), 24 * 60 - 1)
            local = fuseau.localize(datetime.combine(jour, time(minutes // 60 % 24, minutes % 60)))
            sortie.append(local.astimezone(pytz.utc).replace(tzinfo=None))
        return sorted(sortie)

    def _flux_fuseau(self):
        try:
            return pytz.timezone(self.user_id.tz or "UTC")
        except pytz.UnknownTimeZoneError:
            return pytz.utc

    def _flux_dernier_creneau(self, maintenant):
        """Le dernier créneau biquotidien passé, en UTC naïf."""
        self.ensure_one()
        fuseau = self._flux_fuseau()
        jour = pytz.utc.localize(maintenant).astimezone(fuseau).date()
        passes = [c for j in (jour - timedelta(days=1), jour)
                  for c in self._flux_creneaux(j, fuseau) if c <= maintenant]
        return max(passes)

    def _flux_prochain_creneau(self, maintenant):
        self.ensure_one()
        fuseau = self._flux_fuseau()
        jour = pytz.utc.localize(maintenant).astimezone(fuseau).date()
        return min(c for j in (jour, jour + timedelta(days=1))
                   for c in self._flux_creneaux(j, fuseau) if c > maintenant)

    def _flux_due(self, maintenant):
        """Deux fois par jour : à heure fixe, dans le fuseau de la personne. Sinon,
        un délai depuis le dernier envoi, comme avant."""
        self.ensure_one()
        if self.frequence == "biquotidien":
            return not self.dernier_envoi or self.dernier_envoi < self._flux_dernier_creneau(maintenant)
        return not self.dernier_envoi or maintenant - self.dernier_envoi >= self._flux_delai()

    def _flux_periode(self, user, maintenant):
        """« depuis le 2026-12-02 16:00 », dans le fuseau de la personne."""
        anciens = [p.dernier_envoi for p in self if p.dernier_envoi and p.dernier_envoi < maintenant]
        if not anciens:
            return ""
        locale = fields.Datetime.context_timestamp(self.with_context(tz=user.tz or "UTC"), min(anciens))
        return self.env._("depuis le %s", locale.strftime("%Y-%m-%d %H:%M"))

    @api.model
    def _flux_programmer_creneaux(self, maintenant):
        """Réveille le cron au prochain créneau biquotidien : un cron horaire
        enverrait jusqu'à 59 minutes après l'heure choisie."""
        cron = self.env.ref("bf_flux.cron_resume", raise_if_not_found=False)
        prefs = self.sudo().search([("frequence", "=", "biquotidien"), ("desabonne", "=", False)])
        if not cron or not prefs:
            return False
        prochain = min(p._flux_prochain_creneau(maintenant) for p in prefs)
        Declencheur = self.env["ir.cron.trigger"].sudo()
        if not Declencheur.search_count([("cron_id", "=", cron.id), ("call_at", "=", prochain)]):
            cron.sudo()._trigger(at=prochain)
        return prochain

    @api.model
    def _flux_mise_en_page(self):
        """La mise en page de la maison si elle est installée, sinon la légère."""
        for xmlid in MISES_EN_PAGE:
            if self.env.ref(xmlid, raise_if_not_found=False):
                return xmlid
        return False
