{
    "name": "Immeubles : caméras",
    "summary": "Le registre des caméras d'un immeuble : ce qui est filmé, l'affiche, "
               "la conservation, qui a accès aux images, qui les a consultées, et "
               "les demandes d'accès des personnes filmées. Aucune image.",
    # 18.0.1.0.0 : premier jet, la caméra du portier.
    # 18.0.1.0.1 : nom d'affichage des demandes ; un seul avis à la personne
    #   responsable, dans sa langue.
    # 18.0.1.0.2 : dates sans les secondes.
    # 18.0.1.0.3 : l'adresse du flux n'est plus un lien ; seul le bouton
    #   « Ouvrir le flux » l'ouvre, avec motif et ligne au journal.
    # 18.0.1.1.0 : les aires communes (hall, stationnement, couloir, local à
    #   colis) ; le point d'accès devient facultatif.
    "version": "18.0.1.1.1",
    "category": "Services/Property",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    # ⚠️ BUSL-1.1 — le fichier LICENSE fait foi (voir bf_property_access).
    "license": "Other proprietary",
    "application": False,
    "installable": True,
    "auto_install": False,
    "description": """
Immeubles : caméras
===================

Symbifox ne lit aucun flux et ne garde aucune image. Il tient le registre que
la Loi 25 et le guide de la Commission d'accès à l'information sur la
vidéosurveillance demandent de pouvoir montrer.

**La caméra**
  Rattachée à un point d'accès (le portier, la porte du garage), à une aire
  commune filmée, ou aux deux. Ce qu'elle
  filme et ce qui est exclu du champ, le son, le mode d'enregistrement, la
  conservation des images dans l'enregistreur, où elles sont gardées,
  l'affiche (date, emplacement, photo).

**Les aires filmées**
  Le hall, le stationnement, un couloir, le local à colis : pourquoi filmer ce
  lieu, ce qui a été essayé avant, et l'affiche qui vaut pour toutes ses
  caméras. Jamais une toilette, une douche ni un vestiaire ; une caméra de
  couloir dit ce qu'elle ne filme pas (les portes des logements).

**Qui a accès aux images**
  Une liste nominative. Seules ces personnes ouvrent le flux depuis Symbifox,
  après avoir donné un motif ; l'ouverture est consignée à leur nom. Le lien
  vers le flux est une adresse sans secret : une adresse qui porte un
  identifiant, un mot de passe ou un jeton est refusée.

**Le journal**
  Chaque consultation et chaque extraction d'images : qui, quand, pourquoi,
  quelles images, à qui elles ont été remises. Il ne se corrige pas et ne se
  supprime pas à la main ; la purge de nuit le retire au délai de
  l'organisation.

**Les demandes d'accès aux images**
  Une personne filmée demande à voir ce qui la montre : réponse due dans les
  30 jours, refus motivé, tiers masqués. La fiche dit quand l'enregistreur
  effacera les images demandées, souvent avant l'échéance.

Ni reconnaissance faciale ni autre biométrie.
""",
    "depends": ["bf_property_access", "mail"],
    "data": [
        "security/bf_property_camera_security.xml",
        "security/ir.model.access.csv",
        "data/ir_cron_data.xml",
        "views/bf_property_camera_views.xml",
    ],
}
