"""`python -m runlab_client demo | login | whoami | logout | worker | import | format | verdict | link | unlink | mcp`:
the `runlab` command, for when neither `runlab` nor `runlab-client` is on PATH."""

from runlab_client import main

raise SystemExit(main(prog="python -m runlab_client"))
