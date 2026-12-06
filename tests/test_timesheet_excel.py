import hashlib
import tempfile
import unittest
import zipfile
from datetime import date
from pathlib import Path
from xml.etree import ElementTree as ET

from ast_app.domain import vacation_target
from ast_app.timesheet_excel import export_timesheet, monthly_summary, monthly_target_minutes


NS = {"x": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def cell(root, reference):
    return root.find(f".//x:c[@r='{reference}']", NS)


def number_format_id(styles, sheet, reference):
    style_id = int(cell(sheet, reference).get("s", "0"))
    return styles.find("x:cellXfs", NS)[style_id].get("numFmtId", "0")


def fill_id(styles, sheet, reference):
    style_id = int(cell(sheet, reference).get("s", "0"))
    return styles.find("x:cellXfs", NS)[style_id].get("fillId", "0")


def fill_rgb(styles, sheet, reference):
    fill = styles.find("x:fills", NS)[int(fill_id(styles, sheet, reference))]
    color = fill.find("x:patternFill/x:fgColor", NS)
    return color.get("rgb") if color is not None else None


class TimesheetExcelTests(unittest.TestCase):
    def test_single_month_contains_only_its_entries_and_carries_opening_balances(self):
        employee = {"first_name": "Max", "last_name": "Muster", "code": "TEST"}
        records = [
            {"day": "2026-01-05", "worked_minutes": 585, "code": "", "note": "Nur Januar"},
            {"day": "2026-01-06", "worked_minutes": 525, "code": "F"},
            {"day": "2026-02-02", "worked_minutes": 645, "code": "", "note": "Diesen Monat"},
            {"day": "2026-03-02", "worked_minutes": 525, "code": "", "note": "Nur März"},
        ]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "februar.xlsm"
            export_timesheet(path, employee, 2026, records, month=2)
            with zipfile.ZipFile(path) as workbook:
                definition = ET.fromstring(workbook.read("xl/workbook.xml"))
                visible = [sheet.get("name") for sheet in definition.findall("x:sheets/x:sheet", NS)
                           if sheet.get("state", "visible") == "visible"]
                self.assertEqual(visible, ["Februar"])
                self.assertEqual(definition.find("x:bookViews/x:workbookView", NS).get("activeTab"), "6")
                sheet = ET.fromstring(workbook.read("xl/worksheets/sheet7.xml"))
                self.assertNotIn(b"Nur Januar", workbook.read("xl/worksheets/sheet6.xml"))
                self.assertNotIn("Nur März".encode(), workbook.read("xl/worksheets/sheet8.xml"))
        self.assertEqual(cell(sheet, "O5").findtext("x:is/x:t", namespaces=NS), "Diesen Monat")
        for ref, expected in {"F36": -7.75, "P5": -5.75, "P43": 167.25}.items():
            self.assertEqual(float(cell(sheet, ref).findtext("x:v", namespaces=NS)), expected)

    def test_vacation_balance_is_carried_across_months_and_can_go_negative(self):
        employee = {"first_name": "Max", "last_name": "Muster", "code": "AST-999"}
        records = [
            {"day": "2026-01-05", "worked_minutes": 525, "code": "F"},
            {"day": "2026-01-06", "worked_minutes": 525, "code": "M", "note": "Militärdienst"},
            {"day": "2026-01-07", "worked_minutes": 240, "code": "K"},
            {"day": "2026-01-08", "worked_minutes": 525, "code": "Z"},
            {"day": "2026-01-09", "worked_minutes": 615, "code": ""},
            {"day": "2026-03-02", "worked_minutes": 705, "code": ""},
        ]
        records.extend(
            {"day": f"2026-02-{day:02}", "worked_minutes": 495 if weekday == 4 else 525, "code": "F"}
            for day in range(1, 29) if (weekday := date(2026, 2, day).weekday()) < 5
        )
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "export.xlsm"
            export_timesheet(target, employee, 2026, records, "AST Elektro AG")
            with zipfile.ZipFile(target) as exported:
                for sheet_number, previous, balance in (
                    (6, "'Jahresübersicht'!$AL$44", 157.50),
                    (7, "'Januar'!P43", -15.50),
                    (8, "'Februar'!P43", -12.50),
                    (17, "'November'!P43", -12.50),
                ):
                    sheet = ET.fromstring(exported.read(f"xl/worksheets/sheet{sheet_number}.xml"))
                    self.assertEqual(cell(sheet, "P43").findtext("x:f", namespaces=NS),
                                     f"ROUND({previous}-P39+P38,12)")
                    self.assertEqual(float(cell(sheet, "P43").findtext("x:v", namespaces=NS)), balance)
                annual = ET.fromstring(exported.read("xl/worksheets/sheet18.xml"))
                self.assertEqual(cell(annual, "A46").findtext("x:is/x:t", namespaces=NS),
                                 "H = Feiertag / verkürzter Tag (h)")
                self.assertIsNone(annual.find(".//x:row[@r='45']", NS).get("hidden"))
                self.assertEqual(cell(annual, "E45").findtext("x:f", namespaces=NS), "'Februar'!P43")
                self.assertEqual(cell(annual, "AL45").findtext("x:f", namespaces=NS), "ROUND(AL44-AL40+AL39,12)")
                self.assertIsNone(annual.find(".//x:row[@r='47']", NS).get("hidden"))
                totals = {"AL36": 26.75, "AL37": 5, "AL38": 8.75, "AL39": -3.75,
                          "AL40": 181.75, "AL41": 4, "AL44": 173, "AL45": -12.50, "AL47": 8.75,
                          "B39": -6.75, "H39": 3}
                for address, value in totals.items():
                    self.assertEqual(float(cell(annual, address).findtext("x:v", namespaces=NS)), value)

    def test_hire_date_before_export_year_starts_entitlement_on_january_first(self):
        employee = {"first_name": "Max", "last_name": "Muster", "code": "AST-999"}
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "export.xlsm"
            export_timesheet(target, employee, 2026, [], employment_start="2025-05-26")
            with zipfile.ZipFile(target) as exported:
                annual = ET.fromstring(exported.read("xl/worksheets/sheet18.xml"))
        self.assertEqual(cell(annual, "A44").findtext("x:is/x:t", namespaces=NS),
                         "Ferienkontingent ab 01.01.2026 (h)")
        self.assertEqual(float(cell(annual, "AL44").findtext("x:v", namespaces=NS)), 173.0)

    def test_military_absence_is_excluded_from_vacation_totals(self):
        employee = {"first_name": "Max", "last_name": "Muster", "code": "AST-999"}
        records = [
            {"day": "2026-01-05", "worked_minutes": 525, "code": "F", "note": "Militär"},
            {"day": "2026-01-06", "worked_minutes": 0, "code": "M", "note": "Militärdienst"},
            {"day": "2026-01-07", "worked_minutes": 525, "code": "F", "note": "Ferien"},
        ]
        totals = monthly_summary(records, 2026, 1)
        self.assertEqual((totals["vacation"], totals["other"]), (525, 1050))
        self.assertEqual(totals["worked"], 0)
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "export.xlsm"
            export_timesheet(target, employee, 2026, records, "AST Elektro AG")
            with zipfile.ZipFile(target) as exported:
                january = ET.fromstring(exported.read("xl/worksheets/sheet6.xml"))
                annual = ET.fromstring(exported.read("xl/worksheets/sheet18.xml"))
                self.assertEqual(cell(january, "J8").findtext("x:is/x:t", namespaces=NS), "M")
                for reference in ("D8", "D9", "K8", "K9"):
                    self.assertEqual(float(cell(january, reference).findtext("x:v", namespaces=NS)), 0)
                self.assertIn("militärdienst", cell(january, "K9").findtext("x:f", namespaces=NS))
                self.assertEqual(float(cell(january, "P42").findtext("x:v", namespaces=NS)), 17.5)
                self.assertEqual(float(cell(january, "P43").findtext("x:v", namespaces=NS)), 164.25)
                self.assertEqual(float(cell(january, "P39").findtext("x:v", namespaces=NS)), 8.75)
                self.assertEqual(float(cell(annual, "AL40").findtext("x:v", namespaces=NS)), 8.75)

    def test_original_package_and_macros_survive_exact_cell_export(self):
        template = Path("templates/Zeiterfassung_Vorlage.xlsm")
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "export.xlsm"
            employee = {"first_name": "Max", "last_name": "Muster", "code": "AST-999"}
            records = [
                {"day": "2026-01-05", "worked_minutes": 525, "code": "", "rapport_number": "R-SECRET", "note": "Baustelle Zürich"},
                {"day": "2026-01-06", "worked_minutes": 525, "code": "F", "note": "Ferien"},
                {"day": "2026-01-07", "worked_minutes": 225, "code": "K", "note": "Krank am Vormittag"},
                {"day": "2026-01-08", "worked_minutes": 45, "code": "M", "note": "Arzttermin"},
                {"day": "2026-01-09", "worked_minutes": 600, "code": "", "note": "Mehrarbeit"},
                {"day": "2026-01-12", "worked_minutes": 300, "code": "U", "note": "Unfall"},
                {"day": "2026-09-30", "worked_minutes": 525, "code": "", "note": ""},
            ]
            export_timesheet(target, employee, 2026, records, "AST Elektro AG")
            with zipfile.ZipFile(template) as source, zipfile.ZipFile(target) as exported:
                expected_members = set(source.namelist()) - {"xl/calcChain.xml"}
                self.assertEqual(expected_members, set(exported.namelist()))
                self.assertNotIn(b"calcChain.xml", exported.read("[Content_Types].xml"))
                self.assertNotIn(b"calcChain.xml", exported.read("xl/_rels/workbook.xml.rels"))
                self.assertEqual(hashlib.sha256(source.read("xl/vbaProject.bin")).digest(),
                                 hashlib.sha256(exported.read("xl/vbaProject.bin")).digest())
                for sheet_name in [f"xl/worksheets/sheet{number}.xml" for number in range(6, 18)]:
                    removed_formulas = (source.read(sheet_name).count(b"<f")
                                        - exported.read(sheet_name).count(b"<f"))
                    self.assertIn(removed_formulas, {11, 12, 13})
                january = ET.fromstring(exported.read("xl/worksheets/sheet6.xml"))
                self.assertAlmostEqual(float(cell(january, "D8").find("x:v", NS).text), 8.75)
                self.assertEqual(cell(january, "D3").find("x:is/x:t", NS).text, "Arbeitszeit (h)")
                self.assertIsNone(cell(january, "E8").find("x:v", NS))
                self.assertEqual(cell(january, "J9").find("x:is/x:t", NS).text, "F")
                self.assertEqual(cell(january, "J3").find("x:is/x:t", NS).text, "Grund")
                self.assertEqual(cell(january, "O8").find("x:is/x:t", NS).text, "Baustelle Zürich")
                expected_summary = {"P36": 1.75, "P37": 0, "P38": 1.75, "P39": 8.75,
                                    "P40": 3.75, "P41": 5.0, "P42": 0.75, "P43": 166}
                for reference, expected in expected_summary.items():
                    self.assertAlmostEqual(float(cell(january, reference).find("x:v", NS).text), expected)
                    self.assertIsNotNone(cell(january, reference).find("x:f", NS))
                self.assertEqual(cell(january, "K36").find("x:v", NS).text,
                                 "Überstunden erarbeitet (h)")
                styles = ET.fromstring(exported.read("xl/styles.xml"))
                self.assertIsNone(cell(january, "J36").find("x:f", NS))
                self.assertIsNone(cell(january, "J37").find("x:f", NS))
                self.assertEqual(cell(january, "K41").find("x:v", NS).text,
                                 "Unfall · U (h)")
                self.assertIn("Überzeit bezogen · Z", cell(january, "K37").findtext("x:v", namespaces=NS))
                self.assertIn("Tatsächlich gearbeitet", cell(january, "K44").findtext("x:v", namespaces=NS))
                self.assertIn("Tag · H", cell(january, "K45").findtext("x:v", namespaces=NS))
                expected_colours = {
                    36: "FFDDF3E4", 37: "FFE4DFEC", 38: "FFE9EEF2", 39: "FFDCEEFF",
                    40: "FFFFF2CC", 41: "FFF7D6D6", 42: "FFFCE4D6",
                }
                for row, expected_colour in expected_colours.items():
                    self.assertEqual(fill_rgb(styles, january, f"K{row}"), expected_colour)
                    self.assertEqual(fill_rgb(styles, january, f"P{row}"), expected_colour)
                positive_balance = next(
                    rule for rule in january.findall("x:conditionalFormatting", NS)
                    if rule.get("sqref") == "P4:P34"
                ).find("x:cfRule", NS)
                self.assertEqual(positive_balance.get("operator"), "greaterThan")
                self.assertEqual(positive_balance.find("x:formula", NS).text, "0")
                dxf = styles.find("x:dxfs", NS)[int(positive_balance.get("dxfId"))]
                self.assertEqual(dxf.find("x:font/x:color", NS).get("rgb"), "FF008A67")
                hidden_ranges = [(int(item.get("min")), int(item.get("max")))
                                 for item in january.find("x:cols", NS) if item.get("hidden") == "1"]
                self.assertTrue(all(any(first <= column <= last for first, last in hidden_ranges)
                                    for column in range(5, 10)))
                self.assertIn('J4="K"', cell(january, "K4").find("x:f", NS).text)
                self.assertIn('MAX(0,L4-', cell(january, "K4").find("x:f", NS).text)
                self.assertIn('J5="K"', cell(january, "K5").find("x:f", NS).text)
                self.assertIn('J4="H"', cell(january, "L4").find("x:f", NS).text)
                self.assertAlmostEqual(float(cell(january, "F37").find("x:v", NS).text),
                                       monthly_target_minutes(2026, 1) / 60)
                self.assertEqual(cell(january, "F40").find("x:f", NS).text,
                                 "ROUND(F36+SUM(M4:M34),14)")
                september = ET.fromstring(exported.read("xl/worksheets/sheet14.xml"))
                self.assertAlmostEqual(float(cell(september, "D33").find("x:v", NS).text), 8.75)
                for reference in ("D33", "E33", "F33", "G33", "H33", "K33", "L33", "N33"):
                    self.assertEqual(number_format_id(styles, september, reference), "176")
                self.assertEqual(number_format_id(styles, september, "M33"), "176")
                self.assertEqual(number_format_id(styles, september, "P33"), "176")
                self.assertFalse(cell(september, "N4").find("x:f", NS).text.endswith("/24"))
                self.assertTrue(cell(september, "L4").find("x:f", NS).text.startswith('IF(A4=""'))
                self.assertTrue(cell(september, "M4").find("x:f", NS).text.startswith("IF(AND(D4="))
                self.assertTrue(cell(september, "M34").find("x:f", NS).text.startswith("IF(AND(D34="))
                annual = ET.fromstring(exported.read("xl/worksheets/sheet18.xml"))
                self.assertEqual(fill_rgb(styles, annual, "B4"), "FFF4B6D7")
                # 1 August 2026 is a Saturday: the holiday colour must win.
                self.assertEqual(fill_rgb(styles, annual, "W4"), "FFF4B6D7")
                # Easter and Pentecost Sunday must also win over weekend orange.
                self.assertEqual(fill_rgb(styles, annual, "K8"), "FFF4B6D7")
                self.assertEqual(fill_rgb(styles, annual, "N27"), "FFF4B6D7")
                self.assertEqual(fill_rgb(styles, annual, "B6"), "FFFFD59A")
                self.assertEqual(fill_rgb(styles, annual, "B7"), "FFFFD59A")
                self.assertNotIn(fill_rgb(styles, annual, "B8"), {"FFF4B6D7", "FFFFD59A"})
                self.assertEqual(fill_rgb(styles, annual, "B9"), "FFDCEEFF")
                self.assertEqual(number_format_id(styles, annual, "AA33"), "176")
                self.assertEqual(number_format_id(styles, annual, "Z37"), "176")
                self.assertEqual(cell(annual, "A37").find("x:is/x:t", NS).text,
                                 "Überstunden erarbeitet (h)")
                self.assertEqual(cell(annual, "B37").find("x:f", NS).text, "Januar!P36")
                self.assertAlmostEqual(float(cell(annual, "B35").find("x:v", NS).text),
                                       monthly_target_minutes(2026, 1) / 60)
                self.assertEqual(cell(annual, "B35").find("x:f", NS).text, "Januar!F37")
                self.assertEqual(cell(annual, "AL35").find("x:f", NS).get("t"), "shared")
                self.assertEqual(cell(annual, "AL35").find("x:f", NS).get("ref"), "AL35:AL50")
                self.assertIn('Januar!J4:J34="F"', cell(annual, "B43").find("x:f", NS).text)
                annual_colours = {annual_row: expected_colours[monthly_row]
                                  for monthly_row, annual_row in zip(range(36, 43), (37, 38, 39, 40, 41, 42, 47))}
                for row, expected_colour in annual_colours.items():
                    self.assertEqual(fill_rgb(styles, annual, f"A{row}"), expected_colour)
                    self.assertEqual(fill_rgb(styles, annual, f"B{row}"), expected_colour)
                    self.assertEqual(fill_rgb(styles, annual, f"AL{row}"), expected_colour)
                self.assertEqual(cell(annual, "A42").find("x:is/x:t", NS).text,
                                 "U = Unfall (h)")
                self.assertEqual(cell(annual, "B42").find("x:f", NS).text, "Januar!P41")
                self.assertIsNone(annual.find(".//x:row[@r='42']", NS).get("hidden"))
                self.assertEqual(annual.find(".//x:row[@r='43']", NS).get("hidden"), "1")
                self.assertIsNone(annual.find(".//x:row[@r='44']", NS).get("hidden"))
                self.assertEqual(cell(annual, "A44").find("x:is/x:t", NS).text,
                                 "Ferienkontingent ab 01.01.2026 (h)")
                self.assertIsNone(cell(annual, "B44").find("x:v", NS))
                self.assertAlmostEqual(float(cell(annual, "AL44").find("x:v", NS).text), 173.0)
                settings = ET.fromstring(exported.read("xl/worksheets/sheet1.xml"))
                self.assertEqual(cell(settings, "C2").find("x:v", NS).text, "2026")
                self.assertEqual(cell(settings, "C3").find("x:is/x:t", NS).text, "Max Muster")
                expected_codes = ["F", "K", "U", "M", "H", "Z"]
                self.assertEqual([cell(settings, f"B{row}").find("x:is/x:t", NS).text
                                  for row in range(20, 26)], expected_codes)
                self.assertEqual(cell(settings, "A23").find("x:is/x:t", NS).text,
                                 "Andere begründete Minderzeit")
                october_xml = exported.read("xl/worksheets/sheet15.xml").decode("utf-8")
                self.assertIn('$J4=&quot;F&quot;', october_xml)
                self.assertIn('$J4=&quot;K&quot;', october_xml)
                self.assertNotIn('$J4=Voreinstellungen!$B$33', october_xml)
                for reference in ("D12", "E12", "F12", "G12"):
                    self.assertEqual(float(cell(settings, reference).find("x:v", NS).text), 8.75)
                self.assertEqual(float(cell(settings, "H12").find("x:v", NS).text), 8.25)
                locations = ET.fromstring(exported.read("xl/worksheets/sheet5.xml"))
                self.assertEqual(cell(locations, "A2").find("x:is/x:t", NS).text, "Max Muster")
                self.assertEqual(Path(cell(locations, "B2").find("x:is/x:t", NS).text), target.parent)
                package = b"\n".join(exported.read(f"xl/worksheets/sheet{number}.xml")
                                     for number in range(6, 19))
                self.assertNotIn(b"R-SECRET", package)
                for private_value in (b"Devinsan", b"Tudisco", b"Hubeli", b"Lehmann"):
                    self.assertNotIn(private_value, package)

    def test_monthly_summary_counts_only_recorded_reasons(self):
        records = [
            {"day": "2026-02-02", "worked_minutes": 600, "code": ""},
            {"day": "2026-02-03", "worked_minutes": 525, "code": "F"},
            {"day": "2026-02-04", "worked_minutes": 225, "code": "K"},
            {"day": "2026-02-05", "worked_minutes": 45, "code": "M"},
            {"day": "2026-02-06", "worked_minutes": 0, "code": "T"},
        ]
        self.assertEqual(monthly_summary(records, 2026, 2), {
            "worked": 1875, "overtime": 75, "vacation": 525, "sick": 225, "accident": 0,
            "other": 45, "overtime_taken": 0, "holiday": 0,
        })

    def test_export_recognizes_overtime_notes_and_preserves_actual_hours(self):
        employee = {"first_name": "Max", "last_name": "Muster", "code": "AST-999"}
        records = [
            {"day": "2026-01-08", "worked_minutes": 465, "code": "", "note": "Keine Überzeit eingezogen"},
            {"day": "2026-01-09", "worked_minutes": 375, "code": "", "note": "Überzeit eingezogen"},
            {"day": "2026-01-12", "worked_minutes": 60, "code": "M", "note": "1 h ÜBERZEIT eingezogen"},
            {"day": "2026-01-13", "worked_minutes": 240, "code": "K", "note": "Krankheit"},
            {"day": "2026-01-14", "worked_minutes": 90, "code": "Z", "note": "Überzeit eingezogen"},
        ]
        self.assertEqual(monthly_summary(records, 2026, 1)["overtime_taken"], 270)
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "export.xlsm"
            export_timesheet(target, employee, 2026, records)
            with zipfile.ZipFile(target) as exported:
                january = ET.fromstring(exported.read("xl/worksheets/sheet6.xml"))
                annual = ET.fromstring(exported.read("xl/worksheets/sheet18.xml"))
        for ref in ("J12", "J15", "J17"):
            self.assertEqual(cell(january, ref).findtext("x:is/x:t", namespaces=NS), "Z")
        self.assertEqual(cell(january, "J16").findtext("x:is/x:t", namespaces=NS), "K")
        self.assertIsNone(cell(january, "J11").findtext("x:is/x:t", namespaces=NS))
        for sheet, values in (
            (january, {"D12": 2, "K12": 6.25, "P40": 4, "P42": 0, "P37": 4.5, "P43": 168.5}),
            (annual, {"AL41": 4, "AL38": 4.5, "AL45": 168.5}),
        ):
            for ref, value in values.items():
                self.assertEqual(float(cell(sheet, ref).findtext("x:v", namespaces=NS)), value)

    def test_sickness_counts_absence_hours_without_reducing_running_balance(self):
        records = [
            {"day": "2025-10-07", "worked_minutes": 585, "code": ""},
            {"day": "2025-10-08", "worked_minutes": 0, "code": "K"},
            {"day": "2025-10-09", "worked_minutes": 240, "code": "K"},
            {"day": "2025-10-10", "worked_minutes": 495, "code": "K"},
        ]
        self.assertEqual(monthly_summary(records, 2025, 10)["sick"], 735)
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "october.xlsm"
            export_timesheet(target, {"first_name": "Max", "last_name": "Muster",
                                      "code": "AST-999"}, 2025, records, "AST Elektro AG")
            with zipfile.ZipFile(target) as exported:
                october = ET.fromstring(exported.read("xl/worksheets/sheet15.xml"))
                november = ET.fromstring(exported.read("xl/worksheets/sheet16.xml"))
                annual = ET.fromstring(exported.read("xl/worksheets/sheet18.xml"))
                self.assertAlmostEqual(float(cell(october, "P40").find("x:v", NS).text), 12.25)
                self.assertEqual(cell(october, "P40").find("x:f", NS).text,
                                 'SUMIF(J4:J34,"K",L4:L34)-SUMIF(J4:J34,"K",K4:K34)')
                self.assertAlmostEqual(float(cell(october, "K11").find("x:v", NS).text), 8.75)
                self.assertAlmostEqual(float(cell(october, "K12").find("x:v", NS).text), 4.75)
                self.assertEqual(float(cell(october, "K13").findtext("x:v", namespaces=NS)), 0)
                for row in (11, 12, 13):
                    self.assertIn(f'J{row}="K"', cell(october, f"M{row}").findtext("x:f", namespaces=NS))
                    self.assertEqual(float(cell(october, f"M{row}").findtext("x:v", namespaces=NS)), 0)
                    self.assertEqual(float(cell(october, f"P{row}").findtext("x:v", namespaces=NS)), 1)
                self.assertEqual(float(cell(november, "F36").findtext("x:v", namespaces=NS)), 1)
                self.assertEqual(float(cell(annual, "AL45").findtext("x:v", namespaces=NS)), 174)
                self.assertAlmostEqual(float(cell(annual, "AC41").find("x:v", NS).text), 12.25)
                self.assertAlmostEqual(float(cell(annual, "AL41").find("x:v", NS).text), 12.25)
                package = b"\n".join(exported.read(name) for name in exported.namelist()
                                     if name.endswith((".xml", ".rels")))
                for marker in (b"#REF!", b"#VALUE!", b"#N/A"):
                    self.assertNotIn(marker, package)

    def test_holidays_never_debit_vacation_or_overtime(self):
        records = [
            {"day": "2026-01-01", "worked_minutes": 525, "code": "F", "note": "Ferien"},
            {"day": "2026-01-02", "worked_minutes": 495, "code": "Z"},
            {"day": "2026-01-05", "worked_minutes": 525, "code": "F"},
        ]
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "export.xlsm"
            export_timesheet(target, {"first_name": "Max", "last_name": "Muster", "code": "TEST"}, 2026, records)
            with zipfile.ZipFile(target) as exported:
                january = ET.fromstring(exported.read("xl/worksheets/sheet6.xml"))
                annual = ET.fromstring(exported.read("xl/worksheets/sheet18.xml"))
        for reference, value in {"L4": 0, "L5": 0, "P37": 0, "P39": 8.75, "P43": 164.25}.items():
            self.assertEqual(float(cell(january, reference).findtext("x:v", namespaces=NS)), value)
        self.assertEqual(cell(annual, "D4").findtext("x:v", namespaces=NS), "H")
        self.assertEqual(cell(annual, "D5").findtext("x:v", namespaces=NS), "H")
    def test_apprentice_receives_annual_vacation_target(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "apprentice.xlsm"
            export_timesheet(target, {
                "first_name": "Lena", "last_name": "Lernende", "code": "AST-007",
                "kind": "apprentice", "allowance": 17300,
            }, 2026, [], "AST Elektro AG")
            with zipfile.ZipFile(target) as exported:
                annual = ET.fromstring(exported.read("xl/worksheets/sheet18.xml"))
                self.assertIsNone(cell(annual, "B44").find("x:v", NS))
                self.assertAlmostEqual(float(cell(annual, "AL44").find("x:v", NS).text), 216.25)

    def test_employment_start_prorates_target_hours_and_vacation(self):
        employee = {"first_name": "Neu", "last_name": "Eintritt", "code": "AST-008",
                    "kind": "employee", "hired": "2026-05-15"}
        self.assertEqual(monthly_target_minutes(2026, 4, employee["hired"]), 0)
        self.assertLess(monthly_target_minutes(2026, 5, employee["hired"]),
                        monthly_target_minutes(2026, 5))
        expected = round(17300 * ((date(2026, 12, 31) - date(2026, 5, 15)).days + 1) / 365)
        self.assertEqual(vacation_target(employee, 2026, employee["hired"]), expected)
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "new-hire.xlsm"
            export_timesheet(target, employee, 2026, [
                {"day": "2026-04-30", "worked_minutes": 525, "code": "", "note": "vor Eintritt"},
                {"day": "2026-05-15", "worked_minutes": 495, "code": "", "note": "Eintritt"},
            ], "AST Elektro AG", employee["hired"])
            with zipfile.ZipFile(target) as exported:
                april = exported.read("xl/worksheets/sheet9.xml")
                february = ET.fromstring(exported.read("xl/worksheets/sheet7.xml"))
                may = ET.fromstring(exported.read("xl/worksheets/sheet10.xml"))
                annual = ET.fromstring(exported.read("xl/worksheets/sheet18.xml"))
                styles = ET.fromstring(exported.read("xl/styles.xml"))
                self.assertNotIn(b"vor Eintritt", april)
                self.assertEqual(cell(february, "L32").find("x:f", NS).text, "0")
                self.assertEqual(cell(february, "L34").find("x:f", NS).text, "0")
                self.assertAlmostEqual(float(cell(annual, "E35").find("x:v", NS).text), 0)
                self.assertAlmostEqual(float(cell(annual, "N35").find("x:v", NS).text),
                                       monthly_target_minutes(2026, 5, employee["hired"]) / 60)
                self.assertIn("DATE(2026,5,15)", cell(may, "L4").find("x:f", NS).text)
                self.assertTrue(cell(may, "L4").find("x:f", NS).text.startswith("IF(A4<DATE(2026,5,15)"))
                self.assertEqual(fill_rgb(styles, annual, "B4"), "FFD9DEE2")
                self.assertEqual(fill_rgb(styles, annual, "N17"), "FFD9DEE2")
                self.assertNotEqual(fill_rgb(styles, annual, "N18"), "FFD9DEE2")
                self.assertEqual(cell(annual, "A44").find("x:is/x:t", NS).text,
                                 "Ferienkontingent ab 15.05.2026 (h)")
                self.assertAlmostEqual(float(cell(annual, "AL44").find("x:v", NS).text), expected / 100)
                self.assertAlmostEqual(float(cell(annual, "AL45").find("x:v", NS).text), expected / 100)


if __name__ == "__main__":
    unittest.main()
