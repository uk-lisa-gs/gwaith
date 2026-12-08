"""Show the Slurm status of a bash-exported GWAITH workflow.

Lists the workflow's pending, running and failed jobs (every node with
``--long``), then a per-round summary and a "Round X of Y" line.
"""

import argparse
import getpass
import os
import sys
import time
from pathlib import Path

from gwaith import add_gwaith_common_options, init_logging
from gwaith.workflow.status import node_statuses, query_sacct, query_squeue, render


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "workflow_dir", nargs="?", default="submitdir", type=Path,
        help="Workflow directory written by the bash exporter (default: submitdir)",
    )
    parser.add_argument("-l", "--long", action="store_true",
                        help="List every node, not only pending, running and failed ones")
    parser.add_argument("-w", "--watch", type=float, metavar="SECONDS",
                        help="Refresh every SECONDS until interrupted")
    parser.add_argument("-u", "--user", default=os.environ.get("USER") or getpass.getuser(),
                        help="Slurm user whose jobs to query (default: current user)")
    parser.add_argument("--since", default="now-7days",
                        help="Earliest sacct start time to search (default: now-7days)")
    add_gwaith_common_options(parser)
    args = parser.parse_args(argv)
    init_logging(args.verbose)

    if not args.workflow_dir.is_dir():
        parser.error(f"Workflow directory not found: {args.workflow_dir}")

    while True:
        statuses, rounds = node_statuses(
            args.workflow_dir,
            query_squeue(args.user),
            query_sacct(args.user, args.since),
        )
        text = render(statuses, rounds, long=args.long)
        if args.watch:
            # Clear the terminal and redraw, like ``watch``.
            sys.stdout.write("\033[2J\033[H")
            sys.stdout.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}  "
                             f"{args.workflow_dir.resolve()}\n\n")
        print(text, flush=True)
        if not args.watch:
            return 0
        try:
            time.sleep(args.watch)
        except KeyboardInterrupt:
            return 0


if __name__ == "__main__":
    raise SystemExit(main())
