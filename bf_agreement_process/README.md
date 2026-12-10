# Service agreements and process maps (`bf_agreement_process`)

A bridge between Service agreements and Process maps. It installs itself when
both are installed.

## What it adds

- **Processes covered** on the agreement: the client's process maps the
  mandate works on, offered from the client's own maps. It stays editable after
  the agreement is sent, since which processes a mandate touches is often
  learned during the mandate.
- An **Agreements** button on a process map, to see the mandates that cover it.
- **Process at risk** on a risk of the register, chosen among the processes the
  agreement covers. A process outside that list is refused.
- Who sees what: the process fields show to process map users only, the
  Agreements button to agreement users only. An agreement user without
  process maps still opens the agreement and its risks, and copies it: the
  copy starts without processes covered.

The other direction, from a step of the firm's own onboarding map to the
agreement, needs no code: add a resource to the step that points to the
agreement types.
