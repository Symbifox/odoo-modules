def pre_init_hook(env):
    """Reprendre la ligne d'export du contrat au lieu d'en créer une seconde.

    Jusqu'à 18.0.2.68.9, `hosting_management` déclarait cette ligne du modèle
    d'export « Services d'hébergement - Complet ». Renommer son identifiant XML
    garde l'enregistrement, sa place dans le modèle d'export, et évite que la
    montée suivante de `hosting_management` ne le supprime.
    """
    env.cr.execute(
        """
        UPDATE ir_model_data
           SET module = 'hosting_management_contract'
         WHERE module = 'hosting_management'
           AND name = 'export_line_service_contract'
           AND NOT EXISTS (
               SELECT 1 FROM ir_model_data
                WHERE module = 'hosting_management_contract'
                  AND name = 'export_line_service_contract')
        """
    )
