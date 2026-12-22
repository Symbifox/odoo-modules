# -*- coding: utf-8 -*-
"""Lecture d'une sauvegarde Zoho, sans rien extraire sur le disque.

Une *source* rend, pour un module Zoho (« Accounts », « Facture »…), la liste de
ses lignes sous forme de dictionnaires {en-tête: valeur}. Les moteurs ne lisent
QUE par elle : c'est la place réservée à une source par API, qui n'aura
qu'à rendre les mêmes lignes.

Ce que la lecture tient, et qui a coûté cher à découvrir :

* La source est la SAUVEGARDE. L'API, par un connecteur, tronquait les
  colonnes longues et plafonnait le nombre de lignes.
* Les en-têtes du CRM sont dans la LANGUE de l'organisation Zoho, et
  l'apostrophe y est tantôt « ' », tantôt « ’ ». On compare des formes
  normalisées, jamais le texte brut.
* Un gros module s'exporte en plusieurs fichiers (`Contacts_001.csv`,
  `Contacts_002.csv`…). Les lire tous, dans l'ordre.
* Les classeurs de Books sont des `.xls` BINAIRES malgré leur air de CSV : les
  lire en texte donne des dizaines de milliers de « lignes » pour quelques
  milliers réelles.
"""
import csv
import io
import re
import unicodedata
import zipfile

csv.field_size_limit(64 * 1024 * 1024)

# Un ZIP de sauvegarde ne contient que des données : on refuse ce qui
# ressemble à une bombe plutôt que de le décompresser en mémoire.
MAX_MEMBRE = 512 * 1024 * 1024
MAX_TOTAL = 2 * 1024 * 1024 * 1024


class SourceError(Exception):
    """Sauvegarde illisible ou incomplète : le message se montre tel quel."""


def norm(texte):
    """Forme de comparaison d'un en-tête : sans accents, apostrophes unifiées,
    espaces réduits, casse ignorée."""
    texte = (texte or "").replace("\u2019", "'").replace("\u00a0", " ")
    texte = unicodedata.normalize("NFKD", texte)
    texte = "".join(c for c in texte if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", texte).strip().casefold()


class Source:
    """Interface commune. `rows(module)` rend une liste de dicts."""

    #: fuseau déclaré par la source elle-même, s'il y en a un
    timezone = None

    def modules(self):
        """Noms des modules présents et leur nombre de lignes : {nom: n}."""
        raise NotImplementedError

    def rows(self, module):
        raise NotImplementedError


class ZipSource(Source):
    """Base des sauvegardes en ZIP : inventaire des membres, garde de taille."""

    def __init__(self, data):
        try:
            self.zip = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile as exc:
            raise SourceError("The file is not a ZIP archive.") from exc
        total = 0
        for info in self.zip.infolist():
            if info.file_size > MAX_MEMBRE:
                raise SourceError("%s is too large (%d bytes)." % (info.filename, info.file_size))
            total += info.file_size
        if total > MAX_TOTAL:
            raise SourceError("The archive is too large once decompressed.")
        self._cache = {}

    def _membres(self):
        return [i for i in self.zip.infolist() if not i.is_dir()]

    @staticmethod
    def _base(nom):
        return nom.replace("\\", "/").rsplit("/", 1)[-1]


class CrmBackupSource(ZipSource):
    """Sauvegarde Zoho CRM (`Data_00N.zip`) : `Data/<Module>_00N.csv` plus
    `Metadata/BackupDetails.properties` (fuseau, langue)."""

    MOTIF = re.compile(r"^(?P<module>.+?)_(?P<n>\d{3,})\.csv$", re.I)

    def __init__(self, data):
        super().__init__(data)
        self.fichiers = {}
        for info in self._membres():
            m = self.MOTIF.match(self._base(info.filename))
            if m:
                self.fichiers.setdefault(m.group("module"), []).append(
                    (int(m.group("n")), info.filename))
        for liste in self.fichiers.values():
            liste.sort()
        if not self.fichiers:
            raise SourceError(
                "No Zoho CRM data found: expected files such as Data/Accounts_001.csv. "
                "Use the full backup (Setup > Data Administration > Data Backup).")
        self.proprietes = self._proprietes()
        self.timezone = self.proprietes.get("TIMEZONE") or None
        self.locale = self.proprietes.get("LOCALE") or None

    def _proprietes(self):
        for info in self._membres():
            if self._base(info.filename) == "BackupDetails.properties":
                texte = self.zip.read(info).decode("utf-8", "replace")
                vals = {}
                for ligne in texte.splitlines():
                    if "=" in ligne and not ligne.lstrip().startswith("#"):
                        cle, val = ligne.split("=", 1)
                        vals[cle.strip()] = val.strip()
                return vals
        return {}

    def modules(self):
        return {nom: len(self.rows(nom)) for nom in sorted(self.fichiers)}

    def rows(self, module):
        if module in self._cache:
            return self._cache[module]
        lignes = []
        for _n, nom in self.fichiers.get(module, []):
            brut = self.zip.read(nom).decode("utf-8-sig", "replace")
            lignes.extend(csv.DictReader(io.StringIO(brut, newline="")))
        self._cache[module] = lignes
        return lignes


class Row:
    """Accès à une ligne par CLÉ canonique, quelle que soit la langue des
    en-têtes. `alias` : {clé: [en-têtes possibles]}."""

    __slots__ = ("raw", "_index")

    def __init__(self, raw, index):
        self.raw = raw
        self._index = index

    def get(self, cle, defaut=""):
        entete = self._index.get(cle)
        if entete is None:
            return defaut
        val = self.raw.get(entete)
        if val is None:
            return defaut
        if not isinstance(val, str):
            return val  # nombre ou date d'un classeur : rendu tel quel
        return val.strip()

    def __contains__(self, cle):
        return cle in self._index


def indexer(entetes, alias):
    """{clé canonique: en-tête réel} pour les en-têtes présents."""
    par_norme = {norm(e): e for e in entetes if e}
    index = {}
    for cle, candidats in alias.items():
        for candidat in candidats:
            reel = par_norme.get(norm(candidat))
            if reel is not None:
                index[cle] = reel
                break
    return index


def lignes(source, module, alias, requis=()):
    """Lignes d'un module enveloppées en `Row`. Lève si une colonne REQUISE
    manque alors que le module a des lignes : une langue d'en-têtes inconnue
    doit échouer à voix haute, pas importer des fiches vides."""
    brutes = source.rows(module)
    if not brutes:
        return []
    entetes = list(brutes[0].keys())
    index = indexer(entetes, alias)
    manquent = [c for c in requis if c not in index]
    if manquent:
        raise SourceError(
            "%s: required column(s) not recognised: %s. Columns found: %s"
            % (module, ", ".join(manquent), ", ".join(entetes[:40])))
    return [Row(r, index) for r in brutes]
