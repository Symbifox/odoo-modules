# -*- coding: utf-8 -*-
"""Retirer les adresses en double de SES signets perso.

Un import répété ou une boucle de synchronisation du navigateur peut laisser des
adresses en plusieurs exemplaires. Le ménage
à la main est long, et il passe par le plafond de suppressions de l'extension à chaque
geste.

🔴 Deux familles, et une seule est sûre :

  - **le même dossier** porte deux fois la même adresse sous le même titre : c'est un doublon, et il part
    (le plus ANCIEN reste, les autres sont archivés, jamais effacés) ;
  - **deux dossiers différents** portent la même adresse : c'est peut-être une intention
    (« Odoo » dans Travail ET dans Perso). Ce cas est COMPTÉ et NOMMÉ, jamais touché.

C'est la même règle que le geste « retirer les copies en double » de l'extension, et pour
la même raison : un dédoublonnage qui traverse l'arbre détruit un rangement voulu.
"""
from markupsafe import escape

from odoo import _, api, fields, models
from odoo.exceptions import UserError

# Au-delà, c'est qu'il se passe autre chose : on refuse plutôt que d'archiver en masse.
MAX_ARCHIVES = 2000


class BookmarkDedup(models.TransientModel):
    _name = "bf.bookmark.dedup"
    _description = "Remove duplicate addresses"

    resume = fields.Html(string="What will be removed", compute="_compute_resume", readonly=True)
    a_retirer = fields.Integer(compute="_compute_resume", string="Bookmarks "
                                                                 "to "
                                                                 "archive")
    ailleurs = fields.Integer(compute="_compute_resume",
                              string="Addresses present in several folders")

    # 🔴 FIGÉ à l'ouverture, par un défaut, et NON calculé : un champ calculé non stocké
    # se recalcule à chaque lecture, donc la comparaison d'`action_retirer` aurait
    # toujours été vraie — une garde qui ne mesure rien.
    jeton = fields.Char(string="List seen when opened", readonly=True,
                        default=lambda self: self._jeton_actuel())

    def _mes_signets(self):
        """Mes signets perso actifs, et eux seuls.

        🔴 Jamais une section d'entreprise ou d'équipe : ce wizard ne touche qu'à ce qui
        appartient à la personne qui l'ouvre. `owner_id` ET `scope` sont exigés tous les
        deux — une règle d'accès peut changer, la condition écrite ici ne bouge pas.
        """
        # ⚠️ `active_test=True` forcé : sous un contexte qui porte le contraire, un
        # exemplaire DÉJÀ ARCHIVÉ deviendrait le « plus ancien qui reste », et le seul
        # exemplaire actif partirait. C'est la seule porte de perte réelle du wizard.
        return self.env["bf.bookmark"].with_context(active_test=True).search([
            ("scope", "=", "personal"),
            ("owner_id", "=", self.env.user.id),
        ])

    def _groupes(self):
        """Rend (doublons_du_meme_dossier, adresses_a_cheval).

        `doublons_du_meme_dossier` : {(dossier, url): recordset trié par id croissant}.
        `adresses_a_cheval` : {url: [noms de dossiers]} — comptées, jamais touchées.
        """
        signets = self._mes_signets()
        # 🔴 La règle du JUMEAU, la même que le geste de l'extension : même dossier, même
        # TITRE, même adresse. Grouper sur la seule adresse archivait « Odoo (admin) »
        # sous « Odoo » sans le montrer, alors que la docstring promettait la règle du
        # jumeau. Deux titres différents sur la même adresse sont DITS, jamais touchés.
        par_place = {}
        par_url = {}
        meme_adresse_autre_titre = {}
        for s in signets.sorted("id"):
            par_place.setdefault((s.folder_id.id, s.url, s.name), []).append(s.id)
            par_url.setdefault(s.url, []).append(s.folder_id.id)
            meme_adresse_autre_titre.setdefault((s.folder_id.id, s.url), set()).add(s.name)
        memes = {
            cle: self.env["bf.bookmark"].browse(ids)
            for cle, ids in par_place.items() if len(ids) > 1
        }
        ailleurs = {}
        for url, dossiers in par_url.items():
            if len(set(dossiers)) > 1:
                noms = self.env["bf.bookmark.folder"].browse(set(dossiers))
                # ⚠️ Le chemin complet, pas le nom court : deux dossiers « Clients » à
                # deux endroits s'affichaient pareil, sur l'écran même où il faut juger.
                ailleurs[url] = sorted(d.complete_name or d.display_name for d in noms)
        titres = {cle: noms for cle, noms in meme_adresse_autre_titre.items() if len(noms) > 1}
        return memes, ailleurs, titres

    def _a_retirer(self, memes):
        """Les exemplaires en trop : tout le lot sauf le PLUS ANCIEN."""
        retires = self.env["bf.bookmark"]
        for lot in memes.values():
            # Le plus ANCIEN reste : c'est celui que les autres écrans montrent déjà, et
            # c'est lui qui porte l'historique.
            retires |= lot[1:]
        return retires

    def _jeton_actuel(self):
        """La signature de la liste qui serait archivée, à cet instant.

        🔴 La confirmation porte sur la LISTE, pas sur un compte : l'extension a été
        corrigée exactement là-dessus, et pour la même raison — confirmer « 3 » et en voir
        partir onze.
        """
        memes, _ailleurs, _titres = self._groupes()
        return ",".join(str(i) for i in sorted(self._a_retirer(memes).ids))

    @api.depends_context("uid")
    def _compute_resume(self):
        for wizard in self:
            memes, ailleurs, titres = wizard._groupes()
            a_retirer = sum(len(lot) - 1 for lot in memes.values())
            wizard.a_retirer = a_retirer
            wizard.ailleurs = len(ailleurs)
            if not a_retirer and not ailleurs and not titres:
                wizard.resume = _("<p>No duplicate address in your "
                                  "bookmarks.</p>")
                continue
            # 🔴 ÉCHAPPÉ : un titre ou une adresse de signet est une donnée de la
            # personne, et ce champ est du HTML rendu tel quel. Un signet nommé
            # « <script> » s'exécuterait dans son propre écran.
            lignes = []
            # ⚠️ Plafonné : 3000 groupes faisaient un écran illisible et lent, recalculé à
            # chaque lecture, AVANT même que le plafond d'archivage refuse.
            groupes = sorted(memes.items(), key=lambda kv: kv[1][0].folder_id.id)
            for (_dossier, url, _nom), lot in groupes[:50]:
                garde = lot[0]
                lignes.append(_(
                    "<li><b>%(dossier)s</b>: %(combien)s times "
                    "\"%(nom)s\" to <code>%(url)s</code> — the oldest "
                    "stays, %(retires)s archived</li>",
                    dossier=escape(garde.folder_id.complete_name or garde.folder_id.display_name),
                    combien=len(lot), url=escape(url), nom=escape(garde.name),
                    retires=len(lot) - 1))
            if len(groupes) > 50:
                lignes.append(_("<li>… and %(n)s other group(s)</li>",
                                n=len(groupes) - 50))
            bloc = ""
            if lignes:
                bloc += _("<p>In one folder, %(n)s bookmark(s) to "
                          "archive:</p><ul>%(l)s</ul>",
                          n=a_retirer, l="".join(lignes))
            if ailleurs:
                detail = "".join(
                    _("<li><code>%(url)s</code> — %(ou)s</li>",
                      url=escape(url), ou=escape(", ".join(ou)))
                    for url, ou in sorted(ailleurs.items())[:20])
                if len(ailleurs) > 20:
                    detail += _("<li>… and %(n)s other(s)</li>", n=len(ailleurs) - 20)
                # ⚠️ « Pas touchées » se dit des COPIES rangées ailleurs, pas de l'adresse :
                # une adresse peut être deux fois dans A et une fois dans B, et son
                # doublon de A part bel et bien.
                bloc += _(
                    "<p class='text-muted'>%(n)s address(es) sit in "
                    "SEVERAL folders. Filing the same address twice can "
                    "be deliberate: the copies filed in DIFFERENT folders "
                    "are left alone, only named.</p><ul>%(d)s</ul>",
                    n=len(ailleurs), d=detail)
            if titres:
                bloc += _(
                    "<p class='text-muted'>%(n)s address(es) appear in "
                    "the same folder under DIFFERENT titles. They are not "
                    "twins: they are left alone.</p>", n=len(titres))
            wizard.resume = bloc

    def action_retirer(self, jeton=None):
        """Archive les exemplaires en trop, et rend un écran qui dit ce qui a été fait.

        🔴 La liste est RECALCULÉE ici et comparée au jeton montré : si l'ensemble a
        changé entre l'affichage et le clic (une passe de l'extension, un autre appareil),
        on redemande au lieu d'archiver autre chose que ce qui a été vu.
        """
        self.ensure_one()
        memes, ailleurs, _titres = self._groupes()
        a_retirer = self._a_retirer(memes)
        if not a_retirer:
            raise UserError(_("No duplicate to remove within one folder."))
        attendu = ",".join(str(i) for i in sorted(a_retirer.ids))
        if (jeton or self.jeton or "") != attendu:
            raise UserError(_(
                "The list has changed since it was shown: %(n)s "
                "bookmark(s) would be archived, and they are no longer "
                "the same ones. Reopen the screen to read it again.",
                n=len(a_retirer)))
        if len(a_retirer) > MAX_ARCHIVES:
            raise UserError(_(
                "%(n)s bookmarks to archive at once, past the ceiling of "
                "%(max)s. Something else is going on: look at the list "
                "first.",
                n=len(a_retirer), max=MAX_ARCHIVES))
        # 🔴 Archivage, jamais `unlink` : rien ne se perd, et le filtre « Archivé » les
        # rend. Même règle que partout dans ce module.
        a_retirer.write({"active": False})
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "type": "success",
                "title": _("%s bookmark(s) archived", len(a_retirer)),
                "message": _(
                    "They stay in Odoo, under the \"Archived\" filter, "
                    "and can be restored. The copies filed in DIFFERENT "
                    "folders (%(n)s address(es)) were left alone.", n=len(ailleurs)),
                "sticky": False,
                "next": {"type": "ir.actions.act_window_close"},
            },
        }
