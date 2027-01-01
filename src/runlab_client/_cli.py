"""The command line's parser: it names the option or command a misspelled one is closest to,
and fills in what may be left out (the default project, `--a` / `--b` as two words)."""
from __future__ import annotations

import argparse
import difflib
import sys
from collections.abc import Sequence
from typing import Any, NoReturn

NEEDS_PROJECT = ("plan", "compare", "report", "record", "import", "format")


class Parser(argparse.ArgumentParser):
    """`given`: the words of the command line (the parsers of the commands share them)."""

    given: Sequence[str] = ()

    def __init__(self, *args: Any, given: Sequence[str] | None = None, **kw: Any) -> None:
        super().__init__(*args, **kw)
        if given is not None:
            Parser.given = given

    def error(self, message: str) -> NoReturn:
        super().error(message + self._closest())

    def _closest(self) -> str:
        """" (did you mean --margin, not --margn?)" for each option this parser lacks, or for
        a command it lacks."""
        hints = []
        for word in self.given:
            if word == "--":
                break
            name = word.partition("=")[0]
            if name.startswith("--"):
                known = [o for o in self._option_string_actions if o.startswith("--")]
                if " " in name or any(o.startswith(name) for o in known):
                    continue                    # a value, or an option argparse accepts short
            elif self._subparsers and not name.startswith("-"):
                known = [c for a in self._subparsers._group_actions for c in a.choices or ()]
                if name in known:
                    break
            else:
                continue
            if near := difflib.get_close_matches(name, known, 1, 0.7):
                hints.append(f"{near[0]}, not {name}")
            if not name.startswith("--"):
                break
        return f" (did you mean {'; '.join(hints)}?)" if hints else ""

    def finish(self, command: argparse.ArgumentParser, args: Any, extra: list[str]) -> None:
        """Refuse the words no option took, after `runlab compare A B` took two as the arms,
        and fill in the default project."""
        if args.command in ("plan", "compare"):
            if len(extra) > 1 and not any(w.startswith("-") for w in extra[:2]):
                if args.a is not None or args.b is not None:
                    command.error("name the arms once: as --a A --b B or as A B")
                args.a, args.b, *extra = extra
            if not extra and (args.a is None or args.b is None):
                command.error("name the two arms: the one with the change, then the baseline")
        if extra:
            # without the options' values: one may be a token
            named = [w.partition("=")[0] if w.startswith("-") else w
                     for before, w in zip(["", *extra[:-1]], extra, strict=True)
                     if w.startswith("-") or not before.startswith("-")]
            command.error(f"unrecognized arguments: {' '.join(named)}")
        starts = args.command == "worker" and not args.study
        if (args.command in NEEDS_PROJECT or starts) and args.project is None:
            from . import _printable, default_project

            name, where = default_project()
            if name:
                args.project = name
                print(f"project: {_printable(name)} (from {where})", file=sys.stderr)
            elif not starts:                    # the worker lists all it needs itself
                command.error("give --project NAME, or save a default with "
                              f"`{args.prog} use NAME`")
