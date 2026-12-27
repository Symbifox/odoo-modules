"""Un compte désactivé chez Authentik archive son usager Odoo.

Archiver dans Odoo coupe déjà les cinq surfaces mobiles :
chaque registre d'appareils refuse le jeton d'un compte inactif. Désactiver
dans Authentik, lui, ne faisait rien nulle part. Ce module est le chaînon.

🔴 **Ce module archive des comptes. Tout ici est écrit pour qu'il en archive
moins qu'on ne croit, jamais plus.** Un pont qui se trompe ne dérange pas une
personne : il enferme dehors quelqu'un qui travaille, et au pire toute la
maison. D'où ces gardes :

1. **Il est désarmé par défaut.** Sans ``bf_authentik.archive_enabled``, il
   journalise ce qu'il aurait fait et ne touche à rien. C'est l'état qu'on
   obtient sans rien configurer.
2. **Il n'apparie que par une clé forte.** L'adresse courriel, comparée à
   ``oauth_uid`` puis à ``login``. ⚠️ Mesuré : Odoo garde
   l'adresse comme ``oauth_uid`` (et non l'``uuid`` d'Authentik), donc c'est
   bien la même clé des deux côtés. Un compte Authentik SANS adresse n'apparie
   rien, ce qui écarte d'office les comptes de service et les avant-postes.
3. **Il ne touche jamais au superutilisateur**, ni au dernier interne actif.
4. **Une adresse encore active chez l'IdP n'est pas un départ**, et la
   garde du dernier interne porte sur le lot entier.
5. **Il refuse un lot trop gros.** Au-delà de ``bf_authentik.archive_max``
   (3 par défaut), la passe s'arrête SANS rien archiver et le journal crie. Une
   désactivation de masse chez l'IdP, un jeton périmé qui rend une page vide ou
   un mauvais domaine ne doivent pas vider la maison d'un coup.
"""
import logging

import requests

from odoo import api, models

_logger = logging.getLogger(__name__)

# Le module ne rend jamais la main au-delà : un IdP lent ne doit pas tenir le
# travailleur du cron en otage.
DELAI = 20
# Plafond de pages, pour qu'une pagination cassée ne tourne pas sans fin.
PAGES_MAX = 50


class AuthentikOffboarding(models.AbstractModel):
    _name = "bf.authentik.offboarding"
    _description = "Départs : Authentik vers Odoo"

    # ── Les réglages, et leurs défauts sûrs ──────────────────────────────

    @api.model
    def _reglages(self):
        icp = self.env["ir.config_parameter"].sudo()
        brut_max = icp.get_param("bf_authentik.archive_max")
        try:
            plafond = int(str(brut_max).strip()) if brut_max else 3
        except (TypeError, ValueError):
            _logger.warning(
                "Départs Authentik : « %s » n'est pas un nombre, plafond à 3.",
                brut_max)
            plafond = 3
        return {
            "base": (icp.get_param("bf_authentik.base_url") or "").strip().rstrip("/"),
            "jeton": (icp.get_param("bf_authentik.api_token") or "").strip(),
            # 🔴 L'état sûr est celui qu'on obtient sans rien poser : désarmé.
            # Un booléen dont le défaut serait « armé » archiverait des comptes
            # chez quelqu'un qui a seulement installé le module.
            "arme": str(icp.get_param("bf_authentik.archive_enabled") or "").strip().lower()
            in ("1", "true", "vrai", "yes", "oui"),
            "plafond": max(plafond, 0),
        }

    # ── Lire l'IdP ───────────────────────────────────────────────────────

    @api.model
    def _page(self, reponse):
        """(résultats, page suivante) d'une réponse de l'API, ou lève.

        🔴 Une réponse qui n'a pas la forme attendue (200 sans `results`, 3xx à
        corps JSON, proxy qui rend autre chose) lève : lue comme « aucun
        compte », elle ferait tomber la garde des comptes actifs.
        """
        if not 200 <= reponse.status_code < 300:
            raise RuntimeError("réponse %s de l'IdP" % reponse.status_code)
        corps = reponse.json()
        if not isinstance(corps, dict) or not isinstance(corps.get("results"), list) \
                or not isinstance(corps.get("pagination"), dict):
            raise RuntimeError("réponse de l'IdP sans results ni pagination")
        return corps["results"], corps["pagination"].get("next")

    @api.model
    def _lire_desactives(self, base, jeton):
        """Les comptes désactivés d'Authentik, en une liste de dicts.

        ⚠️ Séparé du reste pour être remplaçable en essai : la suite ne doit
        pas dépendre d'un serveur qui répond.
        """
        adresses = ["%s/api/v3/core/users/?is_active=false&page_size=100" % base]
        vus = []
        pages = 0
        while adresses and pages < PAGES_MAX:
            url = adresses.pop(0)
            reponse = requests.get(
                url,
                headers={"Authorization": "Bearer %s" % jeton,
                         "Accept": "application/json"},
                timeout=DELAI,
                # Un 30x mènerait ce jeton d'administration ailleurs que chez
                # l'IdP qu'on a nommé.
                allow_redirects=False,
            )
            reponse.raise_for_status()
            resultats, suivante = self._page(reponse)
            vus.extend(resultats)
            # Authentik rend un NUMÉRO de page, pas une URL.
            if suivante:
                adresses.append(
                    "%s/api/v3/core/users/?is_active=false&page_size=100&page=%s"
                    % (base, suivante))
            pages += 1
        if adresses:
            # Au-delà du plafond de pages, la suite n'est pas lue : on traite
            # ce qu'on a (chaque départ reste gardé), mais on le DIT.
            _logger.warning("Départs Authentik : plus de %d comptes désactivés, "
                            "la liste est tronquée.", PAGES_MAX * 100)
            vus.append({"_tronque": True})
        return vus

    # ── Apparier ─────────────────────────────────────────────────────────

    @api.model
    def _apparier(self, compte):
        """L'usager Odoo derrière un compte Authentik, ou un recordset vide.

        🔴 Par l'ADRESSE, et seulement si elle est là. Un compte de service ou
        un avant-poste n'en a pas, et c'est ce qui les écarte sans avoir à
        maintenir une liste de noms à éviter. Sur une instance réelle, les
        comptes Authentik sans adresse étaient tous des machines.
        """
        brute = compte.get("email")
        adresse = brute.strip().lower() if isinstance(brute, str) else ""
        if not adresse:
            return self.env["res.users"].browse()
        Users = self.env["res.users"].sudo()
        champs = ["login"]
        if "oauth_uid" in Users._fields:
            champs.insert(0, "oauth_uid")
        # 🔴 `=ilike` est un LIKE : `_` y vaut n'importe quel caractère et `%`
        # n'importe quelle suite. Sans échappement, le compte désactivé
        # « j_hn@… » appariait l'usager « john@… », et une adresse qu'une
        # personne peut modifier elle-même chez l'IdP devenait le moyen
        # d'archiver un collègue. On compare donc le texte tel quel, sans
        # égard à la casse.
        motif = (adresse.replace("\\", "\\\\")
                 .replace("%", "\\%").replace("_", "\\_"))
        domaine = ["|"] * (len(champs) - 1)
        domaine += [(c, "=ilike", motif) for c in champs]
        trouve = Users.search(domaine + [("share", "=", False), ("active", "=", True)])
        # 🔴 Puis l'égalité EXACTE, en Python. La base peut encore élargir la
        # comparaison : Odoo 18 passe `=ilike` par `unaccent` dès que
        # l'extension existe, et `unaccent` ramène « ＿ » à `_` et « ％ » à `%`
        # APRÈS l'échappement, ou « josé » à « jose ». Le SQL trie, Python
        # tranche.
        trouve = trouve.filtered(lambda u: any(
            (u[c] or "").strip().lower() == adresse for c in champs))
        # 🔴 L'ambiguïté se mesure sur les DEUX champs à la fois, jamais champ
        # par champ. Éprouvé au banc : une personne dont le `login` porte
        # l'adresse et une AUTRE dont l'`oauth_uid` la porte donnent une seule
        # correspondance par champ, donc aucun doute — et on archivait la
        # seconde. Deux comptes Odoo sur la même adresse est un défaut de
        # données, pas une permission d'en archiver un au hasard.
        if len(trouve) == 1:
            return trouve
        if len(trouve) > 1:
            _logger.warning(
                "Départs Authentik : %s correspond à %d usagers Odoo, aucun ne "
                "sera archivé.", adresse, len(trouve))
        return self.env["res.users"].browse()

    @api.model
    def _adresses_actives(self, base, jeton):
        """Les adresses des comptes ACTIFS d'Authentik, en minuscules.

        Lues une fois par passe et comparées en Python : le filtre ``email`` de
        l'API est exact ET sensible à la casse, alors que l'appariement ne
        l'est pas (« Marie.Tremblay@ » actif ne protégeait pas « marie.tremblay@ »).
        Lève si la liste est tronquée (plafond de pages) : une liste incomplète
        est un doute, et dans le doute on n'archive pas.
        """
        adresses = set()
        url = "%s/api/v3/core/users/?is_active=true&page_size=100" % base
        pages = 0
        while url:
            if pages >= PAGES_MAX:
                raise RuntimeError("liste des comptes actifs tronquée")
            reponse = requests.get(
                url,
                headers={"Authorization": "Bearer %s" % jeton,
                         "Accept": "application/json"},
                timeout=DELAI,
                allow_redirects=False,
            )
            reponse.raise_for_status()
            resultats, suivante = self._page(reponse)
            for compte in resultats:
                brute = compte.get("email") if isinstance(compte, dict) else None
                if isinstance(brute, str) and brute.strip():
                    adresses.add(brute.strip().lower())
            url = ("%s/api/v3/core/users/?is_active=true&page_size=100&page=%s"
                   % (base, suivante)) if suivante else None
            pages += 1
        return adresses

    @api.model
    def _protege(self, usager):
        """Vrai pour un usager qu'on n'archive sous aucun prétexte."""
        racine = self.env.ref("base.user_root", raise_if_not_found=False)
        if racine and usager.id == racine.id:
            return True
        # Le dernier interne actif : archiver celui-là ferme la porte pour
        # tout le monde, y compris pour celui qui viendrait la rouvrir.
        restants = self.env["res.users"].sudo().search_count([
            ("share", "=", False), ("active", "=", True), ("id", "!=", usager.id),
        ])
        return restants == 0

    # ── La passe ─────────────────────────────────────────────────────────

    @api.model
    def _cron_synchroniser(self):
        """Lit l'IdP, archive ce qui doit l'être, rend un bilan.

        Ne lève jamais : un IdP injoignable est une passe sans effet, pas une
        erreur de travail programmé qui se répète toutes les heures dans le
        journal.
        """
        r = self._reglages()
        if not r["base"] or not r["jeton"]:
            _logger.info("Départs Authentik : non configuré, passe sans effet.")
            return {"lus": 0, "apparies": 0, "archives": 0, "raison": "non_configure"}
        # Le jeton d'administration ne voyage jamais en clair.
        if not r["base"].lower().startswith("https://"):
            _logger.warning("Départs Authentik : bf_authentik.base_url n'est pas "
                            "en https, passe sans effet.")
            return {"lus": 0, "apparies": 0, "archives": 0, "raison": "non_https"}
        try:
            comptes = self._lire_desactives(r["base"], r["jeton"])
        except Exception:  # noqa: BLE001
            _logger.warning("Départs Authentik : IdP injoignable ou refus.",
                            exc_info=True)
            return {"lus": 0, "apparies": 0, "archives": 0, "raison": "injoignable"}

        tronque = any(isinstance(c, dict) and c.get("_tronque") for c in comptes)
        comptes = [c for c in comptes if isinstance(c, dict) and not c.get("_tronque")]
        candidats = self.env["res.users"].browse()
        for compte in comptes:
            # La requête demande les comptes désactivés ; un compte que la
            # réponse dit actif n'est pas un départ, quoi qu'en dise le filtre.
            if compte.get("is_active") is not False:
                continue
            usager = self._apparier(compte)
            if not usager:
                continue
            if self._protege(usager):
                _logger.warning(
                    "Départs Authentik : %s est protégé, il ne sera pas archivé.",
                    usager.login)
                continue
            candidats |= usager

        bilan = {"lus": len(comptes), "apparies": len(candidats), "archives": 0,
                 "tronque": tronque}

        # 🔴 Une adresse que porte aussi un compte Authentik ACTIF n'est pas un
        # départ : c'est un compte désactivé qui emprunte l'adresse de quelqu'un
        # qui travaille, ou un ancien compte de la même personne. Dans le doute
        # (IdP injoignable, liste tronquée), on n'archive personne.
        retenus = self.env["res.users"].browse()
        if candidats:
            try:
                actives = self._adresses_actives(r["base"], r["jeton"])
            except Exception:  # noqa: BLE001
                _logger.warning("Départs Authentik : comptes actifs illisibles, "
                                "rien n'est archivé.", exc_info=True)
                bilan["raison"] = "actifs_illisibles"
                return bilan
            for usager in candidats:
                siennes = {(usager[c] or "").strip().lower()
                           for c in ("oauth_uid", "login") if c in usager._fields}
                if siennes & actives:
                    _logger.warning(
                        "Départs Authentik : l'adresse de %s est aussi celle d'un "
                        "compte actif chez Authentik, il ne sera pas archivé.",
                        usager.login)
                    continue
                retenus |= usager
        candidats = retenus
        bilan["apparies"] = len(candidats)

        # Le plafond compte les VRAIS départs, après la garde des comptes
        # actifs : d'anciens comptes épargnés ne doivent ni le faire sauter ni
        # être nommés « à archiver » au journal.
        if len(candidats) > r["plafond"]:
            # 🔴 Rien du tout, et pas « les trois premiers » : un lot anormal
            # est un signal, et en exécuter une partie le transformerait en
            # dégât partiel qu'on ne remarque pas.
            _logger.error(
                "Départs Authentik : %d comptes à archiver dépassent le plafond "
                "de %d. AUCUN n'est archivé. Comptes : %s",
                len(candidats), r["plafond"], candidats.mapped("login"))
            bilan["raison"] = "plafond"
            return bilan

        # 🔴 Le lot entier, pas chaque usager seul : deux départs dont aucun
        # n'est « le dernier » peuvent ensemble vider la maison.
        restants = self.env["res.users"].sudo().search_count([
            ("share", "=", False), ("active", "=", True),
            ("id", "not in", candidats.ids),
        ])
        if candidats and restants == 0:
            _logger.error(
                "Départs Authentik : archiver %s ne laisserait aucun usager "
                "interne actif. AUCUN n'est archivé.", candidats.mapped("login"))
            bilan["raison"] = "dernier_interne"
            return bilan

        if not r["arme"]:
            _logger.info(
                "Départs Authentik : passe à blanc (non armé). %d compte(s) "
                "seraient archivés : %s",
                len(candidats), candidats.mapped("login") or "aucun")
            bilan["raison"] = "non_arme"
            return bilan

        if candidats:
            _logger.info("Départs Authentik : archivage de %s",
                         candidats.mapped("login"))
            candidats.sudo().write({"active": False})
            bilan["archives"] = len(candidats)
        bilan["raison"] = "ok"
        return bilan
