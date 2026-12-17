import base64
import csv
import io

from odoo import _, fields, models
from odoo.exceptions import UserError

from ..models.bf_photo_contribution import PLATFORMS, STATE_RANK, clean_filename

MAX_CSV_BYTES = 2 * 1024 * 1024
MAX_ROWS = 2000

# Header names recognised in a batch CSV (lower case). The recipe writes
# File, Location, Alt text, Keywords.
COLUMNS = {
    "filename": ("file", "filename", "file name", "fichier"),
    "location": ("location", "place", "lieu"),
    "alt_text": ("alt text", "alt", "alt-text", "texte alternatif", "description"),
    "keywords": ("keywords", "tags", "mots-clés", "mots-cles"),
}


class BfPhotoContributionImport(models.TransientModel):
    _name = "bf.photo.contribution.import"
    _description = "Import a batch of photo contributions"

    platform = fields.Selection(PLATFORMS, required=True, default="pexels")
    batch = fields.Char(help="Name of the batch, e.g. 2026-12-03 - UPLOADED.")
    folder = fields.Char(
        string="Folder in Nextcloud",
        help="Folder of the batch in your Nextcloud files, e.g. /Documents/Pexels/2026-12-03 - UPLOADED. "
             "Each file is linked there, never copied.")
    date_submitted = fields.Date(string="Sent on", default=fields.Date.context_today, required=True)
    state = fields.Selection(
        [("prepared", "Prepared"), ("submitted", "Submitted"), ("published", "Published")],
        required=True, default="submitted")
    csv_file = fields.Binary(string="Alt text CSV", attachment=False)
    csv_filename = fields.Char()
    filenames = fields.Text(
        string="Files of the batch",
        help="One file name per line. When given, this list is the batch: the CSV only adds "
             "the alt text of these files. Without it, every line of the CSV is imported.")

    def _read_csv(self):
        if not self.csv_file:
            return []
        raw = base64.b64decode(self.csv_file)
        if len(raw) > MAX_CSV_BYTES:
            raise UserError(_("The CSV is larger than 2 MB."))
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError as e:
            raise UserError(_("The CSV must be in UTF-8.")) from e
        reader = csv.reader(io.StringIO(text))
        header = next(reader, None)
        if not header:
            return []
        index = {}
        for i, title in enumerate(header):
            key = (title or "").strip().lower()
            for field_name, names in COLUMNS.items():
                if key in names and field_name not in index:
                    index[field_name] = i
        if "filename" not in index:
            raise UserError(_("The CSV has no File column. Columns found: %s", ", ".join(header)))
        rows = []
        for line_no, row in enumerate(reader, start=2):
            if not any(cell.strip() for cell in row):
                continue
            values = {f: (row[i].strip() if i < len(row) else "") for f, i in index.items()}
            name = clean_filename(values["filename"])
            if not name:
                raise UserError(_("Line %(line)s: %(name)r is not a file name.",
                                  line=line_no, name=values["filename"]))
            values["filename"] = name
            rows.append(values)
            if len(rows) > MAX_ROWS:
                raise UserError(_("More than %s lines: import the batch in several parts.", MAX_ROWS))
        return rows

    def _read_list(self):
        rows = []
        for line in (self.filenames or "").splitlines():
            if not line.strip():
                continue
            name = clean_filename(line)
            if not name:
                raise UserError(_("%r is not a file name.", line.strip()))
            rows.append({"filename": name})
        return rows

    def action_import(self):
        self.ensure_one()
        from_csv = self._read_csv()
        listed = self._read_list()
        if listed:
            # The list is the batch: a CSV often describes more photos than were sent.
            by_name = {r["filename"]: r for r in from_csv}
            rows, seen = [], set()
            for r in listed:
                if r["filename"] not in seen:
                    seen.add(r["filename"])
                    rows.append(by_name.get(r["filename"], r))
        else:
            rows = from_csv
        if not rows:
            raise UserError(_("Nothing to import: add the CSV of the batch or a list of files."))
        folder = (self.folder or "").strip().rstrip("/")
        if folder and not folder.startswith("/"):
            folder = "/" + folder
        Contribution = self.env["bf.photo.contribution"]
        touched = Contribution
        # A retouched copy may carry another name than the original (PXL_1.heic sent as
        # PXL_1.jpg, or <stem>__<id>.jpg): a row not found by file name is found by the
        # name of the file in Nextcloud, when exactly one entry has it. Compared exactly
        # in Python: a LIKE pattern would read the "_" of camera names as a wildcard.
        by_copy = {}
        for rec in Contribution.with_context(active_test=False).search([
                ("user_id", "=", self.env.uid), ("platform", "=", self.platform), ("nc_path", "!=", False)]):
            by_copy.setdefault(rec.nc_path.rsplit("/", 1)[-1], []).append(rec)
        ambiguous = []
        for row in rows:
            vals = {
                "batch": self.batch or False,
                "nc_path": f"{folder}/{row['filename']}" if folder else False,
                "date_submitted": self.date_submitted,
            }
            for f in ("alt_text", "keywords", "location"):
                if row.get(f):
                    vals[f] = row[f]
            existing = Contribution.with_context(active_test=False).search([
                ("user_id", "=", self.env.uid),
                ("platform", "=", self.platform),
                ("filename", "=", row["filename"]),
            ])
            copies = by_copy.get(row["filename"], [])
            if len(existing) > 1:
                # 18.0.11.0.0: two photos may share a name. The one copied under this name in the
                # batch's folder is the one, when the folder says it; otherwise nothing is guessed.
                wanted = f"{folder}/{row['filename']}" if folder else None
                in_folder = existing.filtered(lambda r, wanted=wanted: wanted and r.nc_path == wanted)
                existing = in_folder if len(in_folder) == 1 else (
                    copies[0] if len(copies) == 1 and copies[0] in existing else Contribution)
                if not existing:
                    ambiguous.append(row["filename"])
                    continue
            if not existing and len(copies) == 1:
                existing = copies[0]
            if existing:
                touched |= existing
                if existing.state not in STATE_RANK:
                    continue  # declined or withdrawn: left alone
                # Never undo what the person recorded: anything already filled in
                # stays, and the state never moves backwards.
                for f in ("batch", "nc_path", "date_submitted", "alt_text", "keywords", "location"):
                    if existing[f]:
                        vals.pop(f, None)
                if STATE_RANK[self.state] > STATE_RANK[existing.state]:
                    vals["state"] = self.state
                    # moving forward: the date is the batch's, not the day it was prepared
                    vals["date_submitted"] = self.date_submitted
                existing.write({k: v for k, v in vals.items() if v})
            else:
                vals.update(filename=row["filename"], platform=self.platform, state=self.state)
                touched |= Contribution.create(vals)
        if ambiguous:
            raise UserError(_(
                "Several of your photos are named %(names)s: give the batch's folder, so that the "
                "import knows which one was sent. Nothing was imported.", names=", ".join(sorted(ambiguous))))
        return {
            "type": "ir.actions.act_window",
            "name": _("Imported contributions"),
            "res_model": "bf.photo.contribution",
            "view_mode": "list,form",
            "domain": [("id", "in", touched.ids)],
            "context": {"active_test": False},
        }
