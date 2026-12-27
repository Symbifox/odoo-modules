# Employee experience: portal (`bf_employee_experience_portal`)

`bf_employee_experience` serves the administration of employee benefits. This
bridge gives each person their own view, at `/my/benefits`: it is what keeps the
module alive all year rather than only at the annual review.

## What the person sees

* their open entitlements;
* the rest of the catalogue, with the rule that would entitle them to it;
* their requests and their state, with the reason for a refusal;
* what they have used, including what they declared and is awaiting
  confirmation;
* their personal statement as a PDF, the same one the base module prints.

## What the person can do

* request a benefit that requires approval, when they are entitled to it;
* declare the use of a benefit that does not, when they are entitled to it. The
  line arrives as a draft, and the administration confirms it.

## Isolation

⚠️ One more door onto sensitive data: the usage register can touch on health.
The controller reads as superuser, but every query is bounded to the employee
record of the logged-in user, and the templates only receive whitelisted
dictionaries, never a record. On write, only the benefit, the date, the
quantity, the amount and the text come from the form; the person, the source and
the state are forced server-side. A benefit id outside the person's entitlements
is refused as if it did not exist.

## Requirements

`bf_employee_experience`, `portal`.

## Languages

The source strings are French: the portal reads in French as shipped.

## Licence

Business Source License 1.1, see `LICENSE`.
