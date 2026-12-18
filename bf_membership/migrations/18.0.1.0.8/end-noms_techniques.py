"""Nom de la séquence des numéros de membre en anglais, et langue du rappel.

`ir.sequence.name` n'est pas traduisible en Odoo 18 : le catalogue ne peut rien
pour lui, et la séquence est `noupdate`, donc la montée ne relit pas le fichier.
On renomme SEULEMENT si la base porte encore le nom français livré : un nom
retouché par le locataire reste le sien.

Langue du rappel de renouvellement : avant la bascule, un membre SANS langue lisait la
source, française ; elle est anglaise désormais. Le gabarit (noupdate) se replie donc sur
la langue de l'association, si sa langue porte encore l'expression livrée.
"""
import logging

_logger = logging.getLogger(__name__)

NOMS = {
    "seq_member_number": ("Numéro de membre", "Member number"),
}


LANGUE_RAPPEL = ("{{ object.partner_id.lang }}",
                 "{{ object.partner_id.lang or object.company_id.partner_id.lang }}")


def migrate(cr, version):
    if not version:
        return
    ancienne, neuve = LANGUE_RAPPEL
    cr.execute(
        """
        UPDATE mail_template t SET lang = %s
          FROM ir_model_data d
         WHERE d.module = 'bf_membership' AND d.name = 'mail_template_renewal_reminder'
           AND d.model = 'mail.template' AND d.res_id = t.id AND t.lang = %s
        """,
        (neuve, ancienne),
    )
    _logger.info("bf_membership: langue du rappel %s", "repliée sur l'association" if cr.rowcount
                 else "laissée telle quelle (retouchée, ou déjà repliée)")
    for xmlid, (francais, anglais) in NOMS.items():
        cr.execute(
            """
            UPDATE ir_sequence s SET name = %s
              FROM ir_model_data d
             WHERE d.module = 'bf_membership' AND d.name = %s
               AND d.model = 'ir.sequence' AND d.res_id = s.id
               AND s.name = %s
            """,
            (anglais, xmlid, francais),
        )
        if cr.rowcount:
            _logger.info("bf_membership: séquence %s renommée en anglais", xmlid)
        else:
            _logger.info("bf_membership: séquence %s laissée telle quelle "
                         "(nom retouché, ou déjà anglais)", xmlid)
