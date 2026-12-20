#!/usr/bin/env python3
"""Manage and bump Body Language's canonical version in `pyproject.toml`."""

import argparse
import re
import tomllib
from pathlib import Path

VERSION_LINE_RE = re.compile(r'^(version\s*=\s*")([^"]+)(")', re.MULTILINE)


def read_pyproject_version(pyproject_path: Path) -> str:
    """Reads `project.version` from `pyproject.toml`."""
    data = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
    ver = data.get("project", {}).get("version")
    if not isinstance(ver, str) or not ver.strip():
        raise ValueError(f"project.version not found in {pyproject_path}")
    return ver.strip()


def bump_semver_patch(version: str) -> str:
    """Increments the trailing integer segment of a version string (e.g. 0.5.0 -> 0.5.1)."""
    parts = version.strip().split(".")
    if not parts or not parts[-1].isdigit():
        raise ValueError(f"Cannot patch-bump non-numeric trailing segment in '{version}'")
    parts[-1] = str(int(parts[-1]) + 1)
    return ".".join(parts)


def write_pyproject_version(pyproject_path: Path, new_version: str) -> None:
    """Updates `version = "..."` in `pyproject.toml` in-place while preserving formatting."""
    raw = pyproject_path.read_text(encoding="utf-8")
    if not VERSION_LINE_RE.search(raw):
        raise ValueError(f"Could not locate version assignment in {pyproject_path}")
    updated = VERSION_LINE_RE.sub(rf"\g<1>{new_version}\3", raw, count=1)
    pyproject_path.write_text(updated, encoding="utf-8")


def main() -> None:
    repo_root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--pyproject",
        type=Path,
        default=repo_root / "pyproject.toml",
        help="Path to pyproject.toml",
    )
    parser.add_argument(
        "--bump",
        action="store_true",
        help="Increment the patch version in pyproject.toml.",
    )
    parser.add_argument(
        "--set",
        dest="set_version",
        type=str,
        default=None,
        help="Explicitly set version in pyproject.toml.",
    )
    args = parser.parse_args()

    current = read_pyproject_version(args.pyproject)
    if args.set_version:
        target = args.set_version.strip()
        write_pyproject_version(args.pyproject, target)
        print(target)
    elif args.bump:
        target = bump_semver_patch(current)
        write_pyproject_version(args.pyproject, target)
        print(target)
    else:
        print(current)


if __name__ == "__main__":
    main()
