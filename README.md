# START
.venv/bin/python -m uvicorn app:app --host 0.0.0.0 --port 8000

# Rozpis hlídek

Lokální webový prototyp pro modelový prosinec 2026 a fiktivní tým A–L. FastAPI obsluhuje web, Jinja2 vykresluje stránky a SQLite ukládá změny do souboru `rozpis.sqlite3`. Při prvním spuštění aplikace založí účty, včasná volna, dvě školení a vygenerovaný návrh. První start může několik sekund trvat.

## Spuštění ve Windows (PowerShell)

Rozbalte archiv a otevřete PowerShell ve složce `hlidkove_smeny`, kde je soubor `app.py`. Potřebujete Python 3.10 nebo novější.

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn app:app --host 127.0.0.1 --port 8000
```

V prohlížeči otevřete [http://127.0.0.1:8000](http://127.0.0.1:8000). Server zastavíte klávesami Ctrl+C. Na macOS nebo Linuxu použijte `python3 -m venv .venv` a pro další dva příkazy `.venv/bin/python`. Pro novou čistou ukázku můžete před spuštěním nastavit proměnnou `HLIDKY_DB` na cestu k novému souboru.

## Vyzkoušení

1. Přihlaste se jako **Plánovač**, **Administrátor** nebo **Hlídkař A–L**. Heslo všech ukázkových účtů je **hlidky-demo**. Prototyp je určený k lokální práci s fiktivními daty.
2. Jako hlídkař požádejte o volno. Prosinec má uzávěrku **10. 11. 2026 včetně**. Hlášení používá ukázkové datum **9. 11. 2026**, aby šla funkce vyzkoušet i později. Proměnnou `HLIDKY_DEMO_DATE` lze nastavit na ISO datum, prázdnou hodnotou se přepne na skutečné datum v českém časovém pásmu. Ověření rozpisu vždy používá skutečný čas.
3. Jako plánovač vytvořte návrh, v kalendáři upravte směnu a zaškrtněte zámek. Při dalším generování se celé obsazení i režim zamčené směny zachovají. Změnu režimu nebo odemčení provedete v témže dialogu.
4. Potvrďte rozpis. Hlídkař uvidí potvrzenou verzi. Vygenerováním dalšího návrhu se potvrzená verze pro hlídkaře zachová až do dalšího potvrzení. Ruční oprava nebo výměna zapsaná přímo do potvrzeného rozpisu se projeví hned po úspěšné kontrole.
5. Tlačítko **Stáhnout Excel** exportuje zobrazenou verzi rozpisu a souhrn hodin na dvou listech.

## Pravidla prototypu

- A–D jsou pprap., E–L jsou nstržm. Výpomoc L je modelově od listopadu 2026 do ledna 2027 včetně. Začátek směny určuje měsíc, datum, víkend i svátek. Například noční z 31. prosince se celými 12 hodinami započítá do prosince. Výcvik se stejným způsobem započítá jako 8 hodin do měsíce začátku.
- Celodenní volno je od půlnoci do půlnoci a chrání i před noční z předchozího dne, která do volna zasahuje. Volno pro noční blok patří ke dni jejího začátku a platí do 07:00 následujícího dne. Včas uložené volno zůstává závazné i při změně uzávěrky. Po uzávěrce nebo prvním potvrzení se hlášení i odebírání volna uzavře.
- Denní a noční se kontrolují podle skutečných intervalů. Na hranici měsíců se porovnává existující sousední směna. Má-li sousední měsíc potvrzenou verzi, použije se ta. Jinak se použije jeho dostupný návrh. Další pravidla odpočinku a zvláštní vyrovnání fondu prototyp neurčuje. Víkendové směny jsou ty, které začínají v sobotu nebo neděli. České svátky jsou označeny v kalendáři.
- Generátor zkouší více variant a nejprve hodnotí obsazenost, pak rozdělení nočních a víkendových směn a bloky den–den–noc–noc. Ve výběru zohledňuje také fond, smíšené složení dvojice a návazné volno. Jde o heuristiku, takže dosažení globálního optima není zaručeno. Neobsazená místa zůstávají viditelná a lze je potvrdit. Potvrzení s kolizemi aplikace odmítne.
- Ručně zaznamenaný dozorčí vyplní jedno místo bez započtení hodin do fondu hlídkařů. Výjimečný režim má rovněž jednomístnou hlídku s dozorčím a vlastní označení v kalendáři i Excelu. Automatická výměna dvou směn se zapisuje v rámci stejného měsíce. Přeshraniční změny lze zadat v jednotlivých měsících pomocí návrhů.
- Při plném běžném obsazení má prosinec 124 míst × 12 hodin, tedy 1 488 hlídkových hodin. I s modelovými 16 hodinami výcviku je to méně než souhrnný fond 12 × 160 hodin. Odchylky jsou proto očekávané.

## Ověřovací testy

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-test.txt
.\.venv\Scripts\python.exe -m unittest -v
```

## Správa hlídkařů

Plánovač i administrátor mohou v sekci **Tým** přidat hlídkaře s vlastním kódem a číselnou hodností od 1 do 99. Číslo **3** se zobrazuje jako **nstržm.**, číslo **4** jako **pprap.** U ostatních čísel aplikace zobrazí „Hodnost“ a příslušné číslo. Generátor při skládání dvojic zvýhodňuje kombinaci 3 + 4 a zohledňuje i ostatní kombinace různých hodností.

- Přidání platí od zobrazeného měsíce. Nový hlídkař může použít svůj kód a společné ukázkové heslo.
- Vyřazení platí od zobrazeného měsíce a lze ho zrušit. Stávající záznamy zůstávají uložené. V návrhu aplikace označí směnu vyřazeného hlídkaře jako kolizi. Po generování se vyřazený hlídkař může objevit v zamčené směně, dokud ji plánovač ručně neupraví nebo neodemkne a znovu nevygeneruje návrh.
- Trvalé smazání funguje u hlídkařů bez vazeb na směny, volno, výcvik či potvrzený rozpis. Potvrzený rozpis drží údaje z okamžiku posledního potvrzení nebo opravy. Změny hodnosti uvidíte v pracovním návrhu a jeho exportu.
- Při aktualizaci zastavte server a ponechte v nové složce dosavadní `rozpis.sqlite3`. Spuštění doplní číselné hodnosti modelového týmu a zachová uložené směny.
