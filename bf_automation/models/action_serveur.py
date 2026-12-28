# -*- coding: utf-8 -*-
"""L'écho des actions vers le fil de la règle.

Le suivi des modifications posé sur `base.automation` répond à « qui a
désactivé cette règle, et quand ». Il ne répond pas à « qui a changé ce qu'elle
fait » : le corps de l'action vit sur `ir.actions.server`, un autre
enregistrement, sans fil de discussion. Une règle peut donc rester identique au
mot près pendant qu'on récrit entièrement son effet, et son fil n'en dirait
rien.

On note donc sur le fil de la règle les modifications de ses actions. On y
inscrit QUELS réglages ont changé, et leurs valeurs seulement quand elles sont
courtes et sans danger : le code Python et l'URL de rappel sont signalés sans
leur contenu, l'un parce qu'il est long, l'autre parce qu'il porte parfois un
jeton d'authentification. La note d'activité est en HTML libre, donc muette
elle aussi.

⚠️ `install_mode` est posé par `_load_records`, donc par tout chargement de
fichier de données. Sans cette garde, chaque installation ou mise à jour d'un
module qui livre des règles remplirait leur fil de fausses modifications.
"""
from markupsafe import Markup

from odoo import _, api, models

# Les réglages qui changent ce que l'action FAIT. Le reste (champs calculés
# d'affichage, aides, compteurs) ne mérite pas une ligne dans le fil.
CHAMPS_ECHO = {
    "name": "Nom de l'action",
    "state": "Type d'action",
    "sequence": "Ordre d'exécution",
    "model_id": "Modèle",
    "code": "Code Python",
    "child_ids": "Actions enchaînées",
    "crud_model_id": "Modèle de l'enregistrement créé",
    "link_field_id": "Champ de liaison",
    "update_path": "Chemin du champ à mettre à jour",
    "update_field_id": "Champ à mettre à jour",
    "update_boolean_value": "Valeur booléenne",
    "evaluation_type": "Mode de calcul de la valeur",
    "value": "Valeur",
    "selection_value": "Valeur de sélection",
    "resource_ref": "Enregistrement visé",
    "webhook_url": "URL de rappel",
    "webhook_field_ids": "Champs envoyés au rappel",
    "groups_id": "Groupes autorisés",
    # apportés par `mail`
    "template_id": "Modèle de courriel",
    "mail_post_method": "Mode d'envoi",
    "mail_post_autofollow": "Ajout des destinataires aux abonnés",
    "partner_ids": "Destinataires",
    "activity_type_id": "Type d'activité",
    "activity_summary": "Résumé de l'activité",
    "activity_note": "Note de l'activité",
    "activity_user_type": "Attribution de l'activité",
    "activity_user_id": "Responsable de l'activité",
    "activity_user_field_name": "Champ portant le responsable",
    "activity_date_deadline_range": "Délai de l'activité",
    "activity_date_deadline_range_type": "Unité du délai",
}

# Signalés comme modifiés, jamais recopiés.
CHAMPS_MUETS = {"code", "webhook_url", "activity_note"}

LONGUEUR_MAX = 120


class IrActionsServer(models.Model):
    _inherit = "ir.actions.server"

    # ------------------------------------------------------------------
    # Garde-fous
    # ------------------------------------------------------------------

    @api.model
    def _bfa_echo_actif(self):
        """Faux pendant un chargement de données, ou sur demande explicite."""
        contexte = self.env.context
        return not (contexte.get("install_mode") or contexte.get("bfa_sans_echo"))

    # ------------------------------------------------------------------
    # Les trois moments
    # ------------------------------------------------------------------

    @api.model_create_multi
    def create(self, vals_list):
        actions = super().create(vals_list)
        if self._bfa_echo_actif():
            for action in actions.sudo():
                if action.base_automation_id:
                    action.base_automation_id._message_log(
                        body=Markup("<p>%s</p>") % _(
                            "Action ajoutée : « %(nom)s » (%(genre)s).",
                            nom=action.name, genre=action._bfa_libelle_type(),
                        )
                    )
        return actions

    def write(self, vals):
        if not self._bfa_echo_actif():
            return super().write(vals)
        champs = [nom for nom in CHAMPS_ECHO if nom in vals and nom in self._fields]
        rattachement = "base_automation_id" in vals
        if not champs and not rattachement:
            return super().write(vals)
        avant = self._bfa_photo(champs)
        anciennes = {
            action.id: action.base_automation_id for action in self.sudo()
        } if rattachement else {}
        resultat = super().write(vals)
        self._bfa_journaliser(avant, champs, anciennes)
        return resultat

    def unlink(self):
        if self._bfa_echo_actif():
            for action in self.sudo():
                regle = action.base_automation_id
                # 🔴 Quand c'est la RÈGLE qu'on supprime, ses actions partent par
                # la cascade SQL et ce code n'est pas appelé. On n'arrive donc
                # ici que pour un retrait délibéré, mais `exists()` reste la
                # garde honnête : rien n'interdit de supprimer les deux d'un
                # même geste.
                if regle and regle.exists():
                    regle._message_log(
                        body=Markup("<p>%s</p>") % _(
                            "Action retirée : « %(nom)s ».", nom=action.name,
                        )
                    )
        return super().unlink()

    # ------------------------------------------------------------------
    # Comparer, puis raconter
    # ------------------------------------------------------------------

    def _bfa_photo(self, champs):
        """Relève les valeurs avant écriture, par action et par champ.

        En `sudo` parce que `code` porte `groups="base.group_system"` : le lire
        sans droits lèverait, et l'écho ne doit jamais empêcher une écriture
        par ailleurs légitime.
        """
        return {
            action.id: {nom: action[nom] for nom in champs}
            for action in self.sudo()
        }

    def _bfa_journaliser(self, avant, champs, anciennes):
        for action in self.sudo():
            regle = action.base_automation_id
            ancienne = anciennes.get(action.id)
            if ancienne is not None and ancienne != regle:
                if ancienne:
                    ancienne._message_log(
                        body=Markup("<p>%s</p>") % _(
                            "Action détachée : « %(nom)s ».", nom=action.name,
                        )
                    )
                if regle:
                    regle._message_log(
                        body=Markup("<p>%s</p>") % _(
                            "Action rattachée : « %(nom)s » (%(genre)s).",
                            nom=action.name, genre=action._bfa_libelle_type(),
                        )
                    )
            if not regle:
                continue
            lignes = []
            for nom in champs:
                vieux = avant.get(action.id, {}).get(nom)
                neuf = action[nom]
                if action._bfa_identiques(vieux, neuf):
                    continue
                lignes.append((
                    CHAMPS_ECHO[nom],
                    action._bfa_rendre(nom, vieux),
                    action._bfa_rendre(nom, neuf),
                ))
            if lignes:
                regle._message_log(body=action._bfa_corps(lignes))

    def _bfa_identiques(self, vieux, neuf):
        """Vrai si rien n'a bougé, en tenant les faussetés pour équivalentes."""
        if isinstance(vieux, models.BaseModel) and isinstance(neuf, models.BaseModel):
            return (vieux._name, set(vieux.ids)) == (neuf._name, set(neuf.ids))
        return vieux == neuf or (not vieux and not neuf)

    def _bfa_rendre(self, nom, valeur):
        """Rend la valeur lisible, ou `None` quand le champ est muet."""
        if nom in CHAMPS_MUETS:
            return None
        definition = self._fields[nom]
        if isinstance(valeur, models.BaseModel):
            noms = [libelle for libelle in valeur.mapped("display_name") if libelle]
            return ", ".join(noms) or _("vide")
        if definition.type == "selection":
            libelles = dict(definition._description_selection(self.env))
            return libelles.get(valeur) or _("vide")
        if valeur is False or valeur is None or valeur == "":
            return _("vide")
        texte = str(valeur)
        if len(texte) > LONGUEUR_MAX:
            return texte[:LONGUEUR_MAX] + "…"
        return texte

    def _bfa_corps(self, lignes):
        entete = Markup("<p>%s</p>") % _(
            "Action « %(nom)s » modifiée.", nom=self.name,
        )
        elements = Markup()
        for libelle, vieux, neuf in lignes:
            if neuf is None:
                elements += Markup("<li>%s</li>") % _(
                    "%(champ)s : modifié.", champ=libelle,
                )
            else:
                elements += Markup("<li>%s</li>") % _(
                    "%(champ)s : %(avant)s → %(apres)s",
                    champ=libelle, avant=vieux, apres=neuf,
                )
        return entete + (Markup("<ul>%s</ul>") % elements)

    def _bfa_libelle_type(self):
        self.ensure_one()
        libelles = dict(self._fields["state"]._description_selection(self.env))
        return libelles.get(self.state) or self.state or _("type inconnu")
