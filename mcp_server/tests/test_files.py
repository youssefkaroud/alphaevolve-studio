from __future__ import annotations

from pathlib import Path

import pytest

from mcp_server.files import FileAccessError, list_files, read_file, search_files


def test_read_list_and_search_are_confined_to_safe_files(tmp_path: Path) -> None:
    (tmp_path / "README.md").write_text("alpha\nbeta alpha\n", encoding="utf-8")
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.py").write_text("print('alpha')\n", encoding="utf-8")
    (tmp_path / ".env").write_text("TOKEN=do-not-read\n", encoding="utf-8")
    (tmp_path / ".arena").mkdir()
    (tmp_path / ".arena" / "arena-mcp-token").write_text("do-not-read", encoding="utf-8")
    (tmp_path / "binary.bin").write_bytes(b"a\x00b")

    listed = list_files(tmp_path)
    assert listed["files"] == ["README.md", "binary.bin", "src/app.py"]
    assert read_file(tmp_path, "README.md")["content"] == "alpha\nbeta alpha\n"
    assert read_file(tmp_path, "README.md", start_line=2)["content"] == "beta alpha\n"
    assert search_files(tmp_path, "alpha")["count"] == 3
    with pytest.raises(FileAccessError):
        read_file(tmp_path, ".env")
    with pytest.raises(FileAccessError):
        read_file(tmp_path, ".arena/arena-mcp-token")
    with pytest.raises(FileAccessError):
        read_file(tmp_path, "binary.bin")


def test_traversal_absolute_paths_and_symlinks_are_refused(tmp_path: Path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    (root / "safe.txt").write_text("safe", encoding="utf-8")
    (tmp_path / "outside.txt").write_text("outside", encoding="utf-8")
    (root / "escape.txt").symlink_to(tmp_path / "outside.txt")

    for path in ("../outside.txt", "/etc/passwd", "safe/../safe.txt"):
        with pytest.raises(FileAccessError):
            read_file(root, path)
    with pytest.raises(FileAccessError):
        read_file(root, "escape.txt")


def test_read_limits_and_search_limits_are_enforced(tmp_path: Path) -> None:
    (tmp_path / "lines.txt").write_text("one\ntwo\nthree\n", encoding="utf-8")
    result = read_file(tmp_path, "lines.txt", start_line=2, end_line=2, max_bytes=3)
    assert result["content"] == "two"
    assert result["truncated"] is True
    assert search_files(tmp_path, "o", max_results=1)["truncated"] is True
    with pytest.raises(FileAccessError):
        read_file(tmp_path, "lines.txt", start_line=0)
    with pytest.raises(FileAccessError):
        search_files(tmp_path, "")
