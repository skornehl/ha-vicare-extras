"""Update the list of known data points from the public test data of PyViCare.

    python scripts/known_datapoints.py <PyViCare checkout>          write the list
    python scripts/known_datapoints.py <PyViCare checkout> --check  compare only
    python scripts/known_datapoints.py --commit                     the commit in the list

Only names are taken over, no values. The part `triaged` is written by hand and
kept: data points somebody reported that get no entity.
"""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from custom_components.vicare_extras.datapoint_catalog import KNOWN_FILE, MASKED, datapoint  # noqa: E402


def read_features(checkout: Path) -> dict[str, list[str]]:
    found: dict[str, set[str]] = {}
    for path in sorted((checkout / "tests" / "response").rglob("*.json")):
        content = json.loads(path.read_text(encoding="utf-8"))
        features = content.get("data") if isinstance(content, dict) else None
        for feature in features if isinstance(features, list) else []:
            if not isinstance(feature, dict) or not isinstance(feature.get("properties"), dict):
                continue
            for prop in feature["properties"] if "feature" in feature else ():
                key = datapoint(feature["feature"], prop)
                if MASKED not in key:
                    name, _, prop_name = key.partition(" ")
                    found.setdefault(name, set()).add(prop_name)
    return {name: sorted(found[name]) for name in sorted(found)}


def main(args: list[str]) -> int:
    known: dict[str, Any] = json.loads(KNOWN_FILE.read_text(encoding="utf-8"))
    if args == ["--commit"]:
        print(known["pyvicare_commit"])
        return 0
    checkout = Path(args[0])
    features = read_features(checkout)
    if not features:
        print(f"No features found in {checkout}")
        return 1
    if "--check" in args[1:]:
        if features == known["pyvicare"]:
            return 0
        print("known_datapoints.json is not what this script writes for that commit; run it again")
        return 1
    commit = subprocess.run(
        ["git", "-C", str(checkout), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    ).stdout.strip()
    known = {"pyvicare_commit": commit, "triaged": known["triaged"], "pyvicare": features}
    KNOWN_FILE.write_text(json.dumps(known, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(f"{len(features)} features from {commit}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
