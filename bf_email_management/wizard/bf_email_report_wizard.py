"""La fenêtre « Signaler » de la boîte.

Ouverte par le bouton « Pourriel », la touche ``!`` ou l'action de liste. Elle
range toujours ; le reste (règle, hameçonnage, plaintes) se coche.
"""
import html

from markupsafe import Markup

from odoo import _, api, fields, models
from odoo.exceptions import UserError


class BfEmailReportWizard(models.TransientModel):
    _name = "bf.email.report.wizard"
    _description = "Report spam or phishing"

    email_ids = fields.Many2many(
        "bf.email", "bf_email_report_wizard_email_rel", "wizard_id", "email_id",
        string="Emails", required=True)
    email_count = fields.Integer(compute="_compute_resume")
    sender_summary = fields.Char(string="Sender(s)", compute="_compute_resume")
    junk_summary = fields.Char(string="Filed in", compute="_compute_resume")
    kind = fields.Selection(
        [("spam", "Spam"), ("phish", "Phishing")],
        string="Type", required=True, default="spam")
    phish_available = fields.Boolean(compute="_compute_offres")
    block_sender = fields.Boolean(
        string="Always file their emails in Junk",
        help="Creates a personal rule on the sender's address: their next "
             "emails go straight to Junk, without notice.")
    complaints_enabled = fields.Boolean(compute="_compute_offres")
    available_authority_ids = fields.Many2many(
        "bf.email.report.authority", compute="_compute_offres")
    authority_ids = fields.Many2many(
        "bf.email.report.authority", "bf_email_report_wizard_authority_rel",
        "wizard_id", "authority_id", string="File a complaint with")
    form_help = fields.Html(
        string="Forms to fill in", compute="_compute_form_help",
        sanitize=False)

    @api.depends("email_ids")
    def _compute_resume(self):
        for wiz in self:
            emails = wiz.email_ids
            wiz.email_count = len(emails)
            adresses = []
            for rec in emails:
                # 🔴 L'adresse qui sera BLOQUÉE (parseaddr), pas celle du nom
                # affiché : `_external_address()` prend la première chaîne qui
                # ressemble à une adresse, et « service@paypal.com »
                # <x@phish.ru> faisait annoncer paypal.com au-dessus d'une
                # règle sur phish.ru. Même méthode que
                # `_report_block_senders`.
                adresse = rec._report_sender_address()
                if adresse and "@" in adresse and adresse not in adresses:
                    adresses.append(adresse)
            wiz.sender_summary = ", ".join(adresses[:3]) + (
                _(" and %s more", len(adresses) - 3) if len(adresses) > 3 else "")
            dossiers = []
            for compte in emails.mapped("account_id"):
                junk = compte._junk_folder_name()
                if junk and junk not in dossiers:
                    dossiers.append(junk)
            wiz.junk_summary = ", ".join(dossiers) or _(
                "no known Junk folder: the email leaves the inbox without "
                "moving on the server")

    @api.depends("email_ids", "kind")
    def _compute_offres(self):
        Authority = self.env["bf.email.report.authority"]
        for wiz in self:
            BfEmail = self.env["bf.email"]
            wiz.phish_available = BfEmail._report_phish_available()
            company = (wiz.email_ids[:1].company_id or self.env.company)
            # Une plainte vise UN courriel : sur un lot, on range et on bloque,
            # on ne fabrique pas quinze plaintes d'un clic. Le projet et le
            # droit d'y créer une tâche sont exigés là aussi : sinon la
            # fenêtre offrait une plainte dont l'échec annulait le rangement.
            wiz.complaints_enabled = BfEmail._report_complaints_enabled(
                company, len(wiz.email_ids))
            if not wiz.complaints_enabled:
                wiz.available_authority_ids = Authority
                continue
            champ = "for_phish" if wiz.kind == "phish" else "for_spam"
            wiz.available_authority_ids = Authority.search([
                (champ, "=", True),
                "|", ("company_id", "=", False), ("company_id", "=", company.id),
            ])

    @api.onchange("kind")
    def _onchange_kind(self):
        self.authority_ids = self.authority_ids & self.available_authority_ids
        # 🔴 La vue MASQUE la case sur un hameçonnage
        # (`invisible="kind == 'phish'"`), elle ne la dépique pas : invisible
        # ≠ non posé. Elle restait cochée, et depuis la
        # phrase neuve du lot le compte rendu annonçait « Aucune règle de
        # blocage… » pour un blocage que la personne avait visuellement
        # dé-demandé. L'appli, elle, oublie la case en basculant : le bureau
        # fait pareil.
        if self.kind != "spam":
            self.block_sender = False

    @api.depends("authority_ids", "kind", "email_ids")
    def _compute_form_help(self):
        for wiz in self:
            formulaires = wiz.authority_ids.filtered(lambda a: a.channel == "form")
            if not formulaires or len(wiz.email_ids) != 1:
                wiz.form_help = False
                continue
            blocs = []
            for autorite in formulaires:
                texte = wiz.email_ids._report_complaint_text(autorite, wiz.kind)
                blocs.append(Markup(
                    "<p><strong>%s</strong> : <a href=\"%s\" target=\"_blank\" "
                    "rel=\"noopener noreferrer\">%s</a></p>"
                    "<pre class=\"o_bf_email_report_text\" style=\"white-space:pre-wrap;"
                    "max-height:16rem;overflow:auto;\">%s</pre>"
                ) % (autorite.name, autorite.url, _("open the form"),
                     Markup(html.escape(texte, quote=False))))
            wiz.form_help = Markup("").join(blocs)

    def action_confirm(self):
        self.ensure_one()
        emails = self.email_ids.with_context(active_test=False).exists()
        if not emails:
            raise UserError(_("No email to report."))
        # 🔴 La garde est rejouée ICI, pas seulement à
        # l'ouverture (`action_report_spam`) et dans `mobile_report` : une
        # fenêtre du bureau restée ouverte pendant que le téléphone signale le
        # même courriel reposait TOUT en confirmant — une deuxième plainte en
        # brouillon sur la même tâche, un deuxième `bf.reported.phish` avec son
        # alerte. Le point d'action est le seul endroit que rien ne contourne,
        # et c'est aussi lui qui refuse une ligne sortie de la boîte entre
        # l'ouverture et le clic.
        refus = emails._report_refus()
        if refus:
            raise UserError(refus)
        emails.check_access("write")
        autorites = self.authority_ids & self.available_authority_ids
        if autorites and not self.complaints_enabled:
            autorites = autorites.browse()
        # Les pièces d'abord, le rangement ensuite : tout ce qui lit le
        # courriel (plainte, .eml, signalement) le lit avant qu'il ne parte.
        brouillons = self.env["mail.scheduled.message"]
        for autorite in autorites.filtered(lambda a: a.channel == "email"):
            brouillons |= emails._report_stage_complaint(autorite, self.kind)
        signalements = 0
        if self.kind == "phish":
            signalements = emails._report_to_awareness()
        regles = sans_dossier = sans_adresse = 0
        # Pas de blocage sur un hameçonnage : un exercice signalé enverrait
        # les exercices suivants dans Indésirables, et la sécurité, elle,
        # retire les copies.
        if self.block_sender and self.kind == "spam":
            regles, sans_dossier, sans_adresse = emails._report_block_senders()
        emails._report_mark(self.kind)
        morceaux = [_("%s email(s) moved to Junk.", len(emails))]
        if regles:
            morceaux.append(_("%s rule(s) created.", regles))
        if sans_dossier:
            morceaux.append(_(
                "%s address(es) without a rule: their account has no "
                "known Junk folder.", sans_dossier))
        if sans_adresse:
            # 🔴 Demandé et pas fait se DIT : un `From`
            # vide ou illisible n'a aucune adresse à bloquer, et le compte
            # rendu se taisait là où il parle pour le hameçonnage.
            morceaux.append(_(
                "%s email(s) without a readable sender address: no "
                "blocking rule possible.", sans_adresse))
        if self.block_sender and self.kind != "spam":
            # 🔴 Demandé et pas fait : le compte rendu se taisait, et
            # le client qui envoie `{kind:"phish", block_sender:true}` recevait
            # `ok:true` en croyant l'expéditeur bloqué. L'appli affiche ce
            # compte rendu tel quel : c'est ici que ça se dit.
            morceaux.append(_(
                "No blocking rule: the sender of a phishing email is not "
                "blocked (security removes the copies, and blocking would "
                "send the next exercises to Junk)."))
        if signalements:
            morceaux.append(_("%s phishing report(s).", signalements))
        if brouillons:
            morceaux.append(_(
                "%s complaint(s) saved as drafts: Drafts folder, \"Send "
                "now\" after review.", len(brouillons)))
        return {
            "type": "ir.actions.act_window_close",
            "infos": {
                "bf_email_reported": emails.ids,
                "message": " ".join(str(m) for m in morceaux),
            },
        }
