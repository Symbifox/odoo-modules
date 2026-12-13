# -*- coding: utf-8 -*-
import re
from collections import defaultdict
from datetime import timedelta

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError

from .exposition import (
    NIVEAUX, NOM_LOGICIEL_MIN, RANG, bornes, motif_nom, motif_voisin, noms_d_image, plat, retirer_voisins,
    titre_du_voisin, verdict_version, version_tuple,
)

ETATS_EN_SERVICE = ("active", "to_disconnect")
CVE = re.compile(r"\bCVE-\d{4}-\d{4,}\b", re.I)
# Le projet des tâches de mise à jour ouvertes depuis la veille.
PARAM_PROJET = "bf_flux_hebergement.projet_taches_id"
# Une même faille alertée par une autre liste, dans cette fenêtre : pas deux fois.
FENETRE_DOUBLON = timedelta(days=7)
# Sous cette note de Gen, un élément « touché » n'alerte pas (il est livré si la
# note passe le seuil de la liste, écarté sinon).
NOTE_ALERTE_TOUCHE = 50
NOTES_DE_VERSION = re.compile(r"github\.com/[^/]+/[^/]+/releases\.atom$")
# L'état de notre pile et nos clients exposés : ce que l'Hébergement montre déjà
# à ses seuls usagers.
GROUPE = "hosting_management.group_hosting_manager"
LIBELLES = {
    "touche": "Touché", "possible": "Possible", "corrige": "Corrigé",
    "retire": "Retiré", "hors_pile": "Hors pile",
}
# Des avis Microsoft (Exchange, IIS), absents de notre pile, ont
# été notés 88 à 93 « touche directement les logiciels hébergés » : faute
# d'exposition, Gen devinait notre pile. Mais l'inventaire Hébergement ne recense
# pas tout (Docker, OpenSSH, le noyau de l'hôte) : « hors pile » ne prouve pas
# qu'on ne s'en sert pas, et la consigne de la liste prime.
# Mesuré : « note-le sur son mérite […] comme un logiciel dont
# notre usage est inconnu » faisait SOUS-noter glibc (52 → 37) et OpenSSH (49 → 40),
# urgence perdue : la règle vise la raison, jamais la note.
SYSTEME_PILE = """

Certains éléments portent "exposition_a_notre_pile" : elle est calculée avant \
toi, en Python, en croisant l'élément avec notre inventaire Hébergement. Un \
élément sans ce champ, ou au niveau « Hors pile », est un élément où ce \
rapprochement n'a rien trouvé ; ce n'est PAS une preuve que nous ne \
l'utilisons pas, car l'inventaire ne recense pas tout (Docker, OpenSSH, glibc, \
le noyau des hôtes). Cette règle porte sur ta raison, jamais sur ta note : \
n'écris pas qu'un élément touche nos logiciels ou services hébergés si ni la \
consigne de la liste ni l'exposition ne le disent, mais note-le comme tu \
l'aurais fait sans ce champ, sur son mérite et selon la consigne de la liste. \
Ne baisse ni sa note ni son urgence parce que la liste ne nomme pas le \
logiciel ou que l'inventaire ne le recense pas. Si la consigne de la liste \
nomme le logiciel (Docker, par exemple), c'est la consigne qui compte."""


class HostingSoftware(models.Model):
    _inherit = "hosting.software"

    flux_alias = fields.Text(
        "Noms dans la veille",
        help="Un par ligne : les autres noms sous lesquels une CVE ou un avis "
             "nomme ce logiciel ou ce qu'il embarque (nginx et openresty pour "
             "Nginx Proxy Manager, postgresql pour Odoo). Le nom, le code long "
             "et l'image Docker sont déjà cherchés.")
    flux_ignorer = fields.Boolean(
        "Hors de la veille",
        help="Ne jamais croiser ce logiciel avec la veille (un nom trop courant, "
             "un outil interne).")
    flux_voisins = fields.Text(
        "Produits voisins",
        help="Un par ligne : d'autres produits qu'un avis peut nommer à côté du "
             "nôtre ou en portant notre nom (NGINX Unit pour nginx, ONLYOFFICE "
             "Workspace pour OnlyOffice Docs, Zimbra pour son paquet OnlyOffice). "
             "Leurs noms sont retirés du texte avant d'y chercher le nôtre : s'il "
             "n'y figure plus, l'avis ne nous nomme pas ; s'il y figure encore, "
             "ce logiciel est au plus « possible », jamais « touché », sauf quand le "
             "titre ne nomme que le voisin et que le texte ne cite qu'un de nos "
             "composants (nginx) : hors pile. Des noms "
             "de produits seulement : le détail de l'exposition part au modèle "
             "d'IA. Un nom court et courant plafonne tous les avis qui le "
             "contiennent, et écarte ceux qui le portent au titre.")

    @api.constrains("flux_voisins", "flux_alias", "name", "docker_image")
    def _flux_verifier_voisins(self):
        for log in self:
            if not log.flux_voisins:
                continue
            siens = log._flux_noms() | log._flux_noms(alias=True)
            for nom in log._flux_voisins_declares():
                if len(nom) < NOM_LOGICIEL_MIN:
                    raise ValidationError(_(
                        "« %(nom)s » est trop court pour un produit voisin : il serait "
                        "retiré de n'importe quel texte.", nom=nom))
                # Égal à l'un de nos noms, ou une PARTIE de l'un d'eux (« Proxy » pour
                # Nginx Proxy Manager) : il effacerait notre nom de chaque texte.
                motif = motif_voisin(nom)
                if motif and any(motif.search(n) for n in siens):
                    raise ValidationError(_(
                        "« %(nom)s » est un nom de ce logiciel, pas d'un produit voisin. "
                        "Pour ne jamais croiser ce logiciel avec la veille, cochez "
                        "« Hors de la veille ».", nom=nom))

    def _flux_voisins_declares(self):
        self.ensure_one()
        return [l.strip() for l in (self.flux_voisins or "").splitlines() if l.strip()]

    def _flux_motifs_voisins(self):
        """[(nom, motif)] des produits voisins déclarés."""
        self.ensure_one()
        return [(n, m) for n in self._flux_voisins_declares()
                if len(n) >= NOM_LOGICIEL_MIN and (m := motif_voisin(n))]

    def _flux_noms(self, alias=False):
        """Les noms cherchés dans un élément de veille, normalisés. `alias` : les
        seuls noms déclarés à la main, qui nomment ce que le logiciel EMBARQUE."""
        self.ensure_one()
        declares = {l.strip() for l in (self.flux_alias or "").splitlines() if l.strip()}
        if alias:
            return {plat(n) for n in declares}
        noms = set()
        for lang, _l in self.env["res.lang"].get_installed():
            nom = self.with_context(lang=lang).name or ""
            # « Secrets (transfert sécurisé) » : le nom, sans sa glose.
            noms.add(nom.split("(")[0].strip())
        # Pas le code : « monitoring », « SALON » ou « SECRETS » sont des mots
        # courants, pas des noms de logiciel.
        noms |= noms_d_image(self.docker_image)
        return {plat(n) for n in noms if len(n) >= NOM_LOGICIEL_MIN}


class FluxListe(models.Model):
    _inherit = "bf.flux.liste"

    flux_alerte_touche = fields.Boolean(
        "Alerter dès qu'un élément nous touche",
        help="Un élément dont la version touchée est en service chez nous part "
             "tout de suite aux personnes à alerter qui gèrent l'Hébergement, même "
             "si la liste n'alerte pas autrement et même si Gen ne l'a pas dit "
             "urgent. Gen lit l'exposition : s'il écarte l'élément ou lui donne "
             "moins de 50, rien ne part. Exige donc le tri par IA : sans lui, la "
             "note reste à 0 et rien ne part. À activer liste par liste.")


class FluxElement(models.Model):
    _inherit = "bf.flux.element"

    # Une chaîne de version ne voit pas un correctif rétroporté (NPM 2.17.1 porte
    # les correctifs de nginx 1.31.9 sur un openresty qui affiche 1.31.8.1) : la
    # gestion de l'Hébergement tranche à la main, pour toutes les listes.
    flux_corrige_raison = fields.Char("Corrigé chez nous : pourquoi", readonly=True, copy=False, groups=GROUPE)
    flux_corrige_par = fields.Many2one("res.users", "Tranché par", readonly=True, copy=False, groups=GROUPE)
    flux_corrige_le = fields.Datetime("Tranché le", readonly=True, copy=False, groups=GROUPE)
    # Les services vus exposés au moment de trancher : un service exposé de plus
    # (un nouveau déploiement d'une version touchée) rouvre l'exposition seul.
    flux_corrige_service_ids = fields.Many2many(
        "hosting.service", "bf_flux_element_corrige_service_rel", "element_id", "service_id",
        string="Services tranchés", readonly=True, copy=False, groups=GROUPE)


class FluxRetenue(models.Model):
    _inherit = "bf.flux.retenue"

    exposition = fields.Selection(
        [(n, LIBELLES[n]) for n in NIVEAUX], string="Exposition", readonly=True, index=True,
        groups=GROUPE,
        help="Ce que l'élément touche de notre pile, version installée contre "
             "version touchée. Vide : pas encore évalué.")
    exposition_detail = fields.Char("Exposition, en clair", readonly=True, groups=GROUPE)
    exposition_logiciel_ids = fields.Many2many(
        "hosting.software", "bf_flux_retenue_logiciel_rel", "retenue_id", "software_id",
        string="Logiciels nommés", readonly=True, groups=GROUPE)
    exposition_service_ids = fields.Many2many(
        "hosting.service", "bf_flux_retenue_service_rel", "retenue_id", "service_id",
        string="Services exposés", readonly=True, groups=GROUPE)
    flux_tache_id = fields.Many2one(
        "project.task", string="Tâche de mise à jour", readonly=True, ondelete="set null", groups=GROUPE)
    exposition_partner_ids = fields.Many2many(
        "res.partner", "bf_flux_retenue_exposition_partner_rel", "retenue_id", "partner_id",
        string="Clients exposés", readonly=True, groups=GROUPE)
    flux_corrige_raison = fields.Char(related="element_id.flux_corrige_raison", groups=GROUPE)
    flux_corrige_par = fields.Many2one(related="element_id.flux_corrige_par", groups=GROUPE)
    flux_corrige_le = fields.Datetime(related="element_id.flux_corrige_le", groups=GROUPE)

    # ------------------------------------------------------------ calcul

    @api.model
    def _flux_inventaire(self):
        """[(logiciel, motifs propres, [(alias, motif)], [(voisin, motif)], services
        en service)] pour tous les logiciels suivis."""
        Service = self.env["hosting.service"].sudo()
        services = Service.search([("state", "in", ETATS_EN_SERVICE), ("software_id", "!=", False)])
        par_logiciel = defaultdict(lambda: Service.browse())
        for srv in services:
            par_logiciel[srv.software_id.id] |= srv
        sortie = []
        for logiciel in self.env["hosting.software"].sudo().search([("flux_ignorer", "=", False)]):
            propres = [motif_nom(n) for n in logiciel._flux_noms() if n]
            alias = [(n, motif_nom(n)) for n in sorted(logiciel._flux_noms(alias=True) - logiciel._flux_noms()) if n]
            if propres or alias:
                sortie.append((logiciel, propres, alias, logiciel._flux_motifs_voisins(),
                               par_logiciel.get(logiciel.id, Service.browse())))
        return sortie

    def _flux_evaluer_exposition(self, inventaire=None):
        """Pose l'exposition de chaque retenue, en n'écrivant que ce qui change.
        Rend self. L'inventaire se calcule une fois par passage : le cron des
        livraisons le passe dans le contexte.
        Le détail s'écrit dans la langue de la société, pas dans celle de qui
        relit : une seule langue par base, et pas de réécriture à chaque passe
        quand un gestionnaire anglais relit après le cron."""
        langue = self.env.company.partner_id.lang or self.env.lang
        if langue != self.env.lang:
            self.with_context(lang=langue)._flux_evaluer_exposition(inventaire)
            return self
        if inventaire is None:
            inventaire = self.env.context.get("flux_inventaire")
        if inventaire is None:
            inventaire = self._flux_inventaire()
        decisions = self._flux_decisions()
        for ret in self:
            elem = ret.element_id
            brut = " ".join(filter(None, [elem.titre, elem.resume]))
            texte = plat(brut)
            titre = plat(elem.titre)
            # Les notes de version (« upgrade to 35.0.4 ») ne disent pas une
            # version touchée : une version plus récente n'est pas une faille.
            sources = elem.with_context(active_test=False).source_ids
            lues = [] if sources and all(
                NOTES_DE_VERSION.search(s.url or "") for s in sources) else bornes(brut)
            nommes = []
            for log, propres, alias, voisins, srvs in inventaire:
                # Un produit voisin (NGINX Unit, ONLYOFFICE Workspace) retiré
                # d'abord : on ne cherche notre nom que dans ce qui reste.
                texte_log, voisins_nommes = retirer_voisins(texte, voisins)
                if any(m.search(texte_log) for m in propres):
                    nommes.append((log, srvs, False, voisins_nommes))
                    continue
                # Le texte ne nous trouve que par un composant (nginx) et le titre ne
                # nomme que le voisin (« NGINX Gateway Fabric Vulnerability ») : l'avis
                # porte sur le voisin et le nginx qu'il embarque. Un corps qui nomme
                # notre logiciel lui-même (« ONLYOFFICE Docs before 10.0.1 ») est lu
                # plus haut et n'est jamais écarté par le titre.
                if voisins_nommes and titre_du_voisin(titre, voisins, propres + [m for _n, m in alias]):
                    continue
                par_alias = [n for n, m in alias if m.search(texte_log)]
                if par_alias:
                    nommes.append((log, srvs, par_alias, voisins_nommes))
            vals = ret._flux_exposition_de(nommes, lues)
            decision = ret._flux_decision(decisions)
            exposes = set(vals["exposition_service_ids"][0][2]) if vals["exposition_service_ids"][0][0] == 6 else set()
            if decision and vals["exposition"] in ("touche", "possible") \
                    and exposes <= set(decision.flux_corrige_service_ids.ids):
                # Ni la raison ni la personne : le détail part à Gen, elles restent
                # sur l'élément tranché.
                vals.update({
                    "exposition": "corrige",
                    "exposition_detail": _(
                        "Corrigé chez nous (tranché le %(le)s). Lu : %(lu)s",
                        le=fields.Date.to_string(decision.flux_corrige_le),
                        lu=vals["exposition_detail"] or "")[:250],
                    "exposition_service_ids": [(5, 0, 0)],
                    "exposition_partner_ids": [(5, 0, 0)],
                })
            if ret._flux_exposition_differe(vals):
                ret.write(vals)
        return self

    @api.model
    def _flux_decisions(self):
        """{"elements": {id: élément tranché}, "cves": {CVE: élément tranché}} :
        une décision vaut pour la faille, donc pour l'avis Debian de la même CVE."""
        tranches = self.env["bf.flux.element"].sudo().search([("flux_corrige_le", "!=", False)])
        par_cve = {}
        for elem in tranches.sorted("flux_corrige_le", reverse=True):
            for cve in CVE.findall(" ".join(filter(None, [elem.titre, elem.resume]))):
                par_cve.setdefault(cve.upper(), elem)
        return {"elements": {e.id: e for e in tranches}, "cves": par_cve}

    def _flux_decision(self, decisions=None):
        """L'élément tranché qui vaut pour cette retenue : le sien, sinon celui
        d'une même CVE ; vide sinon."""
        self.ensure_one()
        decisions = decisions or self._flux_decisions()
        elem = decisions["elements"].get(self.element_id.id)
        if elem:
            return elem
        for cve in sorted(self._flux_cves()):
            if cve in decisions["cves"]:
                return decisions["cves"][cve]
        return self.env["bf.flux.element"].sudo().browse()

    def _flux_retenues_concernees(self, cves):
        """Les retenues à relire après une décision : celles de l'élément et
        celles des avis qui citent l'une des mêmes CVE."""
        Element = self.env["bf.flux.element"].sudo()
        elems = self.element_id
        for cve in cves:
            elems |= Element.search(["|", ("titre", "ilike", cve), ("resume", "ilike", cve)], limit=200)
        return elems.retenue_ids

    def _flux_exposition_differe(self, vals):
        self.ensure_one()
        if self.exposition != vals["exposition"] or \
                (self.exposition_detail or False) != (vals["exposition_detail"] or False):
            return True
        for champ in ("exposition_logiciel_ids", "exposition_service_ids", "exposition_partner_ids"):
            commande = vals[champ][0]
            voulus = set(commande[2]) if commande[0] == 6 else set()
            if set(self[champ].ids) != voulus:
                return True
        return False

    def _flux_exposition_de(self, nommes, lues):
        if not nommes:
            return {"exposition": "hors_pile", "exposition_detail": False,
                    "exposition_logiciel_ids": [(5, 0, 0)],
                    "exposition_service_ids": [(5, 0, 0)],
                    "exposition_partner_ids": [(5, 0, 0)]}
        meilleur, phrases = "hors_pile", []
        # Les services exposés au PIRE niveau seulement : un Umami touché ne
        # met pas dans la tâche les Odoo où PostgreSQL n'est que possible.
        exposes = defaultdict(self.env["hosting.service"].sudo().browse)
        for logiciel, services, par_alias, voisins in nommes:
            nom = logiciel.name
            if not services:
                niveau = "retire"
                phrases.append(_("%s : aucun service en service", nom))
            else:
                # Trouvé par un alias (nginx dans le proxy, postgresql sous Odoo) : la
                # version installée est celle de l'hôte, pas du composant nommé. La
                # comparer rendait « corrigé » un nginx 1.22 sous un proxy en 2.12.
                # On compare donc la version RELEVÉE du composant, et sans elle,
                # rien : « possible ».
                par_version = defaultdict(services.browse)
                lue_de = {}
                for srv in services:
                    if par_alias:
                        comp = srv._flux_composant(par_alias)
                        cle = f"{comp.nom} {comp.version}" if comp else ""
                        lue_de[cle] = comp.version if comp else ""
                    else:
                        cle = srv.installed_version_id.version or ""
                        lue_de[cle] = cle
                    par_version[cle] |= srv
                verdicts = {cle: (verdict_version(version_tuple(lue_de[cle]), lues,
                                                  branche_exigee=bool(par_alias)) or "possible")
                            if cle else "possible" for cle in par_version}
                touches = [v for v, d in verdicts.items() if d == "touche"]
                # Un produit voisin nommé dans le même avis : la version lue est
                # peut-être la sienne (Zimbra, ONLYOFFICE Workspace 12.8 contre
                # un Docs 10.0.0). Au plus « possible », jamais « touché ».
                if touches and not voisins:
                    niveau = "touche"
                    for v in touches:
                        exposes["touche"] |= par_version[v]
                elif all(d == "corrige" for d in verdicts.values()):
                    niveau = "corrige"
                else:
                    niveau = "possible"
                    if touches:
                        # Plafonné par un voisin : les seuls services que la version
                        # touchait, comme au niveau « touché ». Tous les services
                        # élargiraient la vue par client et feraient sauter un
                        # « Corrigé chez nous » tranché sur ceux-là.
                        for v in touches:
                            exposes["possible"] |= par_version[v]
                    else:
                        exposes["possible"] |= services
                installees = ", ".join(sorted(v for v in verdicts if v)) or (
                    _("%s, version inconnue", ", ".join(par_alias)) if par_alias else _("version inconnue"))
                if par_alias:
                    installees = f"({installees})"
                phrase = _("%(nom)s %(versions)s sur %(n)s service(s) : %(niveau)s",
                           nom=nom, versions=installees, n=len(services),
                           niveau=dict(self._fields["exposition"]._description_selection(self.env))[niveau].lower())
                if voisins:
                    phrase = _("%(phrase)s (produit voisin nommé : %(voisins)s)",
                               phrase=phrase, voisins=", ".join(voisins))
                phrases.append(phrase)
            if RANG[niveau] < RANG[meilleur]:
                meilleur = niveau
        exposes = exposes[meilleur]
        return {
            "exposition": meilleur,
            "exposition_detail": " ; ".join(phrases)[:250],
            "exposition_logiciel_ids": [(6, 0, [l.id for l, _s, _a, _v in nommes])],
            "exposition_service_ids": [(6, 0, exposes.ids)],
            "exposition_partner_ids": [(6, 0, exposes.partner_id.ids)],
        }

    # ------------------------------------------------------ accroches

    def _flux_juger(self):
        # L'exposition avant le jugement : Gen la lit avec l'élément.
        # En sudo : la règle d'accès garde l'affichage ; le tri, lui, lit tout.
        self.sudo().filtered(lambda r: not r.exposition)._flux_evaluer_exposition()
        return super()._flux_juger()

    def _flux_systeme(self, liste):
        # Ce que l'exposition dit, et ce que son absence ne dit pas.
        return super()._flux_systeme(liste) + SYSTEME_PILE

    def _flux_donnees_ia(self, chapeau=None):
        donnees = super()._flux_donnees_ia(**({"chapeau": chapeau} if chapeau else {}))
        # Logiciels et versions seulement : jamais un nom de client, jamais un service.
        ret = self.sudo()
        if ret.exposition and ret.exposition != "hors_pile":
            # Le détail ne porte que logiciels et versions (une décision humaine
            # n'y met que sa date) : ni client, ni service, ni nom.
            donnees["exposition_a_notre_pile"] = f"{LIBELLES[ret.exposition]} : {ret.exposition_detail or ''}"
        return donnees

    @api.model
    def _flux_evaluer_recents(self, jours=14):
        """Évalue les retenues récentes : à l'installation, et sur demande."""
        retenues = self.sudo().search([
            ("create_date", ">=", fields.Datetime.subtract(fields.Datetime.now(), days=jours))])
        return retenues._flux_evaluer_exposition()

    # ------------------------------------------------------------ alerte

    def _flux_alerter(self):
        """Un élément qui nous TOUCHE alerte sans attendre le créneau, même si
        Gen ne l'a pas dit urgent et même sur une liste sans alerte, derrière
        les mêmes gardes (fraîcheur, plafonds). Seules les personnes qui gèrent
        l'Hébergement la reçoivent : elle dit notre pile. Chacune ne la reçoit
        qu'une fois par élément ou par CVE, toutes listes confondues."""
        # Gen a lu l'exposition avant de noter : sa note est un veto. Un
        # avis « Zimbra … OnlyOffice Package » touchait un OnlyOffice par
        # la version de Zimbra ; Gen l'avait noté 30, « OnlyOffice n'est pas visé ».
        touches = self.sudo().filtered(
            lambda r: r.exposition == "touche" and r.etat == "retenu" and (r.note or 0) >= NOTE_ALERTE_TOUCHE
            and not r.alerte_etat and not r.rattrapage and r.liste_id.flux_alerte_touche)
        res = super()._flux_alerter()
        for ret in touches.filtered(lambda r: not r.alerte_etat).sorted(
                lambda r: r.date_publication or r.create_date):
            cves = ret._flux_cves()
            if not ret.alerte_evenement:
                ret.alerte_evenement = (", ".join(sorted(cves)) or ret.titre or "")[:120]
            gestion = ret.liste_id.alerte_user_ids.filtered(lambda u: u.has_group(GROUPE))
            users = gestion - ret._flux_deja_alertes(cves)
            if not users:
                ret.alerte_etat = "doublon" if gestion else "sans_destinataire"
                continue
            ret = ret.with_context(flux_alerte_destinataires=users.ids, flux_alerte_touche=True)
            ret.alerte_etat = ret._flux_garde_alerte(ret.liste_id) or ret._flux_envoyer_alerte(ret.liste_id)
        return res

    def _flux_cves(self):
        self.ensure_one()
        texte = " ".join(filter(None, [self.titre, self.element_id.resume]))
        return {c.upper() for c in CVE.findall(texte)}

    def _flux_deja_alertes(self, cves):
        """Les usagers déjà alertés pour le même élément ou la même CVE, par
        n'importe quelle liste, dans la fenêtre."""
        self.ensure_one()
        envoyees = self.sudo().search([
            ("id", "!=", self.id), ("alerte_etat", "=", "envoyee"),
            ("alerte_le", ">=", fields.Datetime.now() - FENETRE_DOUBLON)])
        deja = self.env["res.users"]
        for r in envoyees:
            if r.element_id == self.element_id or (cves and cves & r._flux_cves()):
                partenaires = r.alerte_mail_id.recipient_ids or r.liste_id.alerte_user_ids.partner_id
                deja |= self.liste_id.alerte_user_ids.filtered(lambda u, p=partenaires: u.partner_id in p)
        return deja

    def _flux_alerte_pourquoi(self):
        pourquoi = super()._flux_alerte_pourquoi()
        ret = self.sudo()
        # Le détail de la pile seulement dans l'alerte « touché », qui ne part
        # qu'aux personnes qui gèrent l'Hébergement.
        if ret.exposition == "touche" and self.env.context.get("flux_alerte_touche"):
            return _("Touche notre pile : %(detail)s. %(raison)s",
                     detail=ret.exposition_detail or "", raison=pourquoi).strip()
        return pourquoi

    # ------------------------------------------------------------- tâche

    def action_creer_tache(self):
        """Ouvre la tâche de mise à jour d'un élément qui nous touche : une
        seule par élément ; la rouvrir mène à celle qui existe."""
        self.ensure_one()
        if not (self.env.su or self.env.user.has_group(GROUPE)):
            raise AccessError(_("Créer une tâche de mise à jour est réservé à la gestion de l'Hébergement."))
        ret = self.sudo()
        if not ret.flux_tache_id:
            ret.flux_tache_id = self.env["project.task"].create(ret._flux_valeurs_tache())
        return {
            "type": "ir.actions.act_window", "res_model": "project.task",
            "res_id": ret.flux_tache_id.id, "view_mode": "form", "target": "current",
        }

    def _flux_valeurs_tache(self):
        self.ensure_one()
        projet_id = self.env["ir.config_parameter"].sudo().get_param(PARAM_PROJET)
        projet = self.env["project.project"].browse(int(projet_id)).exists() if (projet_id or "").isdigit() \
            else self.env["project.project"]
        if not projet:
            raise UserError(_(
                "Aucun projet pour les tâches de mise à jour : poser l'identifiant du projet "
                "dans le paramètre système « %s ».", PARAM_PROJET))
        elem = self.element_id
        cves = sorted(self._flux_cves())
        logiciels = ", ".join((self.exposition_service_ids.software_id
                               or self.exposition_logiciel_ids).mapped("name"))
        sujet = ", ".join(cves) or elem.titre or ""
        corrigees = sorted({".".join(map(str, v)) for sens, v in bornes(
            " ".join(filter(None, [elem.titre, elem.resume]))) if sens == "avant"})
        lignes = [
            Markup("<p><strong>%s</strong> %s</p>") % (_("Exposition :"), self.exposition_detail or ""),
            Markup("<p><strong>%s</strong> %s</p>") % (
                _("Version corrigée lue dans l'avis :"), ", ".join(corrigees) or _("aucune, à vérifier")),
            Markup("<p><strong>%s</strong> %s</p>") % (
                _("Services :"), ", ".join(self.exposition_service_ids.mapped("display_name")) or "—"),
            Markup('<p><a href="%s">%s</a>%s</p>') % (
                elem._flux_url_lire(), elem.titre or "", f" · {elem.emetteur}" if elem.emetteur else ""),
        ]
        if self.raison:
            lignes.append(Markup("<p><em>Gen : %s</em></p>") % self.raison)
        vals = {
            "name": _("Mise à jour %(logiciels)s : %(sujet)s", logiciels=logiciels, sujet=sujet)[:250],
            "project_id": projet.id,
            "description": Markup("").join(lignes),
            "user_ids": [(6, 0, [self.env.user.id])],
        }
        if len(self.exposition_partner_ids) == 1:
            vals["partner_id"] = self.exposition_partner_ids.id
        return vals

    def action_marquer_corrige(self):
        """Ouvre l'assistant qui tranche : l'élément est corrigé chez nous, pour
        toutes ses retenues, tant qu'on ne le rouvre pas. Un assistant, parce que
        la gestion de l'Hébergement n'écrit pas sur une retenue de flux."""
        self.ensure_one()
        if not (self.env.su or self.env.user.has_group(GROUPE)):
            raise AccessError(_("Trancher l'exposition est réservé à la gestion de l'Hébergement."))
        return {
            "type": "ir.actions.act_window",
            "name": _("Corrigé chez nous"),
            "res_model": "bf.flux.trancher",
            "view_mode": "form",
            "target": "new",
            "context": {"default_retenue_id": self.id},
        }

    def _flux_trancher(self, raison):
        raison = (raison or "").strip()
        if not raison:
            raise UserError(_("Dites pourquoi c'est corrigé chez nous : la décision le garde."))
        for ret in self.sudo():
            ret.element_id.write({"flux_corrige_raison": raison[:200], "flux_corrige_par": self.env.uid,
                                  "flux_corrige_le": fields.Datetime.now(),
                                  "flux_corrige_service_ids": [(6, 0, ret.exposition_service_ids.ids)]})
            ret._flux_retenues_concernees(ret._flux_cves())._flux_evaluer_exposition()

    def action_rouvrir_exposition(self):
        if not (self.env.su or self.env.user.has_group(GROUPE)):
            raise AccessError(_("Trancher l'exposition est réservé à la gestion de l'Hébergement."))
        for ret in self.sudo():
            decision = ret._flux_decision()
            cves = ret._flux_cves() | set(CVE.findall(" ".join(filter(None, [decision.titre, decision.resume]))))
            (ret.element_id | decision).write({
                "flux_corrige_raison": False, "flux_corrige_par": False, "flux_corrige_le": False,
                "flux_corrige_service_ids": [(5, 0, 0)]})
            ret._flux_retenues_concernees({c.upper() for c in cves})._flux_evaluer_exposition()
        return True

    def action_evaluer_exposition(self):
        if not (self.env.su or self.env.user.has_group(GROUPE)):
            raise AccessError(_("Relire l'exposition est réservé à la gestion de l'Hébergement."))
        self.sudo()._flux_evaluer_exposition()
        return True


class FluxTrancher(models.TransientModel):
    _name = "bf.flux.trancher"
    _description = "Trancher l'exposition d'un élément de veille"

    retenue_id = fields.Many2one("bf.flux.retenue", required=True, ondelete="cascade")
    raison = fields.Char(
        "Pourquoi c'est corrigé chez nous", required=True,
        help="Par exemple : correctif rétroporté dans la version installée, "
             "mitigation en place, composant désactivé. Gardé avec la décision.")

    def action_confirmer(self):
        self.ensure_one()
        if not (self.env.su or self.env.user.has_group(GROUPE)):
            raise AccessError(_("Trancher l'exposition est réservé à la gestion de l'Hébergement."))
        self.retenue_id._flux_trancher(self.raison)
        return {"type": "ir.actions.act_window_close"}
