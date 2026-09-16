from __future__ import annotations

import argparse
import json
import sys
from importlib.resources import files

from .application import validate_foundation
from .errors import LoadoutError
from .paths import LoadoutPaths

_SCHEMA_FILES = {
    "desired": "desired.schema.json",
    "reviews": "reviews.schema.json",
    "observations": "observations.schema.json",
}


def schema_bytes(kind: str) -> bytes:
    """Return one packaged foundation JSON Schema."""

    return files("agent_loadout.schemas").joinpath(_SCHEMA_FILES[kind]).read_bytes()


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(
        description="Validate Agent Loadout configuration and private foundation records."
    )
    root.set_defaults(format="text")
    commands = root.add_subparsers(dest="command")

    validate = commands.add_parser("validate", help="Validate foundation records and trust.")
    validate.add_argument("--format", choices=("text", "json"), default="text")

    schema = commands.add_parser("schema", help="Print one packaged JSON Schema.")
    schema.add_argument("kind", choices=tuple(_SCHEMA_FILES))
    return root


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    command = args.command or "validate"

    try:
        if command == "schema":
            sys.stdout.buffer.write(schema_bytes(args.kind))
            sys.stdout.buffer.write(b"\n")
            return 0

        result = validate_foundation(LoadoutPaths.from_environment())
        if args.format == "json":
            print(json.dumps(result, indent=2, sort_keys=True))
        else:
            print(f"valid desired state {result['desired_id']}")
            print(
                "Library: "
                f"{result['library']} Skills; "
                f"shared={result['shared']}; "
                f"OMP={result['omp_effective']}; "
                f"Claude={result['claude_effective']}"
            )
            print(
                "Trust: "
                f"approvals={result['approvals']}; "
                f"revocations={result['revocations']}; "
                f"observations={result['observations']}"
            )
        return 0
    except LoadoutError as error:
        print(
            json.dumps(
                {
                    "error": error.code.value,
                    "message": error.message,
                    "details": dict(error.details),
                },
                sort_keys=True,
            ),
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
