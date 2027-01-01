"""Hold the fictional books on one day.

A goal counts the payments left until its date, so its figures change every month. The questions
and tests that quote figures were written for this day. Kosh itself always uses the real date:
nothing here can be reached from the application.

The clock is moved back by whole days, for dates and timestamps alike, so nothing just saved
seems to come from the future. What the hosted account allows is always counted in real time.
"""

import importlib
import pkgutil
from collections.abc import Callable
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import kosh

DAY = date(2026, 12, 27)
REAL = {f"kosh.{name}" for name in ("iq_quota", "model_gateway", "provider_config", "standing")}


def hold(day: date = DAY) -> Callable[[], None]:
    """Move Kosh's clock to this day in the current process. Call the result to undo it."""
    behind = datetime.now(ZoneInfo("Asia/Kolkata")).date() - day

    class Kind(type):
        def __instancecheck__(cls, value: object) -> bool:
            return isinstance(value, datetime)

    class Held(datetime, metaclass=Kind):
        @classmethod
        def now(cls, tz=None):
            return datetime.now(tz) - timedelta(days=behind.days)

    changed = []
    for found in pkgutil.walk_packages(kosh.__path__, "kosh."):
        if found.name in REAL or found.name.endswith("__main__"):
            continue
        module = importlib.import_module(found.name)
        if vars(module).get("datetime") is datetime:
            module.datetime = Held
            changed.append(module)

    def undo() -> None:
        for module in changed:
            module.datetime = datetime

    return undo
