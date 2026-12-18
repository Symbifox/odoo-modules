{
    "name": "Salle d'attente : Sondages",
    # 18.0.1.0.0 : un sondage, par un pont (la salle ne dépend pas de
    #   Sondages). Livre une banque générique FR/EN, désactivable.
    # 18.0.1.1.0 : banque portée à 250 questions (120 quiz, 75 vrai ou faux,
    #   35 devinettes, 20 opinions), faits vérifiés ; une banque de plus de 60
    #   manches tourne par fenêtres de 60, une par heure, à l'heure de la salle.
    # 18.0.1.2.0 : on répond depuis son billet ;
    #   les opinions jouent ; l'écran montre la répartition d'une opinion à
    #   partir de 3 votes et le palmarès des billets présents (mode billet
    #   seulement) ; les réponses deviennent des participations anonymes le
    #   lendemain. Case « Répondre depuis le billet » cochée d'office.
    # 18.0.1.2.1 : le score du billet et le palmarès ne comptent que les
    #   manches closes (le score trahissait le verdict avant la fin) ; un corps
    #   de requête sans taille annoncée est refusé avant d'être lu.
    "version": "18.0.1.2.1",
    "category": "Services",
    "summary": "Faire jouer à l'écran d'une salle d'attente un quiz tiré d'un sondage : "
               "question, compte à rebours, réponse révélée",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",
    "application": False,
    "installable": True,
    "auto_install": True,
    "depends": ["bf_waiting_room", "survey"],
    "description": """
Salle d'attente : Sondages
==========================

Un média de type « Jeu » désigne un sondage de l'appli Sondages. Entre deux
vidéos, l'écran de la salle en joue quelques questions : la question, un compte
à rebours, puis la bonne réponse et son explication. Au passage suivant, il
reprend la suite.

Ce que le sondage donne au jeu
------------------------------

* Seul un sondage **noté** marqué **« Jouable en salle d'attente »** (onglet
  Options) se choisit, et seulement s'il n'est ni une certification, ni
  restreint à certains usagers (« Restreint à »), ni prêt pour une séance en
  direct. Ces gardes valent aussi APRÈS
  la liaison : un sondage restreint ou démarqué plus tard se tait à l'écran.
* Une question à choix dont une réponse au moins est marquée « Correcte »
  devient un **quiz**. Si ses deux seuls choix sont Vrai et Faux, c'est un
  **vrai ou faux**.
* Une question qui porte des **indices** (onglet « Salle d'attente » de la
  question, un indice par ligne) devient une **devinette** : les indices
  paraissent un à un, puis la bonne réponse.
* La **description** de la question, en texte simple, sert d'explication à la
  révélation.
* Une question sans bonne réponse (une question d'opinion) ne joue que si la
  salle répond depuis ses billets (plus bas). Une question ouverte, une matrice
  ou une section ne joue jamais : il n'y aurait rien à révéler.

Les questions s'affichent dans la langue de la salle.

La banque livrée
----------------

Le module livre un sondage « Jeux de la salle d'attente » : 250 questions de
culture générale (géographie, sciences, nature, langue, vie quotidienne), en
français et en anglais, déjà marqué jouable. Il est actif, et s'archive comme
n'importe quel sondage. Aucune question ne cite d'œuvre protégée.

L'écran reçoit au plus 60 questions à la fois. Un sondage plus long tourne par
fenêtres de 60, une par heure, à l'heure de la salle : une personne qui attend
ne voit pas revenir une question, et toute la banque passe en quelques heures.

Répondre depuis son billet
--------------------------

Un jeu dont la case **« Répondre depuis le billet »** est cochée (elle l'est
d'office) se joue aussi sur le téléphone : la page du billet montre la question
pendant qu'elle est à l'écran, avec un bouton par choix, puis le verdict et le
score du jour.

* Les **questions d'opinion** (sans bonne réponse) du sondage jouent alors
  aussi, réparties dans le jeu. À la révélation, l'écran affiche la répartition des
  votes **à partir de trois votes** ; en dessous, un simple merci : à un ou deux
  votes, la salle devinerait qui a répondu quoi.
* À la fin d'un passage, l'écran affiche le **palmarès** des billets encore
  dans la salle. Seulement en mode billet : une étiquette libre peut être un
  nom.
* Le téléphone ne reçoit la bonne réponse qu'une fois le temps écoulé, et son
  score ne compte que les manches closes.
* Les réponses du jour restent liées au billet pour le score et le palmarès.
  Dès le lendemain, elles deviennent des **participations anonymes** du
  sondage (visibles dans Sondages), une par réponse, créées en lot dans un
  ordre mêlé, et le lien avec le billet est effacé. Une opinion qui a reçu
  moins de trois votes dans la journée n'y va pas : une ou deux réponses se
  rattacheraient à leur billet.
* Un billet répond une fois par question, seulement s'il attend encore (ou
  vient d'être appelé), et seulement dans sa salle.

Ce que le module ne fait pas
----------------------------

* Un sondage relié à un média de salle, même archivé, ne se supprime pas :
  retirez d'abord le média (ou archivez le sondage, ce qui fait taire le jeu).
* On ne répond pas depuis l'écran : seulement depuis son billet.
* Il n'envoie à l'écran que le texte des questions, des choix, des indices et
  des explications, et deux agrégats (ci-dessus). Aucune réponse de personne,
  aucun participant, aucune image. ⚠️ L'état de l'écran porte d'avance les
  bonnes réponses de sa fenêtre de questions : le lien de l'écran reste un
  secret du personnel, comme il l'est déjà pour la file.
    """,
    "uninstall_hook": "uninstall_hook",
    "data": [
        "security/ir.model.access.csv",
        "views/survey_question_views.xml",
        "views/waiting_media_views.xml",
        "views/billet_jeu.xml",
        "data/banque_jeux.xml",
        "data/bf_waiting_room_survey_cron.xml",
    ],
}
