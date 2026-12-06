"""Task-focused screens; the shared data and calculation services remain central."""
import json
import os
import re
import tempfile
from datetime import date
from pathlib import Path
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QFrame, QStackedWidget,
                              QMenu, QButtonGroup, QDialog, QHeaderView, QMessageBox, QFileDialog,
                              QTabWidget, QPlainTextEdit, QCheckBox, QApplication)
from .widgets import Page, Table, Metric, Disclosure, label, button, combo, line, selection_bar, guarded, confirm
from .pages import Receivables, SettingsPage, SalaryPage, save_path, PdfPreview
from .dialogs import EmployeeDialog, InvoiceDialog, TimeRecordDialog, BulkTimeDialog, ManualReminderDialog
from .domain import (TIME_CODES, is_military_note, chf, number, display_date, effective_work_minutes,
                     report_time_record, target_work_minutes, time_balance_delta, worked_minutes)
from .timesheet_excel import MONTH_NAMES, export_timesheet
from .timesheet_pdf import export_timesheet_pdf
from .excel_import import import_timesheet
from .excel_trust import ensure_excel_trusted_folder, unblock_excel_file
from .reminders import (REMINDER_LEVELS, DEFAULT_REMINDER_TEXTS, PLACEHOLDERS, PLACEHOLDER_INFO,
                        reminder_text, reminder_pdf, validate_template)
from .update_ui import UpdateSettings
from .export_paths import configured_directory, employee_year_folders


def timesheet_filename(employee, year, month=None):
    """Keep annual filenames and distinguish single-month exports."""
    def part(value):
        value = re.sub(r'[<>:"/\\|?*]+', "", str(value).strip())
        return re.sub(r"\s+", "_", value).strip("._") or "Unbekannt"
    period = str(int(year)) if month is None else f"{int(year)}-{month:02d}"
    return f"Stundennachweis_{period}_{part(employee.get('last_name'))}_{part(employee.get('first_name'))}.xlsm"


def timesheet_pdf_filename(employee, year, month=None):
    return timesheet_filename(employee, year, month).removesuffix(".xlsm") + ".pdf"


def menu_button(title, entries):
    control = button(title)
    menu = QMenu(control)
    actions = []
    for text, callback in entries:
        action = menu.addAction(text)
        action.triggered.connect(lambda checked=False, callback=callback: callback())
        actions.append(action)
    control.setMenu(menu)
    return control, actions


def segments(row, choices, callback):
    group = QButtonGroup(row.parentWidget())
    group.setExclusive(True)
    for i, (title, value) in enumerate(choices):
        b = button(title, lambda value=value: callback(value))
        b.setObjectName("segment")
        b.setCheckable(True)
        b.setChecked(i == 0)
        group.addButton(b)
        row.addWidget(b)
    return group


class Start(Page):
    def __init__(self, db, window):
        super().__init__("Was möchtest du erledigen?", "Dein Arbeitsbereich für Rechnungen, Zeiten und Lohnausweise.")
        self.db, self.window = db, window
        row = QHBoxLayout()
        row.setSpacing(16)
        for title, text, action, callback in [
            ("Rechnung", "Eine Rechnung erfassen oder\neine Zahlung verbuchen.", "Neue Rechnung", self.new_invoice),
            ("Ferien & Stunden", "Ferien, Überzeit oder eine\nAbwesenheit erfassen.", "Zeit erfassen", self.quick_time),
            ("Lohnausweis", "Schritt für Schritt ausfüllen\nund als PDF speichern.", "Ausweis erstellen", self.new_salary)]:
            card = QFrame()
            card.setObjectName("card")
            col = QVBoxLayout(card)
            col.setContentsMargins(22, 22, 22, 22)
            col.setSpacing(14)
            col.addWidget(label(title, "sectionTitle"))
            col.addWidget(label(text, "muted"))
            col.addWidget(button(action + "  →", callback, True))
            row.addWidget(card, 1)
        self.layout.addLayout(row)
        self.setup = QFrame()
        self.setup.setObjectName("accentCard")
        setup_row = QHBoxLayout(self.setup)
        setup_row.setContentsMargins(20, 14, 20, 14)
        self.setup_text = label("", "muted")
        self.setup_text.setWordWrap(True)
        setup_row.addWidget(self.setup_text, 1)
        self.setup_action = button("", self.setup_next)
        setup_row.addWidget(self.setup_action)
        self.layout.addWidget(self.setup)
        self.cards = self.metrics([("Noch zu erhalten", "Offene Rechnungen", True),
                                   ("Davon überfällig", "Fälligkeit überschritten"),
                                   ("Unser Team", "Aktive Mitarbeiter und Lernende")])
        heading = self.toolbar()
        heading.addWidget(label("Als Nächstes im Blick", "sectionTitle"))
        heading.addStretch()
        heading.addWidget(button("Alle Rechnungen  →", lambda: window.navigate(1)))
        self.table = Table(["Rechnung", "Kunde", "Fällig am", "Noch offen", "Status"])
        self.layout.addWidget(self.table, 1)
        row, self.hint = selection_bar(self.layout, "Wähle eine Rechnung, um eine Zahlung zu erfassen.")
        self.payment = button("Zahlung erfassen", self.pay, True)
        row.addWidget(self.payment)
        self.table.itemSelectionChanged.connect(lambda: self.payment.setEnabled(self.table.selected_id() is not None))
        self.table.cellDoubleClicked.connect(self.pay)

    def refresh(self):
        outstanding = [r for r in self.db.invoices() if r["open"] > 0]
        self.cards[0].set(chf(sum(r["open"] for r in outstanding)))
        self.cards[1].set(chf(sum(r["open"] for r in outstanding if r["status"] == "Überfällig")))
        self.cards[2].set(sum(e["active"] for e in self.db.employees()))
        rows = sorted(outstanding, key=lambda r: r["due"])[:6]
        self.table.populate([[r["number"], r["customer"], display_date(r["due"]), chf(r["open"]), r["status"]] for r in rows], [r["id"] for r in rows], [3])
        self.payment.setEnabled(False)
        self.hint.setText("Wähle eine Rechnung, um eine Zahlung zu erfassen." if rows else "Alles erledigt: Es sind keine offenen Rechnungen vorhanden.")
        self.setup_step = 0 if not self.db.settings().get("company") else 1 if not self.db.employees() else 2
        self.setup.setVisible(self.setup_step < 2)
        self.setup_text.setText("Einmal einrichten: Deine Firmendaten werden für Lohnausweise übernommen." if self.setup_step == 0 else "Lege dein Team an. Jede Person wird nur einmal erfasst.")
        self.setup_action.setText("Firma einrichten  →" if self.setup_step == 0 else "Erste Person erfassen  →")

    def setup_next(self):
        if self.setup_step == 0:
            self.window.navigate(4)
            self.window.pages[4].tabs.setCurrentIndex(2)
        else:
            self.window.navigate(2)
            self.window.pages[2].new_person()

    def new_invoice(self):
        if InvoiceDialog(self, self.db).exec(): self.refresh()

    def new_salary(self):
        self.window.navigate(3)
        self.window.pages[3].new()

    def quick_time(self):
        self.window.navigate(2)
        team = self.window.pages[2]
        if not self.db.employees():
            team.new_person()
        else:
            team.show_overview()
            team.hint.setText("Wähle die Person aus und klicke auf «Zeit erfassen».")

    def pay(self):
        from .dialogs import PaymentDialog
        r = next((r for r in self.db.invoices() if r["id"] == self.table.selected_id()), None)
        if r:
            PaymentDialog(self, self.db, r).exec()
            self.refresh()


class Invoices(Receivables):
    COLUMNS = (
        ("number", "Rechnung"), ("customer", "Kunde"), ("due", "Fällig am"),
        ("quarter", "Quartal"), ("amount", "Betrag CHF"), ("open", "Offen CHF"),
        ("reminder", "Mahnstufe"), ("status", "Status"), ("note", "Bemerkung"),
    )

    def __init__(self, db):
        Page.__init__(self, "Debitoren", "Rechnungen und Zahlungseingänge zentral bearbeiten.")
        self.db, self.filtered = db, []
        self.header.addWidget(button("+ Neue Rechnung", self.new, True))
        self.header.addWidget(button("Excel importieren", self.import_excel))
        self.cards = self.metrics([("Rechnungsbetrag", "In der Auswahl"), ("Bereits bezahlt", "In der Auswahl"), ("Noch offen", "In der Auswahl", True)])
        row = self.toolbar()
        self.status = combo([(v, v) for v in ("Alle offenen", "Bezahlt", "Alle Status")])
        self.status.hide()
        self.status.setParent(self)
        self.segment_group = segments(row, [("Offen", "Alle offenen"), ("Bezahlt", "Bezahlt"), ("Alle", "Alle Status")], self.set_status)
        row.addStretch()
        self.search = line(placeholder="Rechnung oder Kunde suchen …")
        row.addWidget(self.search, 1)
        filters = Disclosure("Zeitraum eingrenzen")
        self.year = combo([("Alle Jahre", None)])
        self.quarter = combo([("Alle Quartale", None)] + [(f"Quartal {q}", q) for q in range(1, 5)])
        filters.form.addRow("Rechnungsjahr", self.year)
        filters.form.addRow("Quartal", self.quarter)
        self.layout.addWidget(filters)
        self.table = Table([title for _, title in self.COLUMNS])
        table_header = self.table.horizontalHeader()
        table_header.setSectionsMovable(True)
        table_header.setFirstSectionMovable(True)
        table_header.setToolTip("Spaltenüberschrift mit der Maus ziehen, um die Reihenfolge zu ändern.")
        table_header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        for logical, width in enumerate((115, 180, 105, 90, 105, 105, 175, 100, 220)):
            table_header.resizeSection(logical, width)
        table_header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        table_header.setSectionResizeMode(8, QHeaderView.ResizeMode.Stretch)
        self.layout.addWidget(self.table, 1)
        row, self.selection_hint = selection_bar(self.layout, "Bitte eine Rechnung auswählen.")
        self.edit_btn = button("Details bearbeiten", self.edit)
        self.pay_btn = button("Zahlung erfassen", self.pay, True)
        self.reminder_btn = button("Mahnstufe festlegen", self.reminder)
        row.addWidget(self.edit_btn)
        row.addWidget(self.pay_btn)
        row.addWidget(self.reminder_btn)
        more, actions = menu_button("Weitere Aktionen", [("Auswahl als PDF / Drucken", self.export_pdf), ("Auswahl als CSV exportieren", self.export_csv), ("Rechnung löschen …", self.remove)])
        self.delete_btn = actions[-1]
        self.column_menu = QMenu(self)
        self.column_actions = {}
        for logical, (key, title) in enumerate(self.COLUMNS):
            action = self.column_menu.addAction(title)
            action.setCheckable(True)
            action.setChecked(True)
            action.toggled.connect(lambda checked, key=key: self.set_column_visible(key, checked))
            self.column_actions[key] = action
        self.column_button = button("Spalten")
        self.column_button.setMenu(self.column_menu)
        self.column_button.setToolTip("Spalten ein- oder ausblenden. Die Auswahl wird automatisch gespeichert.")
        self.header.addWidget(self.column_button)
        self.header.addWidget(more)
        self.summary = label("", "muted")
        self.layout.addWidget(self.summary)
        self.search.textChanged.connect(self.filter_rows)
        for w in (self.status, self.year, self.quarter): w.currentIndexChanged.connect(self.filter_rows)
        self.table.itemSelectionChanged.connect(self.selection)
        self.table.cellDoubleClicked.connect(self.pay)
        self.restore_column_layout()
        table_header.sectionMoved.connect(lambda *_: self.save_column_layout())
        self.selection()

    def set_status(self, value):
        self.status.setCurrentIndex(self.status.findData(value))

    def filter_rows(self):
        if not hasattr(self, "summary"): return
        q, status = self.search.text().casefold(), self.status.currentData()
        year, quarter = self.year.currentData(), self.quarter.currentData()
        self.filtered = [r for r in self.db.invoices()
            if (not q or q in (r["number"] + " " + r["customer"] + " " + r["note"]).casefold())
            and (not year or int(r["issued"][:4]) == year)
            and (not quarter or (int(r["issued"][5:7]) - 1) // 3 + 1 == quarter)
            and (status == "Alle Status" or status == "Alle offenen" and r["open"] > 0 or r["status"] == status)]
        self.table.populate([[r["number"], r["customer"], display_date(r["due"]), self.quarter_text(r["issued"]),
                              number(r["amount"]), number(r["open"]), self.reminder_text(r), r["status"],
                              r["note"] or "–"] for r in self.filtered],
                            [r["id"] for r in self.filtered], [4, 5])
        for c, key in zip(self.cards, ("amount", "paid", "open")): c.set(chf(sum(r[key] for r in self.filtered)))
        self.summary.setText(f"{len(self.filtered)} Rechnungen · {self.year.currentText()} · {self.quarter.currentText()}" if self.filtered else "Keine Rechnungen in dieser Auswahl. Erstelle eine Rechnung oder ändere den Filter.")
        self.selection()

    @staticmethod
    def quarter_text(issued):
        return f"Q{(int(issued[5:7]) - 1) // 3 + 1} / {issued[:4]}"

    def restore_column_layout(self):
        settings = self.db.settings()
        keys = [key for key, _ in self.COLUMNS]
        try:
            saved_order = json.loads(settings.get("debtor_columns_order", "[]"))
            order = [key for key in saved_order if key in keys]
        except (TypeError, ValueError):
            order = []
        order.extend(key for key in keys if key not in order)
        header = self.table.horizontalHeader()
        header.blockSignals(True)
        for target_visual, key in enumerate(order):
            logical = keys.index(key)
            header.moveSection(header.visualIndex(logical), target_visual)
        header.blockSignals(False)
        try:
            saved_visible = json.loads(settings.get("debtor_columns_visible", "null"))
            visible = set(saved_visible) if isinstance(saved_visible, list) else set(keys)
        except (TypeError, ValueError):
            visible = set(keys)
        if not visible.intersection(keys):
            visible = set(keys)
        for logical, key in enumerate(keys):
            shown = key in visible
            self.table.setColumnHidden(logical, not shown)
            action = self.column_actions[key]
            action.blockSignals(True)
            action.setChecked(shown)
            action.blockSignals(False)

    def set_column_visible(self, key, visible):
        keys = [column_key for column_key, _ in self.COLUMNS]
        if key not in keys:
            return
        if not visible and sum(not self.table.isColumnHidden(i) for i in range(len(keys))) <= 1:
            action = self.column_actions[key]
            action.blockSignals(True)
            action.setChecked(True)
            action.blockSignals(False)
            return
        self.table.setColumnHidden(keys.index(key), not visible)
        self.save_column_layout()

    def save_column_layout(self):
        keys = [key for key, _ in self.COLUMNS]
        header = self.table.horizontalHeader()
        order = [keys[header.logicalIndex(visual)] for visual in range(header.count())]
        visible = [key for logical, key in enumerate(keys) if not self.table.isColumnHidden(logical)]
        self.db.save_settings({"debtor_columns_order": json.dumps(order),
                               "debtor_columns_visible": json.dumps(visible)})

    def selection(self):
        super().selection()
        r = self.selected()
        self.selection_hint.setText(f"{r['number']} · {r['customer']}" if r else "Bitte eine Rechnung auswählen.")
        self.pay_btn.setText("Zahlung erfassen" if not r or r["open"] > 0 else "Zahlungen ansehen")


class Reminders(Page):
    def __init__(self, db, window):
        super().__init__("Mahnungen", "Offene Forderungen mahnen, Brieftexte pflegen und druckfertige PDFs erstellen.")
        self.db, self.window, self.filtered = db, window, []
        self.manual_button = button("+ Mahnung manuell", self.create_manual_letter, True)
        self.header.addWidget(self.manual_button)
        self.header.addWidget(button("Logo & Firmendaten", self.open_company_settings))
        self.cards = self.metrics([(REMINDER_LEVELS[level], "Offene Rechnungen") for level in range(1, 5)])
        self.tabs = QTabWidget()
        self.layout.addWidget(self.tabs, 1)

        letters = QWidget()
        letter_layout = QVBoxLayout(letters)
        letter_layout.setContentsMargins(16, 16, 16, 16)
        search_row = QHBoxLayout()
        self.search = line(placeholder="Rechnung oder Kunde suchen …")
        search_row.addWidget(self.search, 1)
        search_row.addWidget(label("Nur offene Rechnungen werden angezeigt.", "muted"))
        letter_layout.addLayout(search_row)
        self.table = Table(["Rechnung", "Kunde", "Fällig am", "Offen", "Aktuelle Mahnstufe"])
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        letter_layout.addWidget(self.table, 1)
        action_bar = QFrame()
        action_bar.setObjectName("selectionBar")
        actions = QHBoxLayout(action_bar)
        actions.setContentsMargins(14, 10, 14, 10)
        self.selection_hint = label("Bitte eine offene Rechnung auswählen.", "muted")
        actions.addWidget(self.selection_hint, 1)
        self.level = combo([(f"Stufe {key} · {title}", key) for key, title in REMINDER_LEVELS.items()], 1)
        actions.addWidget(self.level)
        self.level_button = button("Mahnstufe speichern", self.save_level)
        self.pdf_button = button("Mahnbrief erstellen", self.create_letter, True)
        actions.addWidget(self.level_button)
        actions.addWidget(self.pdf_button)
        letter_layout.addWidget(action_bar)
        self.tabs.addTab(letters, "Mahnungen erstellen")

        templates = QWidget()
        template_layout = QVBoxLayout(templates)
        template_layout.setContentsMargins(18, 18, 18, 18)
        help_text = label("Variablen werden beim Erstellen automatisch mit den Angaben aus der Rechnung oder der manuellen Eingabemaske ersetzt.", "muted")
        help_text.setWordWrap(True)
        template_layout.addWidget(help_text)
        variable_row = QHBoxLayout()
        variable_row.addWidget(label("Variable auswählen", "muted"))
        self.placeholder_picker = combo([(f"{token}  –  {description}", token)
                                         for token, description in PLACEHOLDER_INFO.items()], PLACEHOLDERS[0])
        variable_row.addWidget(self.placeholder_picker, 1)
        variable_row.addWidget(button("In Text einfügen", self.insert_placeholder))
        template_layout.addLayout(variable_row)
        self.template_tabs = QTabWidget()
        self.template_editors = {}
        for level, title in REMINDER_LEVELS.items():
            editor = QPlainTextEdit()
            editor.setMinimumHeight(260)
            editor.setPlaceholderText(DEFAULT_REMINDER_TEXTS[level])
            self.template_tabs.addTab(editor, f"Stufe {level} · {title}")
            self.template_editors[level] = editor
        template_layout.addWidget(self.template_tabs, 1)
        row = QHBoxLayout()
        row.addWidget(label("Absätze mit einer Leerzeile trennen. Platzhalter werden beim Erstellen des Briefs ersetzt.", "muted"), 1)
        row.addWidget(button("Mahntexte speichern", self.save_templates, True))
        template_layout.addLayout(row)
        self.tabs.addTab(templates, "Mahntexte")

        self.search.textChanged.connect(self.filter_rows)
        self.table.itemSelectionChanged.connect(self.selection)
        self.table.cellDoubleClicked.connect(self.create_letter)
        self.selection()

    @staticmethod
    def level_text(invoice):
        level = int(invoice.get("reminder_level", 0))
        return "Noch nicht gemahnt" if not level else f"Stufe {level} · {REMINDER_LEVELS.get(level, '')} · {display_date(invoice.get('reminder_date'))}"

    def refresh(self):
        settings = self.db.settings()
        for level, editor in self.template_editors.items():
            editor.setPlainText(reminder_text(settings, level))
        all_open = [invoice for invoice in self.db.invoices() if invoice["open"] > 0]
        for level, card in enumerate(self.cards, 1):
            card.set(str(sum(invoice.get("reminder_level", 0) == level for invoice in all_open)))
        self.filter_rows()

    def filter_rows(self):
        query = self.search.text().strip().casefold()
        self.filtered = [invoice for invoice in self.db.invoices() if invoice["open"] > 0 and
                         (not query or query in (invoice["number"] + " " + invoice["customer"]).casefold())]
        self.table.populate([[invoice["number"], invoice["customer"], display_date(invoice["due"]),
                              chf(invoice["open"]), self.level_text(invoice)] for invoice in self.filtered],
                            [invoice["id"] for invoice in self.filtered], [3])
        self.selection()

    def selected(self):
        return next((invoice for invoice in self.filtered if invoice["id"] == self.table.selected_id()), None)

    def selection(self):
        invoice = self.selected()
        enabled = bool(invoice)
        self.level_button.setEnabled(enabled)
        self.pdf_button.setEnabled(enabled)
        if invoice:
            current = int(invoice.get("reminder_level", 0))
            suggested = min(4, current + 1) if current else 1
            self.level.setCurrentIndex(self.level.findData(suggested))
            self.selection_hint.setText(f"{invoice['number']} · {invoice['customer']} · offen {chf(invoice['open'])}")
        else:
            self.selection_hint.setText("Bitte eine offene Rechnung auswählen.")

    @guarded
    def save_level(self):
        invoice = self.selected()
        if invoice:
            self.db.set_reminder(invoice["id"], self.level.currentData(), date.today().isoformat())
            self.refresh()

    @guarded
    def create_letter(self):
        invoice = self.selected()
        if not invoice:
            return
        level = self.level.currentData()
        settings = self.db.settings()
        if not settings.get("company", "").strip():
            raise ValueError("Bitte zuerst unter Einstellungen die Firmendaten erfassen.")
        path = save_path(self, "Mahnbrief speichern",
                         f"{REMINDER_LEVELS[level].replace(' ', '-')}-{invoice['number']}.pdf",
                         "pdf", "reminders_pdf")
        if path:
            reminder_pdf(path, invoice, settings, level, reminder_text(settings, level))
            self.db.set_reminder(invoice["id"], level, date.today().isoformat())
            self.refresh()
            PdfPreview(self, path).exec()

    @guarded
    def create_manual_letter(self):
        dialog = ManualReminderDialog(self, self.db)
        if not dialog.exec():
            return
        settings = self.db.settings()
        if not settings.get("company", "").strip():
            raise ValueError("Bitte zuerst unter Einstellungen die Firmendaten erfassen.")
        invoice, level = dialog.invoice, dialog.level
        path = save_path(self, "Manuellen Mahnbrief speichern",
                         f"{REMINDER_LEVELS[level].replace(' ', '-')}-{invoice['number']}.pdf",
                         "pdf", "reminders_pdf")
        if path:
            reminder_pdf(path, invoice, settings, level, reminder_text(settings, level))
            PdfPreview(self, path).exec()

    @guarded
    def save_templates(self):
        values = {f"reminder_text_{level}": validate_template(editor.toPlainText())
                  for level, editor in self.template_editors.items()}
        self.db.save_settings(values)
        QMessageBox.information(self, "Gespeichert", "Die vier Mahntexte wurden gespeichert.")

    def insert_placeholder(self):
        editor = self.template_tabs.currentWidget()
        if editor:
            editor.insertPlainText(self.placeholder_picker.currentData())
            editor.setFocus()

    def open_company_settings(self):
        self.window.navigate(4)
        self.window.pages[4].tabs.setCurrentIndex(2)


class TimeWorkspace(Page):
    def __init__(self, db, back, manage_team):
        super().__init__("Stundennachweis", "Arbeitszeiten und Abwesenheiten einfach erfassen und in die Excel-Vorlage exportieren.")
        self.db, self.employee, self.current_records = db, None, []
        self._excel_trust_error = None
        if os.environ.get("QT_QPA_PLATFORM") != "offscreen":
            self._excel_trust_error = ensure_excel_trusted_folder(
                configured_directory(db, "timesheets_excel")
            )
        self.layout.insertWidget(0, button("← Personenübersicht", back))
        self.entry_btn = button("+ Arbeitstag erfassen", self.new_entry, True)
        self.header.addWidget(self.entry_btn)
        self.header.addWidget(button("Zeitraum erfassen", self.bulk_entry))
        self.header.addWidget(button("Person bearbeiten", manage_team))
        row = self.toolbar()
        row.addWidget(label("Kalenderjahr", "muted"))
        current = date.today().year
        self.year = combo([(str(y), y) for y in range(current + 2, current - 7, -1)], current)
        row.addWidget(self.year)
        self.use_hired = QCheckBox("Eintrittsdatum berücksichtigen")
        self.use_hired.setChecked(True)
        self.use_hired.hide()
        self.use_hired.setToolTip("Ignoriert frühere Tage und berechnet Sollstunden und Ferienanspruch ab dem Eintritt.")
        row.addWidget(self.use_hired)
        row.addStretch()
        self.pdf_btn = button("PDF erstellen", self.export_pdf)
        self.export_btn = button("Excel speichern", self.export_excel, True)
        row.addWidget(button("Excel importieren", self.import_excel))
        self.export_month = combo([("Ganzes Jahr", None), *((name, index) for index, name in enumerate(MONTH_NAMES, 1))])
        self.export_month.setAccessibleName("Zeitraum für die Vorschau und den Export")
        self.export_month.setToolTip("Wähle das ganze Kalenderjahr oder einen einzelnen Monat für Vorschau, Excel und PDF.")
        row.addWidget(self.export_month)
        row.addWidget(self.pdf_btn)
        self.excel_preview_btn = button("Excel-Vorschau", self.preview_excel)
        row.addWidget(self.excel_preview_btn)
        row.addWidget(self.export_btn)
        self.cards = self.metrics([("Arbeitszeit", "Summe der erfassten Zeiten", True),
                                   ("Arbeitstage", "Tage mit tatsächlich geleisteter Arbeit"),
                                   ("Abwesenheiten", "Tage mit einem Code")])
        self.table = Table(["Datum", "Wochentag", "Eingabe", "IST-Arbeit", "Sollzeit", "Saldo +/−",
                            "Grund", "Rapportnummer", "Bemerkung"])
        self.layout.addWidget(self.table, 1)
        row, self.selection_hint = selection_bar(self.layout, "Wähle einen Tag aus oder erfasse einen neuen.")
        self.edit_btn = button("Tag bearbeiten", self.edit_entry)
        self.delete_btn = button("Ausgewählte Tage löschen", self.remove_entry)
        row.addWidget(self.edit_btn)
        row.addWidget(self.delete_btn)
        self.hint = label("Die Excel-Datei enthält weiterhin alle Formeln, Monatsblätter, Auswertungen und Makros der Originalvorlage.", "muted")
        self.hint.setWordWrap(True)
        self.layout.addWidget(self.hint)
        self.year.currentIndexChanged.connect(self.refresh)
        self.use_hired.toggled.connect(self.refresh)
        self.table.itemSelectionChanged.connect(self.selection)
        self.table.cellDoubleClicked.connect(self.edit_entry)
        self.selection()

    @staticmethod
    def _duration(minutes):
        return f"{minutes / 60:.2f} h" if minutes is not None else "–"

    @staticmethod
    def _reason(record):
        code = record["code"]
        if code == "M" and is_military_note(record.get("note")):
            return "Militärdienst"
        if code == "K":
            return f"Krankheit · {worked_minutes(record) / 60:.2f} h"
        return TIME_CODES.get(code, code)

    @staticmethod
    def _difference(minutes):
        sign = "+" if minutes >= 0 else "−"
        return f"{sign}{abs(minutes) / 60:.2f} h"

    def show_person(self, key):
        previous_id = self.employee["id"] if self.employee else None
        self.employee = self.db.employee(key)
        if not self.employee:
            return
        self.title_label.setText(self.employee["first_name"] + " " + self.employee["last_name"])
        self.subtitle_label.setText("Stundennachweis · Personal-Nr. " + self.employee["code"])
        hired = str(self.employee.get("hired") or "").strip()
        years = {int(r["day"][:4]) for r in self.db.time_records(key)} | {date.today().year}
        if hired:
            years.add(date.fromisoformat(hired).year)
        if key != previous_id:
            self.use_hired.blockSignals(True)
            self.use_hired.setChecked(True)
            self.use_hired.blockSignals(False)
        selected = self.year.currentData()
        self.year.blockSignals(True)
        self.year.clear()
        for year in sorted(years | set(range(date.today().year - 2, date.today().year + 2)), reverse=True):
            self.year.addItem(str(year), year)
        self.year.setCurrentIndex(max(0, self.year.findData(selected)))
        self.year.blockSignals(False)
        self.refresh()

    def hire_date_in_selected_year(self):
        if not self.employee:
            return None
        hired = str(self.employee.get("hired") or "").strip()
        if hired and date.fromisoformat(hired).year == self.year.currentData():
            return hired
        return None

    def employment_start(self):
        return self.hire_date_in_selected_year() if self.use_hired.isChecked() else None

    def refresh(self):
        if not self.employee:
            return
        year = self.year.currentData()
        hired = self.hire_date_in_selected_year()
        self.use_hired.setVisible(bool(hired))
        if hired:
            self.use_hired.setText(f"Eintritt ab {display_date(hired)} berücksichtigen")
        self.current_records = self.db.time_records(self.employee["id"], year)
        employment_start = self.employment_start()
        if employment_start:
            self.current_records = [record for record in self.current_records
                                    if record["day"] >= employment_start]
        rows = []
        total = 0
        workdays = 0
        absences = 0
        weekdays = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag")
        for source in self.current_records:
            record = report_time_record(source)
            day_value = date.fromisoformat(record["day"])
            entered = worked_minutes(record)
            worked = effective_work_minutes(record)
            scheduled = target_work_minutes(record)
            total += worked
            workdays += int(worked > 0)
            absences += int(bool(record["code"]))
            difference = "–" if not scheduled and not worked else self._difference(time_balance_delta(record))
            rows.append([display_date(record["day"]), weekdays[day_value.weekday()], self._duration(entered),
                         self._duration(worked), self._duration(scheduled), difference,
                         self._reason(record), record.get("rapport_number", ""),
                         record["note"]])
        self.table.populate(rows, [record["id"] for record in self.current_records], [2, 3])
        self.cards[0].set(self._duration(total))
        self.cards[1].set(str(workdays))
        self.cards[2].set(str(absences))
        self.export_btn.setEnabled(bool(self.employee))
        self.pdf_btn.setEnabled(bool(self.employee))
        self.excel_preview_btn.setEnabled(bool(self.employee))
        self.selection()

    def selection(self):
        count = len(self.table.selected_ids())
        self.edit_btn.setEnabled(count == 1)
        self.delete_btn.setEnabled(count > 0)
        if count > 1:
            self.selection_hint.setText(f"{count} Tage ausgewählt. Sie können gemeinsam gelöscht werden.")
        else:
            self.selection_hint.setText("Ausgewählten Tag bearbeiten oder löschen." if count else
                                        "Wähle einen Tag aus oder erfasse einen neuen.")

    def new_entry(self):
        if self.employee and TimeRecordDialog(
                self, self.db, self.employee, minimum_day=self.employment_start()).exec():
            self.refresh()

    def bulk_entry(self):
        if not self.employee:
            return
        dialog = BulkTimeDialog(self, self.db, self.employee, self.year.currentData(),
                                self.employment_start())
        if dialog.exec():
            self.refresh()
            result = dialog.result_counts
            QMessageBox.information(self, "Zeitraum erfasst",
                                    f"{result['created']} Tage neu erfasst, {result['updated']} überschrieben, "
                                    f"{result['skipped']} bestehende Tage ausgelassen.")

    def edit_entry(self):
        record = next((r for r in self.current_records if r["id"] == self.table.selected_id()), None)
        if record and TimeRecordDialog(self, self.db, self.employee, record).exec():
            self.refresh()

    @guarded
    def remove_entry(self):
        keys = self.table.selected_ids()
        question = ("Diesen erfassten Tag löschen?" if len(keys) == 1 else
                    f"Die {len(keys)} ausgewählten Tage löschen?")
        if keys and confirm(self, question):
            self.db.delete_many("time_records", keys)
            self.refresh()

    @guarded
    def export_pdf(self):
        if not self.employee:
            return
        year = self.year.currentData()
        month = self.export_month.currentData()
        folders = employee_year_folders(self.employee, year)
        path = save_path(self, "Stundennachweis als PDF", timesheet_pdf_filename(self.employee, year, month),
                         "pdf", "timesheets_pdf", folders)
        if not path:
            return
        PdfPreview(self, self._print_timesheet(path, year, month)).exec()

    @guarded
    def preview_excel(self):
        if not self.employee:
            return
        year = self.year.currentData()
        month = self.export_month.currentData()
        with tempfile.TemporaryDirectory(prefix="ast-excel-vorschau-") as folder:
            path = Path(folder) / timesheet_pdf_filename(self.employee, year, month)
            result = self._print_timesheet(path, year, month)
            period = f"{MONTH_NAMES[month - 1]} {year}" if month else str(year)
            preview = PdfPreview(self, result, title="Excel-Druckvorschau",
                                 heading=f"Stundennachweis · {period}", open_external=False)
            try:
                preview.exec()
            finally:
                preview.document.close()
                preview.deleteLater()

    def _print_timesheet(self, path, year, month):
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            return export_timesheet_pdf(path, self.employee, year, self.current_records,
                                        self.db.settings().get("company", ""), self.employment_start(), month=month)
        finally:
            QApplication.restoreOverrideCursor()

    @guarded
    def export_excel(self):
        if not self.employee:
            return
        year = self.year.currentData()
        month = self.export_month.currentData()
        folders = employee_year_folders(self.employee, year)
        path = save_path(self, "Stundennachweis als Excel-Datei", timesheet_filename(self.employee, year, month),
                         "xlsm", "timesheets_excel", folders)
        if path:
            result = export_timesheet(path, self.employee, year, self.current_records,
                                      self.db.settings().get("company", ""),
                                      self.employment_start(), month=month)
            unblock_excel_file(result)
            trust_error = ensure_excel_trusted_folder(result.parent)
            message = ("Die Excel-Datei wurde vollständig befüllt. Die Schaltflächen «PDF erstellen» und "
                       "«Excel speichern» sind beim Öffnen aus diesem Exportordner freigegeben.\n\n" + str(result))
            if trust_error:
                message += ("\n\nExcel konnte den Exportordner nicht automatisch freigeben. Die Datei ist verwendbar; "
                            "verwende bei blockierten Makros bitte die PDF-Schaltfläche direkt in der AST-App.")
            else:
                message += ("\n\nFalls Excel bereits geöffnet ist, schliesse bitte einmal alle Excel-Fenster und öffne "
                            "danach diese Datei erneut. Excel lädt Vertrauensordner nur beim Programmstart.")
            QMessageBox.information(self, "Excel-Datei erstellt", message)

    @guarded
    def import_excel(self):
        if not self.employee:
            return
        path, _ = QFileDialog.getOpenFileName(self, "Zeiterfassung aus Excel importieren", "",
                                              "Excel-Zeiterfassung (*.xlsm *.xlsx)")
        if not path:
            return
        answer = QMessageBox.question(
            self, "Bestehende Tage",
            "Sollen bereits erfasste Tage mit den Werten aus Excel überschrieben werden?\n\n"
            "Ja = überschreiben · Nein = bestehende Tage behalten",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Cancel:
            return
        result = import_timesheet(self.db, path, self.employee["id"], answer == QMessageBox.StandardButton.Yes)
        self.show_person(self.employee["id"])
        index = self.year.findData(result["year"])
        if index >= 0:
            self.year.setCurrentIndex(index)
        QMessageBox.information(self, "Excel-Import abgeschlossen",
                                f"{result['created']} Tage neu importiert, {result['updated']} überschrieben, "
                                f"{result['skipped']} bestehende Tage ausgelassen.")


class Team(QWidget):
    def __init__(self, db, window):
        super().__init__()
        self.db = db
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.stack = QStackedWidget()
        layout.addWidget(self.stack)
        self.window = window
        self.overview = Page("Stundennachweis", "Person auswählen, Arbeitstage erfassen und die vollständige Excel-Liste exportieren.")
        self.overview.header.addWidget(button("Team in Einstellungen verwalten", self.manage_team))
        row = self.overview.toolbar()
        self.kind = None
        self.group = segments(row, [("Alle", None), ("Mitarbeiter", "employee"), ("Lernende", "apprentice")], self.set_kind)
        row.addStretch()
        self.search = line(placeholder="Person suchen …")
        row.addWidget(self.search, 1)
        self.table = Table(["Personal-Nr.", "Name", "Bereich", "Einträge dieses Jahr", "Letzter Eintrag", "Status"])
        self.overview.layout.addWidget(self.table, 1)
        row, self.hint = selection_bar(self.overview.layout, "Wähle eine Person aus der Liste.")
        self.open_btn = button("Stundennachweis öffnen", self.open_person)
        self.time_btn = button("Arbeitstag erfassen", self.quick_entry, True)
        row.addWidget(self.open_btn)
        row.addWidget(self.time_btn)
        self.stack.addWidget(self.overview)
        self.workspace = TimeWorkspace(db, self.show_overview, self.manage_selected)
        self.stack.addWidget(self.workspace)
        self.table.itemSelectionChanged.connect(self.selection)
        self.table.cellDoubleClicked.connect(self.open_person)
        self.search.textChanged.connect(self.refresh_overview)
        self.selection()

    def set_kind(self, value):
        self.kind = value
        self.refresh_overview()

    def refresh(self):
        self.refresh_overview()
        if self.stack.currentIndex() == 1:
            if self.workspace.employee:
                self.workspace.show_person(self.workspace.employee["id"])

    def refresh_overview(self):
        q = self.search.text().casefold()
        people = [e for e in self.db.employees(self.kind) if q in (e["first_name"] + " " + e["last_name"] + " " + e["code"]).casefold()]
        rows = []
        for e in people:
            records = self.db.time_records(e["id"], date.today().year)
            rows.append([e["code"], e["first_name"] + " " + e["last_name"], "Lernende" if e["kind"] == "apprentice" else "Mitarbeiter",
                         len(records), display_date(records[0]["day"]) if records else "–", "Aktiv" if e["active"] else "Inaktiv"])
        self.table.populate(rows, [e["id"] for e in people], [3])
        self.selection()
        if not rows: self.hint.setText("Keine Person gefunden. Das Team wird unter Einstellungen verwaltet.")

    def selection(self):
        e = self.db.employee(self.table.selected_id())
        self.open_btn.setEnabled(bool(e))
        self.time_btn.setEnabled(bool(e))
        self.hint.setText(e["first_name"] + " " + e["last_name"] if e else "Wähle eine Person aus der Liste.")

    def show_overview(self):
        self.stack.setCurrentIndex(0)
        self.refresh_overview()

    def open_person(self):
        key = self.table.selected_id()
        if key:
            self.workspace.show_person(key)
            self.stack.setCurrentIndex(1)

    def quick_entry(self):
        self.open_person()
        self.workspace.new_entry()

    def new_person(self):
        self.window.navigate_settings_team(True)

    def manage_team(self):
        self.window.navigate_settings_team()

    def manage_selected(self):
        self.window.navigate_settings_team(employee_id=self.workspace.employee["id"] if self.workspace.employee else None)


class Settings(SettingsPage):
    def __init__(self, db, controller, watermark_callback=None):
        super().__init__(db)
        self.watermark_callback = watermark_callback
        self.title_label.setText("Einstellungen")
        self.subtitle_label.setText("Team, Firma, Darstellung, Datensicherung und Programm-Updates zentral verwalten.")
        self.tabs.setTabText(0, "Team")
        company = self.tabs.widget(2)
        self.tabs.setTabText(2, "Meine Firma")
        self.tabs.setCurrentIndex(0)
        from .shared_data_ui import SharedDataPage
        self.shared_data = SharedDataPage(
            db, legacy_running=lambda: hasattr(self, "_sync_thread"),
            editing_company=lambda: any(field.hasFocus() for field in self.company_fields.values()),
        )
        self.tabs.addTab(self.shared_data, "Gemeinsamer Datenstand")
        self.update_settings = UpdateSettings(db, controller)
        self.tabs.addTab(self.update_settings, "Updates")
        appearance = QWidget()
        appearance_layout = QVBoxLayout(appearance)
        appearance_layout.setContentsMargins(24, 24, 24, 24)
        appearance_layout.setSpacing(14)
        appearance_layout.addWidget(label("Darstellung", "sectionTitle"))
        explanation = label(
            "Passe die Oberfläche an deinen Arbeitsplatz an. Die Einstellung wird dauerhaft gespeichert.",
            "muted")
        explanation.setWordWrap(True)
        appearance_layout.addWidget(explanation)
        self.background_logo = QCheckBox("AST-Logo dezent im Hintergrund anzeigen")
        self.background_logo.setToolTip("Blendet das transparente Firmenlogo hinter den Arbeitsbereichen ein.")
        self.background_logo.toggled.connect(self._watermark_toggled)
        appearance_layout.addWidget(self.background_logo)
        appearance_layout.addStretch()
        self.tabs.addTab(appearance, "Darstellung")
        self.company_status = label("Firmendaten werden beim Verlassen eines Feldes gespeichert.", "muted")
        company.layout().insertWidget(0, self.company_status)
        self.refresh()
        for w in self.company_fields.values(): w.editingFinished.connect(self.persist_company)

    def _web_client(self):
        if self.shared_data.active:
            raise ValueError("Dieser Arbeitsplatz verwendet den gemeinsamen Datenstand.")
        return super()._web_client()

    def run_automatic_web_sync(self):
        if self.shared_data.active:
            return
        super().run_automatic_web_sync()

    @guarded
    def restore(self):
        if self.shared_data.active:
            raise ValueError("Bitte vor dem Wiederherstellen den gemeinsamen Abgleich anhalten.")
        return super().restore()

    @guarded
    def persist_company(self):
        values = {k: w.text().strip() for k, w in self.company_fields.items()}
        if any(self.db.settings().get(k, "") != v for k, v in values.items()):
            self.db.save_settings(values)
            self.company_status.setText("Firmendaten gespeichert.")

    def refresh(self):
        super().refresh()
        self.update_settings.refresh()
        enabled = self.db.settings().get("background_logo_enabled", "0") == "1"
        self.background_logo.blockSignals(True)
        self.background_logo.setChecked(enabled)
        self.background_logo.blockSignals(False)

    def _watermark_toggled(self, enabled):
        self.db.save_settings({"background_logo_enabled": "1" if enabled else "0"})
        if self.watermark_callback:
            self.watermark_callback(enabled, save=False)

    def open_team(self, employee_id=None, create=False):
        self.tabs.setCurrentIndex(0)
        self.refresh()
        if create:
            self.new_person()
            return
        if employee_id:
            for row in range(self.people.rowCount()):
                if self.people.item(row, 0).data(Qt.ItemDataRole.UserRole) == employee_id:
                    self.people.selectRow(row)
                    break
            person = self.db.employee(employee_id)
            if person and EmployeeDialog(self, self.db, person).exec():
                self.refresh()


class Salaries(SalaryPage):
    def __init__(self, db):
        super().__init__(db)
        self.subtitle_label.setText("In vier Schritten zum Ausweis. Gespeicherte Ausweise kannst du jederzeit bearbeiten und als PDF ausgeben.")
        self.preview_btn.setText("PDF ansehen")
        self.export_btn.setText("PDF speichern")

    def new(self):
        if not self.db.employees():
            dialog = EmployeeDialog(self, self.db)
            if not dialog.exec(): return
        super().new()
