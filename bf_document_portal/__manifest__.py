{
    'name': 'Documents — Portail d\'accusé de réception',
    # 18.0.1.1.0 : seuls le porteur du lien et le destinataire accusent
    #   réception (un employé qui LIT la distribution n'accuse plus pour un
    #   collègue) ; le portail sert la version DISTRIBUÉE, rien pour une
    #   distribution rappelée, jamais le corps vivant d'une version en
    #   préparation ; la liste de
    #   « Mes documents » ouvre enfin les documents d'un usager portail.
    'version': '18.0.1.1.0',
    'category': 'Services/Project',
    'summary': "Portail où un destinataire consulte une politique ou procédure "
               "distribuée et en accuse réception, avec ou sans compte.",
    'description': """
Documents — Portail d'accusé de réception
=========================================

Compagnon portail de ``project_knowledge_matrix``. Donne au destinataire d'une
distribution (``project.document.distribution``) une page où il consulte le
document et clique « J'accuse réception » — sans qu'un employé ait à le faire
en son nom depuis le back-office.

Accès
-----
Le destinataire n'est pas forcément un utilisateur portail : les politiques et
procédures internes vont à des employés, les documents clients à des contacts.
On suit donc le patron portail standard d'Odoo (comme les factures) :

* ``project.document.distribution`` hérite de ``portal.mixin`` (jeton d'accès) ;
* la page ``/my/documents/<id>`` est atteignable soit par un utilisateur portail
  qui *est* le destinataire, soit par le lien à jeton ``?access_token=`` envoyé
  par courriel — pas de connexion requise dans ce second cas.

Étanchéité (même principe que bf_meeting_portal)
------------------------------------------------
Aucun droit ORM n'est accordé au groupe portail : le contrôleur est la seule
porte. Il vérifie l'accès (login *ou* jeton) via ``_document_check_access``,
puis ``sudo()``. Les gabarits ne reçoivent que des dictionnaires en liste
blanche ; le corps du document n'est exposé que rendu, jamais l'enregistrement.

L'accusé de réception
---------------------
``_portal_acknowledge()`` ne passe de ``pending`` à ``acknowledged`` qu'une
fois, estampe la date et le destinataire, et journalise dans le fil. Un
document déjà accusé, remplacé ou rappelé n'offre plus le bouton.

Seuls le porteur du lien et le destinataire lui-même accusent réception : un
employé qui a seulement le droit de LIRE la distribution n'accuse pas au nom
d'un collègue (cela se fait au back-office, où ça se voit).

Le texte servi
--------------
Le portail sert la version DISTRIBUÉE, sous son numéro, jamais « le document
tel qu'il est aujourd'hui ». Une distribution rappelée ne sert plus rien ; le
corps rédigé d'une version encore en préparation (le brouillon vivant) ne se
sert jamais.
    """,
    'author': 'Les services de consultation Blue Fox, Inc.',
    'website': 'https://symbifox.com',
    'license': 'LGPL-3',
    'depends': ['project_knowledge_matrix', 'portal'],
    'data': [
        'views/document_portal_templates.xml',
    ],
    'installable': True,
    'application': False,
    'auto_install': False,
}
