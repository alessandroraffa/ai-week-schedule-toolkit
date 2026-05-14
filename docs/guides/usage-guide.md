# Guida operativa

Questa guida copre il flusso ordinario del toolkit: requisiti, note per sistema operativo, raccolta HTML, parsing, stato incrementale, verifica integrità, configurazione attendee, generazione schedule e workflow consigliato.

Per l'arricchimento con Ollama e web search, vedi [research-guide.md](research-guide.md).

## Requisiti

Gli script usano solo la standard library Python.

Non servono:

- `pip install`;
- `requirements.txt`;
- un virtual environment.

Serve:

- Python 3.10 o superiore.

Ollama è richiesto solo dal subcomando `research`. I dettagli sono in [research-guide.md](research-guide.md).

## Quick start PowerShell

In PowerShell, il quick start equivalente è:

```powershell
Copy-Item input/schedule.sample.html input/schedule.html
Copy-Item input/profiles/attendee_profile.sample.json input/profiles/attendee_profile.json

py -3 scripts/parse_schedule.py
py -3 scripts/parse_schedule.py verify
py -3 scripts/build_custom_schedule.py
```

## Note per sistema operativo

### macOS

Usa Terminale o iTerm dalla root del pacchetto.

Comandi Python:

```bash
python3 scripts/parse_schedule.py --self-test
python3 scripts/build_custom_schedule.py --self-test
```

Se `python3` non esiste, installa Python 3 da python.org o con Homebrew. Non serve creare un virtual environment perché gli script usano solo standard library.

### Linux

Usa una shell dalla root del pacchetto.

Comandi Python:

```bash
python3 scripts/parse_schedule.py --self-test
python3 scripts/build_custom_schedule.py --self-test
```

Se Python manca, installa il pacchetto Python 3 della distribuzione. Su Debian/Ubuntu, ad esempio:

```bash
sudo apt update
sudo apt install python3
```

### Windows

Usa PowerShell dalla root del pacchetto.

Comandi Python:

```powershell
py -3 scripts/parse_schedule.py --self-test
py -3 scripts/build_custom_schedule.py --self-test
```

Se `py -3` non esiste, installa Python 3 da python.org selezionando l'opzione per aggiungerlo al `PATH`, poi riprova. In alcune installazioni funziona anche:

```powershell
python scripts/parse_schedule.py --self-test
```

I path con `/` nei comandi Python funzionano anche su Windows.

## Raccolta HTML

L'input reale atteso è `input/schedule.html`.

Per AI Week 2026 usa questo flusso manuale:

1. Apri `https://app.aiweek.it/en/sessions?page=1` con sessione autenticata.
2. Scorri fino in fondo alla lista.
3. Continua a scorrere finché il sito non carica più nuovi eventi.
4. La barra degli indirizzi può avanzare automaticamente fino a una pagina successiva, ad esempio `page=18`.
5. Apri gli strumenti sviluppatore.
6. Copia l'elemento completo che inizia con:

```html
<div class="inwink-items entitylist ..."></div>
```

7. Incolla il blocco in `input/schedule.html`.

Non serve costruire un documento HTML completo con `<html>` e `<body>`. Il parser cerca dati strutturati negli script e card delle sessioni nel contenuto salvato.

Quando il sito aggiorna l'agenda, sostituisci `input/schedule.html` con un nuovo snapshot e rilancia la pipeline. Lo stato incrementale conserva arricchimenti validi sugli eventi invariati.

## Parsing

Comando base:

```bash
python3 scripts/parse_schedule.py
```

Output:

- `output/data/events.json`;
- `output/data/events.csv`;
- `output/data/events_state.json`.

Comando con percorsi espliciti:

```bash
python3 scripts/parse_schedule.py input/schedule.html \
  --json output/data/events.json \
  --csv output/data/events.csv \
  --state output/data/events_state.json
```

Schema evento pubblico:

```json
{
  "date": "2026-05-19",
  "start_time": "09:15",
  "end_time": "09:45",
  "duration_minutes": 30,
  "stage": "Main Stage",
  "title": "Session title",
  "speakers": ["Speaker Name"],
  "companies": ["Company Name"],
  "tags": ["tag"],
  "topics": ["topic"]
}
```

`speakers`, `companies`, `tags` e `topics` sono sempre array nel JSON. Nel CSV gli array sono serializzati come stringhe separate da `;`.

## Stato incrementale

`output/data/events_state.json` rende la pipeline incrementale e idempotente.

Ogni record contiene:

- `event_id`: ID stabile estratto dall'HTML o dall'URL sessione;
- `content_hash`: hash dei campi sorgente dell'evento;
- `active`: `true` se l'evento è presente nello snapshot corrente;
- `tags` e `topics`: arricchimenti già generati;
- `research_content_hash`: hash sorgente usato per generare tag/topic;
- `research_context`: indica se l'arricchimento ha usato solo titolo/speaker/azienda o anche web search;
- `research_error`: eventuale errore dell'arricchimento.

Regole:

- evento invariato: mantiene tag/topic già validi;
- evento aggiornato: viene riconosciuto dallo stesso `event_id`, cambia `content_hash` e torna eleggibile per research;
- evento rimosso dallo snapshot: resta nello stato con `active: false`;
- `research` lavora solo su item nuovi, incompleti o aggiornati, salvo `--force-research`.

## Verifica integrità

La verifica produce solo findings. Con uno schedule coerente, il report è:

```json
[]
```

Comando:

```bash
python3 scripts/parse_schedule.py verify --report output/data/schedule_findings.json
```

Scrittura su stdout:

```bash
python3 scripts/parse_schedule.py verify --report -
```

Tipi di finding:

| Tipo              | Significato                                                         |
| ----------------- | ------------------------------------------------------------------- |
| `stage_overlap`   | Due eventi si sovrappongono sullo stesso stage.                     |
| `speaker_overlap` | Lo stesso speaker risulta su stage diversi nello stesso intervallo. |

Gli slot adiacenti non sono considerati sovrapposti.

## Profilo attendee

Il profilo attendee è un JSON in `input/profiles/`.

Nel repo pubblico è incluso solo:

```text
input/profiles/attendee_profile.sample.json
```

Per uso locale:

```bash
cp input/profiles/attendee_profile.sample.json input/profiles/attendee_profile.json
```

Esempio:

```json
{
  "speakers": ["Alex Example"],
  "topics": ["agentic software", "clinical ai"],
  "tags": ["agentic ai", "healthcare"],
  "companies": ["Open Tools Lab"],
  "keywords": ["agentic", "clinical", "language"],
  "stages": ["Sample Stage A"],
  "exclude_keywords": ["welcome"],
  "settings": {
    "fill_empty_slots": true,
    "min_gap_minutes": 0,
    "daily_start_time": "09:00",
    "daily_end_time": "18:30",
    "fallback_score": 1,
    "max_unscheduled_matches": 10
  }
}
```

### Priorità

L'ordine delle chiavi top-level è la priorità tra categorie. L'ordine degli item dentro ogni array è la priorità interna.

Questo profilo dà priorità agli speaker:

```json
{
  "speakers": ["Speaker A"],
  "topics": ["Topic B"]
}
```

Questo profilo dà priorità ai topic:

```json
{
  "topics": ["Topic B"],
  "speakers": ["Speaker A"]
}
```

Chiavi di scoring:

| Chiave      | Match su                                      |
| ----------- | --------------------------------------------- |
| `speakers`  | Speaker dell'evento.                          |
| `topics`    | Topic dell'evento.                            |
| `tags`      | Tag dell'evento.                              |
| `companies` | Aziende dell'evento.                          |
| `keywords`  | Titolo, stage, speaker, aziende, tag e topic. |
| `stages`    | Stage dell'evento.                            |

Chiavi di esclusione:

| Chiave              | Effetto                                            |
| ------------------- | -------------------------------------------------- |
| `exclude_keywords`  | Esclude se parola/frase compare nel corpus evento. |
| `exclude_speakers`  | Esclude speaker.                                   |
| `exclude_topics`    | Esclude topic.                                     |
| `exclude_tags`      | Esclude tag.                                       |
| `exclude_companies` | Esclude aziende.                                   |
| `exclude_stages`    | Esclude stage.                                     |

Impostazioni:

| Setting                   | Default | Significato                                                     |
| ------------------------- | ------- | --------------------------------------------------------------- |
| `fill_empty_slots`        | `true`  | Aggiunge eventi compatibili a basso punteggio se restano buchi. |
| `min_gap_minutes`         | `0`     | Gap minimo tra eventi selezionati.                              |
| `daily_start_time`        | `00:00` | Orario minimo giornaliero ammesso.                              |
| `daily_end_time`          | `23:59` | Orario massimo giornaliero ammesso.                             |
| `fallback_score`          | `1`     | Punteggio degli eventi filler.                                  |
| `max_unscheduled_matches` | `50`    | Match esclusi per conflitto da riportare.                       |

## Generazione schedule

Comando base:

```bash
python3 scripts/build_custom_schedule.py
```

Comando esplicito:

```bash
python3 scripts/build_custom_schedule.py \
  --events output/data/events.json \
  --config input/profiles/attendee_profile.json \
  --output output/data/custom_schedule.json
```

Output:

- JSON: `output/data/custom_schedule.json`;
- Markdown: `output/docs/custom_schedule_YYYYMMDD_HHMMSS.md`.

Opzioni:

| Opzione             | Default                                | Significato                  |
| ------------------- | -------------------------------------- | ---------------------------- |
| `--events`          | `output/data/events.json`              | Eventi arricchiti.           |
| `--config`          | `input/profiles/attendee_profile.json` | Preferenze attendee.         |
| `--output`          | `output/data/custom_schedule.json`     | Schedule JSON generato.      |
| `--markdown-output` | `output/docs/<output>_timestamp.md`    | Percorso Markdown esplicito. |
| `--no-markdown`     | disattivo                              | Genera solo JSON.            |
| `--self-test`       | disattivo                              | Esegue test incorporati.     |

Il JSON contiene anche `score`, `matched`, `filler` e `unscheduled_conflicts`, utili per capire perché un evento è stato scelto o scartato.

Il Markdown è destinato all'attendee e non include campi tecnici. Ogni evento ha questo formato:

```markdown
### 09:45 - 10:15 - Sample Stage - Session title

- **Data:** 2026-01-15
- **Ora:** 09:45-10:15
- **Durata:** 30 min
- **Stage:** Sample Stage
- **Speaker:** Speaker Name
- **Aziende:** Company Name
- **Tag:** tag associati
- **Topic:** topic associati
- **Note:**
```

Per scegliere un path Markdown fisso:

```bash
python3 scripts/build_custom_schedule.py \
  --config input/profiles/attendee_profile.json \
  --output output/data/custom_schedule.json \
  --markdown-output output/docs/custom_schedule.md
```

## Workflow consigliato

Quando aggiorni `input/schedule.html`:

```bash
python3 scripts/parse_schedule.py
python3 scripts/parse_schedule.py verify
python3 scripts/parse_schedule.py research --batch-size 8
python3 scripts/build_custom_schedule.py
```

Per rigenerare l'arricchimento con web search, vedi [research-guide.md](research-guide.md).

Verifiche rapide:

```bash
python3 scripts/parse_schedule.py --self-test
python3 scripts/build_custom_schedule.py --self-test
```

## Troubleshooting

### Il parser non trova eventi

Controlla che `input/schedule.html` contenga il blocco sessioni completo. Se hai copiato la pagina prima della fine dello scroll, alcuni eventi possono mancare o il parser può non trovare sessioni.

### `python3` o `py -3` non viene trovato

Su macOS e Linux usa `python3`. Su Windows usa `py -3` o `python`. Se il comando non esiste, installa Python 3 e riapri il terminale.

### Lo schedule lascia troppi buchi

Mantieni `fill_empty_slots: true`, aumenta `fallback_score` o aggiungi preferenze più generiche in fondo al profilo.

### Lo schedule sceglie eventi non prioritari

Metti le categorie più importanti prima nel JSON, restringi gli array o imposta `fill_empty_slots: false`.
