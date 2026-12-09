import json
from calendar import monthrange
from collections import Counter
from datetime import date, datetime, time, timedelta
from itertools import combinations
from random import Random

TEAM = tuple("ABCDEFGHIJKL")
RANK_NAMES = {3: "nstržm.", 4: "pprap."}
LABEL = {"D": "07:00–19:00", "N": "19:00–07:00 (+1 den)"}
MODES = {"normal": "Běžná směna", "cover": "Dozorčí zastupuje hlídkaře",
         "exception": "Pouze dozorčí a jeden hlídkař"}
HOLIDAYS = {(1, 1), (5, 1), (5, 8), (7, 5), (7, 6), (9, 28),
            (10, 28), (11, 17), (12, 24), (12, 25), (12, 26)}


def easter(year):
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    h = (19 * a + b - d - (b - (b + 8) // 25 + 1) // 3 + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month, day = divmod(h + l - 7 * m + 114, 31)
    return date(year, month, day + 1)


def holiday(day):
    delta = (day - easter(day.year)).days
    return (day.month, day.day) in HOLIDAYS or delta in (-2, 1)


def bounds(day, kind):
    start = datetime.combine(date.fromisoformat(day), time(7 if kind == "D" else 19))
    return start, start + timedelta(hours=12)


def rank_name(rank):
    return RANK_NAMES.get(rank, f"Hodnost {rank}")


def roster_for(db):
    return {row["code"]: dict(row) for row in db.execute("SELECT * FROM patrol ORDER BY code")}


def staff_for(roster, month):
    return tuple(code for code, member in roster.items()
                 if member["start_month"] <= month
                 and (not member["end_month"] or month <= member["end_month"])
                 and (not member["inactive_from"] or month < member["inactive_from"]))


def pairing_cost(pair, roster):
    ranks = {roster[code]["rank"] for code in pair}
    if len(pair) < 2 or ranks == {3, 4}:
        return 0
    return 1 if len(ranks) == 2 else 2


def people(shift):
    return [person for person in (shift["p1"], shift["p2"]) if person]


def load_inputs(db, month):
    first = date.fromisoformat(month + "-01")
    last = first.replace(day=monthrange(first.year, first.month)[1])
    boundary_days = (str(first - timedelta(days=1)), str(last + timedelta(days=1)))
    boundary = [dict(row) for row in db.execute(
        "SELECT * FROM shifts WHERE (day=? AND kind='N') OR (day=? AND kind='D')", boundary_days)]
    for shift in boundary:
        other = db.execute("SELECT status, published FROM months WHERE month=?",
                           (shift["day"][:7],)).fetchone()
        if other["status"] == "Návrh" and other["published"]:
            snapshot = json.loads(other["published"])
            old = next(s for s in snapshot["shifts"] if (s["day"], s["kind"]) ==
                       (shift["day"], shift["kind"]))
            shift["p1"], shift["p2"] = old["p1"], old["p2"]
    leaves = [dict(row) for row in db.execute("SELECT * FROM leaves")]
    training = [dict(row) for row in db.execute("SELECT * FROM training ORDER BY start")]
    return first, last, boundary, leaves, training


def unavailable(shift, person, active, leaves, training, boundary):
    start, end = bounds(shift["day"], shift["kind"])
    if person not in active:
        return "mimo aktivní tým"
    for leave in leaves:
        if leave["person"] != person:
            continue
        if leave["kind"] == "all":
            left = datetime.fromisoformat(leave["day"])
            right = left + timedelta(days=1)
        else:
            left, right = bounds(leave["day"], leave["kind"])
        if start < right and left < end:
            return "nahlášené volno"
    for entry in training:
        if entry["person"] == person and start < datetime.fromisoformat(entry["end"]) and datetime.fromisoformat(entry["start"]) < end:
            return "překryv s výcvikem"
    for item in boundary:
        if person in people(item):
            left, right = bounds(item["day"], item["kind"])
            if start == right or end == left:
                return "navazující směna v sousedním měsíci"
    return ""

def vacation_days_by_person(leaves, month):
    vacation_days = {
        (entry["person"], entry["day"])
        for entry in leaves
        if entry.get("leave_type") == "vacation"
        and entry["day"][:7] == month
    }
    return Counter(person for person, day in vacation_days)

def report(db, month, shifts):
    first, last, boundary, leaves, training = load_inputs(db, month)
    roster = roster_for(db)
    active = set(staff_for(roster, month))
    counts, nights, weekends = Counter(), Counter(), Counter()
    training_hours = Counter(entry["person"] for entry in training if entry["start"][:7] == month)
    vacation_days = vacation_days_by_person(leaves, month)
    for index, shift in enumerate(shifts):
        staff = people(shift)
        shift["missing"] = (2 if shift["mode"] == "normal" else 1) - len(staff)
        shift["issues"] = []
        day = date.fromisoformat(shift["day"])
        for person in staff:
            counts[person] += 1
            nights[person] += shift["kind"] == "N"
            weekends[person] += day.weekday() >= 5
            reason = unavailable(shift, person, active, leaves, training, boundary)
            if reason:
                shift["issues"].append(f"{person} · {reason}")
            if any(person in people(shifts[j]) for j in (index-1, index+1) if 0 <= j < len(shifts)):
                shift["issues"].append(f"{person} · navazující dvanáctihodinová směna")
    return [{
        "person": person, "rank": rank_name(roster[person]["rank"]),
        "rank_number": roster[person]["rank"],
        "hours": counts[person] * 12 + training_hours[person] * 8 + vacation_days[person] * 8,
        "training": training_hours[person] * 8,
        "nights": nights[person], "weekends": weekends[person],
    } for person in sorted(active | counts.keys() | training_hours.keys())]


PAIR_LABELS = {
    "prefer": "Preferovat", "avoid": "Raději odděleně", "block": "Nespojovat"
}


def pair_preferences(db):
    return {(row["first_code"], row["second_code"]): row["preference"]
            for row in db.execute("SELECT * FROM pair_preferences")}


def pair_preference(pair, preferences):
    return preferences.get(tuple(sorted(pair)))


def preference_cost(pair, preferences):
    return {"prefer": -1.5, "avoid": 3}.get(pair_preference(pair, preferences), 0)


def generate(db, month, shifts, fund):
    first, last, boundary, leaves, training = load_inputs(db, month)
    roster = roster_for(db)
    staff = staff_for(roster, month)
    preferences = pair_preferences(db)
    fixed = [set(people(shift)) if shift["locked"] else set() for shift in shifts]
    training_hours = Counter(entry["person"] for entry in training if entry["start"][:7] == month)
    if any(pair_preference(pair, preferences) == "block" for pair in fixed):
        raise ValueError("Návrh nelze vygenerovat. Zkontrolujte zamčené směny s administrátorem.")
    vacation_days = vacation_days_by_person(leaves, month)
    weekend = [date.fromisoformat(s["day"]).weekday() >= 5 for s in shifts]
    available = []
    for index, shift in enumerate(shifts):
        adjacent = set().union(*(fixed[j] for j in (index-1, index+1) if 0 <= j < len(shifts)))
        available.append([p for p in staff if p not in adjacent
                          and not unavailable(shift, p, staff, leaves, training, boundary)])
    best_key = None
    for attempt in range(100):
        rng = Random(attempt)
        assignments = [selected.copy() for selected in fixed]
        total = Counter({
            person: (training_hours[person] + vacation_days[person]) * 8 / 12
            for person in staff
        })
        night, wknd = Counter(), Counter()
        for index, selected in enumerate(fixed):
            for person in selected:
                total[person] += 1
                night[person] += index % 2
                wknd[person] += weekend[index]
        order = list(range(len(shifts)))
        if attempt % 4 == 1:
            order.reverse()
        elif attempt % 4 == 2:
            order.sort(key=lambda i: (len(available[i]), rng.random()))
        for index in order:
            shift = shifts[index]
            if shift["locked"]:
                continue
            adjacent = set().union(*(assignments[j] for j in (index-1, index+1)
                                     if 0 <= j < len(shifts)))
            candidates = [p for p in available[index] if p not in adjacent]
            size = min(len(candidates), 2 if shift["mode"] == "normal" else 1)
            scores = {}
            for person in candidates:
                previous = [j for j in range(max(0, index-12), index) if person in assignments[j]]
                block = ((0, 2, 5, 7), (0, 2, 5), (0, 2))
                follows = any(all(index - pattern[-1] + offset in previous
                                  for offset in pattern[:-1]) and (index - pattern[-1]) % 2 == 0
                              for pattern in block)
                gap = index - previous[-1] if previous else 0
                scores[person] = (2.5 * (night[person] if index % 2 else 0)
                                  + 2.5 * (wknd[person] if weekend[index] else 0)
                                  + 0.6 * total[person] + 1.4 * max(0, total[person] - fund/12)
                                  - 1.1 * follows - 0.3 * (5 <= gap <= 10)
                                  + rng.random() * (0.25 + attempt % 7 * 0.4))
            pairs = [pair for pair in combinations(candidates, size)
                     if pair_preference(pair, preferences) != "block"]
            if not pairs:
                pairs = [(person,) for person in candidates]
            selected = min(pairs,
                           key=lambda pair: sum(scores[p] for p in pair)
                           + 0.55 * pairing_cost(pair, roster)
                           + preference_cost(pair, preferences))
            assignments[index].update(selected)
            for person in selected:
                total[person] += 1
                night[person] += index % 2
                wknd[person] += weekend[index]
        blocks, preferred_rest = 0, 0
        for start in range(0, len(shifts)-7, 2):
            members = set.intersection(*(assignments[start+offset] for offset in (0, 2, 5, 7)))
            blocks += len(members)
            for person in members:
                end = start + 7
                next_shift = next((i for i in range(end+1, len(shifts))
                                   if person in assignments[i]), None)
                if next_shift is not None and 5 <= next_shift-end <= 9:
                    preferred_rest += 1
        key = (-sum(map(len, assignments)),
               sum(night[p]**2 + wknd[p]**2 for p in staff),
               -blocks, -preferred_rest,
               sum((total[p]*12 - fund)**2 for p in staff),
               sum(pairing_cost(a, roster) + preference_cost(a, preferences) for a in assignments))
        if best_key is None or key < best_key:
            best_key, best = key, assignments
    for shift, assigned in zip(shifts, best):
        if not shift["locked"]:
            shift["p1"], shift["p2"] = (sorted(assigned) + [None, None])[:2]
    return shifts
