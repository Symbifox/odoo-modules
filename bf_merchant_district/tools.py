"""Reading addresses, names and amounts the way a city list writes them."""
import re
import unicodedata

MAX_BYTES = 10 * 1024 * 1024
MAX_ROWS = 20000

# Header synonyms, compared once normalized (lower case, no accent, words only).
# The exact pass runs first, then a pass on headers that contain a synonym, longest
# synonym first; a column serves one field only.
HEADERS = {
    "roll_number": ["matricule", "numero de matricule", "no matricule",
                    "unite d evaluation", "numero d unite d evaluation", "no unite",
                    "roll number", "roll", "assessment roll number", "assessment number"],
    "account_ref": ["numero de compte", "no de compte", "no compte", "compte",
                    "account number", "account"],
    "taxpayer_name": ["nom du contribuable", "contribuable", "raison sociale", "nom",
                      "occupant", "nom de l occupant", "nom de l entreprise", "entreprise",
                      "nom commercial", "taxpayer", "taxpayer name", "name",
                      "business name", "business"],
    "address": ["adresse de l etablissement", "adresse", "adresse civique", "address",
                "civic address", "street address", "emplacement", "location"],
    "suite": ["local", "suite", "unite", "unit", "bureau"],
    "amount": ["montant facture", "cotisation", "montant", "montant de la cotisation",
               "amount billed", "levy", "amount", "billed"],
    "paid_amount": ["montant paye", "paye", "montant encaisse", "encaisse", "amount paid",
                    "paid", "percu", "montant percu", "verse", "montant verse"],
}
# A header that holds one of these words speaks of money received: it is never the
# amount billed, whatever else it says ("Montant total payé").
PAID_WORDS = {"paye", "payes", "payee", "paid", "encaisse", "percu", "verse", "recu"}
# A header with one of these words is not the address of the establishment.
NOT_ESTABLISHMENT = {"postale", "proprietaire", "owner", "mailing", "facturation",
                     "correspondance", "billing", "courriel", "email", "electronique",
                     "mail"}
# A header with one of these words is not the name of the taxpayer: "Nom du
# propriétaire", "Nom de rue", "Nom du contact" are other names.
NOT_TAXPAYER = {"proprietaire", "owner", "rue", "street", "voie", "contact", "responsable",
                "courriel", "email", "fichier", "file", "ville", "city", "arrondissement"}

# Words that say what kind of street it is, not which one: "2650, rue Verval" and
# "2650 VERVAL" are one address. Directions stay: they tell two streets apart.
STREET_NOISE = {"rue", "avenue", "av", "ave", "boulevard", "boul", "bd", "blvd", "chemin",
                "ch", "place", "pl", "street", "road", "rd", "de", "du", "des", "la", "le",
                "les", "l", "d", "montreal", "qc", "quebec", "canada"}
DIRECTION_CANON = {"est": "est", "e": "est", "east": "est", "ouest": "ouest", "o": "ouest",
                   "w": "ouest", "west": "ouest", "nord": "nord", "n": "nord", "north": "nord",
                   "sud": "sud", "s": "sud", "south": "sud"}
DIRECTIONS = set(DIRECTION_CANON.values())
SAINTS = {"st": "saint", "ste": "sainte", "saint": "saint", "sainte": "sainte"}
UNIT_WORDS = {"local", "suite", "bureau", "unite", "unit", "app", "apt", "bur"}
ORDINAL = re.compile(r"\d+(e|re|er|eme|ieme|nd|rd|th|st)")
POSTAL = re.compile(r"[a-z]\d[a-z]|\d[a-z]\d|[a-z]\d[a-z]\d[a-z]\d")
NAME_NOISE = {"inc", "ltee", "ltd", "enr", "senc", "sec", "cie", "co", "corp", "la", "le",
              "les", "l", "de", "du", "des", "d", "et", "the", "and", "au", "aux", "chez"}
# The kind of shop says nothing about which shop: "Café Lumen" is not "Café du Coin".
GENERIC_NAME = {
    "cafe", "cafes", "restaurant", "resto", "bistro", "bar", "brasserie", "pizzeria",
    "boulangerie", "patisserie", "epicerie", "depanneur", "marche", "fruiterie",
    "boucherie", "poissonnerie", "fromagerie", "pharmacie", "librairie", "boutique",
    "salon", "coiffure", "esthetique", "clinique", "centre", "studio", "atelier",
    "services", "service", "groupe", "entreprises", "entreprise", "magasin", "comptoir",
    "quincaillerie", "fleuriste", "cordonnerie", "nettoyeur", "garage", "bijouterie",
    "optometriste", "dentaire", "banque", "caisse", "shop", "store", "market",
    "bakery", "pharmacy", "bookstore", "books", "clinic", "salle",
}


def _plain(text):
    text = unicodedata.normalize("NFKD", str(text or ""))
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def suite_words(text):
    """The suite as a set of words, without the word that says it is a suite."""
    return set(_plain(str(text or "").replace("#", " ")).split()) - UNIT_WORDS


def address_key(text):
    """(civic number, street words, suite) of an address, or None without a number.

    "2650, rue Verval, local 3" -> ("2650", ("verval",), "3")
    "1500 rue Ste-Catherine O." -> ("1500", ("sainte", "catherine", "ouest"), None)
    """
    words = _plain(str(text or "").replace("#", " local ")).split()
    suite = None
    kept = []
    i = 0
    while i < len(words):
        word = words[i]
        if word in UNIT_WORDS and i + 1 < len(words):
            suite = words[i + 1]
            i += 2
            continue
        following = words[i + 1] if i + 1 < len(words) else None
        if word == "st" and (following is None or following in DIRECTION_CANON
                             or following in UNIT_WORDS or POSTAL.fullmatch(following)):
            # "250 Main St", "250 Main St W": the kind of street, not a saint.
            i += 1
            continue
        kept.append(SAINTS.get(word, DIRECTION_CANON.get(word, word)))
        i += 1
    civic = next((w for w in kept if w.isdigit()), None)
    if civic is None:
        civic = next((w for w in kept if re.fullmatch(r"\d+[a-z]", w)
                      and not ORDINAL.fullmatch(w)), None)
    if civic is None:
        return None
    # Every bare number goes: "2650-2656 rue Verval" is the street Verval, not "2656 Verval".
    street = tuple(w for w in kept if w != civic and not w.isdigit()
                   and w not in STREET_NOISE and not POSTAL.fullmatch(w))
    return civic, street, suite


def street_fits(ours, theirs):
    """Does a list's street (theirs) name the street of the register (ours)?

    The register's words must all be in the list's: the list may add the city or the
    province, never take a word away. A direction on both sides must be the same one.
    """
    ours_words = set(ours) - DIRECTIONS
    theirs_words = set(theirs) - DIRECTIONS
    if not ours_words or not ours_words <= theirs_words:
        return False
    ours_dir = set(ours) & DIRECTIONS
    theirs_dir = set(theirs) & DIRECTIONS
    return not (ours_dir and theirs_dir and ours_dir != theirs_dir)


def name_words(text):
    return {w for w in _plain(text).split() if w not in NAME_NOISE and len(w) > 1}


def name_score(theirs, ours, street_words=()):
    """How much two names share, from 0 to 1.

    The name of the street ("Librairie Verval" on rue Verval) is left out, and the kind
    of shop ("Café", "Pharmacie") weighs half a word. The shared weight is divided by
    the weight of the LONGER name: "Pharmacie Fictif" and "Chaussures Fictif" share
    one word out of two (0.5), "Café Verval" and "Café du Coin" half a word out of one
    and a half. Two names resemble each other above one half, never at it.
    """
    street = set(street_words)
    theirs_w, ours_w = theirs - street, ours - street
    if not theirs_w or not ours_w:
        theirs_w, ours_w = theirs, ours
    if not theirs_w or not ours_w:
        return 0.0

    def weight(words):
        return sum(0.5 if w in GENERIC_NAME else 1.0 for w in words)

    return weight(theirs_w & ours_w) / max(weight(theirs_w), weight(ours_w))


def parse_amount(text):
    """A Canadian amount as people type it: "1 234,56 $", "1,234.56", "300", "−25"."""
    if text is None:
        return None
    if isinstance(text, (int, float)):
        return float(text)
    raw = str(text).strip()
    cleaned = re.sub(r"[\s\u00a0\u202f$]", "", raw).replace("\u2212", "-")
    if not cleaned:
        return None
    if not re.fullmatch(r"-?[0-9.,]+", cleaned):
        raise ValueError(raw)
    if "," in cleaned and "." in cleaned:
        decimal = "," if cleaned.rfind(",") > cleaned.rfind(".") else "."
        thousands = "." if decimal == "," else ","
        head, _sep, tail = cleaned.rpartition(decimal)
        if thousands in tail or not re.fullmatch(r"-?\d{1,3}(%s\d{3})*" % re.escape(thousands),
                                                 head):
            raise ValueError(raw)
        cleaned = head.replace(thousands, "") + "." + tail
    elif cleaned.count(",") > 1:
        # "1,234,567": commas between groups of three are thousands.
        if not re.fullmatch(r"-?\d{1,3}(,\d{3})+", cleaned):
            raise ValueError(raw)
        cleaned = cleaned.replace(",", "")
    elif "," in cleaned:
        head, _sep, tail = cleaned.rpartition(",")
        if len(tail) == 3 and head.lstrip("-"):
            # "1,234" is a thousand, the way an English export writes it.
            cleaned = head + tail
        else:
            cleaned = head + "." + tail
    elif cleaned.count(".") > 1:
        # "1.234.567": dots between groups of three are thousands, the European way.
        if not re.fullmatch(r"-?\d{1,3}(\.\d{3})+", cleaned):
            raise ValueError(raw)
        cleaned = cleaned.replace(".", "")
    elif "." in cleaned:
        head, _sep, tail = cleaned.rpartition(".")
        if len(tail) == 3 and head.lstrip("-"):
            # An amount has two decimals: "1.446" is a thousand, as "1,446" is.
            cleaned = head + tail
    return float(cleaned)
