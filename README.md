# AI Week Schedule Toolkit

Mi serviva uno schedule personale per AI Week 2026. Con decine di sessioni parallele ed oltre 500 elementi da scansionare, costruirlo a mano è già un'attività di scheduling vera e propria. Ho pensato che partire da una bozza generata da rifinire manualmente dopo potesse essere più efficiente. Tanto valeva farne un esercizio di vibe coding e metterlo a disposizione di chiunque volesse usarlo o migliorarlo.

Il toolkit trasforma uno snapshot HTML dell'agenda AI Week in eventi strutturati, li arricchisce con tag/topic, verifica eventuali conflitti e genera uno schedule personale senza sovrapposizioni.

Sul mio snapshot di AI Week 2026, `verify` non rileva sovrapposizioni. Niente conflitti di stage o di speaker. Complimenti al team che ha costruito l'agenda.

Il flusso resta in locale: copi l'HTML della pagina sessioni a cui hai accesso, generi JSON/CSV, arricchisci gli eventi se vuoi, definisci le tue preferenze e ottieni uno schedule cronologico da consultare durante le giornate.

## Prerequisiti

- Python 3.10 o superiore.
- Nessuna dipendenza esterna: gli script usano solo la standard library, non serve `pip install` né virtual environment.
- [Ollama](https://ollama.com) locale: opzionale, richiesto solo dal subcomando `research` per arricchire `tags` e `topics`. Dettagli e modello consigliato in [research-guide.md](docs/guides/research-guide.md).

## Disclaimer

Questo progetto non è ufficiale, non è affiliato ad AI WEEK, agli organizzatori, agli sponsor o ai provider della piattaforma evento.

La versione pubblica del repository contiene solo codice, documentazione e dati sintetici. Non redistribuisce l'agenda reale, HTML copiato da sessioni autenticate, speaker list, aziende, descrizioni o output derivati da dati della piattaforma. Usa questo toolkit solo con dati che sei autorizzato a consultare e trattare, rispettando termini e condizioni della piattaforma evento.

Le funzioni di web search sono opzionali, deliberatamente lente e pensate per uso personale non invasivo. Disattivale in caso di dubbio.

## Licenza

Il progetto separa codice e contenuti:

- codice in `scripts/`: Apache License 2.0, disponibile in [LICENSE](LICENSE);
- documentazione e sample sintetici: Creative Commons Attribution 4.0 International, descritta in [LICENSE-CONTENT.md](LICENSE-CONTENT.md);
- attribuzione pubblica: [NOTICE](NOTICE).

I dettagli su licenze, pubblicazione e dati reali sono in [data-handling-and-publication.md](docs/guides/data-handling-and-publication.md).

## Cosa fa

- Analizza `input/schedule.html` e produce eventi normalizzati.
- Mantiene uno stato incrementale e idempotente in `output/data/events_state.json`.
- Verifica conflitti nello schedule:
  - eventi sovrapposti sullo stesso stage;
  - stesso speaker in sessioni contemporanee.
- Arricchisce `tags` e `topics` con Ollama locale, opzionalmente con web search leggera.
- Genera schedule personali senza sovrapposizioni da un profilo attendee.
- Produce automaticamente un Markdown per l'attendee, con spazio per le note di ogni talk.

## Documentazione

- Uso ordinario, parsing, profili, schedule: [usage-guide.md](docs/guides/usage-guide.md).
- Arricchimento con Ollama e web search: [research-guide.md](docs/guides/research-guide.md).
- Dati reali, pubblicazione, layout e licenze: [data-handling-and-publication.md](docs/guides/data-handling-and-publication.md).

## Quick start con sample sintetici

Tutti i comandi vanno eseguiti dalla root del pacchetto, cioè dalla directory che contiene `README.md`, `input/`, `scripts/` e `output/`.

Il repository include solo sample fittizi. Per provare la pipeline senza dati reali:

> **Windows**: sostituisci `python3` con `py -3`. Il quick start PowerShell equivalente è in [usage-guide.md](docs/guides/usage-guide.md#quick-start-powershell).

```bash
cp input/schedule.sample.html input/schedule.html
cp input/profiles/attendee_profile.sample.json input/profiles/attendee_profile.json

python3 scripts/parse_schedule.py
python3 scripts/parse_schedule.py verify
python3 scripts/build_custom_schedule.py
```

Output principali:

```text
output/data/events.json                          # eventi normalizzati
output/data/events.csv                           # stessa vista, tabellare
output/data/events_state.json                    # stato incrementale
output/data/schedule_findings.json               # report conflitti (verify)
output/data/custom_schedule.json                 # schedule personale
output/docs/custom_schedule_YYYYMMDD_HHMMSS.md   # Markdown per l'attendee
```

## Workflow essenziale

Quando aggiorni `input/schedule.html`:

```bash
python3 scripts/parse_schedule.py
python3 scripts/parse_schedule.py verify
python3 scripts/build_custom_schedule.py
```

Se vuoi aggiungere `tags` e `topics`, usa anche:

```bash
python3 scripts/parse_schedule.py research --batch-size 8
```

Per la variante con web search conservativa, le esecuzioni lunghe, la ripresa e il troubleshooting dell'arricchimento, vedi [research-guide.md](docs/guides/research-guide.md).
