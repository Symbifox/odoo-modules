# Symbifox Tokens OTP

Un gestionnaire de codes à usage unique (TOTP et HOTP) rattaché à Odoo, **dont le
serveur ne détient aucune graine lisible**.

## Le principe, en une phrase

Un code TOTP exige sa graine en clair au moment où on le produit : qui produit,
détient. Ce module fait donc en sorte que ce moment **n'arrive jamais sur le
serveur**.

* La graine est chiffrée **dans le navigateur** (AES-GCM 256), avec une clé
  dérivée par PBKDF2-SHA256 (600 000 itérations) d'une phrase de passe qui n'est
  jamais envoyée.
* Odoo ne garde que le chiffré, son vecteur, le sel, le nombre d'itérations et un
  témoin, un texte connu chiffré, qui permet de dire « mauvaise phrase » sans
  rien savoir de la bonne.
* **Aucun condensat de la phrase n'est stocké** : il donnerait à qui lit la base
  un meilleur point de départ hors ligne que le chiffré lui-même.
* Les codes se calculent dans la page, conformément aux RFC 4226 et 6238.

> ⚠️ **Phrase de passe perdue, tokens perdus** si rien d'autre n'a été prévu.
> C'est le prix de ne pas les détenir. Notez votre phrase ailleurs avant de
> créer votre coffre, et posez un **code de relève** (plus bas) : c'est
> exactement ce à quoi il sert.

## Ce que le module fait

* Coffre personnel, ouvert par phrase de passe ou par **clé d'accès**
  (WebAuthn, extension PRF : Touch ID, Windows Hello, clé matérielle), refermé
  seul après cinq minutes sans activité
* Tokens TOTP et HOTP, SHA-1 / SHA-256 / SHA-512, 6 à 8 chiffres
* Rattachement à un **client** et à un **projet** ; sans étiquette de
  regroupement, le client sert de regroupement, et à défaut l'**émetteur**
  quand il porte plus d'un token
* Icône de marque pour **plusieurs centaines de services**, **embarquée** dans
  le module : aucune favicon n'est récupérée, parce que la requête révélerait
  au service, et à qui regarde le réseau, la liste des comptes protégés. Ce
  qui n'est pas reconnu garde une pastille de couleur calculée du nom.
  Voir `THIRD_PARTY.md`
* Favoris épinglés en tête, tri par dernière utilisation, recherche au clavier
* Ajout par adresse `otpauth://` ou à la main
* **Import** d'un export Symbifox, d'un export **Google Authenticator**
  (`otpauth-migration://`, le contenu de son code QR) ou d'un export du
  gestionnaire OTP de Nextcloud, chiffré ou non. La provenance est reconnue au
  contenu, sans rien choisir, et le déchiffrement se fait toujours dans la page
* **Export chiffré** du coffre, sous une phrase distincte de celle du coffre
* **Codes de relève** : une seconde porte, rangée hors ligne
* **Archive**, qui n'est pas la corbeille : un token archivé sort de la liste
  de tous les jours, garde sa graine, produit encore ses codes depuis
  l'archive, et la recherche l'y retrouve
* **Regroupement proposé** : un assistant lit le domaine de l'adresse du
  compte, propose des paquets, et n'écrit que ce qu'on retient
* **Corbeille** : retirer un token est réversible, le détruire est un second geste
* **Inventaire** dans Odoo : liste, filtres, regroupements, et le compte des
  tokens sur la fiche du client et du projet

## Ce que le module ne fait pas

* Le **partage** de tokens entre personnes, qui demande un chiffrement par
  enveloppe (clé d'item emballée pour chaque destinataire)
* La lecture d'un **QR par la caméra** depuis le navigateur. L'application
  Android le fait ; ici, il faut coller le contenu du code

## L'archive, et pourquoi ce n'est pas la corbeille

Un coffre qui vit accumule des tokens dont on ne se sert plus, sans qu'aucun
d'eux mérite d'être détruit : un service qu'on n'ouvre que deux fois par an
reste un accès qu'on veut garder.

L'archive et la corbeille sont donc deux états distincts, et ils ne se
rattrapent pas pareil :

| | Archive | Corbeille |
|---|---|---|
| Ce que ça dit | « je m'en sers deux fois par an » | « je n'en veux plus » |
| Le code | se produit encore, depuis l'archive | ne se produit plus |
| La suite | s'en servir | la destruction, qui est définitive |
| Retour | un geste | un geste, tant qu'on n'a pas vidé |

> ⚠️ L'action **Archiver** générique d'Odoo n'est pas offerte sur ces tokens, et
> c'est volontaire : elle écrit le champ `active`, qui est ici **la corbeille**.
> Le mot aurait promis un rangement et fait une suppression.

La liste de tous les jours ne montre pas l'archive — c'est tout son intérêt.
Mais **dès qu'on cherche**, l'archive répond, dans un paquet à part et sous son
propre titre : une archive qu'on ne peut plus chercher fait regretter d'avoir
archivé. La règle est la même dans l'application Android et dans l'extension.

## Le regroupement proposé

Les trois champs de rangement — étiquette, client, projet — restent vides sur un
coffre importé, et personne ne saisit des centaines d'étiquettes à la main.
L'assistant **Proposer un regroupement**, dans l'Inventaire, lit le **domaine de
l'adresse** contenue dans le nom du compte : c'est ce qui dit sous quelle
identité le token a été créé, et c'est la question qu'on se pose vraiment devant
un coffre. À défaut d'adresse, il propose l'émetteur, et seulement quand celui-ci
porte plus d'un token.

Il **propose** : il montre les paquets avec leur compte, laisse renommer chacun
et décocher ce qu'on ne veut pas, puis écrit. Un token qui porte déjà une
étiquette n'est jamais touché, même s'il tombe dans un paquet retenu.

## Les clés d'accès, et leurs limites

Une clé d'accès scelle une **copie de la clé du coffre** ; la clé du coffre ne
change pas, donc aucune graine n'est ré-encryptée à l'enrôlement.

> ⚠️ Une clé d'accès est liée à une **origine** et à un **appareil**. Celle
> enrôlée sur un domaine n'ouvrira pas le coffre depuis un autre domaine ni
> depuis une extension de navigateur. **La phrase de passe reste le seul
> recours si aucun code de relève n'a été posé** : ne la tenez jamais pour
> facultative.

L'enrôlement redemande la phrase, exprès : ajouter un moyen d'ouvrir un coffre se
confirme par ce qu'on sait, pas par le fait qu'un écran soit resté ouvert.

## Le code de relève

Une clé d'accès est liée à une origine et à un appareil : elle ouvre vite, elle
ne remplace pas la phrase. Le code de relève, lui, tient dans une enveloppe et
survit au portable.

C'est **le même scellé qu'une clé d'accès**, avec un code tiré au sort (160 bits,
32 caractères) à la place du secret rendu par l'authentificateur. La clé du
coffre ne change pas, donc **aucune graine n'est ré-encryptée**. Sa création
redemande la phrase, pour la même raison qu'un enrôlement de clé d'accès.

> ⚠️ **Le code est montré une seule fois** et n'est jamais envoyé au serveur :
> ni le code, ni son condensat. Rien nulle part ne permet de le retrouver.
>
> ⚠️ **Il vaut la phrase de passe.** Sa place est une enveloppe scellée, un
> coffre-fort, ou un gestionnaire de mots de passe qui n'est **pas** celui que
> ces tokens protègent. Cinq codes au plus par coffre.

## L'export

Le fichier est chiffré par une phrase **choisie à l'export**, avec son propre
sel, ses propres itérations et son propre témoin : il ne dépend donc pas de la
clé du coffre Odoo, et il se relit sur une autre instance.

Un export **en clair** existe aussi, et il coûte trois gestes exprès : la phrase
du coffre à retaper, un mot à écrire à la main, et un avertissement déployé
au-dessus. Le fichier porte `EN-CLAIR` dans son nom et son propre avertissement
en première clé, parce que le contrôle qui compte vraiment arrive trois mois plus
tard, quand quelqu'un le retrouve dans ses téléchargements. Chaque token y porte
son adresse `otpauth://`, pour qu'un autre gestionnaire sache le relire.

> ⚠️ **Le chiffré reste le défaut.** Un fichier de graines lisibles qui traîne
> dans un dossier de téléchargements est un coffre ouvert dont personne ne se
> souvient trois mois plus tard. L'export en clair sert à déménager vers un autre
> outil, et il s'efface une fois qu'il a servi.

À la relecture, les rattachements reviennent **par le nom**, et seulement quand
le nom désigne un seul client ou projet de l'instance : deviner mal rattacherait
des tokens au mauvais client sans que personne ne le voie.

## Exigences

* Une **connexion sécurisée** (HTTPS, ou `localhost`). `crypto.subtle` n'existe
  pas autrement, et l'application le dit clairement plutôt que d'échouer champ
  par champ.
* Odoo 18, et l'application **Projet** (pour le champ Projet du token).

## Sécurité : ce que le serveur peut et ne peut pas

| | |
|---|---|
| Lire une graine | **Non**, jamais. Il n'a ni la clé ni de quoi la dériver. |
| Produire un code | **Non.** Aucune bibliothèque de chiffrement n'est importée côté serveur, et un test le refuse. |
| Voir la liste des comptes protégés | **Oui.** Émetteur et compte sont en clair, à dessein : c'est ce qui permet de chercher et de trier. |
| Voir les tokens d'autrui | **Non.** Une règle d'enregistrement limite chaque coffre à son propriétaire. |
| Mentir sur la liste des clés d'accès | **Oui**, et ça peut empêcher d'ouvrir. Ça ne donne aucune graine. Le remède est la phrase de passe, qui ne dépend d'aucune liste. |
| Déplacer une fiche dans le coffre d'autrui | **Non** depuis 18.0.12.2.0. |
| Garder le coffre sur le téléphone d'une personne partie | **Non** depuis 18.0.12.0.0 : compte archivé, jeton refusé. |
| Glisser une fiche dans la liste d'autrui en réécrivant son propriétaire | **Non** depuis 18.0.12.4.0 (voir plus bas). |
| Apparier un téléphone sans que la personne le voie | **Non** depuis 18.0.12.4.0 : une page d'accord précède tout code. |
| Rallumer un appareil révoqué | **Non** depuis 18.0.12.4.0 : seul le serveur écrit l'état d'un appareil. |

## Langues (v18.0.12.3.0)

Les libellés et les messages sont écrits en anglais dans la source ; le français est livré dans `i18n/fr_CA.po`. Avant cette version, ils se lisaient en français pour tout le monde, y compris pour un usager réglé en anglais. Les erreurs que l'application Android affiche telles quelles sortent maintenant dans la langue de la personne : le téléphone n'envoie ni cookie de session ni langue, et l'API la pose d'après le compte. Le nom par défaut d'un appareil, et celui d'une clé d'accès posée depuis le téléphone, suivent aussi sa langue. Dans l'application du coffre, les erreurs de lecture d'un export et les textes que l'écran choisit selon l'état (tri, vue, archive, favoris) se traduisent. `otp_crypto.js`, `otp_totp.js` et les fonctions WebAuthn que l'extension de navigateur copie à l'identique restent tels quels : leurs messages restent en français jusqu'à une bascule commune avec l'extension. À la montée, le travail planifié des appariements abandonnés est renommé, sauf s'il a été retouché.

## Historique

### 18.0.12.4.1 — trois durcissements laissés ouverts par l'audit

- **Règles globales.** Les cinq règles « propriétaire seulement » (coffre, token,
  clé d'accès, code de relève, appareil) étaient liées au seul groupe du coffre :
  une ACL de lecture donnée à un AUTRE groupe les contournait. Elles sont
  maintenant globales. La migration ne retire que le groupe livré, et laisse
  (en le signalant au journal) une règle retouchée à la main.
- **Presse-papiers.** Le code de relève copié est effacé au bout d'une minute.
  Firefox et Safari refusent d'écrire sans un geste récent : l'effacement part
  alors au prochain clic ou à la prochaine touche dans la page (dix minutes au
  plus), et la personne est prévenue du succès ou de l'échec. La notification dit
  ce que le coffre ne peut pas promettre : l'historique du presse-papiers, une
  copie faite depuis, ou le fait de quitter Odoo avant l'effacement.
- **Sonde publique.** `/bf_otp/mobile/v1/ping` n'annonce plus la version du
  module. Aucun client ne lisait ce champ.

### 18.0.12.4.0 — audit de sécurité

Chaque défaut ci-dessous a d'abord été reproduit sur la 18.0.12.3.2,
puis figé par un essai (`tests/test_audit_securite.py`, `tests/test_accord.py`).

- **Appariement sans consentement.** `/auth/start` émettait le code sur un simple
  GET et rebondissait aussitôt vers l'application : une application tierce du
  téléphone qui déclare le même schéma obtenait un jeton porteur sur le coffre
  (sel, témoin, chiffrés) sans que la personne voie rien. PKCE ne protège pas
  contre l'initiateur. Le GET montre maintenant une page d'accord ; seul son POST
  « Autoriser », jeton CSRF compris, émet le code. Patron repris de
  `bf_sms_archive`. Les applications n'ont rien à changer : elles ouvrent déjà
  la route dans un onglet du navigateur.
- **Propriétaire réécrit à la main.** `user_id` est lié au coffre et en lecture
  seule, mais Odoo l'écrivait quand même s'il arrivait par RPC. Une personne
  réécrivait `user_id` sur son propre token, sa clé d'accès ou son code de
  relève : la fiche passait sous la règle d'une autre personne et apparaissait
  dans sa liste. Refusé hors superutilisateur.
- **Appareil révoqué rallumé.** `active` et `last_seen` d'un appareil apparié
  s'écrivaient par RPC : une révocation, la péremption de 90 jours ou le
  coupe-circuit se défaisaient depuis la session web. Seul le serveur les écrit.
- **Nom d'un projet ou d'un client illisible.** Rattacher son token à un projet
  privé suffisait à en lire le nom, que `read()` rend en sudo. Le rattachement
  exige maintenant le droit de lire la cible.
- **PBKDF2 sans plancher au serveur.** Un coffre ou un code de relève à une
  itération était accepté par RPC. Plancher de 600 000, la valeur que pose déjà
  le navigateur.
- **Corbeille détruite avec le coffre.** Un coffre dont tous les tokens étaient
  à la corbeille se supprimait, et la cascade les détruisait sans le second
  geste. Le compte inclut maintenant la corbeille.
- **Garde de graine en clair.** Reconnaît aussi une graine base32 en minuscules
  ou écrite par paquets. La recherche de rattachement est bornée à 50 résultats.

### 18.0.12.3.3 — owner-scoped wizards

- Chaque assistant n'est lisible que par son auteur (voir « Wizards are owner-scoped »).

### 18.0.12.3.1 — thème sombre

Sous le thème sombre `bf_dark_mode`, l'application gardait son fond gris pâle
sous le texte clair du thème : le titre du coffre verrouillé, la consigne de
recherche et les intitulés de regroupement descendaient sous 2:1. Le fond suit
maintenant celui de la page. Le rouge des cartes (décompte des cinq dernières
secondes, message d'un token illisible, corbeille) prend la teinte « emphasis »
du thème, la bande d'accent des cartes revient, et le code de relève s'imprime
en noir. Le mode clair ne change pas.

### 18.0.12.2.0

Odoo ne rejoue pas les règles d'enregistrement après un `write`. Gardes `write`
sur le token, la clé d'accès et le code de relève (`vault_id` exige le droit
d'écrire le coffre visé), et sur le coffre (`user_id` ne change pas de main
hors superutilisateur). Aucune graine n'était lisible ; c'était une question
d'intégrité. Essais : `tests/test_isolation_menage.py`.

### 18.0.12.0.0 — le coupe-circuit au départ d'un employé

* **Jeton d'appareil en empreinte.** Le jeton porteur n'est plus gardé en
  clair : l'application le reçoit une fois, la base n'en garde que l'empreinte
  SHA-256. Une migration empreinte les jetons déjà émis, sans réappariement.
* **Compte archivé, jeton refusé.** Le jeton d'un usager archivé, ou qui n'est
  plus un interne, rend 401, et l'application efface ce qu'elle garde.
* **Expiration.** Un appareil sans aucun appel pendant 90 jours est désactivé
  (il reste visible, révoqué, dans « Mes appareils »).
* **Champs protégés.** Le jeton et l'usager d'un appareil ne se modifient pas
  à la main, et un appareil ne se crée qu'en s'appariant.
* **Péremption locale.** `/ping` annonce `wipe_after_days` (paramètre
  `bf_mobile.wipe_after_days`, 30 par défaut, `0` désarme) : l'application
  s'efface d'elle-même après ce délai sans contact authentifié réussi.
* « Vu la dernière fois » s'écrit hors de la transaction de la requête : deux
  appels simultanés du même téléphone ne s'annulent plus.
* Essais : `tests/test_coupe_circuit.py`.

## Wizards are owner-scoped

Each wizard of this module carries a global record rule,
`[('create_uid', '=', user.id)]`, on read, write, create and unlink:

- `bf.otp.group.wizard`
- `bf.otp.group.wizard.line`

A transient model is a real table, and Odoo 18 does not restrict it to its
creator on its own: without the rule, any internal user could read a
colleague's wizard until the autovacuum cron cleared it. The rule is global,
like core's own wizard rules, so administrators do not read others' wizard
rows either. (A file uploaded in a wizard before it is saved is stored as an
attachment with `res_id` 0: Odoo lets its uploader and system administrators
read it, whatever the rule.) Tests: `tests/test_wizard_owner.py`.

## Licence

LGPL-3.
