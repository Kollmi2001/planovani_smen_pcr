from datetime import datetime, time, timedelta
from decimal import Decimal, InvalidOperation


def initialize_overtime(db):
    db.execute("""CREATE TABLE IF NOT EXISTS overtime_balances (
        person TEXT PRIMARY KEY, minutes INTEGER NOT NULL CHECK(minutes >= 0)
    )""")
    db.execute("""CREATE TABLE IF NOT EXISTS overtime_leave (
        id INTEGER PRIMARY KEY, person TEXT NOT NULL, start TEXT NOT NULL,
        end TEXT NOT NULL, minutes INTEGER NOT NULL CHECK(minutes > 0),
        UNIQUE(person, start)
    )""")


def to_minutes(value, allow_zero=False):
    try:
        minutes = Decimal(str(value).replace(",", ".")) * 60
        if not minutes.is_finite() or minutes != minutes.to_integral_value():
            raise ValueError
        if not (0 if allow_zero else 1) <= minutes <= 60_000_000:
            raise ValueError
        return int(minutes)
    except (InvalidOperation, ValueError):
        raise ValueError("Zadejte platný počet hodin s přesností na celé minuty.") from None


def set_balance(db, person, hours):
    db.execute("""INSERT INTO overtime_balances(person, minutes) VALUES (?, ?)
        ON CONFLICT(person) DO UPDATE SET minutes=excluded.minutes""",
        (person, to_minutes(hours, allow_zero=True)))


def overtime_view(db, month):
    balances = {row["person"]: row["minutes"] / 60
                for row in db.execute("SELECT * FROM overtime_balances")}
    entries = db.execute(
        "SELECT * FROM overtime_leave WHERE start LIKE ? ORDER BY start, person",
        (month + "-%",),
    ).fetchall()
    return balances, entries


def change_overtime(db, month, action, form):
    from app import bounds, duty_members, roster_for, staff_for, view_data

    if action == "overtime_remove":
        entry = db.execute("SELECT * FROM overtime_leave WHERE id=? AND start LIKE ?",
                           (int(form["id"]), month + "-%")).fetchone()
        if not entry:
            raise ValueError("Záznam náhradního volna nebyl nalezen.")
        db.execute("DELETE FROM overtime_leave WHERE id=?", (entry["id"],))
        db.execute("UPDATE overtime_balances SET minutes=minutes+? WHERE person=?",
                   (entry["minutes"], entry["person"]))
        return "Náhradní volno odebráno. Hodiny vráceny do zůstatku."

    person = form["person"]
    roster = roster_for(db)
    if person not in roster:
        raise ValueError("Hlídkař nebyl nalezen.")
    if action == "overtime_balance":
        set_balance(db, person, form["overtime_hours"])
        return "Zůstatek přesčasů uložen."

    raw_start = form["overtime_start"]
    start = datetime.fromisoformat(raw_start)
    minutes = to_minutes(form["overtime_hours"])
    if (start.tzinfo is not None or len(raw_start) != 16
            or start.date().isoformat()[:7] != month or minutes > 1440):
        raise ValueError("Vyberte začátek ve zobrazeném měsíci a délku nejvýše 24 hodin.")
    end = start + timedelta(minutes=minutes)
    if end > datetime.combine(start.date() + timedelta(days=1), time()):
        raise ValueError("Čerpání zadejte po jednotlivých dnech.")
    if person not in staff_for(roster, month):
        raise ValueError("Hlídkař není v aktivním týmu.")

    start_text = start.isoformat(timespec="minutes")
    end_text = end.isoformat(timespec="minutes")
    if db.execute("""SELECT 1 FROM overtime_leave
        WHERE person=? AND start<? AND end>?""", (person, end_text, start_text)).fetchone():
        raise ValueError("Překryv s již zadaným náhradním volnem.")

    previous_month = (start.date() - timedelta(days=1)).isoformat()[:7]
    for check_month in {month, previous_month}:
        settings = db.execute("SELECT * FROM months WHERE month=?", (check_month,)).fetchone()
        if not settings:
            continue
        for view in ("", "published"):
            data, _, _ = view_data(db, check_month, settings, True, view)
            for shift in data["shifts"] if data else ():
                if person in duty_members(shift):
                    shift_start, shift_end = bounds(shift["day"], shift["kind"])
                    if start < shift_end and shift_start < end:
                        raise ValueError("Náhradní volno se překrývá s naplánovanou službou.")

    changed = db.execute("""UPDATE overtime_balances SET minutes=minutes-?
        WHERE person=? AND minutes>=?""", (minutes, person, minutes))
    if changed.rowcount != 1:
        raise ValueError("Nedostatečný zůstatek přesčasů.")
    db.execute("INSERT INTO overtime_leave(person, start, end, minutes) VALUES (?, ?, ?, ?)",
               (person, start_text, end_text, minutes))
    return "Náhradní volno zapsáno a hodiny odečteny ze zůstatku."
