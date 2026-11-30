{
    "name": "Tasks linked to opportunities",
    "version": "18.0.1.0.0",
    "category": "Sales/CRM",
    "summary": "Link project tasks to CRM opportunities: Opportunity field on the task, "
               "Tasks button and next task deadline on the opportunity",
    "description": """
Tasks linked to opportunities
=============================

Installs itself when both CRM and Project are installed.

- an "Opportunity" field on every task, of any project, offering the
  opportunities of the task's customer when the task has one;
- choosing the opportunity copies its customer onto a task that has none;
- a task created with a customer whose company has exactly one open
  opportunity is linked to it on its own, whatever created it (screen,
  import, integration), when its project has no customer of its own
  (prospecting, onboarding, internal projects); with two open opportunities
  or more, nothing is guessed and the choice is left to the user;
- duplicating a task keeps its opportunity, and merging opportunities moves
  their tasks to the one that is kept;
- a "Tasks" button on the opportunity counts its open tasks and opens them,
  the opportunity filled in for a new task;
- the CRM kanban card shows the next deadline of an open task next to the
  activities, in red once it is past;
- a "No next action" filter finds the open opportunities with neither an
  activity nor an open task that has a deadline.
""",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "Other proprietary",  # Business Source License 1.1, see LICENSE
    "depends": ["crm", "project"],
    "data": [
        "views/crm_lead_views.xml",
        "views/project_task_views.xml",
    ],
    "installable": True,
    "application": False,
    "auto_install": True,
}
