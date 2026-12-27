# -*- coding: utf-8 -*-
{
    "name": "Documents - Signature native (bf_sign)",
    "version": "18.0.1.0.3",
    "category": "Services/Project",
    "summary": "Une distribution qui exige une signature se fait vraiment"
               " signer : certificat de complétion et piste de vérification,"
               " plutôt qu'une case à cocher",
    "description": """
Documents - Signature native (bf_sign)
======================================

``project.document.distribution`` porte depuis toujours une case **Signature
requise** et une **date de signature**. Rien ne les remplissait : le seul geste
offert était « Marquer accusé reçu », et un portail d'accusé de réception
faisait la même chose côté destinataire. Une politique
qui *exigeait* une signature obtenait donc un accusé de réception, et la case
restait une intention.

La différence compte pour un document qui engage. L'accusé dit « j'ai reçu » ;
la signature dit « je m'engage ». Seul le second produit un certificat de
complétion, une empreinte du document signé et une piste de vérification
scellée, c'est-à-dire quelque chose qu'un auditeur peut ouvrir.

Ce pont branche ``project.document.distribution`` sur ``bf.sign.mixin``, comme
un devis, un bon de commande ou une résolution corporative.

Ce que ça change
----------------

* **« Envoyer pour signature »** sur la distribution. Le destinataire reçoit le
  lien de signature de ``bf_sign`` et signe la version qui lui a été
  distribuée.
* **La signature vaut l'accusé de réception**, et le remplace : dès que la
  demande est signée, la distribution passe à « accusé reçu », estampée à la
  date de signature.
* ⚠️ **Le verrou est dans ``write()``, pas sur un bouton.** Tant qu'une
  distribution exige une signature et n'en a pas, aucun chemin ne peut la
  passer à « accusé reçu » : ni le bouton du back-office, ni le portail, ni une
  tâche planifiée, ni XML-RPC. Un verrou posé sur les boutons connus aurait
  laissé passer le portail, qui n'est même pas une dépendance de ce module.
* ⚠️ **La signature manuscrite reste un chemin valable.** L'aide du champ
  d'origine dit « signature électronique ou manuscrite », et une politique
  signée sur papier existe. Le verrou n'exige donc pas ``bf_sign`` : il exige
  une **date de signature**. Elle vient de ``bf_sign`` avec son certificat, ou
  elle est inscrite à la main par qui a le papier sous les yeux, auquel cas
  l'accusé de réception redevient possible, sous sa responsabilité.

Ce qui se fait signer
---------------------

Le PDF envoyé en signature est **celui que le destinataire lit** : la même
règle que le portail applique déjà : le corps rédigé dans Odoo quand le
document en a un, sinon la pièce jointe de la version.

⚠️ **La preuve, c'est le PDF scellé dans la demande**, pas un renvoi vers la
fiche. ``bf_sign`` conserve les octets exacts et leur empreinte SHA-256 : si le
corps du document est retouché après coup, ce qui a été signé reste lisible tel
qu'il a été signé. C'est précisément ce qu'un accusé de réception ne donne pas.

Ce qu'il ne fait pas
--------------------

* **Il ne fait pas signer les approbateurs.** ``bf_document_approval`` nomme qui
  doit se prononcer sur une version et bloque la publication tant que le tour de
  table n'est pas fini ; ce tour de table reste un vote interne. Faire signer les
  approbateurs eux-mêmes est une autre décision, pas une conséquence de
  celle-ci.
* **Il ne retire aucun chemin.** Une distribution qui n'exige pas de signature
  s'accuse comme avant, au bouton comme au portail.
* ⚠️ **Lancer une signature demande les droits de ``bf_sign``.** L'ACL de
  ``bf.sign.request`` est réservée à ``bf_sign.group_sign_user`` : le bouton
  « Envoyer pour signature » n'apparaît donc qu'à qui peut s'en servir. Un
  compte qui a les droits Documents sans ceux de la signature voit l'avis, peut
  inscrire une signature manuscrite, mais ne lance pas d'envoi.
* ⚠️ **Le portail ne propose pas encore de signer.** Quand une signature est
  exigée, un portail d'accusé de réception affiche toujours son bouton « J'accuse
  réception » ; le clic ne fait plus rien et le destinataire n'est pas orienté
  vers son lien de signature. Le libellé du portail est à reprendre.
""",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",
    "depends": [
        "project_knowledge_matrix",
        "bf_sign",
    ],
    "data": [
        "views/document_distribution_views.xml",
    ],
    "installable": True,
    "application": False,
    "auto_install": True,
}
