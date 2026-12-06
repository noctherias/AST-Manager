"""Opt-in desktop synchronization for an authorized central workspace."""
import re
import sqlite3
from datetime import datetime

from PySide6.QtCore import QThread, QTimer, Signal
from PySide6.QtWidgets import QApplication, QFormLayout, QLineEdit, QMessageBox, QVBoxLayout, QWidget

from .central_sync import CentralSyncClient, CentralSyncConflict, CentralSyncError, CentralSyncSessionExpired
from .database import Database
from .secrets import protect_secret, unprotect_secret
from .shared_data import apply_remote, synchronize
from .widgets import button, label, line


class SharedDataJob(QThread):
    completed = Signal(object, object)
    failed = Signal(object)

    def __init__(self, owner, client, token, email="", password="", device_key="", initialize=False):
        super().__init__(owner)
        self.path = owner.db.path
        self.client, self.token = client, token
        self.email, self.password, self.initialize = email, password, initialize
        self.device_key = device_key

    def run(self):
        db = None
        updates = []
        try:
            if not self.token:
                self.token = self.client.login(self.email, self.password, device_key=self.device_key)
            db = Database(self.path)
            revision, pulled = synchronize(
                db, self.client, self.token, initialize=self.initialize,
                apply=lambda _db, *args: updates.append(args),
            )
            self.completed.emit((self.token, revision), updates[0] if pulled else None)
        except (ValueError, OSError, sqlite3.Error) as error:
            self.failed.emit(error)
        finally:
            self.password = ""
            if db is not None:
                db.close()


class SharedDataPage(QWidget):
    updated = Signal()
    presence = Signal(str)

    def __init__(self, db, enabled=True, *, legacy_running=lambda: False, editing_company=lambda: False):
        super().__init__()
        self.db = db
        self.legacy_running = legacy_running
        self.editing_company = editing_company
        self.stopped = False
        self.job = None
        self.token = None
        self.client = None
        self.timer = QTimer(self)
        self.timer.setInterval(3000)
        self.timer.timeout.connect(self.poll)

        layout = QVBoxLayout(self)
        description = label("Gemeinsamer Datenstand für Arbeitsplätze mit derselben Datenbankfreigabe. "
                            "Verbindet sich während dieser Programmsitzung automatisch. "
                            "Bewerbungsdateien und bereits exportierte Dateien bleiben am jeweiligen Speicherort.", "muted")
        description.setWordWrap(True)
        layout.addWidget(description)
        form = QFormLayout()
        settings = db.settings()
        self.address = line(settings.get("central_data_address", "https://sync-test.ast-elektro.ch"))
        self.email = line(settings.get("central_data_email", ""))
        self.password = line()
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.device_key = line(placeholder="Aus «PC freigeben» kopieren")
        self.device_key.setEchoMode(QLineEdit.EchoMode.Password)
        try:
            if settings.get("central_data_device_address") == self.address.text():
                self.device_key.setText(unprotect_secret(settings.get("central_data_device_key", "")))
        except (OSError, ValueError):
            pass
        self.address.textEdited.connect(self.device_key.clear)
        for title, field in (("HTTPS-Serveradresse", self.address), ("E-Mail", self.email),
                             ("Kennwort", self.password), ("Geräteschlüssel", self.device_key)):
            form.addRow(title, field)
        layout.addLayout(form)
        self.connect_button = button("Anmelden und automatisch abgleichen", lambda: self.connect_data(False), True)
        self.initialize_button = button("Hauptbestand einmalig bereitstellen", lambda: self.connect_data(True))
        self.disconnect_button = button("Abgleich anhalten", self.disconnect)
        for widget in (self.connect_button, self.initialize_button, self.disconnect_button):
            layout.addWidget(widget)
        self.status = label("Abgleich inaktiv", "muted")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        layout.addStretch()
        self.setEnabled(enabled)

    def connect_data(self, initialize):
        if self.job is not None:
            return
        try:
            client = CentralSyncClient(self.address.text())
            email, password = self.email.text().strip(), self.password.text()
            device_key = self.device_key.text().strip().lower()
            if device_key and not re.fullmatch(r"[a-f0-9]{64}", device_key):
                raise CentralSyncError("Bitte den vollständigen Geräteschlüssel kopieren.")
            if not email or not password:
                raise CentralSyncError("Bitte E-Mail und Kennwort eingeben.")
            if self.legacy_running() or self.db.settings().get("web_sync_enabled") == "1":
                raise CentralSyncError("Bitte zuerst die bisherige Web-Synchronisation ausschalten.")
        except (CentralSyncError, ValueError) as error:
            self.status.setText(str(error))
            return
        if initialize and QMessageBox.question(
            self, "Hauptbestand bestätigen",
            f"Alle gemeinsam genutzten Daten dieses PCs, einschliesslich Personal- und Lohndaten, "
            f"als Hauptbestand auf {self.address.text().strip()} übertragen?"
        ) != QMessageBox.StandardButton.Yes:
            return
        self.disconnect()
        self.client = client
        self.db.save_settings({"central_data_address": self.address.text(), "central_data_email": email})
        self.password.clear()
        self.status.setText("Verbindung wird geprüft …")
        self.start_job(email=email, password=password, device_key=device_key, initialize=initialize)

    def poll(self):
        if self.token and self.job is None and self.can_apply_remote():
            self.start_job()

    def can_apply_remote(self):
        return QApplication.activeModalWidget() is None and not self.editing_company()

    def start_job(self, **options):
        self.job = SharedDataJob(self, self.client, self.token, **options)
        self.address.setEnabled(False)
        self.device_key.setEnabled(False)
        self.connect_button.setEnabled(False)
        self.initialize_button.setEnabled(False)
        self.disconnect_button.setEnabled(False)
        self.job.completed.connect(self.completed)
        self.job.failed.connect(self.failed)
        self.job.finished.connect(self.finish)
        self.job.start()

    def completed(self, result, pending):
        if self.stopped:
            return
        token, revision = result
        self.token = token
        if self.job.device_key:
            try:
                protected = protect_secret(self.job.device_key)
                self.db.save_settings({"central_data_device_address": self.address.text().strip(),
                                       "central_data_device_key": protected})
            except OSError:
                pass
        if pending is not None:
            if not self.can_apply_remote():
                self.timer.start()
                return
            try:
                apply_remote(self.db, *pending)
            except CentralSyncConflict:
                self.timer.start()
                return
            except CentralSyncError as error:
                self.failed(error)
                return
            self.updated.emit()
        self.timer.start()
        time = datetime.now().strftime("%H:%M:%S")
        self.status.setText(f"Abgeglichen um {time} · Stand {revision}")
        self.presence.emit(f"SYNCHRONISIERT · {time}")

    def failed(self, error):
        if self.stopped:
            return
        self.status.setText(str(error))
        self.presence.emit("ABGLEICH UNTERBROCHEN")
        if isinstance(error, (CentralSyncSessionExpired, CentralSyncConflict)) or self.token is None:
            self.timer.stop()
            self.token = None

    def finish(self):
        self.job.deleteLater()
        self.job = None
        self.address.setEnabled(True)
        self.device_key.setEnabled(True)
        self.connect_button.setEnabled(True)
        self.initialize_button.setEnabled(True)
        self.disconnect_button.setEnabled(True)

    def disconnect(self):
        self.timer.stop()
        self.token = None
        self.status.setText("Abgleich inaktiv")
        self.presence.emit("LOKAL GESPEICHERT")

    def stop(self):
        self.stopped = True
        self.disconnect()
        if self.job is not None:
            self.job.completed.disconnect(self.completed)
            self.job.failed.disconnect(self.failed)
            self.job.wait()
