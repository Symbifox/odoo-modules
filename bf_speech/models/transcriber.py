"""Transcription audio par un service Whisper ASR compatible OpenAI.

Le service visé est `openai-whisper-asr-webservice` (celui qui sert déjà le
Meeting Processor) : `POST {url}/asr?task=transcribe&language=fr&output=txt`,
fichier en multipart sous le champ `audio_file`.

Deux adresses sont acceptées : une primaire (GPU) et un repli (CPU). La primaire
est SONDÉE avant l'envoi, jamais la dernière de la liste — sonder la dernière ne
servirait qu'à transformer une panne en silence.

⚠️ La sonde ne suffit pas à elle seule. Le service ASR sérialise ses requêtes
derrière un verrou de modèle : pendant qu'une rencontre de treize minutes se
transcrit, le service répond parfaitement à la sonde et fait pourtant attendre
une dictée de six secondes jusqu'au délai maximal. Un primaire vivant mais
occupé est le cas courant, pas l'exception — l'ENVOI bascule donc lui aussi,
sur délai comme sur erreur, et pas seulement la sonde.
"""

import base64
import binascii
import logging
import time

import requests

from odoo import api, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

# Une dictée n'est pas une rencontre : quelques secondes à quelques minutes.
# Les valeurs par défaut refusent tout de suite ce qui ne peut pas en être une.
_DEFAULT_MAX_BYTES = 8 * 1024 * 1024
_DEFAULT_TIMEOUT = 120
_PROBE_TIMEOUT = 3
# Patience accordée à une adresse qui a un repli derrière elle. Le délai complet
# n'a de sens que pour la DERNIÈRE : attendre deux minutes un GPU coincé derrière
# une rencontre, puis vingt secondes de plus sur le CPU, c'est deux minutes de
# trop pour une phrase de six secondes. Sur GPU, une dictée de trente secondes
# se transcrit en quelques secondes ; soixante est large sans être une attente.
_DEFAULT_PRIMARY_TIMEOUT = 60

# Étranglement en mémoire, par utilisateur et par travailleur. Le coût ici est du
# temps GPU/CPU, pas de la donnée : il s'agit d'arrêter une boucle, pas de compter.
_HITS = {}
_MAX = 60
_WINDOW = 300.0


class SpeechThrottled(UserError):
    """Trop de dictées d'affilée : ce n'est pas un échec du son. Une tâche
    planifiée attend et réessaie au lieu de compter un essai."""


class SpeechTranscriber(models.AbstractModel):
    _name = "bf.speech.transcriber"
    _description = "Transcription audio (Whisper ASR)"

    # ------------------------------------------------------------------
    @api.model
    def _settings(self):
        ICP = self.env["ir.config_parameter"].sudo()
        return {
            "urls": [
                url for url in (
                    (ICP.get_param("bf_speech.whisper_url") or "").strip(),
                    (ICP.get_param("bf_speech.whisper_fallback_url") or "").strip(),
                ) if url
            ],
            "language": (ICP.get_param("bf_speech.language") or "fr").strip(),
            "initial_prompt": (ICP.get_param("bf_speech.initial_prompt") or "").strip(),
            "max_bytes": int(ICP.get_param("bf_speech.max_bytes") or _DEFAULT_MAX_BYTES),
            "timeout": int(ICP.get_param("bf_speech.timeout") or _DEFAULT_TIMEOUT),
            "primary_timeout": int(
                ICP.get_param("bf_speech.primary_timeout") or _DEFAULT_PRIMARY_TIMEOUT),
        }

    @api.model
    def is_configured(self):
        """Vrai si une dictée peut aboutir. Sert à masquer le micro côté client."""
        return bool(self._settings()["urls"])

    # ------------------------------------------------------------------
    @api.model
    def _reachable(self, url):
        """Sonde de santé. ⚠️ `whisper-asr-webservice` répond **307** vers /docs
        sur `GET /` : exiger 200 fait échouer la sonde à tous les coups et bascule
        tout sur le repli en silence. Suivre la redirection, accepter < 400."""
        try:
            response = requests.get(url, timeout=_PROBE_TIMEOUT, allow_redirects=True)
        except requests.RequestException:
            return False
        return response.status_code < 400

    @api.model
    def _order_urls(self, urls):
        """Les adresses à tenter, dans l'ordre, muettes d'abord écartées.

        Tout sauf la dernière est sondée ; la dernière reste dans la liste quoi
        qu'il arrive, pour qu'un parc entièrement à terre rende une erreur
        visible plutôt qu'un silence.
        """
        vivantes = [url for url in urls[:-1] if self._reachable(url)]
        muettes = [url for url in urls[:-1] if url not in vivantes]
        for url in muettes:
            _logger.info("bf_speech: %s ne répond pas, on passe au suivant", url)
        return vivantes + [urls[-1]]

    # ------------------------------------------------------------------
    @staticmethod
    def _human_size(octets):
        """Taille lisible. Une limite affichée « 0 Mo » ne dit rien à personne."""
        if octets >= 1024 * 1024:
            return "%.1f Mo" % (octets / (1024 * 1024))
        return "%d ko" % max(1, octets // 1024)

    @api.model
    def transcribe(self, data, filename="dictee.m4a", language=None):
        """Octets audio → texte. Lève un UserError lisible par un téléphone.

        ``language="auto"`` n'envoie aucune langue : Whisper la détecte. ⚠️ Une
        langue épinglée ne borne pas la transcription, elle TRADUIT un audio
        tenu dans l'autre langue (faux verbatim plausible). La dictée garde la
        langue réglée ; un message vocal, qui peut être dans l'une ou l'autre,
        passe ``"auto"``.
        """
        settings = self._settings()
        if not settings["urls"]:
            raise UserError("La dictée n'est pas configurée sur cette instance.")
        if isinstance(data, str):
            # Sur XML-RPC / JSON-RPC, tout binaire voyage en base64 : c'est la
            # convention Odoo pour les champs binaires, donc ce que passera une
            # intégration. Le contrôleur mobile, lui, remet les octets du
            # téléversement tels quels.
            try:
                data = base64.b64decode(data, validate=True)
            except (binascii.Error, ValueError) as exc:
                raise UserError("Son illisible.") from exc
        if not data:
            raise UserError("Aucun son reçu.")
        if len(data) > settings["max_bytes"]:
            raise UserError(
                "Dictée trop longue (%s, maximum %s)."
                % (self._human_size(len(data)), self._human_size(settings["max_bytes"])))
        self._throttle()

        params = {
            "task": "transcribe",
            "output": "txt",
            # Coupe les silences : sans ça, Whisper hallucine des phrases dans le
            # vide (générique de fin, remerciements) sur un enregistrement calme.
            "vad_filter": "true",
        }
        langue = language or settings["language"]
        if langue != "auto":
            params["language"] = langue
        if settings["initial_prompt"]:
            params["initial_prompt"] = settings["initial_prompt"]

        urls = self._order_urls(settings["urls"])
        derniere = None
        for rang, url in enumerate(urls):
            dernier_recours = rang == len(urls) - 1
            patience = settings["timeout"] if dernier_recours else min(
                settings["timeout"], settings["primary_timeout"])
            started = time.monotonic()
            try:
                response = requests.post(
                    "%s/asr" % url.rstrip("/"),
                    params=params,
                    files={"audio_file": (filename, data)},
                    timeout=patience,
                )
                response.raise_for_status()
            except requests.Timeout as exc:
                derniere = ("La transcription a été trop longue.", exc)
            except requests.RequestException as exc:
                # L'adresse interne du service n'a rien à faire sur un téléphone.
                derniere = ("Le service de transcription est injoignable.", exc)
            else:
                text = (response.text or "").strip()
                _logger.info(
                    "bf_speech: %d octets transcrits en %.1f s par %s (%d caractères)",
                    len(data), time.monotonic() - started, url, len(text))
                return text
            # Le repli est muet côté résultat : sans cette ligne, une dictée
            # servie par le CPU de secours ne se distingue en RIEN d'une dictée
            # servie par le GPU, et une panne du primaire peut durer des jours
            # sans que personne la voie.
            _logger.warning(
                "bf_speech: %s a échoué après %.1f s (%s)%s",
                url, time.monotonic() - started, derniere[1],
                " — plus de repli" if dernier_recours else " — on passe au suivant")
        raise UserError(derniere[0]) from derniere[1]

    # ------------------------------------------------------------------
    @api.model
    def _throttle(self):
        uid = self.env.uid
        now = time.monotonic()
        hits = [t for t in _HITS.get(uid, []) if now - t < _WINDOW]
        if len(hits) >= _MAX:
            raise SpeechThrottled("Trop de dictées d'affilée — réessaie dans un moment.")
        hits.append(now)
        _HITS[uid] = hits
