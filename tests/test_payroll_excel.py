import tempfile
import unittest
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

from ast_app.payroll_excel import export_payroll_book, import_payroll_book
from ast_app.database import Database


NS = {"x": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def cell(root, reference):
    return root.find(f".//x:c[@r='{reference}']", NS)


class PayrollExcelTests(unittest.TestCase):
    def test_half_franc_rounding_matches_the_app_in_monthly_and_annual_cells(self):
        employee = {"first_name": "Max", "last_name": "Muster", "code": "TEST"}
        record = {"year": 2026, "month": 1, "gross": 225000, "ahv_rate": 5300}
        self.assertEqual(Database.payroll_amounts(record)["ahv"], 11950)
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "lohn.xlsx"
            export_payroll_book(target, employee, 2026, [record], {})
            with zipfile.ZipFile(target) as exported:
                sheet = ET.fromstring(exported.read("xl/worksheets/sheet1.xml"))
        self.assertIn("ROUND(C30*0.053", cell(sheet, "F30").findtext("x:f", namespaces=NS))
        for reference, expected in {"F30": 119.5, "F45": 119.5, "M30": 2130.5, "M45": 2130.5}.items():
            self.assertEqual(float(cell(sheet, reference).findtext("x:v", namespaces=NS)), expected)

    def test_template_is_filled_and_formulas_remain_active(self):
        employee = {
            "first_name": "Lena", "last_name": "Muster", "code": "AST-007",
            "ahv": "756.0000.0000.00", "birth_date": "2000-05-06",
            "address": "Testweg 4", "postcode": "5000", "city": "Aarau",
        }
        record = {
            "year": 2026, "month": 5, "gross": 600000, "allowance": 10000,
            "ahv_rate": 5300, "alv_rate": 1100, "nbuv_rate": 1670,
            "ktv_rate": 1855, "bvg_rate": 2000, "pk_rate": 1000,
            "ahv": 31800, "alv": 6600, "nbuv": 10000, "ktv": 11150,
            "bvg": 12000, "pk": 6000, "deductions": 77550, "net": 532450,
        }
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "lohn.xlsx"
            export_payroll_book(target, employee, 2026, [record], {"city": "Aarburg"})
            with zipfile.ZipFile(target) as exported:
                self.assertIsNone(exported.testzip())
                self.assertNotIn("xl/calcChain.xml", exported.namelist())
                self.assertNotIn(b"calcChain.xml", exported.read("[Content_Types].xml"))
                self.assertNotIn(b"calcChain.xml", exported.read("xl/_rels/workbook.xml.rels"))
                sheet = ET.fromstring(exported.read("xl/worksheets/sheet1.xml"))
                self.assertEqual(cell(sheet, "L3").find("x:v", NS).text, "2026")
                self.assertEqual(cell(sheet, "J13").find("x:is/x:t", NS).text, "Muster Lena")
                self.assertAlmostEqual(float(cell(sheet, "C34").find("x:v", NS).text), 6000)
                self.assertIn("C34*0.053", cell(sheet, "F34").find("x:f", NS).text)
                self.assertEqual(cell(sheet, "M34").find("x:f", NS).text,
                                 "C34-SUM(F34:K34)+L34")
                self.assertAlmostEqual(float(cell(sheet, "M34").find("x:v", NS).text), 5324.5)
                package = b"\n".join(exported.read(name) for name in exported.namelist()
                                     if name.endswith(".xml"))
                for private_value in (b"Manuel", b"756.8651.7713.19", b"Hauptstrasse 63"):
                    self.assertNotIn(private_value, package)
                for marker in (b"#REF!", b"#DIV/0!", b"#VALUE!", b"#NAME?", b"#N/A"):
                    self.assertNotIn(marker, package)

    def test_fixed_bvg_is_exported_and_workbook_can_be_imported(self):
        employee = {"first_name": "Lena", "last_name": "Muster", "code": "AST-007",
                    "ahv": "", "birth_date": "", "address": "", "postcode": "", "city": ""}
        fixed = {
            "year": 2026, "month": 1, "gross": 600000, "allowance": 10000,
            "ahv_rate": 5300, "alv_rate": 1100, "nbuv_rate": 1670, "ktv_rate": 1855,
            "bvg_mode": "fixed", "bvg_rate": 0, "bvg_amount": 24535, "pk_rate": 1000,
            "ahv": 31800, "alv": 6600, "nbuv": 10000, "ktv": 11150,
            "bvg": 24535, "pk": 6000, "deductions": 90085, "net": 519915,
        }
        percent = {**fixed, "month": 2, "bvg_mode": "percent", "bvg_rate": 2000,
                   "bvg_amount": 0, "bvg": 12000, "deductions": 77550, "net": 532450}
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "lohn.xlsx"
            export_payroll_book(target, employee, 2026, [fixed, percent])
            parsed = import_payroll_book(target)
        self.assertEqual(parsed["year"], 2026)
        self.assertEqual(parsed["employee_name"], "Muster Lena")
        self.assertEqual(len(parsed["records"]), 2)
        self.assertEqual(parsed["records"][0]["bvg_mode"], "fixed")
        self.assertEqual(parsed["records"][0]["bvg_amount"], 24535)
        self.assertEqual(parsed["records"][1]["bvg_mode"], "percent")
        self.assertEqual(parsed["records"][1]["bvg_rate"], 2000)


if __name__ == "__main__":
    unittest.main()
