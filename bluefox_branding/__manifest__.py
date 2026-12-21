{
    "name": "Symbifox Branding",
    # 18.0.3.26.0: les courriels système prennent la marque. Le gabarit
    #   « light » d'Odoo (avis de sécurité, code et invitation 2FA, rappel des comptes non
    #   activés, partage de projet, sondages, évaluations…) est habillé par une vue
    #   d'extension, car aucun mail.template ne l'atteint ; l'avis de sécurité est réécrit
    #   (« Bonjour », lien 2FA vers /my/security, courriel de la société), la
    #   réinitialisation du mot de passe et l'alerte de nouvel appareil (vues QWeb
    #   autoportées) aussi ; quatre gabarits d'accès rejoignent les surcharges, sauf
    #   retouche à la main du locataire, et l'invitation, l'avis de changement et le rappel
    #   du calendrier perdent leur coquille (ils passent par le gabarit light : carte dans
    #   la carte). Textes des vues en anglais, français dans i18n/fr_CA.po. La migration
    #   n'écrit que ces sept gabarits, jamais les autres surcharges.
    # 18.0.3.27.0: forme du cadre par société : coins (Carré, Doux,
    #   Arrondi), ombres (Aucune, Discrète, Marquée) et bordures (Fine, Appuyée) au
    #   panneau Identité de marque. Interface : variables de Bootstrap redéfinies dans
    #   la <style> par société ; courriels : valeurs littérales dans les mises en page
    #   (carte, boutons, filets) ; PDF : feuille compilée par société d'Odoo, car
    #   wkhtmltopdf ignore var(). Les valeurs par défaut reprennent l'apparence
    #   d'avant et n'émettent rien. Le client web seulement : le site public, le
    #   portail et la page de connexion gardent leur thème.
    # 18.0.3.29.0: les derniers textes en dur du courriel passent à l'anglais, et
    #   le français vient du catalogue. « Confidentialité »,
    #   « Conditions », « Se désabonner » et deux « Aucun » (valeur suivie
    #   absente) étaient littéraux dans `bf_mail_layout` : un destinataire
    #   anglais les lisait en français, et un locataire qui n'a que en_US,
    #   toujours. Même forme que `bf_mail_card` depuis la 3.26.0 ; « Aucun »
    #   devient « None », le mot d'Odoo lui-même. Le français ne change que sur
    #   un point : le lien d'arrêt de suivi dit « Ne plus suivre », la
    #   traduction que le module servait déjà ailleurs, et non plus
    #   « Se désabonner ».
    #   Ce lien est aussi enveloppé dans <span id="mail_unfollow"> : sans cette
    #   enveloppe, `mail.mail._personalize_outgoing_body` ne peut pas le retirer
    #   et un non-abonné recevait un /mail/unfollow sans jeton.
    #   L'« Avis de retard sur facture » (gabarit 141) n'existait qu'en français
    #   et le crochet l'écrivait dans toutes les langues actives. Il a maintenant
    #   son jeu de phrases anglaises, une seule structure HTML pour les deux, et
    #   le crochet lui pose sa mise en page et `lang` (sans quoi le corps suit la
    #   langue de qui envoie, pas celle du client).
    #   🔴 Le littéral du module portait encore la COQUILLE de cet avis alors que
    #   la production l'a dé-coquillé le 2026-10-28 : le squelette est désormais
    #   le corps réel, au caractère près, sinon la reprise aurait rendu une carte
    #   dans la carte et deux pieds de marque. Le crochet garde intact tout corps
    #   qui porte notre marque sans être l'un des deux que nous avons publiés.
    # 18.0.3.30.0: la couleur des boutons d'un courriel suit la société du
    #   DOSSIER qui envoie.
    #   `mail.mail` et `mail.render.mixin` lisaient `env.company` : la société
    #   de la session à la création, celle de l'usager du cron de la file à
    #   l'envoi, jamais celle du dossier. Un courriel d'une filiale sortait
    #   donc à l'accent de la société d'en-tête, et deux envois du même
    #   dossier changeaient de couleur selon qui les déclenchait. Règle :
    #   dossier (`_mail_get_companies`, comme la mise en page des avis), à
    #   défaut l'auteur du message, à défaut la session. Une société restée
    #   sans couleur garde le mauve d'Odoo : la société commande jusqu'au bout.
    #   Et le bouton « Voir » des avis du cœur lit enfin l'accent de la marque :
    #   la mise en page d'Odoo le peignait avec `email_secondary_color`, un champ
    #   du cœur que ce module ne possède pas et que personne n'entretient (930
    #   des 997 courriels de tâches de BF portaient sa valeur, pas la marque).
    #   L'accent passe devant, le champ d'Odoo reste en repli, le mauve en
    #   dernier recours (`res.company._brand_email_button_color`). ⚠️ « Sans
    #   accent » veut dire « resté sur un des mauves du cœur », et non « champ
    #   vide » : `report_brand_primary` a un DÉFAUT, donc un repli écrit derrière
    #   lui serait inatteignable — une société restée au défaut aurait vu son
    #   bouton passer de sa vraie couleur au mauve d'Odoo.
    # 18.0.3.31.0: la barre du haut tient dans un téléphone. Mesuré au
    #   banc : à 390 px, les quatre surfaces visées débordent de 212 px, toujours par
    #   `.o_menu_systray` (566 px, `flex-shrink: 0`, douze éléments). Sous 768 px, la barre
    #   système peut maintenant rétrécir et défiler à l'horizontale ; rien n'est retiré,
    #   rien ne change au-dessus de 768 px. Voir static/src/scss/mobile_shell.scss.
    # 18.0.3.32.0: l'icône du menu mobile se peint vraiment sur un fond sombre.
    #   Le sélecteur visait `.navbar-toggler .navbar-toggler-icon`, et en Odoo 18
    #   le bouton du menu mobile ne porte PAS cette classe (c'est un
    #   `.nav-link.btn` de `.o_header_mobile_buttons_wrap`) : la règle ne matchait
    #   AUCUN des deux gabarits d'en-tête en service, `default` et `mobile`. Elle
    #   matchait `template_header_hamburger`, qu'Odoo livre et que personne
    #   n'active ; le nouveau sélecteur couvre les trois. Sans elle, l'icône
    #   gardait le repli d'Odoo : blanc à 55 % ici (visible par chance) mais
    #   presque noir sur un fond marine ailleurs, donc invisible.
    #   Défaut relevé à la campagne de captures du 2026-10-10.
    # 18.0.3.33.0: la barre de titre des applis installées (PWA) prend la couleur
    #   de la barre de navigation. Le manifeste était déjà à la marque, mais
    #   `web.webclient_bootstrap` porte en dur `<meta name="theme-color"
    #   content="#71639e"/>`, et Chrome comme Edge lisent cette balise avant le
    #   manifeste : toutes les applis installées restaient mauves. La balise suit
    #   la société active (`_brand_theme_color` : couleur foncée de la marque,
    #   sinon le #2E3132 de la barre), et le `theme_color` du manifeste prend la
    #   même valeur, sans quoi la barre passait d'une couleur à l'autre au lancement.
    # 18.0.3.33.1: l'assistant « Mise en page des documents » plantait à son
    #   ouverture : Odoo rend web.styles_company_report avec company_ids =
    #   l'assistant, et le cadre du PDF (18.0.3.32.0) y appelait une méthode de
    #   res.company. L'aperçu se passe de l'arrondi du cadre ; les PDF le gardent.
    # 18.0.3.34.1: six surcharges perdent leur coquille : les quatre relances
    #   d'om_account_followup, la mise à jour du calendrier et l'invitation au
    #   sondage passent par `bluefox_branding.bf_mail_layout` (`email_layout_xmlid`).
    #   L'invitation au sondage part par l'assistant du sondage, qui pose le
    #   gabarit light (déjà à la marque) : la surcharge qui l'en retirait
    #   (`survey_survey.py`) disparaît. Bouton du sondage et pastilles du
    #   calendrier sur `_brand_primary_on_white()`. La migration (end-) découpe
    #   chaque langue en base, sans rejouer le crochet. La mise en page
    #   (`bf_mail_layout`, sa variante à signature, `bf_mail_card`, la mise en
    #   page légère et les trois vues d'accès) ne met plus dans un `href` que des
    #   liens sûrs (http(s)://, mailto:, tel:, chemin local :
    #   `res.company._bf_url_sure`) et dans un `style` que des couleurs `#` + 3
    #   ou 6 chiffres hexadécimaux (`_bf_couleur_sure`, sinon le repli) ; le
    #   bouton « Voir » des avis aussi. Échapper ne suffisait pas : `javascript:`
    #   restait un lien actif et `;` ouvrait une autre déclaration de style.
    # 18.0.3.35.0: les gabarits de contract et de helpdesk_mgmt (OCA, AGPL-3)
    #   sortent dans les ponts bluefox_branding_contract et _helpdesk : ce
    #   module ne dépend plus d'aucun module sous AGPL.
    # 18.0.3.35.1 : la carte des courriels (bf_mail_layout, bf_mail_card) et son
    #   double filet passent de 600 px fixes à `width:100%;max-width:600px` : à 390 px
    #   (téléphone) elle débordait. Pas de coupure des mots longs sur la cellule du corps :
    #   héritée par tous les tableaux du contenu, elle coupait des mots au bureau.
    #   L'attribut width="600" reste (xpaths d'autres modules, détecteurs de coquille).
    # 18.0.3.36.0: le choix des applis installables en PWA passe du paramètre
    #   texte `bluefox_branding.scoped_app_modules` (masquait l'entrée du menu, pour tout
    #   le monde) à un écran des Réglages (« Applis installables (PWA) ») : une ligne par
    #   tuile, cochée ou non, réservée ou non à des groupes. Le serveur lit la tuile dans
    #   le chemin (jamais dans `app_id`) et applique le choix à la page d'installation et
    #   au manifeste (404) et à chaque chargement d'une appli installée, d'avant compris
    #   (renvoi vers `/odoo/…`). Un chemin qui n'ouvre aucune tuile (bornes d'Odoo) n'est
    #   pas bridé. La migration reprend l'ancienne liste et laisse le paramètre en place.
    #   Contrôleur neuf (`controllers/home.py`) : redémarrer le conteneur après le `-u`.
    "version": "18.0.3.36.0",
    "category": "Tools",
    "summary": "White-label branding panel + branded email templates",
    "description": """
        Branding module — owns the white-label fields on res.company and the
        Settings UI (Paramètres → Général → Identité de marque) that lets any
        tenant rebrand the instance without editing modules.

        Exposed fields:
        - Logo + favicon (browser tab, iOS home screen and PWA manifest icons)
        - Primary + dark brand colors (used by navbar, buttons, branded emails, PDF reports)
        - Font selection (Lexend default, swappable per company)
        - Branded email tagline / custom footer HTML / default signature

        Also ships:
        - Branded transactional mail layout (bf_mail_layout) reading all of the above
        - Odoo's light layout, security notice, password reset and new device alert in the brand
        - Branded payment followup, survey, calendar templates (French and English);
          contract and helpdesk ones through the bluefox_branding_contract and
          bluefox_branding_helpdesk bridges
        - Late invoice notice template branding (post_init_hook)
    """,
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    'license': 'Other proprietary',
    "depends": [
        "web",
        "mail",
        "account",
        "sale",
        "calendar",
        "om_account_followup",
        "survey",
        "portal",  # for website_brand_css_variables.xml inheriting portal.frontend_layout
        "auth_signup",  # data/auth_mail_overrides.xml (password reset, new device alert); portal needs it anyway
        "bf_lexend",  # provides the Lexend font assets + ("Lexend", "Lexend") selection_add on res.company.font
        "bf_onboarding_base",
        "l10n_ca",  # for views/report_layout_overrides.xml inheriting l10n_ca_external_layout_folder
    ],
    "data": [
        "security/ir.model.access.csv",
        "data/mail_layout_override.xml",
        "data/mail_layout_relais.xml",
        "data/mail_layout_light.xml",
        "data/avis_bouton_marque.xml",
        "data/auth_mail_overrides.xml",
        "data/bf_onboarding.xml",
        "views/pwa_app_views.xml",
        "views/res_config_settings_views.xml",
        "views/webclient_brand_icon.xml",
        "views/brand_css_variables.xml",
        "views/brand_frame_backend.xml",
        "views/website_brand_css_variables.xml",
        "views/report_layout_overrides.xml",
        "views/report_frame.xml",
        # mail_template_overrides.xml is NOT loaded by Odoo data loader
        # (original templates have noupdate=True). Instead, post_init_hook
        # reads this file and applies updates via ORM write().
    ],
    "assets": {
        "web._assets_primary_variables": [
            ("prepend", "bluefox_branding/static/src/scss/primary_variables.scss"),
        ],
        "web.assets_backend": [
            "bluefox_branding/static/src/scss/branding.scss",
            # La coquille à la largeur d'un téléphone. Paquet d'arrière-guichet
            # SEULEMENT : mesuré le 2026-11-13, la règle n'est servie ni sur `/`, ni
            # sur `/my`, ni sur le blogue. ⚠️ Elle atteint quand même UNE barre système
            # servie sur une URL publique, celle du constructeur de site (`/odoo/website`
            # rend `/` avec le paquet d'arrière-guichet et une `o_website_systray`) :
            # trois éléments, 147 px, rien à rétrécir, aucun dommage mesurable.
            "bluefox_branding/static/src/scss/mobile_shell.scss",
            # Opens "Install App" to every app, not Odoo's three. See the file.
            "bluefox_branding/static/src/js/install_app_menu.js",
            # Second worker registration, scoped to /scoped_app.
            "bluefox_branding/static/src/js/scoped_app_worker.js",
        ],
        "web.assets_frontend": [
            "bluefox_branding/static/src/scss/branding.scss",
        ],
        # Make HTML-editor embedded file pills render in PDF reports.
        # See report_embedded_files.scss for the why.
        "web.report_assets_common": [
            "bluefox_branding/static/src/scss/report_embedded_files.scss",
        ],
    },
    "post_init_hook": "post_init_hook",
    "installable": True,
    "application": False,
    "auto_install": False,
}

