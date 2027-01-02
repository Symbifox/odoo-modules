"""Le gabarit d'avis (noupdate) s'adresse à la personne sollicitée.

`object.partner_id` (le client du projet, souvent la société) devient
`(object.bf_cx_rating_partner_id or object.partner_id)` dans le destinataire, la
langue, la salutation et le lien de désabonnement, dans toutes les langues du
corps. Un gabarit déjà repris, ou retouché au point de ne plus nommer
`object.partner_id`, n'est pas touché.
"""

ANCIEN = "object.partner_id"
NOUVEAU = "(object.bf_cx_rating_partner_id or object.partner_id)"


def migrate(cr, version):
    cr.execute("""
        SELECT t.id FROM mail_template t
          JOIN ir_model_data d ON d.model = 'mail.template' AND d.res_id = t.id
         WHERE d.module = 'bf_cx_meeting' AND d.name = 'mail_template_meeting_rating'
    """)
    row = cr.fetchone()
    if not row:
        return
    tid = row[0]
    for col in ("partner_to", "lang"):
        cr.execute(
            f"UPDATE mail_template SET {col} = replace({col}, %s, %s) "
            f"WHERE id = %s AND {col} LIKE %s AND {col} NOT LIKE %s",
            (ANCIEN, NOUVEAU, tid, "%object.partner_id%", "%bf_cx_rating_partner_id%"))
    cr.execute("""
        UPDATE mail_template t
           SET body_html = (SELECT jsonb_object_agg(k, replace(v, %s, %s))
                              FROM jsonb_each_text(t.body_html) AS e(k, v))
         WHERE t.id = %s AND t.body_html::text NOT LIKE %s
    """, (ANCIEN, NOUVEAU, tid, "%bf_cx_rating_partner_id%"))
