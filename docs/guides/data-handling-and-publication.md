# Dati, pubblicazione e licenze

Questa guida copre la struttura del pacchetto, la gestione dei dati reali, le regole di pubblicazione e il dettaglio sulle licenze.

## Licenza

Il progetto separa codice e contenuti:

- codice in `scripts/`: Apache License 2.0, disponibile in [LICENSE](../../LICENSE);
- documentazione e sample sintetici: Creative Commons Attribution 4.0 International, descritta in [LICENSE-CONTENT.md](../../LICENSE-CONTENT.md);
- attribuzione pubblica: [NOTICE](../../NOTICE).

Questa combinazione consente uso, copia, modifica e redistribuzione. Il codice usa una licenza adatta al software; README, documentazione e sample usano una licenza CC.

Se forki il toolkit, aggiorna la URL del pacchetto in [NOTICE](../../NOTICE) e [LICENSE-CONTENT.md](../../LICENSE-CONTENT.md) con la URL canonica della tua copia. La URL di riferimento attuale è `https://github.com/alessandroraffa/ai-week-schedule-toolkit`.

Per redistribuire documentazione o sample modificati, indica anche che sono state effettuate modifiche, come previsto da CC BY 4.0.

## Layout

| Path                                           | Ruolo                                                |
| ---------------------------------------------- | ---------------------------------------------------- |
| [README.md](../../README.md)                   | Punto di ingresso pubblico e guida operativa.        |
| [LICENSE](../../LICENSE)                       | Licenza Apache-2.0 per il codice.                    |
| [LICENSE-CONTENT.md](../../LICENSE-CONTENT.md) | Licenza CC BY 4.0 per documentazione e sample.       |
| [NOTICE](../../NOTICE)                         | Attribuzione autore e URL del pacchetto originale.   |
| `input/schedule.sample.html`                   | HTML sintetico pubblicabile.                         |
| `input/schedule.html`                          | HTML reale locale, ignorato da git.                  |
| `input/profiles/*.sample.json`                 | Profilo attendee sintetico pubblicabile.             |
| `input/profiles/*.json`                        | Profili attendee locali, ignorati da git.            |
| `scripts/parse_schedule.py`                    | Parser, verifica integrità, arricchimento tag/topic. |
| `scripts/build_custom_schedule.py`             | Generatore schedule personale e Markdown associato.  |
| `output/data/*.sample.*`                       | Output sintetici pubblicabili.                       |
| `output/data/*.json`, `output/data/*.csv`      | Output reali locali, ignorati da git.                |
| `output/docs/*.sample.md`                      | Documento Markdown sintetico pubblicabile.           |
| `output/docs/*.md`                             | Markdown reali locali, ignorati da git.              |
| `output/logs/`                                 | Log locali, ignorati salvo sample.                   |
| `output/runtime/`                              | PID/runtime file locali, ignorati salvo sample.      |

## Dati reali e pubblicazione

La `.gitignore` locale protegge i file che possono contenere dati proprietari, personali o derivati dalla piattaforma evento.

La sezione "pubblicazione" riguarda solo chi decide di creare un fork GitHub, rendere pubblico il proprio clone o condividere una copia del pacchetto. Se usi il toolkit solo in locale, queste regole restano comunque utili come protezione, ma non devi eseguire comandi git di pulizia.

Ignorati:

- `input/schedule.html`;
- `input/profiles/*.json`;
- `output/data/*.json`;
- `output/data/*.csv`;
- `output/docs/*.md`;
- `output/logs/*`;
- `output/runtime/*`.

Esplicitamente non ignorati:

- `input/schedule.sample.html`;
- `input/profiles/attendee_profile.sample.json`;
- `output/data/*.sample.json`;
- `output/data/*.sample.csv`;
- `output/docs/*.sample.md`;
- `output/logs/*.sample.log`;
- `output/runtime/*.sample.pid`.

Se un file reale fosse già tracciato da git, `.gitignore` non basta. Prima di pubblicare rimuovilo dall'indice senza cancellarlo dal disco:

```bash
git rm --cached input/schedule.html
git rm --cached output/data/events.json
```
