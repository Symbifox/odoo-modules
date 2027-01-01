# Changelog — `bf_sign`

Versioning follows the Odoo `18.0.MAJOR.MINOR.PATCH` convention.

## 18.0.3.33.2

Affichage au fil de la demande.

- « Vérifier l'intégrité » : le constat s'affiche en gras avec ses sauts de ligne.
  Odoo 18 échappait le message, et le fil montrait les balises `<strong>` et `<br/>`.
- Liste des demandes : la colonne « Created on » s'intitule « Créé le ».

## 18.0.3.33.1

- Case à cocher : un clic n'importe où dans sa zone, pastille numérotée comprise, la
  coche ou la décoche, et la surface cliquable déborde de 10 px autour de la zone.
  Avant, seul un clic pile sur la case cochait ; la pastille, qui couvre une bonne
  part d'une petite zone, ne faisait que donner le focus.
- Sur téléphone, la case se coche dans sa zone même, plus dans une bulle (deux touchers).

## 18.0.3.33.0

Expérience du signataire.

- La signature et le paraphe se tracent dans une bulle près de leur zone (un panneau
  en bas sur téléphone), plus au bas de la page. Une signature adoptée remplit
  toutes les zones de signature du signataire.
- Les champs texte, date, case et liste se remplissent sur place, dans la zone du
  document ; bulle seulement si la zone est trop petite pour écrire.
- Barre fixe : progression, « Suivant » vers la prochaine zone à remplir, puis le
  consentement et « Signer maintenant ». « Refuser » passe dans le menu ⋯.
- À l'envoi, flou plein écran et les étapes que le serveur exécute vraiment pour ce
  signataire, rythmées ; la dernière reste « en cours » jusqu'à la réponse. Une
  erreur revient sur la page sans rien perdre.
- Messages sur la page au lieu de `alert()`, pages rendues au fil du chargement et
  après une rotation, zoom, avertissement avant de quitter, champs texte gardés au
  rechargement (dans l'onglet seulement, jamais la signature), clavier et lecteur
  d'écran, confirmation à l'heure locale du signataire.
- Pages publiques en français ou en anglais : `?lang=`, puis la langue de la fiche
  du signataire, puis le navigateur. Les courriels et le texte de l'expéditeur
  (consentement, légendes) ne sont pas traduits. Note : l'envoi relie chaque
  signataire à une fiche créée dans la langue de l'expéditeur ; c'est donc elle qui
  décide, comme pour le courriel d'invitation.
- « Télécharger pour lire » : nouvelle route `/sign/<id>/<jeton>/preview`, copie
  filigranée « NON VALIDE POUR SIGNATURE » (selon la langue) sur chaque page, mêmes
  portes que `/document`, jamais stockée.
- Sans JavaScript, les cartes d'origine restent et un message dit que le tracé de la
  signature en a besoin.
- 🔴 Le serveur refuse désormais, à l'envoi public, une signature ou un paraphe sans
  un seul pixel visible (ou aux dimensions qu'aucun pad n'atteint), et exige le
  paraphe quand le signataire a un pavé de paraphe. Les deux ne reposaient que sur
  le navigateur : une signature TAPÉE dont la toile était cachée partait vide et
  était scellée telle quelle.
- Si le script de la page plante, ou si le PDF ne répond pas en 25 s, la page
  revient aux cartes d'origine au lieu de rester inerte ; une page du document
  illisible est signalée avec le lien vers le fichier.
- ⚠️ Nouveau fichier Python (`controllers/i18n.py`) : redémarrer Odoo après la montée.

## 18.0.3.32.0

Personne à l'interne n'était avisé qu'un document avait été signé.

- À la finalisation, les personnes internes qui répondent de la demande reçoivent un
  avis par courriel (gabarit « Signature : avis interne de signature »), avec le
  document scellé, son certificat et un lien vers la demande. Le message posé au fil
  est une note interne : il ne notifie aucun abonné, et le gabarit « Document signé »
  ne met en copie que le créateur. Une demande née d'un parcours public est créée par
  l'usager public, qui n'a pas d'adresse : le document était signé, scellé, et
  personne ne l'apprenait.
- Qui est avisé : le créateur quand c'est une personne interne joignable, sinon le
  responsable que l'enregistrement source désigne par le crochet `_sign_notice_users`.
  « Joignable » écarte les comptes de partage, les comptes désactivés, ceux sans
  adresse, et `__system__`, qui n'est pas quelqu'un.
  ⚠️ Un modèle qui ne déclare pas le crochet ne désigne personne, mais **ce n'est pas
  ce qui empêche de diriger un avis** : `res_model`/`res_id` s'écrivent par RPC et
  `bf.sign.mixin` déclare le crochet, donc tout modèle ponté désigne quelqu'un. Ce qui
  ferme la porte, c'est qu'un usager ne peut pas changer `create_uid` (Odoo le retire des
  valeurs écrites, `LOG_ACCESS_COLUMNS`) : le crochet n'est donc jamais consulté pour une
  demande qu'il a créée. `bf_securetransfer_sign` ne répond en plus que pour l'entente de
  SA ligne d'audience, pour que la garde soit fermée par construction et non par conséquence.
- Qui le courriel « Document signé » atteint déjà (les signataires, le créateur en
  copie) ne reçoit pas de second avis.
- Un courriel ADRESSÉ, et non un commentaire au fil : un avis de fil ne part par
  courriel que si le destinataire a réglé ses notifications sur « courriel », et
  les usagers internes sont souvent tous à « cloche ».
- Même correctif pour l'avis de refus : son `email_to` ne nommait que le créateur,
  donc un refus venu d'un parcours public ne partait à personne. Il part désormais
  aux mêmes destinataires, et dans la langue de chacun.
- Ni la signature ni le refus ne tombent si l'avis échoue (point de sauvegarde).
- 🔴 La copie du courriel « Document signé » ne nomme plus `__system__`. Son
  `email_cc` nommait `create_uid.email` ; le contact de `__system__` porte
  souvent l'adresse générique des soumissions de formulaire, donc une demande créée par un cron,
  par un assistant ou par un script copiait une boîte collective, et cette copie passait pour
  « le demandeur est averti ». La copie se calcule désormais à l'envoi, par
  `_notice_completion_cc()`, et surcharge celle du gabarit.
  🔴 **Le gabarit livré n'est PAS réécrit, et c'est délibéré** : il est `noupdate`,
  donc une valeur écrite en base survit à tout retour arrière du code. Un `email_cc` qui
  appellerait une méthode du module ferait alors échouer le rendu, donc `send_mail`, donc
  `_finalize` : plus un seul courriel de signature (les signataires perdent leur copie
  aussi), une erreur affichée à chaque signataire, et un document pourtant scellé et
  journalisé. Un essai garde la valeur livrée du gabarit.
  ⚠️ **Conséquence pour qui administre un locataire** : l'`email_cc` du gabarit
  « Document signé » est désormais **ignoré**, surchargé à l'envoi. L'éditer ne change
  plus rien ; `email_to`, lui, reste au locataire et reste lu.
- `email_to` reste au locataire et il est **lu** (valeur rendue), jamais supposé : qui ce
  courriel atteint ne reçoit pas un second avis.
- Un `res_model` nommant un modèle **abstrait ou transitoire** ne désigne plus rien.
  Ce champ est du texte libre écrit par RPC ; un tel modèle passait le test d'existence,
  puis la première lecture levait `UndefinedTable`, une erreur de BASE qui emportait le
  scellement. La garde vit dans `_sign_source_model()`, que `_sign_source_record()` et
  `_sign_source_record_for_notice()` partagent : elle ferme donc aussi ce chemin dans
  `_notify_source_signed`, qui précède ce lot et n'a pas de point de sauvegarde.
- Le crochet par défaut de `bf.sign.mixin` ne devine plus sur `user_id` : il rend le
  **créateur** de l'enregistrement source, et rien d'autre. `user_id` est un nom de champ,
  pas une sémantique : sur `project.document.distribution` c'est « l'employé devant
  accuser réception », donc le destinataire. Un modèle dont le responsable n'est pas son
  créateur déclare son propre crochet.
- L'avis porte un corps au fil (`body`, et pas seulement `body_html`) : son entrée de
  chatter était blanche. Et son `email_from` n'est posé que s'il vaut quelque chose,
  comme le fait `send_mail_batch`.

## 18.0.3.31.0

Défauts relevés lors d'une campagne de captures de la démonstration.

- La colonne de la date de signature d'un signataire s'intitulait « Signed On », le
  seul mot anglais d'une liste française : le champ `signed_on` n'avait pas de
  libellé et Odoo le fabriquait depuis le nom du champ. Il dit « Signé le », sans
  toucher au « Finalisé le » de la demande, qui ne veut pas dire la même chose.
- « Relancer ce signataire » ne s'offre plus au signataire d'une demande
  séquentielle dont le tour n'est pas venu. L'action refusait déjà le geste ; c'est
  le bouton qui l'offrait, et le clic répondait par une erreur. La vue et l'action
  lisent maintenant la même garde ENTIÈRE (`_resend_blocker`), fenêtre d'une heure
  comprise : la vue ne peut plus offrir un geste que l'action refuse.
- La piste de vérification nomme la méthode d'identité (« Lien unique par
  courriel ») au lieu d'afficher son code (`email_link_token`). ⚠️ La valeur
  stockée entre dans la chaîne d'empreintes : elle n'est pas touchée, le libellé
  est calculé à côté et le code reste au menu des colonnes.
- La liste des signataires ne tronque plus les noms et les adresses : les colonnes
  « Ouvert le » et « Relances » passent au menu des colonnes facultatives.
- Page de signature : l'étiquette d'un pavé (« Nom », « Fonction », « Date ») ne
  passe plus sous la pastille numérotée du pavé.

## 18.0.3.30.0

Ordre séquentiel et formulaires qui répètent une case.

- La page de signature montre le document avec ce que les signataires précédents ont
  déjà apposé (valeurs, cases, signatures). Elle servait le PDF d'origine : quand un
  organisme remplit la page 1 d'un formulaire et que la personne concernée signe la
  page 2, celle-ci signait sans voir la page 1 remplie. L'aperçu se construit à la
  demande, sans le code QR de vérification, et n'est jamais enregistré : l'empreinte
  de l'original ne change pas.
- Nouvel onglet « Valeurs saisies » dans la fiche d'une demande envoyée : le
  préparateur relit ce que les signataires ont saisi. Ces valeurs ne se lisaient
  qu'au PDF final. L'onglet ne retient pas l'invitation du signataire suivant.
- Nouveau mode de remplissage « Recopie d'un autre pavé » : la case reprend la valeur
  d'un autre pavé de la même demande (un nom ou une adresse demandés en page 1, puis
  de nouveau en page 3). Le lien se choisit pavé à pavé, dans l'éditeur ou sur une
  ligne de modèle, et suit la duplication d'une demande, l'enregistrement et
  l'application d'un modèle. Une case à cocher recopie une case à cocher, une valeur
  écrite une valeur écrite. Retirer la source fait redevenir ses recopies des cases à
  remplir.
- Page de signature : la marque d'une case à cocher affichait « on » même décochée.
- Gardes de la recopie : l'envoi refuse une recopie sans source, une recopie que son
  signataire signerait avant que la source soit remplie (en ordre parallèle, seule une
  source du même signataire, fixe, ou un nom ou un courriel automatique est admise) et
  une rangée de cases plus courte qu'une valeur déjà connue ; la signature refuse une
  saisie plus longue que les cases d'une de ses recopies. Retirer un signataire rend à
  la saisie les recopies de ses pavés ; dupliquer un modèle garde ses recopies.
  L'aperçu ne montre que les signataires précédents, en séquentiel.
- Éditeur de placement : un refus du serveur affiche sa raison.

## 18.0.3.29.1

La case « date » du document porte la date du jour de la signature, chez le signataire.

- Elle prenait la date UTC : une signature entre 20 h et minuit, heure de Montréal,
  portait la date du lendemain sur le document signé. Elle suit maintenant le fuseau
  du certificat (`bf_sign.certificate_tz`, Montréal par défaut). Les documents déjà
  scellés ne changent pas.
- Page de vérification : l'heure locale suit l'heure UTC après un point médian, au lieu
  de parenthèses emboîtées.

## 18.0.3.29.0

Les heures du certificat ne dépendent plus de la session qui le rend.

- Le certificat imprimait ses heures dans le fuseau de la session qui le
  rendait, sous l'étiquette « (UTC) » : celui du dernier signataire connecté à
  Odoo au scellement, ou de la personne qui le réimprime. Une signature
  pouvait ainsi porter +12 h (session de Nouvelle-Zélande) ou
  -4 h (session de Montréal), alors que la piste de vérification du même
  certificat, en UTC, donnait l'heure juste.
- Chaque heure (finalisation, signataires, heure attestée par la TSA) s'imprime
  désormais en UTC, qui fait foi, puis à l'heure locale avec son fuseau nommé :
  `2026-10-20 07:40:46 UTC`, puis `2026-10-20 03:40:46 HAE (UTC−04:00)`. Le
  fuseau local se règle par le paramètre `bf_sign.certificate_tz` (défaut
  `America/Toronto`, `UTC` pour l'UTC seul).
- « Finalisé le » sortait vide sur tous les certificats : la date de
  scellement s'écrivait après le rendu. Elle s'écrit avant, une seule fois, et
  c'est la même qui reste sur la demande.
- Un certificat déjà scellé ne se corrige pas sans casser son empreinte. Le
  nouveau champ `cert_times_utc` marque les certificats rendus avec les heures
  justes ; pour les autres, la page publique de vérification affiche l'heure de
  chaque signature en UTC et dit que les tableaux du certificat peuvent être
  décalés. Le champ fait partie de la preuve : il ne s'écrit que par le
  parcours, comme l'état et les empreintes.

## 18.0.3.28.1

Un lien de signature ne se lit plus que par la révélation journalisée.

- L'assistant « Révéler le lien de signature » est réservé à son auteur. Un
  enregistrement transitoire n'appartient pas à son créateur en Odoo 18 : tout
  gestionnaire lisait les liens que les autres venaient de révéler, sans trace
  au journal.
- Le jeton, le lien et l'empreinte du code de vérification du signataire
  (`access_token`, `signing_url`, `otp_hash`) passent des gestionnaires aux
  administrateurs. Un gestionnaire les lisait par RPC ou par l'export, pour
  tous les signataires, sans passer par la révélation. Aucun écran ne les
  montrait ; le contrôleur public, les courriels et les ponts les lisent en
  sudo, comme avant.
- « Fermer » efface le lien de l'assistant au lieu d'attendre le ménage des
  transitoires.
- Hors administrateur, le jeton d'un signataire ne se choisit plus : il est tiré
  à la création, quelle que soit la valeur donnée, par le contexte, par un
  défaut personnel (`ir.default`) ou par une copie. Un préparateur pouvait créer
  un signataire avec un jeton connu de lui et signer à sa place, sans aucune
  révélation au journal.
- Hors administrateur, les champs du parcours de signature (état, signature,
  paraphe, consentement, adresse IP, code de vérification, relances, ouvertures)
  ne s'écrivent plus à la main et partent toujours de leur valeur de départ à
  la création ; le parcours lui-même les écrit en sudo, comme avant. Un
  « Signé » écrit à la main, avec une image, finissait sur le document scellé et
  sur le certificat. L'état n'est plus modifiable dans la liste des signataires.
- De même pour la demande : son état et sa preuve (empreintes, horodatage,
  sceau, jeton de vérification, pièces signées) ne s'écrivent que par l'envoi,
  l'annulation, la remise en brouillon et la signature. Un `write` direct
  forgeait un « Signé » que la page de vérification déclarait authentique, ou
  une remise en brouillon qui gardait signatures, codes et liens.
- Le document et ses conditions (PDF, texte de consentement, ordre et méthode
  de signature, code de vérification exigé, modèle, code QR de vérification,
  certificat joint) sont figés dès l'envoi : le scellement apposait le document
  tel qu'il était au dernier signataire, même remplacé entre-temps. Et chaque
  signature vérifie que le document est encore celui dont l'empreinte a été
  prise au premier envoi ; sinon elle est refusée. Un renvoi ne recalcule plus
  cette empreinte.
- Les pièces jointes de preuve ne se réécrivent plus par `ir.attachment` hors
  administrateur : document envoyé, images de signature et de paraphe, document
  scellé, certificat, jeton d'horodatage. C'était la voie de côté des champs
  binaires, qui ne passe pas par le `write` de la demande. Elles ne se
  suppriment plus non plus par l'édition d'un message ou le bouton
  « supprimer » du chatter, qui passent en sudo ; et une pièce créée en sudo
  (message, téléversement) ne reçoit plus de champ par un défaut de contexte ou
  un `ir.default` personnel. Enfin, aucun module ne les détache plus en sudo
  pour le compte d'un usager (réacheminement d'un courriel, signalement
  d'hameçonnage) : la garde juge sur l'usager réel.
- La valeur d'un pavé est celle que le signataire saisit : elle ne s'écrit plus
  à la main, avant ni après sa signature.
- Un signataire ou un pavé ne change plus de demande, et ne s'ajoute plus à une
  demande déjà envoyée, même par un défaut de contexte ou un `ir.default`.
- La révélation d'un lien vérifie que le gestionnaire peut lire ce signataire :
  un gestionnaire d'une société obtenait le lien d'un signataire d'une autre.

## 18.0.3.28.0

Partir d'un modèle plutôt que d'un PDF local.

- Une liste « Partir d'un modèle » se place au-dessus du téléversement du
  document. Le modèle choisi apporte son PDF, si la demande n'en a pas encore,
  et pose sa disposition de pavés à l'enregistrement, dès que la demande compte
  autant de signataires que le modèle a de rangs. La pose se fait une fois :
  une retouche des pavés à la main, ou l'envoi, règle l'attente, et un
  enregistrement suivant ne remplace rien.
- Changer de modèle change de PDF, et retirer le modèle reprend le PDF qu'il
  avait apporté. Un PDF téléversé à la main n'est jamais remplacé.
- Un modèle de pavés peut garder son document (fiche du modèle, ou
  « Enregistrer comme modèle », qui le demande et dit qui le verra). C'est
  facultatif : un bloc de signature posé sur des contrats différents reste sans
  document, pour ne pas apporter le contrat du dernier client dans la demande
  suivante. Le modèle prend la société de la demande, et seul un modèle lisible
  par l'appelant peut être choisi.
- Lu en `bin_size=False` : le client web lit les binaires en taille, et c'est
  cette chaîne, pas le PDF, qui aurait été recopiée sur la demande.

## 18.0.3.27.0

- Courriels : l'invitation, la relance, le document signé, le refus
  et le code de vérification passent par la mise en page commune
  (`bf_onboarding_base.bf_mail_layout`) au lieu de leur coquille. L'invitation,
  la relance et le code restent des `mail.mail` nus (le jeton de signature ne
  doit jamais rester dans un message) et sont habillés en code
  (`models/mail_layout.py`), dans la langue où le gabarit est rendu, et seulement
  quand le gabarit déclare une mise en page, comme `send_mail`.
- Sécurité : le courriel du code de vérification échappe le nom du signataire et
  celui du document, qui entraient tels que saisis par le demandeur.
- Migration : les quatre gabarits `noupdate` sont découpés dans chaque langue
  stockée, tout ou rien par gabarit.

## 18.0.3.26.6

- Remettre en brouillon repart d'une page blanche. Avant, seule la demande
  changeait d'état : une signature déjà donnée restait sur la fiche du
  signataire et se retrouvait apposée sur le PDF remplacé, jamais vu par la
  personne ; un code déjà vérifié laissait signer sans nouveau code. Chaque
  signataire repart en attente, sans signature, consentement, code ni suivi
  d'ouverture, avec un NOUVEAU lien personnel (l'ancien cesse de fonctionner) ;
  les valeurs des pavés sont vidées. Nouvel événement de piste « Remise en
  brouillon », qui nomme les signatures écartées.
- Éditeur de pavés : un clic sur un pavé le sélectionne enfin. La barre
  « Pavé sélectionné » naissait à l'appui et décalait les pages sous le
  pointeur ; le relâchement tombait sur la page, qui annulait la sélection (ou
  posait un pavé parasite si un type était armé). La barre garde maintenant sa
  place sans sélection, et le clic qui suit l'appui sur un pavé est ignoré par
  la page, au toucher aussi (sur tablette, le clic arrive après le relâchement :
  le pavé n'était pas sélectionné, et un type armé posait un pavé parasite).
- Une demande expirée, remise en brouillon puis renvoyée, reçoit une échéance
  neuve. Avant, l'envoi gardait l'échéance passée : la demande ré-expirait à
  la passe suivante du cron et les nouveaux liens répondaient « expiré ». Une
  échéance encore à venir est gardée.

## 18.0.3.26.4

- Sécurité : le refus de signer passe les mêmes portes que la signature —
  demande encore ouverte, code courriel vérifié si la demande l'exige, tour du
  signataire en ordre séquentiel. Avant, un lien transféré suffisait à refuser,
  donc à annuler, toute la demande.
- La page publique ne sert plus le PDF quand la demande est annulée, expirée ou
  refusée ; une demande complétée garde l'accès au document.

## 18.0.3.26.3

- Alignement interne des arbres de déploiement sur la copie publiée (textes du
  sceau numérique, socle d'essai). Rien ne change dans ce dépôt ni à
  l'exécution.

## 18.0.3.26.2

- La date d'expiration du rappel s'écrivait dans la langue de la personne qui a
  CRÉÉ la demande (le gabarit rend dans `create_uid.lang`), au milieu d'un texte
  rédigé en français : « Ce lien cesse de fonctionner le 26 October 2026. » quand
  cette personne travaille en anglais. La date suit maintenant la langue du texte.

## 18.0.3.26.1

- 🔴 Correctif de la 26.0 : la page de signature montrait le pavé sur son numéro
  d'ORIGINE alors que le scellement le posait sur la page résolue. Un pavé ancré
  « dernière page » s'affichait page 9 d'un document de 12 : le signataire aurait
  signé à un endroit et la marque serait tombée ailleurs. Le contrôleur passe
  désormais la page effective au gabarit du portail.

## 18.0.3.26.0

- 🔴 **Un pavé hors du document n'était pas apposé, et rien ne le disait.**
  `_stamp_document` parcourt les pages réelles : un pavé visant une page qui
  n'existe pas n'était jamais atteint. Le document partait signé, scellé et
  certifié, **sans marque sur le papier**. Mesuré : 0 image apposée là où un
  pavé valide en appose 1. L'ancrage descend donc sur `bf.sign.field` et se
  résout **au scellement**, comme `verify_qr_pages` le faisait déjà.
- 🔴 Corollaire : un document remplacé **après** l'application d'un gabarit
  suit maintenant l'ancrage, au lieu de rouvrir le défaut d'origine.
- `action_send` refuse un pavé dont la page dépasse le document, et nomme les
  pavés fautifs plutôt que de les déplacer en silence.
- Le bornage se dit : `apply_field_template` rend un compteur `moved` et le
  placement avertit au lieu d'annoncer un succès vert.
- Le numéro de page reste **visible** en « Dernière page », en lecture seule :
  c'est lui qui sert de repli si le document est illisible, et une valeur
  invisible qui décide est une valeur que personne ne maintient.
- Plafond de taille rétabli dans `_document_page_count` (retiré à tort la
  veille en lisant une mutation survivante à l'envers).
- Deux `ir.rule` de société sur les gabarits de pavés et leurs lignes, que les
  quatre autres modèles du module avaient déjà.


## 18.0.3.25.1

- 🔴 Correctif de la 25.0 : un gabarit enregistré depuis un document d'**une
  page** ancrait tous ses pavés en « dernière page », faute de pouvoir
  distinguer « ici parce que c'est le bloc de signature » de « ici parce qu'il
  n'y a qu'une page ». Le gabarit d'un formulaire d'une page empilait donc ses
  pavés sur la dernière page du document suivant. L'ancrage exige désormais un
  document source de plus d'une page.
- Quatre essais de plus : source d'une page, source de deux pages, bornes basses
  de `resolve_page`, et rétrocompatibilité d'une ligne sans `page_mode`.

## 18.0.3.25.0

- Les gabarits de pavés savent viser la **dernière page** du document. Un jeu de
  pavés se réapplique désormais à des documents de longueurs différentes sans
  se poser au milieu du texte : `page_mode` (« Page fixe » / « Dernière page »)
  sur la ligne de gabarit, résolu contre le document visé à l'application, et
  toujours borné à l'intérieur du document.
- Les gabarits existants restent en « Page fixe » : leur comportement ne change
  pas.


## 18.0.3.24.7 — Colours follow the document's company

Certificate colours, logo and name read the document's company (`doc.company_id`), not `env.company` — the first allowed company of whoever prints, which painted a second company's certificate in the first one's colours. Placement marker and grid gradient follow the brand variables instead of a fixed blue.

## 18.0.3.24.0 — Two pad types the imported forms actually need

`cells` and `select` join the eight existing pad types.

**Why now.** Converting a production DocuSeal instance measured 280 pads across
its live templates: 25 of them, on four templates, had no equivalent here. Two
of those four carry the bulk of that instance's sends. Without
these types the conversion degrades a combed postal-code row and a constrained
job-title list into free text, which is not a migration, it is a downgrade.

**`cells` — one character per pre-printed box.** `cell_count` says how many
boxes the row holds; the stamp divides the pad width by it and centres one
character per box. No box outlines are drawn: on an imported form the row is
already printed on the page underneath, and stamping a second grid over it is
what makes a filled document look forged. The signing page shows a monospaced,
letter-spaced input capped at `cell_count`, so the limit is felt while typing
rather than announced on submit.

**`select` — a choice, not a text box.** `option_values` holds one choice per
line. The signing page renders a real `<select>`, and `_apply_field_values`
refuses anything outside the list: a constraint the server does not enforce is
decorative. A `select` pad with no choices is refused by a model constraint,
and the placement editor seeds two so a new pad is born usable rather than
born invalid.

Both types are value-bearing (`VALUE_TYPES`), both travel in
`bf.sign.field.template` alongside the geometry, and both appear in the
placement editor toolbar with their own property controls.

## 18.0.3.23.0 — The company logo comes first on every portal page

The three portal templates each build the header image from the same fallback,
and they had drifted apart: `verify_page` had been switched to prefer
`res.company.logo` while `sign_page` and `sign_otp` still preferred
`report_brand_logo`. A signer opening the document and a third party checking
its signature would see two different marks on the same envelope.

All three now read `logo and 'logo' or 'report_brand_logo'`. The company's own
logo is the identity a signer is being asked to trust; `report_brand_logo` is
the branding pack's print mark and stays the fallback for a company that has
not uploaded a logo.

## 18.0.3.22.0 — Sealing key material is administrator-only

`bf.sign.seal` is an `AbstractModel`. It has no table, so no `ir.model.access`
row can ever apply to it — yet its public methods are dispatched over RPC like
any other model's. `fernet_key_source`, `store_fernet_key`,
`action_generate_fernet_key` and `action_generate_cert` read or write the
sealing key material and had no rights check of their own, which left them
reachable by any authenticated user over `call_kw`.

- They now call `_require_admin()` (`base.group_system`) first.
- `seal_pdf`, `verify_pdf` and `has_cert` stay open on purpose: they run inside
  the signing flow, where the environment belongs to a portal or public signer.

The gate shipped in this distribution first; it had never been carried back into
the private lineage of the module, which ran without it until now.

## 18.0.3.21.0 — The audit trail now matches what was actually emailed

Found in production: the second signer of a sequential request was invited by
email, and the journal said nothing about it. Two defects, pulling in opposite
directions.

### The sequential hand-off is journalled
- When a signer completes a sequential request, `_post_sign_progress()` emails
  the next signer in line. That call was the only one of the five `_email_signer`
  call sites with no `bf.sign.log` entry behind it — the cron reminder, the
  manual request-level reminder and the per-signer resend all wrote one.
- The journal therefore showed a signature followed by nothing, and the sole
  trace that the next signer had been reached was their `invited_on` field: not
  part of the chained, immutable trail, and worth correspondingly less if the
  signature is ever contested.
- A `sent` entry is now appended for the hand-off, actor `system`.

### `action_send` no longer claims sends that did not happen
- The `sent` entry built its note from every signer's email
  (`signer_ids.mapped("email")`), while in **sequential** mode `action_send`
  emails only the signer whose turn it is. The trail asserted invitations to
  people who had received nothing.
- The note is now built from the signers actually mailed, and says how many
  remain to be invited in turn. The entry is also written **after** the mails go
  out rather than before.

## 18.0.3.20.0 - Signing a document that already exists

### `_sign_document_file()` on `bf.sign.mixin`
- The mixin could only put a **freshly rendered QWeb report** under a signature.
  That is right for a quotation, which *is* its report, and wrong for a record
  whose document already exists as a stored PDF. An approved policy is the file
  that was approved; re-rendering it at send time would put a different document
  under the signature than the one the approval round agreed to.
- Concrete models may now return base64 PDF bytes from `_sign_document_file()`.
  When they do, `_sign_report_ref()` is not consulted. Returning `None`, the
  default, keeps the previous behaviour exactly, so every existing bridge
  (`bf_sign_sale`, `bf_sign_purchase`, `bf_sign_corporate`, `bf_sign_privacy`,
  `bf_sign_onboarding`) is untouched.
- First consumer: `bf_sign_document`, which signs a distributed document version.

## 18.0.3.19.0 — Reaching the verification page without a QR

### The certificate now carries the pointer to its own proof
- The QR on the document pages is optional and **off by default**, so a holder
  could be handed the evidence with no way to find the page that checks it. The
  **completion certificate** now prints the verification URL and a QR — and the
  certificate is bound into the signed bundle by default, so the pointer travels
  with the document either way.
- The QR is embedded as a `data:` URI rather than a `/report/barcode` URL, so the
  render does not depend on wkhtmltopdf calling back into the server over HTTP —
  the part of certificate rendering that is already the most fragile.
- `verify_qr_data_uri()` returns False instead of raising if the generator
  fails. A certificate is evidence; a broken QR must not be why one fails to
  render.
- **Existing signed documents are untouched.** This changes what future
  certificates say, nothing that has already been sealed.

### Sharing the link for documents already in the wild
- **"Partager le lien de vérification"** on the Proof tab opens a composer
  prefilled with the link and a plain-language explanation.
- It **refuses to mint a token on the fly**. A request finalized before the
  verification page existed carries none, and creating one would quietly alter a
  signed record to make a button work. The form says so instead, and points at
  "Vérifier l'intégrité", which works regardless. Pinned by a test that asserts
  no token appears after the guard fires.

### Dead code that was one edit away from a silent no-op
- Removed **94 lines** duplicating `_notify_source_signed`, `_signed_filename`,
  `_stamp_document` and `_draw_field`. Python bound the later copy, so behaviour
  was correct — but the earlier, dead copies were stale ancestors (no QR
  stamping, no checkbox or extended pad types), and editing one would have had
  no effect at all. An AST check now confirms zero duplicate definitions.

### The stamped QR is a link too

- **The verification QR is now a clickable area** covering the whole card
  (code plus caption). Documents are read on a screen far more often than on
  paper, and holding a phone up to a monitor to scan a code you could have
  clicked is a poor way to check a signature. The QR itself is unchanged, so
  the printed path still works exactly as before.
- Implemented as a reportlab link annotation on the stamping canvas. That
  annotation **is** carried through PyPDF2's `merge_page` (verified rather than
  assumed — the overlay is a throwaway canvas merged into the real page, so it
  was not obvious), which is why no annotation has to be rebuilt on the
  destination page afterwards.
- Pinned on the **sealed** path, not just the plain one: pyHanko rewrites the
  document to embed the PAdES signature, so the test generates a sealing
  certificate, asserts `sealed`, finds the URI in `/Annots`, and re-verifies the
  seal with the annotation present. An unsealed-only test would have proved
  nothing about production, where every tenant seals.

## 18.0.3.18.0 — Verify page: compare your own copy

### The fingerprint stops being homework
- The public verification page printed the SHA-256 and told the holder they
  "can compute it themselves". Almost nobody can, so the one check that speaks
  about *their* file — rather than about the copy we keep — went unused.
  The page now takes a drop zone: pick or drag the PDF, get a plain verdict.
- **The file is hashed in the browser** (WebCrypto `crypto.subtle.digest`) and
  never sent anywhere. That is not a detail: an upload endpoint on a public
  route would have to be authenticated, rate-limited, size-capped and wiped,
  and the page would lose the "no file is uploaded here" promise it makes two
  paragraphs above. Client-side hashing gives the same answer with no intake.
- A mismatch says what a mismatch actually means. The comparison is
  byte-for-byte, so a PDF re-saved by a viewer, a scan of a printout, or the
  certificate delivered as a separate file all differ legitimately — the
  message names those cases before pointing at tampering.
- Falls back cleanly: no WebCrypto (plain HTTP, old browser) hides the drop
  zone rather than swallowing the file in silence, and the `shasum` /
  `Get-FileHash` commands are spelled out on the page either way.
- Files over 100 MB are refused without being read — a signed bundle is a few
  megabytes, and the read would otherwise freeze the tab.

## 18.0.3.17.1 — Audit: in-flight safety and hardening

### Requests already sent are left alone
- **Reminders stay OFF on anything already in flight.** `reminder_enabled`
  defaults to True, so on upgrade every open request would have become eligible
  and started chasing counterparties because we deployed. A post-migration
  (`18.0.3.16.0`) disables reminders on requests already `sent`/`in_progress`;
  the feature applies to new requests, and a preparer can turn it on for a
  specific old one deliberately.
- `invited_on` is backfilled from the journal for those requests all the same:
  the information is true and shows in the Recipients list, and it stays inert
  while reminders are off.
- Verified against the two requests actually in flight across the estate: every
  pad carries `sequence=10` (so the sequence-first ordering is a no-op), no pad
  carries a `value_text` (so the blank-label fix cannot change what is stamped),
  every pad is required, and `auto` appears only on date pads (so the new
  constraint has nothing to reject). Regression tests pin all four.

### Hardening
- The verification token is compared with `hmac.compare_digest`, like the signer
  token, instead of an equality search on an indexed column.
- Manual reminders are **debounced to one per signer per hour**, on both the
  request-level and per-signer buttons. Both are RPC-reachable by any sign user,
  and neither was rate-limited: the cap only governed the cron.
- "Renvoyer l'invitation" becomes "Relancer ce signataire" and now sends the
  reminder template — matching what a resend on an in-flight request actually is.

### Publishability
- README brought up to date across the four lots; it described none of them.

## 18.0.3.17.0 — Public verification, QR on the document, RFC 3161

### A page anyone holding the document can reach
- New public route `/sign/verify/<id>/<token>`. Until now every route was tied
  to a signer token, so there was no way for a third party — a bank, a
  registrar, a buyer — to check that a signed PDF really came from here.
- The page states what a holder can already see (reference, title, signing date,
  signer **names**) plus what they cannot check on their own: the integrity
  proofs, **recomputed at each visit** rather than read from a stored verdict.
- It discloses **no email address** and **never serves the document**. The
  SHA-256 imprint is displayed so a holder can compute their own copy's digest
  and compare — nothing is uploaded, nothing is stored.
- `verify_token` is minted at finalize for **every** signed request, QR or not,
  so the link can simply be shared. It is deliberately not a signer token: it
  opens a read-only page and can never sign anything. Unknown tokens fall on a
  neutral page and count against the existing per-IP rate limit.

### QR on the document itself
- Optional `verify_qr`, off by default, with a choice of corner and of pages
  (last / first / all). ⚠️ It is stamped **over** the content: an opaque backing
  keeps it scannable, but the corner has to be chosen on a real document.
- Drawn as **vector geometry**, not a rasterised image: a QR printed from a PNG
  at PDF scale blurs at the module edges, which is what makes a scanner give up
  on paper.
- Stamped by the same pass as the pads, so a request with no pad at all still
  gets its QR.

### RFC 3161
- The setting existed but was undocumented and off; it now states the trade-off
  plainly — what it buys (the signing date stops resting on our own clock) and
  what it costs (an outbound call at finalize, logged and non-blocking on
  failure) — and the TSA URL is editable beside it.

## 18.0.3.16.0 — Reminders

A signature request had no follow-up of any kind: one cron (expiry), three
templates (invitation, completed, refused). A signer who ignored the first
email was never chased again.

### Schedule
- A daily cron reminds signers who have not signed, **counting from the moment
  that signer was invited** — not from the send. In a sequential request the
  second signer is invited days later, and chasing them on the first signer's
  clock would be nonsense. `invited_on` is stamped when the invitation actually
  goes out.
- Defaults: **J+3, J+7, then a last call 48 h before the link expires**, capped
  at **3 reminders per signer**. All four values are settings, and the whole
  thing is switchable per request (`reminder_enabled`).

### Guards — a request that nags is worse than one that is forgotten
- One reminder per signer per day maximum, whatever the schedule says.
- Never a signer who has signed, refused, or whose turn has not come in a
  sequential request: a link they cannot use reads as a broken system, and it
  discloses the request to a party out of turn.
- Never an expired or disabled request. Every reminder is journalled.
- A reminder does **not** restart the signer's clock, only a genuine invitation
  does (`_email_signer(mark_invited=…)`).

### Never-opened alert
- When a signer has not **opened** the document after 5 days (a setting), a note
  is posted once on the request. A signer who opened and did not sign is
  hesitating; one who never opened usually means the mail is not arriving, which
  needs a human, not another automated copy of the same message.

### Manual
- "Relancer les signataires" **replaces "Renvoyer les liens"** in the header.
  The old button re-ran the whole send, which re-mailed everyone — people who
  had already signed included. The new one targets only signers who may sign
  right now.

## 18.0.3.15.0 — Editor comfort, presentation order, working duplication

### Placement editor
- **Snapping and the grid overlay are now two separate settings.** The ruled
  overlay is visually loud and most of the time you want the magnetism without
  seeing it, so the grid is **off by default** while snapping stays on. Alt
  still suspends the magnetism entirely.
- **Duplicate a pad** — a button on the properties bar, or Ctrl+D. The copy is
  offset below the original and clamped inside the page.
- **Reorder the fields as the signer sees them.** Each pad carries the rank the
  signer will be shown, and the properties bar moves it up or down.
  `_overlay_fields()` now sorts on `sequence` first and falls back to reading
  order (page, top, left), so untouched requests are ordered exactly as before.
  The editor asks the model for that order (`get_field_order`) instead of
  re-deriving the sort in JavaScript, so the numbers shown while placing cannot
  drift from the numbers printed on the signing page.

### Preparer comfort
- **Resend the invitation to a single signer** (`action_resend_invitation`),
  instead of re-running the whole send and mailing everyone again — people who
  had already signed included. Gated on `_signer_can_sign`, so a sequential
  request never invites someone out of turn, and the resend is journalled.
- Fillable inputs carry `maxlength` from `bf_sign.max_field_chars`. The server
  already rejected anything longer, but only at submit — after the signer had
  drawn their signature and pressed Sign.

### Fixes
- **Duplicating a signature request no longer fails.** `field_ids` and
  `signer_ids` are both copyable, but a pad references its signer by id: copying
  the two lists side by side left every new pad attached to the ORIGINAL
  signers, which `_check_signer_request` rejects. Duplicate — the standard Odoo
  action included — raised a validation error. `copy()` now rebuilds the pads
  against the new signers. Signing tokens are still never inherited.

## 18.0.3.14.0 — Snap-to-grid placement, new pad types, preset values

### Placement editor
- **Magnetic grid**: an optional grid overlay (4/8/12/16/24 px) that pads snap to
  when placed, dragged or resized. **Alignment guides** additionally pull a pad
  onto a neighbour's edge when it comes within a few pixels. Hold **Alt** to
  suspend every aid for a pad that has to sit off-grid.
- **Continuous placement**: the toolbar stays armed after a pad is dropped, so a
  row of pads no longer costs one toolbar round trip each.
- **Optimistic placement**: a pad is drawn as soon as it is clicked instead of
  after the server confirms it, and is rolled back if the write fails.
- **Keyboard**: arrows nudge the selected pad by one grid step, Shift+arrows by
  one pixel, Delete removes it, Escape disarms.
- **Pad properties bar**: the selected pad's signer, fill mode, value/label and
  required flag are editable in place. The signer is therefore assignable
  **after** the pad is dropped, instead of having to be chosen beforehand.

### New pad types
- `name`, `email`, `number` and `checkbox` join `signature`, `initials`, `date`
  and `text`, on the placement editor, the signing page and the stamping engine.
- `fill_mode='auto'` is **generalised**: it resolved the signing date only, it
  now also resolves the signer's name and email. A constraint rejects `auto` on
  a type the system cannot resolve.
- Signer input is validated per type: numeric for `number` (thin, narrow and
  non-breaking spaces tolerated), shape check for `email`, and a required
  checkbox must actually be ticked.

### Preset values
- `value_text` (the fixed value set by the preparer) had **no input anywhere in
  the placement editor**: choosing "fixed" produced a pad that stamped nothing.
  It is now editable on the selected pad, as is `required`.

### Document opening, visible from the list
- A signer's openings are recorded on the signer itself — `first_viewed_on`,
  `last_viewed_on`, `view_count` — instead of only in the audit trail. Answering
  "has this person even looked at it" no longer means reading the journal.
- The request carries the rollup: `viewed_count`, `last_viewed_on` and a
  `view_status` badge (not yet opened / partly opened / opened by all), shown as
  columns on the request list.
- The rollup counts `first_viewed_on`, **not** the signer `state`: a signer who
  has signed left the `viewed` state behind and would otherwise read as never
  having opened the document.
- **Migration** `18.0.3.14.0/post-migrate.py` backfills the timestamps from the
  `viewed` entries of the append-only journal, matching on request + signer
  email, so requests predating the upgrade do not all read as "never opened".
  A signer whose state proves an opening but whose journal line cannot be
  matched is flagged without a date being invented.

### Signed document without the certificate
- New `append_certificate` option on the request, with a matching default in
  Settings. Unchecked, the signed document is delivered on its own instead of
  having the certificate bound to its last pages.
- **Evidence is unchanged either way**: the certificate is still rendered,
  attached, emailed and covered by the same PAdES seal — it simply stays a
  separate file. `hash_signed` covers whatever the signed attachment contains.

### Fixes
- **A pad left blank by its signer no longer stamps its own label.** `value_text`
  doubles as the caption in signer mode, and the stamping engine fell back to it
  when `filled_value` was empty — printing "Employee number" on the signed
  document instead of a number. Value resolution is now driven by `fill_mode`
  alone.
- **Sending is blocked when a signer has no pad** while other pads exist: they
  would have received a signing page with nothing to sign, and left no visible
  mark on the document. A request with no pad at all (seal only) stays valid.
- Stamped text is **fitted to its pad** instead of a fixed 9 pt, and shortened
  with an ellipsis rather than bleeding across the page. Resizing a pad in the
  editor now actually changes the stamped size.
- The fields to fill on the signing page follow **reading order**, so their
  numbers ascend the same way as the badges drawn on the document.

## 18.0.3.13.2 — Removing the "advanced signature (AES)" option

- **The "LibreSign — advanced signature (AES)" choice is removed** from
  `signature_method`. The option was selectable in the form but had **no
  implementation**: the request went through the ordinary SES pipeline whatever
  the choice. Since "advanced" has a precise meaning in electronic signature
  vocabulary, the gap between what the UI promised and what the module delivers
  was a misrepresentation problem.
- The field remains (unchanged structure, a single `native_ses` value) and
  becomes **read-only**: it states the signature level obtained instead of
  offering a choice between two tiers of which only one exists.
- **Migration** `18.0.3.13.2/pre-migrate.py`: resets to `native_ses` any request
  still carrying `libresign_aes`.
- Docs: the manifest and the README no longer present the field as "preparing an
  AES tier through LibreSign".

## 18.0.3.13.1 — Python dependencies actually declared

- `external_dependencies` declared only `PIL`, `reportlab` and `PyPDF2`. The
  PAdES sealing (`pyhanko`, `pyhanko_certvalidator`, `asn1crypto`,
  `cryptography`) and the timestamping client (`requests`) were imported without
  being declared: a host missing those packages installed the module without
  warning and failed at signing time. All are now declared, so a missing package
  is detected at installation.

## 18.0.3.13.0 — Moving to the Business Source License 1.1

- The licence moves from **LGPL-3** to **BUSL-1.1**. Production use for your
  **own internal business operations** remains allowed without an agreement;
  providing the module as a product or service to third parties (hosted, managed
  or resold) requires a written agreement with Les services de consultation Blue Fox, Inc. On **2029-07-20**,
  this version converts automatically to **LGPL-3.0-or-later**. See `LICENSE`.
- `THIRD-PARTY.md`: attribution for the embedded SIL OFL typefaces (*Caveat*,
  *Dancing Script*, *Great Vibes*), which stay under their own licence and are
  not covered by the BUSL.

## 18.0.3.12.0 — A friendly title plus embedded signature fonts

- **A "Title" field** on the request: a friendly name for spotting a document in
  the list (the `SIGN-YYYY-NNNN` reference remains the unique key). Shown as a
  list column, in the record header, in kanban, searchable, and reused in the
  `display_name` ("Title (SIGN-2026-0001)") and on the signing page.
- **Embedded signature fonts (SIL OFL)**: the "Handwritten / Cursive / Elegant"
  styles pointed at system fonts absent from most devices, so they all looked
  alike. Three real fonts are now **self-hosted** in the module — *Caveat*,
  *Dancing Script*, *Great Vibes* — and applied to both the typed name and the
  typed initials, rendering identically on every device. The canvas waits for
  the font to load before drawing. The OFL licences are included in
  `static/fonts/`.

## 18.0.3.11.0 — Uploading a signature/initials image

- **A third "Upload" mode** on the signature and initials fields, alongside
  "Draw" and "Type": the signer can pick a **PNG or JPG** file (a scanned
  signature, for instance). The image is fitted and centred in the zone, then
  handled like the other modes.
- **No change to the pipeline or the storage format**: the uploaded image is
  drawn on the canvas and re-encoded as PNG (`canvas.toDataURL`), so it goes
  through the same validation (PNG, maximum size), the same stamping and the
  same audit trail. A JPG is converted to PNG automatically, client-side.

## 18.0.3.10.0 — Typed initials plus values derived from the signer

- **Initials can be typed.** The "Your initials" field now offers the same
  **Draw / Type** choice as the signature: you can type your initials (in a
  handwritten/cursive/elegant style) instead of having to draw them, which was
  awkward on a trackpad.
- **Values predetermined from the signer's name.** In "Type" mode, the initials
  field is prefilled with the initials derived from the signer's name ("Marie
  Tremblay" → "MT"), and the signature's typed name stays prefilled with the
  full name. Both remain editable.
- No change to the stamping pipeline or the audit trail: typed initials produce
  the same PNG image as drawn initials.

## 18.0.3.8.3 — A logo for dark backgrounds in the headers

- The dark headers (branded emails plus public signing pages) use the company's
  **dark-background logo** (`report_brand_logo`, a new `bluefox_branding` field)
  when it is set — typically the white version of the logo — otherwise the
  standard logo. This avoids a dark logo being invisible on the dark band. (The
  3 `noupdate` email templates are recreated through a migration to apply the
  change.)

## 18.0.3.8.1 — The default company is the creator's main company

- The signature request defaults to the creator's **main company** (rather than
  the active company from the multi-company selector), so the document is always
  branded (colours plus logo) by the primary organisation even when another
  company is selected. The field stays editable while in draft.

## 18.0.3.8.0 — Hardening (pre-publication audit)

### Security
- **The signing token no longer travels through a persistent message**: the
  invitation is sent as a standalone email (with no document link, auto-deleted),
  so a signature user can no longer retrieve a signer's token from a
  `mail.message` body and sign in their place. This restores the "no signing on
  someone else's behalf" guarantee from 18.0.3.4.0.
- **Record rules** on signers / fields / log: a user only sees those of the
  requests they can see (no more reading the signers, fields and audit trails of
  other creators or companies).
- **Posting back to the source record restricted**: at finalisation, the signed
  document is posted back only if the request's creator genuinely has write
  access to the source record (no more `sudo` writes to an arbitrary
  `res_model` / `res_id`).
- **A cap on OTP resends** (anti email bombing) on top of the 30 s delay between
  sends.

## 18.0.3.7.0 — Experience refinements

### Emails
- **The header title sits to the right of the logo** (rather than below it),
  aligned with the other Symbifox emails — invitation, completion, refusal and
  OTP code.

### Security — revealing the link
- **"Copy link" in two steps**: revealing a signer's link first shows a
  **warning**; the link is exposed — and the reveal written to the audit trail —
  **only after** the manager explicitly confirms (cancelling reveals nothing and
  logs nothing).

### Signing
- **A typed signature** as an option on the signing page: the signer can **type
  their name** (in several styles) instead of drawing it — drawing remains the
  default.

## 18.0.3.6.0 — Code verification (OTP) at signing time

- **An optional email OTP** (off by default, enabled globally or per request):
  the signer enters a 6-digit code sent to their email **before** viewing and
  signing — proof of inbox control at the moment of signing. A time-limited
  code, an attempt cap, and the `/document` and `/submit` routes blocked until
  verified. The identity method recorded becomes `email_otp`.

## 18.0.3.5.0 — Sending for signature from other modules

- **The `bf.sign.mixin` mixin**: a "Send for signature" button plus a smart
  button on any model, with customisation points (report, signers, filename).
- **The `bf.sign.request.create_from_record` factory**: renders a record as a
  PDF and creates a **linked** request (`res_model` / `res_id`).
- **Posting back to the source record**: on full signature, the signed document
  plus the certificate are copied onto the source record and a note is published
  in the thread (no state change).
- **Bridge modules**: `bf_sign_sale` (quotations / orders) and
  `bf_sign_purchase` (purchase orders).

## 18.0.3.4.0 — Integrity of the signer's link

- **The signing link / token is no longer exposed to the requester**:
  `access_token` and `signing_url` are restricted to managers — a user can no
  longer copy a signer's link and sign in their place. The invitation is still
  sent normally (rendered under `sudo`).
- **A "break glass" reveal** by a manager, **written to the audit trail** (the
  `link_revealed` event).

## 18.0.3.3.0 — The encryption key through the UI, plus fixes

### Configuration
- **A self-service Fernet key**: an administrator can **generate or import** the
  sealing certificate's encryption key from *Settings* (stored in the database);
  a key set in `odoo.conf` / the environment keeps precedence. The trade-off is
  documented in `SECURITY.md`.

### Emails
- **An action title** added to the email headers (invitation / completion /
  refusal).

### Performance (the placement widget)
- **PDF rasterisation decoupled from data reloading** plus a page cache:
  changing a field type, saving, or applying a template no longer re-renders the
  whole document.

### Public signing page
- **A document display fix**: since Odoo ships pdf.js as an **ESM** build,
  loading it as a classic script failed silently → loaded through a dynamic
  `import()`.

## 18.0.3.2.1 — An OWL crash fix

- Fixed a crash in the placement widget (`ctx.String is not a function`):
  `String(...)` is not exposed in the OWL template context.

## 18.0.3.2.0 — Placement markers on the signer's side, plus structural locking

### Signing experience
- **A rendered preview of the document** on the signing page (PDF.js → one image
  per page) replacing the raw `<iframe>`, with **numbered placement markers**:
  each of the signer's fields (signature, initials, text, date) appears at its
  exact position on the document, with a **clear identifier** (a numbered badge
  in reading order: page, then top→bottom, left→right).
- **Cross-referencing**: the headers of the "Your signature / initials" cards and
  each field to fill carry the same number as the matching marker. Touching a
  marker takes you to the associated field or card.
- **A live mirror**: the drawn signature/initials and the typed text/date values
  appear in the markers as you type (the marker turns green once filled). A
  `<noscript>`/error fallback offers a link to open the PDF.

### Integrity — structural locking
- **Recipients and fields frozen outside draft**: once the request is sent (or
  signed), it is no longer possible to add, modify, move or remove a **signer**
  or a **field** — enforced at model level (`create`/`write`/`unlink`) on
  `bf.sign.signer` and `bf.sign.field`, with an *allowlist* of the fields the
  signing flow still needs to write (`filled_value`, images, consent, state, and
  so on). The escape hatch is "Reset to draft". Reflected in the form (read-only
  plus a banner) and in the layout widget (placement disabled outside draft).

## 18.0.3.1.0 — Widget fixes plus field templates

- **The background document's display fixed** in the placement widget
  (off-screen render → image, no more canvas synchronisation problem) and
  vertical compression fixed.
- **Reusable field templates** (`bf.sign.field.template`) storing the layout
  **per signer rank**; a "Template" bar (apply / save) in the widget.

## 18.0.3.0.0 — The PAdES digital seal

- **A digital seal** (pyHanko): an invisible cryptographic "organisation"
  signature on the final document → a PDF reader (Adobe and others) shows
  "signed / not modified" (DocuSeal style). A self-signed X.509 certificate
  generated from the settings, **Fernet-encrypted** in `ir.config_parameter`
  (with the key outside the database through `odoo.conf` / the environment).
  Integrity verification extended to the seal.

## 18.0.2.1.0 — Hardening and finishing of tier 1

### Security
- **Input validation**: signature/initials images are validated (PNG format,
  size capped, integrity through Pillow) **before** the signer is marked signed,
  and the uploaded document is validated (PDF, size, unencrypted, readable) at
  send time. The caps are configurable (`bf_sign.max_signature_kb`,
  `bf_sign.max_document_mb`).
- **A double-finalisation guard**: a row lock (`SELECT … FOR UPDATE`) plus
  re-reading the state at the top of `_finalize`, to serialise two concurrent
  "last signer" submissions (no duplicate attachments and no duplicate email).

### Integrity & evidence
- **RFC 3161 re-anchoring**: the timestamp token now covers the **signed
  content** (a new `hash_stamped` hash) and is obtained **before** the
  certificate is rendered, so the certificate **actually shows** the timestamp
  and the attested time (`tsa_gentime`). The TSA timeout is brought down to
  10 s.
- **One-click integrity verification** (`action_verify_integrity`): recomputes
  the log chain, the sealed document's hash and the RFC 3161 token's match; the
  result is displayed and recorded in the chatter.

### Features
- **A refusal flow**: the public `/sign/<id>/<token>/refuse` route, a button and
  a reason on the signing page, a confirmation page, and a notice email to the
  requester.

### UX
- **A more robust placement widget**: PDF.js errors surfaced, a "Reload" button,
  and a guard preventing placement while the form has unsaved changes (since the
  fields are written immediately).

### Publication
- Python `external_dependencies` declared in the manifest (`PIL`, `reportlab`,
  `PyPDF2`).
- The manifest description corrected (multiple signers).
- A test suite (`tests/`) covering the life cycle, validation, parallel and
  sequential signing, finalisation idempotence, log immutability, refusal,
  expiry and integrity verification.
- `README.md`, `CHANGELOG.md` and `SECURITY.md` added.

## 18.0.2.0.x — Multiple signers and placement

- Multiple signers (parallel / sequential) through `bf.sign.signer`.
- Visual field placement (`bf.sign.field`) by drag and drop (OWL widget plus
  PDF.js) and a stamping engine (reportlab plus PyPDF2).
- A branded completion certificate, SHA-256 hashes, a chained append-only trail,
  optional RFC 3161 timestamping.

## 18.0.1.0.0 — Initial tier 1 (SES)

- The `bf.sign.request` / `bf.sign.log` models, a tokenised public controller,
  a drawn signature, a QWeb certificate, an immutable log.
