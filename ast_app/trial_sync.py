"""Central revision tracking for the isolated working-time trial."""
from datetime import date
import re
from uuid import uuid4

from .central_sync import CentralSyncError


def validate_row(row):
    if not isinstance(row, dict):
        raise CentralSyncError("Ungültige Buchung vom Server.")
    person, day, minutes, revision = (row.get(key) for key in ("person", "day", "minutes", "revision"))
    try:
        canonical_date = date.fromisoformat(day).isoformat()
    except (ValueError, TypeError):
        canonical_date = None
    if (not isinstance(person, str) or not re.fullmatch(r"TEST-[A-Z0-9]{1,19}", person)
            or canonical_date is None or day != canonical_date or not "2000-01-01" <= day <= "2199-12-31"
            or type(minutes) is not int or not 0 <= minutes <= 1440
            or type(revision) is not int or revision < 1):
        raise CentralSyncError("Ungültige Buchung vom Server.")
    return person, day, minutes, revision


class TrialState:
    def __init__(self):
        self.cursor = 0
        self.days = {}

    def apply_page(self, page):
        changes, more = page.get("changes"), page.get("more")
        if not isinstance(changes, list) or len(changes) > 100 or type(more) is not bool or (more and not changes):
            raise CentralSyncError("Ungültige Änderungsliste vom Server.")
        rows = []
        for index, row in enumerate(changes, 1):
            person, day, minutes, revision = validate_row(row)
            if self.cursor + index != revision:
                raise CentralSyncError("Im Änderungsprotokoll fehlt ein Eintrag.")
            rows.append((person, day, minutes, revision))
        for person, day, minutes, revision in rows:
            self.days[person, day] = (minutes, revision)
            self.cursor = revision
        return bool(rows), more

    @staticmethod
    def command(person, day, minutes, expected):
        return dict(person=person, day=day, minutes=minutes, expected_revision=expected,
                    operation=uuid4().hex)
