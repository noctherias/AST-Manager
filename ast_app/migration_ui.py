"""Local migration preparation. This screen has no network or write-back path."""
from pprint import pformat

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFileDialog, QHBoxLayout, QLabel, QMessageBox,
    QListWidget, QListWidgetItem, QPlainTextEdit, QTabWidget, QVBoxLayout, QWidget,
)

from .migration_review import build_candidate, can_adopt, compare, export_backup, read_backup, save_candidate
from .widgets import button, guarded


TITLES = dict(customers="Kunden", employees="Mitarbeiter", periods="Arbeitsperioden",
              entries="Stunden- und Ferienbuchungen", time_records="Arbeitstage",
              invoices="Rechnungen", payments="Zahlungen", salaries="Lohnausweise",
              payroll_records="Monatslöhne", employment_references="Zeugnisse",
              applicants="Bewerbungen", applicant_files="Dokumentreferenzen",
              settings="Gemeinsame Einstellungen")


class ReadBackups(QThread):
    loaded = Signal(object)
    failed = Signal(str)

    def __init__(self, paths, scratch, parent):
        super().__init__(parent)
        self.paths, self.scratch = paths, scratch

    def run(self):
        try:
            self.loaded.emit([read_backup(path, self.scratch) for path in self.paths])
        except Exception as exc:
            self.failed.emit(str(exc))


class MigrationReviewDialog(QDialog):
    def __init__(self, parent, db):
        super().__init__(parent)
        self.db, self.sources, self.job = db, [], None
        self.setWindowTitle("Erstmigration vorbereiten")
        self.resize(940, 650)
        layout = QVBoxLayout(self)
        hint = QLabel("Erstelle auf jedem Arbeitsplatz eine Sicherung. Lade die Sicherungen "
                      "hier zur Prüfung und wähle den Hauptbestand ausdrücklich aus. "
                      "Der Vorschauentwurf wird als separate Datei gespeichert.")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        actions = QHBoxLayout()
        actions.addWidget(button("Lokalen Stand als Sicherung speichern", self.backup))
        self.load_button = button("Sicherungen zur Prüfung öffnen", self.load, True)
        actions.addWidget(self.load_button)
        actions.addStretch()
        layout.addLayout(actions)
        self.main_source = QComboBox()
        self.main_source.setAccessibleName("Hauptbestand wählen")
        layout.addWidget(self.main_source)
        tabs = QTabWidget()
        self.overview = QPlainTextEdit(readOnly=True)
        self.differences = QPlainTextEdit(readOnly=True)
        tabs.addTab(self.overview, "Datenbestände")
        tabs.addTab(self.differences, "Abweichungen")
        selection = QWidget()
        review = QVBoxLayout(selection)
        review.addWidget(QLabel("Markiere nur die Änderungen, die du geprüft hast. "
                                "Mehrdeutige Buchungen bleiben im Hauptbestand."))
        self.adoptions = QListWidget()
        self.adoptions.setAccessibleName("Geprüfte Änderungen auswählen")
        review.addWidget(self.adoptions, 1)
        review.addWidget(button("Vorschau des zusammengeführten Bestands", self.preview_candidate))
        tabs.addTab(selection, "Übernahme auswählen")
        layout.addWidget(tabs, 1)
        layout.addWidget(button("Prüfung schliessen", self.reject))
        self.main_source.currentIndexChanged.connect(self.show_comparison)
        self.show_sources([])

    @guarded
    def backup(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "AST-Sicherung speichern", "AST-Migrationssicherung.sqlite3",
            "AST-Sicherung (*.sqlite3)",
        )
        if path:
            export_backup(self.db, path)
            QMessageBox.information(self, "Sicherung erstellt",
                                    "Die Sicherung enthält vertrauliche Daten. Bewahre sie geschützt auf.")

    def load(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self, "AST-Sicherungen wählen", "", "AST-Sicherung (*.sqlite3 *.db)"
        )
        if paths:
            self.load_button.setEnabled(False)
            self.main_source.setEnabled(False)
            self.job = ReadBackups(paths, self.db.path.parent, self)
            self.job.loaded.connect(self.show_sources)
            self.job.failed.connect(self.show_error)
            self.job.finished.connect(self.finish_load)
            self.job.start()

    def show_error(self, message):
        QMessageBox.warning(self, "Sicherung konnte nicht gelesen werden", message)

    def finish_load(self):
        self.job.deleteLater()
        self.job = None
        self.load_button.setEnabled(True)
        self.main_source.setEnabled(True)

    def reject(self):
        if self.job is None:
            super().reject()

    def show_sources(self, sources):
        self.sources = sources
        self.main_source.blockSignals(True)
        self.main_source.clear()
        self.main_source.addItem("Hauptbestand wählen …")
        sections = []
        for index, source in enumerate(sources, 1):
            name = f"{index}. {source.name}"
            self.main_source.addItem(name)
            counts = [f"{TITLES[table]}: {len(rows)}" for table, rows in source.tables.items()]
            people = [f"{row['code']} · {row['first_name']} {row['last_name']}"
                      for row in source.tables["employees"]]
            audit = source.last_audit_at or "kein Eintrag"
            sections.append("\n".join([name, f"Schema {source.schema} · Letzter Protokolleintrag: {audit}",
                                       *counts, "", *people]))
        self.main_source.blockSignals(False)
        self.overview.setPlainText("\n\n".join(sections) or "Noch keine Sicherungen geladen.")
        self.show_comparison()

    def show_comparison(self):
        self.adoptions.clear()
        choice = self.main_source.currentIndex()
        if choice < 1:
            self.differences.setPlainText("Wähle einen Hauptbestand, um die Abweichungen anzuzeigen.")
            return
        main = self.sources[choice - 1]
        sections = []
        for index, source in enumerate(self.sources, 1):
            if index == choice:
                continue
            findings = [f"{index}. {source.name}"]
            for item in compare(main, source):
                findings.append(f"{TITLES[item.table]} · {item.status}\n"
                                f"Hauptbestand: {pformat(item.main) if item.main else '–'}\n"
                                f"Vergleich: {pformat(item.other) if item.other else '–'}")
                if can_adopt(item):
                    candidate = QListWidgetItem(
                        f"{index}. {source.name} · {TITLES[item.table]} · "
                        f"{item.status} · {item.key}"
                    )
                    candidate.setData(Qt.ItemDataRole.UserRole, item)
                    candidate.setCheckState(Qt.CheckState.Unchecked)
                    self.adoptions.addItem(candidate)
            if len(findings) == 1:
                findings.append("Keine Abweichungen in den geprüften Verwaltungsdaten.")
            sections.append("\n\n".join(findings))
        self.differences.setPlainText("\n\n".join(sections) or "Lade zusätzlich einen Vergleichsbestand.")

    @guarded
    def preview_candidate(self):
        choice = self.main_source.currentIndex()
        if choice < 1:
            raise ValueError("Wähle zuerst einen Hauptbestand.")
        selected = [item.data(Qt.ItemDataRole.UserRole)
                    for index in range(self.adoptions.count())
                    if (item := self.adoptions.item(index)).checkState() == Qt.CheckState.Checked]
        draft = build_candidate(self.sources[choice - 1], selected)
        preview = QDialog(self)
        preview.setWindowTitle("Vorschau des zusammengeführten Bestands")
        preview.resize(850, 600)
        layout = QVBoxLayout(preview)
        details = QPlainTextEdit(readOnly=True)
        details.setPlainText("\n\n".join(
            f"{TITLES[table]} ({sum(map(len, rows.values()))})\n"
            + "\n".join(pformat(row) for group in rows.values() for row in group)
            for table, rows in draft.items()
        ))
        layout.addWidget(details)
        layout.addWidget(button("Vorschau als separate Datenbank speichern",
                                lambda: self.save_preview(draft, preview), True))
        layout.addWidget(button("Vorschau schliessen", preview.reject))
        preview.exec()

    @guarded
    def save_preview(self, draft, preview):
        path, _ = QFileDialog.getSaveFileName(preview, "Vorschau speichern",
                                             "AST-Migrationsentwurf.sqlite3",
                                             "SQLite (*.sqlite3)")
        if path:
            save_candidate(draft, path)
            preview.accept()
