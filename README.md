# Job Hunter BIP Scraper (AI Edition)

Zautomatyzowany system monitorowania ofert pracy w sektorze publicznym (BIP urzędów, jednostek samorządowych i uczelni) dla regionu Białegostoku i okolic Supraśla (poza bazą KPRM), z dwuetapowym filtrowaniem AI opartym na **Gemini Decisions API (`gemini-decision-1`)** oraz **`gemini-3.5-flash-lite`**.

## Jak to działa
1. **Scrapowanie źródeł (`config/urls.json`):** codzienny przebieg pobiera listy ogłoszeń z 40 instytucji (m.in. UM Białystok, Starostwo Powiatowe, Urząd Marszałkowski, MOPR, WUP, PZDW, WFOŚiGW, Supraśl, Wasilków, Grabówka, Czarna Białostocka, Dobrzyniewo Duże, Gródek, Sokółka, Krynki, instytucje kultury i uczelnie).
2. **Pobieranie treści i załączników:** dla każdej nowej oferty pobierana jest treść HTML oraz załączniki `.pdf` i `.docx` (z pominięciem pustych druków RODO/kwestionariuszy). Zeskanowane PDF-y (bez warstwy tekstowej) trafiają bezpośrednio jako dokument multimodalny do Gemini — bez zewnętrznego OCR.
3. **Etap 1 — Sito `gemini-decision-1` (`/v1beta/decisions`, 0 tokenów wyjściowych):** w jednym wywołaniu ocenia 9 kryteriów formalnych (czy to aktywny nabór, termin, pełny etat + UoP bez zastępstw, wykształcenie/uprawnienia, brak wymogu stażu w budżetówce, brak ról kierowniczych i księgowych, próg wynagrodzenia oraz odrzucanie najniższych stanowisk przy braku widełek).
4. **Etap 2 — Podsumowanie `gemini-3.5-flash-lite` (fallback `gemini-3.1-flash-lite`):** uruchamiany wyłącznie dla ofert, które przeszły Etap 1; generuje czytelny, ustrukturyzowany opis i wysyła powiadomienie na Discorda (z oznaczeniem `✅ NOWA OFERTA` lub `⚠️ DO SPRAWDZENIA`).
5. **Monitoring:** raportuje awarie źródeł dopiero przy ≥ 2 błędach z rzędu (lub awarii >25% źródeł) oraz wysyła niedzielny raport kondycji.

## Konfiguracja

### Sekrety GitHub Actions
W ustawieniach repozytorium (`Settings → Secrets and variables → Actions`) ustaw:
- `AISTUDIO_API_KEY` — klucz API z Google AI Studio (akceptowany jest też `GEMINI_API_KEY`).
- `DISCORD_WEBHOOK` — URL webhooka Discorda.

### Edycja profilu i źródeł
- **Profil kandydata, progi i modele:** [`config/candidate_profile.json`](config/candidate_profile.json)
- **Lista monitorowanych stron BIP:** [`config/urls.json`](config/urls.json)

## Uruchamianie lokalne

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# Test bez wysyłki na Discorda i bez zapisu history.json
python scraper.py --dry-run --limit 10

# Seed (zapis aktualnych ofert do history.json bez wysyłki na Discorda)
python scraper.py --seed --reset-history --report-json /tmp/seed_report.json

# Normalny przebieg produkcyjny
python scraper.py
```
