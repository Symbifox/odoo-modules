"""18.0.1.7.3 : la note de vérification d'un lien devient un résultat neutre (`link_result`),
rendu en texte à la lecture, dans la langue du lecteur.

Les notes d'avant étaient du texte, écrit dans la langue du travail planifié (français ou anglais,
selon la version) : on en retrouve le résultat. Une note qui ne se reconnaît pas devient un motif de
refus, affiché tel quel. La colonne `link_note` reste en place, inutilisée.
"""


def migrate(cr, version):
    if not version:
        return
    cr.execute("""SELECT 1 FROM information_schema.columns
                  WHERE table_name = 'bf_bookmark' AND column_name = 'link_note'""")
    if not cr.fetchone():
        return
    cr.execute("ALTER TABLE bf_bookmark ADD COLUMN IF NOT EXISTS link_result varchar")
    cr.execute(r"""
        UPDATE bf_bookmark SET link_result = CASE
            WHEN link_note ~ '^(statut|status) [0-9]+$'
                THEN 'status:' || substring(link_note from '[0-9]+$')
            WHEN link_note IN ('injoignable', 'unreachable') THEN 'unreachable'
            WHEN link_note ~ '^(non vérifiée|non vérifié|not checked) \(.*\)$'
                THEN 'not_checked:' || substring(link_note from '\((.*)\)$')
            ELSE 'refused:' || link_note
        END
        WHERE link_note IS NOT NULL AND link_note <> '' AND link_result IS NULL""")
