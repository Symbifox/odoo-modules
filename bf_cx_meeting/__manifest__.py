{
    "name": "Expérience client - feedback post-rencontre",
    "summary": "Demande de feedback (3 émojis) après l'envoi d'un compte rendu",
    # 18.0.1.3.0: les libellés sont écrits en anglais dans la source, et
    #   fr_CA.po porte le français. Odoo ne traduit jamais vers en_US,
    #   la langue source : un usager réglé en anglais lisait le module
    #   en français.
    # 18.0.1.4.1: le courriel n'a plus de coquille ; la mise en page commune
    #   bf_onboarding_base.bf_mail_layout l'habille. Le découpage du corps
    #   stocké joue en end-migrate ; pre-migrate refuse la montée si bf_cx
    #   18.0.1.14.1 (qui fait suivre au rail des évaluations la mise en page
    #   du gabarit) ou la mise en page commune manque.
    # 18.0.1.5.0: l'envoi par l'assistant de courriel (action_send_report)
    #   demande aussi l'avis ; dans les deux chemins, seulement si le compte
    #   rendu a atteint le client (un destinataire de la même entité
    #   commerciale). Un compte rendu envoyé à l'équipe seule ne sollicite
    #   plus le client.
    # 18.0.1.6.0 : la demande part de la file commune de bf_meeting
    #   (18.0.3.85.0), 24 h après un envoi PAR ODOO, à CHAQUE destinataire du
    #   compte rendu qui appartient au client (une demande par personne,
    #   `bf_cx_rating_partner_id`), jamais à la société du projet elle-même. Un
    #   compte rendu déjà avisé ne redemande rien. Le gabarit (noupdate) est
    #   repris par post-migrate ; le catalogue fr_CA le suit.
    "version": "18.0.1.6.0",
    "post_init_hook": "post_init_hook",
    "category": "Marketing/Customer Experience",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",
    "application": False,
    "installable": True,
    "auto_install": True,
    "description": """
Pont Expérience client ↔ Rencontres
===================================

S'auto-installe quand bf_cx et bf_meeting sont tous deux installés.
Quand un compte rendu est envoyé au client (envoi direct ou assistant de
courriel), une demande de feedback à
3 émojis (module rating) part au partenaire du projet - si l'option est
activée dans les paramètres ET que le contact n'a pas été sollicité
récemment (garde-fou anti-sursollicitation de bf_cx). La note reçue est
ingérée automatiquement dans le registre des feedbacks avec le canal
« Rencontre ».
""",
    "depends": [
        "bf_cx",
        "bf_meeting",
    ],
    "data": [
        "data/mail_template_data.xml",
        "views/res_config_settings_views.xml",
    ],
}
