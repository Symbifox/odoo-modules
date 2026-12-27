# Federation: instant ticket, helpdesk bridge (`bf_federation_incident_helpdesk`)

Installs itself wherever the instant ticket (`bf_federation_incident`) and
`helpdesk_mgmt` are both present. This is the **IT provider's** side: every
report a client sends becomes an ordinary helpdesk ticket.

* **One ticket per distinct error.** A report whose fingerprint matches a
  still-open ticket of the same client joins it, with a note and a count of
  reports, instead of opening another one. A closed ticket is not reopened.
* **The team is chosen per client**, on the peer (*When this client reports*).
  If automatic triage is on for that team, the ticket enters the queue as soon
  as it is created, like any other.
* **The contact is the person who reported**, found or created **within the
  client's own organisation only**. A client cannot attach its report, or our
  answers, to a person of another client.
* **The number and the stage go back** to the person who reported, a minute
  after the ticket opens and then at every stage change, in their language when
  it is installed here.
* **What the person writes afterwards** on their report arrives as a note on
  the ticket.
* An "Instant ticket" channel, and a *Reports* button on the ticket.

## License

Business Source License 1.1, see [LICENSE](LICENSE).
