"""Bulk messaging for the Bale platform via the Safir bot API."""

from .core.campaign import Ledger, Message, Result, run_campaign
from .core.client import BaleClient, BaleError
from .core.config import ConfigError, Settings, load_settings
from .core.recipients import Recipient, load_recipients, normalise_phone

__all__ = [
    "BaleClient",
    "BaleError",
    "ConfigError",
    "Ledger",
    "Message",
    "Recipient",
    "Result",
    "Settings",
    "load_recipients",
    "load_settings",
    "normalise_phone",
    "run_campaign",
]
