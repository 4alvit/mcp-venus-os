"""The single-source version gate and the artifact guard, on this tree."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile
from collections.abc import Iterator
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "version_state.py"


@pytest.fixture
def workdir() -> Iterator[Path]:
    """A scratch directory inside the checkout, because the guard confines paths to it."""
    path = Path(tempfile.mkdtemp(dir=ROOT))
    yield path
    shutil.rmtree(path, ignore_errors=True)


def run(*arguments: str, cwd: Path = ROOT) -> subprocess.CompletedProcess[str]:
    """Run one version-state command in a tree and capture its answer."""
    return subprocess.run(  # noqa: S603 - a literal argv, no shell
        [sys.executable, str(SCRIPT), *arguments],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )


def wheel(directory: Path, version: str) -> Path:
    """Write a wheel whose metadata carries one version."""
    artifact = directory / f"demo-{version}-py3-none-any.whl"
    with zipfile.ZipFile(artifact, "w") as archive:
        archive.writestr(
            f"demo-{version}.dist-info/METADATA",
            f"Metadata-Version: 2.1\nName: demo\nVersion: {version}\n",
        )
    return artifact


def test_the_committed_tree_carries_the_placeholder() -> None:
    result = run("check")
    assert result.returncode == 0, result.stderr
    evidence = json.loads(result.stdout)
    assert evidence[0]["authored"] == "VERSION"
    placeholders = {item["path"]: item["placeholder"] for item in evidence[0]["placeholders"]}
    assert placeholders
    for path, placeholder in placeholders.items():
        assert placeholder in (ROOT / path).read_text(), path


def test_a_hand_edited_manifest_names_the_placeholder(tmp_path: Path) -> None:
    tree = tmp_path / "tree"
    (tree / "scripts").mkdir(parents=True)
    for item in (ROOT / "scripts").iterdir():
        if item.is_file():
            (tree / "scripts" / item.name).write_bytes(item.read_bytes())
    (tree / "VERSION").write_bytes((ROOT / "VERSION").read_bytes())
    policy = json.loads((ROOT / ".release-policy.json").read_text())
    (tree / ".release-policy.json").write_text(json.dumps(policy))
    placeholder = ""
    for declaration in policy["versioning"]["files"]:
        target = tree / declaration["path"]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((ROOT / declaration["path"]).read_bytes())
    for declaration in policy["versioning"]["files"]:
        text = (tree / declaration["path"]).read_text()
        for candidate in ("0.0.0+state", "0.0.0-state"):
            if candidate in text:
                placeholder = candidate
                target = tree / declaration["path"]
                break
        if placeholder:
            break
    assert placeholder
    target.write_text(target.read_text().replace(placeholder, "1.2.3"))
    result = run("check", cwd=tree)
    assert result.returncode == 1
    assert placeholder in result.stderr


def test_the_guard_refuses_a_placeholder_artifact(workdir: Path) -> None:
    artifact = wheel(workdir, "0.0.0+state")
    result = run("guard", str(artifact))
    assert result.returncode == 1
    assert "placeholder" in result.stderr


def test_the_guard_accepts_a_channel_artifact(workdir: Path) -> None:
    artifact = wheel(workdir, "0.2.23b3")
    result = run("guard", str(artifact))
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)[0]["version"] == "0.2.23b3"


def test_the_guard_refuses_a_path_outside_the_tree(tmp_path: Path) -> None:
    artifact = wheel(tmp_path, "1.2.3")
    result = run("guard", str(artifact))
    assert result.returncode == 1
    assert "outside" in result.stderr


def test_the_readers_refuse_an_unsafe_member(workdir: Path) -> None:
    artifact = workdir / "demo-1.2.3.tar.gz"
    with tarfile.open(artifact, "w:gz") as archive:
        payload = b"metadata"
        info = tarfile.TarInfo("../PKG-INFO")
        info.size = len(payload)
        archive.addfile(info, __import__("io").BytesIO(payload))
    sys.path.insert(0, str(ROOT / "scripts"))
    import version_state  # noqa: PLC0415

    with pytest.raises(version_state.VersionStateError, match="unsafe path"):
        version_state._sdist_version(artifact)
