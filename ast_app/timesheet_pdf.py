"""Print the same workbook used by the editable timesheet export."""
from __future__ import annotations

import base64
import logging
import os
from pathlib import Path
import subprocess
import tempfile

from pypdf import PdfWriter

from .timesheet_excel import export_timesheet


_EXCEL_PRINT = r"""
$ErrorActionPreference = 'Stop'
$excel = $null
$workbook = $null
try {
    try {
        $excel = New-Object -ComObject Excel.Application
    } catch {
        [Console]::Error.WriteLine($_.Exception.Message)
        exit 2
    }
    $excel.Visible = $false
    $excel.DisplayAlerts = $false
    $excel.EnableEvents = $false
    $excel.AutomationSecurity = 3
    $workbook = $excel.Workbooks.Open($env:AST_PDF_WORKBOOK, 0, $true)
    $excel.CalculateFull()
    $first = [int]$env:AST_PDF_FIRST_SHEET
    $last = [int]$env:AST_PDF_LAST_SHEET
    foreach ($index in $first..$last) {
        $sheet = $workbook.Worksheets.Item($index)
        try {
            $pdf = Join-Path $env:AST_PDF_SHEET_DIRECTORY ("sheet-" + $index + ".pdf")
            $sheet.ExportAsFixedFormat(0, $pdf, 0, $false, $false)
        } finally {
            [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($sheet)
        }
    }
} finally {
    try {
        if ($null -ne $workbook) {
            $workbook.Close($false)
            [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($workbook)
        }
    } finally {
        if ($null -ne $excel) {
            $excel.Quit()
            [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($excel)
        }
    }
}
"""


def _print_excel_sheets(workbook: Path, folder: Path, month: int | None = None):
    if os.name != "nt":
        raise ValueError("Der Stundennachweis-PDF-Export benötigt Microsoft Excel unter Windows.")
    powershell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    command = base64.b64encode(_EXCEL_PRINT.encode("utf-16-le")).decode("ascii")
    # The month sheets and annual overview occupy workbook positions 6 to 18.
    first, last = (month + 5, month + 5) if month is not None else (6, 18)
    try:
        result = subprocess.run(
            [str(powershell), "-NoLogo", "-NoProfile", "-NonInteractive", "-EncodedCommand", command],
            env={**os.environ, "AST_PDF_WORKBOOK": str(workbook), "AST_PDF_SHEET_DIRECTORY": str(folder),
                 "AST_PDF_FIRST_SHEET": str(first), "AST_PDF_LAST_SHEET": str(last)},
            creationflags=subprocess.CREATE_NO_WINDOW, capture_output=True, timeout=90,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ValueError("Der PDF-Export über Excel konnte nicht abgeschlossen werden.") from error
    if result.returncode:
        logging.warning("Excel PDF export failed (%s): %s", result.returncode,
                        result.stderr.decode(errors="replace").strip())
        if result.returncode == 2:
            raise ValueError("Microsoft Excel konnte nicht gestartet werden. Für dieses PDF wird die Excel-Desktop-App benötigt.")
        raise ValueError("Excel konnte die ausgewählten Blätter nicht als PDF ausgeben.")
    sheets = [folder / f"sheet-{index}.pdf" for index in range(first, last + 1)]
    if not all(sheet.is_file() for sheet in sheets):
        raise ValueError("Excel hat den Stundennachweis unvollständig als PDF ausgegeben.")
    return sheets


def export_timesheet_pdf(destination, employee, year, records, company="", employment_start=None, *, month=None):
    path = Path(destination).absolute().with_suffix(".pdf")
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="ast-timesheet-") as scratch:
        folder = Path(scratch)
        workbook = export_timesheet(folder / "Stundennachweis.xlsm", employee, year, records, company,
                                    employment_start, month=month, print_layout=True)
        with PdfWriter() as writer:
            for sheet in _print_excel_sheets(workbook, folder, month):
                writer.append(sheet, import_outline=False)
            staged_path = None
            try:
                with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".pdf", delete=False) as staged:
                    staged_path = Path(staged.name)
                    writer.write(staged)
                staged_path.replace(path)
            finally:
                if staged_path is not None:
                    staged_path.unlink(missing_ok=True)
    return path
