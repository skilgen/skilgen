import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from skilgen.agents.framework_fingerprint import fingerprint_project
from skilgen.agents.workspace_graph import build_workspace_graph


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


class TechnologyDetectionRegressionTests(unittest.TestCase):
    def test_nestjs_with_platform_express_does_not_false_positive_express(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            _write_json(
                root / "package.json",
                {
                    "name": "@inditara/auth-service",
                    "dependencies": {
                        "@nestjs/common": "^12.3.2",
                        "@nestjs/core": "^12.3.2",
                        "@nestjs/platform-express": "^12.3.2",
                        "@prisma/client": "^7.8.0",
                    },
                    "devDependencies": {"jest": "^30.0.0", "typescript": "^6.0.3"},
                },
            )
            # Transitive express inside node_modules must be ignored
            _write_json(root / "node_modules" / "express" / "package.json", {"name": "express"})
            (root / "src").mkdir()
            (root / "src" / "main.ts").write_text("export async function bootstrap() {}\n", encoding="utf-8")

            fp = fingerprint_project(root)
            names = {m.name for m in fp.frameworks}
            self.assertIn("nestjs", names)
            self.assertIn("prisma", names)
            self.assertIn("jest", names)
            self.assertNotIn("express", names)
            self.assertEqual(fp.backend.name, "nestjs")

    def test_multi_framework_frontend_monorepo(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "pnpm-workspace.yaml").write_text("packages:\n  - 'apps/*'\n  - 'packages/*'\n", encoding="utf-8")
            (root / "turbo.json").write_text('{"tasks": {"build": {}}}\n', encoding="utf-8")
            _write_json(root / "package.json", {"name": "wms-frontend", "devDependencies": {"turbo": "^2.5.4"}})

            _write_json(
                root / "apps" / "sinkron" / "package.json",
                {"name": "@wms/sinkron", "dependencies": {"react": "^19.0.0", "react-dom": "^19.0.0"}, "devDependencies": {"vite": "^6.1.0", "vitest": "^3.2.7"}},
            )
            (root / "apps" / "sinkron" / "src").mkdir(parents=True)
            (root / "apps" / "sinkron" / "src" / "App.tsx").write_text("export const App = () => null;\n", encoding="utf-8")

            _write_json(
                root / "apps" / "webstore" / "package.json",
                {"name": "@wms/webstore", "dependencies": {"next": "^16.2.11", "react": "^19.0.0"}, "devDependencies": {"vitest": "^3.0.0"}},
            )
            _write_json(
                root / "apps" / "auth-console" / "package.json",
                {"name": "@wms/auth-console", "dependencies": {"vue": "^3.5.13"}, "devDependencies": {"vite": "^6.0.11", "@playwright/test": "^1.58.2"}},
            )
            (root / "apps" / "auth-console" / "src").mkdir(parents=True)
            (root / "apps" / "auth-console" / "src" / "App.vue").write_text("<template><div/></template>\n", encoding="utf-8")

            fp = fingerprint_project(root)
            names = {m.name for m in fp.frameworks}
            self.assertTrue({"react", "nextjs", "vue", "vite", "vitest", "playwright", "turborepo"}.issubset(names))
            self.assertIn("pnpm", fp.package_managers)
            self.assertIn("apps/sinkron", fp.packages)
            self.assertIn("apps/webstore", fp.packages)
            self.assertIn("apps/auth-console", fp.packages)

    def test_empty_project_does_not_hallucinate_frameworks(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "README.md").write_text("# Empty\n", encoding="utf-8")
            fp = fingerprint_project(root)
            self.assertIsNone(fp.frontend)
            self.assertIsNone(fp.backend)
            self.assertIsNone(fp.test_framework)
            self.assertIsNone(fp.build_tool)
            self.assertEqual(fp.frameworks, [])

    def test_nested_multi_repo_workspace_boundaries(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Backend repo
            be = root / "inditara-backend"
            be.mkdir()
            (be / "pnpm-workspace.yaml").write_text("packages:\n  - 'apps/*'\n  - 'packages/*'\n", encoding="utf-8")
            (be / "turbo.json").write_text('{"tasks": {"build": {}}}\n', encoding="utf-8")
            _write_json(be / "packages" / "http" / "package.json", {"name": "@inditara/http"})
            _write_json(be / "apps" / "auth-service" / "package.json", {"name": "@inditara/auth-service", "dependencies": {"@inditara/http": "workspace:*"}})

            # Frontend repo
            fe = root / "inditara-frontend"
            fe.mkdir()
            (fe / "pnpm-workspace.yaml").write_text("packages:\n  - 'apps/*'\n  - 'packages/*'\n", encoding="utf-8")
            (fe / "turbo.json").write_text('{"tasks": {"build": {}}}\n', encoding="utf-8")
            _write_json(fe / "packages" / "shared" / "package.json", {"name": "@wms/shared"})
            _write_json(fe / "apps" / "sinkron" / "package.json", {"name": "@wms/sinkron", "dependencies": {"@wms/shared": "workspace:*"}})

            graph = build_workspace_graph(root)
            pkg_roots = {p.root_path for p in graph.packages}
            self.assertEqual(
                pkg_roots,
                {
                    "inditara-backend/apps/auth-service",
                    "inditara-backend/packages/http",
                    "inditara-frontend/apps/sinkron",
                    "inditara-frontend/packages/shared",
                },
            )
            edges = {(e.source, e.target) for e in graph.dependencies}
            self.assertIn(("inditara-backend-apps-auth-service", "inditara-backend-packages-http"), edges)
            self.assertIn(("inditara-frontend-apps-sinkron", "inditara-frontend-packages-shared"), edges)
            # No cross-repo edges
            self.assertEqual(len(edges), 2)


if __name__ == "__main__":
    unittest.main()
