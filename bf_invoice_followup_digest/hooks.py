import logging

_logger = logging.getLogger(__name__)

# The standalone digest cron of bf_invoice_followup. Its content now rides in
# the daily digest, so the bridge switches it off — and switches it back on if
# the bridge is ever uninstalled. The record is noupdate="1", so an upgrade of
# bf_invoice_followup will not silently turn it back on behind us.
STANDALONE_DIGEST_CRON = "bf_invoice_followup.cron_weekly_followup_digest"

# The bridge re-labels bf_invoice_followup's opt-in field (models/res_users.py).
# Uninstalling the bridge drops its Python, but `ir_model_fields.field_description`
# keeps whatever was written last: nothing re-runs the owning module's field
# definition until it is upgraded. So the hook puts the original strings back
# itself, and only when the stored value is still exactly the bridge's own — if
# bf_invoice_followup has since changed its wording, we leave it alone.
RELABELLED_FIELD = ("res.users", "bf_followup_digest")
BRIDGE_STRING = "See overdue receivables in the daily digest"
# 🔴 La valeur FRANÇAISE que ce pont a posée avant sa bascule en source anglaise
# vit encore sous la clé `en_US` de toute base déjà installée, et
# sous `fr_CA` après le chargement du catalogue. Le crochet doit reconnaître les deux,
# sinon il se tait pour toujours et le libellé du pont survit à sa désinstallation.
BRIDGE_STRING_HERITE = "Voir les recevables en retard dans le digest quotidien"
BRIDGE_HELP_HERITE = (
    "Si coché, la section « Factures en retard » apparaît dans votre digest "
    "quotidien, les jours où il y a des factures échues et impayées. Aucun "
    "courriel séparé n'est envoyé."
)
BRIDGE_HELP = (
    "When ticked, the overdue invoices section appears in your daily "
    "digest, on days when invoices are overdue and unpaid. No separate "
    "email is sent."
)
ORIGINAL_STRING = "Recevoir le récap des recevables en retard"
ORIGINAL_HELP = (
    "Si coché, vous recevez par courriel le récapitulatif des factures "
    "clients en retard, selon la fréquence choisie."
)


def _toggle_standalone_digest(env, active):
    cron = env.ref(STANDALONE_DIGEST_CRON, raise_if_not_found=False)
    if not cron:
        _logger.warning(
            "bf_invoice_followup_digest: cron %s introuvable, rien à basculer",
            STANDALONE_DIGEST_CRON)
        return
    if cron.active == active:
        return
    cron.sudo().write({"active": active})
    _logger.info(
        "bf_invoice_followup_digest: cron %s -> active=%s",
        STANDALONE_DIGEST_CRON, active)


def _restore_field_label(env):
    model, name = RELABELLED_FIELD
    # ⚠️ `en_US` et non la langue de la session : `field_description` est traduit, et
    # depuis la bascule en source anglaise sa clé `fr_CA` porte le français du catalogue. Une
    # lecture en session française ne verrait jamais `BRIDGE_STRING`, et une écriture
    # n'irait que dans `fr_CA` en laissant l'anglais du pont sous `en_US`.
    field = env["ir.model.fields"].sudo().with_context(lang="en_US").search(
        [("model", "=", model), ("name", "=", name)], limit=1)
    if not field:
        return
    if field.field_description not in (BRIDGE_STRING, BRIDGE_STRING_HERITE):
        _logger.info(
            "bf_invoice_followup_digest: libellé de %s.%s modifié depuis, laissé tel quel",
            model, name)
        return
    vals = {"field_description": ORIGINAL_STRING}
    if (field.help or "") in (BRIDGE_HELP, BRIDGE_HELP_HERITE):
        vals["help"] = ORIGINAL_HELP
    # ⚠️ Toutes les langues, pas la seule courante : un champ traduisible se
    # fusionne clé par clé, et une clé laissée en place garderait le libellé du pont.
    for code in sorted({"en_US"} | {c for c, _ in env["res.lang"].get_installed()}):
        field.with_context(lang=code).write(vals)
    _logger.info(
        "bf_invoice_followup_digest: libellé de %s.%s rendu à son texte d'origine",
        model, name)


def post_init_hook(env):
    """Retire le courriel séparé : la section du digest prend le relais."""
    _toggle_standalone_digest(env, False)


def uninstall_hook(env):
    """Rend le courriel séparé, et son libellé, quand le pont s'en va."""
    _toggle_standalone_digest(env, True)
    _restore_field_label(env)
