# canary-module: switchboard.scheduling.booking
# canary-rule: env-only-in-settings
from pydantic_settings import BaseSettings


class Mine(BaseSettings):
    url: str
