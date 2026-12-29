"""18.0.1.3.0: the client is printed under a frozen legal and trade name.

Agreements already sent, signed, in force or ended printed the contact's name
until now. Freeze that name on both fields, so that giving the contact a legal
name later never rewrites what the client agreed to (« doing business as »
appears only when the two differ).
"""


def migrate(cr, version):
    if not version:
        return
    cr.execute(
        """
        UPDATE bf_agreement a
           SET partner_legal_name = p.name,
               partner_trade_name = p.name
          FROM res_partner p
         WHERE p.id = a.partner_id
           AND a.state NOT IN ('draft', 'cancelled')
           AND a.partner_legal_name IS NULL
        """
    )
