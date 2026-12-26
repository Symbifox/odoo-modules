# bf_cx_digest - daily digest section

Auto-installs when both `bf_cx` and `daily_todo_digest` are installed.
Adds a "Customer experience" section to the digest: items to call back
(detractors and dissatisfied CSAT), open complaints (with any overdue
acknowledgement flagged) and testimonial candidates. Stays silent when
there is nothing actionable.

## Languages (v18.0.1.2.0)

Labels and messages are written in English in the source; the French ships in `i18n/fr_CA.po`. Before this version they read in French for every user, including users set to English. The section follows the language of each digest recipient, like the digest itself.

## Follow-up in progress (v18.0.1.3.0)

A feedback whose follow-up is already under way ("Follow-up in progress") stays listed, after the "To call back" ones, but in blue and under its own label: red is kept for what nobody has picked up yet.
