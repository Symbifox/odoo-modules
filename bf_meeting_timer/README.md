# Chronomètre de rencontre

Le temps réel passé sur chaque sujet d'un ordre du jour, l'heure de fin
projetée pendant que la rencontre dure encore, et des notes prises sujet par
sujet.

## Pourquoi

Un ordre du jour porte déjà ses sujets et leurs minutes allouées. Personne ne
sait pour autant où passent ces minutes : la somme des sujets est bâtie pour
remplir la case du calendrier, et le compte rendu ne dit jamais que le premier
sujet en a mangé la moitié.

## Pendant la rencontre

« Démarrer la rencontre » lance le chronomètre sur le premier sujet. Le panneau
se pose au-dessus des onglets de l'ordre du jour et reste en haut pendant qu'on
défile dans les notes :

* le temps écoulé, pauses exclues ;
* le sujet en cours, son temps contre son temps prévu, en rouge une fois
  dépassé ;
* l'heure de fin projetée, contre l'heure de fin prévue ;
* l'écart cumulé contre le plan et ce qu'il reste d'alloué ;
* la liste des sujets : prévu, réel, écart, et le nombre de passages.

Sur un écran assez large, la tête du panneau tient sur une rangée ; elle se
réduit, d'un clic, à l'essentiel.

## Les gestes

* **Sujet suivant** (`Alt+Maj+S`) : le sujet en cours est fait, le prochain
  pas encore abordé commence.
* **Revenir** ou **Ouvrir**, sur une ligne de la liste : un sujet repris plus
  tard cumule ses passages. Revenir dans les 90 secondes au sujet qu'on vient de
  quitter annule le « Sujet suivant » au lieu de compter un passage.
* **Varia** : ouvre le sujet Varia, créé au premier clic à la fin de l'ordre du
  jour.
* **Passer** : le sujet est marqué sauté, le temps déjà couru lui reste.
* **Pause** (`Alt+Maj+P`), puis reprendre.
* **Terminer la rencontre** : arrête le chronomètre et passe l'ordre du jour à
  « Terminé ». Dans l'autre sens, terminer l'ordre du jour ou créer son compte
  rendu arrête le chronomètre. La barre d'étapes ramène au besoin l'ordre du
  jour à « Confirmé » ; le chronomètre, lui, ne repart pas.

Les raccourcis ne prennent rien à Odoo : `Alt+S` y sauvegarde la fiche et
`Alt+P` ouvre la fiche précédente.

## Les notes par sujet

L'onglet « Notes en direct » passe en trois volets : les sujets à gauche, les
notes du sujet choisi au milieu, et à droite ce que l'ordre du jour en dit (le
« Notes / Contexte » du sujet, en lecture seule). Aux « Notes générales », le
volet de droite montre les objectifs, le contexte et la préparation de l'ordre
du jour. Le chronomètre choisit le sujet et y pose le curseur ; un clic à
gauche en ouvre un autre sans toucher au chronomètre. Les « Notes générales »
reçoivent ce qui ne va à aucun sujet.

Les deux volets de côté se redimensionnent : on tire la poignée, on la règle aux
flèches du clavier, et un double-clic remet la largeur par défaut. Le détail se
replie d'un clic et l'éditeur prend la place. Largeurs et repli sont retenus
par le navigateur. L'éditeur ne descend jamais sous 320 px : quand le
formulaire est trop étroit pour les trois volets (fil de discussion ouvert sur
un petit écran, téléphone), le détail passe au-dessus de l'éditeur, replié à
quelques lignes s'il est long.

Les notes s'enregistrent avec la fiche, comme tout champ. À la création du
compte rendu, celles de chaque sujet deviennent ses points clés, et les notes
générales son résumé.

## Ce qui reste

Le temps réel de chaque sujet reste sur l'ordre du jour, le fil de discussion
reçoit un récapitulatif, et le compte rendu montre le temps par sujet, sujets
jamais abordés compris (voir plus bas).

## Réglages

Sur la fiche de société, à côté des autres préférences de rencontre :

* **Place du chronomètre de rencontre** : au-dessus des onglets (défaut), ou
  dans l'onglet « Notes en direct ».
* **Notes en direct** : par sujet, en trois volets (défaut), ou un fil continu
  qui va au résumé du compte rendu.

## Ce qu'il n'est pas

Ce n'est pas un chronomètre de speedrun. Les sujets d'une rencontre ne se
répètent pas d'une instance à l'autre : un ordre du jour est réécrit à neuf
chaque fois. Il n'y a donc ni meilleur segment, ni somme des
meilleurs, ni record à battre. La seule comparaison est le plan.

## Langues (18.0.1.5.1)

Le tableau du rapport de compte rendu suit la langue du compte rendu, comme le
reste du PDF (`bf_meeting` 18.0.3.68.0 et plus) : ses libellés sont écrits en
anglais dans la source (« Time per agenda topic ») et traduits en français dans
`i18n/fr_CA.po`.

## Minutes (18.0.1.5.2)

Les minutes du tableau du rapport et de la note au fil de discussion s'écrivent
comme la langue les écrit (« 22,5 min » en français), sans « -0 » pour un écart
arrondi à zéro.

## Toute l'interface en source anglaise (18.0.1.6.0)

Le module entier est désormais écrit en anglais dans la source, et son français vit
dans `i18n/fr_CA.po` : le panneau de l'ordre du jour, les notes par sujet, les
réglages de la fiche société, les messages et la note de récapitulatif. Une personne
dont la langue est l'anglais voit donc la fiche société et le panneau en anglais, et
plus aucun libellé français. La montée recharge le catalogue pour chaque langue
installée, ce qui remplace le français que l'ancienne source avait rangé en base.

Les libellés courts du panneau (« Planned time », « Start timer », « Open topic »…)
sont propres au module : le client web fusionne les traductions JavaScript de tous
les modules installés, et un mot court comme « Planned » prenait le français d'un
autre module. Un essai vérifie qu'aucun module installé ne traduit autrement un des
textes du chronomètre.

## Temps par sujet au compte rendu (18.0.1.7.0)

Le compte rendu montre le temps de chaque sujet contre le plan, sujet par sujet,
avec une barre « prévu » et une barre « réel » : dans un onglet **Temps par
sujet** du formulaire, à côté du temps de parole, au PDF et au courriel. Le même
rendu, en styles en ligne, sert les trois surfaces, dans la langue d'envoi. Un
sujet jamais abordé est marqué « non abordé ». L'onglet n'apparaît que si
l'ordre du jour du compte rendu a une course terminée.

## Dépendances

`bf_meeting`.
