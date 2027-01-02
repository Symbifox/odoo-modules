"""Dictée — sélection d'adresse, garde-fous, et le piège du 307.

Aucun test ne parle à un vrai Whisper : `requests` est remplacé par des doubles.
Ce qu'on éprouve n'est pas que la transcription marche, c'est que le service ne
bascule pas sur un repli en silence et qu'un envoi aberrant est refusé tôt.
"""

from unittest.mock import patch

import requests

from odoo.exceptions import UserError
from odoo.tests.common import TransactionCase, tagged

from ..models import transcriber as transcriber_module


class FakeResponse:
    def __init__(self, status_code=200, text="bonjour le monde"):
        self.status_code = status_code
        self.text = text

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError("HTTP %s" % self.status_code)


@tagged("post_install", "-at_install")
class TestSpeechTranscriber(TransactionCase):

    def setUp(self):
        super().setUp()
        transcriber_module._HITS.clear()
        self.Transcriber = self.env["bf.speech.transcriber"]
        self.ICP = self.env["ir.config_parameter"].sudo()
        self.ICP.set_param("bf_speech.whisper_url", "http://gpu:9000")
        self.ICP.set_param("bf_speech.whisper_fallback_url", "http://cpu:9000")

    # ── Sonde ─────────────────────────────────────────────────────────
    def test_probe_accepts_the_307(self):
        """whisper-asr-webservice répond 307 vers /docs sur GET / : exiger 200
        ferait échouer la primaire à tous les coups, en silence."""
        with patch.object(requests, "get", return_value=FakeResponse(307)):
            self.assertTrue(self.Transcriber._reachable("http://gpu:9000"))

    def test_probe_refuses_a_server_error(self):
        with patch.object(requests, "get", return_value=FakeResponse(502)):
            self.assertFalse(self.Transcriber._reachable("http://gpu:9000"))

    def test_probe_refuses_an_unreachable_host(self):
        with patch.object(requests, "get", side_effect=requests.ConnectionError()):
            self.assertFalse(self.Transcriber._reachable("http://gpu:9000"))

    # ── Choix de l'adresse ────────────────────────────────────────────
    def test_primary_wins_when_it_answers(self):
        with patch.object(self.Transcriber.__class__, "_reachable", return_value=True):
            self.assertEqual(
                self.Transcriber._order_urls(["http://gpu:9000", "http://cpu:9000"]),
                ["http://gpu:9000", "http://cpu:9000"])

    def test_mute_primary_is_dropped_from_the_order(self):
        with patch.object(self.Transcriber.__class__, "_reachable", return_value=False):
            self.assertEqual(
                self.Transcriber._order_urls(["http://gpu:9000", "http://cpu:9000"]),
                ["http://cpu:9000"])

    def test_single_endpoint_is_never_probed(self):
        """Sonder la seule adresse ne ferait que changer une erreur visible en
        repli muet : on la tente, et l'échec se voit."""
        with patch.object(self.Transcriber.__class__, "_reachable") as probe:
            self.assertEqual(
                self.Transcriber._order_urls(["http://cpu:9000"]), ["http://cpu:9000"])
            probe.assert_not_called()

    # ── Repli à l'ENVOI, pas seulement à la sonde ─────────────────────
    def test_a_primary_that_times_out_hands_over_to_the_fallback(self):
        """Le cas qui a motivé le repli : le service ASR sérialise ses requêtes,
        donc un primaire occupé répond à la sonde et fait quand même attendre."""
        answers = [requests.Timeout(), FakeResponse()]

        def post(*args, **kwargs):
            answer = answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer

        with patch.object(requests, "post", side_effect=post) as spy, \
                patch.object(self.Transcriber.__class__, "_reachable", return_value=True):
            text = self.Transcriber.transcribe(b"des octets")
        self.assertEqual(text, "bonjour le monde")
        self.assertEqual(
            [call.args[0] for call in spy.call_args_list],
            ["http://gpu:9000/asr", "http://cpu:9000/asr"])

    def test_the_fallback_gets_the_full_patience_and_the_primary_does_not(self):
        """Attendre deux minutes un GPU coincé PUIS le repli, c'est deux minutes
        de trop pour une phrase de six secondes."""
        self.ICP.set_param("bf_speech.timeout", "120")
        self.ICP.set_param("bf_speech.primary_timeout", "60")
        answers = [requests.Timeout(), FakeResponse()]

        def post(*args, **kwargs):
            answer = answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer

        with patch.object(requests, "post", side_effect=post) as spy, \
                patch.object(self.Transcriber.__class__, "_reachable", return_value=True):
            self.Transcriber.transcribe(b"des octets")
        self.assertEqual(
            [call.kwargs["timeout"] for call in spy.call_args_list], [60, 120])

    def test_a_lone_endpoint_keeps_the_full_patience(self):
        self.ICP.set_param("bf_speech.whisper_fallback_url", "")
        self.ICP.set_param("bf_speech.timeout", "120")
        self.ICP.set_param("bf_speech.primary_timeout", "60")
        with patch.object(requests, "post", return_value=FakeResponse()) as spy:
            self.Transcriber.transcribe(b"des octets")
        self.assertEqual(spy.call_args.kwargs["timeout"], 120)

    def test_every_endpoint_failing_still_raises(self):
        with patch.object(requests, "post", side_effect=requests.Timeout()), \
                patch.object(self.Transcriber.__class__, "_reachable", return_value=True):
            with self.assertRaises(UserError):
                self.Transcriber.transcribe(b"des octets")

    # ── Garde-fous ────────────────────────────────────────────────────
    def test_refuses_an_empty_recording(self):
        with self.assertRaises(UserError):
            self.Transcriber.transcribe(b"")

    def test_refuses_an_oversized_recording(self):
        self.ICP.set_param("bf_speech.max_bytes", "1024")
        with self.assertRaises(UserError):
            self.Transcriber.transcribe(b"x" * 2048)

    def test_refuses_when_no_service_is_configured(self):
        self.ICP.set_param("bf_speech.whisper_url", "")
        self.ICP.set_param("bf_speech.whisper_fallback_url", "")
        self.assertFalse(self.Transcriber.is_configured())
        with self.assertRaises(UserError):
            self.Transcriber.transcribe(b"des octets")

    def test_throttle_stops_a_loop(self):
        with patch.object(requests, "post", return_value=FakeResponse()), \
                patch.object(self.Transcriber.__class__, "_reachable", return_value=True):
            for _i in range(transcriber_module._MAX):
                self.Transcriber.transcribe(b"des octets")
            with self.assertRaises(UserError):
                self.Transcriber.transcribe(b"des octets")

    # ── Appel au service ──────────────────────────────────────────────
    def test_sends_the_expected_request(self):
        with patch.object(requests, "post", return_value=FakeResponse()) as post, \
                patch.object(self.Transcriber.__class__, "_reachable", return_value=True):
            text = self.Transcriber.transcribe(b"des octets", filename="a.m4a")
        self.assertEqual(text, "bonjour le monde")
        self.assertEqual(post.call_args.args[0], "http://gpu:9000/asr")
        params = post.call_args.kwargs["params"]
        self.assertEqual(params["task"], "transcribe")
        self.assertEqual(params["output"], "txt")
        # Anti-hallucination : sans VAD, Whisper invente des phrases sur du silence.
        self.assertEqual(params["vad_filter"], "true")
        self.assertEqual(post.call_args.kwargs["files"]["audio_file"][0], "a.m4a")

    def test_accepts_base64_from_an_rpc_caller(self):
        """Sur XML-RPC, du binaire arrive en base64 — la convention Odoo."""
        import base64
        with patch.object(requests, "post", return_value=FakeResponse()) as post, \
                patch.object(self.Transcriber.__class__, "_reachable", return_value=True):
            self.Transcriber.transcribe(base64.b64encode(b"des octets").decode())
        self.assertEqual(post.call_args.kwargs["files"]["audio_file"][1], b"des octets")

    def test_refuses_a_string_that_is_not_base64(self):
        with self.assertRaises(UserError):
            self.Transcriber.transcribe("ceci n'est pas du son !!")

    def test_language_argument_overrides_the_default(self):
        self.ICP.set_param("bf_speech.language", "fr")
        with patch.object(requests, "post", return_value=FakeResponse()) as post, \
                patch.object(self.Transcriber.__class__, "_reachable", return_value=True):
            self.Transcriber.transcribe(b"des octets", language="en")
        self.assertEqual(post.call_args.kwargs["params"]["language"], "en")

    def test_service_failure_says_so_without_leaking_the_address(self):
        with patch.object(requests, "post", side_effect=requests.ConnectionError()), \
                patch.object(self.Transcriber.__class__, "_reachable", return_value=True):
            with self.assertRaises(UserError) as caught:
                self.Transcriber.transcribe(b"des octets")
        self.assertNotIn("gpu:9000", str(caught.exception))


@tagged("post_install", "-at_install")
class TestSpeechLanguage(TransactionCase):
    """La messagerie vocale demande la détection de langue."""

    def setUp(self):
        super().setUp()
        transcriber_module._HITS.clear()
        self.Transcriber = self.env["bf.speech.transcriber"]
        ICP = self.env["ir.config_parameter"].sudo()
        ICP.set_param("bf_speech.whisper_url", "http://cpu:9000")
        ICP.set_param("bf_speech.whisper_fallback_url", "")
        ICP.set_param("bf_speech.language", "fr")

    def _params(self, **kw):
        with patch.object(requests, "post", return_value=FakeResponse()) as post:
            self.Transcriber.transcribe(b"RIFFxxxxWAVE", "m.wav", **kw)
        return post.call_args.kwargs["params"]

    def test_auto_sends_no_language(self):
        self.assertNotIn("language", self._params(language="auto"))

    def test_default_keeps_the_configured_language(self):
        self.assertEqual(self._params()["language"], "fr")

    def test_explicit_language_wins(self):
        self.assertEqual(self._params(language="en")["language"], "en")
