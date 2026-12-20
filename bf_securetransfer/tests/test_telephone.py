"""Le lien de secours et les noms de fichiers se coupent sur un téléphone."""
import importlib.util
import os

from odoo.tests import TransactionCase, tagged

GABARITS = ("mail_template_transfer_link", "mail_template_secure_message",
            "mail_template_transfer_receipt")


def _migration():
    chemin = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                          "migrations", "18.0.1.29.1", "end-migrate.py")
    spec = importlib.util.spec_from_file_location("_mig_bf_securetransfer_18_0_1_29_1", chemin)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@tagged("post_install", "-at_install")
class TestTelephone(TransactionCase):

    def test_chaque_langue_coupe_le_lien(self):
        for nom in GABARITS:
            template = self.env.ref("bf_securetransfer.%s" % nom)
            self.env.cr.execute("SELECT body_html FROM mail_template WHERE id = %s", [template.id])
            for lang, corps in self.env.cr.fetchone()[0].items():
                with self.subTest(gabarit=nom, lang=lang):
                    if nom == "mail_template_transfer_receipt":
                        # Depuis 18.0.1.30.0, l'accusé à l'expéditeur ne porte plus de lien.
                        self.assertNotIn('t-out="share"', corps)
                    else:
                        self.assertIn('t-out="share" style="word-break:break-word;'
                                      'overflow-wrap:anywhere;"', corps)
                    if nom != "mail_template_secure_message":
                        self.assertIn('overflow-wrap:anywhere;" t-out="f.filename"', corps)

    def test_migration_recrit_une_fois(self):
        mig = _migration()
        avant = ('<td style="padding:6px 0; border-bottom:1px solid #eef1f4;" t-out="f.filename"/>'
                 '<p>Copiez ce lien :<br><a t-att-href="share" t-out="share"></a></p>')
        attendus = mig.GABARITS["bf_securetransfer.mail_template_transfer_link"]
        apres = mig.recrire(avant, attendus)
        self.assertEqual(apres.count("overflow-wrap:anywhere"), 2)
        self.assertIsNone(mig.recrire(apres, attendus), "rejouée, elle ne change rien")

    def test_migration_ne_double_pas_un_style(self):
        """Un lien de secours déjà stylé par le locataire n'est pas une ancre : rien n'est
        récrit (un second attribut `style` casserait le rendu du gabarit)."""
        mig = _migration()
        attendus = mig.GABARITS["bf_securetransfer.mail_template_secure_message"]
        self.assertIsNone(mig.recrire(
            '<a t-att-href="share" t-out="share" style="color:red"></a>', attendus))
        self.assertIn('t-out="share" style="word-break', mig.recrire(
            '<a t-att-href="share" t-out="share"/>', attendus))

    def test_migration_laisse_un_gabarit_retouche(self):
        mig = _migration()
        attendus = mig.GABARITS["bf_securetransfer.mail_template_transfer_link"]
        # Le lien de secours retiré à la main : rien n'est récrit.
        self.assertIsNone(mig.recrire(
            '<td style="padding:6px 0; border-bottom:1px solid #eef1f4;" t-out="f.filename"/>',
            attendus))
