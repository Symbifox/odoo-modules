# -*- coding: utf-8 -*-
"""Le lien vers l'ordre du jour dans la copie Google (2.32.0).

Google n'a pas d'équivalent de la propriété URL d'un VEVENT : le lien part en
dernière ligne de la description. Quatre choses se mesurent ici.

1. La poussée complète (événement né dans Odoo) porte la ligne, et seulement
   quand TOUS les invités sont internes : un événement Google paraît dans
   l'agenda de chaque invité qui utilise Google. C'est l'inverse de la porte de
   la copie Nextcloud (2.30.0), et un essai le fige.
2. 🔴 La ligne ne revient jamais dans la fiche Odoo : la lecture entrante la
   retire avant de comparer à l'écho.
3. 🔴 Le point d'entrée. Lier un OdJ n'écrit aucun champ de ``calendar.event`` :
   sans l'aiguillage Google de ``_bf_nc_pousser_url``, rien ne partirait, et
   les essais 1 et 2 passeraient sur une ligne qu'aucune rencontre ne reçoit.
4. Le patch ciblé ne touche qu'à ``description``, se lit contre ce que porte
   GOOGLE, ne part pas quand rien ne change, et n'empêche jamais d'enregistrer
   un ordre du jour.
5. 🔴 La porte se relit sur la copie de GOOGLE : un invité
   que Google seul connaît, un organisateur du dehors ou un agenda secondaire
   retirent la ligne, à la poussée complète, au patch ciblé et à la passe
   entrante.
"""

from unittest.mock import patch

from odoo import Command, fields
from odoo.tests import tagged

from .test_google_source import BaseGoogle

BASE = "https://odoo.test.invalid"


class _Requete:
    def __init__(self, reponse):
        self.reponse = reponse

    def execute(self):
        if isinstance(self.reponse, Exception):
            raise self.reponse
        return self.reponse


class _FauxGoogle:
    """`events().get/patch/insert` sur UN événement distant, dont on lit la description."""

    def __init__(self, description="", status="confirmed", leve=None,
                 invites=(), organisateur=None):
        self.distant = {
            "description": description, "status": status,
            "attendees": [{"email": c} for c in invites],
            "organizer": organisateur or {"self": True},
        }
        self.patchs = []
        self.gets = []
        self.leve = leve

    def events(self):
        return self

    def get(self, **kw):
        self.gets.append(kw)
        return _Requete(self.leve or dict(self.distant))

    def patch(self, **kw):
        self.patchs.append(kw)
        if "description" in kw["body"]:
            self.distant["description"] = kw["body"]["description"]
        return _Requete({"id": kw.get("eventId"), "etag": '"2"'})

    def insert(self, **kw):
        self.patchs.append(kw)
        return _Requete({"id": "g-insert", "etag": '"1"'})


@tagged("calendar_nextcloud_sync", "odj_google", "post_install", "-at_install")
class TestOdjGoogle(BaseGoogle):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env["ir.config_parameter"].sudo().set_param("web.base.url", BASE)
        cls.collegue = cls.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Collègue essai",
            "login": "collegue@essai.invalid",
            "email": "collegue@essai.invalid",
        })

    # -- outillage ----------------------------------------------------------

    def setUp(self):
        super().setUp()
        if "meeting.agenda" not in self.env:
            self.skipTest("bf_meeting absent : pas d'ordre du jour à relier")

    def _event(self, invites=None, source="odoo", gid="g-essai", **vals):
        event = self._ne_dans_odoo(
            invites=invites if invites is not None else self.collegue.partner_id,
            gid=gid, source=source)
        if vals:
            event.with_context(skip_nc_sync=True, skip_google_sync=True).write(vals)
        return event.with_context(skip_nc_sync=False, skip_google_sync=False)

    def _agenda(self, event, faux=None, **vals):
        projet = self.env["project.project"].create({"name": "Projet essai"})
        base = {
            "name": "Ordre du jour essai",
            "project_id": projet.id,
            "date": fields.Datetime.to_string(event.start),
            "calendar_event_id": event.id,
        }
        base.update(vals)
        Agenda = self.env["meeting.agenda"].with_context(
            skip_auto_refine=True, mail_create_nolog=True, tracking_disable=True)
        if faux is None:
            return Agenda.with_context(skip_nc_sync=True).create(base)
        with self._google(faux):
            return Agenda.create(base)

    def _google(self, faux):
        Backend = type(self.backend)
        return patch.object(Backend, "_build_service", lambda soi, user: faux)

    @staticmethod
    def _ligne(agenda):
        return "Ordre du jour : %s/odoo/meeting.agenda/%d" % (BASE, agenda.id)

    # -- 1. la poussée complète et sa porte --------------------------------

    def test_la_poussee_complete_porte_la_ligne_en_derniere_position(self):
        event = self._event(description="<p>Notes d'Odoo</p>")
        agenda = self._agenda(event)
        corps = self.backend._odoo_to_google_vals(event, owner=self.detenteur)
        self.assertEqual(corps["description"],
                         "Notes d'Odoo\n\n%s" % self._ligne(agenda))

    def test_sans_ordre_du_jour_la_description_est_celle_d_avant(self):
        event = self._event(description="<p>Notes d'Odoo</p>")
        corps = self.backend._odoo_to_google_vals(event, owner=self.detenteur)
        self.assertEqual(corps["description"], event._bf_description_sortante())

    def test_un_invite_externe_retire_la_ligne(self):
        """🔴 L'essai qui fige la porte : PAS celle du propriétaire (2.30.0).

        La copie Nextcloud n'atterrit que chez son propriétaire ; l'événement
        Google, lui, paraît dans l'agenda de chaque invité qui utilise Google,
        avec la même description. La prochaine relecture qui « harmonisera »
        les deux portes rougira ici.
        """
        event = self._event(invites=self.collegue.partner_id + self.client_a)
        self._agenda(event)
        corps = self.backend._odoo_to_google_vals(event, owner=self.detenteur)
        self.assertNotIn("meeting.agenda", corps["description"])

    def test_la_langue_du_detenteur_choisit_le_libelle(self):
        event = self._event()
        agenda = self._agenda(event)
        self.assertEqual(
            event._bf_ligne_odj_google(lang="en_US"),
            "Agenda : %s/odoo/meeting.agenda/%d" % (BASE, agenda.id))

    def test_la_porte_ne_depend_pas_de_qui_declenche(self):
        """Un collègue sans les Rencontres ne retire pas le lien chez les autres."""
        event = self._event()
        agenda = self._agenda(event)
        sans_droit = self.env["res.users"].with_context(no_reset_password=True).create({
            "name": "Sans Rencontres essai",
            "login": "sansdroit@essai.invalid",
            "groups_id": [Command.set(self.env.ref("base.group_user").ids)],
        })
        self.assertEqual(
            event.with_user(sans_droit)._bf_ligne_odj_google(), self._ligne(agenda))

    # -- 2. la lecture entrante --------------------------------------------

    def test_la_ligne_ne_revient_pas_dans_la_fiche(self):
        """🔴 Sans le retrait, chaque passe recopierait le lien dans Odoo."""
        event = self._event(description="<p>Notes</p>")
        agenda = self._agenda(event)
        charge = self._charge(invites=[self.collegue.email], gid="g-essai")
        charge["description"] = "Notes\n\n%s" % self._ligne(agenda)
        avant = event.description
        with self._google(_FauxGoogle()):
            self._lire(charge)
        self.assertEqual(event.description, avant,
                         "l'écho de notre propre ligne a été écrit dans la fiche")
        self.assertNotIn("meeting.agenda", str(event.description))

    def test_un_vrai_changement_chez_google_passe_sans_la_ligne(self):
        event = self._event(description="<p>Notes</p>")
        agenda = self._agenda(event)
        charge = self._charge(invites=[self.collegue.email], gid="g-essai")
        charge["description"] = "Notes revues chez Google\n\n%s" % self._ligne(agenda)
        with self._google(_FauxGoogle()):
            self._lire(charge)
        self.assertIn("Notes revues chez Google", str(event.description))
        self.assertNotIn("meeting.agenda", str(event.description))

    def test_le_retrait_ne_touche_que_nos_lignes(self):
        Event = self.env["calendar.event"]
        lien = "https://x.invalid/odoo/meeting.agenda/4"
        phrase = "voir %s svp" % lien
        self.assertEqual(Event._bf_sans_ligne_odj(phrase), phrase)
        # Citée au milieu d'une phrase HTML, ou en
        # minuscules, la mention n'est pas notre ligne et ne part pas.
        for texte in ("<b>Voir l'Agenda : %s</b><br>suite" % lien,
                      "voir agenda : %s<br>x" % lien):
            self.assertEqual(Event._bf_sans_ligne_odj(texte), texte)
        self.assertEqual(Event._bf_sans_ligne_odj("rien"), "rien")
        self.assertEqual(Event._bf_sans_ligne_odj(""), "")
        self.assertEqual(
            Event._bf_sans_ligne_odj("a\n\nAgenda : https://x.invalid/odoo/meeting.agenda/9"),
            "a")

    def test_le_retrait_tient_quand_google_rend_autre_chose(self):
        """🔴 Une ancre `\\Z` laissait passer ces trois formes, et
        le lien entrait dans la fiche, puis dans les invitations."""
        Event = self.env["calendar.event"]
        ligne = "Ordre du jour : https://x.invalid/odoo/meeting.agenda/4"
        url = "https://x.invalid/odoo/meeting.agenda/4"
        for entree, attendu in (
            ("Notes\n\n%s\n" % ligne, "Notes"),
            ("Notes\r\n\r\n%s\r\n" % ligne, "Notes"),
            ("Notes\n\n%s\nAjout du mobile" % ligne, "Notes\n\nAjout du mobile"),
            ('Notes<br><br>Ordre du jour : <a href="%s">%s</a>' % (url, url), "Notes"),
            ('Notes<br><br>Ordre du jour : <a href="%s"><u>%s</u></a><br>Suite' % (url, url),
             "Notes<br>Suite"),
            ('Notes<br><br>Ordre du jour&nbsp;: <a href="%s">%s</a>' % (url, url), "Notes"),
            ("<ul><li>a</li><li>Agenda : %s</li></ul>" % url, "<ul><li>a</li><li></li></ul>"),
            ("x <b y\n\n%s\nsuite" % ligne, "x <b y\n\nsuite"),
        ):
            with self.subTest(entree=entree):
                self.assertEqual(Event._bf_sans_ligne_odj(entree), attendu)

    # -- 3. le point d'entrée ---------------------------------------------

    def test_lier_un_odj_pose_la_ligne_chez_google(self):
        """🔴 ROUGE sans l'aiguillage Google de `_bf_nc_pousser_url`."""
        event = self._event(source="google")
        faux = _FauxGoogle(description="Notes de Google")
        agenda = self._agenda(event, faux=faux)
        self.assertEqual(len(faux.patchs), 1, "le lien n'est jamais parti")
        self.assertEqual(faux.patchs[0]["body"],
                         {"description": "Notes de Google\n\n%s" % self._ligne(agenda)},
                         "le patch ne doit porter QUE la description")
        self.assertEqual(faux.patchs[0]["sendUpdates"], "none")

    def test_un_evenement_ne_dans_odoo_recoit_aussi_la_ligne(self):
        event = self._event(source="odoo")
        faux = _FauxGoogle(description="")
        agenda = self._agenda(event, faux=faux)
        self.assertEqual([p["body"] for p in faux.patchs],
                         [{"description": self._ligne(agenda)}])

    def test_annuler_l_odj_retire_la_ligne(self):
        event = self._event(source="google")
        faux = _FauxGoogle(description="Notes")
        agenda = self._agenda(event, faux=faux)
        with self._google(faux):
            agenda.write({"state": "cancelled"})
        self.assertEqual(faux.distant["description"], "Notes")

    def test_rien_ne_part_quand_la_ligne_est_deja_la(self):
        event = self._event(source="google")
        agenda = self._agenda(event)
        faux = _FauxGoogle(description="Notes\n\n%s" % self._ligne(agenda))
        with self._google(faux):
            event._bf_nc_pousser_url()
        self.assertEqual(faux.patchs, [])

    def test_une_occurrence_de_serie_est_laissee_de_cote(self):
        event = self._event(source="google")
        agenda = self._agenda(event)
        faux = _FauxGoogle()
        with self._google(faux), \
                patch.object(type(event), "recurrency", True):
            event._bf_google_pousser_odj()
        self.assertEqual(faux.gets, [])
        self.assertTrue(agenda)

    def test_une_config_archivee_ne_recoit_rien(self):
        event = self._event(source="google")
        self.config.active = False
        faux = _FauxGoogle()
        self._agenda(event, faux=faux)
        self.assertEqual(faux.gets, [])

    def test_skip_nc_sync_coupe_aussi_google(self):
        event = self._event(source="google")
        self._agenda(event)
        faux = _FauxGoogle()
        with self._google(faux):
            event.with_context(skip_nc_sync=True)._bf_nc_pousser_url()
        self.assertEqual(faux.gets, [])

    # -- 4. jamais bloquant -------------------------------------------------

    def test_google_en_panne_n_empeche_pas_d_enregistrer_l_odj(self):
        from googleapiclient.errors import HttpError

        event = self._event(source="google")
        panne = HttpError(type("R", (), {"status": 503, "reason": "x"})(), b"nope")
        faux = _FauxGoogle(leve=panne)
        agenda = self._agenda(event, faux=faux)
        self.assertTrue(agenda.exists())
        self.assertEqual(faux.patchs, [])
        self.assertEqual(self.config.last_sync_status, "error")

    def test_un_evenement_parti_de_google_n_est_pas_une_erreur(self):
        from googleapiclient.errors import HttpError

        event = self._event(source="google")
        disparu = HttpError(type("R", (), {"status": 404, "reason": "x"})(), b"gone")
        faux = _FauxGoogle(leve=disparu)
        self._agenda(event, faux=faux)
        self.assertEqual(faux.patchs, [])
        self.assertNotEqual(self.config.last_sync_status, "error")

    # -- 5. la porte relue chez Google ---------------------------------------

    INCONNU = "inconnu@client-essai.invalid"

    def test_un_invite_que_google_seul_connait_retire_la_ligne(self):
        """🔴 Sans fiche, l'invité était invisible à la porte d'Odoo."""
        event = self._event(source="google")
        agenda = self._agenda(event)
        faux = _FauxGoogle(description="Notes\n\n%s" % self._ligne(agenda),
                           invites=[self.collegue.email, self.INCONNU])
        with self._google(faux):
            event._bf_nc_pousser_url()
        self.assertEqual([p["body"] for p in faux.patchs], [{"description": "Notes"}])

    def test_des_invites_tous_internes_chez_google_gardent_la_ligne(self):
        """Témoin du précédent : la même rencontre, sans l'inconnu."""
        event = self._event(source="google")
        faux = _FauxGoogle(description="Notes", invites=[self.collegue.email])
        agenda = self._agenda(event, faux=faux)
        self.assertEqual(faux.distant["description"],
                         "Notes\n\n%s" % self._ligne(agenda))

    def test_hors_de_l_organisateur_aucune_ligne(self):
        event = self._event(source="google")
        faux = _FauxGoogle(description="Notes",
                           organisateur={"email": "chef@client-essai.invalid"})
        self._agenda(event, faux=faux)
        self.assertEqual(faux.patchs, [])

    def test_un_agenda_secondaire_ne_recoit_pas_la_ligne(self):
        self.config.google_calendar_id = "equipe@group.calendar.google.com"
        event = self._event(source="google")
        faux = _FauxGoogle(description="Notes")
        self._agenda(event, faux=faux)
        self.assertEqual(faux.patchs, [])

    def _poussee_complete(self, invites_google):
        event = self._event(description="<p>Notes d'Odoo</p>")
        agenda = self._agenda(event)
        faux = _FauxGoogle(description="Notes d'Odoo", invites=invites_google)
        with self._google(faux):
            self.backend.push_update(self.config, event, champs=["name"])
        return agenda, faux

    def test_la_poussee_complete_relit_les_invites_de_google(self):
        _agenda, faux = self._poussee_complete([self.collegue.email, self.INCONNU])
        self.assertEqual(faux.patchs[-1]["body"]["description"], "Notes d'Odoo")

    def test_la_poussee_complete_garde_la_ligne_entre_internes(self):
        """Témoin du précédent : sans lui, une poussée qui ne pose jamais la
        ligne le passerait aussi."""
        agenda, faux = self._poussee_complete([self.collegue.email])
        self.assertEqual(faux.patchs[-1]["body"]["description"],
                         "Notes d'Odoo\n\n%s" % self._ligne(agenda))

    def test_la_passe_entrante_retire_la_ligne_si_un_externe_arrive(self):
        """🔴 La porte n'était jamais réévaluée après la pose de la ligne."""
        event = self._event(description="<p>Notes</p>")
        agenda = self._agenda(event)
        charge = self._charge(invites=[self.collegue.email, self.INCONNU], gid="g-essai")
        charge["description"] = "Notes\n\n%s" % self._ligne(agenda)
        faux = _FauxGoogle()
        with self._google(faux):
            self._lire(charge)
        self.assertEqual([p["body"] for p in faux.patchs], [{"description": "Notes"}])
        self.assertEqual(faux.gets, [], "la passe a déjà la copie : aucun GET")
        self.assertNotIn("meeting.agenda", str(event.description))

    def test_la_passe_entrante_n_appelle_pas_google_sans_ligne(self):
        self._event(description="<p>Notes</p>")
        charge = self._charge(invites=[self.collegue.email, self.INCONNU], gid="g-essai")
        charge["description"] = "Notes"
        faux = _FauxGoogle()
        with self._google(faux):
            self._lire(charge)
        self.assertEqual((faux.gets, faux.patchs), ([], []))

    def test_une_description_html_recoit_un_saut_html(self):
        event = self._event(source="google")
        faux = _FauxGoogle(description="<b>Notes</b>")
        agenda = self._agenda(event, faux=faux)
        self.assertEqual(faux.distant["description"],
                         "<b>Notes</b><br><br>%s" % self._ligne(agenda))

    def test_un_patch_reussi_n_efface_pas_l_erreur_d_une_passe(self):
        self.config.update_sync_status("error", "passe entrante en échec")
        event = self._event(source="google")
        faux = _FauxGoogle(description="Notes")
        self._agenda(event, faux=faux)
        self.assertEqual(len(faux.patchs), 1)
        self.assertEqual(self.config.last_sync_status, "error")

    def test_la_creation_chez_google_porte_la_ligne_entre_internes(self):
        event = self._event(gid=False)
        agenda = self._agenda(event)
        faux = _FauxGoogle()
        with self._google(faux):
            self.backend.push_create(self.config, event)
        self.assertEqual(faux.patchs[-1]["body"]["description"], self._ligne(agenda))

    def test_la_creation_dans_un_agenda_secondaire_part_sans_ligne(self):
        """La porte de `push_create` : sans elle, ROUGE."""
        self.config.google_calendar_id = "equipe@group.calendar.google.com"
        event = self._event(gid=False)
        self._agenda(event)
        faux = _FauxGoogle()
        with self._google(faux):
            self.backend.push_create(self.config, event)
        self.assertNotIn("meeting.agenda", faux.patchs[-1]["body"]["description"])

    def test_la_passe_entrante_ne_patche_pas_une_ligne_juste(self):
        """Témoin : invités tous internes, ligne déjà là, aucun PATCH."""
        event = self._event(description="<p>Notes</p>")
        agenda = self._agenda(event)
        charge = self._charge(invites=[self.collegue.email], gid="g-essai")
        charge["description"] = "Notes\n\n%s" % self._ligne(agenda)
        faux = _FauxGoogle()
        with self._google(faux):
            self._lire(charge)
        self.assertEqual((faux.gets, faux.patchs), ([], []))

    def test_une_config_en_lecture_seule_n_ecrit_pas_chez_google(self):
        self.config.sync_direction = "nc_to_odoo"
        event = self._event(description="<p>Notes</p>")
        agenda = self._agenda(event)
        charge = self._charge(invites=[self.collegue.email, self.INCONNU], gid="g-essai")
        charge["description"] = "Notes\n\n%s" % self._ligne(agenda)
        faux = _FauxGoogle()
        with self._google(faux):
            self._lire(charge)
        self.assertEqual(faux.patchs, [])
