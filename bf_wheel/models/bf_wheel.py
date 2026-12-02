# -*- coding: utf-8 -*-
import hashlib
import json
import random
import secrets
from urllib.parse import quote as url_quote

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import clean_context

from odoo.addons.bf_live_base.models.color_utils import normalize_hex, palette_color, text_color

from .bf_wheel_attendee import NAME_MAX

# 🔴 Le tirage se fait ICI, pas dans le navigateur. Un générateur de module, pour
# qu'un essai puisse le remplacer sans qu'un appel RPC puisse forcer un gagnant :
# aucun paramètre, aucune clé de contexte n'ouvre cette porte en production.
_rng = random.SystemRandom()


class BfWheel(models.Model):
    _name = "bf.wheel"
    _description = "Roue de fortune"
    _order = "name, id"

    name = fields.Char(string="Nom", required=True)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one(
        "res.company", string="Société", index=True,
        default=lambda self: self.env.company)
    note = fields.Text(string="Note")

    # Les ponts ajoutent leurs sources par `selection_add` : la roue du socle ne
    # connaît que ses propres segments.
    source = fields.Selection(
        [("manual", "Les segments de la roue"),
         ("presence", "Les personnes présentes, par code QR")],
        string="Garniture", required=True, default="manual",
        help="D'où la roue tire ses candidats.")

    segment_ids = fields.One2many("bf.wheel.segment", "wheel_id", string="Segments")
    spin_ids = fields.One2many("bf.wheel.spin", "wheel_id", string="Tirages", readonly=True)

    attendee_ids = fields.One2many(
        "bf.wheel.attendee", "wheel_id", string="Présences",
        context={"active_test": False})
    attendee_count = fields.Integer(string="Présences en jeu", compute="_compute_attendee_count")
    checkin_open = fields.Boolean(
        string="Inscriptions ouvertes", readonly=True, copy=False,
        help="Tant qu'elles sont ouvertes, le code QR projeté inscrit qui le scanne.")
    # 🔴 Le jeton EST la clé de la page publique : qui l'a peut s'inscrire. Il se
    # projette devant la salle, donc il n'est pas un secret, mais il ne se devine
    # pas et il se renouvelle quand on vide la liste.
    checkin_token = fields.Char(string="Jeton du code QR", readonly=True, copy=False, index=True)
    checkin_url = fields.Char(string="Adresse du code QR", compute="_compute_checkin_url")
    checkin_limit = fields.Integer(
        string="Inscriptions au plus", default=1000,
        help="Passé ce nombre, la page refuse les inscriptions : un script ou une "
             "navigation privée répétée ne remplit pas la roue. À zéro, aucun plafond.")
    guest_identity = fields.Selection(
        [("full_name", "Son prénom et son nom"),
         ("pseudonym", "Un pseudonyme")],
        string="Une personne sans compte donne", required=True, default="full_name",
        help="Une personne connectée s'inscrit sous le nom de son compte. Une personne "
             "sans compte s'inscrit pour ce tirage seulement, sans créer de compte.")

    remove_drawn = fields.Boolean(
        string="Retirer le gagnant de la roue", default=False,
        help="Le segment tiré ne repart plus : la roue se vide tirage après tirage.")
    claim_enabled = fields.Boolean(
        string="Demander ses coordonnées à la personne tirée", default=False,
        help="Un tirage qui donne un prix doit pouvoir rejoindre qui l'a gagné.")
    claim_retention_days = fields.Integer(
        string="Conserver les renseignements personnels (jours)", default=90,
        help="Passé ce délai, une tâche planifiée efface le nom, la coordonnée et la "
             "liste des candidats des tirages, et la liste des présences. Le gagnant "
             "et les comptes restent, sauf sur une roue de présences, où le gagnant "
             "est le nom d'une personne : il cède la place à son rang. À zéro, rien "
             "n'est effacé automatiquement.")

    segment_count = fields.Integer(string="Nombre de segments", compute="_compute_counts")
    available_count = fields.Integer(string="Segments en jeu", compute="_compute_counts")
    spin_count = fields.Integer(string="Nombre de tirages", compute="_compute_counts")
    last_spin_id = fields.Many2one("bf.wheel.spin", string="Dernier tirage", compute="_compute_counts")

    _sql_constraints = [
        ("checkin_token_uniq", "unique(checkin_token)",
         "Deux roues ne partagent pas un jeton de code QR."),
        ("checkin_limit_positive",
         "CHECK (checkin_limit >= 0)",
         "Un plafond d'inscriptions ne peut pas être négatif."),
        ("claim_retention_positive",
         "CHECK (claim_retention_days >= 0)",
         "Un délai de conservation ne peut pas être négatif."),
    ]

    @api.depends("segment_ids", "segment_ids.drawn", "spin_ids")
    def _compute_counts(self):
        for wheel in self:
            wheel.segment_count = len(wheel.segment_ids)
            wheel.available_count = len(wheel.segment_ids.filtered(lambda s: not s.drawn))
            wheel.spin_count = len(wheel.spin_ids)
            wheel.last_spin_id = wheel.spin_ids[:1]

    @api.depends("attendee_ids.active", "attendee_ids.drawn")
    def _compute_attendee_count(self):
        for wheel in self:
            wheel.attendee_count = len(wheel.attendee_ids.filtered(
                lambda a: a.active and not a.drawn))

    @api.depends("checkin_token")
    def _compute_checkin_url(self):
        for wheel in self:
            wheel.checkin_url = (
                "%s/roue/%s" % (wheel.get_base_url(), wheel.checkin_token)
                if wheel.checkin_token else False)

    # ------------------------------------------------------------------
    # Les candidats
    # ------------------------------------------------------------------
    def _candidates(self):
        """La liste sur laquelle la roue tire, dans l'ordre où elle se dessine.

        Chaque candidat : `label` (ce qui s'écrit sur le segment), `weight`
        (entier ≥ 1), `color` (hex), `segment_id` (ou False quand le candidat ne
        vient pas d'un segment, par exemple des participants d'une séance).

        Les ponts surchargent cette méthode selon `source`. ⚠️ Un pont renvoie
        TOUJOURS une liste, jamais un ensemble vide déguisé en False.
        """
        self.ensure_one()
        if self.source == "presence":
            return self._candidates_from_presence()
        if self.source != "manual":
            return []
        segments = self.segment_ids.filtered(lambda s: not s.drawn).sorted(
            key=lambda s: (s.sequence, s.id))
        return [{
            "label": segment.name,
            "weight": max(1, segment.weight),
            "color": segment.color_hex,
            "segment_id": segment.id,
        } for segment in segments]

    def _candidates_from_presence(self):
        """Les personnes qui ont scanné le code QR, dans l'ordre d'arrivée.

        Deux personnes peuvent porter le même nom : ce sont deux parts. Le
        doublon se garde à l'inscription (un compte, un appareil), pas au nom.
        """
        # 🔴 `active` explicite : sans lui, un `active_test: False` venu du
        # contexte de l'appelant (RPC) mettait les présences RETIRÉES au tirage.
        presences = self.env["bf.wheel.attendee"].sudo().with_context(active_test=True).search([
            ("wheel_id", "=", self.id),
            ("active", "=", True),
            ("drawn", "=", False),
        ], order="create_date, id")
        return [{
            "label": presence.name,
            "weight": 1,
            "color": False,
            "segment_id": False,
            "attendee_id": presence.id,
        } for presence in presences]

    def _presence_display(self):
        """Ce que l'écran montre de la présence : le code, le compte, et les
        lignes qu'un pont ajoute (les membres d'une assemblée, par exemple)."""
        self.ensure_one()
        presences = self.env["bf.wheel.attendee"].sudo().with_context(active_test=True).search(
            [("wheel_id", "=", self.id), ("active", "=", True)])
        return {
            "open": self.checkin_open,
            "url": self.checkin_url if self.checkin_open else False,
            "count": len(presences),
            "lines": [],
        }

    def get_display_data(self):
        """Ce que l'écran doit dessiner AVANT qu'on touche au bouton.

        Publique, donc atteignable par RPC : elle vérifie elle-même le droit de
        lecture au lieu de s'en remettre à l'écran qui l'appelle.
        """
        self.ensure_one()
        self.check_access("read")
        return {
            "id": self.id,
            "name": self.name,
            "source": self.source,
            "claim_enabled": self.claim_enabled,
            "remove_drawn": self.remove_drawn,
            "can_spin": self._can_spin(raise_exception=False),
            "candidates": self._payload(self._candidates()),
            "presence": self._presence_display() if self.source == "presence" else False,
        }

    @staticmethod
    def _payload(candidates):
        """Ce que l'écran reçoit d'un candidat, l'encre de l'étiquette comprise.

        🔴 L'encre se calcule ICI, pour toutes les garnitures : sans elle, l'écran
        posait `fill=""` et les étiquettes retombaient au noir par défaut, illisible
        sur les parts foncées. Mesuré au navigateur, invisible aux essais Python,
        qui lisaient l'encre sur le SEGMENT sans vérifier qu'elle parte à l'écran.
        """
        charge = []
        for index, candidate in enumerate(candidates):
            # Un candidat qui ne vient pas d'un segment (les participants d'une
            # séance, les réponses d'une question) n'a pas de couleur à lui : il
            # prend celle de son rang, sinon la roue sort d'une seule teinte.
            couleur = normalize_hex(candidate.get("color")) or palette_color(index)
            charge.append({
                "label": candidate["label"],
                "weight": candidate["weight"],
                "color": couleur,
                "text_color": text_color(couleur),
            })
        return charge

    # ------------------------------------------------------------------
    # Le tirage
    # ------------------------------------------------------------------
    def _can_spin(self, raise_exception=True):
        """Qui peut faire tourner : qui lit la roue et appartient au groupe."""
        self.ensure_one()
        if self.env.su:
            return True
        if not self.has_access("read") or not self.env.user.has_group("bf_wheel.group_bf_wheel_user"):
            if raise_exception:
                raise AccessError(_(
                    "Faire tourner une roue demande le groupe « Roue de fortune / "
                    "Utilisateur » et le droit de lire cette roue."))
            return False
        return True

    @staticmethod
    def _draw_index(weights):
        """Le rang gagnant, chaque poids pesant ce qu'il dit.

        On tire un entier dans le poids total et on marche la liste : pas de
        flottant, donc pas d'arrondi qui prêterait un cheveu de chance de plus
        au dernier segment.
        """
        total = sum(weights)
        if total <= 0:
            raise UserError(_("La roue n'a aucun candidat à tirer."))
        ticket = _rng.randrange(total)
        running = 0
        for index, weight in enumerate(weights):
            running += weight
            if ticket < running:
                return index
        return len(weights) - 1  # inatteignable : la somme borne le billet

    def action_spin(self):
        """Tire, écrit le registre, et rend à l'écran de quoi rejoindre le résultat."""
        self.ensure_one()
        self._can_spin()
        candidates = self._candidates()
        if not candidates:
            raise UserError(_(
                "La roue « %(name)s » n'a aucun candidat en jeu.", name=self.name))
        index = self._draw_index([c["weight"] for c in candidates])
        winner = candidates[index]

        # Le registre s'écrit en sudo : faire tourner n'est pas écrire. ⚠️ Et sans
        # le contexte de l'appelant, dont les `default_*` fixeraient des champs du
        # registre à l'insu de tout le monde.
        spin = self.env["bf.wheel.spin"].sudo().with_context(
            **clean_context(self.env.context)).create({
                "wheel_id": self.id,
                "winner_label": winner["label"],
                "segment_id": winner["segment_id"] or False,
                "winner_index": index,
                "candidate_count": len(candidates),
                "weight_total": sum(c["weight"] for c in candidates),
                "source": self.source,
                "spun_by_id": self.env.user.id,
                "attendee_id": winner.get("attendee_id") or False,
                "candidates": json.dumps(
                    [{"label": c["label"], "weight": c["weight"]} for c in candidates],
                    ensure_ascii=False),
            })

        if self.remove_drawn and winner["segment_id"]:
            self.env["bf.wheel.segment"].sudo().browse(winner["segment_id"]).write({"drawn": True})
        if self.remove_drawn and winner.get("attendee_id"):
            self.env["bf.wheel.attendee"].sudo().browse(winner["attendee_id"]).write({"drawn": True})

        return {
            "spin_id": spin.id,
            "winner_index": index,
            "winner_label": winner["label"],
            "claim_enabled": self.claim_enabled,
            # La liste EXACTE d'où sort le résultat : l'écran la redessine avant de
            # tourner. Entre l'affichage et le bouton, un participant a pu rejoindre
            # la séance, et la roue de l'écran ne serait plus celle du tirage.
            "candidates": self._payload(candidates),
        }

    def action_reset_drawn(self):
        """Remet tous les segments en jeu. Le registre, lui, ne bouge pas."""
        for wheel in self:
            wheel.segment_ids.filtered("drawn").write({"drawn": False})
            # Une présence ne s'écrit qu'en sudo : la remise en jeu est un geste
            # de qui modifie la roue, contrôlé juste au-dessus par l'écriture des
            # segments, et contrôlé ici pour une roue sans segment.
            wheel.check_access("write")
            wheel.attendee_ids.filtered("drawn").sudo().write({"drawn": False})

    # ------------------------------------------------------------------
    # Le code QR
    # ------------------------------------------------------------------
    def action_open_checkin(self):
        """Ouvre les inscriptions : le code QR projeté inscrit qui le scanne.

        🔴 Le jeton change à CHAQUE ouverture : une roue réutilisée l'année
        suivante ne doit pas accepter la photo du code de l'an passé. Le code à
        l'écran suit tout seul ; seule une page restée ouverte sur l'ancien code
        rend 404.
        """
        for wheel in self:
            wheel.check_access("write")
            wheel.sudo().write({
                "checkin_open": True,
                "checkin_token": secrets.token_urlsafe(18),
            })
        return True

    def action_close_checkin(self):
        """Ferme les inscriptions. La liste reste, et la roue tire encore."""
        for wheel in self:
            wheel.check_access("write")
        self.sudo().write({"checkin_open": False})
        return True

    def action_clear_attendees(self):
        """Vide la liste des présents, pour un nouvel événement.

        Le jeton change avec : une photo du code d'hier n'inscrit personne à
        l'événement d'aujourd'hui.
        """
        for wheel in self:
            wheel.check_access("write")
            wheel.attendee_ids.sudo().unlink()
            wheel.sudo().write({
                "checkin_token": secrets.token_urlsafe(18),
            })
        return True

    @staticmethod
    def _device_hash(device_token):
        return hashlib.sha256(device_token.encode()).hexdigest() if device_token else False

    def _find_attendee(self, user=None, device_token=None):
        """La présence déjà inscrite par ce compte ou cet appareil, retirée
        comprise : une inscription retirée ne se refait pas du même appareil."""
        self.ensure_one()
        Attendee = self.env["bf.wheel.attendee"].sudo().with_context(active_test=False)
        if user and not user._is_public():
            presence = Attendee.search(
                [("wheel_id", "=", self.id), ("user_id", "=", user.id)], limit=1)
            if presence:
                return presence
        empreinte = self._device_hash(device_token)
        if empreinte:
            return Attendee.search(
                [("wheel_id", "=", self.id), ("device_hash", "=", empreinte)], limit=1)
        return Attendee

    def _guest_name(self, first_name="", last_name="", pseudonym=""):
        """Le nom qu'une personne sans compte inscrit, ou une erreur à lui dire."""
        self.ensure_one()
        def propre(valeur):
            return " ".join((valeur or "").split())
        if self.guest_identity == "pseudonym":
            nom = propre(pseudonym)
            if not nom:
                raise UserError(_("Il faut un pseudonyme."))
        else:
            prenom, nom_famille = propre(first_name), propre(last_name)
            if not prenom or not nom_famille:
                raise UserError(_("Il faut un prénom et un nom."))
            nom = "%s %s" % (prenom, nom_famille)
        if len(nom) > NAME_MAX:
            raise UserError(_(
                "Un nom de %(max)s caractères au plus : il s'écrit sur une part de la roue.",
                max=NAME_MAX))
        return nom

    def _register_attendee(self, user=None, device_token=None, name=None):
        """Inscrit une personne à la roue, et rend sa présence.

        Appelée par la page publique, en sudo, après ses propres contrôles. Une
        personne connectée s'inscrit sous le nom de son compte ; une personne
        sans compte sous le nom qu'elle donne. Les ponts surchargent cette
        méthode pour ce qui suit une inscription (la présence à une assemblée).
        """
        self.ensure_one()
        if not self.checkin_open:
            raise UserError(_("Les inscriptions à « %(name)s » sont fermées.", name=self.name))
        if self.source != "presence":
            raise UserError(_("La roue « %(name)s » ne tire pas parmi les personnes présentes.", name=self.name))
        if not device_token:
            # 🔴 Sans témoin, la garde « un appareil, une inscription » ne voit
            # rien : un navigateur qui refuse les témoins s'inscrirait autant de
            # fois qu'il recharge la page.
            raise UserError(_(
                "Ce navigateur refuse les témoins (cookies) : ils servent à ce qu'un "
                "appareil n'inscrive qu'une personne. Autorisez-les pour cette page."))
        deja = self._find_attendee(user=user, device_token=device_token)
        connecte = bool(user and not user._is_public())
        if deja and connecte and deja.active and deja.kind == "guest" and not deja.user_id:
            # La personne qui s'était inscrite sans compte s'est connectée sur le
            # même appareil : c'est la même personne, et sa part passe sous le nom
            # de son compte. Sans ça, la garde de l'appareil l'empêcherait pour
            # toujours de s'inscrire sous son compte.
            deja.sudo().write({
                "kind": "user",
                "user_id": user.id,
                "name": (user.partner_id.name or user.name or "").strip()[:NAME_MAX],
            })
            return deja
        if deja:
            return deja
        if self.checkin_limit:
            # Les présences EN JEU seulement : une rafale retirée en lot ne doit
            # pas laisser la roue « complète » pour les vraies personnes.
            inscrites = self.env["bf.wheel.attendee"].sudo().with_context(
                active_test=True).search_count([("wheel_id", "=", self.id), ("active", "=", True)])
            if inscrites >= self.checkin_limit:
                raise UserError(_(
                    "Ce tirage est complet : %(n)s inscriptions. Adressez-vous à l'animation.",
                    n=self.checkin_limit))
        vals = {
            "wheel_id": self.id,
            "device_hash": self._device_hash(device_token),
        }
        if connecte:
            vals.update({"kind": "user", "user_id": user.id,
                         "name": (user.partner_id.name or user.name or "").strip()[:NAME_MAX]})
        else:
            if not (name or "").strip():
                raise UserError(_("Il faut un nom."))
            vals.update({"kind": "guest", "name": name.strip()})
        Attendee = self.env["bf.wheel.attendee"].sudo()
        try:
            # 🔴 Un point de sauvegarde : deux touches simultanées sur le même
            # téléphone font deux requêtes, et la contrainte de la base refuse la
            # seconde. Sans lui, l'erreur empoisonnerait toute la transaction.
            with self.env.cr.savepoint():
                return Attendee.create(vals)
        except Exception:  # noqa: BLE001 — la contrainte d'unicité, relue juste après
            deja = self._find_attendee(user=user, device_token=device_token)
            if deja:
                return deja
            raise

    def _checkin_values(self, user, presence, error=None, form=None):
        """Ce que la page du code QR montre à la personne qui l'a scanné."""
        self.ensure_one()
        connecte = bool(user and not user._is_public())
        if presence and not presence.active:
            etat = "removed"
        elif presence and connecte and presence.kind == "guest" and self.checkin_open:
            # Inscrite sans compte sur cet appareil, puis connectée : elle peut
            # confirmer sous son compte (voir `_register_attendee`).
            etat = "confirm"
        elif presence and connecte and presence.user_id and presence.user_id != user:
            # Un autre compte s'est inscrit depuis cet appareil : un appareil
            # inscrit une seule personne, et on ne lui montre pas le nom de l'autre.
            etat = "other"
        elif presence:
            etat = "registered"
        elif not self.checkin_open:
            etat = "closed"
        elif connecte:
            etat = "confirm"
        else:
            etat = "form"
        return {
            "wheel": self,
            "company": self.company_id or self.env.company,
            "etat": etat,
            "presence": presence,
            "user_name": (user.partner_id.name or user.name) if connecte else "",
            "guest_identity": self.guest_identity,
            "error": error,
            "form": form or {},
            "login_url": "/web/login?redirect=%s" % url_quote("/roue/%s" % self.checkin_token),
            "notes": self._checkin_notes(user, presence) if presence else [],
            "confirm_notes": self._checkin_confirm_notes(user) if etat == "confirm" else [],
            "title": self.name,
        }

    def _checkin_notes(self, user, presence):
        """Les lignes qu'un pont ajoute sous « Votre présence est notée »."""
        return []

    def _checkin_confirm_notes(self, user):
        """Ce qu'un pont annonce AVANT le bouton « Confirmer ma présence » : ce
        que le bouton fera de plus que d'inscrire au tirage."""
        return []

    def action_open_projector(self):
        self.ensure_one()
        self.check_access("read")
        return {
            "type": "ir.actions.client",
            "tag": "bf_wheel.projector",
            "name": self.name,
            "params": {"wheel_id": self.id},
            "target": "fullscreen",
        }

    def action_view_attendees(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Présences à « %(name)s »", name=self.name),
            "res_model": "bf.wheel.attendee",
            "view_mode": "list",
            "domain": [("wheel_id", "=", self.id)],
            "context": {"active_test": False, "default_wheel_id": self.id},
        }

    def action_view_spins(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": _("Tirages de « %(name)s »", name=self.name),
            "res_model": "bf.wheel.spin",
            "view_mode": "list,form",
            "domain": [("wheel_id", "=", self.id)],
            "context": {"default_wheel_id": self.id, "search_default_wheel_id": self.id},
        }
