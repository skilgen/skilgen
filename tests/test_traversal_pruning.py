import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from skilgen.core.traversal import DEFAULT_IGNORED_DIRS, WalkStats, collect_project_files, iter_project_files


class TraversalPruningTests(unittest.TestCase):
    def test_prunes_all_ignored_directories_including_nested(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for ignored in (
                ".git",
                ".skilgen",
                "node_modules",
                "vendor",
                ".next",
                "dist",
                "build",
                "coverage",
                ".venv",
                "__pycache__",
                ".pytest_cache",
                ".idea",
            ):
                d = root / ignored
                d.mkdir(parents=True)
                (d / "ignored.ts").write_text("export const x = 1;\n", encoding="utf-8")

            # Nested ignored directories inside apps/
            nested = root / "apps" / "web" / "node_modules" / "pkg"
            nested.mkdir(parents=True)
            (nested / "index.js").write_text("module.exports = {};\n", encoding="utf-8")
            nested_next = root / "apps" / "web" / ".next"
            nested_next.mkdir(parents=True)
            (nested_next / "chunk.js").write_text("// build\n", encoding="utf-8")

            # Valid files
            (root / "apps" / "web" / "src").mkdir(parents=True)
            (root / "apps" / "web" / "src" / "main.ts").write_text("console.log('ok');\n", encoding="utf-8")
            (root / "package.json").write_text('{"name": "demo"}\n', encoding="utf-8")

            visited_dirs: list[str] = []
            real_walk = os.walk

            def spy_walk(top, *args, **kwargs):
                for dirpath, dirnames, filenames in real_walk(top, *args, **kwargs):
                    visited_dirs.append(Path(dirpath).name)
                    yield dirpath, dirnames, filenames

            with patch("skilgen.core.traversal.os.walk", side_effect=spy_walk):
                files, stats = collect_project_files(root)

            rel_files = {p.relative_to(root).as_posix() for p in files}
            self.assertEqual(rel_files, {"apps/web/src/main.ts", "package.json"})
            self.assertGreaterEqual(stats.dirs_pruned, 14)
            # Prove os.walk never descended into ignored directories
            for forbidden in (".git", ".skilgen", "node_modules", "vendor", ".next", "dist", "build", "coverage", ".venv", "pkg"):
                self.assertNotIn(forbidden, visited_dirs)

    def test_skips_symlinks_by_default(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            outside = root / "outside"
            outside.mkdir()
            (outside / "secret.txt").write_text("secret", encoding="utf-8")
            project = root / "project"
            project.mkdir()
            (project / "app.py").write_text("print('hi')\n", encoding="utf-8")
            try:
                (project / "link_dir").symlink_to(outside, target_is_directory=True)
                (project / "link_file.txt").symlink_to(outside / "secret.txt")
            except OSError:
                self.skipTest("Symlinks not supported in this environment")

            files, stats = collect_project_files(project, follow_symlinks=False)
            rel_files = {p.relative_to(project).as_posix() for p in files}
            self.assertEqual(rel_files, {"app.py"})
            self.assertGreaterEqual(stats.dirs_pruned, 1)

    def test_handles_permission_errors_gracefully(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "ok.py").write_text("x = 1\n", encoding="utf-8")

            def fake_walk(top, topdown=True, followlinks=False, onerror=None):
                if onerror is not None:
                    onerror(PermissionError("denied"))
                yield str(root), [], ["ok.py"]

            stats = WalkStats()
            with patch("skilgen.core.traversal.os.walk", side_effect=fake_walk):
                files = list(iter_project_files(root, stats=stats))
            self.assertEqual([p.name for p in files], ["ok.py"])
            self.assertEqual(stats.errors, 1)

    def test_default_ignored_dirs_includes_required_set(self) -> None:
        required = {".git", ".skilgen", "node_modules", "vendor", ".next", "dist", "build", "coverage", ".venv", "venv", "__pycache__", ".pytest_cache", ".idea"}
        self.assertTrue(required.issubset(DEFAULT_IGNORED_DIRS))


if __name__ == "__main__":
    unittest.main()
