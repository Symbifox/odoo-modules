# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
"""L'agent Windows, éprouvé par le réseau.

Ce que le serveur doit savoir faire pour lui, et qu'il ne savait pas :
recevoir `package_manager = winget` (refusé en silence jusqu'ici), l'écrire sur
le relevé autant que sur le système, et garder ensemble les deux côtés d'un
double amorçage, que Linux et Windows identifient par le même UUID matériel.
"""

import json
import uuid

from odoo.tests import HttpCase, tagged

BASE = "/symbifox/patch/v1"


def _releve_windows(**over):
    """Un relevé tel que symbifox-hostd.ps1 l'envoie, champ pour champ."""
    body = {
        "agent_version": "1.2.0",
        "os_family": "windows",
        "hostname": "POSTE-WIN",
        "os_release": "Windows 11 Professionnel 24H2",
        "kernel_running": "10.0.26100.4349",
        "kernel_installed": "10.0.26100.4349",
        "boot_time": "2026-12-05 14:02:11",
        "reboot_required": False,
        "reboot_pending_since": None,
        "reboot_packages": "",
        "package_manager": "winget",
        "pending_known": True,
        "pending_count": 3,
        "pending_security_count": 1,
        "auto_update_mode": "all",
        "auto_update_detail": "Windows Update automatique, réglage par défaut",
        "disk_root_pct": 41,
        "disk_boot_pct": 41,
        "os_support_end": None,
        "os_support_state": "unknown",
        "apply_allowed": False,
        "packages": [
            {"name": "2026-12 Mise à jour cumulative pour Windows 11 (KB5072033)",
             "version_candidate": "KB5072033", "origin": "Windows Update",
             "is_security": True},
            {"name": "Mozilla.Firefox", "version_installed": "145.0",
             "version_candidate": "146.0.1", "origin": "winget (winget)",
             "is_security": False},
            {"name": "7zip.7zip", "version_installed": "24.09",
             "version_candidate": "25.01", "origin": "winget (winget)",
             "is_security": False},
        ],
        "sources": {"windows_update": "ok", "winget": "ok"},
    }
    body.update(over)
    return body


@tagged("post_install", "-at_install")
class TestAgentWindows(HttpCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.partner = cls.env["res.partner"].create({
            "name": "Client Windows essai", "is_company": True,
        })
        cls.endpoint = cls.env["hosting.endpoint"].create({
            "name": "win-essai", "partner_id": cls.partner.id,
        })

    def _post(self, path, body, token=None):
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return self.url_open(BASE + path, data=json.dumps(body).encode(),
                             headers=headers)

    def _code(self, endpoint=None):
        endpoint = endpoint or self.endpoint
        endpoint.action_generate_enrol_code()
        return endpoint.sudo().agent_enrol_code

    def _enrol(self, endpoint=None, os_family="windows", machine_uuid=None):
        endpoint = endpoint or self.endpoint
        response = self._post("/enrol", {
            "code": self._code(endpoint),
            "machine_id": uuid.uuid4().hex,
            "machine_uuid": machine_uuid,
            "os_family": os_family,
            "hostname": "POSTE-WIN" if os_family == "windows" else "poste-linux",
        })
        return response

    def _systems(self, endpoint=None):
        endpoint = endpoint or self.endpoint
        return self.env["bf.patch.system"].search(
            [("endpoint_id", "=", endpoint.id)])

    # ------------------------------------------------------------------
    def test_un_releve_windows_arrive_avec_son_gestionnaire(self):
        """🔴 Avant l'agent Windows, `winget` n'était pas dans la liste du contrôleur :
        le champ tombait en silence, et le relevé arrivait sans gestionnaire.
        Et s'il avait passé, le RELEVÉ, dont la sélection ne connaissait pas
        winget, aurait levé à l'écriture."""
        token = self._enrol().json()["token"]
        response = self._post("/report", _releve_windows(), token=token)
        self.assertEqual(response.status_code, 200, response.text)
        system = self._systems()
        system.invalidate_recordset()
        self.assertEqual(system.os_family, "windows")
        self.assertEqual(system.package_manager, "winget")
        self.assertEqual(system.pending_count, 3)
        self.assertEqual(system.pending_security_count, 1)
        self.assertEqual(system.os_support_state, "unknown")
        report = self.env["bf.patch.report"].search(
            [("system_id", "=", system.id)], order="id desc", limit=1)
        self.assertEqual(report.package_manager, "winget")
        self.assertEqual(len(report.package_ids), 3)
        self.assertEqual(
            sorted(report.package_ids.filtered("is_security").mapped("origin")),
            ["Windows Update"])

    def test_une_source_muette_rend_la_machine_aveugle(self):
        """winget absent sous SYSTEM : l'agent envoie pending_known = false.
        Le serveur ne doit afficher ni zéro ni vert."""
        token = self._enrol().json()["token"]
        response = self._post("/report", _releve_windows(
            pending_known=False, pending_count=0, pending_security_count=0,
            packages=[], sources={"windows_update": "ok", "winget": "échec"},
        ), token=token)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertFalse(response.json()["pending_known"])
        system = self._systems()
        system.invalidate_recordset()
        self.assertFalse(system.pending_known)
        self.assertEqual(system.patch_state, "blind")

    def test_les_deux_cotes_d_un_double_amorcage_restent_sur_une_fiche(self):
        """Le Linux et le Windows d'un même portable lisent le MÊME UUID
        matériel. L'agent Windows le met en minuscules, comme Linux le lit :
        sur la même fiche, le second enrôlement passe, et la fiche porte deux
        systèmes."""
        machine = str(uuid.uuid4())
        linux = self._enrol(os_family="linux", machine_uuid=machine)
        self.assertEqual(linux.status_code, 200, linux.text)
        windows = self._enrol(os_family="windows", machine_uuid=machine)
        self.assertEqual(windows.status_code, 200, windows.text)
        self.assertEqual(sorted(self._systems().mapped("os_family")),
                         ["linux", "windows"])

    def test_le_meme_materiel_sur_une_autre_fiche_est_refuse(self):
        machine = str(uuid.uuid4())
        self.assertEqual(
            self._enrol(machine_uuid=machine).status_code, 200)
        autre = self.env["hosting.endpoint"].create({
            "name": "win-essai-jumeau", "partner_id": self.partner.id,
        })
        response = self._enrol(endpoint=autre, machine_uuid=machine)
        self.assertEqual(response.status_code, 403)
        self.assertIn("win-essai", response.json()["error"])
