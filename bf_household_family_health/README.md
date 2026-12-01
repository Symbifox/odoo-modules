# Household Family: Healthy Fox (`bf_household_family_health`)

Bridge between `bf_household_family` and `bf_health`. Installs by itself.
LGPL-3. Labels in English, French (Canada) in `i18n/fr_CA.po`.

- A person followed in Healthy Fox **is** a child of the household: created from Healthy Fox,
  the dependent creates the child; created for a child, it takes the child's first name,
  birth and second parent. Only the child's primary parent starts health tracking (they hold
  the records, as in Healthy Fox).
- The child's parents are the dependent's parents: naming, removing or swapping a parent in
  the family changes the holder and second parent in Healthy Fox, which rewrites the records'
  owner and detaches a parent who leaves.
- The birth Healthy Fox follows decides the move at 14: while health is followed, only Blue
  Fox corrects it, in the family as in Healthy Fox. The birth day stays free.
- At the move, the teen's account becomes the child's own account.
- **Emergency card**: when the person (or the child's parent) ticks the box, the card shows
  the name and dosage of active medications and the name of active or managed conditions.
  Nothing else leaves Healthy Fox. Healthy Fox has no allergy record: allergies are typed on
  the card.
- **Gen lock (18.0.1.1.0)**: that summary is computed as superuser, beyond any record rule. With
  this bridge installed, the whole card takes Healthy Fox's health scope (`_gen_scope`): Gen reads
  it only with the person's consent and during their own turn (`bf_claude_chat` 18.0.1.46.0 and
  later). The babysitter link and its wizard take the same scope: through the external API, Gen
  may only read them, so it can no longer publish the card to a public page. The babysitter's page
  and the person's own screen are unchanged. Gen conversations already linked to a card or a link
  become private when this bridge is installed or upgraded.
- **Gen lock without the bridge (18.0.1.2.0)**: the card, the link and its wizard now declare the
  health scope in `bf_household_family` itself (18.0.1.2.0), so the card stays closed to Gen even
  without this bridge; this bridge keeps the Healthy Fox summary, the catch-up of conversations,
  and refuses, **through the external API**, the family gestures that rewrite who holds a child's
  health records as superuser: `bf.household.child.write` on the first name or a parent,
  « Swap parents », removing a member, leaving the household, and scheduling a removal. They are
  refused before anything is written, with or without a turn token; on screen and on the phone
  nothing changes. Without Gen nothing is refused. With a consent and a token, Gen reads only the
  cards and records the person holds: their own card, and the card and records of a child whose
  records they hold (primary parent), never another member's card nor the second parent's view of
  a child.
- Outside a household (an account not in the household group), a dependent stays alone, as
  without this bridge.
- In Healthy Fox alone, the second parent is any other internal account of the health group. In a
  household, this bridge copies it to the child's second parent, and the family refuses a teen as a
  parent: the second parent is an adult member.
