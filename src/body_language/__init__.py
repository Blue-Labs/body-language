"""Blue Labs — Body Language Telemetry & Medical HUD."""

import tomllib
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as pkg_version
from pathlib import Path


def _resolve_version() -> str:
    """Reads the canonical version from `pyproject.toml` (falling back to installed package metadata)."""
    pyproject_path = Path(__file__).resolve().parents[2] / "pyproject.toml"
    if pyproject_path.is_file():
        try:
            data = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
            ver = data.get("project", {}).get("version")
            if isinstance(ver, str) and ver.strip():
                return ver.strip()
        except Exception:
            pass
    try:
        return pkg_version("body-language")
    except PackageNotFoundError:
        return "0.5.0"


__version__: str = _resolve_version()
