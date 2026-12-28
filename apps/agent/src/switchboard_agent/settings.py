"""Configuration, and the only reader of the environment and of dotenv files.

The Gemini key may sit in another project's file, under a prefixed name such as
``SOMETHING_GEMINI_API_KEY``. It is looked up by suffix and never printed.
"""

import os
from pathlib import Path

GEMINI = "https://generativelanguage.googleapis.com/v1beta/models"
AGENT_MODEL = "gemini-3.5-flash-lite"


def lookup(name: str, env_file: Path | None = None) -> str | None:
    """A variable from the environment, else from the file: exact name first, then suffix."""
    if value := os.environ.get(name):
        return value
    if env_file is None or not env_file.exists():
        return None
    values: dict[str, str] = {}
    for line in env_file.read_text(encoding="utf-8-sig").splitlines():
        key, equals, value = line.strip().removeprefix("export ").partition("=")
        if equals and not key.startswith("#") and value.strip():
            values[key.strip()] = value.strip().strip("'\"")
    if name in values:
        return values[name]
    return next((value for key, value in values.items() if key.endswith(f"_{name}")), None)


def require(name: str, env_file: Path | None = None) -> str:
    value = lookup(name, env_file)
    if value is None:
        raise SystemExit(f"{name} is not set, in the environment or in the --env-file")
    return value
