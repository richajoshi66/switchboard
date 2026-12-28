# canary-module: switchboard.core.db
# canary-rule: env-only-in-settings
from os import getenv

URL = getenv("URL")
