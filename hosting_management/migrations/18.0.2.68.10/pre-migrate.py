"""18.0.2.68.10 : le lien au contrat sort dans le pont hosting_management_contract.

Le champ `contract_id` n'est plus déclaré ici. Si le pont n'est pas chargé dans la
même montée, la fin de la montée supprime le champ, et sa colonne avec : les contrats
liés seraient perdus. La garde refuse donc la montée dans ce cas, avant d'écrire quoi
que ce soit. Remède : installer le pont (`-i hosting_management_contract`), dans la
même commande ou avant.
"""


def migrate(cr, version):
    if not version:
        return
    cr.execute(
        "SELECT 1 FROM information_schema.columns "
        "WHERE table_name = 'hosting_service' AND column_name = 'contract_id'"
    )
    if not cr.fetchone():
        return
    cr.execute("SELECT count(*) FROM hosting_service WHERE contract_id IS NOT NULL")
    lies = cr.fetchone()[0]
    if not lies:
        return
    cr.execute(
        "SELECT state FROM ir_module_module WHERE name = 'hosting_management_contract'"
    )
    etat = (cr.fetchone() or [None])[0]
    if etat in ("installed", "to install", "to upgrade"):
        return
    raise RuntimeError(
        "hosting_management 18.0.2.68.10 : %d service(s) portent un contrat, et le pont "
        "hosting_management_contract n'est pas installé (état : %s). Sans lui, cette "
        "montée supprimerait le champ contract_id et sa colonne. Installer le pont dans "
        "la même commande : -u hosting_management -i hosting_management_contract."
        % (lies, etat or "absent du catalogue")
    )
