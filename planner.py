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


def duty_members(shift):
    return people(shift) + ([shift["pds"]] if shift.get("pds") else [])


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
            shift["pds"] = old.get("pds")
    leaves = [dict(row) for row in db.execute("SELECT * FROM leaves")]
    training = [dict(row) for row in db.execute("SELECT * FROM training ORDER BY start")]
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='overtime_leave'").fetchone():
        leaves.extend(dict(row) for row in db.execute(
            """SELECT person, start, end, substr(start, 1, 10) AS day, 'overtime' AS kind
               FROM overtime_leave WHERE start < ? AND end > ?""",
            ((last + timedelta(days=2)).isoformat(), (first - timedelta(days=1)).isoformat()),
        ))
    return first, last, boundary, leaves, training


def unavailable(shift, person, active, leaves, training, boundary):
    start, end = bounds(shift["day"], shift["kind"])
    if person not in active:
        return "mimo aktivní tým"
    for leave in leaves:
        if leave["person"] != person:
            continue
        if leave["kind"] == "overtime":
            left = datetime.fromisoformat(leave["start"])
            right = datetime.fromisoformat(leave["end"])
            if start < right and left < end:
                return "překryv s náhradním volnem"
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
        if person in duty_members(item):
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
        if shift.get("pds") and (shift["pds"] in staff or roster.get(shift["pds"], {}).get("rank") != 4):
            shift["issues"].append("Neplatné obsazení PDS")
        for person in set(duty_members(shift)):
            counts[person] += 1
            nights[person] += shift["kind"] == "N"
            weekends[person] += day.weekday() >= 5
            reason = unavailable(shift, person, active, leaves, training, boundary)
            if reason:
                shift["issues"].append(f"{person} · {reason}")
            if any(person in duty_members(shifts[j]) for j in (index-1, index+1) if 0 <= j < len(shifts)):
                shift["issues"].append(f"{person} · navazující dvanáctihodinová směna")
    return [{
        "person": person, "rank": rank_name(roster[person]["rank"]),
        "rank_number": roster[person]["rank"],
        "hours": counts[person] * 12 + training_hours[person] * 8 + vacation_days[person] * 7.5,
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


def short_rest_after_night(shifts, index, person, members_at):
    shift = shifts[index]
    day = date.fromisoformat(shift["day"])
    if shift["kind"] == "N":
        other_index = index + 3
        other_kind = "D"
        other_day = day + timedelta(days=2)
    else:
        other_index = index - 3
        other_kind = "N"
        other_day = day - timedelta(days=2)

    if not 0 <= other_index < len(shifts):
        return False

    other = shifts[other_index]
    return (other["kind"] == other_kind
            and other["day"] == other_day.isoformat()
            and person in members_at(other_index))


def exceeds_shift_streak(shifts, index, person, members_at):
    shift = shifts[index]
    kind = shift["kind"]
    limit = 3 if kind == "D" else 2
    day = date.fromisoformat(shift["day"])
    count = 1

    for direction in (-1, 1):
        for distance in range(1, limit + 1):
            neighbor = index + direction * distance * 2
            if not 0 <= neighbor < len(shifts):
                break
            other = shifts[neighbor]
            expected = day + timedelta(days=direction * distance)
            if other["kind"] != kind or other["day"] != expected.isoformat():
                break
            if person not in members_at(neighbor):
                break
            count += 1
            if count > limit:
                return True
    return False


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
        adjacent = set().union(*(fixed[j] | ({shifts[j]["pds"]} if shifts[j]["locked"] and shifts[j].get("pds") else set())
                                 for j in (index-1, index+1) if 0 <= j < len(shifts)))
        available.append([p for p in staff if p not in adjacent
                          and not unavailable(shift, p, staff, leaves, training, boundary)])
    locked_members = [
        set(duty_members(shift)) if shift["locked"] else set()
        for shift in shifts
    ]
    for index, members in enumerate(locked_members):
        if any(exceeds_shift_streak(shifts, index, person, locked_members.__getitem__)
               for person in members):
            raise ValueError(
                "Zamčené směny překračují limit 3 denních nebo 2 nočních za sebou."
            )

    for index, members in enumerate(locked_members):
        if any(short_rest_after_night(shifts, index, person, locked_members.__getitem__)
               for person in members):
            raise ValueError(
                "Zamčené směny obsahují noční a příliš brzkou denní. Upravte zamčené směny."
            )

    best_key = None
    for attempt in range(100):
        rng = Random(attempt)
        assignments = [selected.copy() for selected in fixed]

        def assigned_members_at(index):
            return assignments[index] | locked_members[index]

        total = Counter({
            person: (training_hours[person] * 8 + vacation_days[person] * 7.5) / 12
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
            candidates = [
                p for p in available[index]
                if p not in adjacent
                and not exceeds_shift_streak(shifts, index, p, assigned_members_at)
                and not short_rest_after_night(shifts, index, p, assigned_members_at)
            ]
            size = min(len(candidates), 2 if shift["mode"] == "normal" else 1)
            scores = {}
            for person in candidates:
                previous = [j for j in range(max(0, index-12), index) if person in assignments[j]]
                block = ((0, 2, 5, 7), (0, 2, 5), (0, 2))
                follows = any(all(index - pattern[-1] + offset in previous
                                  for offset in pattern[:-1]) and (index - pattern[-1]) % 2 == 0
                              for pattern in block)
                gap = index - previous[-1] if previous else 0
                if roster[person]["rank"] != 4 and (total[person] + 1) * 12 <= fund:
                    scores_bonus = 8 + (attempt % 5) * 2
                else:
                    scores_bonus = 0
                night_pair_bonus = 0
                if shift["kind"] == "N":
                    day = date.fromisoformat(shift["day"])
                    paired_night = any(
                        0 <= j < len(shifts)
                        and shifts[j]["kind"] == "N"
                        and abs((date.fromisoformat(shifts[j]["day"]) - day).days) == 1
                        and person in assigned_members_at(j)
                        for j in (index - 2, index + 2)
                    )
                    if paired_night:
                        night_pair_bonus = 6
                scores[person] = (-night_pair_bonus + 2.5 * (night[person] if index % 2 else 0)
                                  + 2.5 * (wknd[person] if weekend[index] else 0)
                                  + 0.6 * total[person] + 1.4 * max(0, total[person] - fund/12)
                                  - scores_bonus - 1.1 * follows - 0.3 * (5 <= gap <= 10)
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
        candidate = [dict(shift) for shift in shifts]
        for shift, assigned in zip(candidate, assignments):
            if not shift["locked"]:
                shift["p1"], shift["p2"] = (sorted(assigned) + [None, None])[:2]
        hours = assign_pds(candidate, staff, roster, fund, leaves, training, boundary)
        key = (-sum(map(len, assignments)),
               -len({weekend_date for shift in candidate if shift.get("pds")
                     if (weekend_date := pds_weekend(shift)) is not None}),
               sum((hours[p] - fund)**2 for p in staff),
               -len({shift["day"] for shift in candidate if shift.get("pds")
                     and holiday(date.fromisoformat(shift["day"]))}),
               sum(count**2 for count in Counter(
                   person for shift in candidate if shift["kind"] == "N"
                   for person in duty_members(shift)
               ).values()) + sum(wknd[p]**2 for p in staff),
               -blocks, -preferred_rest,
               sum(pairing_cost(a, roster) + preference_cost(a, preferences) for a in assignments))
        if best_key is None or key < best_key:
            best_key, best = key, candidate
    return best


def assign_pds(shifts, staff, roster, fund, leaves, training, boundary):
    for shift in shifts:
        if not shift["locked"]:
            shift["pds"] = None
    hours = Counter()
    for shift in shifts:
        hours.update({person: 12 for person in duty_members(shift)})
    for entry in training:
        if entry["start"][:7] == shifts[0]["day"][:7]:
            hours[entry["person"]] += 8
    for person, day in {(entry["person"], entry["day"]) for entry in leaves
                        if entry.get("leave_type") == "vacation"
                        and entry["day"][:7] == shifts[0]["day"][:7]}:
        hours[person] += 7.5

    eligible = [person for person in staff if roster[person]["rank"] == 4]
    weekends = {}
    holidays = {}
    weekdays = []
    for index, shift in enumerate(shifts):
        weekend = pds_weekend(shift)
        day = date.fromisoformat(shift["day"])
        if holiday(day):
            holidays.setdefault(day, []).append(index)
        if weekend is None:
            weekdays.append(index)
        else:
            weekends.setdefault(weekend, []).append(index)

    def try_assign(index):
        shift = shifts[index]
        if (shift["locked"] or shift.get("pds")
                or len(people(shift)) != 2 or shift["mode"] != "normal"):
            return False
        nearby = set().union(*(duty_members(shifts[j])
                               for j in range(max(0, index - 1), min(len(shifts), index + 2))))
        candidates = [person for person in eligible
                      if not exceeds_shift_streak(
                          shifts, index, person, lambda j: duty_members(shifts[j])
                      )
                      and not short_rest_after_night(
                          shifts, index, person, lambda j: duty_members(shifts[j])
                      )
                      and hours[person] + 12 <= fund and person not in nearby
                      and not unavailable(shift, person, staff, leaves, training, boundary)]
        if not candidates:
            return False
        person = min(candidates, key=lambda member: (hours[member], member))
        shift["pds"] = person
        hours[person] += 12
        return True

    for indexes in weekends.values():
        if not any(shifts[i].get("pds") for i in indexes):
            for index in indexes:
                if try_assign(index):
                    break

    for indexes in holidays.values():
        if not any(shifts[i].get("pds") for i in indexes):
            for index in indexes:
                if try_assign(index):
                    break

    for indexes in weekends.values():
        for index in indexes:
            try_assign(index)
    for index in weekdays:
        try_assign(index)
    return hours


def pds_weekend(shift):
    day = date.fromisoformat(shift["day"])
    weekday = day.weekday()
    if weekday < 5:
        return None
    return day - timedelta(days=weekday - 5)
