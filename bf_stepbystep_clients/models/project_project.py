# -*- coding: utf-8 -*-
"""Le portail client de Progression : une adresse à donner au client du mandat.

Le client voit où en est son mandat et ce qu'on attend de lui, sans compte.

🔴 Le portail a SON jeton, pas l'`access_token` de `portal.mixin`. Celui du
projet ouvre aussi les routes standard d'Odoo (`/my/projects/<id>` et
`/my/projects/<id>/task/<id>`) : chaque tâche, sa description, ses pièces
jointes. Donner au client l'adresse de sa progression ne doit pas lui donner le
dossier interne au passage.

Ce que la page montre, et rien d'autre : le nom du projet, le client, les étapes
cochées « Visible portail client », l'avancement de chacune et la consigne de
l'étape en cours. Aucun nom de tâche, aucun responsable, aucune heure.
"""
import secrets

from odoo import _, api, fields, models
from odoo.exceptions import AccessError, ValidationError
from odoo.tools import consteq
from odoo.tools.mail import email_normalize

GROUPE_PUBLICATION = "project.group_project_manager"
ETATS_FERMES = ("1_done", "1_canceled")
# Posée par `_progression_emettre_le_jeton`, seul à écrire la partie d'émission.
CLE_EMISSION = "bf_progression_emission_du_jeton"

# Un jeton du portail fait 43 caractères ; au-delà de 128, c'est un intrus.
LONGUEUR_MAX_JETON = 128
# Un jeton écrit à la main (par RPC) doit rester aussi difficile à deviner.
LONGUEUR_MIN_JETON = 32


def jetons_egaux(attendu, jeton):
    """Compare deux jetons en temps constant, sans jamais lever.

    ⚠️ `consteq` lève `TypeError` sur une chaîne non ASCII (et sur ce qui n'est
    pas une chaîne) : un visiteur obtenait un 500, et la trace Python dans les
    routes JSON. Tout jeton hors forme est refusé AVANT la comparaison.
    """
    if not isinstance(attendu, str) or not isinstance(jeton, str):
        return False
    if not attendu or not jeton or len(jeton) > LONGUEUR_MAX_JETON:
        return False
    if not attendu.isascii() or not jeton.isascii():
        return False
    return consteq(attendu, jeton)


def adresse_livrable(adresse):
    """L'adresse normalisée si un courriel peut y partir, sinon une chaîne vide.

    UNE définition, pour l'envoi du code (`bf.progression.otp._envoyer`) et pour
    le destinataire choisi (`_progression_otp_destinataire_choisi`). Tant
    qu'elles étaient deux, un contact à « jean@@x.ca » était jugé valable à la
    saisie, puis rien ne partait : ni chez lui, ni à l'adresse par défaut.

    ⚠️ Le normalisateur d'Odoo accepte une partie locale VIDE : « @x.ca »
    passe, et « jean@@x.ca » est réduit à « @x.ca ». Rien de livrable, et le
    masque aurait rendu « ***@x.ca ». Mesuré, pas supposé.
    """
    normalisee = email_normalize(adresse or "") or ""
    if normalisee.startswith("@"):
        return ""
    return normalisee


class ProjectProject(models.Model):
    _inherit = "project.project"

    progression_portal_published = fields.Boolean(
        string="Client portal published",
        copy=False,
        help="Opens the progression page to whoever holds its address. "
             "Unchecked, the address answers \"not found\", even with the "
             "right token.",
    )
    progression_portal_token = fields.Char(
        string="Client portal token",
        copy=False,
        readonly=True,
        groups=GROUPE_PUBLICATION,
    )
    # 18.0.2.13.0 : la partie (partenaire commercial) pour qui
    # l'adresse a été émise ; 0 si la page n'en nommait aucune. La page ne
    # s'ouvre que tant que c'est ENCORE la partie qu'elle nomme.
    # 🔴 Un ENTIER, pas un Many2one : la fusion de contacts réécrit en SQL toute
    # clé étrangère vers la fiche absorbée, et une suppression la vide. Les deux
    # auraient fait SUIVRE l'adresse au nouveau client au lieu de la fermer.
    progression_portal_token_party_ref = fields.Integer(
        string="Party the client portal address was issued to",
        copy=False,
        readonly=True,
        groups=GROUPE_PUBLICATION,
    )
    # Un gabarit « à dupliquer » ou un projet d'essai porte des étapes numérotées
    # comme un vrai mandat : rien dans le projet ne le distingue, et il gonflait
    # les compteurs du tableau. `copy=False` : la copie d'un gabarit est
    # un mandat, elle doit paraître sans qu'on pense à décocher.
    progression_dashboard_hidden = fields.Boolean(
        string="Hidden from the progression dashboard",
        copy=False,
        help="Keeps this project off the progression dashboard, its cards and "
             "its counters. For a template to duplicate or a test project. A "
             "copy of the project starts unchecked.",
    )

    # ------------------------------------------------------------------
    # Ce que le mandat écrit sur la page
    # ------------------------------------------------------------------
    #
    # Deux textes, et aucune garde de groupe : ils ne donnent accès à rien, et
    # les écrire est déjà le droit d'écrire le projet. Ce qui compte pour eux
    # est ailleurs — le gabarit les rend ÉCHAPPÉS (`t-out`), pour qu'une note
    # collée depuis un courriel n'emporte pas son HTML sur une page publique.

    progression_program_label = fields.Char(
        string="Program name on the client page",
        help="Public name of the program this mandate belongs to (e.g. "
             "\"Export Acceleration\"). Shown to the client so they can tell one "
             "mandate from another. Leave empty to show nothing.",
    )
    # Pas `translate=True` : c'est un nom propre de programme, et il s'écrit
    # pareil dans les deux langues. Le traduire ne ferait qu'ouvrir la porte à
    # une version anglaise vide, donc à une page sans programme nommé.
    progression_program_label_position = fields.Selection(
        selection=[
            ("overline", "Above the title"),
            ("inline", "Inside the title"),
        ],
        string="Program name position",
        default="overline",
        required=True,
        help="Where the program name appears. Above the title is discreet; "
             "inside the title is impossible to miss.",
    )
    # Pas `translate=True`, pour la même raison que le nom du programme, en plus
    # grave : une correction saisie en français ne touche pas la valeur anglaise,
    # et un client de l'autre langue continuerait de lire la PREMIÈRE version
    # d'un avis qu'on dit contractuel. Un seul texte, celui que le conseiller
    # écrit dans la langue du client qu'il nomme.
    progression_otp_required = fields.Boolean(
        string="Ask a code by email",
        copy=False,
        groups=GROUPE_PUBLICATION,
        help="The client proves once per device that they read the mandate's "
             "email: a six-digit code is sent to them, and the device is "
             "remembered for the length of the mandate. Use it for mandates "
             "where the link alone is not enough.",
    )
    progression_confidentiality_note = fields.Text(
        string="Confidentiality note",
        help="Confidentiality notice shown to the client on the progression "
             "page, for mandates where it is contractual. Leave empty to show "
             "nothing.",
    )
    # 18.0.2.12.0 : le code partait à l'adresse de la SOCIÉTÉ nommée
    # sur la page, jamais à un contact choisi. Pour l'envoyer à la personne qui
    # tient le dossier, il fallait remplacer l'adresse de la société par la
    # sienne. Le choix se fait ici, par mandat, parmi les contacts de la partie
    # que la page nomme — jamais chez le payeur d'un mandat qu'un autre lit.
    progression_otp_recipient_id = fields.Many2one(
        "res.partner",
        string="Access code recipient",
        copy=False,
        ondelete="set null",
        # Partiel : presque aucun mandat n'en porte un, et `res.partner` y
        # cherche à chaque fiche archivée, déplacée ou dont l'adresse change.
        index="btree_not_null",
        groups=GROUPE_PUBLICATION,
        help="By default the access code goes to the email address of the "
             "party named on the client page. Choose one of its contacts to "
             "send the code to that person instead. Changing the recipient "
             "forgets the recognised devices and the codes in progress.",
    )
    # Ce que la fiche lit pour borner le choix ci-dessus. Calculé, jamais
    # stocké : un module pont change la partie nommée (le bénéficiaire).
    progression_named_party_id = fields.Many2one(
        "res.partner",
        string="Party named on the client page",
        compute="_compute_progression_named_party_id",
    )

    # ------------------------------------------------------------------
    # 🔴 La garde de publication est SERVEUR
    # ------------------------------------------------------------------
    #
    # Un `groups=` dans la vue ne ferme rien : le champ s'écrit par RPC, et
    # écrire un projet est un droit que beaucoup d'usagers ont.

    def _progression_exiger_le_droit_de_publier(self):
        # Le superusager passe : une migration ou un fichier de données tournent
        # sous `env.su`, et les refuser casserait l'installation sans rien protéger.
        if not self.env.su and not self.env.user.has_group(GROUPE_PUBLICATION):
            raise AccessError(_(
                "Publishing the client portal makes the progression of this "
                "project readable without an account. This action requires "
                "the \"Project: Administrator\" group."))
        # 🔴 Et le droit d'ÉCRIRE CES mandats : le groupe ne dit rien de la
        # société. Les actions qui suivent écrivent en sudo (jeton, appareils,
        # codes) ou rendent l'adresse privée ; sans ce contrôle, la règle
        # multi-société des projets ne jouait pas.
        if not self.env.su:
            self.check_access("write")

    @api.constrains("progression_portal_token")
    def _progression_controler_le_jeton(self):
        """Le champ est en lecture seule dans la vue, pas par RPC : un
        administrateur de projets pouvait y écrire « 1234 », et le portail
        s'ouvrait à qui le devine. Vide, il ne s'ouvre à personne (le jeton se
        refait à la publication). Sinon : 32 à 128 caractères ASCII visibles,
        sans espace (le jeton est un segment d'adresse)."""
        for projet in self.sudo():
            jeton = projet.progression_portal_token
            if not jeton:
                continue
            if (not LONGUEUR_MIN_JETON <= len(jeton) <= LONGUEUR_MAX_JETON
                    or not all("!" <= c <= "~" for c in jeton)):
                raise ValidationError(_(
                    "The client portal token must be %(min)s to %(max)s printable "
                    "ASCII characters, without spaces.",
                    min=LONGUEUR_MIN_JETON, max=LONGUEUR_MAX_JETON))

    def _progression_refuser_la_partie_d_emission(self, liste_valeurs):
        """🔴 La partie d'émission ne s'écrit qu'avec le jeton qu'elle date
        (`_progression_emettre_le_jeton`), jamais à la main : écrite dans la
        même écriture qu'un changement de client, elle lui donnait raison
        d'avance, et l'ancienne adresse restait ouverte.
        Même en sudo ; la migration écrit en SQL."""
        if self.env.context.get(CLE_EMISSION):
            return
        if any("progression_portal_token_party_ref" in v for v in liste_valeurs):
            raise AccessError(_(
                "The party the client portal address was issued to is recorded "
                "with the address itself; it cannot be written by hand."))

    def write(self, valeurs):
        self._progression_refuser_la_partie_d_emission([valeurs])
        if "progression_portal_published" in valeurs:
            self._progression_exiger_le_droit_de_publier()
        if "progression_otp_recipient_id" not in valeurs:
            resultat = super().write(valeurs)
        else:
            # Changer de destinataire change de LECTEUR : les codes en vol et
            # les appareils reconnus sont liés au mandat, pas à la personne.
            # Sans cette purge, l'ancien destinataire restait reconnu 90 jours
            # sur une page qui écrit maintenant à un autre, et le nouveau lisait
            # « code envoyé à » l'ancienne adresse jusqu'à l'expiration du code.
            avant = {p.id: p.progression_otp_recipient_id.id for p in self.sudo()}
            resultat = super().write(valeurs)
            changes = self.sudo().filtered(
                lambda p: p.progression_otp_recipient_id.id != avant[p.id])
            changes._progression_otp_oublier()
        # 18.0.2.13.0 : un champ dont dépend la partie nommée a été
        # écrit ; l'adresse émise pour une autre partie est remplacée.
        if self._progression_champs_de_la_partie() & valeurs.keys():
            self._progression_renouveler_si_la_partie_a_change()
        return resultat

    @api.model_create_multi
    def create(self, liste_valeurs):
        self._progression_refuser_la_partie_d_emission(liste_valeurs)
        for valeurs in liste_valeurs:
            if valeurs.get("progression_portal_published"):
                self._progression_exiger_le_droit_de_publier()
        return super().create(liste_valeurs)

    def _progression_assurer_le_jeton(self):
        for projet in self.sudo():
            if not projet.progression_portal_token:
                projet._progression_emettre_le_jeton()
        # Une adresse émise pour une autre partie, par un chemin que les
        # crochets ne suivent pas, est remplacée avant d'être redonnée.
        self._progression_renouveler_si_la_partie_a_change()

    def _progression_emettre_le_jeton(self):
        """Un jeton neuf, émis pour la partie que la page nomme maintenant."""
        for projet in self.sudo().with_context(**{CLE_EMISSION: True}):
            projet.write({
                "progression_portal_token": secrets.token_urlsafe(32),
                "progression_portal_token_party_ref": projet._progression_partie_ref(),
            })

    def action_progression_portal_publish(self):
        self._progression_exiger_le_droit_de_publier()
        self._progression_assurer_le_jeton()
        self.write({"progression_portal_published": True})
        return True

    def action_progression_portal_unpublish(self):
        self._progression_exiger_le_droit_de_publier()
        self.write({"progression_portal_published": False})
        return True

    def action_progression_portal_regenerate_token(self):
        """L'ancienne adresse cesse de répondre ; la nouvelle est à redonner."""
        self._progression_exiger_le_droit_de_publier()
        self.sudo()._progression_emettre_le_jeton()
        # La suite d'erreurs de code visait l'ancienne adresse.
        self.sudo()._progression_otp_remettre_la_suite()
        return True

    # ------------------------------------------------------------------
    # 🔴 L'adresse appartient à la partie que la page NOMME
    # ------------------------------------------------------------------
    #
    # Le jeton survivait au changement de client : l'ancien client gardait son
    # lien, voyait la page du nouveau et y déposait. Sa pièce était consignée
    # au nom du nouveau et, avec le pont Nextcloud, copiée dans SON dossier.
    # Quand la partie nommée change, le jeton est donc remplacé, et les
    # appareils reconnus et les codes en vol sont oubliés (ceux de l'ancien
    # lecteur). La partie nommée change par le mandat (`write`) et hors de lui :
    # la fiche du client rattachée à une autre société ou basculée en société,
    # supprimée, ou fusionnée dans une autre (`res_partner.py`).
    #
    # ⚠️ Pas de contrôle de droit : qui peut changer le client (ou la fiche du
    # contact) FERME l'ancienne adresse, en sudo. Il ne lit ni n'ouvre rien.

    def _progression_champs_de_la_partie(self):
        """Les champs du projet dont dépend la partie nommée. Un module pont qui
        remplace `_progression_partie_nommee` y ajoute les siens."""
        return {"partner_id"}

    @api.model
    def _progression_domaine_des_mandats_de(self, partenaires):
        """Les mandats dont la partie nommée peut descendre de ces fiches : leur
        client est l'une d'elles ou l'un de leurs contacts. Un module pont y
        ajoute les siens (le bénéficiaire)."""
        return [("partner_id", "child_of", partenaires.ids)]

    @api.model
    def _progression_mandats_de(self, partenaires):
        """Les mandats À ADRESSE (jeton posé) dont la partie nommée peut changer
        quand ces fiches changent. À relever AVANT le geste : après une
        suppression, plus rien ne dit quels mandats pointaient vers la fiche. En sudo et archivés compris : qui modifie
        une fiche de contact ne lit pas forcément les projets, et un mandat
        archivé se désarchive avec son adresse."""
        Projet = self.sudo().with_context(active_test=False)
        if not partenaires:
            return Projet.browse()
        return Projet.search(
            [("progression_portal_token", "!=", False)]
            + self._progression_domaine_des_mandats_de(
                partenaires.with_context(active_test=False)),
            order="id")

    def _progression_partie_ref(self):
        """L'identifiant de la partie que la page nomme maintenant ; 0 si aucune."""
        self.ensure_one()
        return self._progression_partie_nommee().id or 0

    def _progression_adresse_valide(self):
        """Vrai si l'adresse a été émise pour la partie que la page nomme
        MAINTENANT. 🔴 La garde de lecture (le contrôleur) : un chemin que les
        crochets ne suivent pas (champ calculé stocké, SQL, module à venir)
        ferme quand même l'ancienne adresse."""
        self.ensure_one()
        projet = self.sudo()
        return projet.progression_portal_token_party_ref == projet._progression_partie_ref()

    def _progression_renouveler_si_la_partie_a_change(self, activite=False):
        """Remplace le jeton de ces mandats quand il a été émis pour une autre
        partie que celle que la page nomme maintenant ; oublie leurs appareils
        et leurs codes ; le consigne au fil. Rend les mandats renouvelés.

        `activite` : le changement vient d'AILLEURS que la fiche du mandat (la
        fiche d'un contact, une fusion) ; personne n'a vu l'avertissement de la
        fiche, donc le responsable du mandat reçoit une activité.

        🔴 SANS filet, comme la purge du destinataire : le renouvellement fait
        partie de l'écriture. S'il échoue, l'écriture échoue avec lui ; un filet
        laisserait l'ancienne adresse ouverte sans que personne le sache."""
        Projet = self.env["project.project"].sudo().with_context(active_test=False)
        changes = Projet.browse(self.ids).exists().filtered(
            lambda p: p.progression_portal_token and not p._progression_adresse_valide())
        for projet in changes:
            projet._progression_emettre_le_jeton()
            projet._message_log(body=_(
                "The party named on the progress page changed: the address of "
                "the progress page was replaced, and the previous one no longer "
                "opens. Recognised devices and codes in progress were forgotten. "
                "Give the new address to the client."))
            if activite and projet.user_id:
                projet.activity_schedule(
                    "mail.mail_activity_data_todo",
                    user_id=projet.user_id.id,
                    summary=_("Give the new progress page address to the client"),
                    note=_("The client named on the progress page changed outside "
                           "this project (contact form, merge or deletion). Its "
                           "previous address no longer opens: copy the new one "
                           "from the Client portal tab and send it to the client "
                           "named now."))
        changes._progression_otp_oublier()
        changes._progression_apres_changement_de_partie()
        return changes

    def _progression_apres_changement_de_partie(self):
        """Appelé sur les mandats dont l'adresse vient d'être remplacée. Un
        module pont y ferme ce qu'il a ouvert pour l'ancienne partie (la
        réponse du questionnaire, par son propre lien). Sans contrôle de droit,
        en sudo."""
        return None

    def _progression_portal_url(self):
        self.ensure_one()
        base = self.get_base_url().rstrip("/")
        return "%s/progression/%s/%s" % (
            base, self.id, self.sudo().progression_portal_token)

    def action_progression_portal_copy_link(self):
        """Rend l'adresse complète, prête à coller dans un courriel.

        ⚠️ Le même droit que publier : la méthode est publique, donc appelable
        par RPC par quiconque lit le projet. Sans la garde, un lecteur se
        fabriquerait l'adresse privée du client et pourrait la distribuer.
        """
        self.ensure_one()
        self._progression_exiger_le_droit_de_publier()
        self._progression_assurer_le_jeton()
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "type": "info",
                "sticky": True,
                "title": _("Client portal address"),
                "message": self._progression_portal_url(),
            },
        }

    # ------------------------------------------------------------------
    # La double authentification
    # ------------------------------------------------------------------

    def _progression_otp_courriel(self):
        """L'adresse où écrire le code. Un module pont la remplace, et le
        contrôleur lui passe celle de la partie que la page NOMME."""
        self.ensure_one()
        partenaire = self.sudo().partner_id
        return partenaire.commercial_partner_id.email or partenaire.email or ""

    def _progression_otp_exige(self):
        """Vrai si la page demande un code avant de s'ouvrir."""
        self.ensure_one()
        return bool(self.sudo().progression_otp_required)

    def _progression_auteur_des_notes(self):
        """Le partenaire au nom duquel les gestes du portail sont consignés au
        fil (pièce déposée, pièce écartée) : celui qui AGIT sur la page. Ici le
        client du projet, sinon la société du mandat ; jamais l'usager public
        sous lequel tourne la route. Un module pont le remplace quand la page
        est lue par quelqu'un d'autre (le bénéficiaire d'un mandat payé par un
        tiers)."""
        self.ensure_one()
        projet = self.sudo()
        return projet.partner_id or (projet.company_id or self.env.company).partner_id

    def _progression_partie_nommee(self):
        """La partie que la page NOMME, résolue au partenaire commercial. Le
        client du projet ici ; un module pont la remplace (le bénéficiaire).

        Le contrôleur, lui, lit `portal_client` dans ses valeurs : au moment
        d'envoyer un code, c'est contre CELLE-LÀ que le destinataire choisi se
        revérifie (`_progression_otp_destinataire_choisi`). Cette méthode sert
        à la saisie : borner le choix sur la fiche et le refuser par RPC.
        """
        self.ensure_one()
        return self.sudo().partner_id.commercial_partner_id

    @api.depends("partner_id.commercial_partner_id")
    def _compute_progression_named_party_id(self):
        for projet in self:
            projet.progression_named_party_id = projet._progression_partie_nommee()

    def _progression_otp_destinataire_choisi(self, nomme=None):
        """Le contact choisi pour recevoir le code, S'IL VAUT ENCORE ; sinon un
        ensemble vide, et le code part à l'adresse par défaut.

        Il vaut s'il est actif, s'il a une adresse livrable (`adresse_livrable`,
        la même définition que l'envoi), et s'il est de la partie `nomme` (celle
        que la page nomme ; par défaut, celle du modèle).

        🔴 Revérifié à CHAQUE envoi, et non à la seule saisie : archiver le
        contact, vider son adresse ou le rattacher à une autre société se fait
        sur SA fiche, sans passer par le mandat. Un choix périmé ne doit jamais
        faire partir le code chez quelqu'un qui n'est plus de la partie nommée.
        Ces mêmes gestes oublient aussi les appareils et les codes du mandat :
        c'est `res.partner` qui s'en charge (`res_partner.py`).
        """
        self.ensure_one()
        choisi = self.sudo().progression_otp_recipient_id
        if nomme is None:
            nomme = self._progression_partie_nommee()
        if (choisi and nomme and choisi.active
                and adresse_livrable(choisi.email)
                and choisi.commercial_partner_id == nomme):
            return choisi
        return choisi.browse()

    def _progression_otp_adresse_choisie(self):
        """L'adresse du destinataire choisi S'IL VAUT ENCORE, sinon une chaîne
        vide (le code part alors à l'adresse par défaut).

        C'est ce que `res.partner` compare avant et après l'écriture d'une
        fiche : plus valable, redevenu valable, ou autre adresse.
        """
        self.ensure_one()
        return adresse_livrable(self._progression_otp_destinataire_choisi().email)

    # Deux contrôles, parce qu'ils ne demandent pas la même chose. ÉCRIRE le
    # destinataire exige qu'il vaille en entier. CHANGER LA PARTIE NOMMÉE exige
    # seulement qu'il en soit : avec un seul contrôle, un contact choisi puis
    # archivé sur sa fiche bloquait le passage du client à un autre contact de
    # la MÊME société, pour une raison que la fiche du projet ne montre pas.

    @api.constrains("progression_otp_recipient_id")
    def _progression_controler_le_destinataire(self):
        """Le destinataire se choisit parmi les contacts actifs, avec une
        adresse, de la partie nommée.

        🔴 Garde SERVEUR : le domaine de la fiche ne borne que la liste
        déroulante, et le champ s'écrit par RPC.
        """
        for projet in self.sudo():
            choisi = projet.progression_otp_recipient_id
            if choisi and not projet._progression_otp_destinataire_choisi():
                raise projet._progression_refus_du_destinataire()

    @api.constrains("partner_id")
    def _progression_controler_la_partie_du_destinataire(self):
        """Quand la partie nommée change (ici le client du projet ; un module
        pont l'appelle pour la sienne) : un destinataire qui n'en est PAS est
        refusé plutôt que gardé en silence. La fiche, elle, le vide d'elle-même.

        ⚠️ Rien de plus que la partie. Un choix périmé (contact archivé ou sans
        adresse) mais resté de la partie nommée ne bloque pas le changement : il
        est ignoré à l'envoi, et le code part à l'adresse par défaut.
        """
        for projet in self.sudo():
            choisi = projet.progression_otp_recipient_id
            if choisi and choisi.commercial_partner_id != projet._progression_partie_nommee():
                raise projet._progression_refus_du_destinataire()

    def _progression_refus_du_destinataire(self):
        """L'erreur des deux contrôles ci-dessus : une seule phrase."""
        self.ensure_one()
        nommee = self._progression_partie_nommee()
        return ValidationError(_(
            "The access code recipient of \"%(project)s\" must be an active "
            "contact of %(party)s, with an email address. Choose one of its "
            "contacts, or leave the field empty to send the code to the "
            "address of the party named on the page.",
            project=self.display_name,
            party=nommee.display_name or _("the party named on the page")))

    @api.onchange("partner_id")
    def _onchange_progression_partie_nommee(self):
        """Sur la fiche : changer de client vide un destinataire qui n'en est
        plus. Par RPC, c'est le contrôle de la partie, ci-dessus, qui refuse.

        Et, quand la page a déjà une adresse, prévient qu'elle sera remplacée à
        l'enregistrement : un lien déjà envoyé cessera de s'ouvrir."""
        avertir = False
        for projet in self:
            choisi = projet.sudo().progression_otp_recipient_id
            if choisi and choisi.commercial_partner_id != projet._progression_partie_nommee():
                projet.progression_otp_recipient_id = False
            origine = projet._origin
            if (origine and origine.sudo().progression_portal_token
                    and projet._progression_partie_nommee()
                    != origine._progression_partie_nommee()):
                avertir = True
        if avertir:
            return {"warning": {
                "title": _("The progress page will get a new address"),
                "message": _(
                    "The party named on the progress page changes. When you save, "
                    "its current address stops opening, so the previous client "
                    "can no longer see or upload. Give the new address to the "
                    "client named now."),
            }}
        return None

    def _progression_otp_oublier(self):
        """Oublie les appareils reconnus et les codes en cours de ces mandats,
        et remet à zéro la suite d'erreurs.

        ⚠️ Sans contrôle de droit : c'est à l'appelant de l'avoir fait (le
        bouton), ou d'écrire un champ que seul un administrateur de projets
        écrit (le destinataire du code). `res.partner` l'appelle aussi, en
        sudo : qui archive la fiche du contact choisi n'a pas à lire le mandat.
        """
        if not self:
            return
        domaine = [("project_id", "in", self.ids)]
        self.env["bf.progression.device"].sudo().search(domaine).unlink()
        self.env["bf.progression.otp"].sudo().search(domaine).unlink()
        self.sudo()._progression_otp_remettre_la_suite()

    def action_progression_otp_reset(self):
        """Oublie les appareils reconnus et les codes en cours de ce mandat.

        Deux usages, et le second n'est pas théorique : le départ d'une personne
        chez le client, dont l'appareil reste reconnu 90 jours ; et le déblocage
        quand quelqu'un qui tient le lien a brûlé les essais et les codes de
        l'heure, laissant le vrai client dehors.
        """
        self._progression_exiger_le_droit_de_publier()
        self._progression_otp_oublier()
        return True

    # ------------------------------------------------------------------
    # Ce que voit le client
    # ------------------------------------------------------------------

    def _progression_portal_steps(self):
        """Les étapes que voit le client, dans l'ordre, avec leur état.

        Une étape = un numéro de progression ; plusieurs colonnes du projet peuvent
        en porter le même. Seules comptent les colonnes du projet cochées
        « Visible portail client ».

        L'étape en cours est la PREMIÈRE où il reste une tâche ouverte : celles
        d'avant sont faites, celles d'après sont à venir. S'il n'y a plus rien
        d'ouvert, tout est fait (ou rien n'a commencé, s'il n'y a aucune tâche).

        Rend une liste de dicts : `number`, `name`, `state` (`done`, `current`,
        `upcoming`), `percent` (ou None sans tâche), `hint` (étape en cours
        seulement) et `stage_ids`, pour les modules qui s'accrochent à l'étape.
        """
        self.ensure_one()
        projet = self.sudo()
        colonnes = projet.type_ids.filtered(
            lambda c: c.progression_step_number > 0 and c.progression_client_visible)
        if not colonnes:
            return []
        taches = self.env["project.task"].sudo().search([
            ("project_id", "=", projet.id),
            ("stage_id", "in", colonnes.ids),
        ])

        etapes = {}
        for colonne in colonnes.sorted(lambda c: (c.progression_step_number, c.sequence, c.id)):
            etape = etapes.setdefault(colonne.progression_step_number, {
                "number": colonne.progression_step_number,
                "name": colonne.progression_step_name or colonne.name,
                "hints": [],
                "stage_ids": [],
                "total": 0,
                "closed": 0,
            })
            etape["stage_ids"].append(colonne.id)
            if colonne.progression_client_action_hint:
                etape["hints"].append(colonne.progression_client_action_hint)
            des_siennes = taches.filtered(lambda t, c=colonne: t.stage_id == c)
            etape["total"] += len(des_siennes)
            etape["closed"] += len(des_siennes.filtered(lambda t: t.state in ETATS_FERMES))

        ordre = [etapes[n] for n in sorted(etapes)]
        en_cours = next((i for i, e in enumerate(ordre) if e["total"] > e["closed"]), None)
        if en_cours is None and not taches:
            en_cours = -1  # rien n'a commencé : tout est à venir

        resultat = []
        for i, etape in enumerate(ordre):
            if en_cours is None or i < en_cours:
                etat = "done"
            elif i == en_cours:
                etat = "current"
            else:
                etat = "upcoming"
            resultat.append({
                "number": etape["number"],
                "name": etape["name"],
                "state": etat,
                "percent": (round(100 * etape["closed"] / etape["total"])
                            if etape["total"] else None),
                "hint": "\n\n".join(etape["hints"]) if etat == "current" else "",
                "stage_ids": etape["stage_ids"],
            })
        return resultat
