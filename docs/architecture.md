# Architecture

## How it fits together

```
            Owner
              |  approve, reject, edit, pause, set budget
          Dashboard (web.py)
              |
   Database (SQLite): one file, holds the rules
              |
          Worker (nightly.py)
          /                \
   Agents (work.py)     Dispatcher (actions.py)
   propose, never send     carries out what was approved
                              |
                        Connectors (connectors.py)
                        email, LinkedIn, Instagram: none yet
```

There are two processes: the dashboard and the worker. They share one database file.

## Rules, and where they are enforced

The first group is enforced by database triggers in [`001_core.sql`](../company_os/migrations/001_core.sql), so a bug in the Python code cannot break them.

| Rule | How |
|---|---|
| Nothing goes out without the owner's approval | An action cannot start without an approval made in a signed-in owner session |
| What goes out is what the owner read | Content is frozen when proposed, and the approval is tied to its hash. An edit is a new action that needs its own approval |
| Pause stops everything | While paused, no task can start and no action can go out |
| No surprise costs | The monthly limit starts at ₹0. A cost is booked before it is paid, and refused if it would pass the limit |
| The log and decisions are permanent | Rows cannot be changed or deleted, and each log entry is sealed with the hash of the one before |

These are enforced in code:

- **Anything can pause, only the owner can resume.** The system pauses itself if the database or the log fails its nightly check.
- **Agents get a `Desk`, not the database.** It lets them propose, spend within the limit and write notes. It has no approve, resume or budget function. The CEO agent has no extra powers over security.
- **Nothing is sent twice.** A failure is retried only when a connector is certain nothing went out, up to three times. After an unclear failure or a crash, the owner is asked to check.
- **Approvals go stale after 72 hours**, counted from the approval or the scheduled time, so a long pause does not release old posts.
- **Nothing is made up.** A task that lacks something is marked "Could not start" with the reason. A research claim shows as a guess until a source with a supporting quote is linked, and as disputed if another source contradicts it. The status is worked out from the sources, never typed in. The system does not yet open the link to confirm the quote.

The brief says both "publish approved content" and "approval or scheduled publishing". This system reads it strictly: scheduled items need approval too, and the approval covers the scheduled time.

### What this does not protect against

- Someone with access to the computer and its files can alter the database, and could rebuild the log's seals. Copies of the backups on another machine are the defence, planned for stage 2.
- The dashboard answers only on the computer it runs on. Opening it to the internet needs HTTPS and a longer minimum password (now 6 characters), and is planned with hosting.
- The worker does one thing at a time, so an approved action can wait for a long task to finish.

## Agents

The owner is at the top. Each agent starts work in the roadmap stage shown. The list lives in [`org.py`](../company_os/org.py).

| Agent | Reports to | Stage |
|---|---|---|
| CEO | Owner | 1 |
| CTO | CEO | 1 |
| Market Research Agent | CEO | 2 |
| Marketing Director | CEO | 2 |
| Brand Manager, Content Strategist, SEO Agent | Marketing Director | 2 |
| LinkedIn Manager, Instagram Manager | Marketing Director | 4 |
| Video Production Agent | Marketing Director | 5 |
| Growth Analytics Agent | Marketing Director | 6 |
| CRM Manager | CEO | 3 |
| Lead Research, Customer Qualification, Outreach Drafting, Follow-up | CRM Manager | 3 |
| Sales Analytics Agent | CRM Manager | 6 |

In stage 1 the CEO and CTO jobs are plain code: a count of the night's results, and a health check with a backup.

## The night

Times are Asia/Kolkata. A task never starts early. If the worker starts late, it begins with the first task and catches up.

| Starts | Agent | Task |
|---|---|---|
| 22:00 | Market Research | Research market gaps |
| 23:00 | CTO | Work on the next product task |
| 00:00 | CTO | Check the system and back it up |
| 00:45 | Video Production | Produce videos |
| 01:30 | Content Strategist | Prepare marketing content |
| 02:15 | Lead Research | Research leads |
| 03:00 | CRM Manager | Update the sales pipeline |
| 03:30 | CEO | Review the night |
| 04:00 | | Unfinished tasks are closed and the report is written |

A failed task does not stop the night. A night the worker missed is recorded as missed. Approved actions go out at their own time, day or night.

## Database

### Built (stage 1)

| Tables | Hold |
|---|---|
| `departments`, `agents` | The company structure and each department's pause |
| `owner_account`, `owner_sessions`, `login_failures` | Owner sign-in |
| `control`, `budget`, `spending` | Pause switch, monthly limit and costs |
| `runs`, `tasks` | Each night and its work |
| `actions`, `decisions` | What agents want to do and what the owner decided |
| `activity_log` | Everything that happened |

### Started (stage 2)

| Tables | Hold |
|---|---|
| `claims`, `claim_sources` | Research statements and the quotes for or against them |
| `content_items` | The calendar. Each item links to the action that publishes it |

### Planned

Each group is added in the stage that first uses it, so unused tables do not pile up.

| Stage | Tables | Notes |
|---|---|---|
| 2 | `campaigns` | Groups calendar items under one goal |
| 3 | `companies`, `contacts`, `lead_scores`, `deals`, `interactions` | The built-in CRM. Contacts record where their details came from and whether they asked not to be contacted |
| 4 | `accounts`, `media_assets`, `publications` | Access tokens are encrypted, with the key kept outside the database |
| 5 | `video_projects`, `video_steps` | One row per pipeline step, so a failed step can be repeated alone |
| 6 | `measurements`, `experiments` | Only numbers fetched from an official source |

## Choices that can be changed later

| Choice | Why now | When to change |
|---|---|---|
| SQLite | Free, no server, one file to back up, enough for one owner and one worker | Several people or workers: move to PostgreSQL |
| Python and FastAPI with server-rendered pages | Small and quick to test, no build step | If the dashboard becomes a product |
| Built-in CRM | No cost or account | Add a connector if an outside CRM is chosen |
| No providers chosen for video or voice | Each is a connector, so the choice waits until stage 5 | |
