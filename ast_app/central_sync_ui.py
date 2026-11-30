"""Local settings and connection diagnostics for the new central service."""
from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import QFormLayout, QLineEdit, QVBoxLayout, QWidget

from .central_sync import CentralSyncClient, CentralSyncError
from .widgets import button, label, line


class ConnectionCheck(QThread):
    result = Signal(str)

    def __init__(self, client, email, password, parent):
        super().__init__(parent)
        self.client, self.email, self.password = client, email, password

    def run(self):
        try:
            status = self.client.check_connection(self.email, self.password)
            message = ("Server initialisiert." if status["initialized"]
                       else "Der Server wartet auf Initialisierung.")
            self.result.emit("Anmeldung erfolgreich. " + message)
        except CentralSyncError as error:
            self.result.emit(str(error))
        finally:
            self.password = ""


class CentralSyncSettings(QWidget):
    def __init__(self, db):
        super().__init__()
        self.db, self.job = db, None
        layout = QVBoxLayout(self)
        explanation = label("Verbindung zum separaten Infomaniak-Dienst prüfen. "
                            "Dieser Test überträgt keine Verwaltungsdaten.", "muted")
        explanation.setWordWrap(True)
        layout.addWidget(explanation)
        form = QFormLayout()
        self.address = line(db.settings().get("central_sync_url", ""), "https://verwaltung.ast-elektro.ch")
        self.email = line()
        self.password = line()
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow("HTTPS-Serveradresse", self.address)
        form.addRow("E-Mail", self.email)
        form.addRow("Kennwort", self.password)
        layout.addLayout(form)
        self.check_button = button("Verbindung und Anmeldung prüfen", self.check, True)
        layout.addWidget(self.check_button)
        self.status = label("", "muted")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        layout.addStretch()

    def check(self):
        try:
            client = CentralSyncClient(self.address.text())
            if not self.email.text().strip() or not self.password.text():
                raise CentralSyncError("Bitte E-Mail und Kennwort eingeben.")
            self.db.save_settings({"central_sync_url": self.address.text().strip()})
        except (ValueError, OSError) as error:
            self.status.setText(str(error))
            return
        self.job = ConnectionCheck(client, self.email.text().strip(), self.password.text(), self)
        self.password.clear()
        self.check_button.setEnabled(False)
        self.status.setText("Verbindung wird geprüft …")
        self.job.result.connect(self.status.setText)
        self.job.finished.connect(self.finish)
        self.job.start()

    def finish(self):
        self.job.deleteLater()
        self.job = None
        self.check_button.setEnabled(True)

    def stop(self):
        if self.job is not None:
            self.job.wait()
