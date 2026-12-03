"""Ce que le manifeste doit garantir pour une installation sur base NEUVE.

Le banc de référence est une copie de la production : un identifiant de menu y existe déjà, et une
vue chargée avant son menu parent y passait. Sur une base vide, le chargement s'arrête. Cet essai
lit le manifeste et ses fichiers, sans base de données particulière.
"""
import os
import re

from odoo.modules import module as odoo_module
from odoo.tests import TransactionCase, tagged
from odoo.tools import file_open

# Ce qui ÉTEND le helpdesk : un `_inherit` qui le nomme (chaîne, liste ou tuple, à quelque
# rang que ce soit) ou une référence à un identifiant de helpdesk_mgmt.
EXTENDS_HELPDESK = re.compile(
    r"""_inherit\s*=\s*(?:['"]helpdesk\.|[\[(][^\])]*?['"]helpdesk\.)|helpdesk_mgmt\.""")


@tagged("post_install", "-at_install")
class TestManifest(TransactionCase):

    def _xml_files(self):
        manifest = odoo_module.get_manifest("bf_gamification")
        return [name for name in manifest["data"] if name.endswith(".xml")]

    def test_a_menu_parent_is_loaded_before_its_children(self):
        defined, problems = {}, []
        for index, name in enumerate(self._xml_files()):
            with file_open("bf_gamification/%s" % name) as handle:
                source = handle.read()
            for match in re.finditer(r'<(?:menuitem|record)\b[^>]*\bid="([^"]+)"', source):
                defined.setdefault(match.group(1), (index, match.start()))
            for match in re.finditer(r'<menuitem\b[^>]*\bparent="([^".]+)"', source):
                parent = match.group(1)
                if parent not in defined or defined[parent] > (index, match.start()):
                    problems.append("%s : parent « %s » défini après, ou absent" % (name, parent))
        self.assertFalse(problems, "\n".join(problems))

    def test_every_data_file_exists(self):
        manifest = odoo_module.get_manifest("bf_gamification")
        for name in manifest["data"]:
            with file_open("bf_gamification/%s" % name) as handle:
                self.assertTrue(handle.read(), name)

    def test_fox_quest_does_not_extend_the_helpdesk(self):
        # helpdesk_mgmt est sous AGPL-3 ; ce qui l'étend vit dans le pont
        # bf_gamification_helpdesk, et le cœur, sous BUSL, n'en dépend pas.
        manifest = odoo_module.get_manifest("bf_gamification")
        self.assertNotIn("helpdesk_mgmt", manifest["depends"])
        path = odoo_module.get_module_path("bf_gamification")
        offenders, read = [], 0
        for folder, _dirs, files in os.walk(path):
            # Chemin RELATIF au module : un dossier parent nommé « tests » ne doit pas tout
            # exclure. Les essais et les migrations nomment le helpdesk sans l'étendre.
            relative = os.path.relpath(folder, path)
            if relative.split(os.sep)[0] in ("tests", "migrations"):
                continue
            for name in files:
                if name.endswith((".py", ".xml")) and name != "__manifest__.py":
                    with open(os.path.join(folder, name), encoding="utf-8") as handle:
                        read += 1
                        if EXTENDS_HELPDESK.search(handle.read()):
                            offenders.append(os.path.join(relative, name))
        self.assertGreater(read, 20, "la sonde n'a presque rien lu")
        self.assertFalse(offenders, offenders)

    def test_the_helpdesk_probe_sees_every_inherit_form(self):
        for source in ("_inherit = 'helpdesk.ticket'",
                       "_inherit = ['helpdesk.ticket', 'mail.thread']",
                       '_inherit = ["mail.thread", "helpdesk.ticket"]',
                       '_inherit = ("helpdesk.ticket",)',
                       '<field name="stage_id" ref="helpdesk_mgmt.stage_done"/>'):
            self.assertTrue(EXTENDS_HELPDESK.search(source), source)
        for source in ("_inherit = 'project.task'",
                       "_inherit = ['mail.thread', 'project.task']\nsource = 'helpdesk.x'",
                       "('helpdesk', 'Ticket')"):
            self.assertFalse(EXTENDS_HELPDESK.search(source), source)
