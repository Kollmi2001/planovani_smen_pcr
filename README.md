# Rozpis hlídek v Codespaces

Příkazy spouštěj v terminálu ve složce projektu vedle `app.py`.

## Spuštění webu

```bash
.venv/bin/python -m uvicorn app:app --host 0.0.0.0 --port 8000
```

V Codespaces otevři port **8000**. Běžící web zastavíš klávesami **Ctrl+C**.

## Záloha před každou aktualizací rozhraní

Zastav web a spusť:

```bash
backup_dir=$(mktemp -d "$HOME/rozpis-pred-upravou.XXXXXX") &&
cp --parents app.py templates/index.html static/style.css "$backup_dir" &&
printf 'Záloha je v: %s\n' "$backup_dir"
```

Cestu z výpisu si ulož. Před každou další aktualizací spusť stejný blok znovu. Vznikne nová záloha a ty starší zůstanou dostupné. Záloha obsahuje tři soubory rozhraní. Databáze rozpisů zůstává na svém místě.

## Aktualizace rozhraní

Až příkaz vypíše cestu k záloze, nahraj `uprava_rozhrani.py` vedle `app.py` a spusť:

```bash
.venv/bin/python uprava_rozhrani.py &&
.venv/bin/python -m py_compile app.py
```

Po hlášce **Hotovo** spusť web podle návodu výše. Zkontroluj pohledy **Rozpis**, **Volno**, **Fond hodin** a **Správa** podle své role. Směnu dál upravíš ručně v kalendáři.

## Návrat k předchozí verzi

Zastav web přes **Ctrl+C**. Pokud chceš mít možnost vrátit i současnou verzi, nejdřív ji zazálohuj. Dostupné zálohy vypíšeš od nejnovější takto:

```bash
ls -dt -- "$HOME"/rozpis-pred-upravou.*/
```

Do prvního řádku následujícího bloku vlož skutečnou cestu k vybrané záloze. Obnova zkontroluje všechny tři soubory a potom jimi přepíše aktuální rozhraní.

```bash
backup_dir="$HOME/rozpis-pred-upravou.SEM_DOPLN_KOD"

test -f "$backup_dir/app.py" &&
test -f "$backup_dir/templates/index.html" &&
test -f "$backup_dir/static/style.css" &&
cp -- "$backup_dir/app.py" app.py &&
cp -- "$backup_dir/templates/index.html" templates/index.html &&
cp -- "$backup_dir/static/style.css" static/style.css &&
.venv/bin/python -m py_compile app.py
```

Spusť web znovu a obnov stránku.

## Kontrola hesla administrátora

Oba příkazy vypíšou heslo přímo do terminálu.

```bash
# Heslo uložené pro nové terminály
grep -n '^export HLIDKY_ADMIN_PASSWORD=' ~/.bashrc

# Heslo načtené v aktuálním terminálu
printenv HLIDKY_ADMIN_PASSWORD
```

## Cloudflare

Když web běží na portu 8000, otevři druhý terminál:

```bash
cloudflared tunnel --url http://127.0.0.1:8000
```

## Záloha rozhraní i databáze

Tento blok spusť ve složce projektu. Pokaždé vytvoří novou zálohu
a vypíše její cestu. Databázi zkopíruje přes SQLite, takže ji můžeš
zálohovat i za běhu webu. Před samotnou aktualizací web zastav.

```bash
backup_dir=$(mktemp -d "$HOME/rozpis-pred-upravou.XXXXXX") &&
cp --parents app.py templates/index.html static/style.css "$backup_dir" &&
.venv/bin/python - "$backup_dir" <<'BACKUP_PY'
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from app import DB

source = Path(DB).resolve()
target = Path(sys.argv[1]) / "rozpis-zaloha.sqlite3"

with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as original:
    with closing(sqlite3.connect(target)) as backup:
        original.backup(backup)
        if backup.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise SystemExit("Kontrola zálohy databáze selhala.")
print(f"Hotovo. Záloha rozhraní i databáze: {target.parent}")
BACKUP_PY
```

Dostupné zálohy od nejnovější vypíšeš takto:

```bash
ls -dt -- "$HOME"/rozpis-pred-upravou.*/
```

Pro návrat po změně vzhledu použij postup **Návrat k předchozí verzi**.
Tím obnovíš soubory rozhraní a zachováš aktuálně zadané směny, volno a výcvik.
Databázovou kopii `rozpis-zaloha.sqlite3` si nech pro případ obnovy dat.
