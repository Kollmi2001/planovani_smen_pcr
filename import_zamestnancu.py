import argparse
import csv
import os
import re
import sqlite3
from pathlib import Path


def import_employees(csv_path, database_path):
    employees = {}
    columns = ("kod", "jmeno", "hodnost", "funkce")
    with csv_path.open(encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file, delimiter=";")
        if tuple(reader.fieldnames or ()) != columns:
            raise ValueError("CSV musí mít záhlaví kod;jmeno;hodnost;funkce.")
        for line, row in enumerate(reader, start=2):
            code, name, rank, role = [(row.get(key) or "").strip() for key in columns]
            code = code.upper()
            if (None in row or not all((name, rank, role)) or code in employees
                    or not re.fullmatch(r"[A-Z0-9][A-Z0-9-]{0,11}", code)):
                raise ValueError(f"Neplatný nebo duplicitní záznam na řádku {line}.")
            employees[code] = (code, name, rank, role)
    if not employees:
        raise ValueError("CSV neobsahuje zaměstnance.")

    if not database_path.is_file():
        raise ValueError("Databáze chybí. Nejdřív spusťte aplikaci nebo ověřte HLIDKY_DB.")
    with sqlite3.connect(database_path, timeout=30) as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("""
            CREATE TABLE IF NOT EXISTS employees (
                code TEXT PRIMARY KEY, name TEXT NOT NULL,
                rank TEXT NOT NULL, role TEXT NOT NULL
            )
        """)
        db.executemany("""
            INSERT INTO employees(code, name, rank, role) VALUES (?, ?, ?, ?)
            ON CONFLICT(code) DO UPDATE SET
                name=excluded.name, rank=excluded.rank, role=excluded.role
        """, employees.values())
    return len(employees)


def main():
    parser = argparse.ArgumentParser(description="Import evidence zaměstnanců ze souboru CSV.")
    parser.add_argument("csv", type=Path)
    args = parser.parse_args()
    default_db = Path(__file__).resolve().with_name("rozpis.sqlite3")
    database_path = Path(os.environ.get("HLIDKY_DB", default_db))
    try:
        count = import_employees(args.csv, database_path)
    except (OSError, ValueError, sqlite3.Error) as error:
        parser.exit(1, f"Import selhal: {error}\n")
    print(f"Importováno {count} zaměstnanců.")


if __name__ == "__main__":
    main()
