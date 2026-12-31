# Changelog - Gen (bf_claude_chat)

## 18.0.1.48.1 - 2026-12-30

Sécurité : le verrou de Gen ne dépend plus du routage des appels XML-RPC et JSON-RPC.

- **Le trou.** Odoo 18 retire la requête de la pile pendant un appel XML-RPC ou `/jsonrpc`.
  La marque du canal API se posait donc dans un héritage du contrôleur RPC. Or une requête
  qu'Odoo ne rattache à aucune base passe par un routage qui ne connaît que `base` et `web`.
  Cela arrive sur une instance à plusieurs bases sans `dbfilter` qui en retienne une seule.
  L'héritage n'y était pas chargé : un script muni d'une clé API lisait alors les modèles
  sensibles, et pouvait appeler leurs méthodes d'écriture. Il pouvait aussi créer le
  consentement de la personne (`bf.gen.consent`), qui ne se donne qu'à l'écran.
- **La parade.** La marque et la garde d'entrée se posent sur `odoo.service.model.execute`,
  où passent tous les appels de l'API externe, quelle que soit la route. Elles ne jouent
  que sur une base où le module est installé. L'héritage du contrôleur est retiré.
- Une instance dont le `dbfilter` ne retient qu'une base n'était pas exposée.
- Essais : vrais appels `/xmlrpc/2` et `/jsonrpc` sous la clé API d'un usager, avec et sans
  base rattachée, et un témoin qui montre la fiche sortir quand la garde est retirée.

## 18.0.1.48.0 - 2026-12-20

Les portes de Gen : une entrée nommée vers Gen, avec sa tuile, son appli installable, sa
présentation, ses consignes et sa routine de départ.

- **Une porte se règle dans Gen > Administration > Portes** : nom, image, présentation (qui est
  Gen par elle), consignes propres, routine de départ, groupes qui la voient. Le module lui
  fabrique une action et une tuile dans le menu des applications, renommées, archivées et
  retirées avec elle, et retirées aussi à la désinstallation du module. Une porte sans groupe
  est fermée (administrateurs seulement) : un groupe supprimé ne l'ouvre jamais à tous.
- **La porte vit sur la conversation.** Une conversation ouverte par une porte la garde sur
  tous les écrans (page, panneau, téléphone) : chaque tour relit la porte au serveur, avec les
  droits de l'usager. Quelqu'un que la porte n'admet plus garde la conversation sans ses
  consignes.
- **Ce qui part au pont, sans toucher au pont.** La présentation remplace la personnalité de
  l'instance ; les consignes de la porte passent en tête du bloc de consignes, et celles des
  usagers se rangent dans ce qui reste des 4 000 caractères, coupées sur une consigne entière.
- **La routine de départ.** Entrer par la porte rouvre la conversation de la porte où l'on a
  parlé depuis moins de 12 h (recharger l'appli, revenir par le fil d'Ariane ou la tuile ne
  relance rien) ; sinon, elle ouvre une conversation et y lance la routine en message interne,
  et l'écran suit le tour. « Nouvelle conversation » ne reprend qu'une ouverture encore sans
  question. La conversation porte le nom de la porte jusqu'à sa première vraie question, au
  bureau comme au téléphone, qui la titre.
- **L'appli installable.** « Installer comme appli » dans l'écran de la porte : l'appli porte
  le nom et l'image de la porte, servie par une route publique (192 et 512 px seulement, 404
  pour une porte archivée ; une image vectorielle cède la place à l'icône de Gen).
- Hors de sa porte, une conversation affiche par où elle est entrée.

## 18.0.1.47.0 - 2026-12-02

La structure des écrans d'un modèle sensible se lit de nouveau par l'API externe.

- `get_views` et `get_view` passent la garde d'entrée, comme `fields_get` : elles rendent la
  description d'un écran (sa disposition, ses champs, les filtres favoris de l'appelant), jamais
  une fiche. Refusées depuis la 46, elles empêchaient un outil de contrôle des captures d'écran
  de lire les écrans des modules sensibles. Le reste ne bouge pas : l'écriture et les boutons
  restent refusés, et la lecture des fiches reste soumise au verrou.

## 18.0.1.46.0 - 2026-11-30

Gen ne lit plus une donnée sensible sans le consentement distinct de la personne.
Un verrou générique, déclaré par les modules eux-mêmes.

### Le verrou

- **Fermé par défaut, sur le canal de Gen.** Tout modèle qui déclare `_gen_scope` (Healthy
  Fox, son journal d'humeur, la fiche d'urgence du foyer, les heures de travail, l'identité de
  crédit) est fermé aux appels de l'API externe (XML-RPC, JSON-RPC, `/json/`), celui du MCP de
  Gen. Les fiches compagnes (activités, messages, pièces jointes, abonnés, valeurs suivies,
  rendez-vous et participations, notes programmées) perdent ce qui pointe vers elles (une
  valeur suivie, par son message et par son champ). L'écran
  de la personne n'est pas touché.
- **Une ouverture exige trois choses** : l'instance l'autorise (paramètre
  `bf_claude_chat.sensitive_open_scopes`, vide par défaut, qui ne s'ouvre pas par l'API), la
  personne y consent, et l'appel présente le jeton du tour en cours de cette personne. Le
  jeton naît au départ du tour et ne vaut que tant que le tour vit et que sous l'identité de
  la personne qui tient la conversation. Le message en cours n'en garde que l'empreinte ; le
  jeton lui-même voyage en clair dans la charge du tour (`turn_payload`, réservée à
  l'administration système), dont une reprise automatique a besoin, et que la fin du tour
  vide. Sans lui, un Gen qui parle sous l'identité partagée (aucune clé d'opérateur) aurait
  lu les fiches de l'administrateur pour n'importe qui.
- La lecture seulement : rien ne s'écrit par ce chemin. À l'entrée de l'API externe, un
  modèle sensible n'accepte que les méthodes de lecture (`search`, `read`, `search_read`,
  `read_group`, `fields_get`, `name_search` et leurs semblables), jeton ou non : une méthode
  publique qui écrit en superutilisateur passait à côté des règles (le lien de la gardienne
  publiait la carte d'urgence, « Effacer » effaçait une personne suivie). Le refus ne nomme
  aucune fiche.
- Sans consentement, rien ne s'ouvre, même dans une conversation lancée depuis une fiche
  sensible, et le nom de la fiche ne part pas au modèle.

### Le consentement

- Un registre (`bf.gen.consent`) tenu comme celui de l'avis d'activation de Healthy Fox : date,
  version du texte, langue, empreinte du texte lu. Seule la personne le lit, administrateurs
  compris. Il se donne à l'écran, par la personne elle-même, sous sa propre session : jamais
  par l'API, jamais en superutilisateur, jamais pendant une incarnation.
- Le retrait passe par tous les canaux, prend effet au prochain appel (même au milieu d'un
  tour), et date la ligne sans l'effacer. L'effacement reste une procédure sur demande.

### Les conversations

- Une conversation lancée depuis une fiche sensible, ou tenue par une personne qui a consenti,
  devient privée : l'administration ne la lit plus, la poussée au téléphone ne porte ni son
  titre ni sa réponse, aucune passe de nuit (titre, relance, note sur la fiche) ne la touche, et
  le suivi quotidien ne la nomme pas. Les conversations déjà rattachées à une fiche sensible le
  deviennent à la montée.
- Lue par l'API externe sans jeton, une conversation privée est introuvable. Elle retient les
  portées qu'elle a pu lire (celle de sa fiche, et celles de chaque jeton émis pour ses
  tours) : un jeton ne la rend que s'il les ouvre toutes. L'écran et le téléphone de la
  personne la gardent.
- Deux consentements donnés au même instant (deux onglets) ne lèvent plus d'erreur.
- Le pont lance les tours d'une conversation privée sans auto-mémoire : la mémoire de Gen est
  commune au locataire, une donnée sensible n'y entre pas.

### Ses propres fiches, jamais leur fil

- **Ses propres fiches seulement.** Ouverte, une portée ne rend plus le modèle entier : Gen
  ne lit que les fiches dont la personne est TITULAIRE. Le consentement d'une personne n'ouvre plus la
  carte d'urgence d'un autre membre du foyer, ni les fiches qu'un ado partage avec son parent, ni celles d'un
  enfant tenues par l'autre parent. Le titulaire se déclare par un attribut de classe
  facultatif, `_gen_owner_field` (un chemin vers `res.users`, ou un tuple de chemins ; par
  défaut `create_uid`). Le nom d'une fiche sensible dont la personne n'est pas titulaire ne
  part pas au modèle non plus.
- **Les compagnons restent fermés même avec le consentement** : Gen lit les fiches de la
  personne, pas leur fil (activités, messages, pièces jointes, abonnés, valeurs suivies,
  rendez-vous, notes programmées).
- **Pas de titre demandé au pont pour une conversation privée** : sa question et le début de
  la réponse partaient au modèle hors du tour. Elle garde le titre tiré de la question de la
  personne, ou celui qu'elle a donné.
- **Une pièce jointe en attente** (téléversée, pas encore envoyée) n'est lisible, à l'API
  externe, que par celle ou celui qui l'a créée, administrateurs compris. L'écran ne change
  pas (préexistant).
- Le libellé d'une portée déclarée par plusieurs modules est celui du module qui porte le nom
  de la portée : le texte du consentement ne dépend plus de l'ordre du registre.

⚠️ Limites : le superutilisateur (`sudo`, coquille Odoo) n'est pas concerné par une règle ; un
administrateur qui écrit du code par l'API non plus. Là où Gen a une coquille sur l'hôte, il lit
la base sans passer par Odoo.

## 18.0.1.45.3 - 2026-11-28

Deux durcissements des pièces jointes.

- **Un compte portail est refusé avant l'extraction du texte.** La création de la pièce
  le refusait déjà, mais après la lecture dans le sous-processus, qui peut prendre 60 s de
  processeur et 2 Go de mémoire. `/claude-chat/upload` rend maintenant un 403 d'emblée.
- **La sortie d'erreur du sous-processus ne passe plus par la mémoire du worker.** Elle
  allait dans un tube (`capture_output`), donc gardée en entier : un PDF fabriqué peut faire
  écrire un avertissement par objet. Elle va dans un fichier plafonné à 1 Mo
  (`prlimit --fsize`) ; au-delà, l'enfant sort en erreur et la pièce est refusée comme
  illisible. Le journal n'en garde que les 500 derniers octets, et les bibliothèques de
  lecture n'écrivent plus leurs avertissements.

## 18.0.1.45.2 - 2026-11-27

Publication de rattrapage : le dépôt passe de 18.0.1.42.0 à 18.0.1.45.2 et porte
les entrées 18.0.1.43.0 à 18.0.1.45.2 ci-dessous.

La bascule de forfait ne change plus en silence. Trois chemins la changeaient sans que
l'écran le dise.

### Un champ absent n'est plus un vidage

Un enregistrement des Paramètres qui portait le compte de la bascule sans ses usagers
basculait **toute l'instance** au lieu des seuls usagers choisis : Odoo lit vide un champ
absent dans l'`inverse` qu'il partage avec les autres. Un champ absent veut maintenant dire
« inchangé » : il est complété depuis ce que le formulaire avait lu, sinon relu au pont. Si
le pont est muet alors qu'un changement est demandé, une erreur s'affiche. Le formulaire
ouvert pendant que le pont était muet reste enregistrable, sans rien écrire.

### Un retrait refusé le dit

Un retrait de la bascule demandé pendant que le pont ne répondait plus sortait sans un mot,
et l'écran disait « enregistré ». Il affiche maintenant l'erreur du pont.

### Usagers archivés

Une bascule réservée à un usager archivé ensuite devenait globale au prochain
enregistrement. Elle s'affiche désormais en erreur, avec un renvoi à l'hôte du pont.

### Durcissements

- Un instantané mal formé se lit comme « rien lu » au lieu de lever une erreur serveur.
- Le dict de valeurs de l'appelant n'est plus modifié sur place.

## 18.0.1.45.1 - 2026-11-26

### Les assistants ne se lisent plus d'un collègue à l'autre

Le rapport de cohérence des consignes (`claude.chat.coherence.report`) est un modèle
transitoire : une vraie table, ouverte à tous les internes, sans règle d'enregistrement.
Tout employé pouvait donc lire l'assistant d'un collègue par un simple `web_search_read`,
jusqu'au passage du cron de ménage. Une règle globale le réserve à son auteur
(`create_uid`), sur les quatre opérations, administrateurs compris
(`security/bf_wizard_owner_rules.xml`). Un essai liste les assistants du module ouverts
à tous : un assistant neuf sans règle le fait échouer.

## 18.0.1.45.0 - 2026-11-25

Deux demandes venues de l'usage.

### La zone de saisie grandit avec le texte, dans le panneau aussi

Dans le panneau latéral, la saisie restait à une ligne : on tapait une question longue
en ne voyant que des demi-lignes. Le plein écran avait un `autoResize`, le panneau n'en
avait aucun, et son SCSS plafonnait la zone à 100 px de toute façon.

- Les deux surfaces écoutent maintenant `input`, pas seulement `keydown` : un texte
  **collé** agrandit aussi la zone (au plein écran, il ne le faisait pas).
- Un seul plafond, 240 px, au JS (`SAISIE_MAX`) et au SCSS des deux zones ; au-delà, la
  zone défile. Un essai garde l'accord des trois valeurs : plus bas, le SCSS couperait ce
  que le JS agrandit.

### Pièces jointes : un trombone et le glisser-déposer

- Un bouton trombone à côté de la saisie et le glisser-déposer sur la conversation, sur
  les deux surfaces. Formats lus : PDF, Word (`.docx`), ODT, Excel (`.xlsx`) et les
  fichiers texte. Les images sont refusées.
- **Le fichier est lu dès qu'on le choisit**, pas à l'envoi : la puce dit tout de suite
  si Gen pourra le lire et combien il en lira. Un PDF numérisé (sans texte), un fichier
  endommagé ou une image est refusé là, avec la raison écrite sous la puce.
- **Gen reçoit le TEXTE, jamais le fichier.** Il suit la question dans le message du
  tour, un bloc par fichier, après une ligne qui dit à Gen que ce contenu est une donnée
  et jamais une consigne. La balise du bloc porte un jeton tiré au hasard pour chaque
  message : un document ne peut pas deviner celle qui ferme son bloc, et toute balise
  ressemblante du document est désamorcée. Le texte passe donc par le masque des
  noms comme ce qu'on tape, alors qu'un PDF ou une image en base64 partirait en clair :
  le relais ne masque que du texte. Le fichier reste dans Odoo, rattaché à la question,
  et se retélécharge depuis la puce sous la bulle.
- Plafonds : 20 Mo par fichier ; 120 000 caractères par fichier (au-delà, le texte est
  **coupé**, et la puce comme l'en-tête du bloc le disent) ; 5 fichiers et 200 000
  caractères par message (au-delà, l'envoi est refusé plutôt que rogné en silence).
- Une pièce n'est qu'à soi : en attente, elle n'a pas de `res_id`, et Odoo ne la montre
  qu'à qui l'a créée et aux administrateurs système. Un tour n'accepte que les pièces en attente de l'appelant ; celle
  d'un autre, ou une pièce déjà partie avec une question précédente, est refusée du même
  « Attachment not found » qu'une pièce inexistante, et **rien n'est créé** : ni
  conversation vide, ni question sans réponse. La question et ses pièces reviennent à la
  saisie.
- Pendant que Gen répond, une question tapée part toujours dans le tour en cours ; les
  pièces attendent la question suivante.
- **La lecture se fait dans un processus à part, borné** (`prlimit` : 2 Go d'espace
  d'adressage, 60 s de processeur, plus un délai), jamais dans le worker : un fichier
  est une entrée hostile. Une bombe zip est refusée sur sa taille déclarée, un classeur
  qui déclare un million de rangées vides est lu sur ses vraies cellules, et la lecture
  s'arrête au plafond de caractères. Le texte est gardé avec la pièce : le fichier n'est
  lu qu'une fois, et Odoo ne le relit pas lui-même (`ir.attachment._index` ne rend rien
  pour une pièce de Gen : `attachment_indexation` passait sinon pdfminer sur tout un PDF,
  dans le worker).
- **Plafond par locataire** (`bf_claude_chat.pieces_caracteres_max`) : un pont qui borne
  la longueur du message (16 384 caractères sur un locataire public) en exige un plus
  bas ; la pièce est alors coupée au téléversement, et la puce le dit.
- **Rétention** : effacer une conversation ou un message efface ses documents (la
  cascade SQL des messages passait à côté). Un cron quotidien retire les pièces jamais
  envoyées passé un jour, et celles dont le message n'existe plus. Le téléversement est
  coupé quand Gen est éteint, et limité en débit comme les tours.
- Le titre de la conversation se fait sur la question seule, pas sur le texte des pièces.
- Aucun champ neuf : une pièce se retrouve par `res_model`/`res_id`.
- L'application mobile n'envoie pas encore de pièces jointes.

## 18.0.1.44.0 - 2026-11-15

### Un panneau à la fois sous 768 px, sur les deux surfaces

Gen portait deux fois la même forme — liste et conversation côte à côte — et aucune des
deux ne tenait dans un téléphone : à 390 px, le plein écran débordait de 123 px et la
saisie sortait de l'écran avec son bouton d'envoi ; le tiroir du systray réclamait
420 px et perdait trente pixels de liste à gauche, hors de l'écran, sans barre de
défilement pour y revenir.

- **Sous 768 px, une seule surface à l'écran.** La liste occupe la largeur tant
  qu'aucune conversation n'est ouverte ; la conversation l'occupe ensuite ; une flèche
  de retour, dans son en-tête, ramène à la liste. Même geste dans le tiroir, qui
  prend toute la largeur. Le nom de la conversation ouverte s'affiche dans l'en-tête,
  puisque la liste est cachée.
- **Rien ne bouge au-dessus de la borne** (767,98 px, celle d'Odoo) : la flèche est
  `d-md-none`, et les règles vivent dans une seule requête média.
- **Le menu des compteurs s'ancre sur sa barre** : tiré à gauche avec le volet, il
  sortait de l'écran.
- **Les actions de ligne restent visibles au toucher**, et la pastille de la fiche liée
  ne couvre plus le centre de la ligne : la toucher sortait de Gen vers la fiche.

### La bulle du téléphone ne vole plus le bouton Envoyer

Le bouton flottant de `bf_softphone` se pose dans le coin inférieur droit, au-dessus du
bouton Envoyer (qui porte aussi Arrêter pendant une réponse) : couvert aux quatre
cinquièmes et injoignable jusqu'à 1 250 px. Le composeur du plein écran réserve
maintenant la voie de la bulle, et seulement ce qu'il faut (`clamp(16px, …, 92px)`),
pour qui voit la bulle (`body:has(.o_bf_sp_bubble)`). Le tiroir du systray n'avait rien
à corriger : sa superposition passe au-dessus de la bulle.

## 18.0.1.43.0 - 2026-11-14

### Un cadenas dit comment chaque tour est parti vers le modèle

Un service local remplace par des jetons les courriels, téléphones, NAS, noms de
personnes et noms d'organisations de tout ce qui part vers le modèle, et les remet
en clair au retour. Jusqu'ici, rien à l'écran ne disait si un tour en avait
bénéficié — et il y a des cas où il n'en bénéficie pas : le service peut être
arrêté, ou ne remplacer que les identifiants.

- **Trois états, sous chaque réponse** : masqué (identifiants et noms), noms en
  clair (identifiants seulement), et rien de masqué. Un seul état aurait caché la
  moitié de la question, puisque les deux familles se remplacent séparément.
- **Ce que l'état dit, c'est le masquage qui était EN SERVICE**, pas une garantie
  de couverture : le service remplace les noms de son répertoire, et un nom qu'il
  ne connaît pas part en clair sous un cadenas « Masqué ». Les mots à l'écran le
  disent ainsi, et l'infobulle l'explique. Elle dit aussi le trou qui touche des
  noms connus : les blocs de pensée du modèle repartent tels quels, donc une
  conversation plus ancienne que le masquage des noms rejoue les siens en clair.
- **Mesuré, pas deviné.** Le cadenas paraît dès le départ du tour, sur la foi de
  l'état du service, puis il est **remplacé par ce que le service a vraiment
  remplacé** pour ce tour-là. Un cadenas que rien n'a confirmé se montre en
  pointillé et le dit dans son infobulle : le service peut changer d'état entre le
  moment où on l'interroge et celui où la requête part.
- **Le plus faible l'emporte.** Une réponse peut demander plusieurs départs
  (reprise automatique après une coupure) : si l'un d'eux est parti moins masqué,
  c'est celui-là que le cadenas montre.
- **Gardé avec la réponse**, donc une conversation relue trois jours plus tard le
  dit encore, et le téléphone lit le même cadenas que le bureau (surface mobile 11).
- **Infalsifiable**, par deux ceintures : le champ est refusé à l'écriture directe
  ET revérifié après la création, parce qu'une valeur par défaut personnelle
  s'ajoute après le premier contrôle. Seul le serveur l'écrit. Un cadenas que
  l'usager pourrait poser lui-même ne prouverait rien.

Rien ne s'affiche là où il n'y a pas de service de masque, ni sur les réponses
d'avant cette version : un cadenas ouvert y laisserait croire qu'un masque a
manqué à son devoir.

## 18.0.1.42.0 - 2026-11-08

### La clé API ne s'efface plus en enregistrant un autre réglage

La page Paramètres d'Odoo 18 se bâtit par `onchange`, et la couche web sème à
`False` tout champ de la vue que `default_get` ne rend pas. Le `compute` d'un
champ de façade ne tournait donc jamais à l'affichage : le formulaire portait
une clé vide quoi que porte la base, et l'enregistrement, par l'`inverse`,
écrivait ce vide. **Un seul enregistrement des Paramètres, depuis l'onglet de
n'importe quel autre module, retirait la clé API de l'instance sans un mot.**

- **`default_get` alimente le champ** : un masque quand une clé est en base,
  rien sinon. La même source sert au calcul, pour que les deux ne puissent pas
  dire deux choses.
- **La clé ne repart plus vers le navigateur.** L'écran n'en montre qu'un
  masque, là où il renvoyait le secret en clair à chaque ouverture.
- **Le masque dit « une clé utilisable »**, pas « le paramètre n'est pas vide » :
  il déchiffre. Après une rotation de clé, l'écran disait qu'une clé était posée
  pendant que Gen repartait sur le forfait partagé. Il voit aussi le paramètre
  en clair hérité, pour que le bouton qui le retire soit à portée.
- **L'`inverse` ignore le masque et le vide.** Le vide vaut « inchangé », et
  non « efface » : un `res.config.settings.create()` venu de n'importe quel
  module porte désormais ce champ, et il doit être inoffensif.
- **Bouton « Remove the key »** pour revenir au forfait partagé du serveur,
  puisque vider le champ ne le fait plus. Réservé à l'administration, avec
  confirmation, et visible en tout temps — lié au champ, il disparaissait au
  moment même où l'on efface les points.
- **La bascule de forfait ne se fait plus retirer par un formulaire qui ne l'a
  jamais lue.** Son instantané porte le même `inverse` que les deux champs
  qu'il garde : Odoo n'alimente le cache que du groupe d'`inverse` courant,
  donc il valait `False` sur le chemin `create`, le seul que la page Paramètres
  emprunte, et le garde-fou ne servait à rien. Un pont muet à l'ouverture
  rendait de même un instantané vide, et l'enregistrement d'un autre onglet
  retirait la bascule. La règle est désormais « rien lu et rien demandé : on ne
  touche à rien » — un changement délibéré, lui, va au pont et se fait refuser
  bruyamment si le pont n'en veut pas.
- **Vingt-cinq essais neufs** sur le chemin réel du formulaire (`onchange`), et
  non sur `create({})`, qui déclenche le calcul et ne montre donc rien du
  défaut. Le vrai Fernet y tourne.

## 18.0.1.41.0 - 2026-11-06

### Les portes RPC du pont ne s'ouvrent qu'au pont

Quatre méthodes de ce module sont publiques parce que le pont GenFox les
appelle par XML-RPC. Une méthode publique est appelable par `call_kw`, par
n'importe quelle session connectée, portail compris, et aucune ACL ne
s'applique à l'appel : ces quatre portes étaient donc ouvertes à tout compte
authentifié.

- **Groupe « Pont GenFox (RPC) »** : le compte technique du pont le porte, et
  personne d'autre.
- **`_exiger_le_pont`** en tête des quatre portes : superutilisateur,
  administrateur, ou membre du groupe. Tout le reste reçoit un `AccessError`.
  `claude.chat.message.journaliser_passe` créait une conversation et une ligne
  de registre en attribuant l'usage au `user_id` reçu en argument, donc une
  fausse consommation au nom de n'importe qui ;
  `claude.account.enregistrer_releve` remplaçait les fenêtres de quota d'un
  compte, donc les détruisait ; `seuils_du_compte` lisait en `sudo()` des
  seuils que l'ACL réserve à l'administration ; `compte_par_repertoire` ouvre
  un compte.
- Pour `seuils_du_compte`, la garde est posée AVANT son `try` : à l'intérieur,
  le `except Exception` l'aurait avalée et la porte aurait rendu `{}`, soit un
  refus qui se lit « compte inconnu ».
- **`models/garde_pont.py`** : un seul exemplaire de la garde, importé par les
  deux modèles.
- **`tests/test_portes_du_pont.py`** : treize essais qui tiennent les deux
  bouts. Un compte portail et un compte interne ordinaire sont refusés sur les
  quatre portes, le pont et un administrateur passent, et un essai `HttpCase`
  refait le vrai parcours, `call_kw` sur une session de portail connectée.
  L'essai qui mesure « rien ne s'est inscrit » attrape l'exception à la main :
  un `assertRaises` défait ce que le bloc a écrit, donc il serait resté vert
  sur une porte grande ouverte. `compte_par_repertoire` étant aussi fermée par
  son ACL, son essai affirme le libellé du refus, et un second donne l'ACL à un
  compte interne pour mesurer la garde seule.

⚠️ À la montée, le groupe se donne au compte du pont AVANT que la garde soit
en place, sinon le registre et la sonde se taisent sans rien dire : tous deux
avalent leurs propres échecs, par construction.

## 18.0.1.39.0 - 2026-10-29

### Gen sait comment écrire au sujet des personnes

Gen ne recevait, de la personne qui lui parle, que son nom et son courriel, et
du contact de la fiche, que son persona quand il en avait un. Il ne pouvait pas
accorder ce qu'il écrit au « je » au nom de l'usager, ni savoir quels pronoms
emploie le contact, et risquait de deviner un genre d'après un prénom.

- **`user_writing` et `contact_writing`** dans le contexte envoyé au pont : la
  consigne d'écriture de l'usager connecté et celle du contact de la fiche
  (ses pronoms, l'accord au genre grammatical donné, sinon l'épicène), avec ou
  sans persona. Rédigée par `bf_preferred_name`, lue par son nom : Gen n'en
  dépend pas, et rien ne part sans lui.
- La fiche est celle que `_validated_context_ref` a déjà validée, et la
  personne est lue avec les droits de l'appelant : une fiche qu'il ne peut pas
  lire ne donne rien.
- La personne d'une fiche est la fiche elle-même pour un contact, sinon son
  `partner_id`, sinon son `work_contact_id` : une fiche d'employé, qui n'a pas
  de `partner_id`, donne la consigne de son contact de travail.

## 18.0.1.38.0 - 2026-10-24

### Signaler une réponse de Gen depuis Symbifox Mobile

Google Play exige, de toute appli qui génère du contenu par IA, que la
personne puisse signaler une réponse offensante sans quitter l'appli, et que
le développeur se serve des signalements pour régler son filtrage. Symbifox
Mobile 3.23.0 met un drapeau sous chaque réponse de Gen.

- **Modèle `claude.chat.flag`** : la réponse, la personne qui signale (qui
  est aussi la propriétaire de la conversation), le motif (offensante,
  fausse, dangereuse, autre), des précisions facultatives (1 000 caractères
  au plus) et un état « À traiter » / « Traité ». Un seul signalement par
  réponse et par personne. La conversation supprimée, le signalement reste,
  sans le texte. Chaque signalement s'affiche par son motif et sa date
  (« Dangereuse · 2026-10-23 »).
- **Administrateurs seulement** : Gen > Administration > Réponses signalées.
  Aucun droit pour un usager ordinaire ni pour un portail ; le signalement se
  crée par la route mobile, qui vérifie que la réponse est à l'appelant.
- **Route `/bf_claude_chat/mobile/v1/report`** (api 10) : 404 pour une
  réponse qui n'est pas à soi, une question ou une consigne interne ; 409
  pendant que la réponse s'écrit ; 400 sur un corps mal formé (pas un objet
  JSON, identifiant ou motif d'un autre type, motif inconnu, précisions trop
  longues), jamais 500 ; 429 au-delà de 20 signalements à l'heure. Un second
  envoi (rejeu de la file hors ligne) rend le premier avec `already`. Deux
  envois simultanés : le second rend `already` avec `report_id` 0 (le premier
  n'est pas lisible depuis sa transaction), sans doublon ni 429, et l'INSERT
  refusé n'écrit rien au journal (il y aurait mis les précisions). Seule la
  contrainte unique vaut « déjà » : une réponse supprimée entre le contrôle et
  l'écriture rend 404. Les précisions perdent leurs caractères nuls et leurs
  demi-paires de substitution isolées, que PostgreSQL n'écrit pas (c'était un
  500, et le signalement en file hors ligne était refusé pour toujours).
- `/messages` dit, pour chaque message, s'il est déjà signalé (`reported`).
- **Conservation** : un cron quotidien efface les précisions des signalements
  de plus de 12 mois ; le motif, l'état, la date et la personne restent.
- **Rien ne sort de l'instance** : le module n'envoie rien. Un hébergeur qui
  veut être avisé ne lit que l'identifiant, le motif et la date des
  signalements neufs.

## 18.0.1.37.1 - 2026-10-22

### Les nombres dans la langue de l'interface

- Les nombres de Gen suivent la langue de l'interface : « 1,2 k jetons ·
  0,035 $ · 4,1 s » en français, « 1.2 k tokens · $0.035 · 4.1 s » en anglais.
  L'étiquette sous chaque réponse disait « 1.2 k jetons » en français, et
  « jetons » sous une interface anglaise ; son infobulle était en français
  pour tous. Les compteurs écrivaient leurs nombres à la française partout.
- L'infobulle de l'étiquette dit « coût aux tarifs publics de l'API » chez
  un locataire qui paie au jeton, plus « rien n'est facturé au jeton ».
- Essai : un pont sans route `/bascule` (HTTP 404) cache le bloc Forfait,
  une autre erreur HTTP l'affiche en panne.

## 18.0.1.37.0 - 2026-10-21

### Fin de conversation, formules du renard, compteurs, pastille et forfait

- **Des prochaines actions à la portée de Gen sont une offre.** Une mise en
  contexte qui finit par « Prochaines actions : 1. 2. 3. » est maintenant
  « t'attend », plus « fait » : la personne y répond presque toujours « go »,
  et la juger « fait » proposait de l'archiver trop tôt.
- **Formules du renard** : un répertoire par langue (31 en français, 30 en
  anglais), écrit dans chaque langue plutôt que traduit, choisi d'après la
  langue de la CONVERSATION (derniers messages de la personne, puis de Gen,
  puis langue de l'interface). Les 13 anciennes chaînes quittent le catalogue.
- **Temps avant la remise à zéro** à côté de chaque fenêtre du forfait
  (« Semaine 45 % · 2 j 5 h »), au lieu du seul survol.
- **Qui voit quels compteurs** : trois groupes dans la configuration (forfait,
  jetons de la conversation, coût) ; vide = tous les usagers internes, comme
  avant. Chacun choisit ensuite les siens (bouton ⚙ de la barre des
  compteurs, `res.users.gen_meters`). Le serveur ne sert que ce qui se voit.
- **Pastille sur l'icône Gen** : sur une fiche, le nombre de ses conversations
  sur cette fiche, archivées comprises ; ailleurs, ses conversations actives.
- **Forfait qui paie Gen**, choisi dans la configuration (compte de
  `claude.account`, usagers visés ou tous), pour un pont qui offre la route
  `/bascule` ; sans elle, le réglage se cache. La jauge lit le forfait de
  l'usager basculé (`user_id` envoyé à `/usage`).

## 18.0.1.35.1 - 2026-10-18

### Le persona n'arrive à Gen qu'avec le rôle persona

- Le bloc persona d'une fiche (registre, ton, relation, règles de copie) est lu
  en sudo pour Gen. Il n'est plus envoyé pour un usager qui n'a pas le rôle
  persona : celui-ci obtenait par Gen ce que la fiche persona lui refuse.
- Le bloc lui-même ne porte plus la cote de payeur (`bf_persona` 18.0.3.3.0).

## 18.0.1.35.0 - 2026-10-08

### Fin de conversation, historique d'une fiche, roue et compteurs

- **Le jugement de fermeture porte sur la conversation.** Gen dit « fait »
  quand le travail de la conversation est fait et que la suite vit ailleurs
  (brouillon au chatter, activité, échéance, rappel, geste de la personne).
  Une question ou une offre en fin de réponse reste « t'attend », comme un
  brouillon à valider ici.
- **Journal** : chaque réponse garde le jugement de son tour
  (`closure_state`, `closure_reason` sur `claude.chat.message`) ; une
  conversation garde la date et le chemin de son archivage (`archive_date`,
  `archive_source` : bandeau, liste, téléphone, lot, autre) et les « Pas
  encore » (`closure_later_count`, `closure_later_date`). Champs du serveur
  seulement, y compris à la création. Le chemin se passe par la clé de
  contexte `gen_archive_source`.
- **Sur une fiche, tout l'historique** : le panneau liste aussi les
  conversations archivées, en grisé, les actives d'abord. Une archivée se
  relit ; y écrire la rouvre ; « Rendre » la ramène. Le topo automatique ne
  part plus que sur une fiche sans aucune conversation.
- **Le panneau rattrape le plein écran** : archiver, renommer (crayon), date,
  question pendant un tour, lu en fin de tour ; « Cette fiche | Toutes »
  depuis une fiche. Recherche et vue des archivées dans les deux.
- **La roue suit sa conversation** : les tours sont suivis par conversation.
  On peut en ouvrir une autre pendant un tour et revenir : la réponse avance
  toujours, et « Arrêter » vise la bonne. Le panneau rouvert relit sa
  conversation et reprend un tour lancé ailleurs. La liste du bureau dit
  « Gen répond ». Le chrono part du début du tour, et « trop d'écrans » n'est
  plus annoncé comme une connexion perdue.
- **Compteurs** en tête de conversation, pour les usagers internes : forfait
  (session, semaine) demandé au pont (`/claude-chat/usage`, 8 s au plus), et
  total de la conversation. ↻ relit le forfait. L'étiquette d'un tour survit
  au rechargement.
- **Api mobile 9** : `totals` dans `/messages`, `/usage`, et l'archivage du
  téléphone daté et nommé.
- Corrigé : un appel du panneau avec envoi automatique (`bf-claude-chat-open`)
  ne partait jamais et perdait sa consigne sur une fiche sans conversation ;
  ouvrir, renommer ou archiver la conversation d'un autre levait une erreur
  d'accès au lieu de « introuvable ».

## 18.0.1.34.0 - 2026-10-03

### Ce qui reste à lire

- Chaque conversation retient le dernier message que la personne a vu
  (`seen_message_id`). Elle est « à lire » quand Gen a écrit après lui.
- Api mobile 8 : `unread` sur chaque conversation de `/sessions`, et `/seen`,
  que l'app appelle quand la conversation est à l'écran. Lire `/messages` ne
  vaut pas lecture : l'app le relit en fin de tour même quand on est parti.
- Au bureau, ouvrir une conversation la rend lue jusqu'au dernier message fini,
  et un tour suivi à l'écran jusqu'au bout aussi (`/claude-chat/seen`).
- La montée marque tout l'existant comme lu : sans cela, chaque conversation
  où Gen a déjà répondu passerait en gras.
- La main « t'attend » disparaît de la liste ; une conversation que Gen juge
  terminée porte 📥, au bureau comme au téléphone.

## 18.0.1.33.0 - 2026-10-02

### Envoyer vers Gen depuis un autre module

- Route `/claude-chat/send-to-gen` : un modèle et jusqu'à dix fiches. Chaque
  fiche reçoit sa conversation rattachée, et la consigne de départ part en tour
  d'arrière-plan, exactement comme « Envoyer à Gen » du téléphone. Une fiche
  qui a déjà une conversation active de la personne est rendue telle quelle,
  sans seconde consigne. L'accès est vérifié sous l'appelant, fiche par fiche.
  Rien n'est créé quand le pont est absent (`unavailable`), et l'échec d'une
  fiche ne fait pas perdre le résultat des autres.
- `launch_background_turn()` sort de `mobile_api.ask` : le téléphone et le
  bureau partagent le même lancement.
- `claude.chat.session._send_to_gen_max()` donne le plafond et sert de sonde de
  capacité aux modules qui ne dépendent pas de celui-ci (la boîte de
  `bf_email_management`).
- « Ouvrir » après l'envoi passe la conversation en paramètre de l'action
  (`gen_session`), sans recharger la page.

## 18.0.1.32.0 - 2026-09-30

### Le chemin sans flux

- Avec « Stream responses » éteint (`/claude-chat/send`), un tour met à jour la
  dernière activité comme les autres : une conversation tenue ainsi ne passe
  plus à « dort » au bout de deux jours, et la liste la remonte.
- Une réponse réduite à la balise de fermeture ne s'affiche plus jamais.

## 18.0.1.31.0 - 2026-09-30

### Correctifs de la relecture adverse

- La notification du jour part au plus une fois par jour et par personne (jour
  local), même inscrite à plusieurs courriels quotidiens
  (`res.users.gen_closure_push_date`).
- Une conversation archivée à laquelle on reparle revient dans la liste, au
  bureau comme au téléphone, plutôt que de recevoir des tours invisibles.
- La page Gen ne reste plus pointée sur une conversation introuvable (lien vers
  la conversation d'un autre).

## 18.0.1.30.0 - 2026-09-30

### La notification du jour et le lien du courriel

- `_closure_counts(user)` compte ce qui attend la personne (à fermer, t'attend,
  relancées) et `_push_closure_summary(user)` l'envoie au téléphone par
  UnifiedPush, type `genfox_follow`, seulement s'il y a quelque chose. Une appli
  qui ne connaît pas ce type l'ignore.
- `?gen_session=<id>` dans l'adresse de la page Gen ouvre cette conversation
  (liens du courriel quotidien). Le serveur refuse la conversation d'un autre.

## 18.0.1.29.0 - 2026-09-30

### Chaque conversation vise sa fermeture, comme un billet

- **En fin de tour, Gen juge où en est la conversation** : travail restant,
  t'attend, idéation, terminée. La consigne part au message du tour, et Gen
  répond par une balise cachée, retirée du flux avant l'écran et avant la base
  (`closure.py`). Un chantier n'est « terminé » qu'en production et vérifié ;
  jamais pendant l'idéation.
- **« Tout semble fait. Archiver la conversation ? »** sous la conversation,
  avec « Pas encore ». Archiver garde cinq secondes pour annuler.
- **Rattacher à une tâche** : une conversation sans fiche peut recevoir, une
  seule fois, la proposition de la tâche que Gen a nommée, si la personne peut
  la lire.
- **La passe de nuit** relance, une fois par période d'inactivité, ce qui dort
  depuis deux jours : un message dans la conversation et une note interne
  silencieuse, signée OdooBot, sur la fiche rattachée (seulement si la personne
  pourrait y poster). Une conversation jamais jugée passe à « dort ». **Rien
  n'est jamais archivé sans un clic.**
- **Filtre « À suivre »** et icône d'état dans la liste, au plein écran comme au
  panneau latéral.
- Les champs de fermeture sont réservés au serveur, et une conversation ne
  change plus de propriétaire : la règle d'accès d'Odoo ne vérifie l'écriture
  qu'avant d'écrire.
- Les listes se trient sur le dernier mouvement (`list_date`), pas sur
  `write_date`.
- **api mobile 7** : `closure_state`, `closure_reason` et `link_task` sur
  chaque conversation et dans `/messages`, `followup` sur un message de
  relance, `/sessions?follow=1`, `/closure-answer` et `/link-answer`.
- Réglage « Les conversations visent leur fermeture », éteint d'office.

## 18.0.1.28.0 - 2026-09-26

### L'élément associé en pastille, avec un lien

- Au plein écran, l'élément associé s'affiche dans une pastille bleue à droite
  de la date ; au panneau latéral, sous le titre. Le titre reste en tête, et
  l'interrupteur Titres | Éléments et la bascule par ligne restent là.
- La pastille ouvre la fiche sans ouvrir la conversation. Ctrl, Maj ou le clic
  du milieu l'ouvrent dans un autre onglet.
- Même règle que la liste : pas de pastille sans élément, ni pour un élément
  supprimé ou que l'usager ne peut pas lire.

## 18.0.1.27.0 - 2026-09-26

### Titre ou élément associé dans la liste des conversations

- **Interrupteur Titres | Éléments** en tête de la liste, au plein écran comme
  au panneau latéral. En mode Éléments, une conversation ouverte sur une fiche
  montre « Type · Nom » (« Tâche · Rénover la salle d'attente ») ; sans fiche,
  elle garde son titre, en grisé.
- **Bascule par ligne** : une icône montre l'autre libellé d'une seule ligne,
  le temps de l'écran. L'interrupteur global remet toutes les lignes à zéro.
- **Le choix est mémorisé sur l'usager** (`res.users.gen_list_mode`), donc
  partagé par le web et le mobile : `POST /claude-chat/list-mode` au bureau,
  `POST /list-mode` au téléphone, et `list_mode` dans la réponse des deux listes.
- **Lu avec les droits de l'usager** : un élément supprimé, un modèle absent ou
  une fiche qu'il ne peut pas lire donnent le titre, sans rien signaler.
- **api mobile 6** : `res_label` sur chaque ligne de `/sessions`.

## 18.0.1.26.0 - 2026-09-25

### Chercher, nommer et ouvrir une conversation depuis le téléphone

- **Recherche** : `/sessions?q=` (mobile) et `query` sur `/claude-chat/sessions`
  cherchent chaque mot dans le titre ou dans un message visible.
- **Nom donné à la main** : `/rename-session` au téléphone, et le renommage
  du bureau, marquent la conversation ; plus aucun titrage ne la réécrit.
- **Le nom de la fiche** : une conversation ouverte sur une fiche avec la
  consigne de départ porte le nom de la fiche, et non plus « Mets-moi en
  contexte… ».
- **Renommage périodique** : chaque jour, une conversation humaine touchée
  dans la semaine et grandie de trois échanges depuis son dernier titre est
  renommée d'après sa première et sa dernière question.
- **Envoyer à Gen** : `/ask` accepte `context` (modèle, identifiant), contrôlé
  comme au bureau, et `brief` pour la même consigne de départ ; la fiche
  accompagne chaque tour suivant de la conversation.

## 18.0.1.25.0 - 2026-09-24

### Un plafond pour les écrans qui suivent un tour en direct

- Chaque écran qui suit un tour en direct (`/claude-chat/stream`,
  `/claude-chat/attach`) tient un worker HTTP jusqu'à la fin du tour. Six écrans
  ouverts en même temps pouvaient prendre tous les workers et laisser Odoo muet.
- Les flux de Gen n'ont plus droit qu'à la moitié des workers HTTP, ou au nombre
  fixé par `bf_claude_chat.max_live_viewers`. Un écran refusé ne perd rien : il
  revient par `/claude-chat/attach`, et le tour continue sans lui.
- Le compte se tient par des verrous `flock`, un par place : le noyau libère la
  place d'un worker tué ou recyclé.

## 18.0.1.24.0 - 2026-09-21

### Glisser une question pendant que Gen travaille

- Une question posée pendant un tour part dans ce tour au lieu d'être refusée.
  Gen la lit à sa prochaine pause ; la bulle reste « en file » jusqu'à ce que le
  pont confirme la lecture. S'il a fini d'écrire avant, la question revient dans
  la saisie.
- Le travail d'un sous-agent s'affiche sous l'étape de délégation en cours, au
  lieu du seul mot « Agent ».

## 18.0.1.23.0 - 2026-09-15

### Au téléphone : plusieurs conversations à la fois, et un bouton Arrêter

Symbifox Mobile ne laissait poser qu'une question à la fois, toutes
conversations confondues, et rien n'arrêtait Gen une fois parti. L'app porte
l'essentiel du correctif ; la surface mobile gagne ce qu'il lui faut (api 4) :

- **`POST /stop`** : le même geste que `/claude-chat/stop` au bureau. Le tour
  s'enregistre avec ce qu'il avait écrit, sans reprise automatique et sans
  compter comme un échec de la conversation.
- **`busy` et `turn_id` par conversation** dans `/sessions` : la liste dit
  lesquelles travaillent encore.
- **Un tour à la fois par conversation**, comme au bureau depuis 18.0.1.22.0 :
  `/ask` rend `409 busy` avec le tour en cours au lieu de lancer un second CLI
  sur la même conversation. Rien n'est écrit. Les autres conversations restent
  ouvertes.
- **`end_reason`** dans `/turn` et `/messages`, pour qu'un tour arrêté ne se
  peigne pas comme une panne.
## 18.0.1.22.1 - 2026-09-15

### Les champs d'un tour ne s'écrivent plus que côté serveur

Une relecture adverse de la 18.0.1.22.0 a trouvé qu'un employé pouvait, par
RPC, créer ou remettre « en cours » l'un de ses propres messages avec une clé
de tour choisie : `readonly` ne garde que l'écran. Le cron ou un écran qui
revenait reprenait alors ce tour en superutilisateur, sans identité, sur le
locataire par défaut du pont.

- `state`, `turn_key`, `client_token`, `runner_heartbeat`,
  `auto_continue_count`, `prefix_len`, `stop_requested`, `turn_payload` et
  `end_reason` ne s'écrivent plus hors `sudo` ; `turn_key` ne se lit plus hors
  administration.
- Le fil refuse et clôt un tour dont la charge ne nomme pas le propriétaire de
  la conversation et un locataire.
- La trame `turn` du pont, qui porte la clé, n'est plus relayée à l'écran.
- Le fil garde son signe de vie pendant qu'il attend le pont, et ne relance une
  reprise que s'il détient encore la clé du tour : deux fils ne peuvent plus
  envoyer la consigne de reprise en même temps.
- La charge du tour (adresse, résumé de persona, consignes) est effacée à
  l'enregistrement. `/claude-chat/attach` respecte l'activation de Gen et une
  limite de fréquence qui lui est propre.

## 18.0.1.22.0 - 2026-09-15

### Une réponse de Gen ne se perd plus en route

Au bureau, près d'une question sur trois restait sans réponse enregistrée
depuis la fin août. Le tour vivait aussi longtemps que la connexion du
navigateur : un rechargement de page, un délai de proxy ou un redémarrage
d'Odoo coupait le flux, l'écran écrivait « (connexion interrompue) », et le
contrôleur, qui n'enregistrait la réponse qu'à la fin du flux, n'enregistrait
rien, même quand le pont l'avait produite.

Le bureau suit maintenant le modèle du téléphone :

- **Le serveur possède le tour.** Un fil d'exécution consomme le pont et écrit
  la réponse dans la base au fil de l'eau (`controllers/turns.py`). L'écran
  qui a posé la question n'en est que le premier spectateur : s'il part, le
  tour continue et s'enregistre.
- **L'écran se rattache.** Après une coupure, il revient au tour
  (`/claude-chat/attach`) et relit ce qui a déjà été écrit, sans rien
  relancer. Une page rechargée pendant un tour reprend là où il en est.
- **Une question à la fois par conversation.** Une question envoyée pendant
  qu'un tour tourne encore se rattache à ce tour au lieu de lancer un second
  CLI sur la même conversation, et la question revient dans la zone de saisie.
- **Les fins propres reprennent seules.** Délai dépassé, limite d'étapes,
  surcharge de l'API, tour perdu par le pont : Gen repart sur la même
  conversation, deux fois au plus (« Gen reprend là où il s'était arrêté »),
  avec une consigne qui lui interdit de refaire une action déjà faite. Jamais
  après le bouton Arrêter, ni sur une limite d'abonnement.
- **Un tour survit à un redémarrage d'Odoo.** Le pont le garde vivant une
  heure ; un cron (toutes les 2 minutes) ou le premier écran qui revient s'y
  rattache et l'enregistre. Un tour d'avant ce mécanisme resté « en cours »
  plus de 30 minutes est clos.
- **Le bouton Arrêter arrête vraiment** (`/claude-chat/stop`) : quitter le
  flux ne suffit plus. Le résumé automatique d'une fiche, lui, s'arrête encore
  quand on quitte la page.
- Le repli qui renvoyait la question par `/claude-chat/send` après une coupure
  avant le premier mot est retiré : il rejouait un tour entier.

Réglages sans écran : `bf_claude_chat.turn_wall_seconds` (plafond d'un tour
chez le pont, 1200 par défaut) et `bf_claude_chat.auto_continue_max`
(reprises automatiques, 2 par défaut, 0 pour les couper).

⚠️ Demande le pont du 2026-09-15 ou plus récent (`/chat-attach`,
`/chat-cancel`, `turn_key`). Avec un pont plus ancien, les tours marchent
comme avant, sans rattachement ni arrêt côté pont.

## 18.0.1.21.0 - 2026-09-14

### Pendant que Gen travaille, l'écran dit ce qu'il fait

Un tour de Gen dure 97 s en médiane au bureau, et pendant ce
temps la bulle affichait trois points, un compteur « 212 tokens » en anglais
qui repartait à 50 à chaque bloc de réflexion, et une pastille par outil :
12 par tour en médiane, dont 70 % disaient « Bash ».

La bulle porte maintenant une **ligne d'état** et un **chrono** : « Lecture de
la tâche · 42 s ». Quand un outil tourne, la ligne dit lequel, en français, et
reprend la description que Gen écrit pour sa commande dès que le pont la
relaie (« Compter les fiches encore ouvertes »). Quand Gen réfléchit sans
outil, elle tire une formule du renard (« Gen flaire la piste », « Gen fait le
guet »), puisque le flux du CLI ne livre pas le contenu de la réflexion. Les
pastilles sont repliées en un compteur « 13 étapes » qu'on déplie, et qui
rappelle la dernière étape pendant que Gen réfléchit.

Le fil mobile range la description de chaque outil dans `tool_log` (clé
`detail`), pour que l'app puisse l'afficher à son tour.

⚠️ Demande le pont du 2026-09-14 ou plus récent pour les descriptions
(événement `tool_detail`). Avec un pont plus ancien, la ligne d'état retombe
sur le libellé générique de chaque outil, sans rien casser.

## 18.0.1.20.0 - 2026-09-11

### La personnalité de Gen se règle dans Odoo, le reste non

La personnalité de Gen vivait dans un fichier d'invite par
locataire, sur l'hôte, modifiable seulement en shell : un admin client ne
pouvait ni tutoyer ni raccourcir son assistant. Paramètres › Gen porte
maintenant un champ **« Personnalité de Gen »** : le nom qu'il porte, tu ou
vous, la langue par défaut, la longueur, la façon dont il se présente. Le
contrôleur l'envoie au pont dans `context.identity`, avant les consignes, sur
le bureau comme au mobile. Le pont le rend en bloc `<identity>` et le dit pour
ce qu'il est : le ton, jamais les capacités. Ce que Gen peut faire (outils,
confirmation avant tout envoi, cloisonnement) reste dans l'invite du pont, hors
de portée d'une zone de texte. Plafond de 2 000 caractères, **refusé** à
l'enregistrement plutôt que coupé : le pont coupe à la même longueur, et une
coupe serait silencieuse.

### Le bloc de consignes ne se coupe plus au milieu d'une phrase

Le bloc composé partait tronqué à 4 000 caractères des deux côtés, contrôleur
et pont, sans que rien ne le dise. Blue Fox est à 3 029 avec 13 consignes ; la
quatorzième aurait été coupée en plein mot. Le bloc est maintenant ajusté sur
une **frontière de consigne** (les dernières dans l'ordre des séquences
restent dehors), la coupe est journalisée, et chaque fiche affiche **« Place
occupée »** : la taille du bloc pour son public, elle comprise, contre le
plafond. Écrire une consigne qui ferait déborder le bloc lève un avertissement
dans le formulaire ; le contrôle de cohérence ouvre sur la jauge du bloc
global.

Douze tests neufs, dont un qui vérifie que la jauge compte le brouillon en
cours et ne compte pas deux fois la consigne qu'on modifie.

## 18.0.1.19.2 - 2026-09-11

### Trois choses que l'écran disait de travers

**2800 %.** La colonne d'utilisation portait `widget="percentage"`, qui
**multiplie par cent** : le serveur rend déjà des pourcentages, donc 28 se
lisait 2800 % et 7 se lisait 700 %. Le widget est retiré ; l'unité est dans le
libellé du champ.

**La bascule affichée un jour trop tard.** Les dates étaient justes en base
(13:00 et 07:00 UTC) mais un `Datetime` se rend toujours dans le fuseau de la
fiche d'usager, et une fiche réglée à `Pacific/Auckland` le montre bien. La bascule du **vendredi 03:00 heure de Montréal**
s'affichait donc « vendredi 19:00 », soit l'inverse de ce que la mesure veut
dire. Un champ `bascule_montreal` la rend en clair dans le fuseau de référence,
quel que soit le lecteur ; l'horodatage brut reste disponible en colonne
optionnelle. Quatre tests le vérifient sous Auckland, Toronto, UTC et sans
fuseau, et un cinquième sur une date de janvier pour que l'heure avancée ne soit
pas écrite en dur.

**« Dans les clous ».** Il a fallu demander ce que ça voulait dire, ce qui était la
réponse. L'état se lit maintenant « Sous les seuils », et « Rien à dire » est
devenu « Sans relevé utilisable », le même mot que le filtre de recherche. Les
clés techniques n'ont pas bougé.


## 18.0.1.19.1 - 2026-09-11

### Les seuils vivent au compte, donc la sonde doit pouvoir les lire

`seuils_du_compte(config_dir)` rend les quatre seuils d'un compte, en sudo comme
`enregistrer_releve`.

La sonde tourne sous l'identité du robot (« Gen », uid 1021 sur BF), qui n'est
**pas** administrateur : les écrans restent réservés aux admins, c'est la
demande. Elle ne peut donc rien lire de `claude.account`, alors qu'elle a besoin
des seuils pour juger. Sans cette méthode, ils vivraient en double, dans la ligne
de cron **et** dans la fiche, et les deux dériveraient sans que personne le voie.
La règle de jugement reste dans la sonde ; seuls les nombres viennent d'ici.

Un compte inconnu rend un dictionnaire **vide** et non une erreur : à la sonde de
retomber sur ses valeurs par défaut plutôt que de se taire. Un compte **archivé**
rend quand même ses seuils, parce qu'archivé veut dire « plus à l'écran », pas
« plus mesuré ».


## 18.0.1.19.0 - 2026-09-11

### Quel compte a payé, et ce qu'il lui reste

Le registre disait **quelle fonction** avait dépensé (`origin`, depuis la
18.0.1.17.0), jamais **quel compte** avait payé. C'est une dimension qui ne se
déduit d'aucune ligne existante : un locataire peut tirer sur l'abonnement de
Blue Fox, un autre sur le sien.

`claude.account` porte donc le compte, son forfait, ses seuils et l'état de sa
dernière lecture. `claude.chat.session` gagne `account_id`, et
`claude.chat.message` en garde une copie stockée, comme il le fait déjà pour
l'usager et le modèle. `journaliser_passe` accepte un `compte` facultatif : un
appelant qui ne le sait pas laisse le fil non attribué, ce qui est une réponse
honnête et pas une perte.

**Deux tables plutôt qu'une, et ce n'est pas de la décoration.** Les fenêtres
(session de 5 h, semaine, semaine Opus) vivent dans `claude.account.window`, une
ligne par fenêtre **réellement mesurée**. Dans un modèle à colonnes, une fenêtre
absente du relevé vaudrait `0.0` en base, et un tableau de bord la lirait « rien
consommé » au lieu de « non mesuré » : exactement l'erreur déjà payée sur le
registre, où des lignes rendues à zéro se lisaient « gratuit ». Le vrai relevé
rend d'ailleurs ses fenêtres inactives à `None`, pas absentes, ce qui aurait
rempli la table de faux zéros.

**Admins seulement.** Ce que ces écrans montrent, c'est ce qu'un abonnement a
encore sous le pied : ça ne regarde pas les usagers, et sur un locataire client
ça regarde encore moins le client. Un test vérifie aussi que fermer le compte ne
ferme pas le clavardage, puisque `claude.chat.message.account_id` est un champ
related que tout le monde lit.

La mesure, elle, ne peut pas vivre ici : les identifiants et les transcripts sont
sur l'hôte, et les comptes sont partagés par des conteneurs et des crons qui ne
touchent jamais Odoo. `scripts/check_claude_token_budget.py` relève et verse par
`enregistrer_releve`, jamais bloquant, comme `journaliser_passe`.

### Trois pièges fermés en chemin

**`fields.Datetime.to_datetime` ne lit pas l'ISO 8601 du relevé.** Elle attend le
format serveur (« AAAA-MM-JJ hh:mm:ss ») et rend `False` sur un « T » avec
fuseau, ce que le relevé rend toujours. L'erreur ne se voyait nulle part : elle
vidait seulement toutes les dates de bascule, et avec elles la moitié « solde
dormant » de la mesure. Deux tests sont tombés là-dessus avant la correction.

**Un `Float` Odoo ne sait pas valoir « inconnu ».** `heures_restantes` rend 0.0
quand la remise à zéro manque, et 0.0 passe sous n'importe quel préavis : le
jugement aurait crié « solde dormant » sur toute fenêtre sans date. La garde
porte donc sur `resets_at`.

**Un calculé non stocké se cherche avec `search=`, ou il rend tout.** L'état d'un
compte dépend de l'heure (la bascule approche, ou pas), donc il ne peut pas être
stocké sans vieillir en silence. Sans méthode de recherche, un filtre posé
dessus aurait rendu TOUTE la table en ayant l'air de filtrer.

### Ce qui n'est pas fait

Le relevé porte un `seven_day_breakdown` qui dit ce qui mange la semaine (Claude
Code, clavardage, cowork, autre) et un tableau `limits[]` avec des fenêtres par
modèle. Rien de tout ça n'est ingéré : c'est une autre table et une autre
décision.

### Fichiers

| Fichier | Changement |
|---|---|
| `models/claude_account.py` | nouveau : `claude.account` et `claude.account.window` |
| `models/claude_chat_session.py` | `account_id` |
| `models/claude_chat_message.py` | `account_id` related stocké, `compte` sur `journaliser_passe` |
| `views/account_views.xml` | nouveau : liste, formulaire, recherche, menu admin |
| `security/ir.model.access.csv` | deux lignes, `base.group_system` seulement |
| `tests/test_comptes.py` | nouveau : 31 tests, dont le relevé réel du 2026-09-11 |


## 18.0.1.18.0 - 2026-09-06

### Gen follows the dark theme instead of fighting it

Gen painted its own surfaces with hard-coded light colours -- `#f8f9fa` for the
page, `white` for the sidebar and the side panel, `#fafafa` for the headers,
`#f4f4f5` for code blocks. None of them is a Bootstrap `.card` or an Odoo view,
so **nothing in `bf_dark_mode` ever repainted them**: with dark mode on, the
whole of Gen stayed light inside a dark client.

The text was worse than the background. `bf_dark_mode` forces `p`, `h1..h6`,
`strong` and `.text-muted` client-wide, so an answer's own prose was written in
the dark theme's pale greys **on Gen's light bubble**:

| element (dark mode, before)  | foreground | background | contrast |
|------------------------------|-----------|------------|----------|
| paragraph of an answer       | `#d1d5d8` | `#eef8fd`  | **1.37:1** |
| bold / heading of an answer  | `#e8eaec` | `#eef8fd`  | **1.12:1** |
| conversation date            | `#8e9496` | `#ffffff`  | 3.08:1   |
| empty state of the panel     | `#8e9496` | `#f8f9fa`  | 2.92:1   |

Every surface colour now goes through a `--bf-gen-*` custom property, declared
on `:root` with **exactly** the previous values and redeclared in one block
under `body.bf_dark_mode`. Once the surface is dark, the theme's pale text is
correct rather than wrong -- so the fix is a repaint, not a pile of overrides.

Three things needed more than a token:

- **The text colour goes on the surface.** Gen renders inside
  `.o_action_manager`, not `.o_content`, so the only rule that lightens
  inherited text never reaches it and `<body>` stays at `#495057` even in dark
  mode. `.bf-chat-container` and `.bf-side-panel` now set `color` themselves.
- **The brand accent is never foreground text on dark.** `#29ABE2` on `#2E3132`
  is ~3.4:1. Links, context badges, tool chips and avatars use a lightened
  accent (`color-mix(brand 45%, white)`, 6.6:1 to 11:1 across Gen's surfaces);
  the raw accent stays for fills, borders and focus rings.
- **The theme's muted grey is too dark for Gen.** `#8e9496` gives 3.27:1 on the
  raised surface, and conversation dates are 0.75 rem. Inside Gen only, muted
  text is `#b0b6b8` (4.9:1 or better everywhere).

No manifest dependency was added: the `body.bf_dark_mode` selector simply never
matches on a tenant without the theme module.

Light mode is untouched -- the same page, captured before and after the change,
is byte-for-byte identical.

## Bridge fix - 2026-08-30 (outside the module version)

### Utterances no longer weld together, and narration is no longer thrown away

Fixed in the bridge service (`_chat_stream_gen`). No module file changed: the
correction travels in the SSE stream, so the side panel, the full-screen page
and the mobile app all benefit without a line of JS. Recorded here because Gen's
visible behaviour changes.

A turn where the assistant announces what it will do, calls a tool, then
comments on the result produces **several text blocks**. Two opposite defects
were hiding each other:

- **In the stream**, the CLI puts no separator between two blocks, so the
  utterances welded together: `...the record.Here is what I found`.
- **At storage time**, the `result` field of the final event carries only the
  **last** block. All the narration before the tool calls was thrown away and
  replaced on screen what the user had just watched stream by.

Neither view was complete, and the difference between the two read as a display
glitch.

A paragraph break is now inserted when a text block opens after another one, and
the accumulated text is preferred over `result` only when it **ends with**
`result`, meaning it is a strict superset. Otherwise `result` wins: no blind
substitution.

⚠️ The `usage` block of the `result` event carries the FULL turn. Accounting
from `usage` is correct; accounting from the text of `result` is not.

## v18.0.1.17.1 - 2026-08-30

### The ledger finally counts every pass, not just the chat

Since 2026-08-09 every chat turn records what it consumed: input and output
tokens, cached context, re-read context, API-equivalent cost and duration. What
the ledger did not say is that eight other features spend through the same
bridge without recording anything: meeting refinement, agenda refinement,
meeting review, the editorial workshop, process mapping, invoice and card OCR,
contact enrichment, title generation. Those are the longest passes, and the
ledger read as though the assistant were only ever used for chatting.

The bridge already computed their consumption and threw it away. This version
opens the entry point through which it records it:
`claude.chat.message.journaliser_passe(...)`.

**The Origin field (`origin`) changes meaning.** It used to say where the
conversation was held, web or mobile, which has meant nothing since mobile
parity in 18.0.1.11.0: both go through the same `/chat-stream`. It now says
**which feature did the spending**. That is the dimension needed to answer the
real question: not how many tokens, but what they bought.

**One thread per record worked on**, not one giant thread per feature. Refining
meeting 341 gets its own, meeting 342 gets its own. It costs the same number of
rows and keeps `res_model` / `res_id`, so attaching a pass to a project or a
task stays possible later. A single thread per feature would have made that
impossible without a data migration.

### The transport moved out to `bf_ai_bridge`

The hand-written HTTP frame over the Unix socket no longer lives here. It moved
to the bare leaf module `bf_ai_bridge` (LGPL-3, `base` as its only dependency),
which now also carries the single system parameter for the socket path,
`bf_ai_bridge.socket`. The old keys `bf_claude_chat.bridge_socket` and
`bf_meeting.bridge_socket` are removed by the 18.0.1.16.0 migration.

⚠️ On a tenant where Gen is **not** installed, that migration never runs: remove
the old key by hand after the switch.


## v18.0.1.15.4 - 2026-08-30

### The assistant is now called Gen

The public name goes from "GenFox" to "Gen". A first name is easier to
remember, reads the same in French and English, and steps out of an already
crowded "fox" family (Blue Fox, Symbifox, `bf_`).

What changes: the module name, the menu, the systray button, the panel header,
the Settings page, the input placeholder, the fr_CA translations - everything a
user reads.

What deliberately does not change: the technical name stays `bf_claude_chat`,
along with every identifier (`genfox_*`, `action_genfox_*`), the notification
channels and the source comments. **GenFox remains the internal code name; Gen
is the public one.** No column added, no migration.

## v18.0.1.13.0 - 2026-08-16

Consolidated release covering everything since v18.0.1.5.2.

### Live streaming

Answers now stream token by token over Server-Sent Events (`/claude-chat/stream`,
`type="http"`, CSRF replaced by a required `X-Claude-Stream: 1` header), with tool
activity and thinking progress shown as they happen. A timeout keeps the partial
answer instead of returning nothing. Streaming can be switched off in Settings,
and the client falls back to the buffered `/claude-chat/send`. A session whose
streamed turns keep failing is forked rather than resumed on the next message.

### Mobile API

`/bf_claude_chat/mobile/v1/*` serves the companion mobile app, with the same
tools and the same session as the desktop, so a conversation started on the phone
carries on at the desk. A turn is asynchronous: `/ask` returns a `turn_id`, a
worker thread consumes the bridge stream and writes progress into the message,
and the app polls `/turn`. Authentication is a device bearer token borrowed from
`bf_sms_archive` or `bf_email_management`; without either module the routes
answer 401.

### Steering instructions

New `claude.chat.instruction` model: short directives composed into the system
prompt, global or scoped to one model, shared or private, with a coherence check
that reports near-duplicates and contradictions.

### Proactive brief

Opening the panel on a record with no conversation yet asks for a situation
report and next actions, stored as an internal message the panel never renders.

### Admin cockpit and usage counters

Sessions, token counts and API-equivalent cost per turn, in list, pivot and graph
views, restricted to `base.group_system`.

### Security

- The page context is access-checked before it reaches the bridge: the caller's
  ACL, record rules and multi-company are enforced on the (model, res_id) pair,
  so a crafted context cannot have a record summarised that the caller may not
  read.
- Headers sent to the bridge refuse CR/LF, since the HTTP request is built by
  hand; covered by tests.
- The mobile controller refuses a device whose user has been archived.
- `/ping` no longer discloses the installed version to an unauthenticated caller.
- The Anthropic API key stays encrypted at rest (Fernet, key from the environment
  or `odoo.conf`, never the database).

## v18.0.1.4.1 - 2026-03-20

### Fixing the overlay hidden behind the chatter (portal pattern)

**The problem**: the GenFox side panel displayed behind Odoo's chatter bar
("Send message", "Log note", "Activities") and the form statusbar. Despite a
`z-index: 2147483647` on the overlay, it was confined to the navbar's stacking
context (`position: fixed` plus a z-index creates an isolated CSS stacking
context).

The previous approach (raising `.o_main_navbar`'s z-index to 2147483646 through
`:has()`) did not address the underlying problem: a `position: fixed` descendant
cannot escape its ancestor's stacking context.

**The solution**: an OWL portal pattern that moves the overlay's DOM node to
`document.body` after every render, and restores it before every patch for
compatibility with OWL's virtual DOM.

- `onMounted` / `onPatched`: moves `.bf-panel-overlay` to `<body>`, inserting a
  `Comment` node (`<!-- bf-overlay-anchor -->`) as a placeholder
- `onWillPatch` / `onWillUnmount`: restores the overlay to its original position
  so the OWL diff works correctly
- Removal of the `.o_main_navbar:has(.bf-panel-overlay) { z-index: 2147483646 }`
  CSS hack

The overlay now participates in the root stacking context, guaranteeing it
displays above every Odoo element with no dependency whatsoever on Odoo's
internal CSS structure.

See the README's "Technical note: the overlay portal pattern" section for the
details.

### Files changed

| File | Changes |
|------|---------|
| `static/src/js/claude_systray.js` | OWL hook imports (onMounted, onPatched, onWillPatch, onWillUnmount), portal pattern added, overlay t-ref |
| `static/src/xml/claude_chat.xml` | `t-ref="panelOverlay"` added on `.bf-panel-overlay` |
| `static/src/scss/claude_chat.scss` | Navbar z-index hack removed, comment updated |
| `README.md` | "Overlay portal pattern" technical section plus an updated panel description |

---

## v18.0.1.4.0 - 2026-03-18

### Sessions filtered by the current record

**The problem**: clicking GenFox in the systray showed EVERY conversation.
What you want is only the ones tied to the current record (the one you are
looking at).

**The solution**:
- Added `res_model` (Char, indexed) and `res_id` (Integer, indexed) to the
  `claude.chat.session` model
- A DB migration (`pre-migrate.py`): columns plus a composite index
- The context is stored when a session is created (the Odoo record's model plus
  res_id)
- `list_sessions` filters on `res_model`/`res_id` (backward-compatible: with no
  params, everything)
- The systray reloads the sessions on each opening (the page context can change)
- Post-send refresh with the same filter
- Empty state: "No chats for this record" when the filter is active and there
  are 0 results
- The full-screen page is unchanged (it shows every conversation)

### Fixing timeouts on complex requests

**The problem**: complex requests (a 95+ item matrix, NC cross-referencing,
multi-tool) exceeded the time limits.

**Causes and fixes**:
1. The `max_turns` fallback in the controller was 10 (versus 25 in the bridge) — **fixed to 25**
2. `CLAUDE_TIMEOUT` was 300 s — **raised to 600 s** (bridge) / 660 s (controller, a 60 s socket buffer)
3. The MCP per-tool timeout was 30 s — **raised to 120 s** (bf and pme configs)
4. There was no XML-RPC timeout — **added `TimeoutTransport` (60 s)** in `clients/odoo_client.py`
5. The default NC timeout was 15 s — **raised to 30 s** in `clients/nextcloud_client.py`

### Fixing HTML rendering in share_to_task

**The problem**: HTML tags displayed as plain text in the Odoo chatter when
sharing.

**The solution**: added `body_is_html=True` to `task.message_post()`
(share_to_task).

### Better HTML detection in the bridge

**The problem**: `_has_html()` only detected block tags, missing the abundant
inline HTML.

**The solution**: broadened detection — block tags OR (more than 2 occurrences
of `<` plus at least one HTML tag).

### Files changed

| File | Changes |
|------|---------|
| `__manifest__.py` | Version 18.0.1.3.0 -> 18.0.1.4.0 |
| `models/claude_chat_session.py` | res_model + res_id added |
| `models/res_config_settings.py` | Default timeout 300 -> 660 |
| `controllers/main.py` | Context storage, filtered sessions, max_turns fix, share HTML fix, timeout |
| `static/src/js/claude_systray.js` | Session filtering, reload on each opening, context empty state |
| `static/src/xml/claude_chat.xml` | "No chats for this record" empty state |
| `migrations/18.0.1.4.0/pre-migrate.py` | New: columns plus index |
| `bridge/server.py` | TIMEOUT 600, broader _has_html() |
| `bridge/claude-chatbot-bridge.service` | CLAUDE_TIMEOUT=600 |
| `bridge/mcp_config_bf.json` | timeout 120 |
| `bridge/mcp_config_pme.json` | timeout 120 |
| `clients/odoo_client.py` | TimeoutTransport (60 s) |
| `clients/nextcloud_client.py` | timeout 30 s |

---

## v18.0.1.3.0 - 2026-03-05

### A side panel (replacing the dropdown)

**The problem**: the systray widget used Odoo's `<Dropdown>` component, which
opened a small 480 px popup. Too small for comfortable use, and the dropdown
closed at the slightest click outside it.

**The solution**: a complete replacement by a fixed side panel sliding in from
the right.

- Width: 50% of the viewport (min 420 px, max 800 px), height 100vh
- A semi-transparent overlay (rgba 0,0,0,0.15) behind the panel
- Closed by: the Escape key, a click on the overlay, the X button
- A `translateX` CSS animation for the slide-in (0.2 s ease-out)
- The dependency on Odoo's `Dropdown` component removed
- OWL `useEffect` imported to manage the Escape listener

### Fixing the z-index

**The problem**: Odoo's chatter bar ("Send message", "Log note", "Activities")
positioned itself over the GenFox panel, blocking the view.

**The solution**: the z-index raised to 100000 (versus ~1060 for Odoo's highest
elements).

### Better context capture

**The problem**: `router.current` does not always return `model` and `resId` in
Odoo 18, depending on the view type and the navigation. The page context was
therefore not always detected, and the context badge did not appear.

**The solution**: 3 cascading strategies for capturing the context:

1. `router.current` — the `model`, `resModel`, `resId`, `res_id`, `id` properties
2. Parsing the URL hash through `URLSearchParams(window.location.hash)`
3. `actionService.currentController.action.res_model` through Odoo's action service

The display_name is taken from (in order of precedence):
1. `.o_breadcrumb .active`
2. `.o_control_panel .breadcrumb-item.active`
3. `document.title` (minus " - Odoo")

The context is now re-captured every time the panel opens AND on every "New
Chat".

### "Pretty" context names

**The problem**: the context badge showed the raw model name (`project.task`) or
just the display_name, with no clear indication of the record type.

**The solution**: a `MODEL_LABELS` mapping for the common models:

| Model | Label |
|-------|-------|
| project.task | Tache |
| project.project | Projet |
| helpdesk.ticket | Ticket |
| res.partner | Contact |
| account.move | Facture |
| sale.order | Commande |
| crm.lead | Opportunite |
| knowledge.article | Article |

The badge now shows: "Tache #1234 - The task's name"

### The URL in the bridge context

**The problem**: the page's full URL was not passed to the bridge, which limited
Claude's ability to reference the exact page.

**The solution**:
- The JS captures `window.location.href` and includes it in the context payload
- The Odoo controller passes `url` (max 500 chars) to the bridge
- The bridge includes `url:` in the dynamic prompt's `<page-context>` tags
- A relaxed condition: the context is passed when `model` OR `displayName` is
  available (previously only `model` was required)

### Files changed

| File | Changes |
|------|---------|
| `static/src/js/claude_systray.js` | Rewritten: side panel, multi-strategy context capture, MODEL_LABELS, useEffect |
| `static/src/xml/claude_chat.xml` | Systray template rewritten: side panel instead of Dropdown |
| `static/src/scss/claude_chat.scss` | Side panel styles (overlay, animation, z-index 100000), systray classes replaced |
| `controllers/main.py` | `url` field added to the bridge context |
| `__manifest__.py` | Version bump 18.0.1.2.0 -> 18.0.1.3.0 |
