"""Allume la réparation automatique sur le détecteur des comptes archivés.

Le fichier de données du module est en ``noupdate="1"`` : le champ neuf y est posé
pour les installations NEUVES, et une montée ne le relit pas. Sans cette passe, la
base déjà installée garderait la réparation éteinte sans que personne le sache.

Idempotente, et muette sur une base où le détecteur n'existe pas : il n'y a rien ici
qui vaille de faire échouer une montée.

⚠️ Et une levée ici se REJOUE, contrairement à ce que disait ce commentaire : un
``post-migrate`` tourne dans la transaction de la montée, donc une exception annule la
montée entière et la version installée ne change pas — la prochaine passe repasse par
ici. C'est le ``end-migrate`` qui ne se rejoue pas, parce qu'il tourne après que la
montée est consignée.
"""


def migrate(cr, version):
    cr.execute("""
        UPDATE bf_irregularity_detector d
           SET auto_repair = true
          FROM ir_model_data m
         WHERE m.model = 'bf.irregularity.detector'
           AND m.module = 'bf_irregularity'
           AND m.name = 'detector_activity_inactive_user'
           AND d.id = m.res_id
           AND coalesce(d.auto_repair, false) = false
    """)
