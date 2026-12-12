# -*- coding: utf-8 -*-
"""La passe entrante Google ne reprend plus ce qui est né dans Odoo (2.29.0).

`_upsert_event` posait `x_sync_source = "google"` sur TOUT événement relu, y
compris un événement né dans Odoo. Comme `calendar.event.write` ne repousse
plus un événement marqué `google`, un déplacement fait dans Odoo n'atteignait
plus l'agenda Google de l'organisateur dès la première passe entrante — et la
même passe remplaçait les participants après une recherche de courriel
`limit=1`.

Constaté en production, sur des rencontres comme sur des rendez-vous.

Les essais qui discriminent sont `test_le_deplacement_fait_dans_odoo_repart`,
`test_une_reservation_garde_ses_invites` et les deux du courriel en double :
ils sont ROUGES sur la 18.0.2.28.0.
"""

from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch

from odoo import Command
from odoo.tests import TransactionCase, tagged

GID = "g-essai-primaire"


class BaseGoogle(TransactionCase):
    """Un agenda Google synchronisé, son détenteur, et des contacts."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env = cls.env(context=dict(
            cls.env.context, tracking_disable=True, tz="UTC",
            no_mail_to_attendees=True))
        cls.detenteur = cls.env["res.users"].create({
            "name": "Détentrice Agenda",
            "login": "detentrice@essai.invalid",
            "email": "detentrice@essai.invalid",
            "tz": "UTC",
        })
        # Le compte Google autorisé est le SIEN : c'est ce que le routage
        # sans défaut global exige.
        cls.detenteur.sudo().x_google_email = "detentrice@essai.invalid"
        cls.config = cls.env["nextcloud.calendar.sync.config"].create({
            "name": "Google — détentrice",
            "backend_type": "google",
            "google_calendar_id": "primary",
            "calendar_owner_id": cls.detenteur.id,
            "sync_direction": "both",
        })
        cls.client_a, cls.client_b = cls.env["res.partner"].create([
            {"name": "Client A", "email": "a@essai.invalid"},
            {"name": "Client B", "email": "b@essai.invalid"},
        ])
        # Deux fiches pour une seule adresse, et l'ordre des NOMS inverse
        # l'ordre des id : c'est ce qui distingue « la plus ancienne » du
        # premier enregistrement que rendait `limit=1` (ordre d'affichage).
        cls.dbl_vieille = cls.env["res.partner"].create(
            {"name": "ZZZ Doublon", "email": "doublon@essai.invalid"})
        cls.dbl_recente = cls.env["res.partner"].create(
            {"name": "AAA Doublon", "email": "doublon@essai.invalid"})
        # Deux adresses DIFFÉRENTES que `=ilike` confond si `_` reste un
        # joker : le tiret a l'id le plus petit, donc la règle du doublon
        # rendrait la mauvaise fiche.
        cls.joker_tiret = cls.env["res.partner"].create(
            {"name": "CPE tiret", "email": "cpe-joker@essai.invalid"})
        cls.joker_souligne = cls.env["res.partner"].create(
            {"name": "CPE souligné", "email": "cpe_joker@essai.invalid"})
        cls.backend = cls.env["calendar.google.backend"]

    # -- outils -----------------------------------------------------------

    def _charge(self, titre="Visite client", invites=(), gid=GID,
                debut="2027-04-12T14:00:00-04:00", fin="2027-04-12T15:00:00-04:00",
                organisateur_self=True):
        organisateur = {"email": self.detenteur.email}
        if organisateur_self:
            organisateur["self"] = True
        return {
            "id": gid,
            "etag": '"1"',
            "status": "confirmed",
            "summary": titre,
            "start": {"dateTime": debut},
            "end": {"dateTime": fin},
            "organizer": organisateur,
            "attendees": [{"email": courriel} for courriel in invites],
        }

    def _ne_dans_odoo(self, invites=None, gid=GID, source="odoo"):
        """Un événement créé dans Odoo, poussé vers Google (uid de Google)."""
        partners = self.detenteur.partner_id
        if invites:
            partners |= invites
        event = self.env["calendar.event"].with_context(
            skip_nc_sync=True, skip_google_sync=True,
        ).create({
            "name": "Visite client",
            "start": datetime(2027, 4, 12, 18, 0),
            "stop": datetime(2027, 4, 12, 19, 0),
            "user_id": self.detenteur.id,
            "partner_ids": [Command.set(partners.ids)],
            "x_nc_calendar_id": self.config.id,
            "x_nc_uid": gid,
            "x_sync_source": source,
        })
        return self.env["calendar.event"].browse(event.id)

    def _lire(self, charge):
        return self.backend._upsert_event(
            self.env["calendar.event"], charge, self.config)


@tagged("calendar_nextcloud_sync", "google_source", "post_install", "-at_install")
class TestSourceDeSynchro(BaseGoogle):

    def test_un_evenement_ne_dans_odoo_garde_sa_source(self):
        event = self._ne_dans_odoo()
        self.assertEqual(self._lire(self._charge(titre="Visite client (Google)")), "updated")
        self.assertEqual(
            event.x_sync_source, "odoo",
            "la passe entrante ne doit pas reprendre un événement né dans Odoo",
        )

    def test_ce_qui_change_chez_google_est_quand_meme_importe(self):
        """Garder la source ne coupe pas le sens Google → Odoo."""
        event = self._ne_dans_odoo()
        self._lire(self._charge(titre="Titre changé chez Google"))
        self.assertEqual(event.name, "Titre changé chez Google")
        self.assertEqual(event.start, datetime(2027, 4, 12, 18, 0))

    def test_un_evenement_venu_de_google_reste_marque_google(self):
        event = self._ne_dans_odoo(source="google")
        self._lire(self._charge())
        self.assertEqual(event.x_sync_source, "google")

    def test_une_source_vide_est_marquee_google(self):
        """Sans source explicite, Odoo ne doit pas se mettre à pousser.

        Les événements d'avant le module : rien ne dit
        qu'ils sont nés dans Odoo, et les marquer `odoo` les ferait repousser.
        """
        event = self._ne_dans_odoo()
        event.with_context(skip_nc_sync=True, skip_google_sync=True).write(
            {"x_sync_source": False})
        self._lire(self._charge())
        self.assertEqual(event.x_sync_source, "google")

    def test_le_deplacement_fait_dans_odoo_repart(self):
        """⚠️ L'essai qui compte : ROUGE sur la 18.0.2.28.0.

        Une passe entrante, puis un déplacement dans Odoo. La poussée doit
        partir ; avant, l'événement était devenu `google` et plus rien ne
        sortait.
        """
        event = self._ne_dans_odoo()
        self._lire(self._charge())
        Backend = type(self.backend)
        appels = []

        def faux_update(soi, config, odoo_event, champs=None):
            appels.append(odoo_event.id)
            return (GID, '"2"')

        with patch.object(Backend, "push_update", faux_update):
            event.write({
                "start": datetime(2027, 4, 13, 18, 0),
                "stop": datetime(2027, 4, 13, 19, 0),
            })
        self.assertEqual(
            appels, [event.id],
            "un déplacement fait dans Odoo doit atteindre l'agenda Google",
        )


@tagged("calendar_nextcloud_sync", "google_source", "post_install", "-at_install")
class TestParticipantsEntrants(BaseGoogle):

    def test_une_reservation_garde_ses_invites(self):
        """⚠️ ROUGE sur la 18.0.2.28.0 : l'invité du rendez-vous tombait.

        Odoo est la source des participants d'une réservation ; la copie Google
        n'en porte pas toujours autant, et un `(6, 0, …)` au retour ne peut que
        les perdre. Le prédicat est remplacé sur la classe, comme dans
        `test_pull_additive` : l'essai porte sur la DÉCISION d'être additif.
        """
        event = self._ne_dans_odoo(invites=self.client_a | self.client_b)
        attendus = self.detenteur.partner_id | self.client_a | self.client_b
        Event = type(self.env["calendar.event"])
        with patch.object(Event, "_bf_odoo_owns_attendees", lambda soi: True):
            self._lire(self._charge(invites=[self.detenteur.email]))
        perdus = attendus - event.partner_ids
        self.assertFalse(
            perdus,
            "la lecture a perdu %s : sur une réservation elle complète, "
            "elle ne remplace pas" % perdus.mapped("name"),
        )

    def test_hors_reservation_google_reste_la_source(self):
        event = self._ne_dans_odoo(invites=self.client_a | self.client_b)
        self._lire(self._charge(invites=[self.detenteur.email, self.client_a.email]))
        self.assertEqual(
            event.partner_ids,
            self.detenteur.partner_id | self.client_a,
            "hors réservation, un invité retiré chez Google part aussi d'Odoo",
        )

    def test_un_courriel_en_double_garde_la_fiche_deja_invitee(self):
        """⚠️ ROUGE sur la 18.0.2.28.0 : la fiche changeait sous l'invité.

        Une même adresse peut être portée par plus d'une fiche.
        `limit=1` prenait la première de l'ordre d'affichage, donc une autre que
        celle qu'une personne avait invitée.
        """
        event = self._ne_dans_odoo(invites=self.dbl_recente)
        self._lire(self._charge(invites=[self.detenteur.email, "doublon@essai.invalid"]))
        self.assertIn(
            self.dbl_recente, event.partner_ids,
            "la fiche déjà invitée doit rester celle de l'événement",
        )
        self.assertNotIn(self.dbl_vieille, event.partner_ids)

    def test_sans_invite_le_courriel_en_double_prend_la_plus_ancienne(self):
        """⚠️ ROUGE sur la 18.0.2.28.0 : le choix suivait l'ordre des noms.

        Aucune fiche n'est déjà invitée (événement neuf) : la plus ancienne est
        retenue, pour que deux passes rendent la même. Ne rien retenir ferait
        tomber l'invité de l'événement.
        """
        self.assertEqual(self._lire(self._charge(
            gid="g-essai-neuf",
            invites=[self.detenteur.email, "doublon@essai.invalid"],
        )), "created")
        event = self.env["calendar.event"].search([("x_nc_uid", "=", "g-essai-neuf")])
        self.assertIn(self.dbl_vieille, event.partner_ids)
        self.assertNotIn(self.dbl_recente, event.partner_ids)


@tagged("calendar_nextcloud_sync", "google_source", "post_install", "-at_install")
class TestRencontreCommune(BaseGoogle):
    """La garde « rencontre commune à deux comptes Google »."""

    def test_un_invite_ne_reprend_pas_la_rencontre_dun_autre_compte(self):
        aide = self.env["res.users"].create({
            "name": "Invitée Partage", "login": "aide@essai.invalid",
            "email": "aide@essai.invalid", "tz": "UTC",
        })
        cfg_aide = self.env["nextcloud.calendar.sync.config"].create({
            "name": "Google — invitée", "backend_type": "google",
            "google_calendar_id": "primary", "calendar_owner_id": aide.id,
            "sync_direction": "both",
        })
        event = self._ne_dans_odoo()
        resultat = self.backend._upsert_event(
            self.env["calendar.event"],
            self._charge(invites=[aide.email], organisateur_self=False),
            cfg_aide,
        )
        self.assertEqual(resultat, "shared")
        self.assertEqual(
            event.x_nc_calendar_id, self.config,
            "la rencontre reste à l'agenda de l'organisateur : une poussée "
            "faite avec le jeton d'un invité est refusée par Google",
        )
        self.assertIn(aide.partner_id, event.partner_ids)


@tagged("calendar_nextcloud_sync", "google_source", "post_install", "-at_install")
class TestRoutageSansDefaut(BaseGoogle):
    """Le routage sans agenda par défaut : avant, rien ne partait."""

    def setUp(self):
        super().setUp()
        self.env["ir.config_parameter"].sudo().set_param(
            "calendar_nextcloud_sync.default_calendar_id", "0")

    def test_l_agenda_google_propre_de_l_organisateur_recoit_l_evenement(self):
        event = self.env["calendar.event"].with_context(
            skip_nc_sync=True, skip_google_sync=True,
        ).create({
            "name": "Rencontre créée dans Odoo",
            "start": datetime(2027, 5, 4, 14, 0),
            "stop": datetime(2027, 5, 4, 15, 0),
            "user_id": self.detenteur.id,
        })
        self.assertEqual(
            event.x_nc_calendar_id, self.config,
            "sans agenda par défaut, l'agenda Google de l'organisateur doit "
            "recevoir ce qu'il crée dans Odoo",
        )

    def test_une_config_qui_reflete_l_agenda_dun_autre_ne_capte_rien(self):
        """🔴 Le défaut corrigé en 18.0.2.28.0 ne doit pas revenir.

        Une personne peut détenir UNE seule configuration active qui reflète
        l'agenda d'une autre organisation : ses événements personnels y
        partaient. Le repli sans défaut se limite donc à un agenda
        Google `primary`, celui de l'organisateur lui-même.
        """
        autre = self.env["res.users"].create({
            "name": "Détenteur Partagé", "login": "partage@essai.invalid",
            "email": "partage@essai.invalid", "tz": "UTC",
        })
        # Son compte Google est bien le SIEN : ainsi l'essai ne mesure QUE la
        # garde « un agenda Google primary », pas celle du compte autorisé —
        # sinon la mutation de l'une est masquée par l'autre.
        autre.sudo().x_google_email = "partage@essai.invalid"
        self.env["nextcloud.calendar.sync.config"].create({
            "name": "Agenda d'un client (Nextcloud)",
            "backend_type": "nextcloud",
            "nextcloud_base_url": "https://nc.essai.invalid",
            "caldav_path": "/remote.php/dav/calendars/client/coordination/",
            "nextcloud_user": "client",
            "calendar_owner_id": autre.id,
            "sync_direction": "both",
        })
        event = self.env["calendar.event"].with_context(
            skip_nc_sync=True, skip_google_sync=True,
        ).create({
            "name": "Rendez-vous personnel",
            "start": datetime(2027, 5, 5, 14, 0),
            "stop": datetime(2027, 5, 5, 15, 0),
            "user_id": autre.id,
        })
        self.assertFalse(
            event.x_nc_calendar_id,
            "un agenda qui reflète celui d'un autre ne doit pas capter les "
            "événements que son détenteur crée dans Odoo",
        )

    def test_un_agenda_primary_autorise_par_un_autre_compte_ne_capte_rien(self):
        """🔴 ROUGE sans la vérification du compte : le défaut de la 2.28.0 par Google.

        Un compte de service peut avoir autorisé l'agenda
        personnel d'un tiers. Son `primary` est donc l'agenda d'une AUTRE
        personne, et archiver la config par défaut suffirait à y envoyer tout
        ce qui se crée dans Odoo, titre et lieu compris.
        """
        service = self.env["res.users"].create({
            "name": "Compte de service", "login": "service@essai.invalid",
            "email": "service@essai.invalid", "tz": "UTC",
        })
        service.sudo().x_google_email = "quelqu.un.dautre@essai.invalid"
        self.env["nextcloud.calendar.sync.config"].create({
            "name": "Google — agenda d'un tiers", "backend_type": "google",
            "google_calendar_id": "primary", "calendar_owner_id": service.id,
            "sync_direction": "both",
        })
        event = self.env["calendar.event"].with_context(
            skip_nc_sync=True, skip_google_sync=True,
        ).create({
            "name": "Rendez-vous créé par le compte de service",
            "start": datetime(2027, 5, 7, 14, 0),
            "stop": datetime(2027, 5, 7, 15, 0),
            "user_id": service.id,
        })
        self.assertFalse(
            event.x_nc_calendar_id,
            "un agenda primary autorisé par le compte de quelqu'un d'autre "
            "n'est pas « l'agenda de l'organisateur »",
        )

    def test_deux_agendas_google_propres_ne_sont_pas_devines(self):
        second = self.env["nextcloud.calendar.sync.config"].create({
            "name": "Google — détentrice (second)", "backend_type": "google",
            "google_calendar_id": "primary",
            "calendar_owner_id": self.detenteur.id, "sync_direction": "both",
        })
        self.assertTrue(second.active)
        event = self.env["calendar.event"].with_context(
            skip_nc_sync=True, skip_google_sync=True,
        ).create({
            "name": "Rencontre sans agenda évident",
            "start": datetime(2027, 5, 6, 14, 0),
            "stop": datetime(2027, 5, 6, 15, 0),
            "user_id": self.detenteur.id,
        })
        self.assertFalse(event.x_nc_calendar_id)


class _Requete:
    def __init__(self, reponse):
        self.reponse = reponse

    def execute(self):
        return self.reponse


class _FauxService:
    """Le minimum de l'API Google : `events().get(…)` et `events().patch(…)`."""

    def __init__(self, distant=()):
        self.patchs = []
        self.gets = []
        self.distant = list(distant)

    def events(self):
        return self

    def patch(self, **kw):
        self.patchs.append(kw)
        return _Requete({"id": kw.get("eventId"), "etag": '"2"'})

    def get(self, **kw):
        self.gets.append(kw)
        return _Requete({"attendees": self.distant})


@tagged("calendar_nextcloud_sync", "google_source", "post_install", "-at_install")
class TestPousseeApresLecture(BaseGoogle):
    """Ce qu'une poussée réécrit chez Google, et ce qu'elle laisse tranquille."""

    def _pousse(self, event, vals, distant=()):
        faux = _FauxService(distant)
        Backend = type(self.backend)
        with patch.object(Backend, "_build_service", lambda soi, user: faux):
            event.write(vals)
        return faux

    def test_un_deplacement_ne_touche_pas_aux_invites(self):
        """🔴 Sinon un déplacement désinvite, chez Google, qui Odoo ne connaît pas.

        La passe entrante ne met dans Odoo que les adresses qui ont une fiche de
        contact : la liste d'Odoo peut être plus courte que celle de Google, et
        un `attendees` complet dans le patch l'imposerait.
        """
        event = self._ne_dans_odoo(invites=self.client_a)
        faux = self._pousse(event, {
            "start": datetime(2027, 4, 13, 18, 0),
            "stop": datetime(2027, 4, 13, 19, 0),
        })
        self.assertEqual(len(faux.patchs), 1)
        corps = faux.patchs[0]["body"]
        self.assertNotIn("attendees", corps)
        self.assertIn("start", corps)
        self.assertEqual(corps["summary"], "Visite client")

    def test_un_changement_d_invites_part_bien(self):
        event = self._ne_dans_odoo()
        faux = self._pousse(event, {
            "name": "Visite client (renommée)",
            "partner_ids": [Command.link(self.client_a.id)],
        })
        self.assertEqual(len(faux.patchs), 1)
        corps = faux.patchs[0]["body"]
        self.assertIn("attendees", corps)
        self.assertIn(
            self.client_a.email,
            [a["email"] for a in corps["attendees"]],
            "un invité ajouté dans Odoo doit rejoindre l'événement Google",
        )

    def test_un_invite_inconnu_d_odoo_reste_invite_chez_google(self):
        """⚠️ ROUGE sans la fusion : Odoo désinvitait qui il ne connaît pas.

        L'organisateur a invité quelqu'un directement dans Google Agenda ;
        cette personne n'a aucune fiche de contact, donc la lecture ne l'a
        jamais mise dans Odoo. Un invité ajouté dans Odoo ne doit pas la
        retirer de la vraie rencontre.
        """
        event = self._ne_dans_odoo(invites=self.client_a)
        distant = [
            {"email": self.client_a.email, "responseStatus": "accepted"},
            {"email": "externe@inconnu.invalid", "responseStatus": "accepted"},
        ]
        faux = self._pousse(event, {
            "name": "Visite client (renommée)",
            "partner_ids": [Command.link(self.client_b.id)],
        }, distant=distant)
        self.assertEqual(len(faux.patchs), 1)
        adresses = [a["email"] for a in faux.patchs[0]["body"]["attendees"]]
        self.assertIn("externe@inconnu.invalid", adresses)
        self.assertIn(self.client_b.email, adresses)
        self.assertIn(
            "accepted",
            [a.get("responseStatus") for a in faux.patchs[0]["body"]["attendees"]],
            "l'état de réponse de Google doit survivre à la poussée",
        )

    def test_le_retrait_du_dernier_invite_part_chez_google(self):
        """`_odoo_to_google_vals` n'écrivait la clé que si la liste n'est pas vide."""
        event = self._ne_dans_odoo(invites=self.client_a)
        distant = [{"email": self.client_a.email, "responseStatus": "needsAction"}]
        faux = self._pousse(event, {
            "name": "Visite client (seule)",
            "partner_ids": [Command.set([self.detenteur.partner_id.id])],
        }, distant=distant)
        self.assertEqual(len(faux.patchs), 1)
        self.assertEqual(
            faux.patchs[0]["body"]["attendees"], [],
            "retirer le dernier invité dans Odoo doit le retirer chez Google",
        )

    def test_seules_les_cles_inscriptibles_repartent(self):
        """⚠️ `id`, `self`, `organizer` sont en lecture seule chez Google.

        Les renvoyer expose à un 400 que la poussée avalerait : l'usager
        verrait « error » sur la configuration et sa modification ne serait
        pas partie.
        """
        event = self._ne_dans_odoo(invites=self.client_a)
        distant = [
            {"email": self.client_a.email, "responseStatus": "accepted",
             "id": "att-1", "self": False},
            {"email": "externe@inconnu.invalid", "responseStatus": "tentative",
             "id": "att-2", "organizer": False, "optional": True},
        ]
        faux = self._pousse(event, {
            "name": "Visite client (clés)",
            "partner_ids": [Command.link(self.client_b.id)],
        }, distant=distant)
        invites = faux.patchs[0]["body"]["attendees"]
        interdites = {"id", "self", "organizer"} & {
            cle for invite in invites for cle in invite
        }
        self.assertFalse(interdites, "clés en lecture seule renvoyées : %s" % interdites)
        externe = [i for i in invites if i["email"] == "externe@inconnu.invalid"]
        self.assertEqual(len(externe), 1)
        self.assertEqual(externe[0].get("responseStatus"), "tentative")
        self.assertTrue(externe[0].get("optional"),
                        "les clés inscriptibles, elles, doivent survivre")

    def test_google_illisible_laisse_les_invites_tranquilles(self):
        """Si la lecture échoue, on ne réécrit pas une liste non vérifiée."""
        from googleapiclient.errors import HttpError

        event = self._ne_dans_odoo(invites=self.client_a)
        faux = _FauxService()

        def get_qui_leve(**kw):
            raise HttpError(type("R", (), {"status": 503, "reason": "x"})(), b"nope")

        faux.get = get_qui_leve
        Backend = type(self.backend)
        with patch.object(Backend, "_build_service", lambda soi, user: faux):
            event.write({"name": "Pendant une panne",
                         "partner_ids": [Command.link(self.client_b.id)]})
        self.assertEqual(len(faux.patchs), 1)
        self.assertNotIn("attendees", faux.patchs[0]["body"])


@tagged("calendar_nextcloud_sync", "google_source", "post_install", "-at_install")
class TestGardeRencontreCommune(BaseGoogle):
    """Les deux conditions de la garde : config VIVANTE et AUTRE compte."""

    def _config(self, detenteur, actif=True, nom="Google — autre"):
        return self.env["nextcloud.calendar.sync.config"].create({
            "name": nom, "backend_type": "google", "google_calendar_id": "primary",
            "calendar_owner_id": detenteur.id, "sync_direction": "both",
            "active": actif,
        })

    def test_une_config_archivee_du_meme_detenteur_ne_gele_pas_l_evenement(self):
        """🔴 ROUGE sans la garde affinée : des événements figés pour toujours.

        Deux configs Google du MÊME détenteur sur le MÊME agenda `primary`,
        l'une archivée : les événements pendus à l'archivée doivent être
        repris par la config vivante, comme avant cette garde.
        Sinon la lecture rend « shared » avant d'écrire, la poussée est coupée
        sur une config archivée, et l'événement ne bouge plus jamais.
        """
        archivee = self._config(self.detenteur, actif=False, nom="Google — archivée")
        event = self._ne_dans_odoo()
        event.with_context(skip_nc_sync=True, skip_google_sync=True).write(
            {"x_nc_calendar_id": archivee.id})
        resultat = self._lire(self._charge(organisateur_self=False))
        self.assertEqual(resultat, "updated")
        self.assertEqual(
            event.x_nc_calendar_id, self.config,
            "la config vivante doit reprendre l'événement de la config éteinte",
        )

    def test_une_config_archivee_d_un_autre_detenteur_ne_gele_pas_non_plus(self):
        """Une config éteinte ne pousse plus rien : la vivante doit reprendre.

        Même quand l'autre config appartient à quelqu'un d'autre : archivée,
        elle ne peut plus rien envoyer chez Google, donc laisser l'événement
        accroché à elle le gèle.
        """
        autre = self.env["res.users"].create({
            "name": "Détenteur Éteint", "login": "eteint@essai.invalid",
            "email": "eteint@essai.invalid", "tz": "UTC",
        })
        archivee = self._config(autre, actif=False, nom="Google — éteinte d'un autre")
        event = self._ne_dans_odoo()
        event.with_context(skip_nc_sync=True, skip_google_sync=True).write(
            {"x_nc_calendar_id": archivee.id})
        self.assertEqual(self._lire(self._charge(organisateur_self=False)), "updated")
        self.assertEqual(event.x_nc_calendar_id, self.config)

    def test_une_autre_config_du_meme_detenteur_ne_gele_pas_l_evenement(self):
        """Même agenda, même personne : ce n'est pas « deux comptes »."""
        seconde = self._config(self.detenteur, nom="Google — seconde")
        event = self._ne_dans_odoo()
        event.with_context(skip_nc_sync=True, skip_google_sync=True).write(
            {"x_nc_calendar_id": seconde.id})
        self.assertEqual(self._lire(self._charge(organisateur_self=False)), "updated")
        self.assertEqual(event.x_nc_calendar_id, self.config)


@tagged("calendar_nextcloud_sync", "google_source", "post_install", "-at_install")
class TestCourrielJoker(BaseGoogle):

    def test_un_souligne_dans_le_courriel_ne_ramene_pas_l_autre_fiche(self):
        """⚠️ ROUGE sans l'échappement : `_` est un joker pour ILIKE."""
        self.assertEqual(self._lire(self._charge(
            gid="g-essai-joker",
            invites=[self.detenteur.email, self.joker_souligne.email],
        )), "created")
        event = self.env["calendar.event"].search([("x_nc_uid", "=", "g-essai-joker")])
        self.assertIn(self.joker_souligne, event.partner_ids)
        self.assertNotIn(
            self.joker_tiret, event.partner_ids,
            "deux adresses qui ne diffèrent que par un joker ne sont pas la "
            "même personne",
        )


@tagged("calendar_nextcloud_sync", "google_source", "post_install", "-at_install")
class TestPorteesOAuth(BaseGoogle):
    """Les portées sont une MÉTHODE, pas une constante.

    Un module de contacts Google en hérite et y ajoute la sienne. Sans la méthode,
    son `super()` tombe en AttributeError et le consentement suivant ne
    demande plus que l'agenda — se reconnecter ne répare rien, puisque la
    portée n'est plus demandée.
    """

    CONTACTS = "https://www.googleapis.com/auth/contacts"

    def test_la_methode_existe_et_rend_une_copie(self):
        Users = self.env["res.users"]
        portees = Users._google_oauth_scopes()
        self.assertTrue(portees)
        self.assertTrue(any("calendar" in p for p in portees))
        portees.append("joker")
        self.assertNotIn(
            "joker", Users._google_oauth_scopes(),
            "la méthode doit rendre une COPIE : un héritier qui ajoute sa "
            "portée ne doit pas muter la constante du module",
        )

    def _avec_contacts(self):
        """Le patron d'un module de contacts Google : hériter et ajouter."""
        Users = type(self.env["res.users"])
        origine = Users._google_oauth_scopes

        def heritier(soi):
            portees = origine(soi)
            if self.CONTACTS not in portees:
                portees.append(self.CONTACTS)
            return portees

        return patch.object(Users, "_google_oauth_scopes", heritier)

    def test_un_heritier_ajoute_sa_portee(self):
        with self._avec_contacts():
            portees = self.env["res.users"]._google_oauth_scopes()
        self.assertIn(self.CONTACTS, portees)

    def test_les_portees_enregistrees_viennent_de_la_methode(self):
        """⚠️ La conséquence réelle : ce que le consentement enregistre."""
        creds = SimpleNamespace(
            token="jeton-essai", expiry=datetime(2027, 1, 1, 0, 0),
            scopes=None, refresh_token="rafraichir-essai",
        )
        with self._avec_contacts():
            self.detenteur._store_google_tokens(creds, email=self.detenteur.email)
        self.assertIn(
            self.CONTACTS, (self.detenteur.sudo().x_google_oauth_scope or ""),
            "les portées enregistrées doivent venir de la méthode, sinon la "
            "portée d'un module voisin disparaît au prochain consentement",
        )


@tagged("calendar_nextcloud_sync", "google_source", "post_install", "-at_install")
class TestEchoDeNotrePoussee(BaseGoogle):
    """La lecture ne doit pas réécrire ce qu'Odoo vient de pousser."""

    def test_la_description_html_ne_s_aplatit_pas(self):
        """⚠️ ROUGE sans la garde : la mise en forme tombe à chaque passe.

        Google rend en texte brut la description qu'Odoo lui a envoyée. Avant
        ce correctif, l'aller-retour n'avait lieu qu'une fois ; maintenant que
        l'événement repart à chaque modification, il aurait lieu chaque fois.
        """
        event = self._ne_dans_odoo()
        event.with_context(skip_nc_sync=True, skip_google_sync=True).write(
            {"description": "<p>Ordre du jour</p><p>Deux points</p>"})
        charge = self._charge()
        charge["description"] = event._bf_description_sortante()
        self._lire(charge)
        # ⚠️ Ne pas chercher « <p> » : Odoo emballe AUSSI le texte brut qu'on
        # lui écrit, donc l'essai passerait même aplati. C'est le second
        # paragraphe qui disparaît quand la description est aplatie.
        self.assertIn(
            "<p>Deux points</p>", event.description or "",
            "l'écho de notre propre poussée ne doit pas écraser le Html",
        )

    def test_une_vraie_description_de_google_est_importee(self):
        event = self._ne_dans_odoo()
        event.with_context(skip_nc_sync=True, skip_google_sync=True).write(
            {"description": "<p>Ordre du jour</p>"})
        charge = self._charge()
        charge["description"] = "Changé dans Google Agenda"
        self._lire(charge)
        # Le champ est du Html : Odoo emballe le texte reçu dans un <p>.
        self.assertIn("Changé dans Google Agenda", event.description or "")

    def test_le_lien_de_visio_ne_devient_pas_le_lieu(self):
        """La poussée met le lien dans `location` ; la lecture ne doit pas le
        recopier dans le champ `location` d'Odoo, resté vide exprès."""
        event = self._ne_dans_odoo()
        event.with_context(skip_nc_sync=True, skip_google_sync=True).write(
            {"videocall_location": "https://meet.example.test/abc"})
        charge = self._charge()
        charge["location"] = "https://meet.example.test/abc"
        self._lire(charge)
        self.assertFalse(
            event.location,
            "le lieu d'Odoo doit rester vide : le lien vit dans "
            "`videocall_location`",
        )

