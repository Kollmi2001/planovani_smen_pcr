import hmac
import json
import os
import re
import secrets
import sqlite3
from calendar import Calendar, monthrange
from contextlib import contextmanager, asynccontextmanager
from datetime import date, datetime, timedelta
from io import BytesIO
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill

from planner import duty_members, PAIR_LABELS, pair_preference, pair_preferences
from prescasy import change_overtime, initialize_overtime, overtime_view, set_balance
from planner import TEAM, LABEL, MODES, bounds, generate, holiday, people, rank_name, report, roster_for, staff_for

ROOT = Path(__file__).resolve().parent
DB = Path(os.environ.get("HLIDKY_DB", ROOT / "rozpis.sqlite3"))
TZ = ZoneInfo("Europe/Prague")
MODEL = "2026-12"
ROLES = {"admin": "Administrátor", "planovac": "Plánovač"}
DRAFT, FINAL = "Návrh", "Potvrzený rozpis"
MONTHS = "leden únor březen duben květen červen červenec srpen září říjen listopad prosinec".split()


@contextmanager
def database(write=False):
    db = sqlite3.connect(DB, timeout=30)
    db.row_factory = sqlite3.Row
    try:
        if write:
            db.execute("BEGIN IMMEDIATE")
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def now():
    return datetime.now(TZ).isoformat(timespec="seconds")


def demo_today():
    return os.environ.get("HLIDKY_DEMO_DATE", "2026-11-09") or datetime.now(TZ).date().isoformat()


def first_of(month):
    first = date.fromisoformat(month + "-01")
    if str(first)[:7] != month or not 2000 <= first.year <= 2099:
        raise ValueError("Vyberte měsíc v letech 2000 až 2099.")
    return first

def leave_deadline(month):
    return str((first_of(month) - timedelta(days=1)).replace(day=15))

def ensure_month(db, month):
    first = first_of(month)
    deadline = leave_deadline(month)
    db.execute("INSERT OR IGNORE INTO months(month, deadline) VALUES (?, ?)", (month, str(deadline)))
    if not db.execute("SELECT 1 FROM shifts WHERE day=?", (str(first),)).fetchone():
        db.executemany("INSERT INTO shifts(day, kind) VALUES (?, ?)",
                       [(str(first.replace(day=i)), kind)
                        for i in range(1, monthrange(first.year, first.month)[1]+1)
                        for kind in LABEL])


def shifts_for(db, month):
    return [dict(row) for row in db.execute(
        "SELECT * FROM shifts WHERE day BETWEEN ? AND ? ORDER BY day, kind",
        (month+"-01", month+"-31"))]


def save_shifts(db, shifts):
    db.executemany("UPDATE shifts SET p1=:p1,p2=:p2,mode=:mode,locked=:locked,pds=:pds WHERE day=:day AND kind=:kind",
                   [dict(shift, pds=shift.get("pds")) for shift in shifts])


def snapshot(db, month, settings, shifts):
    return {"shifts": shifts, "summary": report(db, month, shifts),
            "fund": settings["fund"], "verified": settings["verified"]}


def publish(db, month, data):
    db.execute("UPDATE months SET status=?,published=? WHERE month=?", (FINAL, json.dumps(data), month))


def initialize():
    with database() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS months (
            month TEXT PRIMARY KEY, deadline TEXT NOT NULL, fund INTEGER NOT NULL DEFAULT 160,
            status TEXT NOT NULL DEFAULT 'Návrh', verified TEXT, published TEXT
        );
        CREATE TABLE IF NOT EXISTS shifts (
            day TEXT NOT NULL, kind TEXT NOT NULL, p1 TEXT, p2 TEXT,
            mode TEXT NOT NULL DEFAULT 'normal', locked INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY(day,kind)
        );
        CREATE TABLE IF NOT EXISTS leaves (
            person TEXT NOT NULL, day TEXT NOT NULL, kind TEXT NOT NULL, submitted TEXT NOT NULL,
            PRIMARY KEY(person,day,kind)
        );
        CREATE TABLE IF NOT EXISTS training (
            id INTEGER PRIMARY KEY, person TEXT NOT NULL, start TEXT NOT NULL, end TEXT NOT NULL,
            UNIQUE(person,start,end)
        );
        CREATE TABLE IF NOT EXISTS employees (
            code TEXT PRIMARY KEY, name TEXT NOT NULL,
            rank TEXT NOT NULL, role TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS patrol (
            code TEXT PRIMARY KEY, rank INTEGER NOT NULL CHECK(rank BETWEEN 1 AND 99),
            start_month TEXT NOT NULL, end_month TEXT, inactive_from TEXT
        );
        CREATE TABLE IF NOT EXISTS pair_preferences (
            first_code TEXT NOT NULL, second_code TEXT NOT NULL,
            preference TEXT NOT NULL CHECK(preference IN ('prefer', 'avoid', 'block')),
            PRIMARY KEY(first_code, second_code), CHECK(first_code < second_code)
        );
        CREATE TABLE IF NOT EXISTS sessions (
            token TEXT PRIMARY KEY, user TEXT NOT NULL
        );
        """)
        db.execute("BEGIN IMMEDIATE")
        initialize_overtime(db)
        if not any(row["name"] == "pds" for row in db.execute("PRAGMA table_info(shifts)")):
            db.execute("ALTER TABLE shifts ADD COLUMN pds TEXT")
        if db.execute("PRAGMA user_version").fetchone()[0] == 0:
            db.executemany("INSERT INTO patrol(code,rank,start_month,end_month) VALUES (?,?,?,?)", [
                (code, 4 if code in "ABCD" else 3, "2026-11" if code == "L" else "2000-01",
                 "2027-01" if code == "L" else None) for code in TEAM
            ])
            db.execute("PRAGMA user_version=1")
        if db.execute("PRAGMA user_version").fetchone()[0] == 1:
            db.execute("""
                ALTER TABLE leaves ADD COLUMN leave_type TEXT NOT NULL
                DEFAULT 'request' CHECK (leave_type IN ('request', 'vacation'))
            """)
            db.execute("PRAGMA user_version=2")
        if db.execute("SELECT 1 FROM months WHERE month=?", (MODEL,)).fetchone():
            return
        ensure_month(db, MODEL)
        db.executemany("INSERT INTO leaves(person, day, kind, submitted) VALUES (?,?,?,?)", [
            ("A", "2026-12-05", "all", "2026-11-06"),
            ("E", "2026-12-12", "N", "2026-11-07"),
            ("H", "2026-12-24", "all", "2026-11-08"),
        ])
        db.executemany("INSERT INTO training(person,start,end) VALUES (?,?,?)", [
            ("B", "2026-12-08T08:00", "2026-12-08T16:00"),
            ("F", "2026-12-15T08:00", "2026-12-15T16:00"),
        ])
        save_shifts(db, generate(db, MODEL, shifts_for(db, MODEL), 160))
        db.execute("UPDATE months SET verified=? WHERE month=?", (now(), MODEL))


@asynccontextmanager
async def lifespan(app):
    initialize()
    yield


app = FastAPI(title="Rozpis hlídek", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=ROOT/"static"), name="static")
templates = Jinja2Templates(directory=ROOT/"templates")
templates.env.filters["datum"] = lambda value: date.fromisoformat(value).strftime("%d.%m.%Y")


def admin_password():
    password = os.environ.get("HLIDKY_ADMIN_PASSWORD", "")
    return password if password and password != "hlidky-demo" else ""


def admin_signature(nonce, password):
    return hmac.digest(password.encode(), nonce.encode(), "sha256").hex()


def can_manage_pairs(user):
    nonce, _, signature = user["token"].partition(".")
    password = admin_password()
    return (user["user"] == "admin" and bool(password)
            and secrets.compare_digest(signature, admin_signature(nonce, password)))


GUARD_ACCOUNT = "hlidkova_sluzba"


def session(request, db):
    return db.execute(
        "SELECT * FROM sessions WHERE token=? AND user IN (?, ?, ?)",
        (request.cookies.get("hlidky_session", ""), "admin", "planovac", GUARD_ACCOUNT),
    ).fetchone()


def redirect(month=MODEL, message="", view=""):
    from urllib.parse import urlencode
    return RedirectResponse("/?" + urlencode({"month": month, "message": message, "view": view}), 303)


def view_data(db, month, settings, manager, view):
    if (not manager or view == "published") and settings["published"]:
        return json.loads(settings["published"]), FINAL, "published"
    if not manager or view == "published":
        return None, "Čeká na potvrzení", "published"
    return snapshot(db, month, settings, shifts_for(db, month)), settings["status"], ""


def employee_names(db):
    return dict(db.execute("SELECT code, name FROM employees").fetchall())


def names_in_schedule_text(value, names):
    return re.sub(
        r"(?<![A-Z0-9-])(?:HL-\d+|H-[A-F0-9]{10})(?![A-Z0-9-])",
        lambda match: names.get(match.group(), match.group()),
        value,
    )


def group_leave_days(leaves):
    groups = []
    latest = {}

    for leave in sorted(leaves, key=lambda row: row["day"]):
        leave_type = leave.get("leave_type", "request")
        key = (leave["person"], leave["kind"], leave_type)
        day = date.fromisoformat(leave["day"])
        group = latest.get(key)
        if group and day - date.fromisoformat(group["end"]) == timedelta(days=1):
            group["end"] = leave["day"]
            group["days"].append(leave)
        else:
            group = {
                "person": leave["person"], "kind": leave["kind"],
                "type": leave_type, "start": leave["day"], "end": leave["day"],
                "days": [leave],
            }
            groups.append(group)
            latest[key] = group
    return groups


@app.get("/")
def index(request: Request, month: str = MODEL, message: str = "", view: str = ""):
    try:
        first = first_of(month)
    except ValueError:
        return redirect(message="Neplatný měsíc.")
    with database(write=True) as db:
        user = session(request, db)
        if not user:
            return templates.TemplateResponse(request=request, name="login.html",
                                              context={"month": month, "message": message, "team": roster_for(db), "employee_names": employee_names(db)})
        ensure_month(db, month)
        settings = db.execute("SELECT * FROM months WHERE month=?", (month,)).fetchone()
        manager = user["user"] in ROLES
        roster = roster_for(db)
        guard_preview = user["user"] == "hlidkova_sluzba" and (
            view == "draft" or not settings["published"]
        )
        if guard_preview:
            data, _, _ = view_data(db, month, settings, True, "")
            data = dict(data, shifts=[dict(shift, issues=[]) for shift in data["shifts"]])
            status, view = "Předběžný rozpis", "draft"
        else:
            data, status, view = view_data(db, month, settings, manager, view)
        show_preferences = can_manage_pairs(user)
        employee_directory = []
        if manager and db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='employees'"
        ).fetchone():
            employee_directory = db.execute(
                "SELECT code, name, rank, role FROM employees ORDER BY code"
            ).fetchall()
        calendar = {}
        for shift in data["shifts"] if data else []:
            calendar.setdefault(shift["day"], []).append(shift)
        leaves = [dict(row) for row in db.execute(
            "SELECT * FROM leaves WHERE day LIKE ? AND (? OR person=?) ORDER BY day, person",
            (month+"-%", manager, user["user"]))]
        training = db.execute("SELECT * FROM training WHERE start LIKE ? ORDER BY start", (month+"-%",)).fetchall()
        display_names = employee_names(db)
        overtime_balances, overtime_entries = overtime_view(db, month) if manager else ({}, [])
        return templates.TemplateResponse(request=request, name="index.html", context={
            "overtime_balances": overtime_balances, "overtime_entries": overtime_entries,
            "month": month, "month_name": MONTHS[first.month-1].capitalize(), "year": first.year,
            "previous": str(first-timedelta(days=1))[:7], "following": str(first.replace(day=28)+timedelta(days=4))[:7],
            "weeks": Calendar().monthdatescalendar(first.year, first.month), "first": first,
            "employee_directory": employee_directory,
            "employee_names": display_names,
            "calendar": calendar, "leaves": leaves, "leave_groups": group_leave_days(leaves), "training": training, "data": data, "status": status,
            "user": user, "manager": manager, "editable": manager and not view, "view": view,
            "settings": settings, "label": LABEL, "modes": MODES, "holiday": holiday,
            "staff": staff_for(roster, month), "roster": roster, "rank_name": rank_name, "rank_number": rank_number, "role": ROLES.get(user["user"], "Hlídková služba"),
            "pair_settings": pair_preferences(db) if show_preferences else None,
            "pair_labels": PAIR_LABELS,
            "people": people, "today": demo_today(),
            "message": names_in_schedule_text(message, employee_names(db)),
            "schedule_text": lambda value: names_in_schedule_text(value, display_names),

            "leave_deadline": leave_deadline(month),
            "gaps": sum(s["missing"] for s in data["shifts"]) if data else 0,
            "conflicts": sum(bool(s["issues"]) for s in data["shifts"]) if data else 0,
        })


@app.post("/login")
async def login(request: Request):
    form = await request.form()
    user = form.get("user", "")
    month = form.get("month", MODEL)
    token = secrets.token_urlsafe(32)
    with database(write=True) as db:
        if user not in ROLES and user != GUARD_ACCOUNT:
            return redirect(month, "Nesprávný účet nebo heslo.")
        password = admin_password() if user == "admin" else ""
        if not secrets.compare_digest(str(form.get("password", "")).encode(),
                                      (password or "hlidky-demo").encode()):
            return redirect(month, "Nesprávný účet nebo heslo.")
        if password:
            token += "." + admin_signature(token, password)
        old = session(request, db)
        if old:
            db.execute("DELETE FROM sessions WHERE token=?", (old["token"],))
        db.execute("INSERT INTO sessions VALUES (?,?)", (token, user))
    response = redirect(month)
    response.set_cookie("hlidky_session", token, httponly=True, samesite="strict")
    return response


def input_day(value, month):
    parsed = date.fromisoformat(value)
    if str(parsed) != value or value[:7] != month:
        raise ValueError("Datum musí patřit do zobrazeného měsíce.")
    return parsed


@app.post("/change")
async def change(request: Request):
    form = await request.form()
    section = form.get("sekce", "")

    def redirect_after_change(*args, **kwargs):
        from urllib.parse import urlencode

        response = redirect(*args, **kwargs)
        if section in ("rozpis", "volno", "hodiny", "sprava"):
            location = response.headers["location"]
            separator = "&" if "?" in location else "?"
            response.headers["location"] = location + separator + urlencode({"sekce": section})
        return response

    month = form.get("month", MODEL)
    action = form.get("action")
    try:
        first_of(month)
        with database(write=True) as db:
            user = session(request, db)
            if not user:
                raise HTTPException(401, "Nejdřív se přihlaste.")
            if not secrets.compare_digest(user["token"], form.get("csrf", "")):
                raise HTTPException(403, "Neplatný požadavek.")
            manager = user["user"] in ROLES
            if not manager and action != "logout":
                raise HTTPException(403, "Tato změna vyžaduje oprávnění plánovače.")
            if action == "logout":
                db.execute("DELETE FROM sessions WHERE token=?", (user["token"],))
                response = redirect_after_change(month)
                response.delete_cookie("hlidky_session")
                return response
            if action == "pair_preference":
                if not can_manage_pairs(user):
                    raise HTTPException(403, "Tato změna vyžaduje oprávnění administrátora.")
                update_pair_preference(db, form)
                return redirect_after_change(month, "Preference dvojice uložena.")
            ensure_month(db, month)
            if action == "leave_grid":
                if not manager:
                    raise HTTPException(403, "Mřížku mění plánovač nebo administrátor.")
                grid_type = form.get("grid_type")
                if grid_type not in ("leave", "vacation", "training", "remove_leave_grid", "remove_training_grid"):
                    raise ValueError("Vyberte typ záznamu.")
                selected = set(form.getlist("grid_cell"))
                if not selected or len(selected) > 31 * 250:
                    raise ValueError("Vyberte dny, které chcete zapsat.")
                if grid_type == "vacation":
                    columns = {row["name"] for row in db.execute("PRAGMA table_info(leaves)")}
                    if "leave_type" not in columns:
                        raise ValueError("Tato verze databáze nerozlišuje dovolenou.")
                for cell in sorted(selected):
                    person, separator, day = cell.rpartition("|")
                    if not separator or not person:
                        raise ValueError("Neplatný výběr v mřížce.")
                    input_day(day, month)
                    if grid_type == "remove_training_grid":
                        rows = db.execute(
                            "SELECT id FROM training WHERE person=? AND substr(start, 1, 10)=?",
                            (person, day),
                        ).fetchall()
                        if not rows:
                            raise ValueError(f"Pro {day} není zadaný výcvik.")
                        for row in rows:
                            apply_change(db, month, "remove_training", {"id": row["id"]},
                                         user["user"], manager)
                        continue
                    if grid_type == "remove_leave_grid":
                        rows = db.execute(
                            "SELECT kind FROM leaves WHERE person=? AND day=?",
                            (person, day),
                        ).fetchall()
                        if not rows:
                            raise ValueError(f"Pro {day} není zadané volno ani dovolená.")
                        for row in rows:
                            fields = {"person": person, "day": day, "kind": row["kind"]}
                            apply_change(db, month, "remove_leave", fields, user["user"], manager)
                        continue
                    if grid_type == "training":
                        fields = {"person": person, "start": day + "T07:00"}
                        apply_change(db, month, "training", fields, user["user"], manager)
                    else:
                        if db.execute(
                            "SELECT 1 FROM leaves WHERE person=? AND day=?", (person, day)
                        ).fetchone():
                            raise ValueError(f"Pro {day} už je zadané volno. Obnovte přehled.")
                        fields = {"person": person, "day": day, "start_day": day,
                                  "end_day": day, "day_to": day, "kind": "all"}
                        if grid_type == "vacation":
                            fields["leave_type"] = "vacation"
                        apply_change(db, month, "leave", fields, user["user"], manager)
                        if grid_type == "vacation":
                            db.execute(
                                "UPDATE leaves SET leave_type='vacation' WHERE person=? AND day=? AND kind='all'",
                                (person, day),
                            )
                return redirect_after_change(month, f"Zapsáno položek: {len(selected)}.")
            message = apply_change(db, month, action, form, user["user"], manager)
        return redirect_after_change(month, message)
    except (ValueError, KeyError) as error:
        return redirect_after_change(month, str(error))


def update_pair_preference(db, form):
    first, second = sorted((form["first_code"], form["second_code"]))
    preference = form["preference"]
    roster = roster_for(db)
    if first == second or first not in roster or second not in roster:
        raise ValueError("Vyberte dva různé hlídkaře.")
    if preference == "neutral":
        db.execute("DELETE FROM pair_preferences WHERE first_code=? AND second_code=?",
                   (first, second))
    elif preference in PAIR_LABELS:
        db.execute("""
            INSERT INTO pair_preferences VALUES (?,?,?)
            ON CONFLICT(first_code, second_code) DO UPDATE SET preference=excluded.preference
        """, (first, second, preference))
    else:
        raise ValueError("Neplatná preference dvojice.")


def check_pair(pair, preferences):
    if pair_preference(pair, preferences) == "block":
        raise ValueError("Toto obsazení nelze uložit. Obraťte se na administrátora.")


def apply_change(db, month, action, form, user, manager):
    if action in ("overtime_balance", "overtime_add", "overtime_remove"):
        if not manager:
            raise ValueError("Přesčasy smí upravovat plánovač nebo administrátor.")
        return change_overtime(db, month, action, form)
    leave_end = form.get("leave_end")
    if action == "leave" and leave_end:
        input_day(form["day"], month)
        day = date.fromisoformat(form["day"])
        last = date.fromisoformat(leave_end)
        if last < day:
            raise ValueError("Konec dovolené nesmí být před začátkem.")

        entry = dict(form)
        entry.pop("leave_end")
        if entry.get("leave_type") == "vacation":
            entry["kind"] = "all"
        count = (last - day).days + 1
        for offset in range(count):
            entry["day"] = (day + timedelta(days=offset)).isoformat()
            entry_month = entry["day"][:7]
            ensure_month(db, entry_month)
            apply_change(db, entry_month, action, entry, user, manager)
        return f"Uloženo volna: {count} dnů."

    settings = db.execute("SELECT * FROM months WHERE month=?", (month,)).fetchone()
    if action in ("add_patrol", "rank_patrol", "archive_patrol", "restore_patrol", "delete_patrol"):
        return update_patrol(db, month, action, form)
    staff = staff_for(roster_for(db), month)
    if action in ("leave", "remove_leave"):
        person = form.get("person") if manager else user
        day, kind = form["day"], form["kind"]
        input_day(day, month)
        if person not in staff or kind not in (*LABEL, "all"):
            raise ValueError("Neplatný hlídkař nebo časový blok.")
        if user != "admin" and (settings["published"] or demo_today() > leave_deadline(month)):
            raise ValueError("Hlášení volna je uzavřené. Po potvrzení změnu směny řeší plánovač.")
        if action == "leave":
            leave_type = form.get("leave_type", "request")
            if leave_type not in ("request", "vacation"):
                raise ValueError("Vyberte platný typ volna.")
            db.execute(
                """
                INSERT INTO leaves(person, day, kind, submitted, leave_type)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(person, day, kind) DO UPDATE SET
                    leave_type=excluded.leave_type
                """,
                (person, day, kind, demo_today(), leave_type),
            )
        else:
            db.execute("DELETE FROM leaves WHERE person=? AND day=? AND kind=?", (person, day, kind))
    elif action == "settings":
        fund = int(form["fund"])
        deadline = str(date.fromisoformat(form["deadline"]))
        if not 0 <= fund <= 744:
            raise ValueError("Fond musí být v rozsahu 0 až 744 hodin.")
        db.execute("UPDATE months SET fund=?,deadline=? WHERE month=?", (fund, deadline, month))
    elif action == "training":
        person = form["person"]
        start = datetime.fromisoformat(form["start"])
        if start.tzinfo or person not in staff:
            raise ValueError("Neplatný hlídkař nebo čas výcviku.")
        input_day(str(start.date()), month)
        db.execute("INSERT OR IGNORE INTO training(person,start,end) VALUES (?,?,?)",
                   (person, start.isoformat(timespec="minutes"), (start+timedelta(hours=8)).isoformat(timespec="minutes")))
    elif action == "remove_training":
        db.execute("DELETE FROM training WHERE id=? AND start LIKE ?", (int(form["id"]), month+"-%"))
    elif action == "pds":
        day, kind = form["day"], form["kind"]
        input_day(day, month)
        if kind not in LABEL:
            raise ValueError("Neplatný blok PDS.")
        person = form.get("pds") or None
        roster = roster_for(db)
        if person and (person not in staff or roster[person]["rank"] != 4):
            raise ValueError("PDS smí sloužit pouze aktivní hlídkař s hodností 4.")
        db.execute("UPDATE shifts SET pds=? WHERE day=? AND kind=?", (person, day, kind))
    elif action == "shift":
        day, kind, mode = form["day"], form["kind"], form["mode"]
        input_day(day, month)
        p1, p2 = form.get("p1") or None, form.get("p2") or None
        if mode not in MODES or kind not in LABEL:
            raise ValueError("Neplatná směna nebo režim.")
        if any(p not in staff for p in (p1, p2) if p) or (p1 and p1 == p2):
            raise ValueError("Vyberte různé hlídkaře z týmu.")
        if mode != "normal" and p1 and p2:
            raise ValueError("V režimu s dozorčím vyberte nejvýše jednoho hlídkaře.")
        check_pair([person for person in (p1, p2) if person], pair_preferences(db))
        db.execute("UPDATE shifts SET p1=?,p2=?,mode=?,locked=? WHERE day=? AND kind=?",
                   (p1, p2, mode, int(form.get("locked") == "1"), day, kind))
    elif action == "swap":
        first_day, second_day = form["first_day"], form["second_day"]
        input_day(first_day, month)
        input_day(second_day, month)
        first_kind, second_kind = form["first_kind"], form["second_kind"]
        first_person, second_person = form["first_person"], form["second_person"]
        first_key, second_key = (first_day, first_kind), (second_day, second_kind)
        if first_key == second_key or first_person == second_person:
            raise ValueError("Vyberte dvě různé směny a dva různé hlídkaře.")
        shifts = {(s["day"], s["kind"]): s for s in shifts_for(db, month)}
        first_shift, second_shift = shifts.get(first_key), shifts.get(second_key)
        if not first_shift or not second_shift:
            raise ValueError("Vyberte platné směny.")
        for shift, outgoing, incoming in ((first_shift, first_person, second_person),
                                          (second_shift, second_person, first_person)):
            if outgoing not in people(shift) or incoming in duty_members(shift):
                raise ValueError("Zkontrolujte obsazení obou směn před výměnou.")
            position = "p1" if shift["p1"] == outgoing else "p2"
            shift[position] = incoming
        preferences = pair_preferences(db)
        for shift in (first_shift, second_shift):
            check_pair(people(shift), preferences)
        save_shifts(db, [first_shift, second_shift])
    elif action == "clear_draft":
        if settings["status"] != DRAFT:
            raise ValueError("Vymazat lze pouze pracovní návrh.")
        db.execute(
            """
            UPDATE shifts
            SET p1=NULL, p2=NULL, pds=NULL, mode='normal', locked=0
            WHERE day BETWEEN ? AND ?
            """,
            (month + "-01", month + "-31"),
        )
        db.execute("UPDATE months SET verified=NULL WHERE month=?", (month,))
        return "Pracovní návrh tohoto měsíce byl vymazán."
    elif action == "generate":
        shifts = shifts_for(db, month)
        save_shifts(db, generate(db, month, shifts, settings["fund"]))
        db.execute("UPDATE months SET status=? WHERE month=?", (DRAFT, month))
    elif action != "confirm":
        raise ValueError("Neznámá změna.")
    if action in ("shift", "pds", "swap"):
        affected_days = {form.get(key) for key in ("day", "first_day", "second_day")}
        checked = snapshot(db, month, settings, shifts_for(db, month))
        for shift in checked["shifts"]:
            if shift["day"] in affected_days and any(
                "překryv s náhradním volnem" in issue for issue in shift["issues"]
            ):
                raise ValueError("Obsazení se překrývá s náhradním volnem.")
    db.execute("UPDATE months SET verified=? WHERE month=?", (now(), month))
    settings = db.execute("SELECT * FROM months WHERE month=?", (month,)).fetchone()
    if action == "confirm" or settings["status"] == FINAL:
        data = snapshot(db, month, settings, shifts_for(db, month))
        conflict = next((s for s in data["shifts"] if s["issues"]), None)
        if conflict:
            day = date.fromisoformat(conflict["day"]).strftime("%d.%m.%Y")
            details = ", ".join(conflict["issues"])
            raise ValueError(f"Potvrzený rozpis musí být bez kolizí. {day} · "
                             f"{LABEL[conflict['kind']]} · {details}. Opravte návrh nebo změnu.")
        if action in ("confirm", "shift", "swap"):
            preferences = pair_preferences(db)
            for shift in data["shifts"]:
                check_pair(people(shift), preferences)
        publish(db, month, data)
    return {
        "generate": "Návrh vygenerován. Zamčené směny zůstaly zachované.",
        "confirm": "Rozpis potvrzen a zpřístupněn hlídkařům.",
        "leave": "Volno uloženo.", "remove_leave": "Volno odebráno.",
    }.get(action, "Změna uložena a rozpis znovu ověřen.")


def update_patrol(db, month, action, form):
    if action == "add_patrol" and "name" in form:
        name = " ".join(form["name"].split())
        role = form.get("role", "").strip()
        rank = input_rank(form["rank"])
        if not name or len(name) > 80 or len(role) > 80:
            raise ValueError("Zadejte jméno a nejvýše 80 znaků na pole.")
        code = "H-" + secrets.token_hex(5).upper()
        while db.execute(
            "SELECT code FROM patrol WHERE code=? UNION SELECT code FROM employees WHERE code=?",
            (code, code),
        ).fetchone():
            code = "H-" + secrets.token_hex(5).upper()
        db.execute("INSERT INTO patrol(code,rank,start_month) VALUES (?,?,?)",
                   (code, rank, month))
        db.execute("INSERT INTO employees(code,name,rank,role) VALUES (?,?,?,?)",
                   (code, name, rank_name(rank), role))
        if form.get("overtime_hours"):
            set_balance(db, code, form["overtime_hours"])
        return f"Hlídkař {name} přidán do týmu od {month}."

    code = form["code"].strip().upper()
    if not re.fullmatch(r"[A-Z0-9][A-Z0-9-]{0,11}", code):
        raise ValueError("Kód hlídkaře musí mít 1 až 12 znaků. Použijte písmena A–Z, číslice nebo pomlčku.")
    member = db.execute("SELECT * FROM patrol WHERE code=?", (code,)).fetchone()
    if action == "add_patrol":
        if member:
            raise ValueError("Tento kód už používá jiný hlídkař.")
        db.execute("INSERT INTO patrol(code,rank,start_month) VALUES (?,?,?)",
                   (code, input_rank(form["rank"]), month))
        return f"Hlídkař {code} přidán do týmu od {month}."
    if not member:
        raise ValueError("Hlídkař nebyl nalezen.")
    if action == "rank_patrol":
        db.execute("UPDATE patrol SET rank=? WHERE code=?", (input_rank(form["rank"]), code))
        return f"Hodnost hlídkaře {code} uložena."
    if action == "archive_patrol":
        db.execute("UPDATE patrol SET inactive_from=? WHERE code=?", (month, code))
        return f"Hlídkař {code} vyřazen z plánování od {month}. Stávající obsazení zůstalo uložené."
    if action == "restore_patrol":
        db.execute("UPDATE patrol SET inactive_from=NULL WHERE code=?", (code,))
        return f"Vyřazení hlídkaře {code} zrušeno."
    references = db.execute("""
        SELECT 1 FROM shifts WHERE p1=? OR p2=? OR pds=?
        UNION ALL SELECT 1 FROM leaves WHERE person=?
        UNION ALL SELECT 1 FROM training WHERE person=?
        LIMIT 1
    """, (code, code, code, code, code)).fetchone()
    published = (json.loads(row["published"]) for row in db.execute(
        "SELECT published FROM months WHERE published IS NOT NULL"))
    if references or any(any(item["person"] == code for item in data["summary"])
                         or any(code in duty_members(shift) for shift in data["shifts"])
                         for data in published):
        raise ValueError(f"Hlídkaře {code} eviduje rozpis, volno nebo výcvik. Pro odebrání z plánování použijte Vyřadit.")
    db.execute("DELETE FROM sessions WHERE user=?", (code,))
    db.execute("DELETE FROM pair_preferences WHERE first_code=? OR second_code=?", (code, code))
    db.execute("DELETE FROM employees WHERE code=?", (code,))
    if db.execute("SELECT 1 FROM overtime_leave WHERE person=?", (code,)).fetchone():
        raise ValueError("Hlídkař má evidované náhradní volno. Použijte Vyřadit.")
    db.execute("DELETE FROM overtime_balances WHERE person=?", (code,))
    db.execute("DELETE FROM patrol WHERE code=?", (code,))
    return f"Hlídkař {code} trvale smazán."


def input_rank(value):
    rank = int(value)
    if not 1 <= rank <= 99:
        raise ValueError("Zadejte celé číslo hodnosti od 1 do 99.")
    return rank


def rank_number(row):
    return row.get("rank_number", {"nstržm.": 3, "pprap.": 4}.get(row["rank"]))


@app.get("/export")
def export(request: Request, month: str = MODEL, view: str = ""):
    with database() as db:
        user = session(request, db)
        if not user:
            raise HTTPException(401, "Nejdřív se přihlaste.")
        settings = db.execute("SELECT * FROM months WHERE month=?", (month,)).fetchone()
        if not settings:
            raise HTTPException(404, "Měsíc nemá rozpis.")
        data, status, _ = view_data(db, month, settings, user["user"] in ROLES, view)
        if not data:
            raise HTTPException(404, "Měsíc nemá dostupný rozpis.")
        export_names = employee_names(db)
    book = Workbook()
    sheet = book.active
    sheet.title = "Rozpis"
    sheet.append(["Stav", "Datum", "Směna", "Začátek", "Konec", "Obsazení", "Výjimka",
                  "Chybí hlídkařů", "Zamčeno", "Poslední ověření", "Kolize"])
    for shift in data["shifts"]:
        start, end = bounds(shift["day"], shift["kind"])
        sheet.append([status, start.date(), "Denní" if shift["kind"] == "D" else "Noční",
                      start, end, ", ".join(export_names.get(code, code) for code in people(shift)) + (f" · PDS: {export_names.get(shift['pds'], shift['pds'])}" if shift.get("pds") else ""),
                      MODES[shift["mode"]] if shift["mode"] != "normal" else "",
                      shift["missing"], "Ano" if shift["locked"] else "Ne",
                      data["verified"], "; ".join(names_in_schedule_text(issue, export_names) for issue in shift["issues"])])
        for column, fmt in ((2, "dd.mm.yyyy"), (4, "dd.mm.yyyy hh:mm"), (5, "dd.mm.yyyy hh:mm")):
            sheet.cell(sheet.max_row, column).number_format = fmt
    from export_kalendar import add_monthly_grid
    with database() as db:
        add_monthly_grid(book, month, data, status, db, user["user"], user["user"] in ROLES)
    hours = book.create_sheet("Souhrn hodin")
    hours.append(["Hlídkař", "Hodnost", "Plánováno [h]", "Výcvik z toho [h]", "Fond [h]", "Rozdíl [h]", "Noční", "Víkendové", "Číslo hodnosti"])
    for row in data["summary"]:
        hours.append([export_names.get(row["person"], row["person"]), row["rank"], row["hours"], row["training"], data["fund"],
                      row["hours"]-data["fund"], row["nights"], row["weekends"],
                      rank_number(row)])
        hours.cell(hours.max_row, 6).number_format = "+0;-0;0"
    from openpyxl.utils import get_column_letter
    for tab, widths in ((sheet, (22, 14, 12, 21, 21, 15, 34, 18, 12, 30, 45)),
                        (hours, (14, 14, 18, 20, 12, 14, 12, 15, 17))):
        tab.freeze_panes = "A2"
        tab.auto_filter.ref = tab.dimensions
        for cell, width in zip(tab[1], widths):
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="173544")
            tab.column_dimensions[get_column_letter(cell.column)].width = width
    buffer = BytesIO()
    monthly_grid = book["Měsíční přehled"]
    for worksheet in list(book.worksheets):
        if worksheet is not monthly_grid:
            book.remove(worksheet)
    book.active = monthly_grid
    book.save(buffer)
    return Response(buffer.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="rozpis-{month}.xlsx"'})
