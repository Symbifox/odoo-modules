# -*- coding: utf-8 -*-
"""Symbifox voisins de la même machine.

Les Symbifox d'une même machine résolvent vers la même IP publique : la garde refusait
l'abonnement au lien de partage d'un voisin comme « adresse de ce serveur ».
La liste blanche ne lève QUE ce test, et seulement pour un nom déclaré.
"""

import socket
from unittest.mock import MagicMock, patch

from odoo.tests import TransactionCase, tagged

from odoo.addons.bf_calendar_subscribe.models import fetch

IP_MACHINE = "93.184.216.34"
VOISIN = "projets.voisin.example.com"
POOL = "odoo.addons.bf_calendar_subscribe.models.fetch.urllib3.HTTPSConnectionPool"


def _resout(table):
    """Un faux getaddrinfo : nom → IP, d'après ``table``."""
    def getaddrinfo(hote, port, *a, **k):
        if hote not in table:
            raise socket.gaierror("inconnu")
        return [(2, 1, 6, "", (table[hote], port))]
    return getaddrinfo


def _reponse(statut=200, corps=b"BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n", entetes=None):
    rep = MagicMock()
    rep.status = statut
    rep.headers = entetes or {}
    rep.stream.return_value = [corps]
    return rep


@tagged("post_install", "-at_install", "bf_calendar_subscribe")
class TestVoisins(TransactionCase):

    def test_voisin_declare_passe_malgre_l_ip_partagee(self):
        with patch("socket.getaddrinfo", side_effect=_resout({VOISIN: IP_MACHINE})), \
                patch(POOL) as pool:
            pool.return_value.request.return_value = _reponse()
            statut, _e, corps = fetch.lire(
                "https://%s/calendar/share/x.ics" % VOISIN, ips_interdites={IP_MACHINE},
                hotes_voisins={VOISIN})
        self.assertEqual(statut, 200)
        self.assertIn(b"VCALENDAR", corps)
        # L'IP épinglée est celle qui a été jugée, et le nom part en SNI et en Host.
        args, kwargs = pool.call_args
        self.assertEqual(args[0], IP_MACHINE)
        self.assertEqual(kwargs["server_hostname"], VOISIN)

    def test_non_declare_reste_refuse(self):
        with patch("socket.getaddrinfo", side_effect=_resout({VOISIN: IP_MACHINE})), patch(POOL) as pool:
            with self.assertRaisesRegex(fetch.LectureRefusee, "ce serveur"):
                fetch.lire("https://%s/x.ics" % VOISIN, ips_interdites={IP_MACHINE},
                           hotes_voisins={"autre.example.com"})
            pool.assert_not_called()

    def test_voisin_qui_resout_en_prive_reste_refuse(self):
        for ip in ("127.0.0.1", "10.0.0.5", "169.254.169.254", "172.17.0.2", "::1"):
            with patch("socket.getaddrinfo", side_effect=_resout({VOISIN: ip})), patch(POOL) as pool:
                with self.assertRaisesRegex(fetch.LectureRefusee, "non publique"):
                    fetch.lire("https://%s/x.ics" % VOISIN, hotes_voisins={VOISIN})
                pool.assert_not_called()

    def test_nom_de_ce_serveur_jamais_voisin(self):
        # Déclaré voisin ET nom de ce serveur : s'abonner à son propre lien
        # ferait grossir l'agenda à chaque passage.
        with patch("socket.getaddrinfo", side_effect=_resout({VOISIN: IP_MACHINE})), patch(POOL) as pool:
            with self.assertRaisesRegex(fetch.LectureRefusee, "ce serveur"):
                fetch.lire("https://%s/x.ics" % VOISIN.upper(), hotes_interdits=[VOISIN],
                           ips_interdites={IP_MACHINE}, hotes_voisins={VOISIN})
            pool.assert_not_called()

    def test_redirection_vers_un_non_declare_de_la_meme_ip(self):
        table = {VOISIN: IP_MACHINE, "interne.example.com": IP_MACHINE}
        with patch("socket.getaddrinfo", side_effect=_resout(table)), patch(POOL) as pool:
            pool.return_value.request.return_value = _reponse(
                302, entetes={"Location": "https://interne.example.com/admin.ics"})
            with self.assertRaisesRegex(fetch.LectureRefusee, "ce serveur"):
                fetch.lire("https://%s/x.ics" % VOISIN, ips_interdites={IP_MACHINE},
                           hotes_voisins={VOISIN})
            self.assertEqual(pool.call_count, 1)

    def test_voisin_garde_port_et_schema(self):
        for url in ("https://%s:8443/x.ics" % VOISIN, "http://%s/x.ics" % VOISIN):
            with self.assertRaises(fetch.LectureRefusee):
                fetch.lire(url, hotes_voisins={VOISIN})

    def test_parametre_systeme(self):
        Param = self.env["ir.config_parameter"].sudo()
        Sub = self.env["bf.calendar.subscription"]
        Param.set_param("bf_calendar_subscribe.neighbour_hosts",
                        "Projets.Voisin.example.com, portail.voisin.example.com.  "
                        "https://schema.example.com *.joker.example.com hote.example.com:443 "
                        "localhost 10.0.0.5/x 93.184.216.34")
        self.assertEqual(Sub._bf_hotes_voisins(), {
            "projets.voisin.example.com", "portail.voisin.example.com"})
        Param.set_param("bf_calendar_subscribe.neighbour_hosts", "")
        self.assertEqual(Sub._bf_hotes_voisins(), set())

    def test_synchroniser_passe_les_voisins(self):
        self.env["ir.config_parameter"].sudo().set_param("bf_calendar_subscribe.neighbour_hosts", VOISIN)
        sub = self.env["bf.calendar.subscription"].create({
            "name": "Voisin", "url": "https://%s/calendar/share/x.ics" % VOISIN})
        with patch.object(fetch, "lire", return_value=(304, {}, b"")) as lire:
            sub._bf_synchroniser(force=True)
        self.assertEqual(lire.call_args.kwargs["hotes_voisins"], {VOISIN})
        self.assertEqual(sub.state, "ok")

    def test_adresse_publique_des_liens_est_un_nom_propre(self):
        Param = self.env["ir.config_parameter"].sudo()
        Param.set_param("bf_calendar_share.base_url", "https://liens.example.com/")
        with patch("socket.getaddrinfo", side_effect=_resout({"liens.example.com": IP_MACHINE})):
            hotes, _ips = self.env["bf.calendar.subscription"]._bf_adresses_propres()
        self.assertIn("liens.example.com", hotes)
