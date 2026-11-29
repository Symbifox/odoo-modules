# Fédération : relevés des heures (`bf_federation_timesheet`)

Entre un sous-traitant et un entrepreneur général, les heures faites sont l'une
des choses les plus évidemment utiles à partager. Ce qu'un partenaire veut
recevoir, ce n'est pas la ligne de temps qui change tous les jours : c'est **le
relevé**, arrêté, pour une période, et dont on sait qu'il a été lu.

## Ce que fait le module

Aucune ligne de temps ne traverse. Le module produit un relevé et le remet comme
un **livrable fédéré** (`bf_federation_document`), qui sait déjà porter une
version et rapporter un accusé de réception.

Depuis le projet, **Remettre le relevé des heures** : la période, le
regroupement (par tâche, par personne ou par jour), avec ou sans les
descriptions. Le relevé part en PDF pour le lire et en CSV pour le reprendre.

## Ce qui ne sort jamais

Les **montants**, les taux, le coût d'une ligne et le solde d'une banque
d'heures. `account.analytic.line` porte le coût (`amount`) juste à côté de la
durée (`unit_amount`) : le relevé ne lit que la durée.

## Un relevé corrigé

Un relevé est identifié par son projet et sa période. Refaire celui d'une période
déjà remise en publie une **nouvelle version** si le contenu a changé, et
l'accusé de la version précédente tombe des deux côtés. Un relevé identique ne
change rien.

Un relevé **reçu** d'un pair porte la référence de son émetteur, et les
identifiants de projet se recoupent d'une instance à l'autre : produire son propre
relevé ne réécrit jamais un livrable reçu.

## Qui peut le remettre

Le rôle de gestionnaire de projet. Le **client** du projet cadre le pair proposé,
comme le destinataire d'un livrable.

## Dépendances

`bf_federation_document`, `hr_timesheet`.

## Languages (v18.0.1.0.2)

Labels and messages are written in English in the source; the French ships in `i18n/fr_CA.po`. Before this version they read in French for every user, including users set to English. The grouping label of a statement follows the user's language. Its fingerprint is still computed on the labels statements carried before this version, so an unchanged statement produced after the upgrade is not delivered again.

## Wizards are owner-scoped

Each wizard of this module carries a global record rule,
`[('create_uid', '=', user.id)]`, on read, write, create and unlink:

- `federation.timesheet.statement`

A transient model is a real table, and Odoo 18 does not restrict it to its
creator on its own: without the rule, any internal user could read a
colleague's wizard until the autovacuum cron cleared it. The rule is global,
like core's own wizard rules, so administrators do not read others' wizard
rows either. (A file uploaded in a wizard before it is saved is stored as an
attachment with `res_id` 0: Odoo lets its uploader and system administrators
read it, whatever the rule.) Tests: `tests/test_wizard_owner.py`.
