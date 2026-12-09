import re
import tempfile
import unittest
from io import BytesIO
from pathlib import Path

from fastapi.testclient import TestClient
from openpyxl import load_workbook

import app as roster
from planner import people, report


class RosterTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        old_db = roster.DB
        self.addCleanup(setattr, roster, "DB", old_db)
        roster.DB = Path(self.temp.name) / "test.sqlite3"
        self.client = TestClient(roster.app)
        self.addCleanup(self.client.close)
        roster.initialize()

    def login(self, user):
        response = self.client.post("/login", data={"user": user, "password": "hlidky-demo"})
        self.assertEqual(response.status_code, 200)
        return response

    def change(self, action, **fields):
        page = self.client.get("/")
        csrf = re.search(r'name="csrf" value="([^"]+)"', page.text)[1]
        return self.client.post("/change", data={"csrf": csrf, "action": action,
                                                "month": "2026-12", **fields})

    def test_generation_leave_training_boundary_and_locks(self):
        self.login("planovac")
        self.change("leave", person="A", day="2026-12-01", kind="all")
        with roster.database(write=True) as db:
            roster.ensure_month(db, "2026-11")
            db.execute("UPDATE shifts SET p1='B' WHERE day='2026-11-30' AND kind='N'")
            db.execute("UPDATE shifts SET p1='E',p2=NULL,mode='cover',locked=1 "
                       "WHERE day='2026-12-01' AND kind='D'")
        self.assertIn("Návrh vygenerován", self.change("generate").text)
        with roster.database() as db:
            shifts = roster.shifts_for(db, "2026-12")
            totals = report(db, "2026-12", shifts)
        self.assertEqual(len(shifts), 62)
        self.assertEqual((shifts[0]["p1"], shifts[0]["p2"], shifts[0]["mode"], shifts[0]["locked"]),
                         ("E", None, "cover", 1))
        self.assertNotIn("A", people(shifts[1]))
        self.assertTrue(all(not s["issues"] and s["missing"] == 0 for s in shifts))
        self.assertEqual(totals[1]["training"], 8)
        self.change("shift", day="2026-12-01", kind="D", mode="normal", p1="B", p2="E")
        response = self.change("confirm")
        self.assertIn("navazující směna v sousedním měsíci", response.text)
        self.assertIn("Potvrzený rozpis musí být bez kolizí", response.text)

    def test_roles_cutoff_publication_and_export(self):
        self.login("E")
        self.assertIn("zatím není k dispozici potvrzený rozpis", self.client.get("/").text)
        self.assertEqual(self.client.get("/export").status_code, 404)
        self.assertEqual(self.change("generate").status_code, 403)
        self.assertEqual(self.change("shift").status_code, 403)
        self.assertEqual(self.change("confirm").status_code, 403)
        self.assertIn("Volno uloženo", self.change("leave", person="A", day="2026-12-19", kind="D").text)
        with roster.database() as db:
            row = db.execute("SELECT person FROM leaves WHERE day='2026-12-19'").fetchone()
            self.assertEqual(row["person"], "E")
        self.login("admin")
        self.change("settings", deadline="2026-11-08", fund="155")
        self.assertIn("Hlášení volna je uzavřené", self.change("leave", person="A", day="2026-12-20", kind="D").text)
        self.change("generate")
        self.assertIn("Rozpis potvrzen", self.change("confirm").text)
        before = self.client.get("/export").content
        workbook = load_workbook(BytesIO(before))
        self.assertEqual(workbook.sheetnames, ["Rozpis", "Souhrn hodin"])
        self.assertEqual(workbook["Rozpis"].max_row, 63)
        self.assertEqual(workbook["Rozpis"]["A2"].value, "Potvrzený rozpis")
        self.assertEqual(workbook["Rozpis"]["E3"].value.day, 2)
        self.assertEqual(workbook["Souhrn hodin"].max_row, 13)
        self.assertEqual(workbook["Souhrn hodin"]["E2"].value, 155)
        self.change("generate")
        response = self.client.get("/export")
        draft = load_workbook(BytesIO(response.content))
        self.assertEqual(draft["Rozpis"]["A2"].value, "Návrh")
        self.login("E")
        confirmed = load_workbook(BytesIO(self.client.get("/export").content))
        self.assertEqual(list(confirmed["Rozpis"].values), list(workbook["Rozpis"].values))
        self.assertNotIn("Upravit směnu", self.client.get("/").text)

    def test_patrol_management_and_roster_rules(self):
        self.login("planovac")
        self.assertIn("Hlídkař M přidán", self.change("add_patrol", code="m", rank="5").text)
        self.assertIn("Hodnost 5", self.client.get("/").text)
        self.assertIn("Hodnost hlídkaře M uložena", self.change("rank_patrol", code="M", rank="4").text)
        self.assertIn("Hlídkař A vyřazen", self.change("archive_patrol", code="A").text)
        self.change("generate")
        with roster.database() as db:
            shifts = roster.shifts_for(db, "2026-12")
            self.assertTrue(all("A" not in people(s) for s in shifts))
            self.assertTrue(any("M" in people(s) for s in shifts))
        workbook = load_workbook(BytesIO(self.client.get("/export").content))
        rows = list(workbook["Souhrn hodin"].values)
        member = next(row for row in rows if row[0] == "M")
        self.assertEqual((member[1], member[-1]), ("pprap.", 4))
        self.assertIn("eviduje rozpis", self.change("delete_patrol", code="M").text)
        self.assertIn("eviduje rozpis", self.change("delete_patrol", code="A").text)
        self.assertIn("Vyřazení hlídkaře A zrušeno", self.change("restore_patrol", code="A").text)
        self.change("add_patrol", code="N", rank="3")
        self.assertIn("Hlídkař N trvale smazán", self.change("delete_patrol", code="N").text)
        self.login("M")
        self.assertEqual(self.change("add_patrol", code="P", rank="4").status_code, 403)
        self.assertEqual(self.change("delete_patrol", code="A").status_code, 403)
        self.assertNotIn("Správa hlídkařů", self.client.get("/").text)

    def test_patrol_table_migrates_existing_database(self):
        self.login("admin")
        self.assertIn("Rozpis potvrzen", self.change("confirm").text)
        with roster.database(write=True) as db:
            existing = roster.shifts_for(db, "2026-12")
            db.execute("DROP TABLE patrol")
            db.execute("PRAGMA user_version=0")
        roster.initialize()
        with roster.database() as db:
            self.assertEqual(roster.shifts_for(db, "2026-12"), existing)
            members = roster.roster_for(db)
            self.assertEqual(members["A"]["rank"], 4)
            self.assertEqual(members["E"]["rank"], 3)
            self.assertEqual(members["L"]["end_month"], "2027-01")
        self.assertEqual(self.client.get("/export").status_code, 200)

    def test_confirmed_atomic_swap(self):
        self.login("planovac")
        with roster.database(write=True) as db:
            db.execute("UPDATE shifts SET p1=NULL,p2=NULL")
            db.execute("UPDATE shifts SET p1='A',locked=1 WHERE day='2026-12-01' AND kind='D'")
            db.execute("UPDATE shifts SET p1='E' WHERE day='2026-12-01' AND kind='N'")
        self.assertIn("Rozpis potvrzen", self.change("confirm").text)
        self.assertIn("navazující dvanáctihodinová směna",
                      self.change("shift", day="2026-12-01", kind="D", mode="normal", p1="E").text)
        self.assertIn("Změna uložena", self.change(
            "swap", first_day="2026-12-01", second_day="2026-12-01", first_kind="D", second_kind="N",
            first_person="A", second_person="E").text)
        workbook = load_workbook(BytesIO(self.client.get("/export").content))
        self.assertEqual((workbook["Rozpis"]["F2"].value, workbook["Rozpis"]["F3"].value), ("E", "A"))
        self.assertEqual(workbook["Rozpis"]["I2"].value, "Ano")

    def test_manual_exception_gap_and_training_conflict(self):
        self.login("admin")
        response = self.change("shift", day="2026-12-08", kind="D", mode="exception", p1="B")
        self.assertIn("Pouze dozorčí a jeden hlídkař", response.text)
        self.assertIn("B · překryv s výcvikem", response.text)
        response = self.change("shift", day="2026-12-08", kind="D", mode="exception")
        self.assertIn("Chybí 1 · 07:00–19:00", response.text)
        workbook = load_workbook(BytesIO(self.client.get("/export").content))
        row = tuple(workbook["Rozpis"].values)[15]
        self.assertEqual(row[6:8], ("Pouze dozorčí a jeden hlídkař", 1))


if __name__ == "__main__":
    unittest.main()
