# canary-module: switchboard.features.staff.service
# canary-rule: appointments-one-writer
SQL = """\n    UPDATE appointments SET status = 'confirmed'\n"""
