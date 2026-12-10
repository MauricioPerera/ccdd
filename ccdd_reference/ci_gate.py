#!/usr/bin/env python
"""
Orquestador CI para CCDD (L1/L2/L3) + EGM Goldfish.

Flujo determinista:
  1. L1 (`lint --json`) sobre `head` y `goldfish-contract`.
  2. L2 (`diff --json`) entre `baseline` y `head`.
  3. L3 (`assemble`) del paquete frío para Goldfish únicamente cuando L2
     bloquea exclusivamente por falta de atestación humana (R6/R7/R9).
"""
from __future__ import annotations

import argparse
import difflib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
CCDD_PY = HERE / "ccdd.py"


def run_ccdd(args: list[str]) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(
        [sys.executable, str(CCDD_PY), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
    )


def _read_text_safe(path: Path) -> str:
    return path.read_text(encoding="utf-8") if path.exists() else ""


def _unified_diff(base_text: str, head_text: str, fromfile: str, tofile: str) -> str:
    return "".join(
        difflib.unified_diff(
            base_text.splitlines(keepends=True),
            head_text.splitlines(keepends=True),
            fromfile=fromfile,
            tofile=tofile,
        )
    )


def build_candidate_diff(baseline_dir: Path, head_dir: Path) -> str:
    """Construye el payload frío `candidate_diff` sin editorialización ni historial."""
    parts: list[str] = []

    head_ctx_raw = _read_text_safe(head_dir / "context.yaml")
    base_ctx_raw = _read_text_safe(baseline_dir / "context.yaml")
    parts.append(f"=== {head_dir.name}/context.yaml ===\n{head_ctx_raw.rstrip()}")
    if base_ctx_raw != head_ctx_raw:
        ctx_diff = _unified_diff(
            base_ctx_raw,
            head_ctx_raw,
            f"{baseline_dir.name}/context.yaml",
            f"{head_dir.name}/context.yaml",
        )
        if ctx_diff:
            parts.append(f"=== DIFF context.yaml ===\n{ctx_diff.rstrip()}")

    base_doc = yaml.safe_load(base_ctx_raw) if base_ctx_raw else {}
    head_doc = yaml.safe_load(head_ctx_raw) if head_ctx_raw else {}
    base_slots = {s["id"]: s for s in base_doc.get("contract", {}).get("slots", [])}
    head_slots = head_doc.get("contract", {}).get("slots", [])

    for hs in head_slots:
        if hs.get("compaction") != "none" or hs.get("source", {}).get("type") != "static":
            continue
        sid = hs["id"]
        rel = hs["source"]["path"]
        htext = _read_text_safe(head_dir / rel)
        bs = base_slots.get(sid)
        btext = _read_text_safe(baseline_dir / bs["source"]["path"]) if (
            bs and bs.get("source", {}).get("type") == "static"
        ) else ""
        if btext != htext:
            sdiff = _unified_diff(btext, htext, f"baseline/{rel}", f"head/{rel}")
            parts.append(f"=== DIFF {rel} (slot '{sid}') ===\n{sdiff.rstrip()}")
            parts.append(f"=== baseline/{rel} (completo) ===\n{btext.rstrip()}")
            parts.append(f"=== head/{rel} (completo) ===\n{htext.rstrip()}")

    base_guardrails = {g["id"]: g for g in base_doc.get("contract", {}).get("guardrails", [])}
    head_guardrails = head_doc.get("contract", {}).get("guardrails", [])
    for hg in head_guardrails:
        if hg.get("type") != "json_schema" or not hg.get("schema_path"):
            continue
        gid = hg["id"]
        h_sp = hg["schema_path"]
        htext = _read_text_safe(head_dir / h_sp)
        bg = base_guardrails.get(gid)
        btext = _read_text_safe(baseline_dir / bg["schema_path"]) if (
            bg and bg.get("type") == "json_schema" and bg.get("schema_path")
        ) else ""
        if btext != htext:
            gdiff = _unified_diff(btext, htext, f"baseline/{h_sp}", f"head/{h_sp}")
            parts.append(f"=== DIFF schema {h_sp} (guardrail '{gid}') ===\n{gdiff.rstrip()}")

    base_reg = _read_text_safe(baseline_dir / "reviewers.json")
    head_reg = _read_text_safe(head_dir / "reviewers.json")
    if base_reg != head_reg:
        rdiff = _unified_diff(base_reg, head_reg, "baseline/reviewers.json", "head/reviewers.json")
        parts.append(f"=== DIFF reviewers.json ===\n{rdiff.rstrip()}")

    base_rev = _read_text_safe(baseline_dir / "revoked.json")
    head_rev = _read_text_safe(head_dir / "revoked.json")
    if base_rev != head_rev:
        rvdiff = _unified_diff(base_rev, head_rev, "baseline/revoked.json", "head/revoked.json")
        parts.append(f"=== DIFF revoked.json ===\n{rvdiff.rstrip()}")

    return "\n\n".join(parts) + "\n"


def extract_attest_commands(regressions: list[str], head_label: str) -> list[str]:
    cmds: list[str] = []
    for r in regressions:
        m = re.search(r"(ccdd attest [^\n]+)", r)
        if m:
            cmds.append(m.group(1).replace("<head>", head_label))
    if not cmds:
        for r in regressions:
            m_slot = re.search(r"slot crítico '([^']+)'", r)
            if m_slot:
                cmds.append(f"ccdd attest {head_label} {m_slot.group(1)} --reviewer <nombre> --key <privada>")
            elif "registro de revisores" in r:
                cmds.append(f"ccdd attest {head_label} __reviewers__ --reviewer <nombre> --key <privada>")
            elif "lista de revocaciones" in r or "revoked.json" in r:
                cmds.append(f"ccdd attest {head_label} __revoked__ --reviewer <nombre> --key <privada>")
            else:
                m_g = re.search(r"(__guardrail__:[^\s]+)", r)
                if m_g:
                    cmds.append(f"ccdd attest {head_label} {m_g.group(1)} --reviewer <nombre> --key <privada>")
    return list(dict.fromkeys(cmds))


def write_github_env(summary_md: str, result: dict) -> None:
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY", "").strip()
    if summary_path:
        with Path(summary_path).open("a", encoding="utf-8") as fh:
            fh.write(summary_md)
            if not summary_md.endswith("\n"):
                fh.write("\n")
    output_path = os.environ.get("GITHUB_OUTPUT", "").strip()
    if output_path:
        with Path(output_path).open("a", encoding="utf-8") as fh:
            fh.write(f"status={result['status']}\n")
            fh.write(f"goldfish_ready={'true' if result['goldfish_ready'] else 'false'}\n")
            fh.write(f"payload_sha256={result.get('payload_sha256') or ''}\n")


def render_summary_md(result: dict, diff_data: dict | None) -> str:
    lines: list[str] = [
        "## CCDD + EGM Goldfish CI Gate",
        "",
        f"- **Estado:** `{result['status']}`",
        f"- **Goldfish listo:** `{result['goldfish_ready']}`",
        f"- **Exit code:** `{result['exit_code']}`",
        "",
        "| Etapa | Resultado | Detalle |",
        "| :--- | :--- | :--- |",
        f"| **L1 · Lint (head + goldfish)** | `{result['l1']['status']}` | head errors={result['l1']['head'].get('errors', 0)}, warnings={result['l1']['head'].get('warnings', 0)}; goldfish errors={result['l1']['goldfish'].get('errors', 0)}, warnings={result['l1']['goldfish'].get('warnings', 0)} |",
        f"| **L2 · Regression Gate (R1–R9)** | `{result['l2']['status']}` | regressions={len(result['l2'].get('regressions', []))}, changes={len(result['l2'].get('changes', []))} |",
        f"| **L3 · Goldfish Cold Assembly** | `{result['l3']['status']}` | {result['l3'].get('detail', 'no ejecutado')} |",
        "",
    ]

    if result.get("payload_sha256"):
        lines.append(f"- **Payload SHA-256 (`goldfish-prompt.txt`):** `{result['payload_sha256']}`")
        lines.append("")

    if diff_data and diff_data.get("regressions"):
        lines.append("### Regresiones detectadas (bloqueantes)")
        for reg in diff_data["regressions"]:
            lines.append(f"- {reg}")
        lines.append("")

    if diff_data and diff_data.get("changes"):
        lines.append("### Cambios registrados / atestados")
        for ch in diff_data["changes"]:
            lines.append(f"- {ch}")
        lines.append("")

    if result.get("attest_commands"):
        lines.append("### Próximo paso requerido (firma humana Ed25519)")
        lines.append(
            "> Nota: Cualquier análisis generado por subagentes Goldfish usando `goldfish-prompt.txt` "
            "es estrictamente **consultivo (advisory)** y no desbloquea el gate por sí mismo."
        )
        lines.append("")
        lines.append("```bash")
        for cmd in result["attest_commands"]:
            lines.append(cmd)
        lines.append("```")
        lines.append("")

    if result["l1"]["status"] != "PASS":
        for label, item in (("head", result["l1"]["head"]), ("goldfish", result["l1"]["goldfish"])):
            findings = item.get("findings") or []
            if findings:
                lines.append(f"### Findings L1 ({label})")
                for f in findings:
                    lines.append(f"- `[{f['severity']}]` {f['id']}: {f['message']}")
                lines.append("")

    return "\n".join(lines)


def finalize(out_dir: Path, result: dict, diff_data: dict | None) -> int:
    summary_md = render_summary_md(result, diff_data)
    (out_dir / "ci-result.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    (out_dir / "ci-summary.md").write_text(summary_md, encoding="utf-8")
    write_github_env(summary_md, result)
    print(f"CI_GATE: {result['status']} (exit={result['exit_code']}, goldfish_ready={result['goldfish_ready']})")
    return int(result["exit_code"])


def run_ci_gate(
    baseline_dir: Path,
    head_dir: Path,
    goldfish_dir: Path,
    out_dir: Path,
    strict_lint_warnings: bool = False,
) -> int:
    out_dir.mkdir(parents=True, exist_ok=True)
    for stale in ("goldfish-packet.json", "goldfish-prompt.txt", "goldfish-inputs.json", "diff-report.json"):
        p = out_dir / stale
        if p.exists():
            p.unlink()

    with tempfile.TemporaryDirectory() as tmp:
        tmp_root = Path(tmp)
        tmp_base = tmp_root / "baseline"
        tmp_head = tmp_root / "head"
        tmp_gf = tmp_root / "goldfish"
        shutil.copytree(baseline_dir, tmp_base)
        shutil.copytree(head_dir, tmp_head)
        shutil.copytree(goldfish_dir, tmp_gf)

        # ---- Etapa 1: L1 (lint --json) ----
        l_head = run_ccdd(["lint", str(tmp_head), "--json"])
        l_gf = run_ccdd(["lint", str(tmp_gf), "--json"])
        head_lint = json.loads(l_head.stdout) if l_head.stdout.strip() else {"ok": False, "errors": 1, "warnings": 0, "findings": []}
        gf_lint = json.loads(l_gf.stdout) if l_gf.stdout.strip() else {"ok": False, "errors": 1, "warnings": 0, "findings": []}

        l1_failed = (
            l_head.returncode != 0
            or l_gf.returncode != 0
            or not head_lint.get("ok")
            or not gf_lint.get("ok")
            or (strict_lint_warnings and (head_lint.get("warnings", 0) > 0 or gf_lint.get("warnings", 0) > 0))
        )
        if l1_failed:
            result = {
                "status": "BLOCKED_L1_LINT",
                "exit_code": 1,
                "goldfish_ready": False,
                "payload_sha256": None,
                "attest_commands": [],
                "l1": {"status": "FAIL", "head": head_lint, "goldfish": gf_lint},
                "l2": {"status": "SKIPPED", "regressions": [], "changes": []},
                "l3": {"status": "SKIPPED", "detail": "no ejecutado por fallo en L1"},
            }
            return finalize(out_dir, result, None)

        # ---- Etapa 2: L2 (diff --json) ----
        d_proc = run_ccdd(["diff", str(tmp_base), str(tmp_head), "--json"])
        diff_data = json.loads(d_proc.stdout) if d_proc.stdout.strip() else {"passed": False, "regressions": [], "changes": []}
        diff_report_src = tmp_head / "diff-report.json"
        if diff_report_src.exists():
            shutil.copy2(diff_report_src, out_dir / "diff-report.json")
        else:
            (out_dir / "diff-report.json").write_text(
                json.dumps(diff_data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
            )

        if d_proc.returncode == 2:
            result = {
                "status": "BLOCKED_L2_SCHEMA",
                "exit_code": 2,
                "goldfish_ready": False,
                "payload_sha256": None,
                "attest_commands": [],
                "l1": {"status": "PASS", "head": head_lint, "goldfish": gf_lint},
                "l2": {"status": "FAIL_SCHEMA", "regressions": diff_data.get("errors", []), "changes": []},
                "l3": {"status": "SKIPPED", "detail": "no ejecutado por error de esquema en L2"},
            }
            return finalize(out_dir, result, diff_data)

        if d_proc.returncode == 0 and diff_data.get("passed"):
            result = {
                "status": "PASS",
                "exit_code": 0,
                "goldfish_ready": False,
                "payload_sha256": None,
                "attest_commands": [],
                "l1": {"status": "PASS", "head": head_lint, "goldfish": gf_lint},
                "l2": {"status": "PASS", "regressions": [], "changes": diff_data.get("changes", [])},
                "l3": {"status": "SKIPPED", "detail": "no requerido (gate L2 en verde)"},
            }
            return finalize(out_dir, result, diff_data)

        regressions = diff_data.get("regressions", [])
        is_attestation_only = bool(regressions) and all("atestación" in r for r in regressions)
        if not is_attestation_only:
            result = {
                "status": "BLOCKED_STRUCTURAL",
                "exit_code": 1,
                "goldfish_ready": False,
                "payload_sha256": None,
                "attest_commands": [],
                "l1": {"status": "PASS", "head": head_lint, "goldfish": gf_lint},
                "l2": {"status": "FAIL", "regressions": regressions, "changes": diff_data.get("changes", [])},
                "l3": {"status": "SKIPPED", "detail": "regresión estructural detectada; 0 tokens gastados en Goldfish"},
            }
            return finalize(out_dir, result, diff_data)

        # ---- Etapa 3: L3 (ensamblar paquete frío para Goldfish) ----
        candidate_diff = build_candidate_diff(baseline_dir, head_dir)
        gf_inputs_path = out_dir / "goldfish-inputs.json"
        gf_inputs_path.write_text(
            json.dumps({"candidate_diff": candidate_diff}, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

        asm_proc = run_ccdd(["assemble", str(tmp_gf), "--inputs", str(gf_inputs_path)])
        if asm_proc.returncode != 0:
            result = {
                "status": "BLOCKED_L3_GUARDRAIL",
                "exit_code": 3,
                "goldfish_ready": False,
                "payload_sha256": None,
                "attest_commands": [],
                "l1": {"status": "PASS", "head": head_lint, "goldfish": gf_lint},
                "l2": {"status": "FAIL_ATTESTATION", "regressions": regressions, "changes": diff_data.get("changes", [])},
                "l3": {"status": "FAIL", "detail": f"assemble bloqueado (exit {asm_proc.returncode}); paquete Goldfish no emitido"},
            }
            return finalize(out_dir, result, diff_data)

        last_asm = json.loads((tmp_gf / "last-assembly.json").read_text(encoding="utf-8"))
        shutil.copy2(tmp_gf / "last-assembly.json", out_dir / "goldfish-packet.json")
        (out_dir / "goldfish-prompt.txt").write_text(last_asm["payload"], encoding="utf-8")

        attest_cmds = extract_attest_commands(regressions, head_dir.name)
        result = {
            "status": "NEEDS_HUMAN_ATTESTATION",
            "exit_code": 1,
            "goldfish_ready": True,
            "payload_sha256": last_asm["payload_sha256"],
            "attest_commands": attest_cmds,
            "l1": {"status": "PASS", "head": head_lint, "goldfish": gf_lint},
            "l2": {"status": "FAIL_ATTESTATION", "regressions": regressions, "changes": diff_data.get("changes", [])},
            "l3": {
                "status": "PASS",
                "detail": f"paquete frío ensamblado ({last_asm['tokens_used']}/{last_asm['tokens_available']} tok, guardrails OK)",
            },
        }
        return finalize(out_dir, result, diff_data)


def _ensure_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


def main() -> int:
    _ensure_utf8_stdio()
    ap = argparse.ArgumentParser(description="CCDD L1/L2/L3 + EGM Goldfish CI Gate")
    ap.add_argument("--baseline", type=Path, required=True)
    ap.add_argument("--head", type=Path, required=True)
    ap.add_argument("--goldfish-contract", type=Path, required=True)
    ap.add_argument("--out-dir", type=Path, required=True)
    ap.add_argument("--strict-lint-warnings", action="store_true")
    args = ap.parse_args()
    return run_ci_gate(
        args.baseline,
        args.head,
        args.goldfish_contract,
        args.out_dir,
        strict_lint_warnings=args.strict_lint_warnings,
    )


if __name__ == "__main__":
    raise SystemExit(main())
