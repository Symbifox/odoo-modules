"""Les agendas et les contacts de l'instance, proposés au poste apparié.

L'extension Thunderbird ne peut créer ni carnet CardDAV ni agenda CalDAV (l'API
des extensions n'a que ``addressBooks.create({name})``, un carnet LOCAL vide, et
aucune API d'agenda ; une API expérimentale est écartée). Elle PROPOSE donc :
elle montre les adresses et remet une clé d'application, que la personne colle
dans l'assistant natif de Thunderbird.

Choix retenu : la clé est émise PAR L'APPARIEMENT. Le jeton
de l'appareil suffit, sans mot de passe retapé, et la clé meurt avec l'appareil.
⚠️ Ce que ça élargit : là où la session web par jeton est allumée
(``bf_email.extension_web_session``), un jeton volé ouvrait déjà tout
Odoo et la clé n'ajoute rien. Là où elle est éteinte (le défaut), un jeton volé
donne en plus la lecture et l'écriture des agendas et des carnets, partagés et
de la société compris. Révoquer l'appareil les reprend.

⛔ ``bf_email_management`` ne dépend PAS de ``bf_dav_server`` : tout passe par
``"bf.dav.service" in self.env``. Sans lui, la route rend 404 ``dav_absent`` et
la config annonce ``dav: false``.

⚠️ Une clé retirée reste acceptée jusqu'à 60 secondes par un processus qui l'a
déjà vue (``_AUTH_TTL`` de ``bf_dav_server``) : c'est le cas de toute clé retirée
depuis les préférences, pas propre à cette fonction.
"""
import logging
from datetime import timedelta

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, UserError

from odoo.addons.base.models.res_users import INDEX_SIZE

from .bf_email_mobile_device import TOKEN_IDLE_DAYS

_logger = logging.getLogger(__name__)

# La portée de bf_dav_server (models/res_users.py, DAV_SCOPE). Recopiée et non
# importée : l'importer ferait de bf_dav_server une dépendance.
DAV_SCOPE = "dav"


class BfEmailMobileDeviceDav(models.Model):
    _inherit = "bf.email.mobile.device"

    dav_key_id = fields.Integer(
        string="Calendar and contacts key", copy=False, readonly=True,
        help="The app password (scope « dav ») this device handed to its client. "
             "Revoked with the device.")

    def write(self, vals):
        # Même garde que `_PROTECTED_FIELDS` : planter l'id d'une clé d'autrui
        # sur son propre appareil, puis révoquer l'appareil, effacerait SA clé.
        if not self.env.su and "dav_key_id" in vals:
            raise AccessError(_("A device's token and user cannot be edited by hand."))
        res = super().write(vals)
        # Toutes les révocations passent ici : /logout, « Mes appareils », la
        # cascade des appareils approuvés, l'expiration pour inactivité (qui,
        # elle, ne descend pas aux approuvés, mais emporte bien SA clé) et le
        # balayage de `_gc_pending`. `0` et `None` désactivent aussi.
        if "active" in vals and not vals["active"]:
            self._bf_dav_revoquer_cle()
        return res

    def unlink(self):
        self._bf_dav_revoquer_cle()
        return super().unlink()

    @api.model
    def _gc_pending(self):
        """🔴 L'expiration pour inactivité ne se
        déclenche que quand le jeton se PRÉSENTE (``_resolve``). Un poste
        dissocié hors ligne, une extension retirée, un profil abandonné ne le
        présentent plus jamais : l'appareil restait actif, et sa clé ``dav``
        (que le serveur DAV accepte sans regarder l'appareil) vivait pour
        toujours. Balayés ici, au cron de relève, par le même chemin que
        l'expiration (``write``), qui emporte la clé. Seulement les appareils
        qui PORTENT une clé : les autres expirent toujours au premier appel.
        Le nombre rendu reste celui de la purge d'origine."""
        res = super()._gc_pending()
        limite = fields.Datetime.now() - timedelta(days=TOKEN_IDLE_DAYS)
        oublies = self.sudo().search([
            ("active", "=", True), ("dav_key_id", "!=", 0),
            "|", ("last_seen", "<", limite),
            "&", ("last_seen", "=", False), ("create_date", "<", limite),
        ])
        if oublies:
            _logger.info("bf.email mobile : %s appareil(s) inactif(s) depuis %s jours "
                         "révoqué(s) avec leur clé agenda et contacts.",
                         len(oublies), TOKEN_IDLE_DAYS)
            oublies.with_context(bf_email_sans_descendants=True).write({"active": False})
        return res

    # ------------------------------------------------------------------
    @staticmethod
    def _bf_dav_disponible(env):
        return "bf.dav.service" in env and "bf.dav.password.wizard" in env

    def _bf_dav_cle(self):
        """La clé vivante de CE poste, ou une recherche vide.

        Vide aussi quand la personne l'a retirée elle-même de ses préférences :
        l'id gardé ici ne prouve rien, la ligne de ``res_users_apikeys`` oui.
        """
        self.ensure_one()
        Keys = self.env["res.users.apikeys"].sudo()
        if not self.dav_key_id:
            return Keys
        cle = Keys.browse(self.dav_key_id).exists()
        if not cle or cle.scope != DAV_SCOPE or cle.user_id != self.user_id:
            return Keys
        return cle

    def _bf_dav_revoquer_cle(self):
        appareils = self.sudo().with_context(active_test=False).filtered("dav_key_id")
        if not appareils:
            return
        Keys = self.env["res.users.apikeys"].sudo()
        cles = Keys.browse(appareils.mapped("dav_key_id")).exists()
        # Seulement une clé `dav` de la même personne : l'id est un entier nu,
        # rien d'autre ne garantit qu'il désigne encore la clé remise.
        proprio = {d.dav_key_id: d.user_id for d in appareils}
        cles = cles.filtered(lambda k: k.scope == DAV_SCOPE and k.user_id == proprio.get(k.id))
        if cles:
            _logger.info("bf.email mobile : clé(s) agenda et contacts %s révoquée(s) avec "
                         "l'appareil %s.", cles.ids, appareils.ids)
            cles._remove()
        appareils.write({"dav_key_id": 0})

    @staticmethod
    def _bf_dav_lever_blocage(login):
        """Palliatif : l'ancienne clé, encore collée dans les agendas de
        Thunderbird, échoue à chaque synchronisation ; au dixième échec,
        bf_dav_server bloque ce login (par adresse IP) cinq minutes, NOUVELLE
        clé comprise. On lève le blocage dans CE processus ; les autres le
        lèvent seuls, d'où l'avertissement de l'extension."""
        try:
            from odoo.addons.bf_dav_server.models import res_users as dav
        except ImportError:
            return
        verrou = getattr(dav, "_AUTH_LOCK", None)
        echecs = getattr(dav, "_FAILS", None)
        if verrou is None or not isinstance(echecs, dict):
            return
        suffixe = "|%s" % login
        with verrou:
            for cle in [c for c in echecs if c.endswith(suffixe)]:
                echecs.pop(cle, None)

    def _bf_dav_env(self):
        """L'environnement de la PERSONNE, pas celui du jeton (usager public en
        sudo) : les listes et l'adresse doivent être celles que le serveur DAV
        et son assistant lui servent une fois connectée."""
        return self.env(user=self.user_id.id, su=False)

    def _bf_dav_adresses(self):
        user = self.user_id
        base = self._bf_dav_env()["bf.dav.password.wizard"]._bf_dav_public_url()
        return {
            "server": base,
            "login": user.login,
            "caldav": "%s/dav/calendars/%d/" % (base, user.id),
            "carddav": "%s/dav/addressbooks/%d/" % (base, user.id),
        }

    def _bf_dav_etat(self):
        """Ce que le poste peut proposer : adresses, noms des agendas et des
        carnets, et si CE poste a déjà sa clé. ``None`` sans bf_dav_server.

        Les listes sortent des MÊMES fonctions que le serveur DAV
        (``_visible_calendars``, ``_bf_dav_books_for``, ``_bf_dav_shared_for``),
        pour que le bandeau annonce ce que Thunderbird trouvera. Comme au
        premier PROPFIND, elles créent l'agenda et le carnet personnels s'ils
        n'existent pas encore.
        """
        self.ensure_one()
        if not self._bf_dav_disponible(self.env):
            return None
        env = self._bf_dav_env()
        user = env.user
        agendas = [cal.name for cal, niveau in env["bf.dav.service"]._visible_calendars(user)
                   if niveau]
        Book = env["bf.dav.addressbook"]
        carnets = [b.name for b in Book._bf_dav_books_for(user) if b.active]
        carnets += [b.name for b, _niveau in Book._bf_dav_shared_for(user)]
        cle = self._bf_dav_cle()
        return dict(self._bf_dav_adresses(), calendars=agendas, addressbooks=carnets, key={
            "exists": bool(cle),
            "created": fields.Datetime.to_string(cle.create_date) if cle else False,
        })

    def _bf_dav_emettre(self, remplacer=False):
        """Créer la clé ``dav`` de ce poste et la rendre, EN CLAIR, une seule fois.

        ``None`` quand le poste en a déjà une et que ``remplacer`` est faux : la
        remplacer couperait le Thunderbird qui s'en sert déjà, alors l'appelant
        doit le demander. Une clé par poste au plus.
        """
        self.ensure_one()
        if not self._bf_dav_disponible(self.env):
            raise UserError(_("Calendars and contacts are not installed on this instance."))
        user = self.user_id
        if user.share or not user.active:
            raise AccessError(_("Only internal users can sync calendars and contacts."))
        # Deux clics rapprochés (ou deux onglets) : sans verrou, chacun lisait
        # « pas de clé », chacun en créait une, et la première restait orpheline,
        # vivante et rattachée à aucun appareil. Le second verrou tombe en 40001,
        # qu'Odoo rejoue : il lit alors la clé de l'autre et rend 409.
        self.env.cr.execute(
            "SELECT id FROM bf_email_mobile_device WHERE id = %s FOR UPDATE", [self.id])
        self.invalidate_recordset(["dav_key_id"])
        if self._bf_dav_cle() and not remplacer:
            return None
        self._bf_dav_revoquer_cle()
        nom = self.with_context(lang=user.lang or "en_US").env._(
            "Calendar and contacts: %s", self.name or _("device %s", self.id))
        brute = self.env["res.users.apikeys"].with_user(user).sudo()._generate(
            DAV_SCOPE, nom, None)
        self.env.cr.execute(
            "SELECT id FROM res_users_apikeys WHERE user_id = %s AND scope = %s AND index = %s"
            " ORDER BY id DESC LIMIT 1", [user.id, DAV_SCOPE, brute[:INDEX_SIZE]])
        self.sudo().write({"dav_key_id": self.env.cr.fetchone()[0]})
        self._bf_dav_lever_blocage(user.login)
        _logger.info("bf.email mobile : clé agenda et contacts émise pour l'appareil %s (%s).",
                     self.id, user.login)
        return dict(self._bf_dav_adresses(), key=brute, name=nom)
