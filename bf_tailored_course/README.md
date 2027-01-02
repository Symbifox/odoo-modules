# Tailored courses (`bf_tailored_course`)

One eLearning course per learner, composed from a lesson bank: only the lessons of the apps
installed on this database, pre-ticked from the menus the learner sees or from what the learner
does here.

## Features

- **A lesson bank** (**eLearning › Configuration › Lesson bank**) holds the lessons a course is
  composed from. Each lesson carries its text, its quiz and its certification questions, in
  French and in English. This module ships no lesson: the Symbifox bank (the basics of the
  interface, one video lesson per Symbifox module, one lesson per task of the user guide,
  a recap of what the learner can now do with each app, written lessons for the apps without a
  video) comes with the instances Symbifox hosts, in a data module of its own. Elsewhere, a
  manager writes the lessons, or a data module loads a bank.
- **A tailored course** (**eLearning › Courses › Tailored courses**) names its learners and
  lists the lessons that fit this database: a lesson shows only when the modules it teaches
  are installed here.
- **Pre-ticked from the menus**: a lesson is ticked when at least one learner sees a menu that
  leads to what it teaches. A written lesson steps back when its chapter has a video lesson.
  A task lesson does not: it teaches one gesture the video only shows in passing. The recap of
  an app comes with the lessons of that app, never alone, and asks no question. A new course
  wears the colours of Symbifox instead of the mauve of Odoo. The person who builds the course
  then ticks and unticks freely.
- **Or pre-ticked from what the learners do**: an administrator sees every menu, so the menus
  tick nearly every lesson. With **Pre-tick from › What they do here**, a lesson is ticked when
  a learner left a trace, over the last 180 days by default, in the records its menus open: a
  message they wrote on one, a record they created, or a record they changed, within that
  period. The root menu of an app stands for the lists under it, of the models the app itself
  defines (the contacts under the CRM menu say nothing of the CRM). The basics stay ticked, and
  a lesson that cannot be measured follows the menus: one whose menus open no list of records
  that keeps who made them (a report, a wizard, a screen of its own), or none the person who
  builds the course may read. The **Use** column shows what was found for each lesson.
- **A choice measured elsewhere**: the learner often works in one database and follows the
  course in another one, where the courses live. The **Share the choice** tab gives the keys
  of the lessons ticked, to copy; in the other database, **Take a choice** pastes them into a
  tailored course: exactly those lessons are ticked, the others unticked, and a lesson not
  offered there is left out and named.
- **Build the course** composes an eLearning course in the language chosen: one section per
  family, one lesson per choice with its video, its subtitles, its exercise and its quiz, and
  a certification that draws its questions from the lessons chosen (between 10 and 20
  questions, every section represented, pass mark 80 %, answers hidden, no limit of attempts).
- **Build again** updates the course in place after the choice or the bank changed. A lesson
  taken away is archived, not deleted: what the learners did stays, and the lesson comes back
  with its progress if it is ticked again. A lesson someone added to the course by hand is
  left alone. A certification a learner has started or finished is left as it is; opening it
  without answering, or trying it as its responsible, does not freeze it.
- **Publish and enrol** shows the course to its learners only. No email is sent, neither to
  the learners nor to the responsible: the course appears in their courses.
- **Your own lessons**: a manager writes lessons in the bank, or duplicates a Symbifox lesson
  to adapt it. A lesson of the Symbifox bank itself is rewritten whenever the bank changes it.

## How the bank is loaded

A data module ships a JSON file and calls `bf.tailored.lesson._load_bank_file` with its path
from a `<function>` of its data, so the bank is loaded at each of its installs and upgrades.
A lesson that did not change is left alone; a lesson the bank no longer carries is archived, since courses already built
still point to it, and comes back with the bank. A lesson a manager archived by hand stays
archived. A lesson written here that holds a key of the bank is skipped, with a warning in
the log.

Videos are not stored in the database. A lesson names a file, played from the address held
by the system parameter `bf_tailored_course.media_base_url` (by default
`https://symbifox.com/videos/`). Subtitles are copied into the database as public
attachments: a browser refuses a subtitle track read from another site.

## Security

- eLearning **officers** create tailored courses and read the bank; **managers** write the
  bank. An officer works on the tailored courses they created or are responsible for, a
  manager on all of them.
- Building and publishing check the right to write the tailored course, then run as the
  system: an officer publishes lessons only in the courses they are responsible for and
  cannot create a survey, while a tailored course is built for someone else by design.
- The course and the certification survey of a tailored course are set by the build alone: a
  value sent from outside is refused, whether in the values, in the context or in a personal
  default, and the build and the publication write only in the course and the survey the
  tailored course created itself. The form says who asked for the last build.
- Pre-ticking from what the learners do runs with the rights of the person who builds the
  course: a model they may not read answers "Cannot tell", and only the records they may read
  are searched, so the **Use** column shows them nothing they could not find by searching
  themselves; "Not used" then means "nothing among the records you may read". An
  administrator of the settings, who may give themselves any right, searches every record: a
  rule that keeps a mailbox to its owner would otherwise hide the learner's own use. A course
  pre-ticked from the menus measures nothing.
- The text of a lesson is sanitised again when the course is composed.
- A tailored course is shown to its attendees only (`Course Attendees`, on invitation). Odoo
  enrols the responsible of a course in it.
- In a database where every internal user is an eLearning manager (Odoo's default for new
  users), every internal user can compose a tailored course and enrol colleagues in it.

## What it does not do

- A learner taken away from a tailored course stays enrolled in the course already published:
  remove the attendee in the course itself.
- The text of a lesson edited by hand in the built course is rewritten only when its lesson of
  the bank changes; its title follows the bank at each build. The settings of the course and of
  the certification (visibility, attempts, email on success) are set once, then left alone.
- The module does not send any email, neither on publication nor on completion nor on success,
  and the course gives no karma: a rank reached would send Odoo's own "new rank" email. To send
  the certificate by email, set a template on the certification survey.
- Where Odoo's skills app is installed, enrolling a learner logs a note on their employee
  record: that is Odoo's trace, the module adds none.
- A bank lesson a course holds cannot be deleted: archive it.
- What a learner does is read from the traces Odoo keeps: who created a record, who changed
  it last, who wrote a message. A change the learner made, then overwritten by someone else's,
  leaves no trace of the learner, and a screen only looked at leaves none either: the builder adds what the learner
  is about to use. A job that runs under the learner's account (a mailbox synchronised in their
  name, for instance) counts as their use; a message posted by the system in their name does
  not.
- The exercises of the module lessons were written as read-only steps: they ask the learner
  to open a screen and look, never to change a record.
