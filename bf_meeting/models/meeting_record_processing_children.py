"""Rien ne se rattache à une fiche en traitement.

La garde de `meeting.record.write()` couvre les onglets de la fiche. Sujets,
décisions, présences, tâches, ordres du jour et éléments de matrice s'écrivent
aussi seuls : vue des décisions, outils de l'hôte, appel RPC sur un identifiant
deviné. Ce qui s'accrocherait à une fiche avant son remplissage resterait sur
le compte rendu et sortirait au PDF du client.

À la création, le rattachement se lit AVANT d'écrire, défauts compris : un
défaut de contexte (`default_meeting_id`) ou un `ir.default` n'est pas dans les
valeurs reçues, Odoo ne l'injecte qu'en créant. Refusé avant, rien n'est écrit
et rien n'est lancé (un ordre du jour créé lance son raffinement).

Le processeur n'est pas gêné : il remplit d'abord la fiche, qui est alors un
compte rendu, puis crée ses sujets et ses tâches.

Fichier à part : ces modèles sont déclarés APRÈS `meeting_record_processing`
dans l'ordre de chargement du module.
"""
from odoo import api, models

from .meeting_record_processing import _refuser_sur_une_fiche


def _rattachements(modele, vals_list, champ):
    """Les comptes rendus visés par une création, défauts d'Odoo compris."""
    if all(champ in vals for vals in vals_list):
        return [vals[champ] for vals in vals_list]
    defaut = modele.default_get([champ]).get(champ)
    return [vals.get(champ, defaut) for vals in vals_list]


class MeetingTopic(models.Model):
    _inherit = 'meeting.topic'

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            _refuser_sur_une_fiche(self.env, _rattachements(self, vals_list, 'meeting_id'))
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.su:
            _refuser_sur_une_fiche(
                self.env,
                self.sudo().exists().mapped('meeting_id').ids + [vals.get('meeting_id')])
        return super().write(vals)


class MeetingDecision(models.Model):
    _inherit = 'meeting.decision'

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            _refuser_sur_une_fiche(self.env, _rattachements(self, vals_list, 'meeting_id'))
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.su:
            _refuser_sur_une_fiche(
                self.env,
                self.sudo().exists().mapped('meeting_id').ids + [vals.get('meeting_id')])
        return super().write(vals)


class MeetingAttendance(models.Model):
    _inherit = 'meeting.attendance'

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            _refuser_sur_une_fiche(self.env, _rattachements(self, vals_list, 'meeting_id'))
        return super().create(vals_list)

    def write(self, vals):
        if not self.env.su:
            _refuser_sur_une_fiche(
                self.env,
                self.sudo().exists().mapped('meeting_id').ids + [vals.get('meeting_id')])
        return super().write(vals)


class ProjectTask(models.Model):
    _inherit = 'project.task'

    # À l'écriture, seul le rattachement est gardé : aucune tâche ne peut déjà
    # pendre à une fiche, et une lecture de plus à chaque écriture de tâche
    # serait de trop.

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            _refuser_sur_une_fiche(self.env, _rattachements(self, vals_list, 'meeting_id'))
        return super().create(vals_list)

    def write(self, vals):
        if vals.get('meeting_id'):
            _refuser_sur_une_fiche(self.env, [vals['meeting_id']])
        return super().write(vals)


class MeetingAgenda(models.Model):
    _inherit = 'meeting.agenda'

    # Lier un ordre du jour à une fiche le ferait passer « terminé » pour un
    # compte rendu qui n'existe pas encore.

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            _refuser_sur_une_fiche(
                self.env, _rattachements(self, vals_list, 'meeting_record_id'))
        return super().create(vals_list)

    def write(self, vals):
        if vals.get('meeting_record_id'):
            _refuser_sur_une_fiche(self.env, [vals['meeting_record_id']])
        return super().write(vals)


class ProjectKnowledgeItem(models.Model):
    _inherit = 'project.knowledge.item'

    # Le lien vers les comptes rendus est une relation plusieurs à plusieurs :
    # ses commandes se lisent mal avant l'écriture, le résultat se lit bien
    # après. Le refus vient donc après, sous point de sauvegarde : il défait
    # lui-même l'écriture, même si l'appelant attrape l'erreur.

    @api.model
    def _bf_lie_des_comptes_rendus(self, vals_list):
        if any(vals.get('meeting_ids') for vals in vals_list):
            return True
        return any('meeting_ids' not in vals for vals in vals_list) and bool(
            self.default_get(['meeting_ids']).get('meeting_ids'))

    @api.model_create_multi
    def create(self, vals_list):
        if self.env.su or not self._bf_lie_des_comptes_rendus(vals_list):
            return super().create(vals_list)
        with self.env.cr.savepoint():
            records = super().create(vals_list)
            _refuser_sur_une_fiche(self.env, records.sudo().mapped('meeting_ids').ids)
        return records

    def write(self, vals):
        if self.env.su or not vals.get('meeting_ids'):
            return super().write(vals)
        with self.env.cr.savepoint():
            res = super().write(vals)
            _refuser_sur_une_fiche(self.env, self.sudo().mapped('meeting_ids').ids)
        return res
