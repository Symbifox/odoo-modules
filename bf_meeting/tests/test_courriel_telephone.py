"""Le courriel d'ordre du jour tient sur un téléphone."""

import importlib.util
import re
from pathlib import Path

from odoo.tests import TransactionCase, tagged


def _migration():
    path = (Path(__file__).resolve().parent.parent
            / "migrations" / "18.0.3.78.2" / "post-migrate.py")
    spec = importlib.util.spec_from_file_location("bf_meeting_mig_3_78_2", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@tagged('post_install', '-at_install')
class TestCourrielTelephone(TransactionCase):

    def test_aucune_colonne_fixe_dans_l_odj(self):
        """Les en-têtes des tableaux n'imposent plus de largeur en pixels, en aucune langue."""
        template = self.env.ref('bf_meeting.meeting_agenda_mail_template')
        self.env.cr.execute("SELECT body_html FROM mail_template WHERE id = %s", [template.id])
        corps = self.env.cr.fetchone()[0]
        for lang, body in corps.items():
            with self.subTest(lang=lang):
                self.assertFalse(re.findall(r'<th [^>]*width:\s*\d+px', body), lang)
                self.assertEqual(body.count('font-weight:600; width:24%;'), 2, lang)

    def test_migration_recrit_puis_se_tait(self):
        mig = _migration()
        avant = ''.join('<th style="%s">x</th>' % a
                        for a, _n, attendu in mig.REMPLACEMENTS for _ in range(attendu))
        apres = mig.rewrite_body(avant)
        for ancien, _nouveau, _n in mig.REMPLACEMENTS:
            self.assertNotIn(ancien, apres)
        self.assertEqual(apres.count('width:24%;'), 2)
        self.assertEqual(apres.count('padding:8px 6px;'), 16)
        self.assertIsNone(mig.rewrite_body(apres), "une deuxième passe ne récrit rien")

    def test_migration_laisse_un_gabarit_retouche(self):
        """Une ancre en trop ou en moins : la traduction reste telle quelle."""
        mig = _migration()
        ancien = mig.REMPLACEMENTS[0][0]
        self.assertIsNone(mig.rewrite_body('<th style="%s">#</th>' % ancien))
