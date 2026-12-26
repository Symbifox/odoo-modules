"""Un jeton OTP : ses métadonnées en clair, sa graine jamais.

Le serveur porte de quoi RECONNAÎTRE un jeton (émetteur, compte, algorithme,
période) et un bloc opaque qui ne lui sert à rien. Il ne peut pas produire de
code, et ce n'est pas une limitation : c'est la propriété qu'on achète.

⚠️ Le champ `secret_cipher` doit TOUJOURS contenir du chiffré. Une graine en
base32 qui y arriverait voudrait dire que le navigateur n'a pas chiffré, et
personne ne s'en apercevrait avant longtemps : la contrainte
`_check_cipher_is_not_a_seed` refuse ce cas.
"""

import re

from odoo import api, fields, models, _
from odoo.exceptions import AccessError, ValidationError

# Une graine en base32, exactement ce qui ne doit JAMAIS atterrir dans le champ
# de chiffré. On est strict ici, à l'inverse du registre de `bf_credentials` :
# le contenu légitime est du base64 de chiffré, jamais du texte écrit par une
# personne, donc il n'y a pas de faux positif à craindre.
_BASE32_NU = re.compile(r'\A[A-Z2-7]{8,}=*\Z')
# La même graine écrite en minuscules, ou par paquets séparés
# d'espaces comme l'affichent la plupart des services. Base64 n'a ni espace ni
# chaîne tout en minuscules d'une longueur plausible : pas de faux positif.
_BASE32_MINUSCULE = re.compile(r'\A[a-z2-7]{16,}=*\Z')
_BASE32_EN_PAQUETS = re.compile(r'\A(?:[A-Za-z2-7]{2,8}[ \-]){3,}[A-Za-z2-7]{2,8}=*\Z')


def ressemble_a_une_graine(valeur):
    """Vrai quand la valeur a la forme d'une graine en clair, pas d'un chiffré."""
    v = (valeur or '').strip()
    return bool(_URI_OTPAUTH.search(v) or _BASE32_NU.match(v)
                or _BASE32_MINUSCULE.match(v) or _BASE32_EN_PAQUETS.match(v))

# Les rattachements qu'un token peut porter. Le nom d'un rattachement revient
# au navigateur par `read()`, qui lit les Many2one en sudo.
_RATTACHEMENTS = ('partner_id', 'project_id')
_URI_OTPAUTH = re.compile(r'\botpauth(-migration)?://', re.IGNORECASE)


class BfOtpToken(models.Model):
    _name = 'bf.otp.token'
    _description = "OTP token"
    _order = 'favorite desc, sequence, issuer, name, id'

    # -- rattachement --------------------------------------------------------
    vault_id = fields.Many2one(
        'bf.otp.vault', string="Vault", required=True,
        ondelete='cascade', index=True,
    )
    user_id = fields.Many2one(
        'res.users', string="Owner",
        related='vault_id.user_id', store=True, index=True,
    )

    # -- métadonnées, en clair et assumées -----------------------------------
    # Elles ne sont pas secrètes : elles disent QUEL compte, pas comment y
    # entrer. Les garder lisibles est ce qui permet de chercher, de trier et de
    # savoir ce que le coffre contient sans l'ouvrir.
    name = fields.Char(string="Account", required=True)
    issuer = fields.Char(string="Issuer", index=True)
    sequence = fields.Integer(string="Sequence", default=10)

    otp_type = fields.Selection([
        ('totp', "TOTP (time-based)"),
        ('hotp', "HOTP (counter-based)"),
    ], string='Type', required=True, default='totp')
    algorithm = fields.Selection([
        ('SHA1', 'SHA-1'),
        ('SHA256', 'SHA-256'),
        ('SHA512', 'SHA-512'),
    ], string="Algorithm", required=True, default='SHA1')
    digits = fields.Integer(string="Number of digits", required=True, default=6)
    period = fields.Integer(string="Period (s)", required=True, default=30)
    counter = fields.Integer(
        string="Counter", default=0,
        help="For HOTP only. Advanced by the browser with each code generated.",
    )

    # -- à qui ça appartient -------------------------------------------------
    # Un jeton sert à entrer quelque part, et ce quelque part appartient à
    # quelqu'un. Sans ce rattachement, un coffre de 144 jetons n'est qu'une
    # liste : on ne peut ni préparer un départ, ni rendre ce qui revient à un
    # client, ni savoir ce qu'on détient pour lui.
    #
    # ⚠️ `project_id` rend l'app Projet OBLIGATOIRE pour installer ce module :
    # un champ typé vers un modèle rend sa dépendance non négociable. Choix
    # assumé le 2026-08-30 ; si un client du catalogue veut le coffre sans
    # Projet, ce champ déménagera dans un module pont.
    partner_id = fields.Many2one(
        'res.partner', string='Client', index=True, ondelete='set null',
    )
    project_id = fields.Many2one(
        'project.project', string="Project", index=True, ondelete='set null',
    )

    # -- confort ---------------------------------------------------------------
    favorite = fields.Boolean(
        string="Favorite", default=False, index=True,
        help="Moves to the top, above the groupings.",
    )
    last_used = fields.Datetime(
        string="Last used",
        help="Set each time a code is copied. In a vault where only a "
             "dozen tokens are really used, this is what brings them to "
             "the top without any filing.",
    )

    # -- sensibilité ---------------------------------------------------------
    group_name = fields.Char(
        string="Grouping",
        help="Free label to file tokens: a client, an environment, a team.",
    )
    sensitive = fields.Boolean(
        string="Sensitive",
        default=False,
        help="The code stays hidden until requested, and is not copied to "
             "the clipboard by mistake.",
    )

    # -- la graine, chiffrée ailleurs ----------------------------------------
    secret_cipher = fields.Char(
        string="Encrypted seed", required=True,
        help="AES-GCM ciphertext produced by the browser. The server "
             "cannot read it and does not try.",
    )
    secret_iv = fields.Char(string="IV", required=True)

    # ⚠️ `active` EST la corbeille. Un token retiré passe ici à False au lieu
    # d'être détruit : le geste qui coûte cher (perdre un deuxième facteur pour
    # de bon) doit demander deux décisions, pas une. La destruction réelle
    # existe, elle s'appelle `purge_token`, et elle le dit.
    #
    # 🔴 `readonly=True` n'est PAS de la décoration, et ce n'est pas non plus un
    # verrou côté serveur : les façades ci-dessous écrivent `active` sans peine.
    # Ce que ce drapeau débranche, c'est l'action « Archiver » GÉNÉRIQUE du
    # client web. Odoo la propose dès qu'un modèle porte un champ `active`
    # inscriptible (`list_controller.js` : `archiveEnabled` regarde les champs du
    # MODÈLE, pas ceux de la vue, donc retirer le champ de l'arbre n'y change
    # rien). Sans ça, « Archiver » depuis l'Inventaire envoyait le token à la
    # CORBEILLE, sans même poser `deleted_at`, sous un mot qui promettait le
    # contraire. L'archivage, le vrai, est le champ `archived` juste en dessous.
    active = fields.Boolean(string="Active", default=True, readonly=True)

    # -- l'archive, qui n'est PAS la corbeille --------------------------------
    # ⚠️ Deux états distincts, parce que ce sont deux gestes qui ne se
    # rattrapent pas pareil. La corbeille dit « je n'en veux plus », et le
    # chemin suivant est la destruction. L'archive dit « je m'en sers deux fois
    # par an », et le chemin suivant est de s'en servir. Un token archivé garde
    # sa graine, produit encore ses codes depuis le panneau de l'archive, et ne
    # croise JAMAIS la purge.
    #
    # Pourquoi ça existe : au 2026-09-18, 111 des 145 tokens du coffre de
    # référence n'avaient pas servi depuis l'import, et la corbeille était
    # restée vide. Le rangement manquant n'était pas « supprimer », c'était
    # « ranger ».
    archived = fields.Boolean(
        string="Archived", default=False, index=True,
        help="Takes the token out of the everyday list without destroying "
             "anything. It keeps its seed, still generates its codes from "
             "the archive, and comes back in one click.",
    )
    archived_at = fields.Datetime(
        string="Archived on",
        help="Set when moved to the archive. Says since when, nothing "
             "more: nothing here purges on its own.",
    )
    deleted_at = fields.Datetime(
        string="Moved to trash",
        help="Set when moved to the trash. Used to tell since when, not "
             "to purge automatically: nothing here destroys a seed unless "
             "asked.",
    )

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            for vals in vals_list:
                self._verifier_rattachements(vals)
        return super().create(vals_list)

    def write(self, vals):
        """On ne déplace pas une fiche dans le coffre de quelqu'un d'autre.

        Odoo ne rejoue pas les règles d'enregistrement après un `write` : la
        règle voit la fiche de départ, pas le coffre d'arrivée.

        🔴 `user_id` est un champ lié en lecture seule, mais Odoo
        l'écrit quand même en base si on le lui passe, et rien ne le recalcule
        ensuite. Écrire `user_id` sur SA propre ligne la faisait apparaître
        dans la liste d'une autre personne (`load_my_tokens` filtre par
        `user_id`), sans toucher au coffre. Le propriétaire se lit sur le
        coffre, jamais ailleurs.
        """
        if not self.env.su:
            if 'user_id' in vals:
                raise AccessError(_(
                    "The owner is the vault's owner: it cannot be changed by "
                    "hand."))
            if vals.get('vault_id'):
                self.env['bf.otp.vault'].browse(vals['vault_id']).check_access('write')
            self._verifier_rattachements(vals)
        return super().write(vals)

    def _verifier_rattachements(self, vals):
        """On ne rattache un token qu'à ce qu'on peut lire.

        `read()` rend un Many2one avec son nom lu en sudo. Sans ce contrôle,
        rattacher son token à un projet privé ou au client d'une autre société
        suffisait pour en lire le nom.

        ⚠️ Seul un rattachement qui CHANGE se contrôle. Le coffre renvoie
        `partner_id` et `project_id` à chaque enregistrement, même inchangés :
        un token déjà rattaché à un projet devenu illisible (société décochée,
        abonnement retiré) ne pourrait sinon plus être renommé ni rechiffré.
        """
        for champ in _RATTACHEMENTS:
            if not vals.get(champ):
                continue
            cible = int(vals[champ])
            if self and all(t[champ].id == cible for t in self):
                continue
            modele = self._fields[champ].comodel_name
            self.env[modele].browse(cible).check_access('read')

    # -------------------------------------------------------------------------
    # Le garde : du chiffré, jamais une graine
    # -------------------------------------------------------------------------

    @api.constrains('secret_cipher')
    def _check_cipher_is_not_a_seed(self):
        """Refuse une graine en clair dans le champ de chiffré.

        Ce module existe pour que le serveur ne détienne aucune graine. Si le
        navigateur cessait de chiffrer — bogue, page tierce, appel direct au
        RPC — la base se remplirait de graines lisibles et rien ne le dirait.
        Cette contrainte fait du bruit tout de suite.
        """
        for token in self:
            if ressemble_a_une_graine(token.secret_cipher):
                raise ValidationError(_(
                    "The seed reached the server in plaintext.\n\nThis "
                    "vault holds no readable seed: encryption happens in "
                    "the browser, before sending. Refusing here is "
                    "deliberate, because a seed accepted in plaintext "
                    "would never be noticed again."
                ))

    @api.constrains('digits', 'period')
    def _check_shape(self):
        for token in self:
            if token.digits not in (6, 7, 8):
                raise ValidationError(_(
                    "An OTP code has 6, 7 or 8 digits."))
            if token.otp_type == 'totp' and token.period < 1:
                raise ValidationError(_(
                    "A TOTP period must be at least one second."))

    # -------------------------------------------------------------------------
    # Façade pour le navigateur
    # -------------------------------------------------------------------------

    _CHAMPS_LUS = (
        'name', 'issuer', 'otp_type', 'algorithm', 'digits', 'period',
        'counter', 'group_name', 'sensitive', 'secret_cipher', 'secret_iv',
        'sequence', 'partner_id', 'project_id', 'favorite', 'last_used',
        # ⚠️ `archived_at` est LU par le navigateur : le panneau de l'archive
        # affiche « Rangé le … ». Sans lui ici, la ligne ne s'affichait jamais
        # et rien ne le disait — ni essai, ni erreur, juste une ligne absente.
        'archived', 'archived_at',
    )

    @api.model
    def load_my_tokens(self):
        """Rend les jetons de la personne connectée, chiffrés tels quels.

        ⚠️ **Les archivés sont DEDANS**, marqués par leur drapeau, et ce n'est
        pas un oubli. Trois surfaces lisent cette méthode (le coffre dans Odoo,
        l'extension, l'application Android) et chacune cache l'archive de la
        même façon, à partir du même drapeau. Filtrer ici aurait obligé chaque
        surface à un second appel pour chercher dans son archive, et une
        recherche qui ne trouve pas ce qu'on a rangé soi-même est la façon la
        plus sûre de faire regretter l'archivage.

        La corbeille, elle, reste dehors : un token à la corbeille ne doit pas
        produire de code, et `load_my_trash` existe pour ça.
        """
        tokens = self.search([('user_id', '=', self.env.uid)])
        return tokens.read(list(self._CHAMPS_LUS))

    @api.model
    def import_tokens(self, entries):
        """Enregistre des jetons déjà chiffrés par le navigateur.

        ⚠️ Le déchiffrement de l'export venu d'ailleurs, et le rechiffrement
        pour ce coffre-ci, se font AVANT cet appel, dans la page. Le serveur ne
        voit passer que du chiffré, à l'import comme au reste du temps.
        """
        vault = self.env['bf.otp.vault'].search(
            [('user_id', '=', self.env.uid)], limit=1)
        if not vault:
            raise ValidationError(_(
                "No vault: you must create one before importing."))

        # 🔴 `active_test=False` : sans lui, un token à la corbeille ne compte
        # pas comme connu, l'import en recrée un jumeau, et la restauration
        # rend ensuite deux lignes identiques. Le doublon n'apparaîtrait qu'au
        # moment où quelqu'un vide sa corbeille, des semaines plus tard.
        connus = {
            (t.issuer or '', t.name) for t in self.with_context(
                active_test=False).search([('user_id', '=', self.env.uid)])
        }
        a_creer, ignores = [], 0
        for e in entries:
            cle = (e.get('issuer') or '', e.get('name') or '')
            if cle in connus:
                # Réimporter le même export deux fois est le geste le plus
                # probable de quelqu'un qui doute que ça ait marché. Le doublon
                # silencieux serait pire que le refus.
                ignores += 1
                continue
            connus.add(cle)
            a_creer.append({
                'vault_id': vault.id,
                'name': e.get('name') or _("Unnamed"),
                'issuer': e.get('issuer') or False,
                'otp_type': e.get('otp_type') or 'totp',
                'algorithm': (e.get('algorithm') or 'SHA1').upper(),
                'digits': int(e.get('digits') or 6),
                'period': int(e.get('period') or 30),
                'counter': int(e.get('counter') or 0),
                'group_name': e.get('group_name') or False,
                'sensitive': bool(e.get('sensitive')),
                'favorite': bool(e.get('favorite')),
                # Un coffre exporté rangé se réimporte rangé.
                'archived': bool(e.get('archived')),
                'archived_at': (
                    fields.Datetime.now() if e.get('archived') else False),
                # ⚠️ Les rattachements arrivent déjà RÉSOLUS en identifiants :
                # c'est la page qui a cherché le nom et n'a retenu qu'une
                # correspondance exacte et unique. Le serveur ne devine rien
                # ici, sinon un import rattacherait des tokens au mauvais
                # client sans que personne ne le voie.
                'partner_id': int(e['partner_id']) if e.get('partner_id') else False,
                'project_id': int(e['project_id']) if e.get('project_id') else False,
                'secret_cipher': e['secret_cipher'],
                'secret_iv': e['secret_iv'],
            })
        crees = self.create(a_creer) if a_creer else self.browse()
        return {'created': len(crees), 'skipped': ignores}

    @api.model
    def save_token(self, values, token_id=None):
        """Crée ou met à jour un jeton, chiffré par la page."""
        vault = self.env['bf.otp.vault'].search(
            [('user_id', '=', self.env.uid)], limit=1)
        if not vault:
            raise ValidationError(_("No vault."))
        permis = {
            k: v for k, v in (values or {}).items() if k in self._CHAMPS_LUS
        }
        if token_id:
            token = self.search(
                [('id', '=', int(token_id)), ('user_id', '=', self.env.uid)])
            if not token:
                raise ValidationError(_("Token not found."))
            token.write(permis)
            return token.id
        permis['vault_id'] = vault.id
        return self.create(permis).id

    @api.model
    def _mine(self, token_id, corbeille=False):
        """Le token demandé, s'il appartient à la personne connectée.

        Toutes les façades passent par ici : la règle d'enregistrement suffirait,
        mais une recherche explicite rend le refus lisible plutôt que muet.

        ⚠️ `corbeille=True` lève le filtre des archivés. Les façades qui
        restaurent ou détruisent en ont besoin ; les autres ne doivent PAS le
        lever, sinon un token à la corbeille redeviendrait copiable et
        modifiable sans jamais être ressorti.
        """
        cible = self.with_context(active_test=False) if corbeille else self
        token = cible.search(
            [('id', '=', int(token_id)), ('user_id', '=', self.env.uid)])
        if not token:
            raise ValidationError(_("Token not found."))
        return token

    @api.model
    def toggle_favorite(self, token_id):
        token = self._mine(token_id)
        token.favorite = not token.favorite
        return token.favorite

    @api.model
    def touch_token(self, token_id):
        """Note qu'un code vient d'être utilisé.

        ⚠️ Écrit avec `sudo()` sur le seul champ de date : `last_used` doit se
        poser même si l'enregistrement est par ailleurs en lecture seule pour
        une raison qu'on n'a pas prévue. La propriété du jeton est déjà
        vérifiée par `_mine`.
        """
        token = self._mine(token_id)
        token.sudo().last_used = fields.Datetime.now()
        return True

    @api.model
    def name_search_targets(self, model, term, limit=12):
        """Cherche un client ou un projet pour le champ de rattachement.

        ⚠️ Liste blanche stricte des modèles : cette méthode est appelable par
        RPC, et sans elle elle deviendrait un `name_search` universel sur
        n'importe quel modèle, sous l'identité de qui appelle.
        """
        if model not in ('res.partner', 'project.project'):
            raise ValidationError(_("Model not allowed: %s", model))
        # Une limite venue du RPC est bornée ; le champ n'en
        # affiche qu'une douzaine.
        limite = min(max(int(limit or 12), 1), 50)
        return self.env[model].name_search(name=term or '', limit=limite)

    @api.model
    def bump_counter(self, token_id, counter):
        """Avance le compteur d'un HOTP. Le seul état que le serveur tient."""
        token = self._mine(token_id)
        token.counter = int(counter)
        return True

    # -------------------------------------------------------------------------
    # L'archive
    #
    # ⚠️ Rien ici ne touche `active`. Un token archivé est un token VIVANT qu'on
    # a rangé : il garde sa graine, il produit encore ses codes, et il ne croise
    # jamais `purge_token`. Confondre les deux gestes dans un seul champ, c'est
    # ce que faisait l'action « Archiver » générique d'Odoo avant qu'on la
    # débranche, et le mot promettait alors le contraire de ce qu'il faisait.
    # -------------------------------------------------------------------------

    @api.model
    def archive_token(self, token_id):
        """Range un token hors de la liste de tous les jours."""
        token = self._mine(token_id)
        token.write({'archived': True, 'archived_at': fields.Datetime.now()})
        return True

    @api.model
    def unarchive_token(self, token_id):
        """Ressort un token de l'archive."""
        token = self._mine(token_id)
        token.write({'archived': False, 'archived_at': False})
        return True

    @api.model
    def set_archived(self, token_ids, archive=True):
        """Archive ou désarchive plusieurs tokens d'un coup.

        ⚠️ La propriété se vérifie par le DOMAINE, jamais en faisant confiance
        aux identifiants reçus : cette méthode est appelable par RPC, et une
        liste d'identifiants venue d'ailleurs ne doit pas pouvoir ranger le
        coffre de quelqu'un d'autre.
        """
        ids = [int(i) for i in (token_ids or [])]
        if not ids:
            return 0
        tokens = self.search([
            ('id', 'in', ids), ('user_id', '=', self.env.uid),
        ])
        tokens.write({
            'archived': bool(archive),
            'archived_at': fields.Datetime.now() if archive else False,
        })
        return len(tokens)

    # -------------------------------------------------------------------------
    # La corbeille
    # -------------------------------------------------------------------------

    @api.model
    def delete_token(self, token_id):
        """Met un token à la corbeille. Ne détruit rien.

        🔴 Avant la 18.0.10.0.0 cette façade appelait `unlink()` : un clic de
        travers effaçait pour de bon un deuxième facteur dont personne n'avait
        la graine ailleurs. L'avertissement était juste, il arrivait juste trop
        tard pour servir à quoi que ce soit.
        """
        token = self._mine(token_id)
        token.write({'active': False, 'deleted_at': fields.Datetime.now()})
        return True

    @api.model
    def load_my_trash(self):
        """Les tokens à la corbeille, chiffrés tels quels.

        Ils portent encore leur graine chiffrée : la corbeille n'est pas une
        demi-suppression, c'est un rangement. Le navigateur les affiche sans
        calculer de code, parce qu'un token à la corbeille ne doit pas servir.
        """
        tokens = self.with_context(active_test=False).search([
            ('user_id', '=', self.env.uid), ('active', '=', False),
        ])
        return tokens.read(list(self._CHAMPS_LUS) + ['deleted_at'])

    @api.model
    def restore_token(self, token_id):
        """Ressort un token de la corbeille."""
        token = self._mine(token_id, corbeille=True)
        token.write({'active': True, 'deleted_at': False})
        return True

    @api.model
    def purge_token(self, token_id):
        """Détruit un token pour de bon. Aucune phrase ne le rendra.

        ⚠️ Refuse un token qui n'est pas déjà à la corbeille : détruire doit
        toujours être le SECOND geste, jamais le premier.
        """
        token = self._mine(token_id, corbeille=True)
        if token.active:
            raise ValidationError(_(
                "This token is not in the trash. Move it there first: "
                "destruction is irreversible."
            ))
        token.unlink()
        return True

    @api.model
    def empty_trash(self):
        """Vide la corbeille. Rend le nombre de tokens détruits."""
        tokens = self.with_context(active_test=False).search([
            ('user_id', '=', self.env.uid), ('active', '=', False),
        ])
        nombre = len(tokens)
        tokens.unlink()
        return nombre
