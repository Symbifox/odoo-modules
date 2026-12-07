"""Fin d'appel du softphone : qui a raccroché, pourquoi, et ce que le média faisait.

Des appels coupaient sans que rien ne dise de quel côté. Le central ne consigne pas les BYE, et JsSIP raccroche AUSSI tout
seul quand la connexion audio du navigateur échoue (cause « RTP Timeout ») : vu
du central, ce BYE ressemble trait pour trait à un clic sur « Raccrocher ».

Le navigateur, lui, le sait. Ces champs gardent ce qu'il rapporte à la fin de
chaque appel passé par le softphone : l'origine et la cause que JsSIP donne, et
un relevé du média (paquets reçus et envoyés toutes les 2 s, états ICE, onglet
caché ou visible, réseau perdu ou revenu). Aucune adresse IP n'y est gardée :
seulement le TYPE des candidats ICE (relay/udp, host…).
"""

from odoo import fields, models


class CallArchiveCall(models.Model):
    _inherit = "call.archive.call"

    softphone_end_originator = fields.Selection(
        [
            ("local", "This phone"),
            ("remote", "The other party"),
            ("system", "The connection"),
        ],
        string="Ended by",
        readonly=True,
        help="Which side ended the call, as reported by the softphone (JsSIP). "
             "« This phone » also covers an automatic hang-up when the audio "
             "connection failed: read the end cause.",
    )
    softphone_end_cause = fields.Char(
        string="End cause",
        readonly=True,
        help="JsSIP's end cause, in English: Terminated (normal hang-up), "
             "RTP Timeout (audio connection lost), Connection Error, and so on.",
    )
    softphone_diagnostic = fields.Text(
        string="Softphone diagnostic",
        readonly=True,
        help="JSON report sent by the browser at the end of the call: ICE states, "
             "packets received and sent every 2 seconds, tab and network events.",
    )
