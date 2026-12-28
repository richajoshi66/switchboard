# canary-module: switchboard.scheduling.booking
# canary-rule: appointments-one-writer
TABLE = "t"
SQL = f"DELETE FROM appointments USING {TABLE}"
