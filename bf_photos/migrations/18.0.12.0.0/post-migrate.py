"""18.0.12.0.0: the lines of the pages already made get what grouping and the map need.

- place: the entry's place, else the one in the file name (…__Pine-Hill.jpg). On a page already
  published, only when the place already shows there as the photo's caption: a visitor of a
  published page gets nothing new without its author;
- position, rounded to about 1 km, from the entry (a line without one reads it from Nextcloud
  with "Refresh from Nextcloud");
- capture instant: the entry's, which the ingestion corrected (Nextcloud reads the local time
  of a camera without a time zone as UTC).
"""
from odoo import SUPERUSER_ID, api

from odoo.addons.bf_photos.models.bf_photo_page import line_values, place_of


def migrate(cr, version):
    if not version:
        return
    env = api.Environment(cr, SUPERUSER_ID, {"active_test": False})
    for line in env["bf.photo.page.line"].search([]):
        contrib = line.contribution_id
        vals = line_values(contrib) if contrib else {"place": place_of(line.nc_path)}
        if not vals.get("place") or (line.page_id.published and vals["place"] != line.caption):
            vals.pop("place", None)
        if vals:
            line.write(vals)
