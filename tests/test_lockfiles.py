"""The lock files must stay in step with pyproject.toml.

Regenerate both after changing dependencies (needs `uv`):

    uv pip compile pyproject.toml --extra dev --universal \
        --python-version 3.12 --generate-hashes -o requirements-dev.lock
    uv pip compile pyproject.toml --universal --python-version 3.12 \
        --generate-hashes -c requirements-dev.lock -o requirements.lock
"""

import re
import tomllib
from pathlib import Path

import pytest
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

ROOT = Path(__file__).resolve().parent.parent
PROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
RUNTIME = PROJECT["project"]["dependencies"]
DEVELOPMENT = RUNTIME + PROJECT["project"]["optional-dependencies"]["dev"]


def _locked(name: str) -> dict[str, str]:
    text = (ROOT / name).read_text(encoding="utf-8")
    return {
        canonicalize_name(package): version
        for package, version in re.findall(
            r"^([A-Za-z0-9._-]+)==([^\s;\\]+)", text, flags=re.MULTILINE
        )
    }


@pytest.mark.parametrize(
    ("lockfile", "declared"),
    [("requirements.lock", RUNTIME), ("requirements-dev.lock", DEVELOPMENT)],
)
def test_every_declared_dependency_is_locked_within_range(lockfile, declared) -> None:
    locked = _locked(lockfile)
    for line in declared:
        requirement = Requirement(line)
        version = locked.get(canonicalize_name(requirement.name))
        assert version, f"{requirement.name} is missing from {lockfile}"
        assert requirement.specifier.contains(version), (
            f"{lockfile} has {requirement.name} {version}, "
            f"but pyproject.toml requires {requirement.specifier}"
        )


def test_runtime_and_development_locks_agree() -> None:
    runtime, development = (
        _locked("requirements.lock"),
        _locked("requirements-dev.lock"),
    )
    assert runtime.items() <= development.items()


@pytest.mark.parametrize("lockfile", ["requirements.lock", "requirements-dev.lock"])
def test_every_locked_package_has_a_hash(lockfile) -> None:
    text = (ROOT / lockfile).read_text(encoding="utf-8")
    blocks = re.split(r"^(?=[A-Za-z0-9])", text, flags=re.MULTILINE)[1:]
    assert blocks
    for block in blocks:
        assert "--hash=sha256:" in block, block.splitlines()[0]
