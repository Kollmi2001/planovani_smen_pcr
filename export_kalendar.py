from calendar import monthrange
from collections import defaultdict
from datetime import date, datetime, time, timedelta

from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from planner import bounds, holiday, people


COLORS = {
    "HS": "92D050", "N": "984807", "PDS": "00B0F0", "PDS-N": "DA9694", "IMZ": "FFFFFF",
    "ŘD": "FF0000", "volno": "FFFF00", "nah.voln": "9BC2E6",
}


def fill(color):
    return PatternFill("solid", fgColor=color)


def add_event(events, person, start, end, label):
    while start < end:
        midnight = datetime.combine(start.date() + timedelta(days=1), time())
        stop = min(end, midnight)
        events[person, start.date()].append((
            start.hour + start.minute / 100,
            24 if stop == midnight else stop.hour + stop.minute / 100,
            label,
            (stop - start).total_seconds() / 3600,
        ))
        start = stop


def add_monthly_grid(book, month, data, status, db, viewer, manager):
    first = date.fromisoformat(month + "-01")
    days = [first.replace(day=n) for n in range(1, monthrange(first.year, first.month)[1] + 1)]
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    names = {}
    if "employees" in tables:
        for row in db.execute("SELECT * FROM employees"):
            member = dict(row)
            if member.get("code") and member.get("name"):
                names[member["code"]] = member["name"]
    for row in db.execute("SELECT * FROM patrol"):
        member = dict(row)
        name = member.get("display_name") or member.get("name")
        if name:
            names[member["code"]] = name

    events = defaultdict(list)
    for shift in data["shifts"]:
        start, end = bounds(shift["day"], shift["kind"])
        for person in people(shift):
            add_event(events, person, start, end, "HS" if shift["kind"] == "D" else "N")
        if shift.get("pds"):
            label = "PDS-N" if shift["kind"] == "N" else "PDS"
            add_event(events, shift["pds"], start, end, label)

    period_end = (days[-1] + timedelta(days=1)).isoformat()
    for table, label in (("training", "IMZ"), ("overtime_leave", "nah.voln")):
        if table not in tables:
            continue
        rows = db.execute(
            f"SELECT person, start, end FROM {table} WHERE start < ? AND end > ? AND (? OR person = ?)",
            (period_end, first.isoformat(), manager, viewer),
        )
        for row in rows:
            add_event(events, row["person"], datetime.fromisoformat(row["start"]),
                      datetime.fromisoformat(row["end"]), label)

    for row in db.execute(
        "SELECT * FROM leaves WHERE day LIKE ? AND (? OR person = ?)",
        (month + "-%", manager, viewer),
    ):
        leave = dict(row)
        vacation = leave.get("leave_type") == "vacation"
        label = "ŘD" if vacation else "volno"
        day = date.fromisoformat(leave["day"])
        if leave["kind"] == "all":
            record = (7, 15, label, 7.5) if vacation else (None, None, label, None)
            events[leave["person"], day].append(record)
        else:
            start, end = bounds(leave["day"], leave["kind"])
            add_event(events, leave["person"], start, end, label)

    grid = book.create_sheet("Měsíční přehled", 0)
    book.active = 0
    grid.sheet_view.showGridLines = False
    grid.sheet_view.zoomScale = 115
    grid.freeze_panes = "B2"
    grid.column_dimensions["A"].width = 13
    grid["A1"] = data["fund"]
    grid["A1"].comment = Comment(f"{month} · {status}", "Rozpis")
    grid["A1"].font = Font(bold=True, size=11)
    grid["A1"].alignment = Alignment(horizontal="center")
    line = Side(style="thin", color="000000")

    def day_color(day):
        if holiday(day):
            return "FFC000"
        return "FFFF00" if day.weekday() >= 5 else "FFFFFF"

    for column, day in enumerate(days, 2):
        grid.column_dimensions[get_column_letter(column)].width = 6.71
        cell = grid.cell(1, column, day.day)
        cell.fill = fill(day_color(day))
        cell.alignment = Alignment(horizontal="center")
        cell.border = Border(left=line, right=line, bottom=line)

    priority_names = (
        "Čagánková", "Pastušek", "Janča", "Kollmann",
        "Tahal", "Koláčková", "Bilíček", "Stehlík",
    )
    positions = {name.casefold(): index for index, name in enumerate(priority_names)}

    def export_position(person):
        code = person["person"]
        name = str(names.get(code) or code).strip().casefold()
        return positions.get(name, len(positions))

    ordered_summary = sorted(data["summary"], key=export_position)
    for index, person in enumerate(ordered_summary):
        code = person["person"]
        top = 2 + index * 4
        grid.merge_cells(start_row=top, start_column=1, end_row=top + 1, end_column=1)
        name = grid.cell(top, 1, names.get(code, code))
        name.data_type = "s"
        name.font = Font(bold=True, size=10)
        name.alignment = Alignment(horizontal="center", vertical="center", shrink_to_fit=True)
        hours_row = top + 3
        last_day_column = get_column_letter(len(days) + 1)
        total = grid.cell(hours_row, 1, f"=SUM(B{hours_row}:{last_day_column}{hours_row})")
        total.number_format = "0.##"
        total.font = Font(bold=True, size=8)

        pprap_letters = {
            "malá": "B", "bartošová": "C", "kříčka": "D",
            "klusáková": "E", "skýpala": "F", "večeřa": "G + H",
            "štipčák": "I",
        }
        surname = str(grid.cell(top, 1).value or "").strip().casefold()
        is_pprap = (
            str(person.get("rank_number")) == "4"
            or str(person.get("rank", "")).strip().lower() == "pprap."
        )
        name_color = "E3DFEC" if is_pprap else "EBF1DE"
        letter = pprap_letters.get(surname) if is_pprap else None
        if letter:
            code_cell = grid.cell(top + 2, 1, letter)
            code_cell.font = Font(bold=True, size=11)
            code_cell.alignment = Alignment(horizontal="left", vertical="center")

        for offset in range(4):
            grid.row_dimensions[top + offset].height = 9.95
            cell = grid.cell(top + offset, 1)
            cell.fill = fill(name_color)
            cell.border = Border(left=line, right=line, bottom=line if offset == 3 else None)

        for column, day in enumerate(days, 2):
            entries = sorted(events[code, day], key=lambda entry: (entry[0] is None, entry[0] or 0))
            for offset, horizontal in enumerate(("left", "right", "center", "right")):
                cell = grid.cell(top + offset, column)
                cell.fill = fill(day_color(day))
                cell.border = Border(left=line, right=line, bottom=line if offset == 3 else None)
                cell.font = Font(size=10)
                cell.alignment = Alignment(horizontal=horizontal, vertical="center", wrap_text=True)
                values = [entry[offset] for entry in entries]
                if entries and all(
                    entry[2] in ("N", "PDS-N") and entry[:2] in ((19, 24), (0, 7))
                    for entry in entries
                ):
                    ends = [entry[1] for entry in entries if entry[0] == 0]
                    starts = [entry[0] for entry in entries if entry[1] == 24]
                    if len(ends) <= 1 and len(starts) <= 1:
                        preceding_night = any(
                            entry[2] in ("N", "PDS-N") and entry[:2] == (19, 24)
                            for entry in events[code, day - timedelta(days=2)]
                        )
                        if ends and starts:
                            upper, lower = ends, starts
                        elif ends and preceding_night:
                            upper, lower = [], ends
                        else:
                            upper, lower = starts or ends, []
                        label = "PDS-N" if any(entry[2] == "PDS-N" for entry in entries) else ""
                        hours = sum(entry[3] for entry in entries)
                        values = (upper, lower, [label], [hours])[offset]
                if offset == 2 and entries:
                    cell.fill = fill(COLORS[entries[0][2]])
                    values = ["" if value == "N" else value for value in values]
                    if all(entry[2] == "volno" for entry in entries):
                        cell.font = Font(size=10, color="FF0000")
                if offset == 2 and "PDS-N" in values:
                    cell.fill = fill(COLORS["PDS-N"])

                if offset in (0, 1) and len(values) == 1 and entries and all(
                    entry[2] in ("N", "PDS-N") and entry[:2] in ((19, 24), (0, 7))
                    for entry in entries
                ):
                    cell.alignment = Alignment(
                        horizontal="right" if values[0] == 19 else "left",
                        vertical="center",
                        wrap_text=True,
                    )
                if offset == 3:
                    daily_hours = [
                        value for value in values if isinstance(value, (int, float))
                    ]
                    cell.value = sum(daily_hours) if daily_hours else None
                    cell.number_format = "0.00"
                    continue

                if len(values) == 1:
                    cell.value = None if values[0] == "" else values[0]
                    if isinstance(cell.value, (int, float)):
                        cell.value = f"{cell.value:.2f}".replace(".", ",")
                elif values:
                    cell.value = "\n".join(
                        f"{value:.2f}".replace(".", ",") if isinstance(value, (int, float))
                        else value or "" for value in values
                    )
                    dimension = grid.row_dimensions[top + offset]
                    dimension.height = max(dimension.height, 9.95 * len(values))

    copy_sheet = book.create_sheet("Ke kopírování")
    copy_sheet.column_dimensions["A"].width = 22
    copy_order = (
        ("Čagánková", ("Helena Leona", "Helena")),
        ("Pastušek", ("Lukáš",)),
        ("Janča", ("Jakub J.",)),
        ("Kollmann", ("Peter",)),
        ("Tahal", ("Jan T.",)),
        ("Koláčková", ("Andrea",)),
        ("Bilíček", ("Filip B.",)),
        ("Stehlík", ("Vítězslav",)),
    )
    remaining_people = list(data["summary"])
    copy_rows = []

    for surname, display_names in copy_order:
        aliases = {name.casefold() for name in (surname, *display_names)}
        match = next(
            (person for person in remaining_people
             if str(names.get(person["person"], person["person"])).strip().casefold() in aliases),
            None,
        )
        copy_rows.append((surname, match["hours"] if match is not None else None))
        if match is not None:
            remaining_people.remove(match)

    for person in remaining_people:
        code = person["person"]
        copy_rows.append((names.get(code, code), person["hours"]))

    for index, (name, hours) in enumerate(copy_rows):
        row = index * 4 + 1
        name_cell = copy_sheet.cell(row, 1, str(name))
        name_cell.data_type = "s"
        if hours is not None:
            value = f"{hours:.2f}".rstrip("0").rstrip(".").replace(".", ",")
            copy_sheet.cell(row + 3, 1, value)

    grid.print_title_rows = "1:1"
    grid.print_area = f"A1:{get_column_letter(len(days) + 1)}{grid.max_row}"
    grid.sheet_properties.pageSetUpPr.fitToPage = True
    grid.page_setup.orientation = "landscape"
    grid.page_setup.paperSize = grid.PAPERSIZE_A3
    grid.page_setup.fitToWidth = 1
    grid.page_setup.fitToHeight = 0
