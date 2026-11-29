# Fédération : suivis de démarchage (`bf_federation_outreach`)

Une agence démarche pour le compte de son client, et les deux sont sur Symbifox.
Le client veut savoir qui a été joint, qui a répondu, où en est chaque cible, et
surtout pouvoir dire « pas celle-là, c'est déjà notre client » avant l'appel.

## Un suivi, pas une campagne

Ce qui traverse est un **suivi** de la campagne, en lecture. Chez le client, le
miroir n'est jamais une campagne de démarchage : une campagne porte une cadence
et une tâche planifiée qui crée des activités, et un miroir ne doit rien
déclencher chez celui qui le reçoit. Le client **n'a pas besoin** de
l'application Démarchage pour lire un suivi.

## Aucune donnée personnelle par défaut

Par défaut, seules l'entreprise ciblée, son étape, ses touches datées et leur
issue traversent. Le nom de la personne-ressource, sa fonction, ses coordonnées
et le résumé des touches ne traversent que si l'agence coche **Inclure les
personnes-ressources**, pour un mandat où le client est responsable de ces
renseignements. Le détail d'une touche et le motif d'un « ne pas contacter » ne
traversent jamais.

Un pair qui glisserait des coordonnées sans annoncer la case ne les voit pas
posées : le receveur ne garde que ce que la carte annonce.

## Écarter une cible

Chez le client, **Écarter** une cible la fait passer à « ne pas contacter » chez
l'agence, avec le motif donné. C'est la seule chose qui revient, et elle ne sait
qu'écarter : jamais ajouter une cible, jamais changer une étape.

La référence de la cible arrive du réseau : elle ne désigne jamais qu'une ligne du
suivi rattaché au lien, et c'est cette ligne qui mène à sa cible dans sa
campagne. Une référence qui ne désigne aucune ligne du suivi ne touche rien.

## La suite

Le suivi se relit et repart **chaque jour**, et à la demande. Un écart décidé par
le client survit aux rafraîchissements des deux côtés. Un suivi dont la campagne
a disparu ne prive pas les autres de leur rafraîchissement.

## Langue (18.0.1.0.2)

Les libellés d'une cible et de ses touches (genre, sens, issue) viennent du démarchage, dont la source est l'anglais depuis `bf_outreach` 18.0.1.5.0. Le rafraîchissement planifié les lit dans la langue du client mandant, à défaut dans celle de la société : le suivi qui part chez un client francophone reste en français.

## Dépendances

`bf_federation`. L'agence a besoin de `bf_outreach` pour tirer un suivi d'une
campagne ; le client, non.

## Languages (v18.0.1.0.3)

Labels and messages are written in English in the source; the French ships in `i18n/fr_CA.po`. Before this version they read in French for every user, including users set to English.

## Wizards are owner-scoped

Each wizard of this module carries a global record rule,
`[('create_uid', '=', user.id)]`, on read, write, create and unlink:

- `federation.outreach.exclude.wizard`

A transient model is a real table, and Odoo 18 does not restrict it to its
creator on its own: without the rule, any internal user could read a
colleague's wizard until the autovacuum cron cleared it. The rule is global,
like core's own wizard rules, so administrators do not read others' wizard
rows either. (A file uploaded in a wizard before it is saved is stored as an
attachment with `res_id` 0: Odoo lets its uploader and system administrators
read it, whatever the rule.) Tests: `tests/test_wizard_owner.py`.
