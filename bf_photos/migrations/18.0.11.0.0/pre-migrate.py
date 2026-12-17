"""18.0.11.0.0: a photo is known by its content (SHA-1), no longer by its name.

The unique name per person and platform kept out every second IMG_0001.JPG (two cameras, two
storages). Odoo adds the new constraint but never drops one removed from the code: done here.
"""


def migrate(cr, version):
    cr.execute("ALTER TABLE bf_photo_contribution "
               "DROP CONSTRAINT IF EXISTS bf_photo_contribution_filename_platform_user_unique")
