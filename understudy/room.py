"""Hands out company copies identical to the golden one."""

from __future__ import annotations

from . import services
from .client import Client
from .judge import Facts, snapshot
from .tools import Desk


class Room:
    """Every job starts from the same company. Copying is slow, so an unchanged copy is reused."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.golden: Facts | None = None
        self._clean = False

    def fresh(self) -> Desk:
        if not self._clean:
            services.clone(self.name)
            facts = snapshot(Client(self.name))
            if self.golden not in (None, facts):
                raise RuntimeError("a fresh copy differs from the golden company")
            self.golden, self._clean = facts, True
        return Desk(self.name)

    def facts(self) -> Facts:
        """The records as they are now. Also notices whether this copy can be reused."""
        self._clean = False  # stays false if the snapshot fails
        facts = snapshot(Client(self.name))
        self._clean = facts == self.golden
        return facts

    def close(self) -> None:
        services.drop(self.name)
