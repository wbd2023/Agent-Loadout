from __future__ import annotations

import json
import os
from pathlib import Path

from agent_loadout.filesystem import copy_tree, make_directory, relative_link, tree_hash
from agent_loadout.paths import LoadoutPaths


def write_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2) + "\n")


def build_environment(root: Path, *, candidate_drift: bool = False) -> tuple[LoadoutPaths, Path]:
    home = root / "home"
    paths = LoadoutPaths(
        home=home,
        config_home=root / "config",
        state_home=root / "state",
        cache_home=root / "cache",
    )

    for directory in (
        paths.agents,
        paths.config,
        paths.state,
        paths.cache,
        paths.owned,
        paths.sources,
        paths.claude.parent,
        paths.omp_config.parent,
    ):
        directory.mkdir(parents=True, exist_ok=True)

    skill = paths.owned / "demo"
    skill.mkdir(mode=0o755)
    (skill / "SKILL.md").write_text("---\nname: demo\n---\n\n# Demo\n")
    os.chmod(skill / "SKILL.md", 0o644)
    digest = tree_hash(skill)

    catalog = {
        "schemaVersion": 3,
        "skills": {
            "demo": {
                "provider": "william",
                "treeSha256": digest,
                "state": "active",
            }
        },
        "activation": {
            "shared": ["demo"],
            "adapters": {"omp": [], "claude": []},
        },
    }
    candidates = {
        "demo": [
            {"provider": "william", "treeSha256": digest},
            {"provider": "mirror", "treeSha256": digest},
        ]
    }
    evidence = {
        "schemaVersion": 1,
        "providers": {
            "william": {"kind": "owned"},
            "mirror": {"kind": "owned"},
        },
        "skills": {
            "demo": {
                "reviewStatus": "owned-reviewed",
                "reviewedTreeSha256": digest,
            }
        },
        "candidates": candidates,
    }

    write_json(paths.catalog, catalog)
    write_json(paths.evidence, evidence)

    make_directory(paths.bundles, 0o755)
    make_directory(paths.bundles / "william", 0o755)
    make_directory(paths.bundles / "william" / "skills", 0o755)
    copy_tree(skill, paths.bundles / "william" / "skills" / "demo")

    make_directory(paths.shared, 0o755)
    relative_link(
        paths.shared / "demo",
        paths.bundles / "william" / "skills" / "demo",
    )

    make_directory(paths.adapters, 0o755)
    make_directory(paths.adapters / "omp", 0o755)
    make_directory(paths.adapters / "claude", 0o755)
    relative_link(
        paths.adapters / "claude" / "demo",
        paths.bundles / "william" / "skills" / "demo",
    )
    relative_link(paths.claude, paths.adapters / "claude")

    write_json(paths.live_catalog, catalog)
    live_evidence = {**evidence, "candidates": {} if candidate_drift else candidates}
    write_json(paths.live_evidence, live_evidence)

    paths.omp_config.write_text("skills:\n  customDirectories: []\n")
    os.chmod(paths.omp_config, 0o600)

    bin_dir = root / "bin"
    bin_dir.mkdir()
    omp = bin_dir / "omp"
    omp.write_text(
        "#!/usr/bin/env python3\n"
        "import json, os\n"
        "path = os.path.join(os.environ['HOME'], '.agents', 'skill-adapters', 'omp')\n"
        "print(json.dumps({'value': [path]}))\n"
    )
    os.chmod(omp, 0o755)
    return paths, bin_dir
