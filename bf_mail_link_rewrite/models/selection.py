# Plain strings: Odoo reflects selection labels in ir.model.fields.selection and
# translates them through the module's catalogue (a lazy string is refused).
REWRITE_SELECTION = [
    ("default", "Default"),
    ("always", "Track links"),
    ("never", "Never track links"),
]
