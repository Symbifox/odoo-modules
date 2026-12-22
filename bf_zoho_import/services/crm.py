# -*- coding: utf-8 -*-
"""Moteur Zoho CRM : carnet d'adresses, pistes, opportunités, produits et
historique (notes, appels, tâches, courriels, rencontres).

Né d'un script d'importation éprouvé sur une vraie sauvegarde (des milliers
d'organisations, de personnes et de rencontres), avec ce que ce script ne
tenait pas :

* l'historique se réimportait en double à chaque passe (aucune clé sur les
  notes, appels, tâches) : chacun est maintenant lié à sa ligne Zoho ;
* le texte de Zoho était collé tel quel dans du HTML : il est échappé ;
* une personne rattachée à sa société recevait l'ADRESSE de la société
  (`res.partner._fields_sync` recopie l'adresse du parent sur un type
  « contact ») : des centaines d'adresses perdues sur une base réelle. Une personne dont
  l'adresse diffère de celle de sa société devient une « autre adresse » et
  garde la sienne ;
* les pays et régions arrivent en plusieurs graphies (« CANADA », « QC »,
  « QUÉBEC », « Quebec ») : comparés sur une forme normalisée.

Les en-têtes sont reconnus en français (mesurés sur une vraie sauvegarde) et
en anglais (libellés standard de Zoho, non éprouvés sur une vraie sauvegarde
anglaise : une colonne requise absente arrête la passe et nomme les colonnes
vues).
"""
from datetime import timedelta

from markupsafe import Markup

from odoo import _
from odoo.exceptions import ValidationError

from .engine import Engine
from .source import CrmBackupSource, lignes, norm

ID = ["Id de l'enregistrement", "Record Id", "Id"]

A_ACCOUNTS = {
    "id": ID,
    "name": ["Nom du Compte", "Account Name"],
    "phone": ["Téléphone", "Phone"],
    "fax": ["Télécopie", "Fax"],
    "website": ["Site Web", "Website"],
    "description": ["Description"],
    "parent": ["Société Mère du Compte.id", "Parent Account.id"],
    "street": ["Rue de facturation", "Billing Street"],
    "city": ["Ville de facturation", "Billing City"],
    "state": ["Région de facturation", "Billing State"],
    "zip": ["Code postal de facturation", "Billing Code"],
    "country": ["Pays de facturation", "Billing Country"],
}
A_VENDORS = {
    "id": ID,
    "name": ["Nom du Fournisseur", "Vendor Name"],
    "phone": ["Téléphone", "Phone"],
    "email": ["E-mail", "Email"],
    "website": ["Site Web", "Website"],
    "description": ["Description"],
    "street": ["Rue", "Street"],
    "city": ["Ville", "City"],
    "state": ["Région", "State"],
    "zip": ["Code postal", "Zip Code"],
    "country": ["Pays", "Country"],
}
A_CONTACTS = {
    "id": ID,
    "first": ["Prénom", "First Name"],
    "last": ["Nom", "Last Name"],
    "full": ["Nom complet", "Full Name"],
    "account": ["Nom du Compte.id", "Account Name.id"],
    "vendor": ["Nom du Fournisseur.id", "Vendor Name.id"],
    "email": ["E-mail", "Email"],
    "title": ["Titre", "Title"],
    "phone": ["Téléphone", "Phone"],
    "mobile": ["Portable", "Mobile"],
    "description": ["Description"],
    "street": ["Rue de correspondance", "Mailing Street"],
    "city": ["Ville de correspondance", "Mailing City"],
    "state": ["Région de correspondance", "Mailing State"],
    "zip": ["Code postal de correspondance", "Mailing Zip"],
    "country": ["Pays de correspondance", "Mailing Country"],
}
A_LEADS = {
    "id": ID,
    "company": ["Société", "Company"],
    "first": ["Prénom", "First Name"],
    "last": ["Nom", "Last Name"],
    "full": ["Nom complet", "Full Name"],
    "title": ["Titre", "Title"],
    "email": ["E-mail", "Email"],
    "phone": ["Téléphone", "Phone"],
    "mobile": ["Portable", "Mobile"],
    "website": ["Site Web", "Website"],
    "source": ["Origine du Prospect", "Lead Source"],
    "status": ["Statut du Prospect", "Lead Status"],
    "description": ["Description"],
    "converted": ["Est converti", "Is Converted"],
    "street": ["Rue", "Street"],
    "city": ["Ville", "City"],
    "state": ["Région", "State"],
    "zip": ["Code postal", "Zip Code"],
    "country": ["Pays", "Country"],
}
A_DEALS = {
    "id": ID,
    "name": ["Nom de l'Opportunité", "Deal Name"],
    "amount": ["Montant", "Amount"],
    "closing": ["Date de clôture", "Closing Date"],
    "account": ["Nom du Compte.id", "Account Name.id"],
    "contact": ["Nom du Contact.id", "Contact Name.id"],
    "stage": ["Étape", "Stage"],
    "probability": ["Probabilité", "Probability (%)", "Probability"],
    "description": ["Description"],
    "lost_reason": ["Raison de la perte", "Reason For Loss"],
}
A_PRODUCTS = {
    "id": ID,
    "name": ["Nom de Produit", "Product Name"],
    "code": ["Code Produit", "Product Code"],
    "price": ["Prix unitaire", "Unit Price"],
    "active": ["Produit Actif", "Product Active"],
    "description": ["Description"],
}
A_NOTES = {
    "id": ID,
    "title": ["Titre de la remarque", "Note Title"],
    "content": ["Contenu de la remarque", "Note Content"],
    "parent": ["ID de parent.id", "Parent ID.id"],
    "parent_module": ["Parent Id.Module", "Parent ID.Module"],
    "created": ["Heure de création", "Created Time"],
}
A_CALLS = {
    "id": ID,
    "subject": ["Objet", "Subject"],
    "type": ["Type d'Appel", "Call Type"],
    "purpose": ["Objectif de l'appel", "Call Purpose"],
    "contact": ["Nom du contact.id", "Contact Name.id"],
    "related": ["Relatif à.id", "Related To.id"],
    "start": ["Heure de Début de l'Appel", "Call Start Time"],
    "duration": ["Durée de l'Appel", "Call Duration"],
    "result": ["Résultat de l'Appel", "Call Result"],
    "description": ["Description"],
    "created": ["Heure de création", "Created Time"],
}
A_TASKS = {
    "id": ID,
    "subject": ["Objet", "Subject"],
    "due": ["Date d'échéance", "Due Date"],
    "contact": ["Nom du contact.id", "Contact Name.id"],
    "related": ["Relatif à.id", "Related To.id"],
    "status": ["État", "Status"],
    "priority": ["Priorité", "Priority"],
    "description": ["Description"],
    "created": ["Heure de création", "Created Time"],
}
A_EMAILS = {
    "id": ID,
    "subject": ["Objet", "Subject"],
    "record": ["Nom de l'enregistrement.id", "Record Name.id"],
    "module": ["Module"],
    "to": ["Envoyé à", "Sent To", "To"],
    "cc": ["Cc"],
    "from": ["Expéditeur", "From"],
    "sent": ["Envoyé le", "Sent Time", "Sent On"],
    "created": ["Heure de création", "Created Time"],
    "status": ["État", "Status"],
}
A_MEETINGS = {
    "id": ID,
    "title": ["Titre", "Title"],
    "location": ["Emplacement", "Location", "Lieu de la réunion", "Venue"],
    "contact": ["Nom du contact.id", "Contact Name.id"],
    "related": ["Relatif à.id", "Related To.id"],
    "host": ["Hôte.id", "Host.id"],
    "description": ["Description"],
    "allday": ["Toute la journée", "All day"],
    "start": ["De", "From"],
    "end": ["Au", "To"],
}
A_INVITEES = {
    "id": ID,
    "event": ["Titre.id", "Title.id"],
    "who": ["Nom du Participant.id", "Participant Name.id"],
    "who_module": ["Participant Name.Module"],
    "email": ["E-mail", "Email"],
}
A_USERS = {
    "id": ID,
    "email": ["E-mail", "Email"],
}

#: modules Zoho dont une fiche peut porter de l'historique, dans l'ordre où on
#: cherche un identifiant de parent inconnu
CIBLES = ("Contacts", "Accounts", "Leads", "Potentials", "Deals", "Vendors", "Meetings", "Events")
ALIAS_MODULE = {"Events": "Meetings", "Deals": "Potentials"}

VRAI = {"true", "vrai", "1", "yes", "oui"}
PAYS_ALIAS = {"usa": "US", "u.s.a.": "US", "united states of america": "US",
              "etats-unis": "US", "uk": "GB", "angleterre": "GB"}


def site(v):
    v = (v or "").strip()
    if not v:
        return False
    return v if v.startswith(("http://", "https://")) else "https://" + v


CHAMPS_ADRESSE = ("street", "city", "zip", "country_id", "state_id")


class CrmEngine(Engine):
    app = "crm"
    source_class = CrmBackupSource
    # Les notes en DERNIER : Zoho en pose aussi sur un appel ou une rencontre,
    # qui doivent déjà être là.
    phases = ("accounts", "parents", "vendors", "contacts", "leads", "deals", "products",
              "meetings", "invitees", "calls", "tasks", "emails", "notes")
    modules_repris = ("Accounts", "Vendors", "Contacts", "Leads", "Potentials", "Deals",
                      "Products", "Meetings", "Events", "Invitees", "Notes", "Calls",
                      "Tasks", "Emails", "Users",
                      # pièces de relation, lues indirectement ou sans objet en Odoo
                      "ConvertedLeadRecords")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        env = self.env
        self.P = env["res.partner"]
        # Sociétés laissées SANS adresse par leur propre phase (voir
        # `_retablir_adresses_societes`).
        self.sans_adresse = set()
        # Fiches partagées (sans société) ou de la société de l'importation.
        self.dom_societe = [("company_id", "in", [False, self.company.id])]
        tag = env["res.partner.category"].search([("name", "=", "Zoho")], limit=1)
        self.etiquette = tag
        self._tag_name = "Zoho"
        self.pays = {}
        for c in env["res.country"].search([]):
            self.pays[norm(c.name)] = c.id
            self.pays[norm(c.code)] = c.id
        for alias, code in PAYS_ALIAS.items():
            cid = self.pays.get(norm(code))
            if cid:
                self.pays[norm(alias)] = cid
        self.regions = {}
        for s in env["res.country.state"].search([]):
            self.regions[(s.country_id.id, norm(s.name))] = s.id
            self.regions[(s.country_id.id, norm(s.code))] = s.id
        self.users_par_zoho = {}
        self._lies = None
        #: adresse ZOHO de chaque société importée (id Odoo → valeurs) : c'est
        #: contre elle, pas contre la copie d'Odoo, qu'on juge un contact
        self.adresses_zoho = {}

    # ------------------------------------------------------------------
    # Aides
    # ------------------------------------------------------------------
    def tag(self):
        if not self.etiquette:
            self.etiquette = self.env["res.partner.category"].create({"name": self._tag_name})
        return self.etiquette

    def adresse(self, row):
        pid = self.pays.get(norm(row.get("country")), False)
        region = row.get("state")
        sid = False
        if region:
            if pid:
                sid = self.regions.get((pid, norm(region)), False)
            else:
                # Pays absent (fréquent dans une vraie sauvegarde) : la région
                # seule le donne, si elle ne désigne qu'un pays.
                trouves = {c for (c, n), s in self.regions.items() if n == norm(region)}
                if len(trouves) == 1:
                    pid = trouves.pop()
                    sid = self.regions[(pid, norm(region))]
        return {
            "street": row.get("street") or False,
            "city": row.get("city") or False,
            "zip": row.get("zip") or False,
            "country_id": pid,
            "state_id": sid,
        }

    @staticmethod
    def _cle_adresse(vals):
        return (norm(vals.get("street") or ""), norm((vals.get("zip") or "").replace(" ", "")),
                norm(vals.get("city") or ""))

    def nom_personne(self, row):
        return row.get("full") or " ".join(x for x in (row.get("first"), row.get("last")) if x)

    def ancien_partenaire(self, zoho_id):
        """Fiche posée par le script de septembre 2026 : `ref` = id Zoho."""
        return lambda: self.P.with_context(active_test=False).search(
            [("ref", "=", zoho_id)] + self.dom_societe, limit=1)

    def cible(self, zoho_id, module=None):
        """Fiche Odoo qui porte l'historique d'un identifiant Zoho."""
        if not zoho_id:
            return None
        if module in ("Calls", "Tasks", "Emails", "Notes"):
            # Zoho pose aussi des notes sur un appel : elles vont sur la fiche
            # qui porte l'appel (l'appel lui-même est un message du chatter).
            msg = self.lien(module, zoho_id)
            if msg is not None and msg._name == "mail.message" and msg.model and msg.res_id:
                return self.env[msg.model].browse(msg.res_id).exists() or None
            return None
        modules = [ALIAS_MODULE.get(module, module)] if module else []
        modules += [ALIAS_MODULE.get(m, m) for m in CIBLES if ALIAS_MODULE.get(m, m) not in modules]
        for m in modules:
            rec = self.lien(m, zoho_id)
            if rec is not None and rec._name in ("res.partner", "crm.lead", "calendar.event"):
                return rec
        ancien = self.P.with_context(active_test=False).search(
            [("ref", "=", zoho_id)] + self.dom_societe, limit=1)
        return ancien or None

    def _messages_lies(self):
        if self._lies is None:
            self.env.cr.execute("SELECT res_id FROM bf_zoho_link WHERE res_model = 'mail.message' "
                                "AND company_id = %s", (self.company.id,))
            self._lies = {r for (r,) in self.env.cr.fetchall()}
        return self._lies

    def lier(self, module, zoho_id, record, empreinte=None):
        super().lier(module, zoho_id, record, empreinte)
        if record._name == "mail.message" and self._lies is not None:
            self._lies.add(record.id)

    def poster(self, module, zoho_id, rec, corps, quand, sujet):
        """Note interne datée, liée à sa ligne Zoho, sans notifier personne."""
        def ancien():
            # Historique posé par le script de septembre : même fiche, même
            # sujet, même date. 🔴 Jamais un message déjà lié : deux notes de
            # la même minute sur la même fiche s'adoptaient l'une l'autre (des
            # notes et des appels perdus sur une vraie sauvegarde).
            if not quand:
                return None
            cands = self.env["mail.message"].search([
                ("model", "=", rec._name), ("res_id", "=", rec.id),
                ("subject", "=", sujet), ("date", "=", quand)], order="id")
            libres = cands.filtered(lambda m: m.id not in self._messages_lies())
            return libres[:1] or None
        existant = self.lien_ou_ancien(module, zoho_id, ancien)
        if existant is not None:
            # L'historique ne se réécrit pas : une note déjà versée (par ce
            # module ou par le script de septembre) reste telle quelle.
            self.compter("unchanged")
            return existant
        msg = rec.message_post(body=corps, subject=sujet, subtype_xmlid="mail.mt_note",
                               message_type="comment")
        if quand:
            # `message_post` ne prend pas la date : sans cette écriture, tout
            # l'historique importé porte la date du jour.
            self.env.flush_all()
            self.env.cr.execute("UPDATE mail_message SET date = %s WHERE id = %s", (quand, msg.id))
            msg.invalidate_recordset(["date"])
        self.lier(module, zoho_id, msg)
        self.compter("created")
        return msg

    @staticmethod
    def details(titre, paires, description):
        corps = Markup("<p><b>%s</b></p>") % titre
        items = [(k, v) for k, v in paires if v]
        if items:
            corps += Markup("<ul>%s</ul>") % Markup("").join(
                Markup("<li>%s : %s</li>") % (k, v) for k, v in items)
        if description:
            corps += Markup("<p>%s</p>") % Engine.html_texte(description)
        return corps

    # ------------------------------------------------------------------
    # Carnet d'adresses
    # ------------------------------------------------------------------
    def phase_accounts(self):
        for row in lignes(self.source, "Accounts", A_ACCOUNTS, requis=("id", "name")):
            zid, nom = row.get("id"), row.get("name")
            if not zid or not nom:
                self.sauter(_("Account without ID or name skipped."), "Accounts", zid)
                continue
            vals = {
                "name": nom,
                "is_company": True,
                "phone": row.get("phone") or False,
                "website": site(row.get("website")),
                "comment": self.html_texte(row.get("description")) if row.get("description") else False,
            }
            vals.update(self.adresse(row))
            rec, _etat = self.poser("Accounts", zid, "res.partner", vals, self.ancien_partenaire(zid),
                                    a_la_creation=self.etiquetage())
            self._noter_adresse(rec, row)

    def etiquetage(self):
        """L'étiquette « Zoho » se pose à la création, hors de l'empreinte :
        la recréer changerait toutes les empreintes et réécrirait tout."""
        return {"category_id": [(4, self.tag().id)]}

    def _noter_adresse(self, rec, row):
        self.adresses_zoho[rec.id] = self.adresse(row)
        if not any(rec[f] for f in CHAMPS_ADRESSE):
            self.sans_adresse.add(rec.id)

    def phase_parents(self):
        """Société mère d'un compte : posée une fois tous les comptes en place."""
        for row in lignes(self.source, "Accounts", A_ACCOUNTS, requis=("id",)):
            if not row.get("parent"):
                continue
            rec = self.lien("Accounts", row.get("id"))
            mere = self.lien("Accounts", row.get("parent"))
            if rec is None or mere is None or rec == mere:
                self.sauter(_("Parent account not found."), "Accounts", row.get("id"))
                continue
            if rec.parent_id == mere:
                self.compter("unchanged")
            elif rec.parent_id:
                self.sauter(_("%(a)s keeps its parent %(b)s.", a=rec.name, b=rec.parent_id.name),
                            "Accounts", row.get("id"))
            else:
                # 🔴 Une société rattachée reçoit l'adresse de sa mère si elle
                # est de type « contact » : on garde la sienne.
                adr = {f: rec[f] for f in ("street", "street2", "city", "zip")}
                adr.update(country_id=rec.country_id.id, state_id=rec.state_id.id)
                try:
                    with self.env.cr.savepoint():
                        rec.write({"parent_id": mere.id})
                except ValidationError:
                    # Deux comptes qui se désignent l'un l'autre.
                    self.sauter(_("%(a)s: parent %(b)s would make a loop; not set.",
                                  a=rec.name, b=mere.name), "Accounts", row.get("id"))
                    continue
                if any(adr.values()):
                    self.ecrire(rec, adr)
                self.compter("updated")

    def phase_vendors(self):
        for row in lignes(self.source, "Vendors", A_VENDORS, requis=("id", "name")):
            zid, nom = row.get("id"), row.get("name")
            if not zid or not nom:
                self.sauter(_("Vendor without ID or name skipped."), "Vendors", zid)
                continue
            vals = {
                "name": nom,
                "is_company": True,
                "email": row.get("email") or False,
                "phone": row.get("phone") or False,
                "website": site(row.get("website")),
                "comment": self.html_texte(row.get("description")) if row.get("description") else False,
            }
            vals.update(self.adresse(row))
            rec, _etat = self.poser("Vendors", zid, "res.partner", vals, self.ancien_partenaire(zid),
                                    a_la_creation=self.etiquetage())
            # Le rang monte tout seul avec chaque facture : on ne le pose que
            # s'il est nul, sinon chaque passe le « corrige ».
            if "supplier_rank" in self.P._fields and not rec.supplier_rank:
                rec.write({"supplier_rank": 1})
            self._noter_adresse(rec, row)

    def phase_contacts(self):
        for row in lignes(self.source, "Contacts", A_CONTACTS, requis=("id",)):
            zid, nom = row.get("id"), self.nom_personne(row)
            if not zid or not nom:
                self.sauter(_("Contact without ID or name skipped."), "Contacts", zid)
                continue
            # Zoho rattache un contact SOIT à un compte, SOIT à un fournisseur.
            parent = self.lien("Accounts", row.get("account")) or self.lien("Vendors", row.get("vendor"))
            adr = self.adresse(row)
            vals = {
                "name": nom,
                "is_company": False,
                "function": row.get("title") or False,
                "email": row.get("email") or False,
                "phone": row.get("phone") or False,
                "mobile": row.get("mobile") or False,
                "comment": self.html_texte(row.get("description")) if row.get("description") else False,
            }
            rec = self.lien_ou_ancien("Contacts", zid, self.ancien_partenaire(zid))
            if parent is not None:
                propre = any(adr[f] for f in ("street", "city", "zip"))
                adr_parent = self.adresses_zoho.get(parent.id) or {
                    "street": parent.street, "zip": parent.zip, "city": parent.city}
                differe = propre and self._cle_adresse(adr) != self._cle_adresse(adr_parent)
                if rec is not None and rec.parent_id and rec.parent_id != parent:
                    # Rattachée ailleurs à la main depuis : on ne l'écrase pas,
                    # ni son adresse.
                    adr = {}
                    self.noter("warning", _("%(a)s keeps its company %(b)s.", a=nom,
                                            b=rec.parent_id.name), "Contacts", zid, rec)
                else:
                    vals["parent_id"] = parent.id
                    if differe:
                        # 🔴 Type « contact » + parent = l'adresse du parent
                        # écrase la sienne. Une adresse propre survit en
                        # « autre adresse ».
                        vals["type"] = "other"
                    else:
                        # Même adresse que la société (ou aucune) : c'est
                        # celle de la société qui fait foi. La reposer, dans
                        # une autre graphie, la réécrirait à chaque passe.
                        adr = {}
            vals.update(adr)
            if rec is None:
                rec, _etat = self.poser("Contacts", zid, "res.partner", vals,
                                        a_la_creation=self.etiquetage())
            else:
                self.compter("updated" if self.mettre_a_jour("Contacts", zid, rec, vals,
                                                             self._ecrire_contact) else "unchanged")
            if vals.get("type") == "other" and rec.type == "other":
                self.noter("info", _("%s keeps an address of its own.", nom), "Contacts", zid, rec)
        self._retablir_adresses_societes()

    def _retablir_adresses_societes(self):
        """🔴 Odoo donne à une société SANS adresse celle de son premier
        contact (`res.partner._handle_first_contact_creation`). Zoho dit
        qu'elle n'en a pas : on la lui rend vide, sinon la passe suivante
        « corrige » 144 sociétés et retourne le type de leurs contacts."""
        # 🔴 Seulement celles que leur phase a laissées vides : une adresse
        # saisie dans Odoo sur une société que Zoho laisse vide reste.
        for pid in sorted(self.sans_adresse):
            if any(self.adresses_zoho.get(pid, {}).get(f) for f in CHAMPS_ADRESSE):
                continue
            rec = self.P.browse(pid)
            if any(rec[f] for f in CHAMPS_ADRESSE):
                rec.write({f: False for f in CHAMPS_ADRESSE})

    def _ecrire_contact(self, rec, vals):
        """Le parent s'écrit AVANT l'adresse : l'inverse laisserait la synchro
        du parent écraser l'adresse qu'on vient de poser."""
        change = False
        avant = {k: vals[k] for k in ("parent_id", "type") if k in vals}
        if avant:
            change |= self.ecrire(rec, avant)
        reste = {k: v for k, v in vals.items() if k not in avant}
        change |= self.ecrire(rec, reste)
        return change

    # ------------------------------------------------------------------
    # Pistes, opportunités, produits
    # ------------------------------------------------------------------
    def _type_piste(self):
        return "lead" if self.env.user.has_group("crm.group_use_lead") else "opportunity"

    def phase_leads(self):
        Lead = self.env["crm.lead"]
        for row in lignes(self.source, "Leads", A_LEADS, requis=("id",)):
            zid = row.get("id")
            if not zid:
                self.sauter(None)
                continue
            if row.get("converted").lower() in VRAI:
                # Convertie dans Zoho : elle vit déjà en compte, contact ou
                # opportunité ; l'importer la doublerait.
                self.sauter(None)
                continue
            societe, contact = row.get("company"), self.nom_personne(row)
            texte = "\n".join(x for x in (
                row.get("description"),
                _("Zoho lead source: %s", row.get("source"))
                if row.get("source") not in ("", "-None-") else "",
                _("Zoho lead status: %s", row.get("status"))
                if row.get("status") not in ("", "-None-") else "") if x)
            vals = {
                "name": " — ".join(x for x in (societe, contact) if x) or zid,
                "type": self._type_piste(),
                "partner_name": societe or False,
                "contact_name": contact or False,
                "function": row.get("title") or False,
                "email_from": row.get("email") or False,
                "phone": row.get("phone") or False,
                "website": site(row.get("website")),
                "description": self.html_texte(texte) if texte else False,
            }
            if row.get("mobile") and "mobile" in Lead._fields:
                vals["mobile"] = row.get("mobile")
            vals.update(self.adresse(row))
            self.poser("Leads", zid, "crm.lead", vals, lambda zid=zid: Lead.with_context(
                active_test=False).search([("description", "like", "ZOHO:Leads:" + zid)]
                                          + self.dom_societe, limit=1),
                       a_la_creation=self.sans_vendeur())

    def phase_deals(self):
        Lead = self.env["crm.lead"]
        etapes = {norm(s.name): s.id for s in self.env["crm.stage"].search([])}
        module = "Potentials" if self.source.rows("Potentials") else "Deals"
        for row in lignes(self.source, module, A_DEALS, requis=("id", "name")):
            zid = row.get("id")
            if not zid:
                self.sauter(None)
                continue
            etape = row.get("stage")
            prob = row.get("probability")
            try:
                prob = float(prob) if prob not in ("", None) else None
            except ValueError:
                prob = None
            texte = "\n".join(x for x in (row.get("description"),
                                          _("Zoho stage: %s", etape) if etape else "") if x)
            vals = {
                "name": row.get("name"),
                "type": "opportunity",
                "partner_id": (self.lien("Contacts", row.get("contact"))
                               or self.lien("Accounts", row.get("account")) or self.P).id or False,
                "description": self.html_texte(texte) if texte else False,
            }
            try:
                vals["expected_revenue"] = float(row.get("amount") or 0)
            except ValueError:
                pass
            if row.get("closing"):
                vals["date_deadline"] = row.get("closing")[:10]
            if etape and norm(etape) in etapes:
                vals["stage_id"] = etapes[norm(etape)]
            perdu = any(mot in norm(etape or "") for mot in ("lost", "perdu"))
            if prob is not None and not perdu:
                vals["probability"] = prob
            rec, etat = self.poser("Potentials", zid, "crm.lead", vals,
                                   a_la_creation=self.sans_vendeur())
            if perdu and rec.active:
                rec.write({"active": False, "probability": 0})

    def phase_products(self):
        Prod = self.env["product.product"]
        for row in lignes(self.source, "Products", A_PRODUCTS, requis=("id", "name")):
            zid, nom = row.get("id"), row.get("name")
            if not zid or not nom:
                self.sauter(None)
                continue
            vals = {
                "name": nom,
                "default_code": row.get("code") or False,
                "description_sale": row.get("description") or False,
                "active": row.get("active").lower() not in ("false", "faux", "0"),
                "type": "service",
            }
            try:
                if row.get("price"):
                    vals["list_price"] = float(row.get("price"))
            except ValueError:
                pass
            self.poser("Products", zid, "product.product", vals, lambda zid=zid: Prod.with_context(
                active_test=False).search([("default_code", "=", zid)] + self.dom_societe, limit=1))

    # ------------------------------------------------------------------
    # Rencontres
    # ------------------------------------------------------------------
    def _usagers(self):
        """Usagers Zoho → usagers Odoo, par adresse courriel."""
        if not self.users_par_zoho:
            par_courriel = {}
            for u in self.env["res.users"].search([("share", "=", False)]):
                for adr in (u.login, u.email):
                    if adr:
                        par_courriel[adr.strip().lower()] = u
            for row in lignes(self.source, "Users", A_USERS):
                u = par_courriel.get((row.get("email") or "").lower())
                if u:
                    self.users_par_zoho[row.get("id")] = u
        return self.users_par_zoho

    def phase_meetings(self):
        Ev = self.env["calendar.event"]
        usagers = self._usagers()
        for row in lignes(self.source, "Meetings", A_MEETINGS, requis=("id", "start")):
            zid = row.get("id")
            debut, fin = self.dt_utc(row.get("start")), self.dt_utc(row.get("end"))
            if not zid or not debut:
                self.sauter(_("Meeting without a start date skipped."), "Meetings", zid)
                continue
            if not fin or fin <= debut:
                fin = debut + timedelta(hours=1)
            allday = row.get("allday").lower() in VRAI
            hote = usagers.get(row.get("host"))
            vals = {
                "name": row.get("title") or _("Zoho meeting"),
                "start": debut,
                "stop": fin,
                "allday": allday,
                "location": row.get("location") or False,
                "description": self.html_texte(row.get("description")) if row.get("description") else False,
                # ⚠️ Sans usager connu, la rencontre n'a pas d'organisateur : la
                # donner à la personne qui importe remplirait SON agenda de
                # milliers de rencontres d'un autre.
                "user_id": hote.id if hote else False,
            }
            if allday:
                # Une journée entière se pose par ses DATES LOCALES : Odoo en
                # recalcule les heures (8 h – 18 h), et une fin à 23 h 59
                # convertie en UTC tomberait le lendemain.
                for k in ("start", "stop"):
                    vals.pop(k)
                vals["start_date"] = (row.get("start") or "")[:10]
                vals["stop_date"] = (row.get("end") or row.get("start") or "")[:10]
            rec = self.lien_ou_ancien("Meetings", zid, lambda zid=zid: Ev.with_context(
                active_test=False).search([("description", "like", "ZOHO:Meetings:" + zid)], limit=1))
            # ⚠️ Synchro Google ou Microsoft : une rencontre à synchroniser part
            # chez le fournisseur, qui écrit aux participants (un appel HTTP :
            # aucune des trois gardes ne le voit). `need_sync` à faux voyage
            # dans CHAQUE écriture : écrit seul après coup, il arrive trop tard.
            sans_synchro = self.sans_synchro()
            # La description se pose à la création : une rencontre adoptée
            # garde son texte, et l'empreinte est la même sur les deux chemins.
            description = vals.pop("description")
            if rec is None:
                self.poser("Meetings", zid, "calendar.event", vals,
                           a_la_creation=dict(sans_synchro, partner_ids=[(6, 0, [])],
                                              description=description))
            else:
                self.compter("updated" if self.mettre_a_jour("Meetings", zid, rec, vals,
                                                             avec=sans_synchro) else "unchanged")
            ev = self.lien("Meetings", zid)
            for z in (row.get("contact"), row.get("related")):
                p = self.lien("Contacts", z) or self.lien("Accounts", z)
                if p is not None and p._name == "res.partner" and p not in ev.partner_ids:
                    ev.write(dict(sans_synchro, partner_ids=[(4, p.id)]))

    @staticmethod
    def sans_vendeur():
        """Sans cela, chaque piste importée revient à la personne qui lance
        l'importation (vendeur et équipe par défaut)."""
        return {"user_id": False, "team_id": False}

    def sans_synchro(self):
        Ev = self.env["calendar.event"]
        return {f: False for f in ("need_sync", "need_sync_m") if f in Ev._fields}

    def phase_invitees(self):
        usagers = self._usagers()
        par_courriel = {}
        ajouts = {}
        for row in lignes(self.source, "Invitees", A_INVITEES, requis=("event",)):
            ev = self.lien("Meetings", row.get("event"))
            if ev is None:
                self.sauter(None)
                continue
            module = row.get("who_module")
            p = None
            if module == "Users":
                u = usagers.get(row.get("who"))
                p = u.partner_id if u else None
            elif module in ("Contacts", "Leads", "Accounts"):
                p = self.lien(module, row.get("who"))
                p = p if p is not None and p._name == "res.partner" else None
            courriel = (row.get("email") or "").strip().lower()
            if p is None and courriel:
                # Un invité par simple courriel : seulement s'il désigne UNE
                # fiche. On ne crée pas de contact à partir d'une adresse.
                if courriel not in par_courriel:
                    trouve = self.P.search([("email", "=ilike", courriel)] + self.dom_societe, limit=2)
                    par_courriel[courriel] = trouve if len(trouve) == 1 else None
                p = par_courriel[courriel]
            if p is None:
                self.sauter(None)
                continue
            ajouts.setdefault(ev.id, set()).add(p.id)
        Ev = self.env["calendar.event"]
        for ev_id, partenaires in ajouts.items():
            ev = Ev.browse(ev_id)
            manquent = partenaires - set(ev.partner_ids.ids)
            if manquent:
                ev.write(dict(self.sans_synchro(),
                              partner_ids=[(4, pid) for pid in sorted(manquent)]))
                self.compter("updated")
            else:
                self.compter("unchanged")

    # ------------------------------------------------------------------
    # Historique au chatter
    # ------------------------------------------------------------------
    def phase_notes(self):
        for row in lignes(self.source, "Notes", A_NOTES, requis=("id", "parent")):
            rec = self.cible(row.get("parent"), row.get("parent_module") or None)
            if rec is None:
                self.sauter(_("Note whose record is not imported."), "Notes", row.get("id"))
                continue
            titre = row.get("title")
            corps = Markup("")
            if titre:
                corps += Markup("<p><b>%s</b></p>") % titre
            corps += Markup("<p>%s</p>") % self.html_texte(row.get("content"))
            self.poster("Notes", row.get("id"), rec, corps, self.dt_utc(row.get("created")),
                        _("Zoho note"))

    def phase_calls(self):
        for row in lignes(self.source, "Calls", A_CALLS, requis=("id",)):
            rec = self.cible(row.get("contact")) or self.cible(row.get("related"))
            if rec is None:
                self.sauter(_("Call whose contact is not imported."), "Calls", row.get("id"))
                continue
            corps = self.details(
                _("Call: %s", row.get("subject") or _("no subject")),
                [(_("Type"), row.get("type")), (_("Purpose"), row.get("purpose")),
                 (_("Duration"), row.get("duration")), (_("Result"), row.get("result"))],
                row.get("description"))
            quand = self.dt_utc(row.get("start")) or self.dt_utc(row.get("created"))
            self.poster("Calls", row.get("id"), rec, corps, quand, _("Zoho call"))

    def phase_tasks(self):
        for row in lignes(self.source, "Tasks", A_TASKS, requis=("id",)):
            rec = self.cible(row.get("contact")) or self.cible(row.get("related"))
            if rec is None:
                self.sauter(_("Task whose record is not imported."), "Tasks", row.get("id"))
                continue
            corps = self.details(
                _("Task: %s", row.get("subject") or _("no subject")),
                [(_("Status"), row.get("status")), (_("Priority"), row.get("priority")),
                 (_("Due date"), row.get("due"))],
                row.get("description"))
            self.poster("Tasks", row.get("id"), rec, corps, self.dt_utc(row.get("created")),
                        _("Zoho task"))

    def phase_emails(self):
        for row in lignes(self.source, "Emails", A_EMAILS, requis=("id", "record")):
            rec = self.cible(row.get("record"), row.get("module") or None)
            if rec is None:
                self.sauter(_("Email whose record is not imported."), "Emails", row.get("id"))
                continue
            corps = self.details(
                _("Email: %s", row.get("subject") or _("no subject")),
                [(_("From"), row.get("from")), (_("To"), row.get("to")), (_("Cc"), row.get("cc")),
                 (_("Status"), row.get("status"))],
                _("Zoho keeps only the envelope of this email; its body is not in the backup."))
            quand = self.dt_utc(row.get("sent")) or self.dt_utc(row.get("created"))
            self.poster("Emails", row.get("id"), rec, corps, quand, _("Zoho email"))
