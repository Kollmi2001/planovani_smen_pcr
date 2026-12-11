```bash
# Spuštění webu
.venv/bin/python -m uvicorn app:app --host 0.0.0.0 --port 8000
```

```bash
# Výpis uloženého hesla a hesla načteného v aktuálním terminálu
grep -n '^export HLIDKY_ADMIN_PASSWORD=' ~/.bashrc
printenv HLIDKY_ADMIN_PASSWORD
```

```bash
# Cloudflare — spusť ve druhém terminálu, až web poběží
cloudflared tunnel --url http://127.0.0.1:8000
```
