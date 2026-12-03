# -*- coding: utf-8 -*-
"""Une catégorie de livraison : ce qu'un courriel de veille prend, et comment il se lit.

Une liste trie ce qui entre. Une catégorie décide de ce qui sort vers une
personne : quels éléments (listes permises, nature des sujets, et ce que les
modules de liaison ajoutent : note, urgence, exposition à notre pile), dans
quel ordre, regroupés comment, à quelles fréquences, et avec quels blocs.

Il n'y a pas un gabarit de courriel complet par catégorie : une mise en page
commune enveloppe des blocs réutilisables (en-tête, sommaire, cartes, pied…),
et chaque catégorie en assemble une suite. Un bloc est un gabarit QWeb ; un
module de liaison en ajoute (la synthèse de Gen, la matrice, la pile) sans
toucher aux autres.
"""
import re
from collections import OrderedDict
from datetime import timedelta

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, ValidationError

FREQUENCES = [
    ("biquotidien", "Deux fois par jour"),
    ("quotidien", "Chaque jour"),
    ("hebdomadaire", "Chaque semaine"),
]

# Les blocs du module de base. Un module de liaison étend la sélection
# (`selection_add`) et `_flux_gabarits_blocs()`.
BLOCS = [
    ("entete", "En-tête : titre, période, compte"),
    ("intro", "Salutation et phrase d'introduction"),
    ("sommaire", "Sommaire : compte par groupe"),
    ("top", "Les plus importants (cinq premiers)"),
    ("cartes", "Cartes détaillées, par groupe"),
    ("cartes_compactes", "Titres seuls, par groupe"),
    ("pied", "Pied : pourquoi vous recevez ceci"),
]


# Un identifiant CVE : la même faille arrive par la CVE, l'avis de l'éditeur et
# celui de chaque distribution.
CVE = re.compile(r"\bCVE-\d{4}-\d{4,}\b", re.I)
CVE_MAX = 3


class FluxCategorie(models.Model):
    _name = "bf.flux.categorie"
    _description = "Catégorie de livraison de veille"
    _order = "sequence, id"

    name = fields.Char("Nom", required=True, translate=True)
    code = fields.Char("Code", required=True, copy=False,
                       help="Identifiant stable, pour les modules et les essais.")
    sequence = fields.Integer(default=10)
    active = fields.Boolean(default=True)
    description = fields.Text(
        "Ce qu'elle livre", translate=True,
        help="Affiché à la personne qui choisit une catégorie pour une liste.")

    # ---- fréquences
    frequence_defaut = fields.Selection(
        FREQUENCES, string="Fréquence par défaut", default="quotidien", required=True)
    permet_biquotidien = fields.Boolean("Deux fois par jour permis", default=True)
    permet_quotidien = fields.Boolean("Chaque jour permis", default=True)
    permet_hebdomadaire = fields.Boolean("Chaque semaine permis", default=True)
    heure_1 = fields.Float(
        "Premier envoi", default=7.0,
        help="Heure du premier envoi biquotidien, dans le fuseau de la personne.")
    heure_2 = fields.Float(
        "Second envoi", default=16.0,
        help="Heure du second envoi biquotidien, dans le fuseau de la personne.")

    # ---- ce qu'elle prend
    liste_ids = fields.Many2many(
        "bf.flux.liste", "bf_flux_categorie_liste_rel", "categorie_id", "liste_id",
        string="Listes permises",
        help="Vide : toute liste. Sinon, seule une de ces listes peut être "
             "livrée sous cette catégorie.")
    nature_sujet = fields.Selection(
        [("nous", "Nous (notre marque)"), ("client", "Clients"),
         ("concurrent", "Concurrents"), ("fournisseur", "Fournisseurs"),
         ("partenaire", "Partenaires"), ("secteur", "Secteur ou thème")],
        string="Seulement les sujets de nature",
        help="Ne garde que les éléments retenus par un sujet surveillé de "
             "cette nature. Vide : pas de filtre.")

    # ---- comment elle se lit
    tri = fields.Selection(
        [("date", "Les plus récents d'abord"), ("note", "La meilleure note d'abord")],
        string="Ordre", default="date", required=True)
    regroupement = fields.Selection(
        [("liste", "Par liste"), ("sujet", "Par sujet surveillé"), ("aucun", "Aucun")],
        string="Regroupement", default="liste", required=True)
    limite = fields.Integer(
        "Éléments par groupe", default=0,
        help="0 : la valeur du module (25). Au-delà, un lien mène au reste.")
    fusionner_cve = fields.Boolean(
        "Une ligne par CVE", default=True,
        help="Les éléments qui citent la même CVE (l'avis de l'éditeur, celui "
             "de chaque distribution) se lisent sur une seule carte, avec les "
             "autres sources nommées dessous. Sans effet sur une liste qui ne "
             "cite pas de CVE.")
    envoyer_si_vide = fields.Boolean(
        "Envoyer même sans élément",
        help="Un bulletin à heure fixe qui dit « rien de neuf » vaut parfois "
             "mieux qu'un silence qu'on ne sait pas lire.")
    interne = fields.Boolean(
        "Interne seulement",
        help="Jamais livrée à un compte externe (portail), même abonné à la liste.")
    groupe_id = fields.Many2one(
        "res.groups", string="Réservée au groupe", ondelete="restrict",
        help="Ce que la catégorie montre (l'état de notre pile, nos clients) "
             "n'est livré qu'aux membres de ce groupe, même rendu par le cron.")
    bloc_ids = fields.One2many(
        "bf.flux.categorie.bloc", "categorie_id", string="Blocs", copy=True)
    preference_count = fields.Integer(compute="_compute_preference_count", string="Abonnements")

    _sql_constraints = [
        ("code_unique", "UNIQUE(code)", "Le code d'une catégorie est unique."),
        ("limite_positive", "CHECK(limite >= 0)", "La limite ne peut pas être négative."),
    ]

    @api.constrains("permet_biquotidien", "permet_quotidien", "permet_hebdomadaire",
                    "frequence_defaut", "heure_1", "heure_2")
    def _check_frequences(self):
        for cat in self:
            permises = cat._flux_frequences()
            if not permises:
                raise ValidationError(_("Une catégorie permet au moins une fréquence."))
            if cat.frequence_defaut not in permises:
                raise ValidationError(_("La fréquence par défaut doit être permise."))
            verifier_heures(cat.heure_1, cat.heure_2)

    def _compute_preference_count(self):
        donnees = self.env["bf.flux.preference"].sudo()._read_group(
            [("categorie_id", "in", self.ids)], ["categorie_id"], ["__count"])
        par_cat = {cat.id: n for cat, n in donnees}
        for cat in self:
            cat.preference_count = par_cat.get(cat.id, 0)

    def _flux_permise_a(self, user):
        self.ensure_one()
        if self.interne and user.share:
            return False
        return not self.groupe_id or self.groupe_id in user.groups_id

    def _flux_frequences(self):
        self.ensure_one()
        return [code for code, _l in FREQUENCES if self[f"permet_{code}"]]

    @api.model
    def _flux_defaut(self):
        """La catégorie d'une préférence qui n'en a pas : le résumé de toujours."""
        return self.env.ref("bf_flux.categorie_resume_simple", raise_if_not_found=False) \
            or self.sudo().search([], limit=1)

    # ------------------------------------------------------------------ tri

    def _flux_filtrer(self, retenues):
        """Ce que la catégorie garde d'un lot. Les liaisons ajoutent leurs filtres."""
        self.ensure_one()
        if self.liste_ids:
            retenues = retenues.filtered(lambda r: r.liste_id in self.liste_ids)
        if self.nature_sujet:
            retenues = retenues.filtered(
                lambda r: self.nature_sujet in r.sujet_ids.mapped("nature"))
        return retenues

    def _flux_cle_tri(self):
        """Une fonction de clé pour `sorted(..., reverse=True)` : le plus fort d'abord."""
        self.ensure_one()
        if self.tri == "note":
            return lambda r: (r.note or 0, r.date_publication or r.create_date, r.id)
        return lambda r: (r.date_publication or r.create_date, r.id)

    def _flux_ordonner(self, retenues):
        return retenues.sorted(self._flux_cle_tri(), reverse=True)

    def _flux_dedoublonner(self):
        """Un élément de deux listes ne fait qu'une carte, sauf quand le
        regroupement range chaque retenue à sa place (par liste)."""
        return self.regroupement != "liste"

    def _flux_un_par_element(self, retenues):
        """Un élément retenu par deux listes de la même catégorie n'y fait qu'une
        carte, la mieux placée : il comptait deux fois dans l'objet. Par sujet,
        la retenue qui porte un sujet surveillé l'emporte, sinon la carte
        quittait le groupe de ce sujet."""
        garde = {}
        for ret in retenues:
            deja = garde.get(ret.element_id.id)
            if deja is None or (self.regroupement == "sujet" and not deja.sujet_ids and ret.sujet_ids):
                garde[ret.element_id.id] = ret
        ids = {r.id for r in garde.values()}
        return retenues.filtered(lambda r: r.id in ids)

    def _flux_groupes(self, retenues, base):
        """[(clé, titre, url, retenues)] selon le regroupement, dans l'ordre de lecture."""
        self.ensure_one()
        if self.regroupement == "aucun":
            return [("tout", self.name, False, retenues)] if retenues else []
        if self.regroupement == "sujet":
            groupes = OrderedDict()
            for ret in retenues:
                sujet = ret.sujet_ids[:1]
                cle = ("sujet", sujet.id) if sujet else ("liste", ret.liste_id.id)
                if cle not in groupes:
                    groupes[cle] = (sujet.name if sujet else ret.liste_id.name,
                                    False if sujet else f"{base}/odoo/bf.flux.liste/{ret.liste_id.id}",
                                    ret.browse())
                titre, url, lot = groupes[cle]
                groupes[cle] = (titre, url, lot | ret)
            return [(cle, t, u, lot) for cle, (t, u, lot) in groupes.items()]
        return self._flux_groupes_par_liste(retenues, base)

    def _flux_groupes_par_liste(self, retenues, base):
        # Les sujets surveillés d'abord : c'est de nous, ou d'un client.
        listes = retenues.liste_id.sorted(lambda l: (not l.sujet_ids, l.name))
        return [(("liste", liste.id), liste.name, f"{base}/odoo/bf.flux.liste/{liste.id}",
                 retenues.filtered(lambda r, l=liste: r.liste_id == l)) for liste in listes]

    # -------------------------------------------------------------- rendu

    @api.model
    def _flux_gabarits_blocs(self):
        """Code de bloc → gabarit QWeb. Les liaisons y ajoutent les leurs."""
        return {code: f"bf_flux.bloc_{code}" for code, _l in BLOCS}

    def _flux_valeurs(self, user, retenues, periode, limite_module):
        """Les valeurs communes à tous les blocs d'une livraison."""
        self.ensure_one()
        base = self.env["ir.config_parameter"].sudo().get_param("web.base.url")
        limite = self.limite or limite_module
        retenues = self._flux_ordonner(retenues)
        if self._flux_dedoublonner():
            retenues = self._flux_un_par_element(retenues)
        doublons = {}
        if self.fusionner_cve:
            retenues, doublons = self._flux_fusionner_cve(retenues)
        groupes = []
        for cle, titre, url, lot in self._flux_groupes(retenues, base):
            lot = self._flux_ordonner(lot)
            groupes.append({
                "cle": cle, "titre": titre, "url": url or f"{base}/odoo/bf.flux.retenue",
                "total": len(lot), "autres": max(0, len(lot) - limite),
                "retenues": lot[:limite],
            })
        return {
            "categorie": self,
            "user": user,
            "retenues": retenues,
            "doublons": lambda r: doublons.get(r.id) or retenues.browse(),
            "groupes": groupes,
            "total": len(retenues),
            "periode": periode,
            "base": base,
            "url_abonnements": f"{base}/odoo/mes-flux",
            "url_lire": lambda r: r.element_id._flux_url_lire(),
            "badges": self._flux_badges,
            "montrer_raison": self._flux_montrer_raison(),
            "resume_court": resume_court,
            "date_locale": lambda dt: fields.Datetime.context_timestamp(
                self.with_context(tz=user.tz or "UTC"), dt).strftime("%Y-%m-%d %H:%M") if dt else "",
        }

    def _flux_fusionner_cve(self, retenues):
        """(retenues gardées, {id gardé: retenues fondues dedans}).

        `retenues` arrive ordonné ; les cartes gardées restent dans cet ordre.
        Dans un groupe de même CVE, la carte revient à la mieux placée selon
        `_flux_priorite_fusion` (puis l'ordre) ; les autres s'y fondent. Un
        élément qui cite plus de CVE_MAX failles (un bulletin mensuel, un
        « multiples vulnérabilités ») reste à part : il avalerait tout.
        """
        cves_de, groupe_de, groupes = {}, {}, []
        for ret in retenues:
            ids = {c.upper() for c in CVE.findall(" ".join(filter(None, [ret.titre, ret.element_id.resume])))}
            cves_de[ret.id] = ids if 0 < len(ids) <= CVE_MAX else set()
        for ret in retenues:
            ids = cves_de[ret.id]
            g = next((groupe_de[c] for c in sorted(ids) if c in groupe_de), None)
            if g is None:
                g = len(groupes)
                groupes.append(retenues.browse())
            groupes[g] |= ret
            for c in ids:
                groupe_de.setdefault(c, g)
        rang = {r.id: i for i, r in enumerate(retenues)}
        tetes, doublons = set(), {}
        for lot in groupes:
            tete = min(lot, key=lambda r: (self._flux_priorite_fusion(r), rang[r.id]))
            tetes.add(tete.id)
            if len(lot) > 1:
                doublons[tete.id] = lot - tete
        return retenues.filtered(lambda r: r.id in tetes), doublons

    def _flux_priorite_fusion(self, retenue):
        """Point d'accroche : plus petit = garde la carte. bf_flux_hebergement y
        met le niveau d'exposition."""
        return 0

    def _flux_badges(self, retenue):
        """[(texte, couleur de fond, couleur du texte)] affichés sur la carte
        d'un élément. Les liaisons y ajoutent la note, l'exposition."""
        return []

    def _flux_montrer_raison(self):
        """La raison du jugement se lit-elle sur chaque carte ?"""
        return False

    def _flux_preparer_bloc(self, code, valeurs):
        """Point d'accroche : un bloc qui a besoin d'un calcul (un appel au
        modèle, l'état de la pile) l'ajoute aux valeurs. Rend False pour taire
        le bloc."""
        return True

    def _flux_rendre(self, user, retenues, periode, limite_module):
        """(sujet, corps) de la livraison, ou (False, False) s'il n'y a rien à dire."""
        self.ensure_one()
        cat = self.with_context(lang=user.lang)
        if not retenues and not cat.envoyer_si_vide:
            return False, False
        valeurs = cat._flux_valeurs(user, retenues, periode, limite_module)
        gabarits = cat._flux_gabarits_blocs()
        QWeb = self.env["ir.qweb"].with_context(lang=user.lang)
        corps = Markup()
        for ligne in cat.bloc_ids.sorted(lambda b: (b.sequence, b.id)):
            gabarit = gabarits.get(ligne.bloc)
            if not gabarit or not self.env.ref(gabarit, raise_if_not_found=False):
                continue
            vals = dict(valeurs, ligne=ligne)
            if cat._flux_preparer_bloc(ligne.bloc, vals) is False:
                continue
            corps += Markup(QWeb._render(gabarit, vals))
        return cat._flux_sujet(valeurs), corps

    def _flux_sujet(self, valeurs):
        """L'objet du courriel. Le résumé simple garde son objet d'avant."""
        self.ensure_one()
        if self.code == "resume_simple":
            return self.env._("Vos flux : %s élément(s) retenu(s)", valeurs["total"])
        return self.env._("%(cat)s : %(n)s élément(s)", cat=self.name, n=valeurs["total"])

    def action_voir_abonnements(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.name,
            "res_model": "bf.flux.preference",
            "view_mode": "list",
            "domain": [("categorie_id", "=", self.id)],
        }

    def action_apercu(self):
        """Rend la catégorie pour moi, sur les éléments des sept derniers jours,
        sans rien envoyer ni marquer : pour régler les blocs sur du réel."""
        self.ensure_one()
        if not (self.env.su or self.env.user.has_group("bf_flux.group_flux_gestion")) \
                or not self._flux_permise_a(self.env.user):
            raise AccessError(_("L'aperçu d'une catégorie est réservé à la gestion des flux, "
                                "et à qui la catégorie est permise."))
        maintenant = fields.Datetime.now()
        domaine = [("etat", "=", "retenu"), ("rattrapage", "=", False),
                   ("create_date", ">", maintenant - DELAI_APERCU)]
        if self.liste_ids:
            domaine.append(("liste_id", "in", self.liste_ids.ids))
        # En sudo après la garde : une catégorie lit des champs d'autres modules
        # (l'exposition) que la règle d'accès réserve à leur groupe.
        cat = self.sudo()
        retenues = cat._flux_filtrer(self.env["bf.flux.retenue"].sudo().search(domaine))
        _sujet, corps = cat._flux_rendre(
            self.env.user, retenues, _("les sept derniers jours (aperçu)"), 25)
        return {
            "type": "ir.actions.act_window",
            "name": _("Aperçu : %s", self.name),
            "res_model": "bf.flux.apercu",
            "view_mode": "form",
            "target": "new",
            "context": {"default_corps": corps or Markup("<p>%s</p>") % _("Rien à livrer.")},
        }


class FluxCategorieBloc(models.Model):
    _name = "bf.flux.categorie.bloc"
    _description = "Bloc d'une catégorie de livraison"
    _order = "sequence, id"

    categorie_id = fields.Many2one(
        "bf.flux.categorie", required=True, ondelete="cascade", index=True)
    sequence = fields.Integer(default=10)
    bloc = fields.Selection(BLOCS, string="Bloc", required=True)


class FluxApercu(models.TransientModel):
    _name = "bf.flux.apercu"
    _description = "Aperçu d'une catégorie de livraison"

    corps = fields.Html("Aperçu", sanitize=False, readonly=True)


# ---------------------------------------------------------------- outils

DELAI_APERCU = timedelta(days=7)


def verifier_heures(h1, h2):
    for h in (h1, h2):
        if not 0 <= (h or 0) < 24:
            raise ValidationError(_("Une heure d'envoi va de 0 h à 23 h 59."))
    if round(h1 or 0, 2) == round(h2 or 0, 2):
        raise ValidationError(_("Les deux heures d'envoi doivent différer."))


def resume_court(texte, longueur=280):
    texte = " ".join((texte or "").split())
    if len(texte) > longueur:
        texte = texte[:longueur].rsplit(" ", 1)[0] + " …"
    return texte
