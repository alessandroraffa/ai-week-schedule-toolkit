# Guida all'arricchimento

Questa guida copre il subcomando `research`: requisiti specifici, opzioni, esecuzioni lunghe, web search conservativa e troubleshooting dell'arricchimento `tags` e `topics`.

Per il flusso generale del toolkit, vedi [usage-guide.md](usage-guide.md).

## Requisiti specifici per `research`

Ollama è richiesto solo dal subcomando `research`:

```bash
ollama serve
ollama pull qwen3:4b
```

Su macOS e Windows l'app Ollama può mantenere il servizio attivo in background. Su Linux può essere necessario avviare `ollama serve`.

### Note per sistema operativo

#### macOS

Ollama:

```bash
ollama pull qwen3:4b
ollama serve
```

Se usi l'app macOS di Ollama, `ollama serve` può non essere necessario perché il servizio è già attivo.

#### Linux

Per le esecuzioni lunghe documentate sotto serve `screen`. Se manca:

```bash
sudo apt install screen
```

Ollama può essere avviato in una shell separata:

```bash
ollama serve
ollama pull qwen3:4b
```

#### Windows

Ollama per Windows può restare attivo come app in background. Verifica il modello con:

```powershell
ollama pull qwen3:4b
```

## Arricchimento tag e topic

Il subcomando `research` usa Ollama locale per generare `tags` e `topics` da titolo, speaker, aziende e opzionalmente web search.

Comando locale senza web search:

```bash
python3 scripts/parse_schedule.py research --batch-size 8
```

Comando conservativo con web search:

```bash
python3 scripts/parse_schedule.py research \
  --force-research \
  --web-search \
  --batch-size 1 \
  --web-delay 20 \
  --web-jitter 10 \
  --batch-delay 20 \
  --timeout 120
```

Con `--web-search`, lo script applica soglie minime di sicurezza: batch web massimo 2, pausa minima tra ricerche, jitter casuale, backoff sui retry e cooldown tra batch. Ogni batch salva checkpoint su:

- `output/data/events_state.json`;
- `output/data/events.json`;
- `output/data/events.csv`.

Opzioni principali:

| Opzione                          | Default                  | Significato                                           |
| -------------------------------- | ------------------------ | ----------------------------------------------------- |
| `--model`                        | `qwen3:4b`               | Modello Ollama locale.                                |
| `--ollama-url`                   | `http://127.0.0.1:11434` | Endpoint Ollama.                                      |
| `--timeout`                      | `90`                     | Timeout richiesta Ollama.                             |
| `--batch-size`                   | `4`                      | Eventi per richiesta al modello.                      |
| `--limit`                        | nessun limite            | Massimo numero di eventi eleggibili da arricchire.    |
| `--force-research`               | disattivo                | Rigenera anche eventi già arricchiti e invariati.     |
| `--web-search`                   | disattivo                | Aggiunge una ricerca DuckDuckGo Lite per evento.      |
| `--web-delay`                    | `12.0`                   | Pausa tra ricerche web.                               |
| `--web-jitter`                   | `6.0`                    | Ritardo casuale aggiunto alle pause web.              |
| `--web-retries`                  | `2`                      | Retry su errori web temporanei.                       |
| `--web-backoff`                  | `45.0`                   | Backoff iniziale per retry web.                       |
| `--batch-delay`                  | `0.0`                    | Cooldown tra batch Ollama; con web search minimo 15s. |
| `--web-insecure-skip-tls-verify` | disattivo                | Fallback esplicito se la trust store locale è rotta.  |

Usa `--web-insecure-skip-tls-verify` solo se il run fallisce con `CERTIFICATE_VERIFY_FAILED` e non puoi sistemare subito certificati o proxy locali.

## Esecuzione lunga macOS/Linux con `screen`

Prima esecuzione completa:

```bash
TERM=xterm-256color screen -dmS aiweek_research sh -lc 'printf "%s\n" "$$" > output/runtime/research_web.pid && exec nice -n 10 python3 -u scripts/parse_schedule.py research --force-research --web-search --batch-size 1 --web-delay 20 --web-jitter 10 --batch-delay 20 --timeout 120 >> output/logs/research_web.log 2>&1'
```

Se il log mostra `CERTIFICATE_VERIFY_FAILED`, ripeti aggiungendo `--web-insecure-skip-tls-verify` come descritto nel troubleshooting.

Monitoraggio:

```bash
tail -f output/logs/research_web.log
TERM=xterm-256color screen -ls
```

Stop pulito:

```bash
TERM=xterm-256color screen -S aiweek_research -X stuff $'\003'
```

Ripresa senza ricominciare:

```bash
TERM=xterm-256color screen -dmS aiweek_research_resume sh -lc 'printf "%s\n" "$$" > output/runtime/research_web.pid && exec nice -n 10 python3 -u scripts/parse_schedule.py research --web-search --batch-size 1 --web-delay 20 --web-jitter 10 --batch-delay 20 --timeout 120 >> output/logs/research_web.log 2>&1'
```

In ripresa non usare `--force-research`: lo script salta gli eventi già arricchiti con contesto web e continua dai rimanenti.

## Esecuzione lunga Windows con PowerShell

PowerShell non usa `screen`. Avvia un background job dalla root del pacchetto.

Prima esecuzione completa:

```powershell
$root = (Get-Location).Path
Start-Job -Name aiweek_research -ScriptBlock {
  param($root)
  Set-Location $root
  py -3 -u scripts/parse_schedule.py research --force-research --web-search --batch-size 1 --web-delay 20 --web-jitter 10 --batch-delay 20 --timeout 120 *>> output/logs/research_web.log
} -ArgumentList $root
```

Monitoraggio:

```powershell
Get-Content output/logs/research_web.log -Wait
Get-Job aiweek_research
Receive-Job aiweek_research -Keep
```

Stop:

```powershell
Stop-Job aiweek_research
Remove-Job aiweek_research
```

Ripresa senza ricominciare:

```powershell
$root = (Get-Location).Path
Start-Job -Name aiweek_research_resume -ScriptBlock {
  param($root)
  Set-Location $root
  py -3 -u scripts/parse_schedule.py research --web-search --batch-size 1 --web-delay 20 --web-jitter 10 --batch-delay 20 --timeout 120 *>> output/logs/research_web.log
} -ArgumentList $root
```

In ripresa non usare `--force-research`.

## Troubleshooting

### `research` è lento

È normale, specialmente con `--web-search`. Per esecuzioni locali senza web search puoi aumentare `--batch-size`; per esecuzioni web complete usa batch piccoli, pause e checkpoint.

### `screen` mostra `$TERM too long - sorry`

Su macOS o Linux lancia `screen` fissando un terminale compatibile:

```bash
TERM=xterm-256color screen -S aiweek_research
```

I comandi di esecuzione lunga documentati qui includono già `TERM=xterm-256color`.

### `screen` non esiste

Su macOS di solito è già disponibile. Su Linux installalo con il package manager della distribuzione, ad esempio `sudo apt install screen`. Su Windows usa i background job PowerShell documentati nella sezione dedicata.

### Ollama non risponde

Verifica che il servizio sia attivo e che il modello sia disponibile:

```bash
ollama list
ollama pull qwen3:4b
```

Su macOS e Windows apri l'app Ollama. Su Linux avvia `ollama serve` in una shell separata.

### Rimangono eventi pending dopo `research`

Controlla `research_error` in `output/data/events_state.json`. Per riprovare su pochi item:

```bash
python3 scripts/parse_schedule.py research --limit 1 --batch-size 1
```

### Web search fallisce con `CERTIFICATE_VERIFY_FAILED`

Soluzione preferibile: sistema la trust store Python o installa il certificato della CA/proxy locale. Su macOS, se hai installato Python da python.org, esegui anche lo script `Install Certificates.command` incluso nella cartella Python dentro `/Applications`. Su Linux verifica che il pacchetto `ca-certificates` sia installato e aggiornato. Su Windows aggiorna Python o verifica che proxy e antivirus non intercettino TLS.

Fallback esplicito:

```bash
python3 scripts/parse_schedule.py research \
  --force-research \
  --web-search \
  --web-insecure-skip-tls-verify \
  --batch-size 1 \
  --web-delay 20 \
  --web-jitter 10 \
  --batch-delay 20 \
  --timeout 120
```
