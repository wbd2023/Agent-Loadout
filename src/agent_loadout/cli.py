from __future__ import annotations

import argparse
import json
import sys
from importlib.resources import files

from .errors import LoadoutError
from .manager import LoadoutManager
from .planner import PublicationPlan


def schema_bytes(kind: str) -> bytes:
    resource = files("agent_loadout").joinpath("schemas", f"skill-{kind}.schema.json")
    return resource.read_bytes()


def print_plan(plan: PublicationPlan) -> None:
    result = plan.to_dict()
    print(f"Publication: {result['publicationId']}")
    changes = result["changes"]
    if not isinstance(changes, dict):
        raise LoadoutError("internal error: malformed plan")

    for target, value in changes.items():
        if isinstance(value, dict) and set(value) == {"add", "remove"}:
            added = value["add"]
            removed = value["remove"]
            if not isinstance(added, list) or not isinstance(removed, list):
                raise LoadoutError("internal error: malformed activation plan")
            print(f"- {target}: +{len(added)} -{len(removed)}")
            for skill_name in added:
                print(f"  + {skill_name}")
            for skill_name in removed:
                print(f"  - {skill_name}")
            continue

        if not isinstance(value, list):
            raise LoadoutError("internal error: malformed plan change")
        detail = ", ".join(str(item) for item in value) if value else "none"
        print(f"- {target}: {detail}")

    print(f"Rollback: {result['backup']}")


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(
        description="Validate, publish, verify, recover, and roll back agent skill loadouts."
    )
    root.set_defaults(format="text")
    subparsers = root.add_subparsers(dest="command")

    subparsers.add_parser("validate")

    hashes = subparsers.add_parser("hashes")
    hashes.add_argument("--format", choices=("text", "json"), default="text")

    plan = subparsers.add_parser("plan")
    plan.add_argument("--format", choices=("text", "json"), default="text")

    apply = subparsers.add_parser("apply")
    apply.add_argument("--confirm", required=True)

    schema = subparsers.add_parser("schema")
    schema.add_argument("kind", choices=("catalog", "evidence"))

    verify = subparsers.add_parser("verify")
    verify.add_argument("--format", choices=("text", "json"), default="text")

    rollback = subparsers.add_parser("rollback")
    rollback.add_argument("--confirm", required=True)

    recover = subparsers.add_parser("recover")
    recover.add_argument("transaction")
    recover.add_argument("--confirm", required=True)

    return root


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    manager = LoadoutManager()

    try:
        command = args.command or "plan"
        if command == "validate":
            documents = manager.validate()
            print(f"valid publication {documents.publication_id}")
        elif command == "hashes":
            report = manager.hashes()
            if args.format == "json":
                print(json.dumps(report.to_dict(), sort_keys=True, indent=2))
            else:
                print(f"Tree hash version: {report.tree_hash_version}")
                for skill_name, digest in sorted(report.skills.items()):
                    print(f"{skill_name} {digest}")
        elif command == "plan":
            plan = manager.plan()
            if args.format == "json":
                print(json.dumps(plan.to_dict(), sort_keys=True, indent=2))
            else:
                print_plan(plan)
        elif command == "apply":
            print(json.dumps(manager.apply(args.confirm), sort_keys=True, indent=2))
        elif command == "schema":
            sys.stdout.buffer.write(schema_bytes(args.kind))
            sys.stdout.buffer.write(b"\n")
        elif command == "verify":
            result = manager.verify()
            if args.format == "json":
                print(json.dumps(result.to_dict(), sort_keys=True, indent=2))
            else:
                print(f"verified publication {result.publication_id}")
        elif command == "recover":
            print(
                json.dumps(
                    manager.recover(args.transaction, args.confirm),
                    sort_keys=True,
                    indent=2,
                )
            )
        else:
            print(json.dumps(manager.rollback_last(args.confirm), sort_keys=True, indent=2))
        return 0
    except LoadoutError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
