# -*- coding: utf-8 -*-
"""Le lieu et la description d'Odoo rejoignent Nextcloud (2.29.0).

Les retouches de la 2.25 portaient les dates, le titre, le
statut, la disponibilité, la confidentialité et les étiquettes — pas le lieu ni
la description. Sur un événement passé par la lecture (`x_sync_source =
nextcloud`, ce que la lecture écrit AUSSI sur ce qu'Odoo a créé), un lieu
changé dans Odoo n'y arrivait donc jamais, et le lien d'une salle de visio
créée après l'événement non plus.

La ressource d'essai porte ce qu'Odoo ne modélise pas : une alarme posée au
téléphone (avec sa propre DESCRIPTION), une propriété X- de client, un
X-ALT-DESC en Html, et un LOCATION avec son paramètre de langue.
"""

from datetime import datetime

from odoo.tests import tagged

from .test_retouche import VTZ, BaseRetouche, _prop, _vevents

AVEC_LIEU = """BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//Sabre//Sabre VObject 4.5.6//EN
%s
BEGIN:VEVENT
UID:simple-essai
DTSTAMP:20261010T214200Z
CREATED:20261010T214200Z
SUMMARY:RÉSERVÉ si Alex souhaite déplacer statutaire
DTSTART;TZID=America/Toronto:20261013T160000
DTEND;TZID=America/Toronto:20261013T170000
LOCATION;LANGUAGE=fr-CA:Ancien bureau
DESCRIPTION:Ancien ordre du jour
X-ALT-DESC;FMTTYPE=text/html:<b>Ancien ordre du jour</b>
SEQUENCE:2
X-MOZ-GENERATION:3
BEGIN:VALARM
ACTION:DISPLAY
TRIGGER:-PT15M
DESCRIPTION:Rappel posé au téléphone
END:VALARM
END:VEVENT
END:VCALENDAR
""" % VTZ


@tagged("post_install", "-at_install", "calendar_nextcloud_sync", "lieu_description")
class TestLieuEtDescription(BaseRetouche):

    def _event(self, **vals):
        event = self._simple_nextcloud()
        if vals:
            event.with_context(skip_nc_sync=True).write(vals)
        return event

    def test_le_lieu_change_dans_odoo_repart(self):
        """⚠️ ROUGE sur la 18.0.2.28.0 : rien ne partait."""
        magasin = self._magasin(**{self.url_simple: AVEC_LIEU})
        event = self._event()
        event.write({"location": "Salle du conseil, 2e étage"})
        self.assertEqual(len(magasin.puts), 1)
        corps = magasin.puts[0][1]
        (bloc,) = _vevents(corps)
        self.assertEqual(
            _prop(bloc, "LOCATION"),
            ["LOCATION;LANGUAGE=fr-CA:Salle du conseil\\, 2e étage"],
            "le lieu part échappé, et garde le paramètre de langue de la ligne "
            "qu'il remplace",
        )
        # Ce qu'Odoo ne modélise pas reste là.
        self.assertIn("X-MOZ-GENERATION:3", corps)
        self.assertIn("DESCRIPTION:Rappel posé au téléphone", corps)
        self.assertEqual(_prop(bloc, "DESCRIPTION"), ["DESCRIPTION:Ancien ordre du jour"])

    def test_la_jumelle_apple_du_lieu_part_avec_lui(self):
        """Apple Calendar PRÉFÈRE X-APPLE-STRUCTURED-LOCATION pour l'itinéraire.

        Laissée en place, l'iPhone router encore vers l'ancienne adresse.
        """
        avec_apple = AVEC_LIEU.replace(
            "LOCATION;LANGUAGE=fr-CA:Ancien bureau",
            "LOCATION;LANGUAGE=fr-CA:Ancien bureau\n"
            'X-APPLE-STRUCTURED-LOCATION;VALUE=URI;X-TITLE="Ancien bureau":'
            "geo:45.5017,-73.5673")
        magasin = self._magasin(**{self.url_simple: avec_apple})
        event = self._event()
        event.write({"location": "Salle du conseil"})
        self.assertEqual(len(magasin.puts), 1)
        corps = magasin.puts[0][1]
        self.assertIn("LOCATION;LANGUAGE=fr-CA:Salle du conseil", corps)
        self.assertNotIn("X-APPLE-STRUCTURED-LOCATION", corps)

    def test_le_lieu_efface_dans_odoo_disparait(self):
        magasin = self._magasin(**{self.url_simple: AVEC_LIEU})
        event = self._event(location="Ancien bureau")
        event.write({"location": ""})
        self.assertEqual(len(magasin.puts), 1)
        (bloc,) = _vevents(magasin.puts[0][1])
        self.assertFalse(
            _prop(bloc, "LOCATION"),
            "un lieu effacé dans Odoo doit disparaître de Nextcloud, sinon il "
            "revient à la lecture suivante",
        )

    def test_le_lien_de_visio_sert_de_lieu(self):
        """Un rendez-vous laisse `location` vide et range le lien ailleurs."""
        magasin = self._magasin(**{self.url_simple: AVEC_LIEU})
        event = self._event()
        event.write({"videocall_location": "https://talk.example.test/call/abc"})
        self.assertEqual(len(magasin.puts), 1)
        (bloc,) = _vevents(magasin.puts[0][1])
        self.assertEqual(
            _prop(bloc, "LOCATION"),
            ["LOCATION;LANGUAGE=fr-CA:https://talk.example.test/call/abc"],
        )

    def test_la_description_part_en_texte_brut_sans_sa_jumelle_html(self):
        magasin = self._magasin(**{self.url_simple: AVEC_LIEU})
        event = self._event()
        event.write({"description": "<p>Nouvel ordre du jour</p><p>Deux points</p>"})
        self.assertEqual(len(magasin.puts), 1)
        corps = magasin.puts[0][1]
        (bloc,) = _vevents(corps)
        self.assertEqual(
            _prop(bloc, "DESCRIPTION"),
            ["DESCRIPTION:Nouvel ordre du jour\\nDeux points"],
            "RFC 5545 : DESCRIPTION est du texte, pas du Html",
        )
        self.assertFalse(
            _prop(bloc, "X-ALT-DESC"),
            "la jumelle en Html, qu'un client affiche À LA PLACE de "
            "DESCRIPTION, montrerait l'ancien texte",
        )
        self.assertIn("DESCRIPTION:Rappel posé au téléphone", corps)
        self.assertEqual(
            _prop(bloc, "LOCATION"), ["LOCATION;LANGUAGE=fr-CA:Ancien bureau"],
            "une description changée ne touche pas au lieu",
        )

    def test_altrep_ne_suit_pas_la_description_reecrite(self):
        """⚠️ ROUGE sans le filtre : Outlook afficherait l'ancien texte.

        ALTREP pointe une AUTRE représentation de la valeur, qu'un client qui
        l'honore affiche à la place du texte. Reporté sur une description
        neuve, il la contredirait.
        """
        avec_altrep = AVEC_LIEU.replace(
            "DESCRIPTION:Ancien ordre du jour",
            'DESCRIPTION;ALTREP="cid:ancien-html";LANGUAGE=fr-CA:Ancien ordre du jour')
        magasin = self._magasin(**{self.url_simple: avec_altrep})
        event = self._event()
        event.write({"description": "<p>Nouvel ordre du jour</p>"})
        self.assertEqual(len(magasin.puts), 1)
        (bloc,) = _vevents(magasin.puts[0][1])
        (ligne,) = _prop(bloc, "DESCRIPTION")
        self.assertNotIn("ALTREP", ligne.upper())
        self.assertIn(
            "LANGUAGE=fr-CA", ligne,
            "les autres paramètres, eux, suivent la ligne qu'ils décrivaient",
        )

    def test_le_titre_seul_ne_touche_ni_le_lieu_ni_la_description(self):
        magasin = self._magasin(**{self.url_simple: AVEC_LIEU})
        event = self._event()
        event.write({"name": "Statutaire déplacée"})
        self.assertEqual(len(magasin.puts), 1)
        corps = magasin.puts[0][1]
        (bloc,) = _vevents(corps)
        self.assertEqual(_prop(bloc, "LOCATION"), ["LOCATION;LANGUAGE=fr-CA:Ancien bureau"])
        self.assertEqual(_prop(bloc, "DESCRIPTION"), ["DESCRIPTION:Ancien ordre du jour"])
        self.assertIn("X-ALT-DESC;FMTTYPE=text/html:<b>Ancien ordre du jour</b>", corps)
