{
    "name": "Immeubles : caméras et vie privée (Loi 25)",
    "summary": "La vidéosurveillance inscrite au registre des traitements, avec "
               "son avis et sa conservation, et la durée déclarée comparée à "
               "celle de chaque caméra",
    # 18.0.1.0.0 : premier jet.
    # 18.0.1.1.0 : l'avis et le résumé nomment les aires communes.
    "version": "18.0.1.1.0",
    "category": "Services/Property",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    # ⚠️ BUSL-1.1 — le fichier LICENSE fait foi (voir bf_property_access).
    "license": "Other proprietary",
    "application": False,
    "installable": True,
    "auto_install": True,
    "description": """
Immeubles : caméras et vie privée (Loi 25)
==========================================

Pont entre les caméras (``bf_property_camera``) et le registre Loi 25
(``privacy_consent``).

* **Finalité « Vidéosurveillance de l'immeuble »** au registre des activités
  de traitement, avec son avis d'information (art. 8 LPRPSP) en français et
  en anglais, et sa politique de conservation (30 jours, suppression).
* **Finalité « Vidéosurveillance : journal et demandes d'accès »**, avec sa
  politique de conservation (365 jours) : le journal et les demandes ne sont
  pas des images.
* **Ce qui est déclaré contre ce qui est fait** : chaque caméra compare sa
  conservation à celle que le registre annonce, l'organisation fait de même
  pour le journal, et le disent quand elles divergent.

L'avis ne remplace pas l'affiche sur place, que le guide de la Commission
d'accès à l'information demande avant l'entrée dans le champ.
""",
    "depends": ["bf_property_camera", "privacy_consent"],
    "data": [
        "data/privacy_purpose_data.xml",
        "views/bf_property_camera_views.xml",
        "views/bf_property_organisation_views.xml",
    ],
}
