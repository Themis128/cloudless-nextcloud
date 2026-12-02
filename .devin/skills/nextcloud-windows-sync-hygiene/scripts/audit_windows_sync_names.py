#!/usr/bin/env python3
"""Audit a Nextcloud server-side files tree for names Windows clients cannot represent.

The audit is deliberately read-only. It reports two classes:
1. case-insensitive sibling collisions (Ops vs ops in the same parent)
2. filenames invalid/problematic on Windows (reserved names, forbidden chars,
   trailing dot/space, control chars, overlong components)

Typical server-side root:
  /srv/dev-disk-by-uuid-.../workspace/nextcloud-data/<user>/files

If pointed at the parent data directory containing multiple users, each user's
files/ tree is audited independently because collisions only matter within one
sync account.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Iterable, Iterator

INVALID_CHARS = set('<>:"/\\|?*')
RESERVED = {"CON", "PRN", "AUX", "NUL"} | {f"COM{i}" for i in range(1, 10)} | {f"LPT{i}" for i in range(1, 10)}


@dataclass
class Finding:
    kind: str
    parent: str
    names: list[str]
    detail: str

    def to_dict(self) -> dict:
        return asdict(self)


def windows_name_problems(name: str) -> list[str]:
    problems: list[str] = []
    bad_chars = sorted(ch for ch in name if ch in INVALID_CHARS or ord(ch) < 32)
    if bad_chars:
        shown = "".join(f"U+{ord(c):04X}" for c in bad_chars)
        problems.append(f"forbidden/control character(s): {shown}")
    if name.endswith((" ", ".")):
        problems.append("trailing space or dot")
    stem = name.split(".", 1)[0].upper()
    if stem in RESERVED:
        problems.append(f"reserved Windows device basename: {stem}")
    if len(name) > 255:
        problems.append(f"component length {len(name)} > 255")
    if re.search(r"(?i)^\.?~", name):
        # Not invalid, but useful context when investigating sync temp files.
        pass
    return problems


def iter_scan_roots(root: Path) -> Iterator[Path]:
    root = root.resolve()
    if root.name == "files":
        yield root
        return
    user_file_roots = sorted(p / "files" for p in root.iterdir() if p.is_dir() and (p / "files").is_dir()) if root.exists() else []
    if user_file_roots:
        yield from user_file_roots
    else:
        yield root


def audit_root(root: Path, exclude_names: set[str]) -> list[Finding]:
    findings: list[Finding] = []
    root = root.resolve()
    if not root.exists():
        return [Finding("root-missing", str(root), [], "scan root does not exist")]

    for dirpath, dirnames, filenames in os.walk(root, topdown=True, followlinks=False):
        dirnames[:] = [d for d in dirnames if d not in exclude_names]
        filenames = [f for f in filenames if f not in exclude_names]
        entries = [(name, "dir") for name in dirnames] + [(name, "file") for name in filenames]

        by_fold: dict[str, list[tuple[str, str]]] = {}
        for name, typ in entries:
            by_fold.setdefault(name.casefold(), []).append((name, typ))
        for folded, matches in sorted(by_fold.items()):
            exact_names = {m[0] for m in matches}
            if len(exact_names) > 1:
                findings.append(Finding(
                    "case-collision",
                    dirpath,
                    sorted(exact_names),
                    "sibling names differ only by Unicode case folding; Windows clients cannot represent both",
                ))

        for name, _typ in entries:
            problems = windows_name_problems(name)
            if problems:
                findings.append(Finding(
                    "windows-invalid-name",
                    dirpath,
                    [name],
                    "; ".join(problems),
                ))
    return findings


def print_human(scan_root: Path, findings: list[Finding]) -> None:
    if not findings:
        print(f"OK {scan_root}: no Windows sync filename findings")
        return
    print(f"FINDINGS {scan_root}: {len(findings)}")
    for f in findings:
        names = " | ".join(f.names)
        print(f"- {f.kind}: parent={f.parent} names={names} detail={f.detail}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("root", type=Path, help="Nextcloud user files root, or parent data directory containing users")
    ap.add_argument("--json", action="store_true", help="emit machine-readable JSON")
    ap.add_argument("--fail-on-findings", action="store_true", help="exit 1 when findings exist")
    ap.add_argument("--exclude", action="append", default=[], help="exact basename to exclude; repeatable")
    args = ap.parse_args()

    exclude = set(args.exclude)
    all_results = []
    finding_count = 0
    for scan_root in iter_scan_roots(args.root):
        findings = audit_root(scan_root, exclude)
        finding_count += len(findings)
        all_results.append({
            "scan_root": str(scan_root),
            "finding_count": len(findings),
            "findings": [f.to_dict() for f in findings],
        })

    if args.json:
        print(json.dumps({"root": str(args.root), "finding_count": finding_count, "scans": all_results}, indent=2, ensure_ascii=False))
    else:
        for result in all_results:
            scan_root = Path(result["scan_root"])
            findings = [Finding(**f) for f in result["findings"]]
            print_human(scan_root, findings)
        print(f"total_findings={finding_count}")

    return 1 if args.fail_on_findings and finding_count else 0


if __name__ == "__main__":
    raise SystemExit(main())
