"""18.0.6.0.0: a kept candidate is « kept » until it is retouched and described.

Before this version, Keep moved a candidate straight to Prepared. Those not retouched
yet (they still come from Events and have no alt text) go back to Kept; the retouch
moves them on to Prepared.
"""


def migrate(cr, version):
    cr.execute(
        """
        UPDATE bf_photo_contribution
           SET state = 'kept'
         WHERE state = 'prepared'
           AND source_path IS NOT NULL
           AND COALESCE(alt_text, '') = ''
        """
    )
