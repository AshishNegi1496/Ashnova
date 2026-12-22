"""Command line: company-os <command>."""
import argparse
import getpass
import json
import os
import sys
from pathlib import Path

from . import actions, clock, control, lock, nightly, org, owner, research
from .db import connect, migrate


def data_folder() -> Path:
    folder = Path(os.environ.get("COMPANY_OS_DATA", "data")).resolve()
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def ready(folder: Path):
    conn = connect(folder / "company.db")
    migrate(conn)
    org.sync(conn)
    return conn


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="company-os", description="Run the company operating system.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("set-password", help="set the owner password")
    web = commands.add_parser("web", help="open the dashboard on this computer")
    web.add_argument("--port", type=int, default=8400)
    commands.add_parser("worker", help="keep the nightly schedule and send approved actions")
    commands.add_parser("rehearse", help="run the whole night's plan now")
    commands.add_parser("pause", help="pause the company")
    propose = commands.add_parser("propose", help="put drafts from a JSON file in the approval queue")
    propose.add_argument("file", type=Path)
    claims = commands.add_parser("add-research", help="add claims and their sources from a JSON file")
    claims.add_argument("file", type=Path)
    args = parser.parse_args(argv)

    folder = data_folder()
    conn = ready(folder)
    try:
        if args.command == "set-password":
            print("Nothing shows while you type. That is normal.")
            while True:
                password = getpass.getpass(f"New owner password (at least {owner.MIN_PASSWORD} characters): ")
                if len(password) < owner.MIN_PASSWORD:
                    print("That is too short. Try again.")
                elif password != getpass.getpass("Again: "):
                    print("Those two were different. Try again.")
                else:
                    break
            owner.set_password(conn, password)
            print("Password set.")
        elif args.command == "web":
            import uvicorn

            from .web import create_app
            print(f"Dashboard: http://localhost:{args.port}")
            uvicorn.run(create_app(folder / "company.db"), host="127.0.0.1", port=args.port, log_level="warning")
        elif args.command == "worker":
            with lock.hold(folder / "worker.lock"):
                print("Worker running. Nights run from 10 PM to 4 AM India time.")
                nightly.run_forever(conn, folder / "backups")
        elif args.command == "rehearse":
            run_id = nightly.rehearse(conn, folder / "backups")
            for task in conn.execute("SELECT title, status, note FROM tasks WHERE run_id = ? ORDER BY priority",
                                     (run_id,)):
                print(f"{task['status']:8} {task['title']}: {task['note']}")
        elif args.command == "pause":
            control.pause(conn, "owner", "Paused from the command line.")
            print("Paused. Resume from the dashboard.")
        elif args.command == "propose":
            for item in json.loads(args.file.read_text(encoding="utf-8")):
                if item.get("scheduled_for"):
                    item["scheduled_for"] = clock.parse(item["scheduled_for"])
                print(f"Waiting for approval: {actions.propose(conn, **item)} {item['title']}")
        elif args.command == "add-research":
            for item in json.loads(args.file.read_text(encoding="utf-8")):
                print(f"Recorded: {research.add_claim(conn, **item)} {item['statement']}")
    except KeyboardInterrupt:
        pass
    except (ValueError, RuntimeError, OSError, TypeError, lock.AlreadyRunning, actions.Refused) as error:
        print(f"Not done: {error}", file=sys.stderr)
        return 1
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
