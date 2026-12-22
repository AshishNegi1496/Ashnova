# Working in this repository

- This repository may be public. Never commit business plans, prices, prospects, customer data, secrets or anything from `data/`. Test data uses `example.com`.
- Keep the system independent of which business it runs. Business facts belong in the database.
- Nothing leaves the company except through `actions.propose` and an owner decision. Do not add another path, an automatic approval, or a way for an agent to resume or raise the budget.
- Never invent results. A task that lacks something it needs is `blocked`, with the reason.
- Migrations are append only: add `002_…sql`, do not edit one that has been merged.
- "Ashnova" is a working name. Use it only in text people see, never in package, table or variable names.
- Work on a branch, run `pytest`, open a pull request. The owner merges.
