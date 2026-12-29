{
    'name': 'Transfert sécurisé (Secure Transfer)',
    # 18.0.1.27.0: deux habillages pour les quatre courriels. Une marque blanche
    #   (`powered_by` faux) garde SA coquille (logo, nom, couleurs, pied de la
    #   marque) ; une marque « Propulsé par » sort à la mise en page commune
    #   `bf_onboarding_base.bf_mail_layout`, posée à l'envoi par
    #   `_mise_en_page_commune` seulement si sa vue existe (sinon la coquille
    #   reste : rien ne part nu). Le gabarit porte les deux, sans
    #   `email_layout_xmlid`. La migration (end-) convertit chaque langue en
    #   base ; le catalogue fr_CA suit.
    # 18.0.1.26.0: le filet de cycle de vie du seau suit la plus longue
    #   rétention. Relever la rétention d'une marque, ou un défaut de palier,
    #   déclenche une tâche planifiée qui repose la règle d'expiration du
    #   seau, à la hausse seulement, et la passe quotidienne la remet en place
    #   quand la configuration partagée du seau l'a rabaissée.
    # 18.0.1.25.0: « Propulsé par » nomme Symbifox sur la page publique, les
    #   quatre courriels et le certificat d'accès, qui lisaient jusque-là le
    #   nom de la société servie. Un champ par marque (`powered_by_name`,
    #   défaut « Symbifox ») est l'unique source ; la migration le remplit et
    #   écrit au journal chaque marque touchée.
    # 18.0.1.24.0: deux défauts de la page publique. Les tailles de fichiers
    #   suivent la langue du lecteur pour le nombre autant que pour l'unité,
    #   et le logo de la marque est servi par une adresse relative, donc de la
    #   même origine que la page.
    # 18.0.1.23.0: un envoi par destinataire. Les destinataires nommés sont
    #   inscrits dès l'envoi (« pas encore venu »), chacun peut être relancé
    #   seul, et l'assistant sait fendre un envoi en N liens individuels dont
    #   les objets sont recopiés DANS le stockage, sans second téléversement.
    # 18.0.1.22.0: les libellés sont écrits en anglais dans la source, et
    #   fr_CA.po porte le français. Odoo ne traduit jamais vers en_US,
    #   la langue source : un usager réglé en anglais lisait le module
    #   en français.
    # 18.0.1.28.0: « Message seul » à connaissance nulle. Un message sans
    #   fichier est chiffré dans le navigateur (AES-GCM 256), sur la page
    #   publique comme dans l'assistant ; Odoo ne garde que le chiffré et la clé
    #   voyage dans l'ancre du lien. Par défaut, Odoo envoie le lien complet par
    #   courriel : la clé transite le temps de l'envoi (courriel tenu hors de la
    #   file, parti de la mémoire juste après la validation), sans être écrite
    #   en base, au journal ni au fil. « Je transmets le lien moi-même » : aucun
    #   courriel de lien, le lien complet est montré une fois à l'expéditeur.
    #   Option « Ne s'ouvre qu'une fois ». Les messages en clair d'avant restent
    #   lisibles.
    # 18.0.1.29.0: l'envoi ouvert depuis une fiche (tâche, projet, contact,
    #   billet…) garde cette fiche (`origin_model`, `origin_res_id`) et la
    #   tient au courant par des notes internes à son fil : l'envoi, le code
    #   saisi et le message lu, chaque fichier téléchargé une première fois par
    #   personne, la fin de vie du lien. Le journal chaîné reste la preuve : une
    #   note qui échoue ne fait rien tomber. L'assistant propose les pièces de
    #   la fiche, envoyées en COPIE (l'original reste), et pré-remplit l'objet
    #   d'une référence neutre (« Votre dossier #1234 »), jamais du nom de la
    #   fiche : l'objet voyage en clair.
    #   Correctif de sécurité dans la même version : le champ des fichiers
    #   téléversés (assistant d'envoi ET ajout à un brouillon) acceptait par
    #   RPC n'importe quelle pièce jointe d'Odoo, même d'une fiche que l'usager
    #   ne lit pas ; elle partait, puis était EFFACÉE de sa fiche en sudo.
    #   Seules les copies téléversées dans la fenêtre, par l'usager, passent
    #   (`composer_copies_only`).
    # 18.0.1.29.1: les courriels tiennent sur un téléphone. Le lien de secours
    #   `/s/…` et le nom d'un fichier long se coupent (style posé sur le lien
    #   et sur la cellule du nom seulement) ; à 390 px, la carte faisait
    #   486 px. Gabarits noupdate : chaque langue en base est récrite par la
    #   migration (end-) ; les catalogues suivent.
    # 18.0.1.30.0: l'expéditeur ne garde aucune copie complète du lien du
    #   destinataire. L'accusé ne porte plus le lien ; sans destinataire nommé,
    #   le lien est montré une fois à l'écran (journal `link_shown`). Le chatter
    #   masque le lien toujours, code destinataire ou non ; `message_post` masque
    #   le jeton du transfert avant stockage et notification. Reply-To = la
    #   marque. Gabarit noupdate : l'accusé est récrit par la migration (end-).
    # 18.0.1.30.1: les fuites du lien vers l'expéditeur, fermées.
    #   `action_finalize` et `confirm_sender_otp` sont privées (@api.private) :
    #   par RPC, tout usager interne obtenait le lien d'un transfert actif.
    #   L'écran « une fois » retire le lien de la copie de l'action que
    #   l'onglet range dans sessionStorage. Le Reply-To se replie sur le
    #   catchall de la société ; la marque, la société et le catchall sont des
    #   boîtes partagées, gardées même quand l'expéditeur écrit avec la même
    #   adresse. Sans boîte partagée, un envoi dont le From serait une adresse
    #   personnelle (expéditeur, usager, opérateur) est refusé. `message_post`
    #   masque aussi le jeton dans les pièces : un .eml relu décodé (en
    #   compat32 si un en-tête est mal formé), toute autre pièce avec un
    #   masque de même longueur. Migration (end-) : la cellule du nom de
    #   fichier de l'accusé reçoit le style de coupure là où la 18.0.1.29.1
    #   ne l'a pas posé.
    # 18.0.1.32.0: un message seul (sans fichier) est chiffré dans le
    #   navigateur ; s'il arrive en clair à l'assistant d'envoi (RPC, défaut
    #   de contexte, défaut personnel), il est refusé avant d'être enregistré,
    #   à la création comme à l'écriture. Retirer tous les fichiers sous un mot
    #   d'accompagnement vide aussi le mot. Migration (post-) : les assistants
    #   qui gardaient un message en clair sans fichier sont vidés.
    'version': '18.0.1.32.0',
    'category': 'Website',
    'summary': "Transfert de fichiers sécurisé : téléversement direct navigateur → S3, "
               "liens tokenisés avec expiration et mot de passe, journal d'accès "
               "inaltérable (Loi 25), purge automatique, multi-marques",
    'description': """
Symbifox — Transfert sécurisé (Secrets)
=======================================

Transfert de fichiers « WeTransfer maison » propulsé par Odoo :

* **Téléversement direct navigateur → S3** (IDrive E2, résidence Canada) par
  URL présignées — PUT simple sous le seuil, multipart au-delà (fichiers
  multi-Go, reprise sur erreur). Depuis la page publique, les octets ne
  transitent jamais par Odoo.
* **Envoi sécurisé depuis le backend** : un utilisateur interne compose un
  message et/ou joint des fichiers depuis Odoo (ou depuis la fiche d'un
  contact). Le contenu est retenu derrière un code à usage unique. Ce chemin-là
  fait passer les octets par Odoo — il est donc plafonné (25 Mo par défaut,
  100 Mo en dur), et les pièces jointes sont retirées du filestore après dépôt.
* **Liens tokenisés** avec expiration (1 / 7 / 30 jours), mot de passe
  optionnel (pbkdf2_sha512) et budget de téléchargements.
* **Journal d'accès append-only chaîné** (hash-chain SHA-256) : chaque
  consultation, téléchargement, expiration et purge est horodaté serveur —
  la pièce de traçabilité exigée par la Loi 25.
* **Intégrité** : taille vérifiée par HEAD et ETag épinglé à la finalisation,
  revérifié avant chaque téléchargement (bloque le remplacement d'un objet
  après coup).
* **Purge automatique** : les objets S3 sont supprimés à l'expiration ;
  les métadonnées et le journal sont conservés (rétention paramétrable).
* **Multi-marques** : la page publique et les courriels sont habillés selon
  le domaine d'arrivée (Host), avec repli sur la marque par défaut.
* **Filigrane au téléchargement** (option par marque) : chaque PDF est estampé
  au nom du destinataire et à l'horodatage du téléchargement. Odoo sert alors
  les octets lui-même ; les autres fichiers gardent la redirection directe.
* **Certificat d'accès (PDF)** : le journal chaîné rendu opposable — verdict
  d'intégrité recalculé à l'impression, tailles confirmées par le serveur,
  horodatages UTC explicites et la recette pour recalculer la chaîne soi-même.

* **Audience ouverte (salle de données)** : un lien qui ne nomme aucun
  destinataire. Le visiteur déclare son courriel — ou son mobile — reçoit un
  code à usage unique sur ce même canal, et n'accède au contenu qu'après
  l'avoir confirmé. Chaque identité admise est inscrite, porte son propre
  budget de téléchargements, s'estampe sur les PDF qu'elle télécharge et peut
  être bloquée individuellement sans toucher au lien. Le mode s'ouvre depuis
  le backend seulement, sous plafond de visiteurs et liste blanche de domaines.

* **Préréglages de salle de données** : la configuration d'un lien, nommée et
  rejouée — mode, durée, plafond de visiteurs, budget de téléchargement par
  personne, domaines admis, entente. L'expéditeur choisit un préréglage dans
  l'assistant et tout se remplit. Une combinaison que l'envoi rejetterait est
  refusée dès l'enregistrement, et un préréglage que la marque ne peut pas
  honorer entièrement s'applique en le disant.

Les clés d'accès S3 vivent dans ``odoo.conf`` (ou l'environnement), jamais
en base de données.
    """,
    'author': 'Les services de consultation Blue Fox, Inc.',
    'website': 'https://symbifox.com',
    'license': 'Other proprietary',
    'depends': [
        'web',
        'mail',
        'portal',
    ],
    # boto3/botocore are baked into both tenant images (dedicated pip layer).
    # Declared here so Odoo blocks install on an image that lacks them (the
    # check runs BEFORE load, so this is a hard gate, not the s3.py lazy-import
    # UserError — that only covers a boto3 that breaks at runtime).
    # reportlab draws the download watermark overlay; the PDF merge itself goes
    # through odoo.tools.pdf, which is core. All four tenant images carry
    # reportlab (4.1.0), so this gate costs nothing and catches an image without.
    'external_dependencies': {
        'python': ['boto3', 'cryptography', 'reportlab'],
    },
    'data': [
        'security/secure_transfer_security.xml',
        'security/ir.model.access.csv',
        'security/bf_wizard_owner_rules.xml',
        'data/secure_transfer_sequence.xml',
        'data/secure_transfer_brand_data.xml',
        'data/secure_transfer_cron.xml',
        'data/secure_transfer_template_data.xml',
        'data/secure_transfer_mail_template.xml',
        'views/secure_transfer_views.xml',
        'views/secure_transfer_brand_views.xml',
        'views/secure_transfer_template_views.xml',
        'views/secure_transfer_access_log_views.xml',
        'views/secure_transfer_audience_views.xml',
        'views/res_config_settings_views.xml',
        'views/res_users_views.xml',
        'views/secure_transfer_portal_templates.xml',
        'views/reveal_link_wizard_views.xml',
        'views/secure_send_wizard_views.xml',
        'views/extend_expiry_wizard_views.xml',
        'views/add_draft_file_wizard_views.xml',
        'views/menu_views.xml',
        'report/secure_transfer_certificate.xml',
    ],
    'assets': {
        'web.assets_backend': [
            'bf_securetransfer/static/src/zk/**/*',
        ],
    },
    'installable': True,
    'application': True,
    'auto_install': False,
    # Populates the en_CA slot of the noupdate mail templates so contacts get
    # e-mails in their language (see hooks.py + migrations/18.0.1.1.0).
    'post_init_hook': 'post_init_hook',
}
