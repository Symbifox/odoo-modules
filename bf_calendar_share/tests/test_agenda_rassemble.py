# -*- coding: utf-8 -*-
"""Agenda rassemblé : blocs fusionnés et choix d'agendas.

Les modules d'agendas (Odoo, abonnements, Nextcloud) ont leurs propres essais ;
ici, ``_bf_sources`` est remplacé pour juger le mécanisme commun seul, quel que
soit ce qui est installé sur la base.
"""

from datetime import timedelta
from unittest.mock import patch

import pytz

from odoo import fields
from odoo.tests import TransactionCase, new_test_user, tagged


@tagged("post_install", "-at_install", "bf_calendar_share")
class TestAgendaRassemble(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(cls.env.context, tracking_disable=True,
                                       no_mail_to_attendees=True, skip_nc_sync=True))
        cls.proprio = new_test_user(cls.env, login="proprio_rassemble", groups="base.group_user",
                                    tz="America/Toronto")
        cls.collegue = new_test_user(cls.env, login="collegue_rassemble", groups="base.group_user")
        # Demain 14 h UTC (10 h à Toronto) : loin de minuit, les blocs restent dans la journée.
        cls.t0 = (fields.Datetime.now() + timedelta(days=1)).replace(hour=14, minute=0, second=0,
                                                                     microsecond=0)
        E = cls.env["calendar.event"].with_user(cls.proprio)
        h = timedelta(hours=1)
        cls.a = E.create({"name": "Client Alpha", "start": cls.t0, "stop": cls.t0 + h})
        cls.b = E.create({"name": "Client Beta", "start": cls.t0 + h / 2, "stop": cls.t0 + 2 * h})
        cls.c = E.create({"name": "Client Gamma", "start": cls.t0 + 2 * h, "stop": cls.t0 + 3 * h})
        cls.d = E.create({"name": "Client Delta", "start": cls.t0 + 5 * h, "stop": cls.t0 + 6 * h})
        cls.libre = E.create({"name": "Plage libre", "show_as": "free",
                              "start": cls.t0 + 7 * h, "stop": cls.t0 + 8 * h})
        cls.autrui = cls.env["calendar.event"].with_user(cls.collegue).create({
            "name": "Comité du collègue", "privacy": "public",
            "start": cls.t0 + 10 * h, "stop": cls.t0 + 11 * h,
            "partner_ids": [(6, 0, (cls.collegue.partner_id | cls.proprio.partner_id).ids)]})
        cls.Link = cls.env["bf.calendar.share.link"].with_user(cls.proprio)

    def _lien(self, **vals):
        return self.Link.create(dict({"name": "Cabinet", "level": "freebusy"}, **vals))

    def _sources(self, fonction):
        # Sur la classe du REGISTRE : les modules d'agendas installés surchargent
        # _bf_sources et ajouteraient sinon leurs familles par super().
        return patch.object(type(self.env["bf.calendar.share.link"]), "_bf_sources", fonction)

    # -- GR1 : blocs fusionnés au niveau « disponibilités » ------------------

    def test_ics_disponibilites_fusionne_les_rencontres(self):
        with self._sources(lambda self: []):
            corps = self._lien(bf_scope_restricted=False)._bf_ics()
        # Alpha, Beta, Gamma se touchent : un bloc de 14 h à 17 h ; Delta à part ;
        # le comité du collègue à part ; la plage libre absente.
        self.assertEqual(corps.count("BEGIN:VEVENT"), 3)
        jour = self.t0.strftime("%Y%m%d")
        self.assertIn("DTSTART:%sT140000Z" % jour, corps)
        self.assertIn("DTEND:%sT170000Z" % jour, corps)
        for nom in ("Alpha", "Beta", "Gamma", "Delta", "Comité", "Plage libre"):
            self.assertNotIn(nom, corps)
        self.assertNotIn("CLASS:", corps)
        self.assertNotIn("X-SYMBIFOX-IMPORTED", corps)

    def test_uid_d_un_bloc_stable_quand_il_s_allonge(self):
        with self._sources(lambda self: []):
            lien = self._lien(bf_scope_restricted=False)
            avant = [l for l in lien._bf_ics().splitlines() if l.startswith("UID:")]
            self.c.stop = self.c.stop + timedelta(minutes=30)
            apres = [l for l in lien._bf_ics().splitlines() if l.startswith("UID:")]
        self.assertEqual(avant, apres)

    def test_autres_niveaux_inchanges(self):
        with self._sources(lambda self: []):
            corps = self._lien(level="titles", bf_scope_restricted=False)._bf_ics()
        for nom in ("Client Alpha", "Client Beta", "Client Gamma", "Client Delta", "Plage libre"):
            self.assertIn(nom, corps)

    def test_page_disponibilites_fusionnee(self):
        with self._sources(lambda self: []):
            jours = self._lien(bf_scope_restricted=False)._bf_jours_pour_la_page()
        lignes = [l for _j, ls in jours for l in ls]
        heures = [h for h, _v in lignes]
        tz = pytz.timezone("America/Toronto")
        debut = pytz.utc.localize(self.t0).astimezone(tz)
        fin = pytz.utc.localize(self.t0 + timedelta(hours=3)).astimezone(tz)
        self.assertIn("%s – %s" % (debut.strftime("%H:%M"), fin.strftime("%H:%M")), heures)
        self.assertEqual(len(lignes), 3)
        self.assertTrue(all(v["occupe"] for _h, v in lignes))

    def test_freebusy_inchange(self):
        with self._sources(lambda self: []):
            corps = self._lien(bf_scope_restricted=False)._bf_freebusy()
        jour = self.t0.strftime("%Y%m%d")
        self.assertIn("FREEBUSY;FBTYPE=BUSY:%sT140000Z/%sT170000Z" % (jour, jour), corps)
        self.assertEqual(corps.count("FREEBUSY;"), 3)

    # -- le choix d'agendas, mécanisme commun ---------------------------------

    def _source_par_nom(self, noms):
        """Une famille factice : range les rencontres dont le nom commence par « Client »."""
        def sources(link):
            return [{"priorite": 50, "range": [("name", "=like", "Client%")],
                     "hors": [("name", "not like", "Client%")],
                     "montre": [("name", "in", noms)]}]
        return sources

    def test_choix_ne_montre_que_les_coches(self):
        with self._sources(self._source_par_nom(["Client Alpha"])):
            corps = self._lien(level="titles", include_unfiled=False)._bf_ics()
        self.assertIn("Client Alpha", corps)
        for nom in ("Client Beta", "Client Gamma", "Client Delta", "Plage libre"):
            self.assertNotIn(nom, corps)
        # Les rencontres d'un collègue ne suivent pas le choix (sous-déclaration).
        self.assertIn("Comité du collègue", corps)

    def test_hors_de_tout_agenda(self):
        with self._sources(self._source_par_nom([])):
            corps = self._lien(level="titles", include_unfiled=True)._bf_ics()
        self.assertIn("Plage libre", corps)
        self.assertNotIn("Client Alpha", corps)

    def test_choix_eteint_montre_tout(self):
        with self._sources(self._source_par_nom([])):
            corps = self._lien(level="titles", bf_scope_restricted=False, include_unfiled=False)._bf_ics()
        for nom in ("Client Alpha", "Client Delta", "Plage libre"):
            self.assertIn(nom, corps)

    def test_sans_famille_ni_hors_agenda_rien_des_siennes(self):
        with self._sources(lambda self: []):
            corps = self._lien(level="titles", include_unfiled=False)._bf_ics()
        self.assertNotIn("Client Alpha", corps)
        self.assertIn("Comité du collègue", corps)

    def test_premiere_famille_juge(self):
        # Deux familles rangent Alpha : la plus précise (priorité basse) le cache,
        # la seconde le montrerait.
        def sources(link):
            return [
                {"priorite": 10, "range": [("name", "=", "Client Alpha")],
                 "hors": [("name", "!=", "Client Alpha")], "montre": [("id", "=", 0)]},
                {"priorite": 20, "range": [("name", "=like", "Client%")],
                 "hors": [("name", "not like", "Client%")], "montre": [("name", "=like", "Client%")]},
            ]
        with self._sources(sources):
            corps = self._lien(level="titles", include_unfiled=False)._bf_ics()
        self.assertNotIn("Client Alpha", corps)
        self.assertIn("Client Beta", corps)

    def test_soustraire(self):
        from datetime import datetime as dt
        S = type(self.env["bf.calendar.share.link"])._bf_soustraire
        def h(n):
            return dt(2027, 1, 4, n)
        self.assertEqual(S([(h(9), h(12))], [(h(10), h(11))]), [(h(9), h(10)), (h(11), h(12))])
        self.assertEqual(S([(h(9), h(12))], [(h(8), h(13))]), [])
        self.assertEqual(S([(h(9), h(12))], [(h(8), h(10)), (h(11), h(13))]), [(h(10), h(11))])
        self.assertEqual(S([(h(9), h(10)), (h(14), h(15))], [(h(10), h(14))]),
                         [(h(9), h(10)), (h(14), h(15))])
        self.assertEqual(S([(h(9), h(12))], []), [(h(9), h(12))])
