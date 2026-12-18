# -*- coding: utf-8 -*-
"""La page que le client ouvre sans compte : `/progression/<projet>/<jeton>`.

Trois gardes, et toutes répondent la même chose (404) : projet absent, jeton
faux, portail fermé. Distinguer les cas renseignerait un visiteur sur
l'existence d'un projet.

⚠️ Le jeton voyage dans le chemin : la page ne charge rien d'externe, et
l'en-tête `Referrer-Policy: no-referrer` empêche qu'un lien sortant le
transmette. `X-Robots-Tag` tient la page hors des moteurs, au cas où l'adresse
se retrouverait collée quelque part de public.
"""
import logging
from email.utils import parseaddr
from urllib.parse import unquote, urlsplit

from psycopg2 import IntegrityError, OperationalError
from werkzeug.utils import redirect

from odoo import _, fields, http
from odoo.exceptions import AccessError
from odoo.http import request

from ..models.progression_document import DepotRefuse
from ..models.project_project import adresse_livrable, jetons_egaux

_logger = logging.getLogger(__name__)

# L'enveloppe multipart d'un dépôt (séparateurs, en-têtes, jeton CSRF) tient
# largement là-dedans.
MARGE_FORMULAIRE = 64 * 1024

# Le témoin de l'appareil reconnu. Un par mandat, et son chemin le borne au
# mandat : le témoin d'un dossier ne voyage pas vers un autre.
TEMOIN_APPAREIL = "bf_progression_device_%s"

EN_TETES = [
    ("Referrer-Policy", "no-referrer"),
    # Ni dans un cadre : la page porte un formulaire d'accès.
    ("X-Frame-Options", "DENY"),
    ("X-Robots-Tag", "noindex, nofollow"),
    ("Cache-Control", "no-store"),
]


class ProgressionPortail(http.Controller):

    @classmethod
    def _progression_projet(cls, project_id, token, exiger_otp=True):
        """Le projet en sudo si les gardes passent, sinon None.

        Un projet archivé ne répond plus : le mandat est clos, son adresse aussi.

        🔴 `exiger_otp` par DÉFAUT : tout chemin qui ne le désactive pas est
        protégé par le code, y compris ceux des modules ponts, qui n'ont rien à
        savoir de la double authentification. Seule la page elle-même le
        désactive, parce qu'elle doit rendre le formulaire du code plutôt qu'un
        404 — c'est elle qui demande le code, pas elle qui le refuse.
        """
        projet = request.env["project.project"].sudo().browse(project_id).exists()
        if (not projet or not projet.active or not token
                or not projet.progression_portal_published):
            return None
        if not jetons_egaux(projet.progression_portal_token or "", token):
            return None
        # 🔴 18.0.2.13.0 : l'adresse appartient à la partie pour qui
        # elle a été émise. Si la page en nomme une autre (un chemin que les
        # crochets d'écriture ne suivent pas), l'ancienne adresse ne s'ouvre
        # plus ; la nouvelle s'émet quand on copie ou publie l'adresse.
        if not projet._progression_adresse_valide():
            return None
        if exiger_otp and not cls._progression_appareil_reconnu(projet):
            return None
        return projet

    @classmethod
    def _progression_appareil_reconnu(cls, projet):
        """Vrai si le mandat ne demande pas de code, ou si cet appareil l'a
        déjà prouvé."""
        if not projet._progression_otp_exige():
            return True
        jeton = request.httprequest.cookies.get(TEMOIN_APPAREIL % projet.id)
        return bool(request.env["bf.progression.device"].sudo()._reconnaitre(projet, jeton))

    @staticmethod
    def _progression_courriel_masque(adresse):
        """`a***@domaine.com` : assez pour que le client reconnaisse SA boîte,
        pas assez pour apprendre une adresse à qui a trouvé le lien.

        ⚠️ L'adresse peut arriver formatée (« Jean <jean@x.ca> ») : elle se
        découpe avant, sinon le masque rendait `J***@x.ca>`. Et une partie
        locale d'un seul caractère ne se masque pas elle-même — on en garde
        alors zéro.
        """
        _nom, adresse = parseaddr(adresse or "")
        if "@" not in adresse:
            return ""
        local, domaine = adresse.rsplit("@", 1)
        debut = local[:1] if len(local) > 1 else ""
        return "%s***@%s" % (debut, domaine)

    @staticmethod
    def _progression_document_permis(projet, document_id):
        """La pièce, si elle est active et attendue à une étape faite ou en cours
        de ce projet ; sinon None. Le dépôt direct et le pont S3 passent par ici."""
        try:
            document_id = int(document_id)
        except (TypeError, ValueError):
            return None
        document = request.env["bf.progression.document"].sudo().browse(document_id).exists()
        # Un lien n'est pas une pièce : rien ne s'y dépose, ni par le dépôt
        # direct ni par le pont S3, qui passent tous deux par ici.
        if not document or not document.active or document.kind != "deposit":
            return None
        # 18.0.2.14.1 : une pièce que CE mandat a retirée n'est pas attendue de
        # lui, même si l'étape la porte pour les autres.
        if document in projet.sudo().progression_hidden_element_ids:
            return None
        permises = [e for e in projet._progression_portal_steps()
                    if e["state"] in ("done", "current")]
        if not any(document.stage_id.id in e["stage_ids"] for e in permises):
            return None
        return document

    # Les messages qu'affiche la page après un dépôt. La clé voyage dans
    # l'adresse : jamais de texte libre venu du visiteur.
    MESSAGES = ("received", "missing", "type", "empty", "too_large", "rate", "noted")

    @classmethod
    def _progression_valeurs(cls, projet):
        """Ce que le gabarit reçoit. Un module pont étend ce dict, pas la garde."""
        etapes = projet._progression_portal_steps()
        for etape in etapes:
            etape["documents"] = projet._progression_portal_documents(etape)
            etape["links"] = projet._progression_portal_liens(etape)
        return {
            "project": projet,
            "partner": projet.partner_id,
            # Celui que la page NOMME. Par défaut le client du projet, et un
            # module pont le remplace par le bénéficiaire du mandat. `partner`
            # reste dans le dict (un pont peut en avoir besoin), mais le gabarit
            # ne le lit plus pour se présenter.
            "portal_client": projet.partner_id.commercial_partner_id,
            # Ce que le mandat écrit sur la page : le nom public du
            # programme, où le poser, et la note de confidentialité. Dans le
            # dict plutôt que lus du projet par le gabarit, pour la même raison
            # que `portal_client` : un module pont les remplace (un programme
            # porté par le bénéficiaire, une note de société) sans toucher au
            # gabarit.
            "program_label": projet.progression_program_label or "",
            "program_label_position": (
                projet.progression_program_label_position or "overline"),
            "confidentiality_note": projet.progression_confidentiality_note or "",
            "company": projet.company_id or request.env.company,
            "steps": etapes,
            "token": projet.progression_portal_token,
            "deposit_mode": cls._progression_mode_de_depot(projet),
            "max_upload_mb": request.env["bf.progression.deposit"].sudo()._plafond_octets() // (1024 * 1024),
            # Vrai sur l'aperçu du personnel seulement : la page du client ne
            # le pose jamais.
            "preview": False,
        }

    @classmethod
    def _progression_mode_de_depot(cls, projet):
        """« direct » : le fichier passe par Odoo. Un module pont (S3) le change."""
        return "direct"

    @classmethod
    def _progression_langue_du_lecteur(cls, projet):
        """La langue de celui qui LIT la page. Un module pont la remplace.

        Seule cette ligne-là change selon le lecteur ; la bascule, elle, reste
        celle de `_progression_langue` ci-dessous, et un pont n'a pas à la
        recopier pour en changer la source.
        """
        return projet.partner_id.lang

    @classmethod
    def _progression_langue(cls, projet):
        """La langue du client du mandat, posée sur la REQUÊTE.

        🔴 `classmethod` et non `staticmethod` : c'est `cls` qui fait trouver la
        version d'un module pont. En statique, la méthode appelée serait figée
        sur celle écrite ici.
        """
        langue = cls._progression_langue_du_lecteur(projet)
        # ⚠️ La bascule ne va que vers une langue INSTALLÉE : poser une langue
        # absente de la base ferait lever le premier champ traduit touché.
        actives = [code for code, _nom in request.env["res.lang"].get_installed()]
        if langue in actives and request.env.context.get("lang") != langue:
            request.update_context(lang=langue)
        return projet.with_context(lang=request.env.context.get("lang"))

    @http.route(
        ["/progression/<int:project_id>/<string:token>"],
        # website=True : là où le module `website` est installé (la démo), il étend
        # la mise en page publique et attend `website` dans le rendu ; sans lui, 500.
        # Sans `website`, le drapeau est ignoré.
        # 🔴 `multilang=False` (18.0.2.12.1) : sur une instance à deux langues,
        # un navigateur hors de la langue par défaut était renvoyé vers
        # `/<langue>/progression/…`, où le témoin d'appareil (chemin
        # `/progression/<id>/`) ne suivait pas : après un code juste, la page en
        # redemandait un, et un courriel de plus partait. La page parle déjà la
        # langue du client du mandat : le préfixe n'apportait rien.
        type="http", auth="public", methods=["GET"], website=True,
        multilang=False, sitemap=False)
    def progression_page(self, project_id, token, **kw):
        # 🔴 Une adresse DÉJÀ préfixée (`/en/progression/…` : un signet ou
        # l'historique d'avant 18.0.2.12.1) échappe à `multilang=False`. Odoo
        # n'y trouve pas la route, retire le préfixe et sert la page en 200
        # sous l'adresse préfixée, où le témoin d'appareil ne suit pas : un
        # code par visite. On la ramène sans préfixe. `REQUEST_URI` garde
        # l'adresse demandée ; absente (gevent), rien ne change. On ne renvoie
        # que si elle DIFFÈRE du chemin servi : jamais de boucle, même quand
        # le site a renommé la route par une réécriture 308.
        origine = unquote(urlsplit(
            request.httprequest.environ.get("REQUEST_URI") or "").path)
        if origine and origine != request.httprequest.path:
            return request.redirect_query(
                request.httprequest.path, request.httprequest.args, code=303)
        # `exiger_otp=False` : si le mandat demande un code, c'est cette page
        # qui le demande, elle ne peut pas se refuser elle-même.
        projet = self._progression_projet(project_id, token, exiger_otp=False)
        if projet is None:
            return request.not_found()
        try:
            # La langue du client du mandat d'abord : c'est lui qui lit la page.
            # Elle passe dans le contexte de la REQUÊTE, sinon les libellés du
            # gabarit suivraient le navigateur et les données la fiche.
            # ⚠️ DANS le `try` : cet appel lit des enregistrements, et un module
            # pont peut y en lire d'autres. Hors du `try`, une donnée aberrante
            # y rendait un 500 au visiteur, contre la promesse du module.
            projet = self._progression_langue(projet)
            # 🔴 APRÈS la bascule de langue : la page du code se rendait en
            # anglais à un client francophone, parce qu'elle sortait avant.
            valeurs = self._progression_valeurs(projet)
            if not self._progression_appareil_reconnu(projet):
                # Les valeurs sont déjà calculées : le formulaire du code n'a
                # pas à refaire les étapes, les pièces et l'état du questionnaire.
                return self._progression_demander_le_code(
                    projet, token, nomme=valeurs.get("portal_client"))
            message = kw.get("message")
            valeurs["message"] = message if message in self.MESSAGES else None
        except (IntegrityError, OperationalError):
            # Depuis 18.0.2.13.2, ce chargement n'envoie plus de code
            # et n'écrit plus que `last_seen` d'un appareil reconnu. L'erreur de
            # sérialisation remonte quand même au rejeu d'Odoo, par prudence :
            # un module pont peut écrire ici.
            raise
        except Exception:
            # ⚠️ Route PUBLIQUE : une donnée aberrante ne rend pas un 500 au
            # visiteur. On refuse comme le reste et on le journalise.
            _logger.exception("Portail Progression illisible pour le projet %s", project_id)
            return request.not_found()
        reponse = request.render(
            "bf_stepbystep_clients.progression_portal_page", valeurs,
            headers=EN_TETES)
        # 🔴 L'appareil est reconnu : son témoin se repose sous TOUS ses chemins
        # (18.0.2.12.1). Un appareil reconnu avant cette version, ou avant
        # l'activation d'une langue, n'avait que le chemin nu, et le formulaire
        # préfixé d'un pont (questionnaire) répondait 404 jusqu'à son expiration.
        # Même valeur, rien de neuf n'est délivré ; la validité reste celle de
        # l'appareil en base.
        jeton_appareil = request.httprequest.cookies.get(TEMOIN_APPAREIL % projet.id)
        if jeton_appareil and projet._progression_otp_exige():
            self._progression_poser_temoin(reponse, projet, jeton_appareil)
        return reponse

    @http.route(
        ["/progression/preview/<int:project_id>"],
        # 🔴 `auth="user"` laisse entrer un usager PORTAIL : la garde de
        # publication (groupe « Projet : administrateur » et droit d'écrire CE
        # projet) fait le tri, et tout refus répond 404 comme la page du client.
        # `multilang=False` : comme la page du client, qu'il montre.
        type="http", auth="user", methods=["GET"], website=True,
        multilang=False, sitemap=False)
    def progression_preview(self, project_id, **kw):
        """La page du client, vue par le personnel : sans jeton ni code.

        🔴 Une route à part, et non une exemption dans la garde du code : la
        page du client garde ses gardes et son comportement (seule une
        enveloppe `fieldset`, sans attribut, s'ajoute à son DOM). L'aperçu n'envoie aucun code
        et n'écrit rien. Ses formulaires (dépôt direct, dépôt S3, questionnaire
        des modules ponts) sont rendus désactivés : un clic du personnel y
        aurait déposé une pièce, ou ouvert le questionnaire, au nom du client.
        """
        try:
            projet = request.env["project.project"].browse(project_id).exists()
            if not projet:
                return request.not_found()
            projet._progression_exiger_le_droit_de_publier()
        except AccessError:
            return request.not_found()
        projet = projet.sudo()
        if not projet.active or not projet.progression_portal_published:
            return request.not_found()
        try:
            projet = self._progression_langue(projet)
            valeurs = self._progression_valeurs(projet)
            valeurs["message"] = None
            valeurs["preview"] = True
        except Exception:
            _logger.exception("Aperçu Progression illisible pour le projet %s", project_id)
            return request.not_found()
        return request.render(
            "bf_stepbystep_clients.progression_portal_page", valeurs,
            headers=EN_TETES)

    @classmethod
    def _progression_demander_le_code(cls, projet, token, message=None, nomme=None,
                                      envoyer=False):
        """Rend la page du code : le bouton « Send me a code » tant qu'aucun
        code n'est en vol, le champ du code dès qu'il y en a un.

        🔴 18.0.2.13.2 : seul `envoyer=True`, c'est-à-dire le POST du
        bouton, fait partir un courriel. Un GET n'envoie RIEN. Avant, le premier
        chargement envoyait le code : un `curl` de vérification faisait partir
        de vrais courriels « Votre code d'accès » chez des clients, et un
        détonateur de liens (Safe Links, antivirus) le faisait
        partir avant le clic du client. Un détonateur ne poste pas de formulaire.
        """
        Otp = request.env["bf.progression.otp"].sudo()
        destinataire = cls._progression_destinataire_du_code(projet, nomme=nomme)
        if envoyer:
            otp, raison = cls._progression_envoyer(projet, destinataire)
            # ⚠️ L'adresse ANNONCÉE est celle où le code est parti, pas celle
            # qu'on écrirait maintenant : corriger la fiche pendant qu'un code
            # est en vol faisait annoncer la nouvelle adresse pour un courriel
            # déjà envoyé à l'ancienne.
            if otp and otp.email:
                destinataire = otp.email
            # ⚠️ Un code déjà en vol se DIT aussi : le premier chargement du
            # lien est souvent celui d'un détonateur de liens (Safe Links, un
            # antivirus de courriel), donc le code et son horloge partent avant
            # le clic du client. Sans message, il trouvait un champ vide, sans
            # adresse ni échéance.
            message = raison
        en_vol = Otp._code_en_vol(projet)
        # Un code dont l'envoi a échoué n'est pas « en vol » pour la page. Le
        # chargement le DIT (lecture seule : il ne tue rien), et le bouton
        # revient ; c'est son POST qui tue le code mort et en envoie un autre.
        if en_vol and en_vol._envoi_en_echec():
            en_vol = Otp.browse()
            if not message:
                message = "not_sent"
        if en_vol and not message:
            # ⚠️ L'adresse ANNONCÉE est celle où le code est parti, pas celle
            # qu'on écrirait maintenant.
            message = "sent"
        if en_vol and en_vol.email and message == "sent":
            destinataire = en_vol.email
        adresse = cls._progression_courriel_masque(destinataire)
        # Sans code en vol, ce que le POST refuserait se lit sans rien écrire :
        # le bouton ne promet pas un envoi qui sera refusé à coup sûr, et la
        # page dit pourquoi. Il remplace « wrong » et « expired » quand le code
        # vient de s'épuiser : « réessayez » ne mène plus nulle part.
        refus = None if en_vol else cls._progression_refus_previsible(
            Otp, projet, destinataire)
        if refus and message in (None, "wrong", "expired"):
            message = refus
        # L'échéance annoncée est celle du code en vol, pas la durée d'un code
        # neuf : rechargée à la 28e minute, la page disait encore « 30 minutes ».
        minutes = Otp._minutes()
        if en_vol:
            reste = (en_vol.expires_at - fields.Datetime.now()).total_seconds()
            minutes = max(1, -(-int(reste) // 60))
        niveau, texte = cls._progression_texte_du_code(message, adresse, minutes)
        bouton = not en_vol and not refus and message not in (
            "no_email", "too_many", "too_many_today")
        valeurs = {
            "project": projet,
            "company": projet.company_id or request.env.company,
            "token": token,
            # Le message est une PHRASE entière, bâtie en Python : un texte de
            # gabarit coupé par un `<t t-out/>` entre au catalogue en morceaux
            # (le module en porte déjà un : « The file is too large (maximum »).
            "message_niveau": niveau,
            "message_texte": texte,
            "code_en_vol": bool(en_vol),
            "bouton_envoyer": bouton,
            "invitation_texte": _(
                "To open this page, we will send a six-digit code to %(adresse)s.",
                adresse=adresse) if bouton and not texte else "",
        }
        return request.render(
            "bf_stepbystep_clients.progression_portal_otp", valeurs, headers=EN_TETES)

    @classmethod
    def _progression_envoyer(cls, projet, destinataire):
        """Envoie le code (ou réutilise celui en vol) : `(otp, raison)`.

        Le seul appel à `_envoyer` du portail ; seul le POST du bouton y mène.
        """
        Otp = request.env["bf.progression.otp"].sudo()
        # Un code dont l'envoi a échoué : le chargement l'a déjà DIT au
        # client, et ce clic en demande un autre. On le tue avant
        # `_envoyer`, qui sinon le tuerait sans rien renvoyer : un clic
        # pour rien, puis un second pour l'envoi. Sa ligne reste au plafond.
        mort = Otp._code_en_vol(projet)
        if mort and mort._envoi_en_echec():
            mort._tuer()
        return Otp._envoyer(
            projet, destinataire=destinataire,
            ip=request.httprequest.remote_addr)

    @classmethod
    def _progression_refus_previsible(cls, Otp, projet, destinataire):
        """Ce que `_envoyer` refuserait, lu SANS rien écrire ; None s'il
        enverrait.

        Mêmes gardes, même ordre que `_envoyer`, sauf le verrou de ligne : le
        plafond horaire se relit ici sans verrou, et le POST le recompte sous
        verrou. ⚠️ Ne vaut que sans code en vol : un code en vol se réutilise,
        il ne passe par aucun plafond.
        """
        if not adresse_livrable(destinataire):
            return "no_email"
        if not Otp._file_courriel_tourne():
            return "not_sent"
        if Otp._code_epuise(projet):
            return "too_many"
        if Otp._essais_du_jour(projet) >= Otp._essais_par_jour():
            return "too_many_today"
        depuis = fields.Datetime.subtract(fields.Datetime.now(), hours=1)
        recents = Otp.search_count([
            ("project_id", "=", projet.id), ("sent_at", ">=", depuis)])
        if recents >= Otp._codes_par_heure():
            return "too_many"
        return None

    @classmethod
    def _progression_texte_du_code(cls, message, adresse, minutes):
        """Le niveau et la phrase du message, ou `(None, "")`."""
        if message == "sent":
            return "info", _(
                "A six-digit code has been sent to %(adresse)s. It expires in "
                "%(minutes)s minutes.", adresse=adresse, minutes=minutes)
        if message == "wrong":
            return "danger", _("That code does not match. Check the email and try again.")
        if message == "expired":
            return "warning", _("That code has expired. Ask for a new one below.")
        if message == "too_many":
            return "danger", _("Too many codes have been asked for in the last hour. Try again later.")
        if message == "too_many_today":
            # ⚠️ Sa propre phrase : « dans la dernière heure, réessayez plus
            # tard » envoyait le vrai client réessayer pendant 24 heures sans
            # jamais comprendre, et sans savoir qu'un geste interne le débloque.
            return "danger", _("Too many attempts today. Try again tomorrow, or contact us to reopen the page.")
        if message == "no_email":
            return "danger", _("This mandate has no email address on file. Contact us so we can open the page for you.")
        if message == "not_sent":
            return "danger", _("The code could not be sent. Contact us so we can open the page for you.")
        return None, ""

    @classmethod
    def _progression_destinataire_du_code(cls, projet, nomme=None):
        """L'adresse où part le code : celle de la partie que la PAGE nomme.

        🔴 Et JAMAIS un repli vers le payeur. Chez un donneur d'ordre, la page
        nomme le bénéficiaire (le donneur d'ordre paie, le bénéficiaire lit) : une société
        bénéficiaire sans adresse propre faisait partir le code chez le payeur,
        qui ouvrait alors la page d'un dossier qui n'est pas le sien — la page
        même dont 2.5.0 avait retiré son nom —, tandis que le lecteur, qui tient
        le lien, restait dehors pour toujours. Sans adresse sur la partie
        nommée : pas de code, et la page le dit.
        """
        if nomme is None:
            nomme = cls._progression_valeurs(projet).get("portal_client")
        # 18.0.2.12.0 : le contact CHOISI sur le mandat passe devant, tant
        # qu'il vaut encore — actif, avec une adresse, et de la partie que la
        # page nomme. Un choix périmé est ignoré : le code repart à l'adresse
        # par défaut, jamais chez quelqu'un d'une autre partie.
        choisi = projet._progression_otp_destinataire_choisi(nomme)
        if choisi:
            return choisi.email
        paye_et_lit = projet.sudo().partner_id.commercial_partner_id
        if nomme and nomme != paye_et_lit:
            return nomme.email or ""
        return projet._progression_otp_courriel()

    @http.route(
        ["/progression/<int:project_id>/<string:token>/envoyer"],
        # POST avec CSRF : un détonateur de liens ou un `curl` ne poste pas de
        # formulaire, donc n'envoie plus de code.
        type="http", auth="public", methods=["POST"], website=True,
        multilang=False, sitemap=False)
    def progression_envoyer_le_code(self, project_id, token, **kw):
        """Le bouton « Send me a code » : le seul chemin qui envoie un code."""
        projet = self._progression_projet(project_id, token, exiger_otp=False)
        if projet is None:
            return request.not_found()
        try:
            projet = self._progression_langue(projet)
            if self._progression_appareil_reconnu(projet):
                return redirect("/progression/%s/%s" % (projet.id, token), code=303)
            nomme = self._progression_valeurs(projet).get("portal_client")
            otp, raison = self._progression_envoyer(
                projet, self._progression_destinataire_du_code(projet, nomme=nomme))
            if raison == "not_sent" and not otp:
                # ⚠️ La mise en file a échoué et le code est déjà mort : la
                # page relue n'en garderait aucune trace et remontrerait le
                # bouton sans rien dire. On rend l'échec ici, sans rejouer
                # l'envoi (le rendu ne reçoit que la raison).
                return self._progression_demander_le_code(
                    projet, token, message=raison, nomme=nomme)
            # 303 vers la page, qui relit ce qui s'est passé (code en vol
            # annoncé, envoi en échec, refus) : la barre d'adresse ne reste
            # pas sur `/envoyer`, et un onglet rechargé sur mobile ne demande
            # pas de « renvoyer le formulaire ».
            return redirect("/progression/%s/%s" % (projet.id, token), code=303)
        except (IntegrityError, OperationalError):
            # 🔴 Le plafond horaire tient au rejeu d'Odoo : l'erreur remonte.
            raise
        except Exception:
            _logger.exception(
                "Envoi du code de progression illisible pour le projet %s", project_id)
            return request.not_found()

    @http.route(
        ["/progression/<int:project_id>/<string:token>/code"],
        # `multilang=False` : le témoin posé ici vaut pour le chemin de la page.
        type="http", auth="public", methods=["POST"], website=True,
        multilang=False, sitemap=False)
    def progression_code(self, project_id, token, **kw):
        """Vérifie le code et retient l'appareil.

        Le témoin est posé ici, et nulle part ailleurs : c'est la seule fois où
        le jeton de l'appareil existe en clair.
        """
        projet = self._progression_projet(project_id, token, exiger_otp=False)
        if projet is None:
            return request.not_found()
        try:
            projet = self._progression_langue(projet)
            if self._progression_appareil_reconnu(projet):
                # Déjà reconnu : rien à vérifier, on rend la page.
                return redirect("/progression/%s/%s" % (projet.id, token), code=303)
            # Une seule fois, et passé ensuite : chaque refus rappelait tout le
            # rendu (étapes, pièces, état du questionnaire) pour en tirer une
            # adresse, sur un chemin public sans limite de débit.
            nomme = self._progression_valeurs(projet).get("portal_client")
            Otp = request.env["bf.progression.otp"].sudo()
            if not Otp._code_en_vol(projet):
                # 🔴 Épuisé n'est pas périmé : « rechargez pour en recevoir un
                # nouveau » disait au visiteur comment remettre le compteur
                # d'essais à zéro. Un code épuisé répond « trop de demandes ».
                raison = "too_many" if Otp._code_epuise(projet) else "expired"
                return self._progression_demander_le_code(
                    projet, token, message=raison, nomme=nomme)
            verdict = Otp._verifier(projet, kw.get("code"))
            if verdict != "ok":
                return self._progression_demander_le_code(
                    projet, token, message=verdict, nomme=nomme)
            jeton_appareil = request.env["bf.progression.device"].sudo()._retenir(
                projet, email=self._progression_destinataire_du_code(projet, nomme=nomme),
                ip=request.httprequest.remote_addr)
        except (IntegrityError, OperationalError):
            # 🔴 AVANT le filet : `retrying()` d'Odoo ne rejoue que ce qui lève,
            # et le plafond horaire des codes tient à ce rejeu.
            raise
        except Exception:
            _logger.exception(
                "Code de progression illisible pour le projet %s", project_id)
            return request.not_found()
        reponse = redirect("/progression/%s/%s" % (projet.id, token), code=303)
        self._progression_poser_temoin(reponse, projet, jeton_appareil)
        return reponse

    @classmethod
    def _progression_poser_temoin(cls, reponse, projet, jeton_appareil):
        """Pose le témoin de l'appareil sous chacun de ses chemins."""
        jours = request.env["bf.progression.device"].sudo()._jours()
        for chemin in cls._progression_chemins_du_temoin(projet):
            reponse.set_cookie(
                TEMOIN_APPAREIL % projet.id, jeton_appareil,
                max_age=jours * 24 * 3600, httponly=True,
                secure=request.httprequest.is_secure, samesite="Lax",
                path=chemin)

    @classmethod
    def _progression_chemins_du_temoin(cls, projet):
        """Les chemins sous lesquels le témoin de l'appareil voyage.

        🔴 Pas seulement `/progression/<mandat>/` (18.0.2.12.1). Les routes du
        module ne prennent plus de préfixe de langue, mais celles d'un module
        pont, oui : le formulaire du questionnaire (`website=True`, multilang
        par défaut) est préfixé `/<langue>/progression/<mandat>/…` dès que la
        langue du client n'est pas celle par défaut. Posé sous le seul chemin
        nu, le témoin n'accompagnait pas ce formulaire, et la garde du pont
        répondait 404 à un client qui venait de donner le bon code.

        Chaque chemin reste borné au mandat. Un appareil reconnu AVANT (sous
        le seul chemin nu, ou avant l'activation d'une langue) n'a pas tous
        ses chemins : la page, qui le reconnaît par le chemin nu, les repose à
        chaque visite (voir `progression_page`).
        """
        chemins = ["/progression/%s/" % projet.id]
        codes = request.env["res.lang"].sudo().search([]).mapped("url_code")
        chemins += ["/%s/progression/%s/" % (code, projet.id)
                    for code in sorted(set(codes)) if code]
        return chemins

    @http.route(
        ["/progression/<int:project_id>/<string:token>/deposit/<int:document_id>"],
        type="http", auth="public", methods=["POST"], sitemap=False)
    def progression_deposit(self, project_id, token, document_id, **kw):
        """Le client dépose une pièce. Même garde que la page, puis la pièce doit
        être attendue à une étape FAITE ou EN COURS de CE projet."""
        projet = self._progression_projet(project_id, token)
        if projet is None:
            return request.not_found()
        # La note au chatter suit la langue du client, comme la page.
        projet = self._progression_langue(projet)
        retour = "/progression/%s/%s" % (projet.id, token)
        document = self._progression_document_permis(projet, document_id)
        if document is None:
            return request.not_found()
        Depot = request.env["bf.progression.deposit"].sudo()
        plafond = Depot._plafond_octets()
        # Un corps plus gros que le plafond (plus l'enveloppe du formulaire) est
        # refusé avant d'en lire le fichier.
        longueur = request.httprequest.content_length
        if longueur and longueur > plafond + MARGE_FORMULAIRE:
            return redirect(retour + "?message=too_large#doc-%s" % document.id, code=303)
        fichier = request.httprequest.files.get("file")
        if not fichier or not fichier.filename:
            return redirect(retour + "?message=missing#doc-%s" % document.id, code=303)
        # On lit un octet de plus que le plafond : assez pour refuser sans tout
        # charger en mémoire.
        contenu = fichier.stream.read(plafond + 1)
        try:
            Depot._verser(projet, document, fichier.filename, contenu,
                          ip=request.httprequest.remote_addr)
        except DepotRefuse as refus:
            return redirect(retour + "?message=%s#doc-%s" % (refus.code, document.id), code=303)
        return redirect(retour + "?message=received#doc-%s" % document.id, code=303)

    @http.route(
        ["/progression/<int:project_id>/<string:token>/nothing/<int:document_id>"],
        type="http", auth="public", methods=["POST"], sitemap=False)
    def progression_nothing(self, project_id, token, document_id, **kw):
        """« Je n'ai rien à fournir ici » : le client écarte une pièce FACULTATIVE.

        Mêmes gardes que le dépôt, par les mêmes fonctions : jeton, publication,
        code d'accès, puis une pièce attendue à une étape FAITE ou EN COURS de
        CE projet. Une de plus : la pièce est facultative. Une pièce requise ne
        s'écarte pas, même par une requête écrite à la main — elle répond 404
        comme tout le reste.

        Le dépôt reste ouvert après le clic ; la page le dit.
        """
        projet = self._progression_projet(project_id, token)
        if projet is None:
            return request.not_found()
        # La note au fil suit la langue du client, comme la page.
        projet = self._progression_langue(projet)
        document = self._progression_document_permis(projet, document_id)
        if document is None or document.required:
            return request.not_found()
        retour = "/progression/%s/%s" % (projet.id, token)
        declaration = request.env["bf.progression.waiver"].sudo()._declarer(
            projet, document, ip=request.httprequest.remote_addr)
        if not declaration:
            # La pièce a déjà reçu un fichier : elle est « Reçue », rien à dire.
            return redirect(retour + "#doc-%s" % document.id, code=303)
        return redirect(retour + "?message=noted#doc-%s" % document.id, code=303)
