"""Second facteur exige a l'inscription d'un poste (18.0.2.15.1).

Avec « MFA required to enrol a machine » allume, /me et /enroll exigent `mfa`
dans la revendication `amr` du jeton d'acces (un JWT, lu apres que userinfo l'a
accepte : Authentik ne rend pas `amr` par userinfo). Ce qui est garde ici :

- ce qui passe : `amr` en liste ou en chaine seule portant `mfa` ;
- ce qui est refuse (403 « second factor required ») : mot de passe seul, liste
  vide, revendication absente, chaine sans `mfa`, objet, jeton opaque ;
- le refus de /enroll tombe AVANT l'enrolement : aucune fiche, aucun sequestre ;
- l'interrupteur coupe, un jeton opaque passe comme avant ;
- /machine n'est pas concerne (personne devant le poste a la synchro) ;
- un compte portail lit toujours « non autorise », pas « second facteur » ;
- le poste garde trace de l'`amr` de son enrolement.
"""

import base64
import json

from odoo.tests import tagged

from .test_access_hardening import _PHRASE, _HttpBase, _users

_ME = "/api/v1/policy/me"
_ENROLL = "/api/v1/policy/enroll"
_JANE = {"email": "jane.doe@example.test"}


def _jwt(claims):
    body = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode()
    return "e30." + body.rstrip("=") + ".sig"


def _token(**claims):
    return _jwt(dict({"aud": "blue-fox-os", "azp": "blue-fox-os"}, **claims))


# Valeurs d'`amr` qui ne prouvent PAS un second facteur. None = absente.
_SANS_MFA = (["pwd"], [], None, "pwd", {"mfa": True}, ["pwd", "notmfa"],
             "pwd mfa", 1)


@tagged("post_install", "-at_install")
class TestMfaAtEnrolment(_HttpBase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.org.write({"mfa_required": True})
        cls.jane, cls.john = _users(
            cls.env, cls.company,
            ("Jane Doe", "jane.doe@example.test", "base.group_user"),
            ("John Doe", "john.doe@example.test", "base.group_portal"))
        cls.Machine = cls.env["bf.policy.machine"].with_context(active_test=False)
        cls.env.flush_all()

    def _bearer(self, amr):
        return _token() if amr is None else _token(amr=amr)

    def _machines(self, uuid):
        self.env.invalidate_all()
        return self.Machine.search([("machine_uuid", "=", uuid)])

    # --- /me ----------------------------------------------------------------
    def test_me_accepts_mfa_in_a_list_or_alone(self):
        for amr in (["pwd", "mfa"], ["mfa"], "mfa"):
            resp = self._call(_ME, _JANE, bearer=self._bearer(amr))
            self.assertEqual(resp.status_code, 200, amr)
            self.assertEqual(resp.json()["user"]["login"], "jane.doe@example.test")

    def test_me_refuses_a_token_without_mfa(self):
        for amr in _SANS_MFA:
            resp = self._call(_ME, _JANE, bearer=self._bearer(amr))
            self.assertEqual(resp.status_code, 403, amr)
            self.assertEqual(resp.json(), {"error": "second factor required"}, amr)

    def test_me_refuses_an_opaque_token(self):
        resp = self._call(_ME, _JANE, bearer="jeton-opaque")
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(resp.json(), {"error": "second factor required"})

    def test_the_refusal_is_logged_with_user_and_ip(self):
        with self.assertLogs("odoo.addons.bf_policy.controllers.main", "WARNING") as logs:
            self._call(_ME, _JANE, bearer=self._bearer(["pwd"]))
        line = next(m for m in logs.output if "second factor required" in m)
        self.assertIn("jane.doe@example.test", line)
        self.assertIn("ip=", line)
        self.assertIn("pwd", line)

    # --- /enroll ------------------------------------------------------------
    def test_enroll_refused_without_mfa_creates_nothing(self):
        for i, amr in enumerate(_SANS_MFA + ("opaque",)):
            uuid = f"mfa-refus-{i:04d}"
            bearer = "jeton-opaque" if amr == "opaque" else self._bearer(amr)
            resp = self._call(_ENROLL, _JANE, bearer=bearer, body={
                "machine_uuid": uuid, "hostname": "bf-jane",
                "disk_passphrase": _PHRASE})
            self.assertEqual(resp.status_code, 403, amr)
            self.assertEqual(resp.json(), {"error": "second factor required"}, amr)
            self.assertFalse(self._machines(uuid), amr)

    def test_enroll_refused_does_not_touch_an_existing_machine(self):
        machine, token = self.Machine._enrol(
            self.org, self.jane, "mfa-existante-01", "bf-jane", amr="pwd, mfa")
        self.env.flush_all()
        resp = self._call(_ENROLL, _JANE, bearer=self._bearer(["pwd"]), body={
            "machine_uuid": "mfa-existante-01", "hostname": "bf-autre"})
        self.assertEqual(resp.status_code, 403)
        machine.invalidate_recordset()
        self.assertEqual(machine.hostname, "bf-jane")
        self.assertEqual(self.Machine._authenticate(token), machine,
                         "le jeton du poste ne doit pas avoir tourne")

    def test_enroll_with_mfa_enrols_and_records_the_amr(self):
        resp = self._call(_ENROLL, _JANE, bearer=self._bearer(["pwd", "mfa"]), body={
            "machine_uuid": "mfa-accepte-0001", "hostname": "bf-jane",
            "disk_passphrase": _PHRASE})
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()["disk_escrowed"])
        machine = self._machines("mfa-accepte-0001")
        self.assertEqual(len(machine), 1)
        self.assertEqual(machine.enrol_amr, "pwd, mfa")

    # --- interrupteur coupe -------------------------------------------------
    def test_switch_off_lets_an_opaque_token_through(self):
        self.org.write({"mfa_required": False})
        self.env.flush_all()
        self.assertEqual(self._call(_ME, _JANE, bearer="jeton-opaque").status_code, 200)
        self.assertEqual(
            self._call(_ME, _JANE, bearer=self._bearer(["pwd"])).status_code, 200)
        resp = self._call(_ENROLL, _JANE, bearer="jeton-opaque", body={
            "machine_uuid": "mfa-coupe-00001", "hostname": "bf-jane"})
        self.assertEqual(resp.status_code, 200)
        machine = self._machines("mfa-coupe-00001")
        self.assertTrue(machine)
        self.assertFalse(machine.enrol_amr)

    # --- /machine -----------------------------------------------------------
    def test_machine_sync_is_not_concerned(self):
        _machine, token = self.Machine._enrol(
            self.org, self.jane, "mfa-synchro-0001", "bf-jane")
        self.env.flush_all()
        resp = self._call("/api/v1/policy/machine", bearer=f"bfos-machine {token}")
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()["policies"]["mfa_required"])

    # --- ordre des refus ----------------------------------------------------
    def test_a_portal_user_without_mfa_reads_not_authorized(self):
        for path in (_ME, _ENROLL):
            resp = self._call(path, {"email": "john.doe@example.test"},
                              bearer=self._bearer(["pwd"]),
                              body=None if path == _ME else {
                                  "machine_uuid": "mfa-portail-0001"})
            self.assertEqual(resp.status_code, 403, path)
            self.assertEqual(resp.json(),
                             {"error": "user not authorized to provision"}, path)

    def test_an_unknown_token_is_still_401(self):
        resp = self._call(_ME, None, bearer=self._bearer(["pwd"]))
        self.assertEqual(resp.status_code, 401)
