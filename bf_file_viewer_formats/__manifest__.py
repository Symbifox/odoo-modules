{
    "name": "File Viewer - More Audio and Video Formats",
    "summary": "Play OGG, Opus, FLAC, WAV, M4A and AAC attachments in Odoo's file "
               "viewer, next to the MP3, MP4, WebM and MKV it already plays.",
    # 18.0.1.0.0 : le visionneur d'Odoo 18 ne
    #   reconnaît que quatre types (web/.../file_viewer/file_model.js, getter
    #   `isVideo`) : un FLAC ou un WAV joint au chatter s'ouvrait en
    #   téléchargement. Ce module élargit la liste, rien d'autre : la lecture
    #   reste celle du navigateur, dans la même balise <video> qu'Odoo emploie
    #   déjà pour le MP3.
    "version": "18.0.1.0.0",
    "category": "Productivity",
    "website": "https://symbifox.com",
    "author": "Les services de consultation Blue Fox, Inc.",
    "license": "LGPL-3",
    "depends": ["mail"],
    "assets": {
        "web.assets_backend": [
            "bf_file_viewer_formats/static/src/formats.js",
        ],
        "web.assets_unit_tests": [
            "bf_file_viewer_formats/static/tests/formats.test.js",
        ],
    },
    "installable": True,
    "application": False,
    "auto_install": False,
}
