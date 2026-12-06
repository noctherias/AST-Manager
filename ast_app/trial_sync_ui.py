"""Exercise the central API with synthetic time entries and no local writes."""
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QFormLayout, QLineEdit, QVBoxLayout, QWidget

from .central_sync import CentralSyncClient, CentralSyncConflict, CentralSyncSessionExpired
from .trial_sync import TrialState, validate_row
from .update_ui import Job
from .widgets import Table, button, combo, day, day_value, label, line, numeric


class TrialSyncPage(QWidget):
    def __init__(self, db):
        super().__init__()
        self.db = db
        self.state = TrialState()
        self.client = self.token = self.job = self.pending = None
        self.ready = self.dirty = self.conflict = False
        self.expected = 0
        self.delay = 1000
        self.timer = QTimer(self, singleShot=True)
        self.timer.timeout.connect(self.poll)
        layout = QVBoxLayout(self)
        intro = label("Automatischer Abgleich für fiktive Arbeitstage. "
                      "Öffne den Test auf zwei PCs und buche für dieselbe TEST-Person.", "muted")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        connection = QFormLayout()
        self.url = line(db.settings().get("central_sync_url") or "https://manager.ast-elektro.ch")
        self.email = line()
        self.password = line()
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        connection.addRow("Testserver", self.url)
        connection.addRow("E-Mail", self.email)
        connection.addRow("Kennwort", self.password)
        layout.addLayout(connection)
        self.connect_button = button("Am Testserver anmelden", self.connect_trial)
        layout.addWidget(self.connect_button)
        self.status = label("Noch nicht verbunden.", "muted")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        form = QFormLayout()
        self.person = combo([(f"Testperson {n}", f"TEST-{n:03}") for n in range(1, 4)])
        self.date = day()
        self.minutes = numeric(510, " min", integer=True)
        self.minutes.setRange(0, 1440)
        form.addRow("Testperson", self.person)
        form.addRow("Arbeitstag", self.date)
        form.addRow("Arbeitsminuten", self.minutes)
        layout.addLayout(form)
        self.save_button = button("Testbuchung speichern", self.save, True)
        self.reset_button = button("Aktuellen Stand für diesen Tag übernehmen", self.select_day)
        layout.addWidget(self.save_button)
        layout.addWidget(self.reset_button)
        self.table = Table(["Testperson", "Arbeitstag", "Arbeitsminuten"])
        layout.addWidget(self.table, 1)
        self.person.currentIndexChanged.connect(self.select_day)
        self.date.dateChanged.connect(self.select_day)
        self.minutes.valueChanged.connect(self.edited)
        self.minutes.lineEdit().textEdited.connect(self.edited)
        self.select_day()

    def current_key(self):
        return self.person.currentData(), day_value(self.date)

    def controls(self):
        locked = self.pending is not None
        self.connect_button.setEnabled(self.job is None and self.token is None)
        self.url.setEnabled(self.job is None and self.token is None and not locked)
        self.email.setEnabled(self.job is None and self.token is None and not locked)
        self.password.setEnabled(self.job is None and self.token is None)
        self.save_button.setEnabled(self.ready and self.job is None and not self.conflict)
        self.save_button.setText("Testbuchung erneut senden" if locked else "Testbuchung speichern")
        for control in (self.person, self.date, self.minutes, self.reset_button):
            control.setEnabled(not locked)

    def select_day(self):
        self.dirty = self.conflict = False
        self.load_day()
        self.controls()

    def load_day(self):
        minutes, self.expected = self.state.days.get(self.current_key(), (510, 0))
        self.minutes.blockSignals(True)
        self.minutes.setValue(minutes)
        self.minutes.blockSignals(False)

    def edited(self):
        self.dirty = True

    def start_job(self, operation, callback, failure=None):
        job = self.job = Job(self)
        job.success.connect(lambda value: self.complete(callback, value))
        job.failure.connect(lambda message: self.complete(failure or self.failed, message))
        self.controls()
        job.run(operation)

    def complete(self, callback, value):
        self.job.deleteLater()
        self.job = None
        callback(value)
        self.controls()

    def connect_trial(self):
        try:
            client = CentralSyncClient(self.url.text())
            email, password = self.email.text().strip(), self.password.text()
            if not email or not password:
                raise ValueError("Bitte E-Mail und Kennwort eingeben.")
        except ValueError as error:
            self.status.setText(str(error))
            return
        self.password.clear()
        if self.client and client.endpoint != self.client.endpoint:
            self.state = TrialState()
            self.table.populate([])
            self.select_day()
        self.client = client
        self.status.setText("Anmeldung läuft …")
        self.start_job(lambda: client.login(email, password), self.connected)

    def connected(self, token):
        self.token = token
        self.delay = 1000
        self.timer.start(0)

    def poll(self):
        if not self.token or self.job is not None:
            return
        client, token, cursor = self.client, self.token, self.state.cursor

        def fetch():
            try:
                return client.trial_changes(token, cursor)
            except CentralSyncSessionExpired:
                return None

        self.start_job(fetch, self.received)

    def received(self, page):
        if page is None:
            self.token, self.ready = None, False
            self.status.setText("Sitzung abgelaufen. Bitte erneut anmelden.")
            return
        try:
            changed, more = self.state.apply_page(page)
        except ValueError as error:
            self.failed(str(error))
            return
        if changed:
            rows = [[person, date, minutes] for (person, date), (minutes, _) in sorted(self.state.days.items())]
            scroll = self.table.verticalScrollBar().value()
            self.table.populate(rows)
            self.table.verticalScrollBar().setValue(scroll)
        if changed and not self.dirty and not self.pending:
            self.load_day()
        self.ready = not more
        self.delay = 1000
        if not self.conflict:
            suffix = " · offene Buchung kann erneut gesendet werden" if self.pending else ""
            self.status.setText(f"Verbunden · Änderungsstand {self.state.cursor}{suffix}")
        self.timer.start(0 if more else self.delay)

    def failed(self, message):
        self.ready = False
        self.status.setText(message)
        if self.token:
            self.delay = min(self.delay * 2, 30000)
            self.timer.start(self.delay)

    def save(self):
        if not self.ready or self.job is not None or self.conflict:
            return
        if self.pending is None:
            self.pending = self.state.command(*self.current_key(), self.minutes.value(), self.expected)
        command, client, token = self.pending, self.client, self.token
        self.timer.stop()
        self.status.setText("Testbuchung wird zentral gespeichert …")

        def send():
            try:
                row = validate_row(client.trial_save(token, command))
                if row[:3] != (command["person"], command["day"], command["minutes"]):
                    raise ValueError("Der Server hat eine andere Buchung bestätigt.")
                return "saved"
            except CentralSyncConflict:
                return "conflict"
            except CentralSyncSessionExpired:
                return "expired"

        self.start_job(send, self.saved)

    def saved(self, result):
        self.ready = False
        if result == "expired":
            self.received(None)
            return
        self.pending = None
        self.conflict = result == "conflict"
        self.dirty = self.conflict
        self.status.setText("Der Tag wurde inzwischen geändert. Übernimm zuerst den aktuellen Stand."
                            if self.conflict else "Testbuchung zentral gespeichert.")
        self.timer.start(0)
