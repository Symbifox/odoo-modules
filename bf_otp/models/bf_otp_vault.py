"""Le coffre d'une personne : de quoi vérifier sa phrase, jamais la phrase.

Une graine TOTP doit être en clair au moment de produire le code. Ce module
choisit donc que ce moment n'arrive JAMAIS sur le serveur : la graine est
chiffrée dans le navigateur, et le code s'y calcule aussi.

Ce modèle ne garde que ce qui permet à un navigateur de retrouver la clé :
- le **sel**, public par nature, qui rend la dérivation propre à la personne ;
- le nombre d'itérations, pour pouvoir le monter plus tard sans casser
  l'existant ;
- un **témoin**, un texte connu chiffré avec la clé, qui permet de dire « ce
  n'est pas la bonne phrase » sans que le serveur sache laquelle c'est.

⚠️ Aucune phrase de passe, aucune clé, aucun condensat de phrase n'entre ici.
Un condensat donnerait à qui lit la base un point de départ pour une attaque
hors ligne meilleur que le chiffré lui-même. Le témoin n'apporte rien de plus
que ce que le chiffré donne déjà.

🔴 Conséquence assumée, à dire à qui s'en sert : **phrase perdue, graines
perdues.** Odoo ne peut pas les rendre, personne ne le peut. C'est le prix de
ne pas détenir les graines.
"""

from odoo import api, fields, models, _
from odoo.exceptions import AccessError, UserError, ValidationError

# Le plancher de PBKDF2-SHA256 que recommande l'OWASP (2023), et
# la valeur que pose déjà le navigateur. Le serveur ne fait confiance à aucun
# appelant RPC pour la tenir : un coffre à une itération se casse hors ligne en
# quelques secondes dès que son chiffré fuit.
ITERATIONS_MINIMUM = 600000


class BfOtpVault(models.Model):
    """Le coffre personnel d'un usager. Un seul par personne."""

    _name = 'bf.otp.vault'
    _description = "OTP token vault"
    _rec_name = 'user_id'

    user_id = fields.Many2one(
        'res.users',
        string="Vault owner",
        required=True,
        ondelete='cascade',
        index=True,
        default=lambda self: self.env.user,
    )
    salt = fields.Char(
        string="Salt",
        required=True,
        help="Derivation salt, drawn at random by the browser. Public by "
             "nature: it protects nothing on its own, it prevents "
             "preparing an attack before seeing this particular vault.",
    )
    iterations = fields.Integer(
        string="Iterations",
        required=True,
        default=600000,
        help="Number of PBKDF2 iterations. Stored per vault so it can be "
             "raised later without making existing data unreadable.",
    )
    verifier = fields.Char(
        string="Verifier",
        required=True,
        help="A known text, encrypted with the key. Lets the browser say "
             "\"wrong passphrase\" before trying to decrypt the tokens.",
    )
    verifier_iv = fields.Char(string="Verifier IV", required=True)

    credential_ids = fields.One2many(
        'bf.otp.credential', 'vault_id', string="Passkeys")
    recovery_ids = fields.One2many(
        'bf.otp.recovery', 'vault_id', string="Recovery codes")

    token_ids = fields.One2many('bf.otp.token', 'vault_id', string='Tokens')
    token_count = fields.Integer(
        string="Number of tokens", compute='_compute_token_count')

    _sql_constraints = [
        ('user_uniq', 'unique(user_id)',
         "A person has only one token vault."),
    ]


    def write(self, vals):
        """Un coffre ne change pas de main hors superutilisateur.

        Odoo ne rejoue pas les règles après un `write` : sans cette garde, un
        coffre pourrait être donné à une personne qui en a déjà un, ou qui
        n'en veut pas."""
        if not self.env.su and 'user_id' in vals and vals['user_id'] != self.env.uid:
            raise AccessError(_("A vault cannot be given to someone else."))
        return super().write(vals)

    @api.constrains('iterations')
    def _check_iterations(self):
        for vault in self:
            if vault.iterations < ITERATIONS_MINIMUM:
                raise ValidationError(_(
                    "A vault key is derived with at least %(minimum)s "
                    "PBKDF2 iterations.", minimum=ITERATIONS_MINIMUM))

    @api.depends('token_ids')
    def _compute_token_count(self):
        comptes = dict(self.env['bf.otp.token']._read_group(
            [('vault_id', 'in', self.ids)], ['vault_id'], ['__count'],
        ))
        for vault in self:
            vault.token_count = comptes.get(vault, 0)

    # -------------------------------------------------------------------------
    # Façade appelée par le navigateur
    # -------------------------------------------------------------------------

    @api.model
    def get_my_vault(self):
        """Rend le coffre de la personne connectée, ou False s'il n'existe pas.

        Ne crée rien : c'est le navigateur qui tire le sel et fabrique le
        témoin, parce que lui seul connaît la phrase.

        ⚠️ `False` et non `None` : XML-RPC **ne sait pas encoder None** et lève
        « cannot marshal None unless allow_none is enabled », une erreur opaque
        qui ne dit rien du coffre. Le navigateur passe par JSON-RPC et s'en
        moquerait, mais un script ou une application mobile buterait dessus.
        Les deux sont faux au sens de JavaScript, donc l'interface ne change pas.
        """
        vault = self.search([('user_id', '=', self.env.uid)], limit=1)
        if not vault:
            return False
        return {
            'id': vault.id,
            'salt': vault.salt,
            'iterations': vault.iterations,
            'verifier': vault.verifier,
            'verifier_iv': vault.verifier_iv,
            'token_count': vault.token_count,
            'credentials': [
                {
                    'id': c.id,
                    'name': c.name,
                    'credential_id': c.credential_id,
                    'prf_salt': c.prf_salt,
                    'wrapped_secret': c.wrapped_secret,
                    'wrapped_iv': c.wrapped_iv,
                }
                for c in vault.credential_ids
            ],
            # ⚠️ Ajout additif : l'application mobile lit ce JSON avec `org.json`,
            # qui ignore les clés qu'elle ne connaît pas. Une clé de plus ne
            # casse donc aucune version déjà installée.
            'recoveries': [
                {
                    'id': r.id,
                    'name': r.name,
                    'salt': r.salt,
                    'iterations': r.iterations,
                    'wrapped_secret': r.wrapped_secret,
                    'wrapped_iv': r.wrapped_iv,
                    'created': r.create_date and str(r.create_date) or '',
                    'last_used': r.last_used and str(r.last_used) or '',
                }
                for r in vault.recovery_ids
            ],
        }

    @api.model
    def create_my_vault(self, salt, iterations, verifier, verifier_iv):
        """Pose le coffre de la personne connectée.

        ⚠️ Refuse d'écraser un coffre existant. Le faire rendrait illisibles
        tous les jetons déjà dedans, sans rien pour le signaler : le navigateur
        se contenterait d'un « mauvaise phrase » à la lecture suivante.
        """
        if self.search_count([('user_id', '=', self.env.uid)]):
            raise UserError(_(
                "This vault already exists. Changing its passphrase "
                "requires re-encrypting the tokens, which is done from "
                "the unlocked vault."
            ))
        vault = self.create({
            'user_id': self.env.uid,
            'salt': salt,
            'iterations': int(iterations),
            'verifier': verifier,
            'verifier_iv': verifier_iv,
        })
        return vault.id

    # -------------------------------------------------------------------------
    # Clés d'accès
    # -------------------------------------------------------------------------

    @api.model
    def add_credential(self, name, credential_id, prf_salt,
                       wrapped_secret, wrapped_iv):
        """Enregistre une clé d'accès capable d'ouvrir MON coffre.

        Tout ce qui arrive ici a été scellé dans le navigateur. Le serveur ne
        vérifie pas la signature WebAuthn et n'a pas à le faire : il n'accorde
        aucun droit sur la foi de cette clé. Elle ne sert qu'à déchiffrer, et
        une clé fausse ne déchiffrera rien.
        """
        vault = self.search([('user_id', '=', self.env.uid)], limit=1)
        if not vault:
            raise UserError(_("No vault: you must create one first."))
        cred = self.env['bf.otp.credential'].create({
            'vault_id': vault.id,
            'name': name or _("Passkey"),
            'credential_id': credential_id,
            'prf_salt': prf_salt,
            'wrapped_secret': wrapped_secret,
            'wrapped_iv': wrapped_iv,
        })
        return cred.id

    @api.model
    def remove_credential(self, credential_row_id):
        """Retire une clé d'accès. Le coffre reste ouvrable par la phrase."""
        cred = self.env['bf.otp.credential'].search([
            ('id', '=', int(credential_row_id)),
            ('user_id', '=', self.env.uid),
        ])
        if not cred:
            raise UserError(_("Passkey not found."))
        cred.unlink()
        return True

    @api.model
    def touch_credential(self, credential_row_id):
        cred = self.env['bf.otp.credential'].search([
            ('id', '=', int(credential_row_id)),
            ('user_id', '=', self.env.uid),
        ])
        if cred:
            cred.sudo().last_used = fields.Datetime.now()
        return True

    # -------------------------------------------------------------------------
    # Codes de relève
    # -------------------------------------------------------------------------

    @api.model
    def add_recovery(self, name, salt, iterations, wrapped_secret, wrapped_iv):
        """Enregistre un code de relève capable d'ouvrir MON coffre.

        Comme pour une clé d'accès, tout arrive scellé : le serveur range un
        bloc qu'il ne peut pas ouvrir. Le code lui-même n'est jamais envoyé, et
        il n'existe rien ici pour le vérifier. Un mauvais code ne déchiffre
        simplement rien.
        """
        from .bf_otp_recovery import PLAFOND_RELEVES
        vault = self.search([('user_id', '=', self.env.uid)], limit=1)
        if not vault:
            raise UserError(_("No vault: you must create one first."))
        if len(vault.recovery_ids) >= PLAFOND_RELEVES:
            raise UserError(_(
                "This vault already has %(nombre)s recovery codes. Remove "
                "one before creating another: each code is one more way "
                "in, and one more item to keep track of.",
                nombre=PLAFOND_RELEVES,
            ))
        releve = self.env['bf.otp.recovery'].create({
            'vault_id': vault.id,
            'name': name or _("Recovery code"),
            'salt': salt,
            'iterations': int(iterations),
            'wrapped_secret': wrapped_secret,
            'wrapped_iv': wrapped_iv,
        })
        return releve.id

    @api.model
    def remove_recovery(self, recovery_row_id):
        """Révoque un code de relève. L'enveloppe imprimée ne vaut plus rien."""
        releve = self.env['bf.otp.recovery'].search([
            ('id', '=', int(recovery_row_id)),
            ('user_id', '=', self.env.uid),
        ])
        if not releve:
            raise UserError(_("Recovery code not found."))
        releve.unlink()
        return True

    @api.model
    def touch_recovery(self, recovery_row_id):
        """Note qu'un code de relève vient de servir.

        ⚠️ Ce n'est pas de la statistique : un code de relève qui s'utilise
        alors que personne ne s'en souvient est le seul signal qu'on aura.
        """
        releve = self.env['bf.otp.recovery'].search([
            ('id', '=', int(recovery_row_id)),
            ('user_id', '=', self.env.uid),
        ])
        if releve:
            releve.sudo().last_used = fields.Datetime.now()
        return True

    def unlink(self):
        """Supprimer un coffre emporte ses jetons : on le dit, on ne le devine pas.

        🔴 Le compte inclut la CORBEILLE. `token_count` ne voit que
        les tokens actifs ; un coffre dont tout était à la corbeille se
        supprimait, et la cascade détruisait ces tokens sans le second geste
        que `purge_token` exige.
        """
        Token = self.env['bf.otp.token'].with_context(active_test=False)
        for vault in self:
            nombre = Token.search_count([('vault_id', '=', vault.id)])
            if nombre:
                raise UserError(_(
                    "This vault holds %(nombre)s token(s). Empty it "
                    "before deleting it: once it is gone, no passphrase "
                    "will bring them back.", nombre=nombre,
                ))
        return super().unlink()
