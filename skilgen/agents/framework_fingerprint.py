from __future__ import annotations

from dataclasses import asdict
import json
from pathlib import Path
import re

from skilgen.core.models import FrameworkFingerprint, FrameworkMatch
from skilgen.core.traversal import iter_project_files

try:
    import tomllib
except ImportError:  # pragma: no cover
    tomllib = None  # type: ignore[assignment]


_LANGUAGE_EXTENSIONS: dict[str, str] = {
    ".py": "python",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".js": "javascript",
    ".jsx": "javascript",
    ".vue": "vue",
    ".svelte": "svelte",
    ".go": "go",
    ".rs": "rust",
    ".java": "java",
    ".cbl": "cobol",
    ".cob": "cobol",
}


def _gather_files(project_root: Path) -> set[str]:
    """Collect relative file paths and basenames using pruned directory traversal."""
    root = project_root.resolve()
    names: set[str] = set()
    for path in iter_project_files(root):
        names.add(path.name)
        names.add(path.relative_to(root).as_posix())
    return names


def _safe_json(path: Path) -> dict[str, object]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _package_json_deps(path: Path) -> tuple[set[str], set[str], str | None]:
    payload = _safe_json(path)
    deps: set[str] = set()
    dev_deps: set[str] = set()
    raw_deps = payload.get("dependencies", {})
    if isinstance(raw_deps, dict):
        deps.update(str(k).strip() for k in raw_deps if str(k).strip())
    raw_dev = payload.get("devDependencies", {})
    if isinstance(raw_dev, dict):
        dev_deps.update(str(k).strip() for k in raw_dev if str(k).strip())
    raw_peer = payload.get("peerDependencies", {})
    if isinstance(raw_peer, dict):
        deps.update(str(k).strip() for k in raw_peer if str(k).strip())
    pkg_manager = str(payload.get("packageManager", "")).strip() or None
    return deps, dev_deps, pkg_manager


def _pyproject_deps(path: Path) -> set[str]:
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return set()
    deps: set[str] = set()
    if tomllib is not None:
        try:
            payload = tomllib.loads(text)
        except Exception:
            payload = {}
        project = payload.get("project", {}) if isinstance(payload, dict) else {}
        if isinstance(project, dict):
            raw = project.get("dependencies", [])
            if isinstance(raw, list):
                for item in raw:
                    name = re.split(r"[<>=!~;\[\s]", str(item).strip(), maxsplit=1)[0].lower()
                    if name:
                        deps.add(name)
            opt = project.get("optional-dependencies", {})
            if isinstance(opt, dict):
                for items in opt.values():
                    if isinstance(items, list):
                        for item in items:
                            name = re.split(r"[<>=!~;\[\s]", str(item).strip(), maxsplit=1)[0].lower()
                            if name:
                                deps.add(name)
    if not deps:
        for match in re.findall(r'["\']([A-Za-z0-9_.-]+)(?:[<>=!~;\[\s][^"\']*)?["\']', text):
            deps.add(match.lower())
    return deps


def _score_match(name: str, evidence: list[str], *, base: float = 0.45, step: float = 0.2) -> FrameworkMatch:
    return FrameworkMatch(
        name=name,
        confidence=round(min(0.99, base + step * len(evidence)), 2),
        evidence=list(dict.fromkeys(evidence)),
    )


def _detect_signals_for_scope(
    rel_files: set[str],
    deps: set[str],
    dev_deps: set[str],
    py_deps: set[str],
    scope_prefix: str = "",
    scope_root: Path | None = None,
) -> dict[str, list[FrameworkMatch]]:
    all_js_deps = deps | dev_deps

    def _has_file(*prefixes_or_names: str) -> list[str]:
        hits: list[str] = []
        for f in sorted(rel_files):
            base = f.rsplit("/", 1)[-1]
            for pat in prefixes_or_names:
                if base == pat or base.startswith(pat) or f == pat:
                    hits.append(f"{scope_prefix}{f}" if scope_prefix and not f.startswith(scope_prefix) else f)
                    break
        return hits

    def _has_ext(*exts: str) -> list[str]:
        hits = [f for f in sorted(rel_files) if any(f.endswith(ext) for ext in exts)]
        return [f"{scope_prefix}{hits[0]}" if scope_prefix and not hits[0].startswith(scope_prefix) else hits[0]] if hits else []

    frontend: list[FrameworkMatch] = []
    backend: list[FrameworkMatch] = []
    test_framework: list[FrameworkMatch] = []
    build_tool: list[FrameworkMatch] = []

    # --- Frontend frameworks ---
    if "next" in deps or _has_file("next.config."):
        ev = []
        if "next" in deps:
            ev.append("dep:next")
        ev.extend(_has_file("next.config.")[:2])
        frontend.append(_score_match("nextjs", ev, base=0.65, step=0.15))

    if "react" in deps or "react-dom" in deps:
        ev = [f"dep:{d}" for d in ("react", "react-dom") if d in deps]
        ev.extend(_has_ext(".tsx", ".jsx"))
        frontend.append(_score_match("react", ev, base=0.55, step=0.15))

    if "vue" in deps or _has_ext(".vue"):
        ev = ["dep:vue"] if "vue" in deps else []
        ev.extend(_has_ext(".vue"))
        if ev:
            frontend.append(_score_match("vue", ev, base=0.55, step=0.18))

    if "svelte" in all_js_deps or _has_file("svelte.config.") or _has_ext(".svelte"):
        ev = ["dep:svelte"] if "svelte" in all_js_deps else []
        ev.extend(_has_file("svelte.config.")[:1])
        ev.extend(_has_ext(".svelte"))
        if ev:
            frontend.append(_score_match("svelte", ev, base=0.55, step=0.18))

    # --- Backend frameworks ---
    if "@nestjs/core" in deps or "@nestjs/common" in deps or _has_file("nest-cli.json"):
        ev = [f"dep:{d}" for d in ("@nestjs/core", "@nestjs/common") if d in deps]
        ev.extend(_has_file("nest-cli.json")[:1])
        backend.append(_score_match("nestjs", ev, base=0.65, step=0.15))

    if "express" in deps:
        backend.append(_score_match("express", ["dep:express"], base=0.65, step=0.15))

    py_imports: set[str] = set()
    if scope_root is not None:
        for entry_name in ("main.py", "app.py", "wsgi.py"):
            entry_path = scope_root / entry_name
            if entry_path.is_file():
                try:
                    text = entry_path.read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    continue
                for mod in re.findall(r"^\s*(?:import|from)\s+([A-Za-z_][A-Za-z0-9_]*)", text, flags=re.MULTILINE):
                    py_imports.add(mod.lower())

    if "fastapi" in py_deps or "fastapi" in py_imports or (_has_file("main.py") and any("app/api" in f for f in rel_files)):
        ev = ["dep:fastapi"] if "fastapi" in py_deps else ([] if "fastapi" not in py_imports else ["import:fastapi"])
        ev.extend(_has_file("main.py")[:1])
        if any("app/api" in f for f in rel_files):
            ev.append("app/api")
        if ev:
            backend.append(_score_match("fastapi", ev))

    if "django" in py_deps or _has_file("manage.py"):
        ev = ["dep:django"] if "django" in py_deps else []
        ev.extend(_has_file("manage.py")[:1])
        if len(ev) >= 1 and ("django" in py_deps or _has_file("settings.py")):
            ev.extend(_has_file("settings.py")[:1])
            backend.append(_score_match("django", ev))

    if "flask" in py_deps or "flask" in py_imports or _has_file("wsgi.py"):
        ev = ["dep:flask"] if "flask" in py_deps else ([] if "flask" not in py_imports else ["import:flask"])
        ev.extend(_has_file("wsgi.py")[:1])
        if ev:
            backend.append(_score_match("flask", ev))

    # --- ORM / Data ---
    if "@prisma/client" in deps or "prisma" in all_js_deps or any(f.endswith(".prisma") for f in rel_files):
        ev = [f"dep:{d}" for d in ("@prisma/client", "prisma") if d in all_js_deps]
        prisma_files = [f for f in sorted(rel_files) if f.endswith(".prisma")]
        if prisma_files:
            ev.append(prisma_files[0])
        backend.append(_score_match("prisma", ev, base=0.6, step=0.12))

    # --- Test frameworks ---
    if "vitest" in all_js_deps or _has_file("vitest.config."):
        ev = ["dep:vitest"] if "vitest" in all_js_deps else []
        ev.extend(_has_file("vitest.config.")[:1])
        test_framework.append(_score_match("vitest", ev, base=0.65, step=0.15))

    if "jest" in all_js_deps or _has_file("jest.config.", "jest-e2e.json"):
        ev = ["dep:jest"] if "jest" in all_js_deps else []
        ev.extend(_has_file("jest.config.", "jest-e2e.json")[:1])
        test_framework.append(_score_match("jest", ev, base=0.6, step=0.15))

    if "@playwright/test" in all_js_deps or _has_file("playwright.config."):
        ev = ["dep:@playwright/test"] if "@playwright/test" in all_js_deps else []
        ev.extend(_has_file("playwright.config.")[:1])
        test_framework.append(_score_match("playwright", ev, base=0.65, step=0.15))

    if "pytest" in py_deps or _has_file("conftest.py", "pytest.ini"):
        ev = ["dep:pytest"] if "pytest" in py_deps else []
        ev.extend(_has_file("conftest.py", "pytest.ini")[:1])
        test_framework.append(_score_match("pytest", ev, base=0.55, step=0.2))

    if any(f.rsplit("/", 1)[-1].startswith("test_") and f.endswith(".py") for f in rel_files):
        test_framework.append(_score_match("unittest", ["test_*.py"], base=0.55, step=0.15))

    # --- Build tools ---
    if "vite" in all_js_deps or _has_file("vite.config."):
        ev = ["dep:vite"] if "vite" in all_js_deps else []
        ev.extend(_has_file("vite.config.")[:1])
        build_tool.append(_score_match("vite", ev, base=0.65, step=0.15))

    if "turbo" in all_js_deps or _has_file("turbo.json"):
        ev = ["dep:turbo"] if "turbo" in all_js_deps else []
        ev.extend(_has_file("turbo.json")[:1])
        build_tool.append(_score_match("turborepo", ev, base=0.65, step=0.15))

    if "webpack" in all_js_deps or _has_file("webpack.config."):
        ev = ["dep:webpack"] if "webpack" in all_js_deps else []
        ev.extend(_has_file("webpack.config.")[:1])
        build_tool.append(_score_match("webpack", ev, base=0.6, step=0.15))

    if _has_file("pyproject.toml"):
        build_tool.append(_score_match("setuptools", _has_file("pyproject.toml")[:1], base=0.65, step=0.15))

    return {
        "frontend": frontend,
        "backend": backend,
        "test_framework": test_framework,
        "build_tool": build_tool,
    }


def _best(matches: list[FrameworkMatch]) -> FrameworkMatch | None:
    if not matches:
        return None
    return max(matches, key=lambda m: (m.confidence, len(m.evidence)))


def _merge_matches(all_matches: list[FrameworkMatch]) -> list[FrameworkMatch]:
    by_name: dict[str, FrameworkMatch] = {}
    for match in all_matches:
        existing = by_name.get(match.name)
        if existing is None:
            by_name[match.name] = match
        else:
            merged_ev = list(dict.fromkeys([*existing.evidence, *match.evidence]))[:8]
            by_name[match.name] = FrameworkMatch(
                name=match.name,
                confidence=max(existing.confidence, match.confidence),
                evidence=merged_ev,
            )
    return sorted(by_name.values(), key=lambda m: (-m.confidence, m.name))


def fingerprint_project(project_root: Path) -> FrameworkFingerprint:
    root = project_root.resolve()
    all_files = list(iter_project_files(root))
    rel_paths = [p.relative_to(root).as_posix() for p in all_files]
    rel_set = set(rel_paths)

    languages = sorted(
        {
            _LANGUAGE_EXTENSIONS[p.suffix.lower()]
            for p in all_files
            if p.suffix.lower() in _LANGUAGE_EXTENSIONS
        }
    )

    package_managers: list[str] = []
    if any(r.endswith("pnpm-lock.yaml") or r.endswith("pnpm-workspace.yaml") for r in rel_paths):
        package_managers.append("pnpm")
    if any(r.endswith("yarn.lock") for r in rel_paths):
        package_managers.append("yarn")
    if any(r.endswith("package-lock.json") for r in rel_paths):
        package_managers.append("npm")
    if any(r.endswith("uv.lock") for r in rel_paths):
        package_managers.append("uv")
    elif any(r.endswith("pyproject.toml") or r.endswith("requirements.txt") for r in rel_paths):
        package_managers.append("pip")

    # Identify package/app manifests for per-package attribution
    manifest_dirs: dict[str, Path] = {}
    for p in all_files:
        if p.name in {"package.json", "pyproject.toml"}:
            rel_dir = p.parent.relative_to(root).as_posix()
            manifest_dirs[rel_dir] = p.parent

    per_package: dict[str, dict[str, object]] = {}
    category_buckets: dict[str, list[FrameworkMatch]] = {
        "frontend": [],
        "backend": [],
        "test_framework": [],
        "build_tool": [],
    }

    if manifest_dirs:
        for rel_dir, dir_path in sorted(manifest_dirs.items()):
            prefix = "" if rel_dir == "." else f"{rel_dir}/"
            scoped_files = {
                r[len(prefix):] if prefix else r
                for r in rel_paths
                if not prefix or r.startswith(prefix)
            }
            # Avoid attributing sub-packages into root package summary
            if rel_dir == "." and len(manifest_dirs) > 1:
                sub_prefixes = [f"{d}/" for d in manifest_dirs if d != "."]
                scoped_files = {r for r in scoped_files if not any(r.startswith(sp) for sp in sub_prefixes)}

            deps: set[str] = set()
            dev_deps: set[str] = set()
            py_deps: set[str] = set()
            pkg_name = rel_dir
            pkg_json = dir_path / "package.json"
            if pkg_json.exists():
                deps, dev_deps, _pm = _package_json_deps(pkg_json)
                raw_name = str(_safe_json(pkg_json).get("name", "")).strip()
                if raw_name:
                    pkg_name = raw_name
            pyproject = dir_path / "pyproject.toml"
            if pyproject.exists():
                py_deps = _pyproject_deps(pyproject)

            scoped = _detect_signals_for_scope(scoped_files, deps, dev_deps, py_deps, scope_root=dir_path)
            for cat, matches in scoped.items():
                category_buckets[cat].extend(matches)

            detected_names = [m.name for cat in ("frontend", "backend", "test_framework", "build_tool") for m in scoped[cat]]
            if detected_names or rel_dir != ".":
                per_package[rel_dir] = {
                    "name": pkg_name,
                    "frontend": [asdict(m) for m in scoped["frontend"]],
                    "backend": [asdict(m) for m in scoped["backend"]],
                    "test_framework": [asdict(m) for m in scoped["test_framework"]],
                    "build_tool": [asdict(m) for m in scoped["build_tool"]],
                }
    else:
        scoped = _detect_signals_for_scope(rel_set, set(), set(), set(), scope_root=root)
        for cat, matches in scoped.items():
            category_buckets[cat].extend(matches)

    merged_frontend = _merge_matches(category_buckets["frontend"])
    merged_backend = _merge_matches(category_buckets["backend"])
    merged_tests = _merge_matches(category_buckets["test_framework"])
    merged_build = _merge_matches(category_buckets["build_tool"])
    all_frameworks = _merge_matches([*merged_frontend, *merged_backend, *merged_tests, *merged_build])

    return FrameworkFingerprint(
        frontend=_best(merged_frontend),
        backend=_best(merged_backend),
        test_framework=_best(merged_tests),
        build_tool=_best(merged_build),
        frameworks=all_frameworks,
        languages=languages,
        package_managers=package_managers,
        packages=per_package,
    )
