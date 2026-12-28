# -*- coding: utf-8 -*-
"""Essai à blanc : « est-ce que cette règle partirait sur ce dossier ? »

L'essai n'exécute aucune action. Il n'en a pas besoin : les quatre filtres qui
décident du déclenchement sont des **prédicats purs**, ils lisent et ne
modifient rien. On s'arrête juste avant la boucle d'actions, et c'est pour ça
que l'essai ne demande ni point de sauvegarde, ni interception des envois, ni
la moindre précaution. Simuler la DÉCISION est gratuit ; ce serait simuler les
ACTIONS qui coûterait cher, et ce n'est pas ce qu'on fait ici.

L'essai est aussi le seul endroit d'où l'on voit les portes temporelles. Sur le
chemin du cron, un enregistrement écarté parce que son champ date est vide ou
parce que sa fenêtre est passée ne parvient jamais jusqu'au journal. Or c'est
la question qu'on se pose vraiment : « est-ce que ça partira un jour sur CE
dossier ? ». La réponse « jamais, la fenêtre s'est refermée le 12 août » vaut
tous les journaux du monde.

⚠️ Deux portes restent hors de portée et l'essai le dit plutôt que de bluffer :
« la règle a déjà tourné dans cette transaction » et « aucun champ surveillé
n'a changé » n'ont de sens que pendant une vraie écriture.
"""
from markupsafe import Markup, escape

from odoo import _, api, fields, models
from odoo.addons.base_automation.models.base_automation import (
    DATE_RANGE_FUNCTION,
    TIME_TRIGGERS,
)

from odoo.addons.bf_automation.models import explication


class BfAutomationEssai(models.TransientModel):
    """Évalue la décision d'une règle sur un enregistrement, sans rien exécuter."""

    _name = "bf.automation.essai"
    _description = "Essai d'une règle d'automatisation"

    automation_id = fields.Many2one(
        "base.automation", string="Règle", required=True, ondelete="cascade"
    )
    model_name = fields.Char(related="automation_id.model_name", string="Modèle", readonly=True)
    res_id = fields.Integer(string="Enregistrement", help="Identifiant numérique du dossier à tester.")
    nom_enregistrement = fields.Char(string="Dossier", compute="_compute_nom_enregistrement")

    verdict = fields.Selection(
        [
            ("declencherait", "Déclencherait"),
            ("ecartee", "N'aurait pas déclenché"),
            ("jamais", "Ne déclenchera jamais"),
            ("indetermine", "Indéterminé"),
        ],
        string="Verdict", compute="_compute_analyse",
    )
    resume = fields.Char(string="Résumé", compute="_compute_analyse")
    detail = fields.Html(string="Détail", compute="_compute_analyse", sanitize=False)

    @api.depends("res_id", "model_name")
    def _compute_nom_enregistrement(self):
        for essai in self:
            enr = essai._enregistrement()
            essai.nom_enregistrement = enr.display_name if enr else False

    def _enregistrement(self):
        """Rend le recordset visé, vide s'il n'existe pas ou n'est pas lisible."""
        self.ensure_one()
        if not self.res_id or not self.model_name or self.model_name not in self.env:
            # un recordset vide, de n'importe quel modèle : seule sa fausseté sert
            return self.browse()
        enr = self.env[self.model_name].browse(self.res_id).exists()
        return enr._filtered_access("read") if enr else enr

    # ------------------------------------------------------------------

    @api.depends("automation_id", "res_id")
    def _compute_analyse(self):
        for essai in self:
            verdict, resume, etapes = essai._analyser()
            essai.verdict = verdict
            essai.resume = resume
            essai.detail = essai._rendre(etapes)

    def _analyser(self):
        """Rend ``(verdict, resume, etapes)``.

        ``etapes`` est une liste de ``(porte, libelle, etat, note)`` où ``etat``
        vaut ``ok``, ``bloque`` ou ``inconnu``.
        """
        self.ensure_one()
        regle = self.automation_id.sudo()
        etapes = []

        if not self.res_id:
            return "indetermine", _("Indiquez l'identifiant d'un dossier."), etapes

        enr = self._enregistrement()
        if not enr:
            etapes.append((0, _("L'enregistrement existe et vous est lisible"), "bloque",
                           _("Aucun dossier %(id)s dans %(modele)s, ou vous n'y avez pas accès.")
                           % {"id": self.res_id, "modele": self.model_name}))
            return "indetermine", _("Dossier introuvable."), etapes

        # -- porte 0 : la règle est-elle seulement candidate ?
        if not regle.active:
            etapes.append((0, _("La règle est active"), "bloque",
                           _("Elle est archivée : Odoo ne la considère même pas.")))
            return "jamais", _("La règle est archivée."), etapes
        etapes.append((0, _("La règle est active et porte sur %s") % self.model_name, "ok", ""))

        # -- portes temporelles : 6 et 7
        if regle.trigger in TIME_TRIGGERS:
            verdict, resume, temporelles = self._analyser_temporel(regle, enr)
            etapes.extend(temporelles)
            if verdict:
                return verdict, resume, etapes

        # -- porte 1 : l'état avant écriture
        blocage = self._porte_domaine(
            regle, enr, regle.filter_pre_domain, 1,
            _("L'état avant écriture correspond"), etapes,
        )
        if blocage:
            return "ecartee", blocage, etapes

        # -- porte 2 : l'état après écriture
        blocage = self._porte_domaine(
            regle, enr, regle.filter_domain, 2,
            _("L'état après écriture correspond"), etapes,
        )
        if blocage:
            return "ecartee", blocage, etapes

        # -- portes 3 et 4 : hors de portée d'un essai
        etapes.append((3, _("La règle n'a pas déjà tourné dans la transaction"), "inconnu",
                       _("Ne se vérifie que pendant une vraie écriture.")))
        etapes.append((4, _("Un champ surveillé a changé"), "inconnu",
                       _("Dépend des champs réellement modifiés par l'écriture. "
                         "Champs surveillés : %s.")
                       % (", ".join(regle.trigger_field_ids.mapped("name")) or _("tous"))))

        if not regle.action_server_ids:
            etapes.append((5, _("La règle porte au moins une action"), "bloque",
                           _("Aucune action serveur n'est liée : la règle filtre, "
                             "puis n'exécute rien.")))
            return "jamais", _("La règle n'a aucune action : elle ne fera rien."), etapes

        return "declencherait", _("Les conditions vérifiables sont satisfaites."), etapes

    def _porte_domaine(self, regle, enr, domaine_texte, porte, libelle, etapes):
        """Évalue un domaine, range l'étape, et rend un résumé si ça bloque."""
        if not domaine_texte:
            etapes.append((porte, libelle, "ok", _("Aucune condition.")))
            return None
        domaine = regle._bfa_lire_domaine(domaine_texte)
        if domaine is None:
            etapes.append((porte, libelle, "inconnu", _("Domaine illisible.")))
            return None
        if enr.sudo().filtered_domain(domaine):
            etapes.append((porte, libelle, "ok", ""))
            return None
        feuille = explication.premiere_fautive(domaine, enr.sudo())
        if feuille:
            note = _("La règle attend %(champ)s %(op)s %(val)s.") % {
                "champ": feuille[0], "op": feuille[1], "val": feuille[2]}
            resume = _("Écartée : %s") % note
        else:
            etats = explication.etat_feuilles(domaine, enr.sudo())
            note = _("Conditions : ") + ", ".join(
                "%s %s %s = %s" % (f[0], f[1], f[2], _("vrai") if ok else _("faux"))
                for f, ok in etats
            )
            resume = _("Écartée par une combinaison de conditions.")
        etapes.append((porte, libelle, "bloque", note))
        return resume

    def _analyser_temporel(self, regle, enr):
        """Portes 6 et 7, exactes parce qu'elles ne dépendent que du dossier."""
        etapes = []
        champ = regle.trg_date_id.name
        if not champ or champ not in enr._fields:
            etapes.append((6, _("Le champ date est renseigné"), "inconnu",
                           _("Aucun champ date n'est configuré sur la règle.")))
            return None, "", etapes

        valeur = enr.sudo()[champ]
        if not valeur and champ == "date_automation_last" and "create_date" in enr._fields:
            valeur = enr.sudo().create_date
        if not valeur:
            etapes.append((6, _("Le champ date est renseigné"), "bloque",
                           _("« %s » est vide : le cron passe au suivant sans un mot.")
                           % regle.trg_date_id.field_description))
            return "jamais", _("Le champ date est vide : rien ne partira."), etapes
        etapes.append((6, _("Le champ date est renseigné"), "ok", ""))

        decalage = DATE_RANGE_FUNCTION[regle.trg_date_range_type](regle.trg_date_range)
        echeance = fields.Datetime.to_datetime(valeur) + decalage
        maintenant = fields.Datetime.now()
        dernier = fields.Datetime.to_datetime(regle.last_run) if regle.last_run else None

        if dernier and echeance < dernier:
            etapes.append((7, _("La fenêtre de déclenchement est ouverte"), "bloque",
                           _("Le moment de déclenchement (%(ech)s) est antérieur au dernier "
                             "passage du cron (%(run)s). La fenêtre s'est refermée : cette "
                             "règle ne partira plus jamais sur ce dossier, même en attendant.")
                           % {"ech": echeance, "run": dernier}))
            return "jamais", _("La fenêtre est passée : ce dossier est perdu pour cette règle."), etapes

        if echeance >= maintenant:
            etapes.append((7, _("La fenêtre de déclenchement est ouverte"), "ok",
                           _("Prévu pour %s, au prochain passage du cron.") % echeance))
        else:
            etapes.append((7, _("La fenêtre de déclenchement est ouverte"), "ok",
                           _("Échéance atteinte (%s) : partira au prochain passage du cron.")
                           % echeance))
        return None, "", etapes

    def _rendre(self, etapes):
        """Rend le détail en HTML, une ligne par porte."""
        if not etapes:
            return False
        pastilles = {"ok": "\u2714", "bloque": "\u2718", "inconnu": "?"}
        couleurs = {"ok": "#276A4E", "bloque": "#A33A32", "inconnu": "#8F5D0E"}
        lignes = Markup()
        for porte, libelle, etat, note in etapes:
            detail = Markup()
            if note:
                detail = Markup(
                    '<div style="color:#55646A;margin-left:22px">%s</div>'
                ) % escape(note)
            lignes += Markup(
                '<li style="margin-bottom:6px">'
                '<span style="color:%s;font-weight:600">%s</span> '
                '<span style="color:#7C8B91">porte %s</span> &nbsp;%s%s</li>'
            ) % (
                couleurs.get(etat, "#7C8B91"),
                pastilles.get(etat, "?"),
                porte,
                escape(libelle),
                detail,
            )
        return Markup('<ul style="list-style:none;padding-left:0">%s</ul>') % lignes

    def action_relancer(self):
        """Recalcule et garde la fenêtre ouverte."""
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "res_model": "bf.automation.essai",
            "res_id": self.id,
            "view_mode": "form",
            "target": "new",
        }
