import json
import shutil
import subprocess
import sys

import pytest

from hywpy.builder import build_module
from hywpy.cache import (
    MANIFEST_FILENAME,
    cache_entry_dir,
    compute_cache_key,
    restore_build,
    store_build,
)
from hywpy.config import CppConfig, ProjectConfig

HYBRID_SOURCE = """\
N = 10

cpp '''
int add(int a, int b) { return a + b; }
int scale(int x) { return x * $N; }
'''

print(add(3, 4))
print(scale(5))
"""


def test_compute_cache_key_is_deterministic_and_content_sensitive():
    base = {
        "source_path": "main.hywpy",
        "source_bytes": b"cpp '''int add() { return 1; }'''",
        "base_dir": "project",
    }

    first = compute_cache_key(**base)

    assert first == compute_cache_key(**base)
    assert first != compute_cache_key(**{**base, "source_bytes": b"changed"})
    assert first != compute_cache_key(**{**base, "source_path": "other.hywpy"})
    assert first != compute_cache_key(**{**base, "base_dir": "other"})
    assert first != compute_cache_key(**{**base, "module_name": "_other"})
    assert first != compute_cache_key(**{**base, "host": "cpp"})


def test_compute_cache_key_changes_with_cpp_config():
    base = {
        "source_path": "main.hywpy",
        "source_bytes": b"abc",
        "base_dir": "project",
    }
    default = compute_cache_key(**base, config=ProjectConfig())

    assert default == compute_cache_key(**base, config=None)
    assert default != compute_cache_key(**base, config=ProjectConfig(cpp=CppConfig(flags=("-O0",))))
    assert default != compute_cache_key(
        **base, config=ProjectConfig(cpp=CppConfig(standard="c++20"))
    )
    assert default != compute_cache_key(
        **base, config=ProjectConfig(cpp=CppConfig(includes=("./include",)))
    )
    assert default != compute_cache_key(
        **base, config=ProjectConfig(cpp=CppConfig(compiler="clang++"))
    )


def test_store_and_restore_build_round_trip(tmp_path):
    cache_root = tmp_path / "cache"
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    entry = artifacts / "main.py"
    entry.write_text("print('hi')\n", encoding="utf-8")
    source_map = artifacts / "main.py.map"
    source_map.write_text('{"version": 1, "lines": [1]}\n', encoding="utf-8")

    stored_dir = store_build(
        cache_root,
        "abc123",
        files={"main.py": entry, "main.py.map": source_map},
        manifest={"exported_names": ["add"], "imported_names": ["add"], "extension": None},
    )

    assert stored_dir == cache_entry_dir(cache_root, "abc123")
    out_dir = tmp_path / "restored"
    manifest = restore_build(cache_root, "abc123", out_dir)
    assert manifest is not None
    assert manifest["key"] == "abc123"
    assert manifest["exported_names"] == ["add"]
    assert manifest["files"] == ["main.py", "main.py.map"]
    assert (out_dir / "main.py").read_text(encoding="utf-8") == "print('hi')\n"
    assert json.loads((out_dir / "main.py.map").read_text(encoding="utf-8")) == {
        "version": 1,
        "lines": [1],
    }


def test_restore_build_returns_none_for_missing_entry(tmp_path):
    assert restore_build(tmp_path / "cache", "missing", tmp_path / "out") is None


def test_restore_build_ignores_corrupt_or_incomplete_entries(tmp_path):
    cache_root = tmp_path / "cache"
    entry_dir = cache_entry_dir(cache_root, "bad")
    entry_dir.mkdir(parents=True)

    manifest_path = entry_dir / MANIFEST_FILENAME
    manifest_path.write_text("{not json", encoding="utf-8")
    assert restore_build(cache_root, "bad", tmp_path / "out1") is None

    manifest_path.write_text(
        json.dumps({"version": 1, "key": "bad", "files": ["main.py"]}),
        encoding="utf-8",
    )
    assert restore_build(cache_root, "bad", tmp_path / "out2") is None

    (entry_dir / "main.py").write_text("print(1)\n", encoding="utf-8")
    manifest_path.write_text(
        json.dumps({"version": 1, "key": "bad", "files": ["../escape.py"]}),
        encoding="utf-8",
    )
    assert restore_build(cache_root, "bad", tmp_path / "out3") is None

    manifest_path.write_text(
        json.dumps({"version": 1, "key": "other", "files": ["main.py"]}),
        encoding="utf-8",
    )
    assert restore_build(cache_root, "bad", tmp_path / "out4") is None


def test_store_build_rejects_unsafe_artifact_names(tmp_path):
    file_path = tmp_path / "main.py"
    file_path.write_text("x = 1\n", encoding="utf-8")

    with pytest.raises(ValueError, match="invalid cache artifact name"):
        store_build(tmp_path / "cache", "key", files={"../evil.py": file_path}, manifest={})


def test_build_module_reuses_cache_and_invalidates_on_source_change(tmp_path):
    source = tmp_path / "plain.hywpy"
    source.write_text("print('hello')\n", encoding="utf-8")
    cache_root = tmp_path / ".hywpycache"

    first = build_module(source, output_dir=tmp_path / "out1", cache_dir=cache_root)

    assert first.cache_hit is False
    assert first.cache_key is not None
    assert first.compiled is None
    assert (cache_entry_dir(cache_root, first.cache_key) / MANIFEST_FILENAME).is_file()

    second = build_module(source, output_dir=tmp_path / "out2", cache_dir=cache_root)

    assert second.cache_hit is True
    assert second.cache_key == first.cache_key
    assert second.exported_names == first.exported_names == ()
    assert second.generated == first.generated
    assert second.extension_path is None
    assert (tmp_path / "out2" / "main.py").read_text(encoding="utf-8") == "print('hello')\n"

    source.write_text("print('bye')\n", encoding="utf-8")
    third = build_module(source, output_dir=tmp_path / "out3", cache_dir=cache_root)

    assert third.cache_hit is False
    assert third.cache_key != first.cache_key
    assert third.generated.source == "print('bye')\n"

    manifest_path = cache_entry_dir(cache_root, third.cache_key) / MANIFEST_FILENAME
    manifest_path.write_text("{broken", encoding="utf-8")
    fourth = build_module(source, output_dir=tmp_path / "out4", cache_dir=cache_root)

    assert fourth.cache_hit is False
    assert fourth.generated.source == "print('bye')\n"


@pytest.mark.skipif(shutil.which("g++") is None, reason="g++ not available")
def test_build_module_reuses_compiled_extension_from_cache(tmp_path):
    source = tmp_path / "math.hywpy"
    source.write_text(HYBRID_SOURCE, encoding="utf-8")
    cache_root = tmp_path / ".hywpycache"

    first = build_module(source, output_dir=tmp_path / "out1", cache_dir=cache_root)

    assert first.cache_hit is False
    assert first.compiled is not None
    assert first.extension_path is not None
    assert first.extension_path.exists()
    assert first.exported_names == ("add", "scale")

    second = build_module(source, output_dir=tmp_path / "out2", cache_dir=cache_root)

    assert second.cache_hit is True
    assert second.cache_key == first.cache_key
    assert second.compiled is None
    assert second.extension_path is not None
    assert second.extension_path.is_file()
    assert second.extension_path.parent == tmp_path / "out2"
    assert second.generated.source == first.generated.source
    assert second.generated.line_map == first.generated.line_map
    assert second.generated.imported_names == ("add", "scale")
    assert second.exported_names == ("add", "scale")

    completed = subprocess.run(
        [sys.executable, str(second.entry_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        cwd=tmp_path / "out2",
    )
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.splitlines() == ["7", "50"]
