# -*- coding: utf-8 -*-
"""Socle commun des moteurs d'importation Zoho.

Un moteur joue des PHASES dans l'ordre (comptes avant contacts, contacts avant
notes…). Chaque phase lit la source, cherche la fiche Odoo par la table de
correspondance (`bf.zoho.link`), puis crée ou met à jour. Il ne réécrit que ce
qui a changé : une seconde passe sur la même sauvegarde rend « 0 créé, 0 mis à
jour », et c'est le seul contrôle qui prouve l'idempotence.

🔴 Rien ne doit partir par courriel. Trois protections, parce qu'aucune ne
suffit seule :
  1. les drapeaux de contexte (pas d'abonnement, pas de suivi, pas d'envoi
     forcé, pas d'invitation aux participants) ;
  2. `mail.mail` et `ir.mail_server` refusent d'envoyer tant que le contexte
     porte `bf_zoho_import` (voir models/mail_guard.py) : un envoi tenté fait
     échouer la passe au lieu de partir ;
  3. chaque phase compte les `mail_mail` qu'ELLE a créés (identifiants plus
     grands que le dernier au début de la phase, lus dans sa propre
     transaction : ni les courriels des autres usagers ni le ménage du
     planificateur ne faussent le compte) ; s'il y en a un, la phase s'annule.

Une fiche déjà liée ne se réécrit que si sa ligne Zoho a changé depuis la
passe précédente (empreinte gardée dans le lien) : ce qu'on a corrigé dans
Odoo survit à une nouvelle passe de la même sauvegarde.
"""
import collections
import hashlib
import json
import logging
from datetime import datetime

from markupsafe import Markup, escape

from odoo import _
from odoo.exceptions import UserError

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None

_logger = logging.getLogger(__name__)

CTX = {
    "mail_create_nosubscribe": True,
    "mail_create_nolog": True,
    "mail_notify_force_send": False,
    "mail_auto_subscribe_no_notify": True,
    "tracking_disable": True,
    "no_mail_to_attendees": True,
    "dont_notify": True,
    "is_calendar_event_new": False,
}

ETATS = ("created", "updated", "unchanged", "skipped", "parked")


class _Rollback(Exception):
    """Fin volontaire d'un aperçu : tout ce qui a été écrit s'annule."""


class Engine:
    #: identifiant d'application dans `bf.zoho.link`
    app = None
    #: classe de source qui lit le fichier
    source_class = None
    #: phases, dans l'ordre : chaque nom appelle `phase_<nom>()`
    phases = ()
    #: modules de la sauvegarde que le moteur reprend (le reste est listé
    #: comme « non repris » dans le relevé, avec son nombre de lignes)
    modules_repris = ()

    def __init__(self, run, source, apply=False, commit=False):
        self.run_rec = run
        self.source = source
        self.apply = apply
        self.commit = commit and apply
        self.company = run.company_id
        self.env = run.env(context=dict(run.env.context, **CTX,
                                        bf_zoho_import=run.id,
                                        allowed_company_ids=[run.company_id.id]))
        self.Link = self.env["bf.zoho.link"].sudo()
        self.compteurs = collections.OrderedDict()
        self.lignes = []
        self._liens = {}
        self._empreintes = {}
        self._lies_modele = {}
        self.mail_before = self.mail_after = 0
        self.phase = None
        self.zone = self._zone(run)
        self.non_repris = {}

    # ------------------------------------------------------------------
    # Déroulement
    # ------------------------------------------------------------------
    def run(self):
        self.mail_before = self.mail_after = self._file_courriels()
        for nom in self.phases:
            self.phase = nom
            self.compteurs.setdefault(nom, collections.Counter())
            n_lignes = len(self.lignes)
            try:
                # Une phase qui échoue s'annule EN ENTIER, même sans commit
                # (essai, odoo shell) : rien d'elle ne reste dans la
                # transaction, ni fiche ni courriel en file.
                with self.env.cr.savepoint():
                    dernier = self._dernier_courriel()
                    getattr(self, "phase_" + nom)()
                    self.env.flush_all()
                    self._garde_courriels(dernier)
            except Exception:
                # Le relevé partiel ne compte pas ce qui vient d'être annulé.
                self.compteurs[nom] = collections.Counter()
                del self.lignes[n_lignes:]
                self.env.invalidate_all()
                raise
            self.mail_after = self._file_courriels()
            if self.commit:
                self.env.cr.commit()
        self.phase = None
        self._inventaire_non_repris()

    def run_preview(self):
        """Joue TOUT dans un point de sauvegarde, puis l'annule : les comptes
        de l'aperçu sont ceux d'une vraie passe, pas une estimation."""
        try:
            with self.env.cr.savepoint():
                self.run()
                raise _Rollback()
        except _Rollback:
            pass
        self.env.invalidate_all()
        self._liens = {}

    # ------------------------------------------------------------------
    # Garde des courriels
    # ------------------------------------------------------------------
    def _file_courriels(self):
        self.env.cr.execute("SELECT count(*) FROM mail_mail")
        return self.env.cr.fetchone()[0]

    def _dernier_courriel(self):
        self.env.cr.execute("SELECT coalesce(max(id), 0) FROM mail_mail")
        return self.env.cr.fetchone()[0]

    def _garde_courriels(self, dernier):
        self.env.cr.execute("SELECT count(*) FROM mail_mail WHERE id > %s", (dernier,))
        n = self.env.cr.fetchone()[0]
        if n:
            raise UserError(_(
                "Phase %(phase)s queued %(n)s email(s): the phase was cancelled so that "
                "nothing is sent.", phase=self.phase, n=n))

    # ------------------------------------------------------------------
    # Correspondances Zoho → Odoo
    # ------------------------------------------------------------------
    def _charger_liens(self, module):
        if module not in self._liens:
            self.env["bf.zoho.link"].flush_model()
            self.env.cr.execute(
                "SELECT zoho_id, res_model, res_id, fingerprint FROM bf_zoho_link "
                "WHERE app = %s AND zoho_module = %s AND company_id = %s",
                (self.app, module, self.company.id))
            rows = self.env.cr.fetchall()
            self._liens[module] = {z: (m, r) for z, m, r, _f in rows}
            self._empreintes[module] = {z: f for z, _m, _r, f in rows}
        return self._liens[module]

    def _deja_lies(self, model):
        """Fiches de `model` déjà liées à un identifiant de CETTE application
        dans cette société : aucune ne s'adopte pour un autre identifiant."""
        if model not in self._lies_modele:
            self.env["bf.zoho.link"].flush_model()
            self.env.cr.execute(
                "SELECT res_id FROM bf_zoho_link WHERE app = %s AND company_id = %s "
                "AND res_model = %s", (self.app, self.company.id, model))
            self._lies_modele[model] = {r for (r,) in self.env.cr.fetchall()}
        return self._lies_modele[model]

    @staticmethod
    def _empreinte(vals):
        brut = json.dumps(vals, sort_keys=True, default=str, ensure_ascii=False)
        return hashlib.sha1(brut.encode()).hexdigest()

    def _marquer(self, module, zoho_id, empreinte):
        self._charger_liens(module)
        if self._empreintes[module].get(zoho_id) == empreinte:
            return
        self.env["bf.zoho.link"].flush_model()
        self.env.cr.execute(
            "UPDATE bf_zoho_link SET fingerprint = %s WHERE app = %s AND zoho_module = %s "
            "AND zoho_id = %s AND company_id = %s",
            (empreinte, self.app, module, zoho_id, self.company.id))
        self.env["bf.zoho.link"].invalidate_model(["fingerprint"])
        self._empreintes[module][zoho_id] = empreinte

    def mettre_a_jour(self, module, zoho_id, rec, vals, ecrire=None, avec=None):
        """Met à jour une fiche liée SEULEMENT si sa ligne Zoho a changé depuis
        la passe qui l'a posée. Sinon on n'y touche pas : une piste convertie,
        une adresse corrigée ou une étape avancée dans Odoo restent telles.
        Une fiche ADOPTÉE (sans empreinte : import de septembre, ou lien posé
        avant les empreintes) n'est que complétée : ses champs vides se
        remplissent, ce qu'on y a corrigé depuis reste.
        `avec` : valeurs écrites dans la MÊME écriture, s'il y en a une.
        Rend vrai si la fiche a changé."""
        empreinte = self._empreinte(vals)
        self._charger_liens(module)
        connue = self._empreintes[module].get(zoho_id)
        if connue == empreinte:
            return False
        if not connue:
            change = self.completer(rec, vals, avec)
        elif ecrire:
            change = ecrire(rec, vals)
        else:
            change = self.ecrire(rec, vals, avec)
        self._marquer(module, zoho_id, empreinte)
        return change

    def completer(self, rec, vals, avec=None):
        """N'écrit que les champs vides de la fiche. Le parent et le type
        d'abord : la synchro d'adresse du parent passerait sinon par-dessus."""
        manque = {k: v for k, v in vals.items() if v and not rec[k]}
        change = False
        tete = {k: manque.pop(k) for k in ("parent_id", "type") if k in manque}
        if tete:
            change |= self.ecrire(rec, tete, avec)
        change |= self.ecrire(rec, manque, avec)
        return change

    def lien(self, module, zoho_id):
        """L'enregistrement Odoo lié, ou None. Un lien vers une fiche
        supprimée depuis compte comme absent."""
        if not zoho_id:
            return None
        cible = self._charger_liens(module).get(zoho_id)
        if not cible:
            return None
        rec = self.env[cible[0]].browse(cible[1]).exists()
        return rec or None

    def lien_ou_ancien(self, module, zoho_id, ancien):
        """`lien()`, sinon `ancien()` : une fiche posée par une importation
        d'AVANT ce module (script de septembre 2026), adoptée dans la table."""
        rec = self.lien(module, zoho_id)
        if rec is None and zoho_id and ancien is not None:
            rec = ancien()
            if rec:
                # 🔴 Jamais une fiche déjà liée à un AUTRE identifiant : deux
                # articles au même SKU, deux personnes au même courriel
                # générique finiraient sur une seule fiche.
                deja = self._deja_lies(rec._name)
                rec = rec.filtered(lambda r: r.id not in deja)[:1]
            if rec:
                self.lier(module, zoho_id, rec)
            else:
                rec = None
        return rec

    def lier(self, module, zoho_id, record, empreinte=None):
        self.Link._store(self.app, module, zoho_id, record, self.company, self.run_rec,
                         fingerprint=empreinte)
        self._charger_liens(module)[zoho_id] = (record._name, record.id)
        self._empreintes[module][zoho_id] = empreinte or None
        if record._name in self._lies_modele:
            self._lies_modele[record._name].add(record.id)

    def poser(self, module, zoho_id, model, vals, ancien=None, apres_creation=None,
              a_la_creation=None):
        """Crée ou met à jour la fiche liée à `zoho_id`. Rend (record, état).
        `a_la_creation` : valeurs posées à la création seulement, hors empreinte."""
        rec = self.lien_ou_ancien(module, zoho_id, ancien)
        if rec is not None:
            etat = "updated" if self.mettre_a_jour(module, zoho_id, rec, vals) else "unchanged"
        else:
            rec = self.env[model].create(dict(vals, **(a_la_creation or {})))
            self.lier(module, zoho_id, rec, self._empreinte(vals))
            etat = "created"
            if apres_creation:
                apres_creation(rec)
        self.compter(etat)
        return rec, etat

    def ecrire(self, rec, vals, avec=None):
        """N'écrit que les valeurs qui changent. Rend vrai si quelque chose a
        changé. Les commandes x2many s'écrivent si elles ajoutent un lien
        absent (4) ; les autres sont comparées en liste d'ids."""
        diff = {}
        for champ, val in vals.items():
            field = rec._fields.get(champ)
            if field is None:
                continue
            actuel = rec[champ]
            if field.type in ("many2one",):
                if (actuel.id or False) != (val or False):
                    diff[champ] = val
            elif field.type in ("one2many", "many2many"):
                ids = set(actuel.ids)
                for cmd in val or []:
                    if cmd[0] == 4 and cmd[1] not in ids:
                        diff[champ] = val
                        break
                    if cmd[0] == 6 and set(cmd[2]) != ids:
                        diff[champ] = val
                        break
            elif field.type == "float":
                if abs((actuel or 0.0) - (val or 0.0)) > 1e-6:
                    diff[champ] = val
            elif field.type == "html":
                # Comparer à la forme STOCKÉE (assainie), sinon chaque passe
                # « met à jour » un texte qui n'a pas changé.
                if (actuel or "") != (field.convert_to_cache(val, rec) or ""):
                    diff[champ] = val
            elif field.type in ("char", "text", "selection"):
                if (actuel or False) != (val or False):
                    diff[champ] = val
            elif field.type in ("date", "datetime"):
                if actuel != (field.convert_to_cache(val, rec) if val else False):
                    diff[champ] = val
            else:
                if actuel != val:
                    diff[champ] = val
        if diff:
            _logger.debug("Zoho import: %s changes %s", rec, sorted(diff))
            rec.write(dict(diff, **(avec or {})))
        return bool(diff)

    # ------------------------------------------------------------------
    # Relevé
    # ------------------------------------------------------------------
    def compter(self, etat, n=1):
        self.compteurs.setdefault(self.phase, collections.Counter())[etat] += n

    def noter(self, niveau, message, module=None, zoho_id=None, record=None):
        self.lignes.append({
            "phase": self.phase or "-",
            "level": niveau,
            "message": message,
            "zoho_module": module or False,
            "zoho_id": zoho_id or False,
            "res_model": record._name if record else False,
            "res_id": record.id if record else False,
        })

    def ecarter(self, message, module=None, zoho_id=None):
        """Mis de côté : rien n'est créé, et le relevé le nomme."""
        self.compter("parked")
        self.noter("parked", message, module, zoho_id)

    def sauter(self, message=None, module=None, zoho_id=None):
        self.compter("skipped")
        if message:
            self.noter("warning", message, module, zoho_id)

    def flush_lines(self):
        Line = self.run_rec.env["bf.zoho.import.line"].sudo()
        # En aperçu, les fiches ont disparu avec le point de sauvegarde : on
        # garde le message, pas un lien vers une fiche qui n'existe plus.
        lignes = self.lignes
        if not self.apply:
            lignes = [dict(v, res_model=False, res_id=False) for v in lignes]
        for lot in range(0, len(lignes), 500):
            Line.create([dict(v, import_id=self.run_rec.id) for v in lignes[lot:lot + 500]])
        self.lignes = []

    def _inventaire_non_repris(self):
        try:
            presents = self.source.modules()
        except Exception:  # noqa: BLE001
            return
        self.non_repris = {m: n for m, n in presents.items()
                           if n and m not in self.modules_repris}

    def report_html(self, partial=False):
        titre = _("Preview: nothing has been written.") if not self.apply else \
            _("Import applied.")
        if partial:
            titre = _("Partial report up to the failure.")
        h = Markup("<p><b>%s</b></p>") % titre
        h += Markup("<table class='table table-sm o_bf_zoho_report'><thead><tr><th>%s</th>") % _("Phase")
        noms = {"created": _("Created"), "updated": _("Updated"), "unchanged": _("Unchanged"),
                "skipped": _("Skipped"), "parked": _("Set aside")}
        for e in ETATS:
            h += Markup("<th class='text-end'>%s</th>") % noms[e]
        h += Markup("</tr></thead><tbody>")
        for phase, c in self.compteurs.items():
            h += Markup("<tr><td>%s</td>") % phase
            for e in ETATS:
                h += Markup("<td class='text-end'>%s</td>") % (c.get(e, 0) or "")
            h += Markup("</tr>")
        h += Markup("</tbody></table>")
        h += Markup("<p>%s</p>") % _("Email queue: %(a)s before, %(b)s after.",
                                     a=self.mail_before, b=self.mail_after)
        avert = [l for l in self.lignes if l["level"] != "info"]
        if avert:
            # Regroupés par message : 80 appels orphelins font UNE ligne.
            groupes = collections.Counter((l["phase"], l["message"]) for l in avert)
            h += Markup("<p><b>%s</b></p><ul>") % _("%s point(s) to review (see Details).", len(avert))
            for (phase, message), n in groupes.most_common(40):
                h += Markup("<li>[%s] %s%s</li>") % (phase, message, Markup(" &#215; %s") % n if n > 1 else "")
            h += Markup("</ul>")
        if self.non_repris:
            h += Markup("<p><b>%s</b></p><ul>") % _("Present in the backup, not imported:")
            for m, n in sorted(self.non_repris.items()):
                h += Markup("<li>%s : %s</li>") % (m, n)
            h += Markup("</ul>")
        return h

    # ------------------------------------------------------------------
    # Aides de conversion
    # ------------------------------------------------------------------
    def _zone(self, run):
        # Jamais le fuseau de la personne qui clique : l'aperçu et
        # l'importation, lancés par deux personnes, décaleraient les heures.
        nom = run.timezone or getattr(self.source, "timezone", None) \
            or run.company_id.partner_id.tz or run.create_uid.tz or "UTC"
        if ZoneInfo is None:
            return None
        try:
            return ZoneInfo(nom)
        except Exception:  # noqa: BLE001
            raise UserError(_("Unknown time zone: %s", nom))

    def dt_utc(self, valeur):
        """Date et heure NAÏVES de Zoho (fuseau de l'organisation) → UTC naïf.
        Sans conversion, tout l'historique glisse de quatre ou cinq heures."""
        valeur = (valeur or "").strip() if isinstance(valeur, str) else valeur
        if not valeur:
            return False
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
            try:
                d = datetime.strptime(valeur[:19], fmt)
            except ValueError:
                continue
            if self.zone is not None:
                d = d.replace(tzinfo=self.zone).astimezone(ZoneInfo("UTC")).replace(tzinfo=None)
            return d
        return False

    @staticmethod
    def html_texte(texte):
        """Texte brut de Zoho → HTML sûr, sauts de ligne conservés."""
        return Markup("<br/>").join(escape(l) for l in (texte or "").split("\n"))
