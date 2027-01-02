# Dictation (`bf_speech`)

Speech-to-text for mobile clients: the phone records, sends the audio, and gets
the text back. The target service is an
[openai-whisper-asr-webservice](https://github.com/ahmetoner/whisper-asr-webservice)
instance.

## Why a separate module

The mobile app has two independent halves, messages (`bf_sms_archive`) and email
(`bf_email_management`), and each must stay installable and publishable on its
own. Depending on one would leave the other without dictation. This module
therefore depends only on `base` and **recognises the device token of whichever
half is installed**, at request time. A token whose user is archived or a portal
user is refused.

## REST surface

| Route | Effect |
| --- | --- |
| `GET /bf_speech/mobile/v1/ping` | `{ok, version, enabled}`; `enabled` is false when no service is configured |
| `POST /bf_speech/mobile/v1/transcribe` | multipart `audio` (+ optional `language`) → `{ok, text}` |

Errors come back as a 400 with a readable sentence (too long, unrecognised
format, service unreachable, throttled), never a code the phone has to decode.

## Configuration

Settings → **Dictée** (dictation): service address, fallback address, language,
vocabulary prompt, maximum size and timeouts. The **Tester le service** button
probes without transcribing anything.

The address must be reachable **from the Odoo container**. When the Whisper
service runs in Docker on the same host, attach the Odoo container to that
service's network (`docker network connect <network> <odoo-container>` works
live, without a restart).

## Two traps

- ⚠️ **The health probe must follow the 307.** `whisper-asr-webservice` answers
  **307** (to `/docs`) on `GET /`. Requiring a 200 fails the primary every time
  and silently sends everything to the fallback. Here: `allow_redirects` and
  `< 400`.
- ⚠️ **The last address of the list is never probed.** Probing the only address
  left would just turn a visible error into a silent fallback.

## What dictation is not

⚠️ Whisper **mangles proper names**, vocabulary prompt or not. It is good for a
text you reread before sending; it is worth nothing as a verbatim record.
`vad_filter` is on by default: without it, a quiet recording produces invented
sentences (thanks, closing credits).

## Changelog

- **18.0.1.2.0**: `language="auto"` sends no language, and Whisper detects it (a voicemail may be
  in either language). ⚠️ A pinned language does not bound the transcription: it **translates**
  audio spoken in the other language into a plausible false verbatim. Dictation keeps the
  configured language. Too many dictations in a row raise `SpeechThrottled` (a `UserError`), so a
  caller such as a scheduled job can wait and retry instead of counting a failed attempt.

## Requirements

`base`. The device tokens come from `bf_sms_archive` or `bf_email_management`,
whichever is installed.

## Languages

The source strings are French: the module reads in French as shipped.

## Licence

LGPL-3, see `LICENSE`.
