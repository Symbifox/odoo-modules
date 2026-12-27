# BF Document Protection - Process map portal

The client portal of process maps (`bf_process_portal`, `/my/cartographies`)
hands out two kinds of files of a map, through the client's account or the
map's token:

- **the map as a PDF** (« PDF » button): it comes from
  `bf.process.exporter_pdf`, locked by `bf_document_protection_process`
  when the map's mandate is protected;
- **the files attached to its steps**
  (`/my/cartographies/<map>/etape/<step>/ressource/<resource>`): this bridge
  locks them the same way, by the profile of the « Process map » type.

A file that is not a PDF, or a PDF already locked, or signed over the whole
file, leaves as it is. A PDF that cannot be read or locked is not served
(403, the reason in plain text). A map without project, or of an open
mandate, serves its files as before.

## Not covered

- The `.bpmn` and `.drawio` buttons of the portal: not PDFs, unchanged.
- See the README of `bf_document_protection_process` for the rest.
