{
    "name": "Tailored courses",
    "version": "18.0.1.2.0",
    "category": "Website/eLearning",
    "summary": "One eLearning course per learner, composed from a lesson bank: only the "
               "lessons of the apps installed here, pre-ticked from the menus the learner sees "
               "or from what the learner does here",
    "description": """
Tailored courses
================

- a lesson bank holds the lessons a course is composed from, each with its text,
  its quiz and its certification questions, in French and in English; this
  module ships none: a bank comes from a data module (the Symbifox bank comes
  with the instances Symbifox hosts), or the lessons are written in the database;
- a tailored course names its learners and lists the lessons that fit this
  database: a lesson shows only when the modules it teaches are installed here;
- the lessons are pre-ticked from the menus the learners see, or from what the
  learners did here lately (for an administrator, who sees every menu), and the
  person who builds the course adjusts the choice;
- a choice of lessons is copied from one database and taken into a tailored
  course of another, where the learner follows the course;
- "Build the course" composes an eLearning course in the learners' language:
  one section per family, one lesson per choice with its quiz, and a
  certification that draws its questions from the lessons chosen;
- building again updates the course in place: a lesson taken away is archived,
  the progress of the learners stays, and a certification already attempted is
  left as it is;
- "Publish and enrol" shows the course to its learners only, without any email.
""",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",  # Business Source License 1.1, see LICENSE
    "depends": ["website_slides", "website_slides_survey"],
    "data": [
        "security/ir.model.access.csv",
        "security/tailored_security.xml",
        "views/tailored_course_views.xml",
        "views/tailored_bank_views.xml",
        "views/menus.xml",
    ],
    "installable": True,
    "application": False,
}
