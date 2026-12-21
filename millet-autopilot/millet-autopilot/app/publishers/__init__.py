from .email import EmailPublisher
from .linkedin import LinkedInPublisher
from .telegram import TelegramPublisher


def default_publishers() -> dict:
    return {p.channel: p for p in (TelegramPublisher(), LinkedInPublisher(), EmailPublisher())}
