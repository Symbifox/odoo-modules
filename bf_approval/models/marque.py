"""Les couleurs de la société, pour le courriel et la page de l'invité.

L'accent de marque ne s'écrit jamais en texte sur fond clair (un bleu
clair y fait 2,6:1), et le texte posé
SUR l'accent est choisi pour atteindre 4,5:1.
"""

ACCENT_PAR_DEFAUT = "#29ABE2"
FONCE_PAR_DEFAUT = "#2E3132"


def couleur(valeur, defaut):
    valeur = (valeur or "").strip()
    if len(valeur) == 7 and valeur.startswith("#"):
        try:
            int(valeur[1:], 16)
            return valeur
        except ValueError:
            pass
    return defaut


def _luminance(c):
    def canal(v):
        v = v / 255.0
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = (int(c[i:i + 2], 16) for i in (1, 3, 5))
    return 0.2126 * canal(r) + 0.7152 * canal(g) + 0.0722 * canal(b)


def contraste(a, b):
    la, lb = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def texte_sur(fond, fonce):
    """Blanc s'il atteint 4,5:1 sur le fond, sinon le plus foncé qui l'atteint."""
    for candidat in ("#FFFFFF", fonce, "#000000"):
        if contraste(candidat, fond) >= 4.5:
            return candidat
    return "#000000"


def marque(societe):
    accent = couleur(societe.report_brand_primary, ACCENT_PAR_DEFAUT)
    fonce = couleur(societe.report_brand_dark, FONCE_PAR_DEFAUT)
    return {
        "primary": accent,
        "dark": fonce,
        "on_primary": texte_sur(accent, fonce),
        "logo_url": f"/brand/logo/{societe.id}/brand",
        "company": societe.name or "",
    }
