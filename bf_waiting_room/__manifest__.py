{
    "name": "Salle d'attente",
    # 18.0.1.5.2 : une présence se nomme par son étiquette ; la colonne
    #   « Présence en cours » d'un poste affichait « bf.waiting.entry,25 ».
    # 18.0.1.5.1 : les heures, le compte des rappels et la mesure versée d'une
    #   présence ne s'écrivent plus que par les gestes du comptoir (garde dans
    #   `write`) ; le refus d'une adresse à clé ne renvoie plus à un connecteur.
    # 18.0.1.5.0 : réponses depuis le billet. Le lecteur de jeu ouvre la manche au
    #   serveur, montre la répartition d'une opinion et le palmarès quand le
    #   pont le demande (`repondre`) ; une réponse réseau qui revient après une
    #   reconstruction de la rotation ne touche plus à rien ; l'écran se
    #   recharge quand la version du module change.
    "version": "18.0.1.5.2",
    # 18.0.1.4.0 : le jeu entre les vidéos. L'écran sait JOUER un jeu (quiz,
    #   vrai ou faux, devinette à indices) entre deux médias : question, compte
    #   à rebours, réponse révélée. La salle ne connaît aucune source de
    #   questions : le crochet `_jeu_public()` rend None ici, et le pont
    #   bf_waiting_room_survey le remplit depuis un sondage.
    # 18.0.1.3.0 : le son à l'écran, sans que le module fournisse
    #   un seul média :
    #   - garde : une adresse de média qui porte une clé ou un jeton (api_key,
    #     X-Plex-Token, signature…) est refusée à l'écriture ET n'est jamais
    #     servie à l'écran ; elle s'y serait affichée sur une page publique ;
    #   - « Son à l'écran » (fermé par défaut) : les vidéos marquées « Porte du
    #     son » jouent avec le son après un premier geste sur l'écran ;
    #   - type « Audio d'ambiance » : des pistes en boucle sous la rotation,
    #     servies seulement quand la salle est ouverte ;
    #   - le son baisse pendant le carillon et l'annonce vocale.
    #   Crochets `_contenu_present()` et `_src_public()` pour un module
    #   compagnon qui sert les médias d'un autre serveur.
    "category": "Services",
    "summary": "Un écran qui annonce l'attente quand il la connaît, et qui se tait quand il ne la connaît pas",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",
    "application": True,
    "installable": True,
    "auto_install": False,
    "depends": ["web", "mail"],
    "description": """
Salle d'attente
===============

Un écran pour la pièce où les gens attendent : qui passe en ce moment, qui
vient ensuite, combien de temps dure l'attente, et le média que
l'établissement veut montrer pendant ce temps-là.

Rien dans ce module ne connaît de patient, de dossier ni de rendez-vous. Une
salle d'attente est une salle d'attente chez un dentiste, un vétérinaire, un
garage, un comptoir de service ou une clinique : le module s'arrête à la file,
et un module tiers l'alimente par `external_model` et `external_ref` sans avoir
à lui expliquer ce qu'il fait.

Trois choix de conception, et ce sont eux le produit
----------------------------------------------------

**Une durée qu'on ne sait pas ne s'affiche pas.**
  L'attente annoncée vient des passages réellement mesurés dans cette salle,
  pour CE motif, à cette heure-là. Sous cinq passages mesurés, une moyenne
  n'est pas une moyenne et le module le dit : il descend d'un cran — la durée
  déclarée du motif, puis la moyenne de la salle, puis la durée déclarée de la
  salle — et nomme toujours la marche où il s'est arrêté. Sans aucune base,
  l'écran affiche « Non estimée ». Zéro minute est une réponse ; « je ne sais
  pas » en est une autre ; les confondre serait mentir avec deux décimales.

  Le calcul lui-même ne divise pas la file par le nombre de postes : il la
  DISTRIBUE. Chaque poste porte le reste du passage qu'il sert, la file s'y
  répartit motif par motif, et l'attente est le moment où un poste se libère.
  Les formules courtes se trompent toutes les deux : à trois personnes devant
  et deux bureaux libres, « trois tours sur deux postes » annonce vingt
  minutes, « trois fois la durée sur deux postes » en annonce quinze, et la
  bonne réponse est dix.

**L'écran est une surface publique, et le module s'y tient.**
  L'étiquette par défaut est un billet attribué par la salle, pas un nom. Le
  mode libre existe, mais il allume un avertissement : ce qui est écrit là
  s'affiche devant tout le monde. L'état que l'écran reçoit ne contient aucun
  identifiant de personne, aucune date d'arrivée, aucun champ qui ne serve pas
  à l'affichage — l'adresse d'un média y porte le numéro de ce média, pas celui
  de quelqu'un. Et les présences closes s'effacent d'elles-mêmes passé le délai
  de la salle, pendant que les mesures agrégées, qui ne portent le nom de
  personne, restent et font vivre l'estimation — jusqu'à leur propre péremption.

**Le module ne fournit aucun média.**
  Il encadre un écran et sert les fichiers que la salle y a posés ; il ne
  fournit ni piste, ni catalogue, ni canal, et n'en propose aucun.
  Ce que la salle affiche lui appartient. Ce n'est pas de la prudence : servir
  de la musique d'ambiance ferait de l'éditeur un *fournisseur de musique
  d'ambiance* au sens du tarif SOCAN 16 et du tarif Ré:Sonne 3.A, avec sa
  propre exposition. Une salle qui diffuse son propre son reste sous les tarifs
  d'établissement, et c'est à elle de les payer : dès qu'un média est marqué
  comme portant du son, la fiche de la salle le rappelle et pointe vers le
  module Licences musicales.

Ce que le module fait
---------------------

* **La salle** (`bf.waiting.room`) : la langue de l'écran, son fuseau, ce
  qu'il montre, le mode d'étiquette, les heures d'ouverture, le lien public et
  son jeton révocable.
* **Les motifs** (`bf.waiting.service`) : ce que les gens viennent faire, et la
  durée que chacun prend vraiment. C'est l'unité de mesure du module.
* **Les postes** (`bf.waiting.station`) : ce qui fait avancer la file en
  parallèle. Fermer un poste pour une pause change l'attente annoncée.
* **Les présences** (`bf.waiting.entry`) : arrivée, appel, service, fin, avec
  les horodatages qui portent la mesure et une priorité qui passe devant.
* **Les mesures** (`bf.waiting.stat`) : une ligne par salle, par motif, par
  jour et par heure. Aucun nom, aucun identifiant, aucun lien vers la ligne de
  quelqu'un. ⚠️ Mais une ligne qui ne compte qu'UN passage décrit tout de même
  ce passage-là, son motif compris : les mesures ont donc leur propre date de
  péremption, douze mois par défaut.
* **L'écran** : une page publique autonome à `/attente/<jeton>`, sans paquet
  d'actifs et sans thème de site, qui avoue sa panne au lieu de figer un
  chiffre périmé. L'appel s'y voit (deux battements) et s'y entend (un
  carillon synthétisé, jamais une oeuvre), et peut se prononcer à voix haute
  pour qui ne lit pas l'écran.
* **Le billet de chacun** : une page à jeton, `/attente/billet/<jeton>`, où la
  personne suit son rang depuis son téléphone plutôt que depuis sa chaise.
  Elle voit SA place et SON poste. L'étiquette appelée en ce moment ne lui est
  servie que si la salle attribue des billets, et dans ce mode l'étiquette ne se
  tape pas : la salle l'attribue et le champ est verrouillé. C'est la seule
  raison pour laquelle on peut dire qu'un billet ne désigne personne. En
  étiquette libre, la page n'en montre aucune autre que la sienne. Une visite
  close ne sert plus rien de vivant, et une salle archivée éteint ses billets
  comme elle éteint son écran.
* **L'inscription libre** (facultative, livrée FERMÉE) : un QR à l'écran mène à
  une page où l'on prend son billet sans passer par le comptoir. L'étiquette
  reste attribuée par la salle — personne ne choisit ce qui s'affiche en
  public — et la page refuse hors des heures d'ouverture.
* **Les gestes du comptoir** : appeler le suivant depuis un poste, remettre en
  file quelqu'un qu'on avait donné pour absent (la mesure est alors dépliée,
  sinon la même personne compterait deux fois), et clore la journée d'un
  geste.
* **L'alerte** : au-delà du seuil que la salle déclare, une activité est posée
  sur la salle, une seule par jour.
* **Le son, si la salle le décide** : « Son à l'écran » est fermé par défaut.
  Ouvert, il laisse jouer avec le son les vidéos marquées « Porte du son » et
  les pistes d'ambiance, aux heures d'ouverture seulement, après un premier
  geste sur l'écran (le navigateur l'exige). Le son baisse pendant chaque
  appel, carillon et voix, puis remonte.
* **Un jeu entre les vidéos**, si un module compagnon fournit les questions
  (le pont Sondages, par exemple) : la question, un compte à rebours, puis la
  bonne réponse et son explication. Quiz, vrai ou faux, devinette à indices.
  Personne ne répond à l'écran ; la salle regarde, et le jeu reprend la suite
  à son passage suivant.
* **Aucune clé sur l'écran** : l'adresse d'un média s'affiche telle quelle sur
  une page publique. Une adresse qui porte une clé d'API, un jeton, une
  signature ou un mot de passe est refusée, et n'est jamais servie même si
  elle a été posée avant la garde.

Ce que le module ne fait pas
----------------------------

* Il ne prend pas de rendez-vous et n'en connaît aucun.
* Il n'appelle personne par son nom, à moins que la salle l'écrive elle-même.
* Il ne promet pas une durée : il en annonce une quand il l'a mesurée, et le
  dit quand elle ne vient que d'une déclaration.
    """,
    "data": [
        "security/bf_waiting_room_groups.xml",
        "security/ir.model.access.csv",
        "security/bf_waiting_room_security.xml",
        "data/bf_waiting_room_cron.xml",
        "views/bf_waiting_entry_views.xml",
        "views/bf_waiting_station_views.xml",
        "views/bf_waiting_room_views.xml",
        "views/bf_waiting_room_menus.xml",
        "templates/affichage.xml",
        "templates/publiques.xml",
    ],
}
