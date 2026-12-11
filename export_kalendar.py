from calendar import monthrange
from collections import defaultdict
from datetime import date, datetime, time, timedelta

from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from planner import bounds, holiday, people


def add_monthly_grid(book, month, data, status, db, viewer, manager):
    first = date.fromisoformat(month + "-01")
    days = [first.replace(day=i) for i in range(1, monthrange(first.year, first.month)[1] + 1)]
    events = defaultdict(list)

    def add(person, start, end, label):
        while start < end:
            midnight = datetime.combine(start.date() + timedelta(days=1), time())
            stop = min(end, midnight)
            events[person, start.date()].append((
                start.strftime("%H:%M"),
                "24:00" if stop == midnight else stop.strftime("%H:%M"),
                label,
                (stop - start).total_seconds() / 3600,
            ))
            start = stop

    for shift in data["shifts"]:
        start, end = bounds(shift["day"], shift["kind"])
        for person in people(shift):
            add(person, start, end, "HS" if shift["kind"] == "D" else "N")
        if shift.get("pds"):
            add(shift["pds"], start, end, "PDS")

    for row in db.execute(
        "SELECT * FROM training WHERE start LIKE ? AND (? OR person=?)",
        (month + "-%", manager, viewer),
    ):
        add(row["person"], datetime.fromisoformat(row["start"]),
            datetime.fromisoformat(row["end"]), "Výcvik")

    for row in db.execute(
        "SELECT * FROM leaves WHERE day LIKE ? AND (? OR person=?)",
        (month + "-%", manager, viewer),
    ):
        day = date.fromisoformat(row["day"])
        label = "Dovolená" if dict(row).get("leave_type") == "vacation" else "Volno"
        if row["kind"] == "all":
            events[row["person"], day].append(("", "", label, None))
        else:
            start, end = bounds(row["day"], row["kind"])
            events[row["person"], day].append((
                start.strftime("%H:%M"), end.strftime("%H:%M"), label, None,
            ))

    names = {}
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='employees'").fetchone():
        names = dict(db.execute("SELECT code, name FROM employees"))

    grid = book.create_sheet("Měsíční přehled", 0)
    book.active = 0
    grid.freeze_panes = "B4"
    grid.sheet_view.showGridLines = False
    grid.column_dimensions["A"].width = 23
    grid.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(days) + 1)
    grid["A1"] = f"Rozpis směn · {first:%m/%Y} · {status}"
    grid["A1"].font = Font(bold=True, size=14)
    grid["A2"] = "Hlídkař"
    grid["A3"] = "Součet hodin"
    grid.print_title_rows = "1:3"
    grid.sheet_properties.pageSetUpPr.fitToPage = True
    grid.page_setup.orientation = "landscape"
    grid.page_setup.paperSize = grid.PAPERSIZE_A3
    grid.page_setup.fitToWidth = 1
    grid.page_setup.fitToHeight = 0

    colors = {"HS": "92D050", "N": "A65313", "PDS": "9BC2E6",
              "Výcvik": "D9E1F2", "Dovolená": "FFFF00", "Volno": "FFFF00"}
    border = Side(style="thin", color="4D4D4D")
    marked = {day for day in days if day.weekday() >= 5 or holiday(day)}
    for column, day in enumerate(days, 2):
        grid.column_dimensions[get_column_letter(column)].width = 9
        for row, value in ((2, day.day), (3, ("Po", "Út", "St", "Čt", "Pá", "So", "Ne")[day.weekday()])):
            cell = grid.cell(row, column, value)
            cell.font = Font(bold=True, size=9)
            cell.alignment = Alignment(horizontal="center")
            cell.fill = PatternFill("solid", fgColor="FFFF00" if day in marked else "E2E8EB")

    for index, person_row in enumerate(data["summary"]):
        person = person_row["person"]
        top = 4 + index * 4
        name = grid.cell(top, 1, names.get(person, person))
        name.data_type = "s"
        name.font = Font(bold=True)
        grid.cell(top + 3, 1, person_row["hours"])
        for offset in range(4):
            grid.cell(top + offset, 1).fill = PatternFill("solid", fgColor="EBF1DE")

        for column, day in enumerate(days, 2):
            entries = sorted(events[person, day], key=lambda item: (not item[0], item[0]))
            night_only = False
            if entries and all(item[2] in ("HS", "N", "PDS") for item in entries):
                morning = next((end for start, end, _, _ in entries if start == "00:00"), "")
                evening = next((start for start, end, _, _ in entries if end == "24:00"), "")
                if morning or evening:
                    label = "PDS" if any(item[2] == "PDS" for item in entries) else "N"
                    night_only = label == "N"
                    start, end = (morning, evening) if morning and evening else (evening, morning)
                    entries = [(start, end, label, sum(item[3] for item in entries))]

                entries = [
                    (
                        start.lstrip("0").replace(":", ",") if start else "",
                        end.lstrip("0").replace(":", ",") if end else "",
                        label,
                        hours,
                    )
                    for start, end, label, hours in entries
                ]
            for offset in range(4):
                cell = grid.cell(top + offset, column)
                if offset == 3 and len(entries) == 1 and entries[0][3] is not None:
                    cell.value = entries[0][3]
                    cell.number_format = "0.00"
                elif entries:
                    cell.value = "\n".join(
                        f"{item[offset]:.2f}" if isinstance(item[offset], (int, float))
                        else item[offset] or "" for item in entries
                    )
                if night_only and offset == 2:
                    cell.value = None
                cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
                cell.border = Border(left=border, right=border, bottom=border if offset == 3 else None)
                label = entries[0][2] if offset == 2 and entries else None
                color = colors.get(label, "FFFF00" if day in marked else "FFFFFF")
                cell.fill = PatternFill("solid", fgColor=color)
                cell.font = Font(size=9, color="FFFFFF" if label == "N" else "000000")
                row = grid.row_dimensions[top + offset]
                row.height = max(row.height or 14, 14 * len(entries))
