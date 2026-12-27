# Référencement du site web (`bf_website_seo`)

Ce qu'un moteur de recherche lit de votre site Odoo, réglé sans mode développeur,
et un contrôle mensuel qui dit quoi corriger.

## Pourquoi

Odoo donne un titre et une description à chaque page bâtie dans l'éditeur, mais
laisse le reste dans l'ombre : les pages de contrôleur (conditions, prise de
rendez-vous) n'ont aucun champ de description, le plan du site annonce tout ce
qui existe (boutique vide, cours, forums), et personne ne sait, page par page, ce
que Google trouve à redire. Ce module règle ces trois points, site par site.

## Réglages

*Site web → Référencement → Réglages*, ouvert à tout concepteur du site
(l'administrateur retrouve les mêmes cases dans *Site web → Configuration →
Paramètres*, section Référencement). Chaque site a ses propres réglages.

**Exclusions du plan du site.** Une ligne par chemin, avec sa portée :

| Portée | Exemple | Écarte | Garde |
|---|---|---|---|
| Ce chemin et ses sous-pages | `/shop` | `/shop`, `/shop/produit-1` | `/shopping` |
| Ce chemin seulement | `/blog` | `/blog` | tous les billets |

La page écartée reste en ligne : seul `/sitemap.xml` cesse de l'annoncer, et
l'éditeur de liens la propose toujours. Odoo garde le plan du site en cache
12 heures ; enregistrer une exclusion vide ce cache, le changement se voit tout
de suite.

**Descriptions de routes.** Pour une page sans champs de référencement propres
(`/terms`, `/appointment`, une route d'un autre module) : le chemin, un titre
facultatif et la description, traduisibles avec le bouton de langue. Le titre
remplace celui que la page se donne (souvent le nom technique de son gabarit,
en anglais), devant le nom du site. La longueur de la description est comparée à la
fourchette que les moteurs affichent sans couper (70 à 165 caractères) ; hors
fourchette, un avertissement s'affiche sans bloquer. Une page bâtie dans
l'éditeur ou un billet garde le titre et la description de son panneau *Promouvoir*.

**Cartes de partage.** Odoo ne remplit les balises Open Graph et Twitter qu'à
partir des champs de référencement de la page : une route de contrôleur y
annonçait le nom de son gabarit (« Public Appointment Landing ») et aucune
description. Sans titre propre, les cartes reprennent désormais le titre de
l'onglet ; sans description de partage, la méta description de la page.

**Données structurées (JSON-LD).** Deux cases, cochées par défaut :

- *Données structurées de l'entreprise* : sur l'accueil, l'entreprise (nom, logo,
  adresse, téléphone, courriel, réseaux sociaux du site), lue sur la fiche de la
  société, et le site ;
- *Données structurées des billets* : un `BlogPosting` sur chaque billet (titre,
  description, date, auteur, image de couverture).

**reCAPTCHA différé** (décoché par défaut). Un formulaire d'infolettre dans le
pied de page fait charger reCAPTCHA (environ 830 Ko de Google) sur chaque page,
avant tout geste. Cochée, l'option attend le premier geste dans un formulaire
(focus, clic, toucher, touche) et, au plus tard, l'envoi. Même clé, même
vérification côté serveur.

> ⚠️ **Le risque au seuil v3.** reCAPTCHA v3 note la personne sur ce qu'il a pu
> observer. Chargé plus tard, il observe moins longtemps, et une personne
> légitime peut recevoir une note plus basse. Si des envois de formulaire se
> font refuser après avoir coché l'option, abaissez le score minimal
> (*Paramètres → Intégrations → reCAPTCHA*) ou décochez l'option.

## Santé du référencement

*Site web → Référencement → Santé* liste les **constats** de la dernière passe,
groupés par gravité puis par contrôle.

**La passe.** Une action planifiée mensuelle lit le plan du site de chaque site
(case *Passe mensuelle de référencement*), en HTTP, comme un robot : chaque
page déclarée, puis, d'un saut, ses versions dans les autres langues. Chaque
requête porte la langue que son adresse promet, sinon Odoo redirigerait la
version française vers l'anglaise. *Lancer maintenant* (sur la liste des passes
ou dans les réglages) met une passe en file ; elle démarre en arrière-plan et
les constats apparaissent en quelques minutes.

**Les contrôles**, par gravité :

| Gravité | Contrôles |
|---|---|
| Bloquant | page en erreur ou injoignable, titre absent, page `noindex` au plan du site, plan du site vide, `robots.txt` absent ou qui ferme tout, http qui ne redirige pas vers https |
| Important | description absente, lien canonique absent ou vers un autre domaine, langue de page absente ou fausse, versions linguistiques non déclarées ou non réciproques, contenu mixte http, données structurées illisibles ou absentes de l'accueil, URL redirigée au plan du site, www qui double le site, liens morts |
| Conseil | titre hors de 25 à 65 caractères, description hors de 70 à 165, titre ou description en double, nombre de H1 différent de un, images sans attribut `alt`, balises de partage incomplètes, billet court (moins de 400 mots), billet sans lien vers un autre billet, adresse sans rapport avec le titre, billet sans données structurées |

Une image avec `alt=""` est décorative et c'est correct : seul l'attribut
**absent** compte.

**Liens.** Les liens internes sont toujours vérifiés ; un lien interne qui
redirige vers un autre domaine (raccourci, formulaire externe) compte comme
fonctionnel. Les liens externes le sont si la case *Vérifier les liens externes*
est cochée (par défaut) : un site qui refuse les robots (401, 403, 429, 999),
une erreur de certificat ou une réponse trop lente donnent « non vérifiable »,
compté sur la passe, jamais « mort ».

**Sur un constat** :

- *Ouvrir la page* ouvre la page dans l'aperçu du site, où l'éditeur et le
  panneau *Promouvoir* sont à un clic ;
- *Ouvrir la fiche* ouvre la page ou le billet dans le backend, là où vivent ses
  champs de référencement (pour un lien mort, la page qui le cite) ;
- *Accepter* demande un motif, obligatoire.

**Cycle de vie.** Un constat revu reste ouvert. Un constat que la passe ne
revoit plus passe à *Résolu*. Un constat accepté reste accepté, avec son motif,
tant que la passe le revoit, et ne compte plus dans le résumé ; s'il avait été
résolu puis revient, il redevient ouvert. Une passe partielle (interrompue par
sa limite de temps) ne résout rien.

**L'activité.** Après chaque passe, le *Responsable du référencement* désigné
dans les réglages reçoit une activité *À faire* sur la fiche de la passe, avec
un résumé en une ligne (« 12 pages sans description, 3 liens internes
morts… »). Une seule activité à la fois : la suivante remplace la précédente.
Aucune activité s'il ne reste aucun constat ouvert, ni si aucun responsable
n'est désigné.

## Langue du visiteur

Un visiteur sans compte lit le site dans sa **langue par défaut**, sauf si son
adresse en nomme une autre (`/en/…`, un lien anglais suivi) ou s'il en a choisi
une autre au sélecteur de langue (le témoin `frontend_lang`, qu'une page anglaise
déjà visitée pose aussi). La langue de son navigateur ne décide plus : sans ce
module, Odoo la prend en troisième recours, et la remplace par l'anglais quand le
navigateur n'en dit rien. Un francophone au navigateur réglé en anglais était
alors renvoyé vers `/en/…` dès sa première page.

Ce qui ne change pas : une personne connectée lit le site dans la langue de sa
fiche d'usager, et un robot de moteur de recherche dans la langue par défaut,
comme avant. Les pages sans sélecteur ni adresse anglaise (transfert sécurisé,
demande de documents) suivent encore le navigateur : un destinataire anglophone
n'aurait sinon aucun moyen d'en sortir.

## Droits

| Qui | Peut |
|---|---|
| Concepteur du site (`website.group_website_designer`) | lire la santé, lancer une passe, accepter un constat, modifier les réglages du référencement |
| Éditeur restreint | rien de ce module |
| Administrateur | en plus, les mêmes réglages dans les paramètres du site web |

En multisociété, chacun ne voit que les sites des sociétés où il travaille.
Aucune route publique : la passe ne s'exécute que dans l'action planifiée, jamais
pendant une requête.

## Mise à niveau depuis 18.0.1.x

Les paramètres système `bf_website_seo.sitemap_exclusions` et
`bf_website_seo.descriptions_routes` deviennent, à la mise à jour, des lignes de
réglages pour chaque site existant, puis sont supprimés. Le plan du site et les
descriptions servis restent identiques.

## Wizards are owner-scoped

Each wizard of this module carries a global record rule,
`[('create_uid', '=', user.id)]`, on read, write, create and unlink:

- `website.seo.finding.accept`

A transient model is a real table, and Odoo 18 does not restrict it to its
creator on its own: without the rule, any internal user could read a
colleague's wizard until the autovacuum cron cleared it. The rule is global,
like core's own wizard rules, so administrators do not read others' wizard
rows either. (A file uploaded in a wizard before it is saved is stored as an
attachment with `res_id` 0: Odoo lets its uploader and system administrators
read it, whatever the rule.) Tests: `tests/test_wizard_owner.py`.
