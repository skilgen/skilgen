from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass
import os
from pathlib import Path


DEFAULT_IGNORED_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        ".skilgen",
        "node_modules",
        "vendor",
        ".next",
        ".nuxt",
        ".turbo",
        ".vercel",
        "dist",
        "build",
        "coverage",
        ".venv",
        ".venv-api",
        "venv",
        "env",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        ".idea",
        ".vscode",
        "external-skills",
        "target",
    }
)

DEFAULT_IGNORED_FILES: frozenset[str] = frozenset({".ds_store", "thumbs.db"})


@dataclass
class WalkStats:
    """Observability counters for pruned directory traversal."""

    files_discovered: int = 0
    dirs_pruned: int = 0
    errors: int = 0


def is_ignored_dir_name(name: str, extra_ignored_dirs: Iterable[str] | None = None) -> bool:
    """Return whether a directory basename should be pruned before descending."""
    lowered = name.lower()
    if lowered in DEFAULT_IGNORED_DIRS:
        return True
    if extra_ignored_dirs is not None and lowered in {d.lower() for d in extra_ignored_dirs}:
        return True
    if lowered.startswith(".venv") or lowered.endswith(".egg-info"):
        return True
    return False


def is_ignored_rel_parts(
    parts: tuple[str, ...] | list[str],
    *,
    extra_ignored_dirs: Iterable[str] | None = None,
) -> bool:
    """Return whether any component of a relative path belongs to an ignored directory or file."""
    extra = {d.lower() for d in extra_ignored_dirs} if extra_ignored_dirs else set()
    for part in parts:
        lowered = part.lower()
        if lowered in DEFAULT_IGNORED_FILES:
            return True
        if is_ignored_dir_name(part, extra):
            return True
    return False


def iter_project_files(
    project_root: Path,
    *,
    extra_ignored_dirs: Iterable[str] | None = None,
    follow_symlinks: bool = False,
    stats: WalkStats | None = None,
) -> Iterator[Path]:
    """Yield regular files under ``project_root`` while pruning ignored directories in-place.

    Uses ``os.walk(..., topdown=True)`` and mutates ``dirnames[:]`` so ignored
    subtrees (such as ``node_modules`` or ``.git``) are never entered.
    Permission errors on individual directories increment ``stats.errors`` and
    are skipped rather than aborting the entire traversal.
    """
    root = project_root.resolve()
    if not root.exists():
        return
    extra = frozenset(d.lower() for d in extra_ignored_dirs) if extra_ignored_dirs else frozenset()

    def _on_error(_err: OSError) -> None:
        if stats is not None:
            stats.errors += 1

    for dirpath, dirnames, filenames in os.walk(
        root,
        topdown=True,
        followlinks=follow_symlinks,
        onerror=_on_error,
    ):
        current_dir = Path(dirpath)
        kept_dirs: list[str] = []
        for dirname in sorted(dirnames):
            if is_ignored_dir_name(dirname, extra):
                if stats is not None:
                    stats.dirs_pruned += 1
                continue
            if not follow_symlinks and (current_dir / dirname).is_symlink():
                if stats is not None:
                    stats.dirs_pruned += 1
                continue
            kept_dirs.append(dirname)
        dirnames[:] = kept_dirs

        for filename in sorted(filenames):
            if filename.lower() in DEFAULT_IGNORED_FILES:
                continue
            candidate = current_dir / filename
            if not follow_symlinks and candidate.is_symlink():
                continue
            try:
                if not candidate.is_file():
                    continue
            except OSError:
                if stats is not None:
                    stats.errors += 1
                continue
            if stats is not None:
                stats.files_discovered += 1
            yield candidate


def collect_project_files(
    project_root: Path,
    *,
    extra_ignored_dirs: Iterable[str] | None = None,
    follow_symlinks: bool = False,
) -> tuple[list[Path], WalkStats]:
    """Return sorted discovered files and traversal statistics."""
    stats = WalkStats()
    files = list(
        iter_project_files(
            project_root,
            extra_ignored_dirs=extra_ignored_dirs,
            follow_symlinks=follow_symlinks,
            stats=stats,
        )
    )
    return files, stats
