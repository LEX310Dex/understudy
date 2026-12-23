"""Hands out private copies of a golden company."""

from __future__ import annotations

from . import services
from .client import Client
from .judge import Facts, snapshot
from .office import OdooOffice
from .tools import Desk


class Room:
    """Copying is slow, so a copy is reused while that cannot affect the next job.

    An unchanged copy can always be reused. With `independent` jobs, which own separate records, a
    copy that holds only correct work can be reused too. Anything unexpected means a new copy.
    """

    def __init__(self, name: str, source: str = services.GOLDEN, independent: bool = False) -> None:
        self.name, self.source, self.independent = name, source, independent
        self.golden: Facts | None = None
        self.before: Facts | None = None  # the records when the current job started
        self._clean = False

    def fresh(self) -> Desk:
        if not self._clean:
            services.clone(self.name, self.source)
            facts = snapshot(Client(self.name))
            if self.golden not in (None, facts):
                raise RuntimeError("a fresh copy differs from the golden company")
            self.golden = self.before = facts
            self._clean = True
        return Desk(OdooOffice(self.name))

    def facts(self) -> Facts:
        """The records as they are now. Also notices whether this copy can be reused."""
        self._clean = False  # stays false if the snapshot fails
        facts = snapshot(Client(self.name))
        self._clean = facts == self.before
        return facts

    def accept(self, facts: Facts) -> None:
        """Called when a job was done correctly and `facts` are the records it left."""
        if self.independent:
            self.before, self._clean = facts, True

    def close(self) -> None:
        services.drop(self.name)
