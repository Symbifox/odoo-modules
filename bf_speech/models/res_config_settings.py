from odoo import _, api, fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    bf_speech_whisper_url = fields.Char(
        string="Service Whisper",
        config_parameter="bf_speech.whisper_url",
        help="Adresse du service ASR compatible openai-whisper-asr-webservice, "
             "sans /asr (ex. http://blue-fox-whisper:9000).",
    )
    bf_speech_whisper_fallback_url = fields.Char(
        string="Service de repli",
        config_parameter="bf_speech.whisper_fallback_url",
        help="Utilisé si le premier ne répond pas à la sonde. Laisser vide s'il "
             "n'y en a qu'un.",
    )
    bf_speech_language = fields.Char(
        string="Langue par défaut",
        config_parameter="bf_speech.language",
        default="fr",
    )
    bf_speech_initial_prompt = fields.Char(
        string="Amorce de vocabulaire",
        config_parameter="bf_speech.initial_prompt",
        help="Biaise la transcription vers un vocabulaire (noms propres, marques). "
             "⚠️ Whisper écorche les noms propres même ainsi : bon pour une dictée "
             "qu'on relit, jamais pour du verbatim.",
    )
    bf_speech_max_bytes = fields.Integer(
        string="Taille maximale (octets)",
        config_parameter="bf_speech.max_bytes",
        default=8 * 1024 * 1024,
    )
    bf_speech_timeout = fields.Integer(
        string="Délai maximal (s)",
        config_parameter="bf_speech.timeout",
        default=120,
    )
    bf_speech_primary_timeout = fields.Integer(
        string="Délai avant repli (s)",
        config_parameter="bf_speech.primary_timeout",
        default=60,
        help="Patience accordée au service primaire tant qu'un repli existe. "
             "Le service ASR sérialise ses requêtes : un primaire vivant mais "
             "occupé par une longue transcription fait attendre une dictée "
             "jusqu'au bout. Passé ce délai, on bascule sur le repli, qui a "
             "droit au délai maximal complet.",
    )

    @api.model
    def get_values(self):
        res = super().get_values()
        # Sans valeurs par défaut visibles, un réglage jamais enregistré s'affiche
        # à zéro et se lit comme « aucune limite ».
        ICP = self.env["ir.config_parameter"].sudo()
        res["bf_speech_max_bytes"] = int(
            ICP.get_param("bf_speech.max_bytes") or 8 * 1024 * 1024)
        res["bf_speech_timeout"] = int(ICP.get_param("bf_speech.timeout") or 120)
        res["bf_speech_primary_timeout"] = int(
            ICP.get_param("bf_speech.primary_timeout") or 60)
        return res

    def action_bf_speech_test(self):
        """Sonde le service configuré. Ne transcrit rien."""
        self.ensure_one()
        Transcriber = self.env["bf.speech.transcriber"]
        urls = Transcriber._settings()["urls"]
        if not urls:
            return self._bf_speech_notify("warning", _("Aucun service configuré."))
        etats = [
            "%s : %s" % (url, _("répond") if Transcriber._reachable(url) else _("muet"))
            for url in urls
        ]
        joignable = any(Transcriber._reachable(url) for url in urls)
        return self._bf_speech_notify(
            "success" if joignable else "danger", "\n".join(etats))

    def _bf_speech_notify(self, kind, message):
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {"type": kind, "message": message, "sticky": False},
        }
