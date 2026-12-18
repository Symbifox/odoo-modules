from . import controllers
from . import models


def uninstall_hook(env):
    """Retirer les médias de jeu AVANT les données du module.

    Sans ça, la désinstallation supprime les questions de la banque mais
    échoue sur le sondage lui-même, retenu par `survey_id` (`ondelete=
    "restrict"`) : il resterait un sondage vide dans Sondages.
    """
    env["bf.waiting.media"].with_context(active_test=False).search(
        [("media_type", "=", "jeu")]).unlink()
