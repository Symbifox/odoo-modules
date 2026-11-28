{
    "name": "BF Task Deadline Kanban",
    "summary": "Drag a task to another date column of the kanban to move its deadline",
    "description": """
When the task kanban is grouped by deadline (day, week, month, quarter or
year), a card can be dragged to another column: the deadline moves to that
column and keeps its time of day. The next 14 days stay visible as columns
even when empty, so a task can be dropped on a free day.
""",
    # 18.0.1.0.0: first release.
    "version": "18.0.1.0.0",
    "category": "Project",
    "author": "Les services de consultation Blue Fox, Inc.",
    "website": "https://symbifox.com",
    "license": "LGPL-3",
    "depends": ["project"],
    "assets": {
        "web.assets_backend": [
            "bf_task_deadline_kanban/static/src/**/*",
        ],
    },
    "installable": True,
    "auto_install": False,
}
