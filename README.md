# Ashnova company operating system

Agents do the work and propose anything that would leave the company. The owner decides. Everything is logged.

**Built so far (stage 1):** the approval queue, activity log, pause switch, spending limit, nightly run and owner dashboard. **Started (stage 2):** research claims with sources, and the content calendar. No language model and no outside account is connected yet, so nothing can be sent, published or bought. Most nightly tasks report "Could not start" and say what they need.

## Run it

You need Python 3.11 or newer.

Windows (Command Prompt):

```
python -m venv .venv
.venv\Scripts\pip install .
.venv\Scripts\company-os set-password
.venv\Scripts\company-os web
```

macOS or Linux: the same, with `.venv/bin/` in place of `.venv\Scripts\`.

Open http://localhost:8400 and sign in. In a second window, start the worker, which runs the night from 10 PM to 4 AM India time and carries out approved actions:

```
.venv\Scripts\company-os worker
```

The night runs only while the worker is running and the computer is awake. It does not need Claude to be open.

| Command | What it does |
|---|---|
| `company-os rehearse` | Runs the whole night's plan now |
| `company-os propose drafts.json` | Puts drafts in the approval queue |
| `company-os add-research claims.json` | Adds research claims and their sources |
| `company-os pause` | Pauses everything. Only the dashboard can resume |

Company data lives in `data/`, or in the folder named by `COMPANY_OS_DATA`. It is never committed.

## Work on it

```
pip install -e ".[test]"
pytest
```

- [Architecture](docs/architecture.md): how it works, the agents, the database and the rules it enforces
- [Roadmap](docs/roadmap.md): what comes next and what each stage needs from the owner
