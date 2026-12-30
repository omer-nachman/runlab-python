"""Run the CLI with `python -m runlab_client` when neither entry point is on PATH."""

from runlab_client import main

raise SystemExit(main(prog="python -m runlab_client"))
