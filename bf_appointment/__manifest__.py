{
    "name": "Symbifox Appointment",
    # 18.0.2.32.0: availability fix — attended events marked show_as='free' no longer block the slot picker (Google all-day "Bureau"/working-location sync events blanked every morning; signalé par un locataire)
    # 18.0.2.33.0: localisation FR — (1) picker: jours/mois via babel au lieu de strftime %A/%B (locale C = anglais); (2) tous les libellés backend francisés à la source (le fr.po ne se chargeait jamais — mauvais format de référence), incl. champs de base OCA relabellés via override incrémental; (3) ventilation du « Modifications Deadline » OCA en 2 réglages : modifications_deadline = « Préavis minimum avant réservation » (plancher dispo, inchangé) + nouveau modification_lock_hours = « Délai limite de modification/annulation » (verrou, via _compute_is_overdue). Demandé par un locataire.
    # 18.0.2.40.0: lot d'ouverture — surface stable pour les modules satellites.
    #   (1) resource.booking.type._bf_candidate_slots() : grille de créneaux d'un TYPE sans réservation persistée;
    #   (2) resource.booking.type._bf_create_booking() : fabrique de réservation depuis une source externe;
    #   (3) bf_source / bf_source_ref sur resource.booking : provenance NON typée (une chaîne « modele,id »
    #       résolue au clic) — un m2o vers un modèle satellite rendrait celui-ci obligatoire, défaut visible
    #       uniquement en installation neuve; (4) bf_rate_limit() : seau de limitation nommé, réutilisable par
    #       un satellite qui ouvre ses propres routes publiques. Les 3 limiteurs existants restent intacts.
        # 18.0.2.41.0: _bf_create_booking refuse une heure hors disponibilités AVANT de créer.
    #   Sans ce contrôle, OCA n'affecte aucune ressource, la réservation naît corrompue en silence, et
    #   l'erreur surgit plus tard sur une opération sans rapport. Vérifier après création est impossible :
    #   lire combination_id déclenche la validation OCA, qui lève avant qu'on puisse intervenir.
    # 18.0.2.42.0: liens de réservation personnels (« one-time booking »). Assistant
    #   « Créer un lien de réservation » (2 écrans : réglage, puis lien copiable), expiration, usage
    #   unique, invités additionnels. Le mécanisme existait déjà — une réservation en attente porte un
    #   jeton et sa page de choix de créneau; ce lot ajoute la durée de vie, le verrou d'usage, et
    #   surtout une page qui DIT pourquoi un lien mort ne marche plus au lieu de rediriger en silence.
    # 18.0.2.42.1: le lien « Annuler » de l'ICS rendait un 405 brut — la route n'acceptait que POST,
    #   or ce lien se clique depuis l'agenda, donc en GET. Le GET rend désormais une page de
    #   confirmation avec formulaire; la mutation reste en POST, car les antivirus de messagerie
    #   suivent les liens et annuleraient des rendez-vous tout seuls. Signalé en production 2026-08-20.
    # 18.0.2.43.0: raccourcis de création de lien — bouton « Insérer un lien de rendez-vous » dans le
    #   compositeur de courriel (le destinataire et le type sont déjà connus, le lien s'ajoute à la fin
    #   du message) et bouton équivalent sur la fiche de contact. Fabrique factorisée en
    #   resource.booking.type._bf_create_onetime_link(), partagée avec l'assistant du menu.
    # 18.0.2.43.1: deux correctifs au bouton du compositeur, signalés en production le 2026-08-20.
    #   (1) `body` est un Markup : y concaténer une str ÉCHAPPAIT les balises, le rédacteur voyait
    #       « &lt;p&gt;&lt;a href… » en clair. On repasse par str() avant toute opération.
    #   (2) le lien atterrissait SOUS la signature, ce qui se lit comme une note de bas de page.
    #       Odoo compose `{texte}<br>{signature}` sans marqueur : on repère la signature de
    #       l'usager elle-même, et on insère avant elle (ou avant un historique cité).
    # 18.0.2.43.2: le repérage de la signature ne peut pas être littéral — Odoo assainit le HTML à
    #   l'écriture (mesuré : 11 337 car. -> 10 700, espaces insérés dans les styles). Comparaison sans
    #   espaces et sur un préfixe, la tête de la signature survivant à l'assainissement.
    # 18.0.2.44.0: second bouton « Copier un lien de rendez-vous » dans le compositeur, et fenêtre de
    #   copie partagée (widget natif CopyClipboardURL) pour le compositeur, la fiche de contact et la
    #   réservation. ⚠️ La copie n'est pas faite côté serveur : écrire dans le presse-papiers exige une
    #   activation récente par l'usager, et une copie après aller-retour serveur est bloquée en silence
    #   par Safari et certaines versions de Chrome. Le clic sur le bouton natif garde le geste.
    # 18.0.2.45.0: champ « autres invités » sur le formulaire public, avec DOUBLE CONFIRMATION du
    #   demandeur. Les adresses saisies restent en attente; un courriel dédié
    #   part au demandeur une fois son créneau choisi, et seul un POST depuis cette page envoie les
    #   invitations. 🔴 Le GET ne décide rien : les antivirus de messagerie suivent les liens, un GET
    #   qui confirmerait produirait exactement le pourriel que ce dispositif existe pour empêcher.
    #   Aucun res.partner créé avant confirmation. Réponses du formulaire retirées de la description
    #   d'agenda dès qu'un invité est confirmé, sauf réglage contraire sur le type.
    # 18.0.2.45.1: (1) commentaires et données de test dépersonnalisés avant publication — noms de
    #   clients, de personnes et identifiants de conversation retirés de la SOURCE, pas seulement de la
    #   copie publiée : une curation qu'un futur rsync écrase ne protège rien. (2) défaut trouvé au
    #   passage : une signature compactée sous 60 caractères ne déclenchait aucun essai de repérage,
    #   le lien retombait en fin de courriel EN SILENCE. Repli sur la signature entière + seuil à 12.
    # 18.0.2.45.2: trois références dans le SCSS, manquées par l'audit de publication — sa liste de
    #   fichiers couvre .py .xml .csv .js .md .po .pot, PAS .scss. Balayer SANS filtre d'extension.
    # 18.0.2.46.0: convergence des copies locataires. Trois fonctions qui
    #   vivaient chez un seul locataire remontent dans le canonique, pour que
    #   le prochain déploiement soit un déploiement et non une fusion :
    #   (1) rappels par SMS (canal + corps GSM-7 par planification, garde-fou
    #       de rédaction, budget par exécution, repli courriel systématique) ;
    #   (2) champ « Société » facultatif sur le formulaire public, par type ;
    #   (3) borne mémoire des limiteurs de débit (_MAX_TRACKED_IPS) + abandon
    #       des IP inactives, y compris sur le seau nommé que personne
    #       ne bornait.
    #   Aucun changement de comportement à l'installation : le canal vaut
    #   « courriel » et « Société » est décoché par défaut.
    #   Au passage : `guest_state` partageait son libellé avec `guest_ids`
    #   (« Invités additionnels »). Odoo ne le signale qu'au chargement d'un
    #   registre NEUF, donc jamais sur un locataire déjà monté.
    # 18.0.2.47.0: trois défauts du lien de réservation personnel, signalés en
    #   production le 2026-08-20.
    #   (1) ⚠️ La description de l'événement d'agenda ne retombe PLUS sur le
    #       conseil au demandeur. Un lien personnel ne passe par aucun
    #       formulaire d'accueil : le repli se déclenchait donc à tous les
    #       coups, et l'agenda (puis l'invitation .ics, puis Nextcloud)
    #       affichait « Décrivez brièvement le sujet… » à la place du sujet.
    #       Une consigne adressée à quelqu'un d'autre, pour un moment déjà
    #       passé, vaut moins qu'une description vide. Même règle sur l'autre
    #       chemin de repli (invité confirmé sans partage des réponses).
    #   (2) Titre choisi à la main dans l'assistant : le champ est pré-rempli
    #       avec le titre calculé et reste modifiable. Il suit le type et le
    #       destinataire tant qu'on n'y a pas touché — d'où `suggested_name`,
    #       qui distingue « rien saisi » de « saisi exactement ça ».
    #   (3) Rattrapage des événements déjà porteurs de la consigne, par
    #       migration.
    # 18.0.2.48.0: la langue du réservant, constatée en production le
    #   2026-08-21 sur un prospect anglophone qui a tout reçu en français.
    #   (1) ⚠️ Le formulaire créait le contact SANS `lang`. Il héritait donc
    #       du contexte de la requête — fr_CA sur l'URL sans préfixe — et
    #       comme tous les gabarits de rendez-vous rendent avec
    #       `lang = {{ object.partner_id.lang }}`, l'anglophone recevait du
    #       français. Pire, ça survivait à la réservation : la fiche restait
    #       française pour toute correspondance ultérieure. `_visitor_lang()`
    #       prend le meilleur signal disponible — préfixe d'URL, puis témoin
    #       `frontend_lang`, puis Accept-Language — et le pose à la création.
    #       Jamais sur un contact existant : on n'écrase pas une valeur tenue
    #       à la main.
    #   (2) Un visiteur SANS signal explicite (ni préfixe d'URL, ni témoin)
    #       est redirigé une fois vers sa langue sur les pages publiques en
    #       GET. Un choix explicite gagne toujours : c'est tout le sujet de la
    #       régression du 2026-05-20, où l'en-tête Accept-Language écrasait un
    #       passage volontaire au français et rendait la bascule inutilisable.
    #       La redirection (plutôt qu'un simple changement de contexte) fait
    #       tenir le choix : la langue vit dans l'URL, donc tous les liens de
    #       la page la portent. Le contrôle du préfixe à l'entrée est aussi ce
    #       qui empêche la boucle.
    #   (3) 18.0.2.48.1 : deux defauts trouves a l'essai en direct, pas a la
    #       lecture. La garde anti-boucle portait sur le CHEMIN, or Odoo retire
    #       le prefixe de langue AVANT le routage — /en/appointment se
    #       redirigeait vers lui-meme, sans fin. Et le simple fait qu'un temoin
    #       `frontend_lang` existe annulait la redirection : un anglophone de
    #       retour restait donc coince sur la page francaise. Les deux se
    #       reglent sur la langue RESOLUE du contexte, et le temoin est
    #       desormais lu (il prime sur l'en-tete) au lieu d'etre seulement
    #       constate.
    #   (4) 18.0.2.48.2 : les messages d'erreur du formulaire etaient des
    #       chaines francaises en dur. Un anglophone qui laissait un champ
    #       vide se faisait repondre en francais sur une page anglaise.
    #       Helper `_msg(fr, en)`, aligne sur les ternaires deja utilises par
    #       les gabarits publics.
    #       18.0.2.48.3 : le refus du limiteur de debit restait francais lui
    #       aussi — trouve par le harnais de QA « visiteur externe virtuel »
    #       (scripts/_qa_bf_appointment_visitor_lang_20260821.py), pas a l'oeil.
    # 18.0.2.49.0: les consentements cessent d'etre l'affaire du seul
    #   formulaire d'accueil.
    #   ⚠️ Le constat : TOUTE la validation vivait dans le POST de
    #   `/appointment/<slug>/book`. Les trois autres chemins de creation —
    #   lien personnel, `_bf_create_booking()` d'un satellite, saisie au
    #   back-office — n'y passent jamais. Une reservation pouvait donc naitre,
    #   se confirmer et produire une rencontre enregistrable sans qu'aucun
    #   consentement ait ete ni verifie ni demande. Quatre portes, une seule
    #   gardee.
    #   (1) Surface unique sur `resource.booking` : `_bf_required_consents()`,
    #       `_bf_missing_consents()`, `_bf_record_consent()` (ecrivain UNIQUE
    #       du couple consentement + preuve, partage avec le formulaire
    #       d'accueil) et `_bf_ensure_consents()`, point d'entree des quatre
    #       chemins. La recherche du consentement actif remonte du controleur
    #       vers `res.partner._bf_active_consent` : elle est portee par le
    #       CONTACT, pas par la page qui la lit.
    #   (2) Collecte EN BANDE sur la page de choix de creneau. Le modal de
    #       confirmation par creneau etait deja un formulaire POST; le bloc
    #       s'y insere, et `/confirm` ecrit la meme preuve que le formulaire
    #       public. Rien ne s'affiche quand c'est deja au dossier.
    #       ⚠️ Un champ cache dit au POST que la question a ete POSEE : sans
    #       lui, une case absente et une case decochee arrivent identiques au
    #       serveur, et l'on consignerait des refus que personne n'a exprimes.
    #       ⚠️ Pas de `required`, contrairement au formulaire d'accueil : la
    #       personne n'a qu'un lien et aucun autre type a choisir. Un
    #       consentement manquant empeche l'ENREGISTREMENT, pas le rendez-vous.
    #   (3) Demande HORS BANDE en repli, depuis `action_confirm` : consentement
    #       en attente + courriel a lien public, par le mecanisme de
    #       `privacy_consent`. Idempotente, et muette faute d'adresse ou de
    #       modele d'avis. Un refus n'est jamais redemande.
    #   (4) `bf_consent_state` sur la reservation (au dossier / demande /
    #       refuse / manquant), en fiche, en liste et en FILTRE. Non stocke, et
    #       c'est delibere : la verite est portee par le contact, un
    #       consentement accorde ailleurs change l'etat de toutes ses
    #       reservations d'un coup et aucune chaine de `depends` ne voit ca.
    #   Hors perimetre, constate au passage : `bf_appointment` est le SEUL
    #   module qui touche `privacy.consent`. Rien en aval ne le LIT, donc rien
    #   n'empeche encore techniquement l'enregistrement d'une rencontre non
    #   consentie. Ce lot rend l'etat lisible et cherchable; le brancher au
    #   traitement des rencontres reste a faire.
    # 18.0.2.50.0: 🔴 `action_confirm` etait defini DEUX FOIS dans le meme corps
    #   de classe (`resource_booking.py`). Python garde le dernier, en silence :
    #   le lot 2.49.0, en ajoutant l'accroche des consentements sous ce nom, a
    #   efface la methode d'origine et avec elle la generation de l'URL visio,
    #   dont elle etait le SEUL appelant — ainsi que le retrait des ressources
    #   non retenues d'un K-of-N sur l'evenement d'agenda. Constate en prod : la
    #   seule reservation confirmee apres la mise a jour porte un
    #   `video_room_token` vide et le lien de la salle GENERIQUE partagee, la ou
    #   les precedentes ont chacune leur salle dediee. Les deux corps sont
    #   fusionnes en une seule methode, les consentements EN DERNIER (c'est le
    #   seul geste qui sorte du systeme, et un rollback ne rappelle pas un
    #   courriel). Deux tests neufs : la salle apres confirmation, et un controle
    #   STRUCTUREL qui refuse tout nom defini deux fois dans une classe — le
    #   defaut n'etait pas metier, il etait dans le silence de Python.
    #   Sept correctifs portes dans la meme passe :
    #   (1) `_compute_attendee_resources` relisait les disponibilites d'une
    #       ressource A L'INTERIEUR de la boucle des sous-ensembles (jusqu'a
    #       C(N-1,K-1) fois chacune) et ignorait `exclude_public_holidays`, que
    #       la grille qui a PROPOSE le creneau emploie : un jour ferie pouvait
    #       faire diverger l'attribution de l'offre.
    #   (2) ⚠️ Le cron des courriels cherchait SANS borne de date. Le declencheur
    #       « avant » a son plafond (`now < start`), « apres » n'en avait aucun :
    #       activer une planification « apres » — ou repasser un vieux type en
    #       public, ce qui seme les planifications par defaut — aurait envoye le
    #       suivi a TOUTES les reservations passees du type d'un coup. L'horizon
    #       est deduit des planifications actives, pas choisi en dur.
    #   (3) La reparation des salles visio ne traitait qu'un cas sur deux :
    #       `_fallback_booking_shlink` marque la reservation en secours meme
    #       quand Shlink n'a rien cree, et le cron tentait alors de repointer un
    #       slug inexistant — la reservation restait sur la salle commune
    #       indefiniment. Elle reecrit desormais le lien sur la reservation et
    #       son evenement.
    #   (4) 🔴 Deux secrets transitaient par des tables REELLES. Le lien de
    #       reservation (qui vaut jeton d'acces) etait recopie dans
    #       `bf.appointment.onetime.wizard.url`, et le mot de passe applicatif
    #       Nextcloud arrivait EN CLAIR dans `res_config_settings` : un modele
    #       transitoire est une vraie table, l'enregistrement y survit une heure
    #       par defaut et part dans les sauvegardes prises entre-temps. Les deux
    #       champs deviennent calcules non stockes.
    #   (5) `_generate_slug` gardait les accents (`\w` est unicode en Python 3)
    #       et verifiait l'unicite sans `active_test=False` : adresses publiques
    #       accentuees, et collision possible avec un type ARCHIVE, qui ressortait
    #       en violation de contrainte SQL.
    #   (6) La protection contre le double envoi etait ecrite deux fois, sur les
    #       memes formulaires, et les deux versions se contredisaient. Celle de
    #       `timezone_detect.js` desactivait le bouton de facon synchrone (ce que
    #       `processing_buttons.js` evite explicitement) et ecrivait son libelle
    #       en francais en dur, sur une page qui peut etre anglaise.
    # 18.0.2.51.0: second lot de menage — aucune fonctionnalite neuve, que du
    #   poids en moins et des proprietes qui n'avaient aucun filet.
    #   (1) UN SEUL formulaire de confirmation sur la page de choix de creneau.
    #       Il y en avait un PAR CRENEAU, chacun avec son modal complet — texte
    #       de consentement et jeton CSRF compris — soit des centaines par page
    #       sur un mois charge, pour n'en soumettre jamais qu'un. La bulle
    #       cliquee porte son creneau en `data-bf-*`. Aucun repli perdu :
    #       `data-bs-toggle` est deja du Bootstrap, donc sans JavaScript aucun
    #       modal ne s'ouvrait et aucune confirmation n'etait possible.
    #   (2) Les trois limiteurs de debit ecrits a la main repassent par le seau
    #       nomme du lot d'ouverture. Ils avaient DIVERGE : seul celui des
    #       jetons abandonnait les IP inactives, les deux autres attendaient le
    #       seuil de 10 000 pour tout vider — ce qui remet a zero le compteur de
    #       tout le monde, y compris celui qu'on est en train de plafonner.
    #       Sémantique inchangee, verrouillee par des tests.
    #   (3) `_send_appointment_email` prend un `recipient` EXPLICITE. La
    #       detection par presence de la chaine « user_id » dans `email_to`
    #       reste en repli pour les appelants externes (et pour le gabarit d'une
    #       planification, choisi par un administrateur), mais un gabarit qui
    #       nommerait `user_id` pour toute autre raison faisait basculer en
    #       silence le courriel d'un CLIENT dans le fuseau et la langue de
    #       l'organisateur.
    #   (4) La piece .ics ne survit plus a l'envoi : elle est dans le message
    #       remis, aucun gabarit ni aucune page ne la reference, et il s'en
    #       accumulait une par courriel (530 en prod BF). Retiree seulement sur
    #       envoi reussi — un message reste en file en a encore besoin. Une
    #       migration balaie les residus non rattaches a un message.
    #   (5) `_search_bf_consent_state` calcule une fois par couple
    #       (demandeur, type) au lieu d'une fois par reservation : l'etat est
    #       une fonction pure de ces deux-la, et un client fidele payait vingt
    #       fois le prix pour vingt fois la meme reponse.
    # 18.0.2.52.0: le type par défaut des liens rapides devient réglable depuis l'interface.
    #   `appointment_quick_link_type_id` existait sur res.company et sur res.config.settings
    #   depuis 2.43.0, mais n'était posé dans AUCUNE vue — vérifié : zéro occurrence dans
    #   ir_ui_view en prod BF. Le message d'erreur du module renvoyait pourtant à
    #   « Configuration, sous Type pour les liens rapides ». Faute de place où le poser, les
    #   deux boutons du compositeur et celui de la fiche de contact retombaient toujours sur
    #   le repli (premier type public ET listé, trié par séquence), sans recours autre que
    #   de réordonner les séquences — ce qui déplace aussi la page publique.
    # 18.0.2.52.1: 🔴 PANNE DE PRODUCTION — plus aucune réservation n'était possible.
    #   Depuis le modal de confirmation PARTAGÉ (2.51.0), le créneau ne vit plus dans le
    #   HTML de chaque bulle : `timezone_detect.js` le recopie de la bulle cliquée vers le
    #   champ caché `when`. Or ce fichier accrochait son init à `DOMContentLoaded`, et
    #   `web.assets_frontend` est servi en bundle PARESSEUX (`<script data-src=…>`) qu'Odoo
    #   n'injecte que sur l'événement `load`. L'événement était donc déjà passé : l'init
    #   n'a jamais tourné, `when` partait vide, et le serveur répondait « Format de date
    #   invalide » à chaque essai. Aucune erreur en console, aucune trace côté serveur
    #   autre qu'un 303 : Bootstrap vit dans le MÊME bundle et fonctionne, donc le modal
    #   s'ouvrait normalement et la page paraissait saine. Signalé par un client après six
    #   tentatives. Garde `document.readyState` + recopie du créneau au clic par délégation
    #   sur `document`, hors de l'init, pour que la réservation survive à une init en panne.
    #   ⚠️ Au passage, deux autres fonctions de ce fichier étaient mortes depuis toujours
    #   pour la même raison : la détection du fuseau horaire du visiteur et le masquage des
    #   consentements déjà au dossier.
    # 18.0.2.52.2: 🔴 un rendez-vous confirmé s'annulait TOUT SEUL. Les routes `/cancel` et
    #   `/guests` gardent leur mutation derrière la méthode HTTP, et la garde était écrite
    #   `if method == "GET": <demander>` — donc « tout le reste MUTE ». Or Werkzeug ajoute
    #   HEAD d'office à toute règle qui accepte GET, et `httprequest.method` vaut alors
    #   « HEAD » : la garde était fausse, et la requête tombait dans la branche qui mute.
    #   Les antivirus de messagerie et les aperçus de lien sondent en HEAD, justement parce
    #   que c'est censé ne rien changer. Le lien « Annuler » part dans la description de
    #   l'ICS : un rendez-vous client confirmé cinq minutes plus tôt a donc été annulé sans
    #   que personne ne clique (production BF, 2026-08-24). Reproduit avec un seul
    #   `curl -I`. Sur `/guests`, le même trou faisait partir les invitations aux invités,
    #   c'est-à-dire exactement le pourriel que la double confirmation existe pour empêcher.
    #   La garde énumère désormais ce qui MUTE (`!= "POST"`), jamais ce qui ne mute pas.
    #   ⚠️ Le commentaire de 2.42.1 disait déjà « la mutation reste en POST » : l'intention
    #   était juste, la condition ne l'exprimait pas. Une garde se teste par la méthode
    #   qu'elle laisse passer, pas par celle qu'elle nomme.
    # 18.0.2.52.3: 🔴 « Copier un lien de rendez-vous » FERMAIT le courriel en cours de
    #   rédaction. Le bouton rendait une action `target: "new"` (la fenêtre du lien), et le
    #   client ne l'empile pas sur le compositeur : il RETIRE le dialogue courant avant
    #   d'ouvrir le suivant (`action_service.js`, `_updateUI`). Le brouillon survivait en
    #   base — un bouton `type="object"` enregistre l'assistant avant d'appeler la méthode —
    #   mais plus rien à l'écran n'y ramenait. Signalé en production le 2026-08-25.
    #   Le lien s'affiche désormais DANS le compositeur (widget de copie natif, le geste et
    #   la copie restent collés), et les deux boutons partagent `_bf_reopen_composer()`.
    #   Un second clic réutilise le lien tant qu'il tient et que le destinataire n'a pas
    #   changé : le lien restant à l'écran, recliquer est naturel, et sans garde chaque clic
    #   laissait une réservation en attente derrière lui.
    # 18.0.2.52.4: 🔴 le bouton « Share » ouvrait l'assistant de partage d'Odoo, qui
    #   expédie « Cher(e) X, Untel vous a invité à accéder au/à la resource booking » :
    #   le nom technique du modèle, sans date, sans heure, sans .ics — à un CLIENT.
    #   Il devient « Renvoyer les invitations » et emprunte le chemin de l'envoi
    #   automatique : même gabarit brandé, même pièce jointe, langue et fuseau du
    #   lecteur. `_bf_resend_invitations()` est le point d'extension pour les
    #   réservations à plusieurs destinataires (le sondage de disponibilités).
    # 18.0.2.54.0: la tuile « Bookings » de l'accueil du portail prend l'icône de
    #   l'application Rendez-vous (`static/description/icon.png`) au lieu de l'icône
    #   générique de resource_booking. Gabarit hérité `portal_my_home_rendez_vous_icon`,
    #   un seul attribut change. Demandé le 2026-09-04 en relisant l'aperçu du portail
    #   d'un client.
    # 18.0.2.54.1: correctif de 2.54.0. Le sélecteur du gabarit hérité s'évaluait sur la
    #   page d'accueil combinée et repeignait la tuile « Vos commandes » au lieu de
    #   « Bookings ». Ancré sur le compteur des réservations (booking_count), unique.
    # 18.0.2.54.2: l'icône de la tuile « Bookings » passe en 64 x 64 (static/src/img/portal_icon.png),
    #   la taille déclarée des icônes voisines ; l'icône d'application sortait trop grande.
    # 18.0.2.55.0: 🔴 la salle Nextcloud Talk d'un rendez-vous naissait avec le SEUL robot pour
    #   participant. L'hôte y entrait par le lien public comme un invité : aucun droit de
    #   modération, aucune notification, et la salle n'apparaissait nulle part dans sa liste.
    #   Nouveau paramètre `bf_appointment.nc_talk_moderators` — entrées « compte_nc » ou
    #   « login_odoo=compte_nc », séparées par des virgules — dont les comptes sont ajoutés
    #   puis PROMUS modérateurs après la création. Vide = comportement d'avant. La pose ne
    #   bloque jamais : une salle sans modérateur reste une salle joignable.
    # 18.0.2.55.1: 🔴 the .ics ORGANIZER is built from a PARSED address.
    #   `"mailto:" + partner.email` assumed a field holding nothing but an
    #   address. A partner carrying a FORMATTED one (`"A name"
    #   <mailbox@example.com>`) produced `ORGANIZER:mailto:"…" <…>`, which is
    #   not a valid URI under RFC 6068: a client that rejects the URI rejects
    #   the whole VEVENT.
    # 18.0.2.56.0: 🔴 une page de créneaux à Montréal proposait des heures de
    #   PARIS. La chaîne d'affichage côté client lisait `res_partner.tz` EN PREMIER, or
    #   ce champ n'est pas rempli par la personne qu'il décrit : un lot d'import avait
    #   posé `Europe/Paris` sur des centaines de fiches québécoises (mesuré en
    #   production, 2026-09-10).
    #   La chaîne devient : fuseau du NAVIGATEUR → fenêtre d'affichage du type
    #   (Montréal) → calendrier de la société → défaut. La fiche du contact en sort.
    #   Nouveau champ `bf_visitor_tz` sur la réservation : le fuseau détecté suit la
    #   réservation au lieu de vivre le temps d'une page, donc la grille, la page de
    #   confirmation, les courriels et le .ics disent tous la même heure. Il est écrit
    #   au POST (formulaire d'accueil, puis confirmation du créneau), jamais à
    #   l'affichage — un GET ne doit rien changer, les antivirus de messagerie suivent
    #   les liens (cf. 2.52.2). La détection est EN LIGNE dans le gabarit, pas dans
    #   `timezone_detect.js` : ce bundle est paresseux et n'arrive qu'à `load`, donc la
    #   grille serait déjà affichée dans le mauvais fuseau (cf. 2.52.1). Un visiteur
    #   déjà dans le bon fuseau ne recharge jamais. Au passage, un `?tz=` illisible est
    #   jeté avant l'étiquette : la page annonçait une ville qui n'avait pas produit
    #   les heures affichées.
    # 18.0.2.57.0: la page publique REPREND le lien de réservation personnel actif de la
    #   personne au lieu d'ouvrir une réservation neuve à côté. Un lien
    #   personnel est une réservation en attente, et le titre écrit par l'organisateur vit
    #   sur cet enregistrement : réserver par la page publique le laissait derrière, avec
    #   son titre, et l'agenda affichait le calcul par défaut « Type - Organisation x
    #   Marque ». Ce n'est pas un cas tordu — le courriel qui porte le bouton personnel
    #   porte AUSSI le lien d'agenda de la signature, sur tous les envois depuis Odoo, donc
    #   les deux liens arrivent toujours ensemble (mesuré en production, 2026-09-10).
    #   La reprise garde le titre, l'organisateur et les participants du lien,
    #   n'écrit que ce que le visiteur vient de choisir (lieu, durée, fuseau), et repart des
    #   réponses et invités du formulaire courant. Correspondance sur le courriel saisi,
    #   sans le jeton : un tiers qui connaît l'adresse peut reprendre le lien et lire le
    #   titre — arbitrage assumé contre la rencontre fantôme que produit un lien orphelin.
    # 18.0.2.57.1: 🔴 le bouton « Ouvrir dans Odoo » de la notification organisateur
    #   rendait « L'action “all-bookings” n'existe pas. ». Le gabarit
    #   pointe vers /odoo/all-bookings/<id> depuis toujours, mais en 18.0 ce segment ne
    #   se résout que si un `ir.actions.actions` porte ce `path` — aucun ne le portait,
    #   ni chez OCA ni ici. Le chemin est posé sur `resource_booking.resource_booking_action`
    #   (data/appointment_menu.xml) plutôt que de réécrire l'URL du gabarit : celui-ci est
    #   en noupdate="1", donc un -u ne le toucherait pas et il aurait fallu réécrire le
    #   corps en base sur chaque locataire. Nommage aligné sur Odoo (all-tasks,
    #   all-timesheets). Un test relit désormais TOUS les liens /odoo/ des gabarits du
    #   module et exige qu'ils se résolvent comme le fait le routeur.
    # 18.0.2.58.0: 🔴 cancelling a booking stops ERASING its calendar event.
    #   Measured before touching it, on a real calendar: EVERY cancelled booking
    #   had `meeting_id` empty, without exception — the agenda keeps no trace of
    #   a slot that was held and then lost. What made the erasure necessary was
    #   slot blocking, and `show_as` alone has settled that since 2.32.0: the
    #   event therefore stays where it is, struck through (`bf_event_status`) and
    #   marked Available. Three guards the reversal made necessary: the orphan
    #   cleanup cron learns not to reclaim the kept trace; its "does a booking
    #   still point at this?" probe searched with `active_test` on by default, so
    #   it saw NO cancelled booking — precisely the only ones concerned; and
    #   `_prepare_meeting_vals` restates the mark, without which OCA's
    #   `_sync_meeting` — which runs on every write — put the slot back to busy
    #   under a status still reading "cancelled". Adds the backend cancellation
    #   dialog: the branded notice existed, but only the public page ever posted
    #   it — cancelling from Odoo told nobody.
    # 18.0.2.59.0: deux ouvertures pour les satellites qui offrent une page par
    #   objet réservable (première cliente : les visites de propriétés).
    #   (1) `_bf_candidate_slots(combination=...)` : la grille d'UNE combinaison,
    #       au lieu de l'union de toutes celles du type. Sans ce paramètre, une
    #       page par adresse répond avec les disponibilités de n'importe quelle
    #       autre adresse du même type.
    #   (2) `slot_capacity` sur le type : nombre de réservations acceptées sur un
    #       même créneau. À 1, le défaut, le calcul est bit à bit l'ancien. Au-delà,
    #       le créneau reste offert jusqu'au plafond, ce qu'exige une visite libre.
    #       ⚠️ Le contrôle de place est une lecture, et deux lectures simultanées
    #       voient la même place : `write()` pose un verrou sur la ligne du type
    #       quand l'heure est écrite sur un type à plusieurs places. La page
    #       publique, qui ne fait que regarder, n'attend jamais.
    # 18.0.2.60.0: une troisième ouverture pour les satellites — des liens en plus,
    #   posés par le satellite et rendus par les QUATRE surfaces que voit le
    #   demandeur. Première cliente : l'ordre du jour du rendez-vous.
    #   `bf_extra_links()` rend une liste de {label, url, help} et
    #   vaut [] ici; `bf_extra_cta_html()` en fait un bouton de courriel.
    #   ⚠️ La méthode vit DANS ce module, et pas dans le satellite : les gabarits
    #   de courriel l'appellent par leur `body_html`, et un locataire sans
    #   satellite rendrait sinon une erreur au lieu d'une confirmation.
    #   Les quatre surfaces : le courriel de confirmation et les quatre rappels,
    #   la page publique du rendez-vous, la description de l'.ics, et celle de
    #   l'événement d'agenda (donc le CalDAV).
    # 18.0.2.62.2: /appointment porte enfin un H1 (« Prendre rendez-vous »,
    #   taille H2 conservée par la classe `h2`), pour le référencement.
    # 18.0.2.64.0: les courriels passent par la mise en page commune
    #   (`bf_onboarding_base.bf_mail_layout`, que `bluefox_branding` remplace
    #   par la sienne) ; voir le README. Publie aussi le limiteur borné du
    #   formulaire public : plus de `clear()` passé 10 000 adresses.
    # 18.0.2.64.2: le champ `resource_booking_ids` que resource_booking (OCA)
    #   pose dans le formulaire de rencontre est réservé au groupe Réservations
    #   (views/calendar_event_booking_access.xml). Sans lui, un compte interne
    #   sans ce groupe ne pouvait ouvrir aucune rencontre enregistrée.
    # 18.0.2.65.0: titre complet de la rencontre dans les courriels et le .ics ;
    #   titre public sur les pages à jeton ; portail OCA par jeton renvoyé aux
    #   pages du module ; clé de confirmation des invités ; fil fermé au jeton.
    # 18.0.2.66.0: pont vie privée de la prise de rendez-vous. Finalité
    #   « Prise de rendez-vous » et règle RDV-001 au registre ; réservation
    #   classifiable ; catégorie de RP par question d'accueil ; anonymisation
    #   3 ans après la rencontre (réponses et invités compris) par un cron qui
    #   inscrit chaque réservation au registre, copie d'agenda distante mise à
    #   jour, salle Talk renommée, crochet `_bf_privacy_anonymize_extra()` pour
    #   les satellites. Campagnes et demandes de destruction refusent
    #   d'« anonymiser » une réservation.
    # 18.0.2.66.1: le contrôle de planification d'OCA sur les ressources et
    #   les horaires (`_check_bookings_scheduling`) cherchait les réservations
    #   au nom de l'usager courant : sans groupe Réservations, créer un
    #   employé, changer le fuseau ou l'horaire d'une ressource, créer une
    #   société levait une AccessError. Il est rejoué en sudo, entier ; qui ne
    #   peut pas lire les réservations en conflit reçoit un refus qui ne les
    #   nomme pas.
    # 18.0.2.66.2: un déplacement par le client ne crée plus de salle Talk
    #   La réservation qui a déjà sa salle la garde, renommée
    #   à la nouvelle heure ; salle neuve seulement si l'ancienne a disparu
    #   (404), ou depuis la salle de repli ou le lien fixe du type. Le même
    #   créneau renvoyé sur `/confirm` ne fait plus rien : ni salle, ni
    #   seconde confirmation, ni second « Nouvelle réservation ».
    #   Salle neuve aussi quand l'hôte change (la salle
    #   retient son hôte, `video_room_host_id`, rattrapé par migration sur les
    #   salles existantes) ; jamais de reprise à la première confirmation ni
    #   d'une salle d'un type ou d'une autre réservation (comparées par jeton) ;
    #   un lien court Shlink reste le lien et est repointé sur la salle neuve.
        # 18.0.2.67.0: le masque du mot de passe Nextcloud Talk s'affiche enfin, et
    #   un blanc ne l'écrase plus. La page Paramètres se bâtit par `onchange`,
    #   et la couche web sème à `False` tout champ de la vue que `default_get`
    #   ne rend pas : le `compute` ne tournait donc jamais à l'affichage, et
    #   rien ne disait plus qu'un jeton applicatif était en place. Le secret,
    #   lui, n'a jamais été en danger — l'`inverse` ignore le vide depuis la
    #   morsure du 2026-07-24. Trouvé par les essais : une saisie faite de
    #   blancs seuls était vraie et n'était pas un masque, donc elle chiffrait
    #   des espaces par-dessus le vrai jeton ; `.strip()` la refuse désormais.
    # 18.0.2.68.0: un menu « Liens personnalisés de réservation ».
    #   Les liens personnels existent depuis la 2.42.0 et ne se lisaient qu'une fiche
    #   à la fois : au 2026-11-11, 42 des 58 liens de Blue Fox étaient encore ouverts
    #   et aucun écran ne les listait. Le menu s'ajoute sous Rendez-vous (séquence 13 ;
    #   l'assistant garde le sien, séquence 12) et s'ouvre sur les liens qui DORMENT —
    #   en attente, aucun créneau choisi — plutôt que sur les « actifs » du champ :
    #   trois liens de BF y étaient actifs alors que le rendez-vous était déjà pris,
    #   parce qu'un lien sans usage unique reste cliquable après coup (morsure du
    #   2026-09-10, réservation 737). Un filtre nomme ce cas.
    #   ⚠️ Les filtres d'état vivent dans UN SEUL groupe, exprès : Odoo combine un
    #   groupe en OU et deux groupes en ET, donc isolés, trois d'entre eux rendaient
    #   zéro ligne — deux par construction, le troisième par un invariant de
    #   production — et l'écran affirmait une absence. Défaut trouvé avant la pose.
    #   ⚠️ Et les trois vues du menu sont PRIMAIRES en priorité 32 : à 16, celle de
    #   recherche volait le défaut du modèle (l'ordre est `priority, name, id`) et
    #   l'écran « Bookings » perdait sa recherche et les filtres de consentement.
    #   Le formulaire atteint depuis cette liste est une variante primaire sans
    #   création ni suppression : `create="0"` sur la liste seule se contournait en
    #   deux clics, la vue courante étant la seule que le client regarde.
    #   `link_state` devient filtrable par `search="_search_link_state"` : ses quatre
    #   états s'écrivent entièrement sur des champs stockés, donc le chercheur rend un
    #   domaine et ne lit aucune fiche, contrairement à `_search_bf_consent_state`.
    #   Rien n'est stocké : un état qui dépend de l'heure deviendrait faux tout seul,
    #   et pour la même raison il n'est pas groupable.
    #   La liste n'offre ni création ni suppression — un lien se fabrique par
    #   l'assistant, qui pose le titre, le jeton, l'expiration et les invités.
    # 18.0.2.68.1: la bascule de langue tient sur les pages de lien personnel.
    #   Signalé par un prospect le 2026-11-16 : « je ne pouvais pas choisir la langue
    #   en français (en haut à droite, il revenait toujours en anglais) ».
    #   Odoo résout déjà la langue d'une requête de site dans cet ordre : préfixe de
    #   l'URL, témoin `frontend_lang`, langue de la session (donc `Accept-Language`),
    #   langue par défaut du site — et il REDIRIGE vers `/en/…` quand la langue
    #   résolue n'est pas celle par défaut sur une URL sans préfixe. Un navigateur
    #   anglais arrivait donc déjà en anglais sans nous. Restait le seul cas qui nous
    #   appartenait : le témoin qui nomme la langue PAR DÉFAUT, où Odoo ne redirige
    #   pas (l'URL nue EST le français) et où `_apply_locale_from_request()` écrasait
    #   ce choix avec l'en-tête du navigateur. Le français était donc inatteignable
    #   sur ces pages pour qui a un navigateur anglais : le choix s'écrivait dans le
    #   témoin, et la page suivante le jetait, à chaque clic et à chaque retour.
    #   Le témoin se lit désormais AVANT l'en-tête, comme le font déjà `_visitor_lang()`
    #   et `_maybe_redirect_to_visitor_lang()`, et un préfixe d'URL garde la priorité
    #   sur les deux. Le repli sur l'en-tête reste pour la première visite.
    #   Les trois étages sont validés contre les langues que le SITE publie
    #   (`ir.http.get_nearest_lang()`, donc `res.lang._get_frontend()`) et non contre
    #   les langues actives de la base : un témoin `en_CA` servait sinon une page
    #   anglaise sur un site qui ne publie que le français, sans sélecteur pour en
    #   sortir. La langue par défaut vient elle aussi d'Odoo
    #   (`ir.http._get_default_lang()`, donc `website.default_lang_id`) et non d'un
    #   `fr_CA` en dur : sur un site dont le défaut est anglais, le préfixe de l'URL
    #   cessait de gagner. ⚠️ Un témoin est du texte fourni par le visiteur : un octet
    #   NUL dedans partait dans un `res.lang.search()` et rendait 500 sur les deux routes
    #   publiques, sans jeton valide ; un témoin illisible vaut désormais un témoin
    #   absent. Inerte sur un site qui ne publie qu'une seule langue, et c'est
    #   affirmé par un essai, pas sauté.
    #   Essais : `tests/test_langue_lien_personnel.py` (neuf cas, dont le parcours
    #   entier du visiteur). ⚠️ Le parcours ne se mesure pas au `curl` : son agent
    #   est reconnu comme un robot, et Odoo ne REDIRIGE jamais un robot — il lui
    #   impose la langue par défaut en résolvant la requête. Le témoin et l'en-tête,
    #   eux, restent pleinement honorés sur ces routes-ci, puisque c'est le
    #   contrôleur qui les lit, APRÈS cette résolution : mesuré au `curl/8.5.0`,
    #   un robot à navigateur français portant un témoin `en_CA` reçoit bien une
    #   page anglaise, et sans témoin il reçoit le français de son en-tête. Ce
    #   qu'un robot ne voit pas, c'est le 303 d'Odoo, et rien d'autre : le
    #   parcours entier exige donc un agent de navigateur.
    # 18.0.2.69.2 : la présence du demandeur. Les rappels de 2 jours et de 1 jour
    #   portent un bouton « Confirmer ma présence » qui mène à une page de choix ;
    #   seul un POST change l'état, jamais un GET ou un HEAD (un antivirus de
    #   courriel qui suit les liens ne doit rien confirmer). La réservation porte
    #   l'état de présence et ses dates, filtrables en arrière-boutique ; une
    #   absence annoncée prévient aussitôt l'organisateur, et un rappel peut ne
    #   partir que si personne n'a confirmé (`bf_only_if_unconfirmed`). La
    #   migration pose le bouton dans les gabarits de rappel existants, dans
    #   chaque langue stockée. Assistants réservés à leur auteur
    #   (`security/bf_wizard_owner_rules.xml`).
    # 18.0.2.70.0 : la page de réservation ne demande plus de case de consentement.
    #   La finalité « Prise de rendez-vous » est déclarée sans consentement : une case
    #   obligatoire était un consentement qu'on ne pouvait pas refuser sans perdre la
    #   réservation. Elle cède la place à une mention d'information, et le serveur
    #   n'exige plus `bf_consent`. Les consentements d'enregistrement et d'infolettre
    #   ne changent pas. Essais : `tests/test_mention_sans_case.py`.
    # 18.0.2.70.2: List labels from privacy_consent / privacy_breach_notice are read
    #   translated (_description_selection): their source is English since those
    #   modules switched, and .selection would have written English to the register.
    # 18.0.2.70.1 (publiée avec 18.0.3.0.0) : le navigateur ne décide plus de la langue. En cas de doute ou
    #   d'absence d'information, le site s'affiche dans sa langue par défaut : un
    #   `GET /appointment` nu d'un navigateur anglais répondait 303 vers
    #   `/en/appointment`, et le contact naissait en `en_CA`. Les trois replis sur
    #   `Accept-Language` sont retirés : la page de lien personnel
    #   (`_apply_locale_from_request`), la langue d'un contact neuf (`_visitor_lang`)
    #   et le renvoi de l'accueil et de la fiche d'un type
    #   (`_maybe_redirect_to_visitor_lang`). Seuls décident le préfixe de l'URL puis
    #   le témoin `frontend_lang` ; sinon, la langue par défaut du site. Exception
    #   voulue : sur les liens des courriels (calendrier, confirmation, annulation ;
    #   GET seulement, sans préfixe ni témoin), la langue de la FICHE du réservant
    #   renvoie vers son préfixe. ⚠️ Odoo lui-même renvoie encore un navigateur
    #   anglais vers `/en/…` par la langue de SESSION : les essais du module se
    #   mesurent donc au robot, que la plateforme ne redirige jamais.
    # 18.0.3.0.0: le cœur de réservation devient `bf_booking`, écrit pour remplacer
    #   `resource_booking` (OCA, AGPL-3). Mêmes modèles, mêmes tables : seuls changent
    #   la dépendance et le préfixe des renvois. Le portail `/my/bookings/<id>…`
    #   renvoie désormais TOUTE personne qui passe le contrôle d'accès, par jeton ou
    #   par ses propres droits, vers la page du module correspondante, jeton fabriqué
    #   au besoin ; le cœur ne garde qu'une liste et une fiche minimales. Migration :
    #   la donnée d'accueil (`noupdate`) nomme l'action des types sous son nouveau
    #   préfixe, dans chaque langue. Aussi : un seul UID, `bf-appointment-<id>@<hôte>`,
    #   sur tout `.ics` d'une réservation, offert aux avis de changement de
    #   `bf_calendar_invite` par un lien mou (`calendar.event._bf_ics_identite_imposee`,
    #   lu à partir de sa 18.0.7.5.0, pas encore publiée), et un SEQUENCE
    #   qui ne recule jamais (`bf_ics_sequence`) ; les avis d'annulation (personne,
    #   organisateur, invités confirmés) portent un `.ics` en `METHOD:CANCEL` ;
    #   l'invité reçoit son invitation dans la langue de la personne qui réserve,
    #   avec le `.ics`, et sans être salué par la partie locale de son adresse.
    # 18.0.3.0.1: plus de couleur par défaut sur `color_hex` (« #714B67 », le mauve
    #   d'Odoo) : vide, la page publique prend la couleur principale de l'organisation.
    #   Chaque nouveau type sortait mauve. Les types existants gardent leur couleur.
    # 18.0.3.1.0: texte de la case d'enregistrement par société (Réglages > Rendez-vous >
    #   « Case d'enregistrement », FR et EN). Le texte par défaut décrit une transcription
    #   locale dont « la voix ne quitte pas l'infrastructure » : faux chez une organisation
    #   qui enregistre par un service tiers. Vide, rien ne change.
    # 18.0.3.2.0: quatre réglages du formulaire public, PAR TYPE de rendez-vous. Tous
    #   inertes à leur défaut : un type qui n'y touche pas sert la même page qu'avant.
    #   1. « Organisation obligatoire » et « Organisation au-dessus du nom » : le champ
    #      « Société » restait facultatif et placé après les champs du formulaire. Le
    #      serveur exige la valeur lui aussi, pas seulement le navigateur.
    #   2. « Titre du formulaire » : l'en-tête « Vos coordonnées » se remplace (traduisible).
    #      Et ce titre est blanc pour de bon, sur TOUS les types : `text-white` n'était que
    #      sur l'en-tête, donc hérité, et le thème d'un site qui colore ses titres le
    #      reprenait. Seul changement du lot qui touche un type sans réglage, et seulement
    #      sur un site dont le thème colore ses titres.
    #   3. « Lien de visio du demandeur », sur un champ du formulaire de type Texte : la réponse,
    #      une adresse https, devient le lien de visio de la rencontre (page de
    #      confirmation, courriels, `.ics`, événement d'agenda) et le fournisseur du type
    #      n'est pas sollicité. Champ laissé vide : le lien habituel du fournisseur. Un
    #      lien saisi mais inutilisable est refusé à l'écran avec son motif, jamais écarté
    #      en silence. ⚠️ L'adresse vient d'un formulaire public et part dans des
    #      courriels : `https` seulement, ASCII, un hôte nommé, aucun identifiant devant
    #      l'hôte, aucun espace ni caractère de contrôle (la propriété URL du `.ics`
    #      s'écrit sans échappement). Lue dans `action_confirm`, AVANT
    #      `_generate_video_url` : un satellite qui surcharge cette dernière sans appeler
    #      `super()` pour son fournisseur (Google Meet) sauterait la lecture. Un lien du
    #      demandeur n'est jamais tenu pour la salle Talk de la réservation, même s'il
    #      pointe sur le Nextcloud de l'organisation (`_bf_privacy_talk_token`), et il fait
    #      tomber le drapeau de salle de secours : la réparation de la nuit réécrirait le lien.
    #   4. « Libellé du champ des invités » : remplace « Autres invités (facultatif) » en
    #      entier, mention comprise (traduisible).
    #   Cinq colonnes neuves, toutes nulles ou fausses à la montée : aucune migration de
    #   données. Essais : `tests/test_formulaire_par_type.py` et
    #   `tests/test_lien_du_demandeur.py`.
    # 18.0.3.3.0: page de confirmation et consentements Loi 25 de la rencontre. Un seul
    #   bouton pour déplacer le rendez-vous, dates lisibles (« Mardi 5 janvier 2027 »).
    #   La personne qui réserve retrouve les consentements liés à la rencontre
    #   (enregistrement, infolettre) : états sur la page quand elle est prouvée (connectée,
    #   ou navigateur qui a réservé), liens à jeton pour les consulter ou les retirer dans
    #   ses seuls courriels. Les autres détenteurs du lien voient « Envoyer le lien », qui
    #   part à l'adresse au dossier, au plus 3 fois par 24 heures. `bf_extra_cta_html`
    #   devient `@api.private`. Essais : `tests/test_finitions_et_consentements.py`.
    # 18.0.3.3.2 : le demandeur est stocké par bf_booking 18.0.2.1.0 (le premier inscrit,
    #   gardé tant qu'il est participant). Le calcul qui écartait les invités devient le
    #   repli `_bf_demandeur_par_defaut` : il ne sert plus que si le demandeur est retiré
    #   des participants. Le lien de l'assistant « Lien de réservation » prend le
    #   demandeur, plus le premier participant par ordre alphabétique. Exige bf_booking
    #   18.0.2.1.0 : poser les deux ensemble.
    # 18.0.3.3.3 : `_prepare_meeting_vals` n'envoie plus `start`, `stop` ni `duration` à un
    #   événement qui a déjà le créneau (même début, même durée à 2 décimales, l'arrondi de
    #   l'agenda). `calendar.event.write` remettait l'organisatrice (la personne assignée)
    #   « à répondre » à chaque synchronisation. Un vrai déplacement la remet à répondre ;
    #   en attribution automatique, une personne qui change à la même heure aussi.
    # 18.0.3.3.4 : le passe-droit d'un gestionnaire, par lot et après coup.
    #   (1) `calendar.event.create` rejoue le contrôle des disponibilités une fois le lot
    #   synchronisé, dans le contexte de l'appelant : un seul appel d'API qui faisait naître
    #   deux événements à la même heure réservait deux fois la même personne (attribution
    #   automatique). La porte « fiche » garde son passe-droit. (2) Régression de 3.3.3 : la
    #   porte « agenda » pose aussi le drapeau sur les écritures de SYNCHRONISATION d'un
    #   gestionnaire. Une réservation placée par lui sur un créneau pris refusait ensuite
    #   tout enregistrement, même le sien.
    # 18.0.3.3.5 : en K-of-N, seules les ressources retenues comptent pour retirer de
    #   l'événement la personne qui n'est plus engagée. Exige bf_booking 18.0.2.2.7 :
    #   poser les deux ensemble.
    # 18.0.3.4.0 : la source passe du français à l'anglais (libellés, aides, messages, menus,
    #   gabarits de courriel) ; le français est livré dans i18n/fr_CA.po. Odoo ne traduit jamais
    #   vers en_US : un usager réglé en anglais lisait le module en français. L'ancien en_CA.po
    #   est retiré (ses clés étaient françaises). Migration end : catalogue rechargé, gabarits
    #   noupdate basculés s'ils portent encore le texte livré.
    # 18.0.3.5.0 : mode « avis et lien de refus » pour l'enregistrement,
    #   par société, éteint par défaut (`res.company.bf_recording_consent_mode`,
    #   Paramètres > Rendez-vous). Dans ce mode, la case obligatoire disparaît
    #   (B7) : la page montre le texte de la version d'avis que la réservation
    #   consigne (A3), offre de refuser avec deux choix, et garde la trace de
    #   l'information ; la demande par courriel ne part pas pour une personne
    #   que la page a informée. Dans les deux modes, la route publique
    #   `/appointment/_consent_check` ne rend plus la date du consentement (A12).
    "version": "18.0.3.5.1",
    "category": "Appointments",
    "summary": "Public self-service booking pages extending the Symbifox booking core",
    'author': 'Les services de consultation Blue Fox, Inc.',
    'website': 'https://symbifox.com',
    'license': 'Other proprietary',
    "depends": ["bf_booking", "portal", "mail", "project", "privacy_consent", "bf_onboarding_base", "bf_timezone"],
    "data": [
        "security/appointment_security.xml",
        "security/ir.model.access.csv",
        "security/bf_wizard_owner_rules.xml",
        "data/appointment_mail_templates.xml",
        "data/appointment_cron.xml",
        "data/privacy_appointment_data.xml",
        "data/appointment_menu.xml",
        "data/bf_onboarding.xml",
        "templates/appointment_public.xml",
        "templates/appointment_confirmation.xml",
        "views/resource_booking_type_views.xml",
        "views/resource_booking_views.xml",
        "views/resource_booking_onetime_views.xml",
        "views/calendar_event_views.xml",
        "views/calendar_event_booking_access.xml",
        "views/res_config_settings_views.xml",
        "views/appointment_onetime_wizard_views.xml",
        "views/appointment_cancel_wizard_views.xml",
        "views/mail_compose_message_views.xml",
        "views/portal_home_templates.xml",
        "views/privacy_appointment_views.xml",
    ],
    "assets": {
        "web.assets_frontend": [
            "bf_appointment/static/src/js/timezone_detect.js",
            "bf_appointment/static/src/js/processing_buttons.js",
            "bf_appointment/static/src/scss/appointment.scss",
        ],
    },
    "installable": True,
    "application": True,
}
