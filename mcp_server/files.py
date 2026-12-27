"""Read-only, confined file operations for the Studio MCP server."""

from __future__ import annotations

import os
import stat
from collections.abc import Iterator
from pathlib import Path, PurePosixPath, PureWindowsPath

MAX_FILE_BYTES = 1024 * 1024
MAX_READ_BYTES = 64 * 1024
DEFAULT_MAX_ENTRIES = 200
MAX_ENTRIES = 1000
DEFAULT_MAX_RESULTS = 50
MAX_RESULTS = 200

# These directories can contain credentials, generated data, or large artifacts.
BLOCKED_DIRECTORIES = {
    ".git",
    ".arena",
    ".ssh",
    ".aws",
    ".gnupg",
    ".kube",
    ".config",
    ".studio",
    ".venv",
    "venv",
    "env",
    "node_modules",
    "__pycache__",
    ".mypy_cache",
    ".ruff_cache",
    ".pytest_cache",
    "build",
    "dist",
    "target",
    "runs",
}
BLOCKED_FILENAMES = {
    ".env",
    ".git",
    ".git-credentials",
    ".gitconfig",
    ".netrc",
    ".npmrc",
    ".pypirc",
    ".dockerconfigjson",
    "id_rsa",
    "id_dsa",
    "id_ed25519",
    "credentials",
    "credentials.json",
    "secrets.json",
    "secret.json",
    "auth.json",
    "auth.token",
    "token",
    "tokens.json",
    "password",
    "passwords",
    "passwords.json",
    "arena-mcp-token",
}
BLOCKED_SUFFIXES = (
    ".pem",
    ".key",
    ".p12",
    ".pfx",
    ".jks",
    ".keystore",
    ".kdbx",
    ".sqlite",
    ".sqlite3",
    ".sqlite3-wal",
    ".sqlite3-shm",
    ".db",
)


class FileAccessError(ValueError):
    """A safe, non-sensitive file-access error."""


def _parts(value: str, *, allow_empty: bool = False) -> tuple[str, ...]:
    if not isinstance(value, str):
        raise FileAccessError("Path must be a string")
    if not value:
        if allow_empty:
            return ()
        raise FileAccessError("Path is required")
    if "\x00" in value or "\\" in value:
        raise FileAccessError("Path contains an invalid character")
    if PurePosixPath(value).is_absolute() or PureWindowsPath(value).is_absolute() or PureWindowsPath(value).drive:
        raise FileAccessError("Absolute paths are not allowed")
    raw_parts = value.split("/")
    if any(part in ("", ".", "..") for part in raw_parts):
        raise FileAccessError("Path traversal is not allowed")
    return tuple(raw_parts)


def _blocked(parts: tuple[str, ...]) -> bool:
    if not parts:
        return False
    lowered = tuple(part.lower() for part in parts)
    if any(part in BLOCKED_DIRECTORIES for part in lowered):
        return True
    name = lowered[-1]
    if name in BLOCKED_FILENAMES or name.startswith(".env"):
        return True
    if any(name.endswith(suffix) for suffix in BLOCKED_SUFFIXES):
        return True
    return any(
        marker in name
        for marker in (
            "secret",
            "credential",
            "private_key",
            "password",
            "passwd",
            "api_key",
            "apikey",
            "access_token",
            "refresh_token",
            "auth_token",
        )
    )


def _root(root: Path) -> Path:
    try:
        resolved = Path(root).expanduser().resolve(strict=True)
    except (OSError, RuntimeError) as error:
        raise FileAccessError("Project root is unavailable") from error
    if not resolved.is_dir():
        raise FileAccessError("Project root is not a directory")
    return resolved


def _without_symlinks(root: Path, parts: tuple[str, ...]) -> Path:
    current = root
    for part in parts:
        current = current / part
        try:
            mode = current.lstat().st_mode
        except FileNotFoundError as error:
            raise FileAccessError("Path not found") from error
        if stat.S_ISLNK(mode):
            raise FileAccessError("Symbolic links are not allowed")
    return current


def _directory(root: Path, directory: str) -> Path:
    parts = _parts(directory, allow_empty=True)
    if _blocked(parts):
        raise FileAccessError("Directory is not allowed")
    current = _without_symlinks(root, parts)
    if not current.is_dir():
        raise FileAccessError("Directory not found")
    resolved = current.resolve()
    if not resolved.is_relative_to(root):
        raise FileAccessError("Directory escapes the project")
    return current


def _file(root: Path, relative: str) -> Path:
    parts = _parts(relative)
    if _blocked(parts):
        raise FileAccessError("File is not allowed")
    current = _without_symlinks(root, parts)
    if not current.is_file():
        raise FileAccessError("File not found")
    resolved = current.resolve()
    if not resolved.is_relative_to(root):
        raise FileAccessError("File escapes the project")
    return current


def _integer(value: int, name: str, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise FileAccessError(f"{name} must be between {minimum} and {maximum}")
    return value


def _text(path: Path) -> str:
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            raise FileAccessError("File is too large")
        data = path.read_bytes()
    except OSError as error:
        raise FileAccessError("File could not be read") from error
    if len(data) > MAX_FILE_BYTES or b"\x00" in data:
        raise FileAccessError("File is not readable text")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as error:
        raise FileAccessError("File is not UTF-8 text") from error


def _files(root: Path, base: Path) -> Iterator[Path]:
    for current, directories, filenames in os.walk(base, topdown=True, followlinks=False):
        current_path = Path(current)
        relative_directory = current_path.relative_to(root)
        prefix = () if str(relative_directory) == "." else relative_directory.parts
        kept = []
        for name in sorted(directories):
            candidate = current_path / name
            if not _blocked(prefix + (name,)) and not candidate.is_symlink():
                kept.append(name)
        directories[:] = kept
        for name in sorted(filenames):
            parts = prefix + (name,)
            candidate = current_path / name
            if _blocked(parts) or candidate.is_symlink() or not candidate.is_file():
                continue
            yield candidate


def list_files(root: Path, directory: str = "", max_entries: int = DEFAULT_MAX_ENTRIES) -> dict[str, object]:
    """List safe relative file names without reading their contents."""
    root = _root(root)
    max_entries = _integer(max_entries, "max_entries", 1, MAX_ENTRIES)
    base = _directory(root, directory)
    entries: list[str] = []
    truncated = False
    for path in _files(root, base):
        if len(entries) >= max_entries:
            truncated = True
            break
        entries.append(path.relative_to(root).as_posix())
    return {"files": entries, "count": len(entries), "truncated": truncated}


def read_file(
    root: Path,
    path: str,
    start_line: int = 1,
    end_line: int | None = None,
    max_bytes: int = MAX_READ_BYTES,
) -> dict[str, object]:
    """Read a bounded UTF-8 text range from one safe project file."""
    root = _root(root)
    start_line = _integer(start_line, "start_line", 1, 1_000_000)
    max_bytes = _integer(max_bytes, "max_bytes", 1, MAX_READ_BYTES)
    if end_line is not None:
        end_line = _integer(end_line, "end_line", start_line, 1_000_000)
    selected_path = _file(root, path)
    lines = _text(selected_path).splitlines(keepends=True)
    if lines and start_line > len(lines):
        raise FileAccessError("Line range is outside the file")
    if end_line is None:
        end_line = len(lines)
    content = "".join(lines[start_line - 1 : end_line]) if lines else ""
    encoded = content.encode("utf-8")
    truncated = len(encoded) > max_bytes
    if truncated:
        encoded = encoded[:max_bytes]
        content = encoded.decode("utf-8", errors="ignore")
    else:
        content = encoded.decode("utf-8")
    return {
        "path": selected_path.relative_to(root).as_posix(),
        "content": content,
        "bytes": len(encoded),
        "truncated": truncated,
    }


def _matches(root: Path, base: Path, query: str) -> Iterator[dict[str, object]]:
    for path in _files(root, base):
        try:
            text = _text(path)
        except (FileAccessError, OSError):
            continue
        relative = path.relative_to(root).as_posix()
        for line_number, line in enumerate(text.splitlines(), start=1):
            if query in line:
                yield {"path": relative, "line": line_number, "text": line[:300]}


def search_files(
    root: Path,
    query: str,
    directory: str = "",
    max_results: int = DEFAULT_MAX_RESULTS,
) -> dict[str, object]:
    """Search safe text files for a literal, case-sensitive string."""
    if not isinstance(query, str) or not 1 <= len(query) <= 200 or "\x00" in query:
        raise FileAccessError("query must contain 1 to 200 characters")
    root = _root(root)
    max_results = _integer(max_results, "max_results", 1, MAX_RESULTS)
    base = _directory(root, directory)
    matches: list[dict[str, object]] = []
    truncated = False
    for match in _matches(root, base, query):
        if len(matches) >= max_results:
            truncated = True
            break
        matches.append(match)
    return {"matches": matches, "count": len(matches), "truncated": truncated}
