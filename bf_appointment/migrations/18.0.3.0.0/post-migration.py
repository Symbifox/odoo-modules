"""La donnée d'accueil nomme l'action des types sous le préfixe du nouveau cœur.

L'étape « Create your first appointment type » (`data/bf_onboarding.xml`) est
`noupdate` : une montée ne réécrit pas sa `description`, qui porte
`[action:<module>.resource_booking_type_action]`. Après le passage du cœur à
`bf_booking`, l'ancien préfixe ne se résout plus, et le bouton
d'accueil retombe sur les réglages sans aucune erreur.

Le champ est traduisible : chaque langue stockée est réécrite séparément, en
écrivant le JSONB complet (passer par l'ORM n'écrirait qu'une langue). Rejouable :
une valeur qui porte déjà le nouveau préfixe ne contient plus l'ancien.

Salutation de l'invitation d'un invité. Quand on ne connaît pas
son nom, le nom d'un invité est la partie locale de son adresse, et le gabarit
saluait « Bonjour jdupont, ». Il salue maintenant par
`resource.booking.guest.bf_salutation_name()`, qui rend "" dans ce cas. Le gabarit
est `noupdate` : chaque langue stockée est réécrite ici, sur la seule formule
d'origine (`<mot> <t t-out="object.name or ''"/>,`) ; un corps retouché à la main
garde sa rédaction, et le journal le dit. Rejouable : la formule réécrite ne
correspond plus.
"""
import json
import logging
import re

_logger = logging.getLogger(__name__)

ANCIEN = "[action:" + "resource" + "_booking."
NOUVEAU = "[action:bf_booking."


SALUTATION = re.compile(r"""(\w+) <t t-out="object\.name or ''"\s*/>,""")
SALUTATION_NEUVE = (
    r'''<t t-set="nom" t-value="object.bf_salutation_name()"/>'''
    r'''\1<t t-if="nom"> <t t-out="nom"/></t>,'''
)


def _salutation_des_invites(cr):
    cr.execute(
        """
        SELECT gabarit.id, gabarit.body_html
          FROM mail_template AS gabarit
          JOIN ir_model_data AS donnee
            ON donnee.model = 'mail.template' AND donnee.res_id = gabarit.id
         WHERE donnee.module = 'bf_appointment'
           AND donnee.name = 'mail_template_guest_invitation'
        """
    )
    for gabarit_id, corps in cr.fetchall():
        corps = corps or {}
        neuf = {}
        for langue, valeur in corps.items():
            neuf[langue] = SALUTATION.sub(SALUTATION_NEUVE, valeur or "", count=1)
        changees = sorted(k for k in corps if neuf[k] != corps[k])
        laissees = sorted(
            k for k in corps
            if neuf[k] == corps[k] and "bf_salutation_name" not in (corps[k] or "")
        )
        if changees:
            cr.execute(
                "UPDATE mail_template SET body_html = %s::jsonb WHERE id = %s",
                (json.dumps(neuf), gabarit_id),
            )
        _logger.info(
            "bf_appointment 18.0.3.0.0 : salutation de l'invitation d'un invité "
            "(gabarit %s) réécrite en %s ; laissée telle quelle en %s",
            gabarit_id, changees or "aucune langue", laissees or "aucune langue",
        )


def migrate(cr, version):
    if not version:
        return
    _salutation_des_invites(cr)
    cr.execute(
        """
        UPDATE onboarding_onboarding_step AS etape
           SET description = (
                   SELECT jsonb_object_agg(
                              langue, replace(valeur, %(ancien)s, %(nouveau)s)
                          )
                     FROM jsonb_each_text(etape.description) AS t(langue, valeur)
               )
         WHERE etape.description::text LIKE %(motif)s
        RETURNING etape.id
        """,
        {
            "ancien": ANCIEN,
            "nouveau": NOUVEAU,
            "motif": "%" + ANCIEN.replace("_", r"\_").replace("[", r"\[") + "%",
        },
    )
    ids = [row[0] for row in cr.fetchall()]
    _logger.info(
        "bf_appointment 18.0.3.0.0 : préfixe d'action réécrit sur %d étape(s) "
        "d'accueil %s",
        len(ids),
        ids,
    )
