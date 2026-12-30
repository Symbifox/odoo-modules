"""La marque des chemins internes, que nul appel RPC ne pose.

Deux gardes de ``bf.email`` (`_bf_garde_message_source`, et
`_bf_garde_lien_et_proprietaire`) ne jugeaient que « les appels portés
par une requête », pour laisser travailler les crons qui créent les lignes au
nom de chaque destinataire (`with_user`). Or Odoo 18 RETIRE la requête de la
pile pendant un appel XML-RPC ou `/jsonrpc` (`borrow_request` dans
`odoo.http.dispatch_rpc`) : un script externe muni de la clé API d'un usager
passait sans contrôle : B rattachait à sa ligne
une note privée de A et en relisait le corps.

La borne s'inverse : les gardes jugent tout appel, sauf le superutilisateur
et ce qui court sous `chemin_interne()`. La marque est une variable de
contexte PYTHON : ni le contexte Odoo (que tout appelant RPC choisit), ni un
argument. Elle ne se pose qu'autour de chaque cron (`ir.cron._callback`,
planifié ou déclenché). Un essai qui appelle une méthode de cron en direct
la pose lui-même (`with chemin_interne():`), comme le fait la production.

Jamais dans une méthode publique : elle s'appellerait par RPC. Un fil neuf
n'en hérite pas (`threading` ne copie pas le contexte).
"""
import contextlib
import contextvars

_MARQUE = contextvars.ContextVar("bf_email_chemin_interne", default=False)


@contextlib.contextmanager
def chemin_interne():
    jeton = _MARQUE.set(True)
    try:
        yield
    finally:
        _MARQUE.reset(jeton)


def est_interne():
    return _MARQUE.get()
