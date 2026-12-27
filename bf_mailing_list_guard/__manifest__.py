{
    "name": "Garde de liste des mailings",
    "version": "18.0.1.0.0",
    "category": "Marketing/Email Marketing",
    "summary": "Refuse d'envoyer un mailing aux contacts de mailing qui n'a pas de "
               "condition de liste, ou qui vise des contacts hors de ses listes",
    "description": """
Garde de liste des mailings
===========================

Le 10 décembre 2026, deux mailings sont partis à 333 contacts
au lieu de 37 et 2. Ils visaient le modèle « Contact de mailing » directement, et non
« Liste de diffusion ». Pour ce modèle, Odoo ne met dans le filtre par défaut que
« pas en liste noire » : les listes cochées sur le mailing ne bornent rien. Tout
recalcul du filtre (changer une liste, le type ou le modèle) efface donc une condition
de liste écrite à la main.

Le même modèle a un second trou : Odoo n'y retire pas les contacts qui se sont
désabonnés d'une liste. Un mailing « Contact de mailing » filtré sur une liste leur
écrit quand même.

Ce module refuse, avant tout envoi, un mailing dont les destinataires sont des
contacts de mailing (``mailing.contact``, que le modèle choisi soit la liste ou le
contact) et qui :

* n'a aucune liste ;
* a un filtre illisible, ou sans condition sur les listes (``list_ids`` ou
  ``subscription_ids``) ;
* vise au moins un contact qui n'est dans aucune de ses listes, ou, sur le modèle
  « Contact de mailing », qui s'en est désabonné. C'est la condition qui compte : un
  filtre peut nommer une liste et s'ouvrir quand même
  (``'|', ('list_ids', 'in', [9]), ('id', '!=', 0)``). Elle implique aussi que le
  mailing ne vise jamais plus de contacts que ses listes n'en portent.

La garde juge dans la langue et le contexte où Odoo enverra (ceux du responsable du
mailing), pour qu'un filtre sur un champ traduit vise les mêmes contacts aux deux
moments. Le décompte se fait en superutilisateur, pour qu'une règle d'accès ne cache
pas un contact hors liste. La garde vaut aussi pour le superutilisateur et la tâche
planifiée.

Où il refuse
------------

* Aux boutons Envoyer et Planifier, à l'assistant de date et à la relance des
  échecs : un message d'erreur, avant qu'Odoo n'écrive la date, l'état ou ne supprime
  les courriels en échec.
* À l'envoi (``action_send_mail``, appelable par RPC, et ``_action_send_mail``),
  y compris quand l'appelant fournit lui-même les destinataires. Une liste de
  destinataires vide est traitée comme Odoo la traite : par le filtre.
* Dans les deux tâches planifiées qui envoient (la file, et le mailing gagnant d'un
  test A/B) : un mailing refusé est remis en brouillon, avec une note au fil et une
  activité pour son responsable, à quelque porte qu'il soit refusé. Les autres
  mailings partent normalement : un refus ne fait pas échouer la tâche planifiée,
  qu'Odoo désactiverait après des échecs répétés. Ce mode ne s'active que depuis ces
  deux tâches, jamais par un paramètre qu'un appel RPC pourrait poser.

Ce que le module ne fait pas
----------------------------

* Il ne juge pas les mailings sur un autre modèle (contacts, prospects, inscrits) :
  ils n'ont pas de listes.
* Il ne touche pas l'envoi d'essai, qui ne part qu'aux adresses saisies.
* Il ne garde pas le compositeur de courriels (``mail.compose.message`` en envoi de
  masse) appelé directement par RPC : ce chemin ne passe par aucun mailing.
* Avec ``mass_mailing_sms`` installé (ce n'est pas le cas de Blue Fox), ce module
  passe au-dessus de la garde : ``action_send_sms`` reste appelable par RPC sans elle,
  et la relance des SMS en échec les supprime avant le refus (annulé avec la
  transaction d'un clic). La mise en file, la tâche planifiée et ``action_send_mail``
  gardent les SMS.
""",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "LGPL-3",
    "depends": ["mass_mailing"],
    "data": [],
    "installable": True,
    "application": False,
}
