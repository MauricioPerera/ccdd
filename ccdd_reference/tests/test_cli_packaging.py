"""Tests de empaquetado CLI, entrypoints, esquema incluido y workflow ccdd-egm-gate (4 tests)."""
import importlib
import json
import os
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

import yaml

REF_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = REF_DIR.parent
CI_GATE_PY = REF_DIR / "ci_gate.py"


def _env_without_pythonioencoding(with_repo_pythonpath: bool = False) -> dict[str, str]:
    env = os.environ.copy()
    env.pop("PYTHONIOENCODING", None)
    if with_repo_pythonpath:
        existing = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = f"{REPO_ROOT}{os.pathsep}{existing}" if existing else str(REPO_ROOT)
    return env


class TestCLIPackaging(unittest.TestCase):
    def test_pyproject_metadata_and_entry_points(self):
        pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        project = pyproject["project"]
        self.assertEqual(project["name"], "ccdd")
        self.assertEqual(project["version"], "0.4.0")

        scripts = project["scripts"]
        expected = {
            "ccdd": "ccdd_reference.ccdd:main",
            "ccdd-ci-gate": "ccdd_reference.ci_gate:main",
            "ccdd-goldfish": "ccdd_reference.goldfish_runner:main",
        }
        self.assertEqual(scripts, expected)

        pkg_data = pyproject["tool"]["setuptools"]["package-data"]["ccdd_reference"]
        self.assertIn("ccdd_context.schema.json", pkg_data)

        if str(REPO_ROOT) not in sys.path:
            sys.path.insert(0, str(REPO_ROOT))
        for target in expected.values():
            mod_name, attr = target.split(":", 1)
            mod = importlib.import_module(mod_name)
            self.assertTrue(callable(getattr(mod, attr)), f"{target} debe ser callable")

    def test_package_imports_and_bundled_schema_sync(self):
        if str(REPO_ROOT) not in sys.path:
            sys.path.insert(0, str(REPO_ROOT))
        import ccdd_reference
        import ccdd_reference.ccdd as pkg_ccdd

        self.assertEqual(ccdd_reference.__version__, "0.4.0")
        bundled = REF_DIR / "ccdd_context.schema.json"
        root_schema = REPO_ROOT / "ccdd_context.schema.json"
        self.assertTrue(bundled.exists())
        self.assertTrue(root_schema.exists())
        self.assertEqual(bundled.read_bytes(), root_schema.read_bytes())
        self.assertEqual(pkg_ccdd.SCHEMA_PATH.resolve(), bundled.resolve())

    def test_module_cli_entrypoints_without_pythonioencoding(self):
        env = _env_without_pythonioencoding(with_repo_pythonpath=True)

        spec_proc = subprocess.run(
            [sys.executable, "-m", "ccdd_reference.ccdd", "spec"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
        )
        self.assertEqual(spec_proc.returncode, 0, spec_proc.stderr)
        self.assertEqual(json.loads(spec_proc.stdout)["ccdd_version"], "0.4.0")

        lint_proc = subprocess.run(
            [sys.executable, "-m", "ccdd_reference.ccdd", "lint", "ccdd_reference/contracts/support-agent"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
        )
        self.assertEqual(lint_proc.returncode, 0, lint_proc.stderr)
        self.assertIn("LINT: OK", lint_proc.stdout)

        for mod in ("ccdd_reference.ci_gate", "ccdd_reference.goldfish_runner"):
            help_proc = subprocess.run(
                [sys.executable, "-m", mod, "--help"],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                encoding="utf-8",
                env=env,
            )
            self.assertEqual(help_proc.returncode, 0, f"{mod} --help falló: {help_proc.stderr}")

    def test_ccdd_egm_gate_workflow_and_goldfish_contract(self):
        wf_path = REPO_ROOT / ".github" / "workflows" / "ccdd-egm-gate.yml"
        self.assertTrue(wf_path.exists())
        wf = yaml.safe_load(wf_path.read_text(encoding="utf-8"))
        for step in wf["jobs"]["ccdd-egm-gate"]["steps"]:
            if_expr = str(step.get("if", ""))
            self.assertNotIn(
                "secrets.",
                if_expr,
                f"GitHub Actions prohíbe 'secrets.*' en step if: ({step.get('name')}): {if_expr}",
            )
        triggers = wf.get("on") or wf.get(True)
        inputs = triggers["workflow_dispatch"]["inputs"]
        baseline_rel = inputs["baseline_dir"]["default"]
        head_rel = inputs["head_dir"]["default"]
        goldfish_rel = inputs["goldfish_dir"]["default"]

        for rel in (baseline_rel, head_rel, goldfish_rel):
            self.assertTrue((REPO_ROOT / rel).exists(), f"ruta inexistente en workflow: {rel}")

        lint_gf = subprocess.run(
            [sys.executable, str(REF_DIR / "ccdd.py"), "lint", str(REPO_ROOT / goldfish_rel)],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=_env_without_pythonioencoding(),
        )
        self.assertEqual(lint_gf.returncode, 0, lint_gf.stdout + lint_gf.stderr)
        self.assertIn("LINT: OK", lint_gf.stdout)

        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "ci-artifacts"
            gate_proc = subprocess.run(
                [
                    sys.executable,
                    str(CI_GATE_PY),
                    "--baseline",
                    str(REPO_ROOT / baseline_rel),
                    "--head",
                    str(REPO_ROOT / head_rel),
                    "--goldfish-contract",
                    str(REPO_ROOT / goldfish_rel),
                    "--out-dir",
                    str(out_dir),
                ],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                encoding="utf-8",
                env=_env_without_pythonioencoding(),
            )
            self.assertEqual(gate_proc.returncode, 0, gate_proc.stdout + gate_proc.stderr)
            ci_res = json.loads((out_dir / "ci-result.json").read_text(encoding="utf-8"))
            self.assertEqual(ci_res["status"], "PASS")


if __name__ == "__main__":
    unittest.main(verbosity=2)
