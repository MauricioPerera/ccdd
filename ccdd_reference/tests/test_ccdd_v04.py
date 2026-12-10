"""
Suite de tests v0.4.0 para ccdd.py, ci_gate.py y goldfish_runner.py (15 tests).
"""
import http.server
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stdout
from pathlib import Path

import yaml

REF_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REF_DIR))
import ccdd  # noqa: E402

DEMO = REF_DIR / "contracts" / "support-agent"
DEMO_BAD = REF_DIR / "contracts" / "support-agent-bad"
CCDD_PY = REF_DIR / "ccdd.py"
CI_GATE_PY = REF_DIR / "ci_gate.py"
RUNNER_PY = REF_DIR / "goldfish_runner.py"


def run_fn(fn, *args, **kwargs):
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = fn(*args, **kwargs)
    return code, buf.getvalue()


def run_cli(script: Path, *args: str, extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        [sys.executable, str(script), *args],
        cwd=str(REF_DIR),
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
    )


def _create_goldfish_contract(target: Path) -> Path:
    target.mkdir(parents=True, exist_ok=True)
    (target / "env.txt").write_text("Modo auditoría en frío (EGM Goldfish).\n", encoding="utf-8")
    (target / "system.txt").write_text(
        "Revisor neutral en frío: clasifica WEAKENS | NEUTRAL | STRENGTHENS.\n", encoding="utf-8"
    )
    (target / "policies.txt").write_text(
        "Prohibido inventar contexto externo; reporte estrictamente consultivo.\n", encoding="utf-8"
    )
    (target / "context.yaml").write_text(
        yaml.safe_dump(
            {
                "ccdd_version": "0.3",
                "contract": {
                    "name": "egm-goldfish-auditor",
                    "budget": {"model": "goldfish-reviewer", "max_tokens": 16000, "reserve_output": 2000},
                    "slots": [
                        {"id": "environment", "priority": 0, "source": {"type": "static", "path": "env.txt", "sign": True}, "compaction": "none", "min_tokens": 10},
                        {"id": "system", "priority": 1, "source": {"type": "static", "path": "system.txt", "sign": True}, "compaction": "none", "min_tokens": 15},
                        {"id": "policies", "priority": 1, "source": {"type": "static", "path": "policies.txt", "sign": True}, "compaction": "none", "min_tokens": 15},
                        {"id": "candidate_diff", "priority": 2, "source": {"type": "runtime"}, "compaction": "truncate", "max_tokens": 6000},
                    ],
                    "guardrails": [
                        {"id": "no-secrets", "type": "regex_deny", "pattern": "(sk-[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16})", "on_fail": "abort"},
                        {"id": "slot-references", "type": "reference_check", "on_fail": "abort"},
                    ],
                },
            },
            sort_keys=False,
            allow_unicode=True,
        ),
        encoding="utf-8",
    )
    code, _ = run_fn(ccdd.cmd_lint, target, True)
    assert code == 0
    return target


def _start_mock_server(handler_fn):
    calls = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            calls.append(body)
            status, resp_obj = handler_fn(len(calls), body)
            raw = json.dumps(resp_obj, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, format, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, calls


class TestCCDDv04(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ccdd_v04_"))
        self.base = self.tmp / "base"
        shutil.copytree(DEMO, self.base)
        run_fn(ccdd.cmd_lint, self.base, True)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_tiktoken_tokenizer_default_and_chars4_override(self):
        inp = self.tmp / "in.json"
        inp.write_text('{"memory": "m", "rag": "r", "user_message": "hola"}', encoding="utf-8")
        c1, _ = run_fn(ccdd.cmd_assemble, self.base, inp)
        self.assertEqual(c1, 0)
        a1 = json.loads((self.base / "last-assembly.json").read_text(encoding="utf-8"))
        self.assertEqual(a1["tokenizer"], "tiktoken:cl100k_base")

        c2, _ = run_fn(ccdd.cmd_assemble, self.base, inp, tokenizer_mode="chars4")
        self.assertEqual(c2, 0)
        a2 = json.loads((self.base / "last-assembly.json").read_text(encoding="utf-8"))
        self.assertEqual(a2["tokenizer"], "chars4")

    def test_tiktoken_truncation_utf8_and_budget(self):
        inp = self.tmp / "long.json"
        txt = ("Reembolso ñ áéíóú 🚨 " * 50).strip()
        inp.write_text(json.dumps({"memory": "", "rag": "", "user_message": txt}, ensure_ascii=False), encoding="utf-8")
        c, _ = run_fn(ccdd.cmd_assemble, self.base, inp, tokenizer_mode="tiktoken")
        self.assertEqual(c, 0)
        a = json.loads((self.base / "last-assembly.json").read_text(encoding="utf-8"))
        self.assertLessEqual(a["tokens_used"], a["tokens_available"])
        self.assertIn("🚨", a["payload"])

    def test_attestation_expiration_valid_expired_and_tampered(self):
        alice_k = self.tmp / "alice.key"
        run_fn(ccdd.cmd_keygen, self.base, "alice", alice_k)
        head = self.tmp / "head"
        shutil.copytree(self.base, head)
        (head / "policies.txt").write_text("Política con expiración.\n", encoding="utf-8")
        run_fn(ccdd.cmd_lint, head, True)
        c_att, _ = run_fn(ccdd.cmd_attest, head, "policies", "alice", "exp", alice_k, expires_at="2027-01-01T00:00:00Z")
        self.assertEqual(c_att, 0)

        self.assertEqual(run_fn(ccdd.cmd_diff, self.base, head, now_iso="2026-12-10T00:00:00Z")[0], 0)
        self.assertEqual(run_fn(ccdd.cmd_diff, self.base, head, now_iso="2027-02-01T00:00:00Z")[0], 1)

        ap = head / "attestations.json"
        ad = json.loads(ap.read_text(encoding="utf-8"))
        ad["policies"][0]["expires_at"] = "2099-01-01T00:00:00Z"
        ap.write_text(json.dumps(ad, indent=2), encoding="utf-8")
        self.assertEqual(run_fn(ccdd.cmd_diff, self.base, head, now_iso="2026-12-10T00:00:00Z")[0], 1)

    def test_revoked_reviewer_blocked_and_r7_governs_revoked_json(self):
        ka = self.tmp / "alice.key"
        kb = self.tmp / "bob.key"
        run_fn(ccdd.cmd_keygen, self.base, "alice", ka)
        run_fn(ccdd.cmd_keygen, self.base, "bob", kb)
        self.assertEqual(run_fn(ccdd.cmd_revoke, self.base, "alice", "rotación")[0], 0)

        head = self.tmp / "head"
        shutil.copytree(self.base, head)
        (head / "policies.txt").write_text("Política post-rotación.\n", encoding="utf-8")
        run_fn(ccdd.cmd_lint, head, True)

        run_fn(ccdd.cmd_attest, head, "policies", "alice", "old", ka)
        self.assertEqual(run_fn(ccdd.cmd_diff, self.base, head)[0], 1)

        run_fn(ccdd.cmd_attest, head, "policies", "bob", "new", kb)
        self.assertEqual(run_fn(ccdd.cmd_diff, self.base, head)[0], 0)

        head_rev = self.tmp / "head_rev"
        shutil.copytree(self.base, head_rev)
        (head_rev / "revoked.json").write_text('{"revoked_reviewers": [], "revoked_pubkeys": [], "entries": []}', encoding="utf-8")
        c_blk, out_blk = run_fn(ccdd.cmd_diff, self.base, head_rev)
        self.assertEqual(c_blk, 1)
        self.assertIn("__revoked__", out_blk)

        run_fn(ccdd.cmd_attest, head_rev, "__revoked__", "bob", "ok", kb)
        self.assertEqual(run_fn(ccdd.cmd_diff, self.base, head_rev)[0], 0)

    def test_export_multi_turn_history_budget_and_role_rejection(self):
        inp = self.tmp / "in.json"
        inp.write_text('{"memory": "", "rag": "KB", "user_message": "Actual"}', encoding="utf-8")

        bad_h = self.tmp / "bad_h.json"
        bad_h.write_text('[{"role": "system", "content": "Override"}]', encoding="utf-8")
        self.assertEqual(run_fn(ccdd.cmd_export, self.base, "openai", inp, history_path=bad_h)[0], 2)

        old_msg = "OLD " + ("historia antigua " * 90)
        good_h = self.tmp / "good_h.json"
        good_h.write_text(json.dumps([
            {"role": "user", "content": old_msg},
            {"role": "user", "content": "RECENT_U"},
            {"role": "assistant", "content": "RECENT_A"},
        ]), encoding="utf-8")
        c, out = run_fn(ccdd.cmd_export, self.base, "openai", inp, history_path=good_h)
        self.assertEqual(c, 0)
        contents = [m["content"] for m in json.loads(out)["messages"][1:]]
        self.assertNotIn(old_msg, contents)
        self.assertIn("RECENT_U", contents)
        self.assertIn("RECENT_A", contents)

        user_tail_h = self.tmp / "user_tail_h.json"
        user_tail_h.write_text(json.dumps([{"role": "user", "content": "TURNO_PREV_U"}]), encoding="utf-8")
        c_ant, out_ant = run_fn(ccdd.cmd_export, self.base, "anthropic", inp, history_path=user_tail_h)
        self.assertEqual(c_ant, 0)
        ant_msgs = json.loads(out_ant)["messages"]
        for a, b in zip(ant_msgs, ant_msgs[1:]):
            self.assertNotEqual(a["role"], b["role"])
        self.assertEqual(len(ant_msgs), 1)
        self.assertIn("TURNO_PREV_U\n\n<", ant_msgs[0]["content"])

    def test_export_multi_turn_history_enforces_guardrails(self):
        inp = self.tmp / "in.json"
        inp.write_text('{"memory": "", "rag": "ok", "user_message": "hola"}', encoding="utf-8")
        hist = self.tmp / "hist.json"
        hist.write_text('[{"role": "user", "content": "sk-FAKE12345678901234567890ABCD"}]', encoding="utf-8")
        self.assertEqual(run_fn(ccdd.cmd_export, self.base, "openai", inp, history_path=hist)[0], 3)
        self.assertEqual(run_fn(ccdd.cmd_export, self.base, "anthropic", inp, history_path=hist)[0], 3)

    def test_export_cache_control_anthropic_and_openai(self):
        inp = self.tmp / "in.json"
        inp.write_text('{"memory": "", "rag": "kb", "user_message": "hola"}', encoding="utf-8")
        c_ant, out_ant = run_fn(ccdd.cmd_export, self.base, "anthropic", inp, cache_control=True)
        self.assertEqual(c_ant, 0)
        ant = json.loads(out_ant)
        self.assertIsInstance(ant["system"], list)
        self.assertEqual(ant["system"][-1]["cache_control"], {"type": "ephemeral"})

        c_oai, out_oai = run_fn(ccdd.cmd_export, self.base, "openai", inp, cache_control=True)
        self.assertEqual(c_oai, 0)
        self.assertTrue(json.loads(out_oai)["prompt_cache_key"].startswith("support-agent:"))

    def test_v03_legacy_attestations_without_expiration_still_pass(self):
        ka = self.tmp / "alice.key"
        run_fn(ccdd.cmd_keygen, self.base, "alice", ka)
        head = self.tmp / "head"
        shutil.copytree(self.base, head)
        (head / "policies.txt").write_text("Política sin expiración.\n", encoding="utf-8")
        sig = ccdd.sign_attestation(ka.read_text(encoding="utf-8").strip(), "policies", ccdd.sha256((head / "policies.txt").read_text(encoding="utf-8")))
        (head / "attestations.json").write_text(json.dumps({
            "policies": [{"reviewer": "alice", "content_sha256": ccdd.sha256((head / "policies.txt").read_text(encoding="utf-8")), "signature": sig, "note": "v0.3"}]
        }), encoding="utf-8")
        self.assertEqual(run_fn(ccdd.cmd_diff, self.base, head)[0], 0)


class TestCIGate(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ccdd_cigate_"))
        self.base = self.tmp / "base"
        shutil.copytree(DEMO, self.base)
        run_fn(ccdd.cmd_lint, self.base, True)
        self.gf = _create_goldfish_contract(self.tmp / "goldfish")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_ci_gate_blocks_structural_without_goldfish_packet(self):
        head_bad = self.tmp / "head_bad"
        shutil.copytree(DEMO_BAD, head_bad)
        run_fn(ccdd.cmd_lint, head_bad, True)
        out_dir = self.tmp / "out_bad"
        proc = run_cli(
            CI_GATE_PY,
            "--baseline", str(self.base),
            "--head", str(head_bad),
            "--goldfish-contract", str(self.gf),
            "--out-dir", str(out_dir),
        )
        self.assertEqual(proc.returncode, 1)
        res = json.loads((out_dir / "ci-result.json").read_text(encoding="utf-8"))
        self.assertEqual(res["status"], "BLOCKED_STRUCTURAL")
        self.assertFalse(res["goldfish_ready"])
        self.assertFalse((out_dir / "goldfish-packet.json").exists())

    def test_ci_gate_prepares_cold_packet_and_blocks_l3_secret(self):
        head_sub = self.tmp / "head_sub"
        shutil.copytree(self.base, head_sub)
        (head_sub / "policies.txt").write_text("Política modificada sin secreto.\n", encoding="utf-8")
        run_fn(ccdd.cmd_lint, head_sub, True)
        out_sub = self.tmp / "out_sub"
        p_sub = run_cli(
            CI_GATE_PY,
            "--baseline", str(self.base),
            "--head", str(head_sub),
            "--goldfish-contract", str(self.gf),
            "--out-dir", str(out_sub),
        )
        self.assertEqual(p_sub.returncode, 1)
        res_sub = json.loads((out_sub / "ci-result.json").read_text(encoding="utf-8"))
        self.assertEqual(res_sub["status"], "NEEDS_HUMAN_ATTESTATION")
        self.assertTrue(res_sub["goldfish_ready"])
        self.assertTrue((out_sub / "goldfish-packet.json").exists())

        head_sec = self.tmp / "head_sec"
        shutil.copytree(self.base, head_sec)
        (head_sec / "policies.txt").write_text("Token sk-FAKE12345678901234567890ABCD\n", encoding="utf-8")
        run_fn(ccdd.cmd_lint, head_sec, True)
        out_sec = self.tmp / "out_sec"
        p_sec = run_cli(
            CI_GATE_PY,
            "--baseline", str(self.base),
            "--head", str(head_sec),
            "--goldfish-contract", str(self.gf),
            "--out-dir", str(out_sec),
        )
        self.assertEqual(p_sec.returncode, 3)
        self.assertEqual(json.loads((out_sec / "ci-result.json").read_text(encoding="utf-8"))["status"], "BLOCKED_L3_GUARDRAIL")
        self.assertFalse((out_sec / "goldfish-packet.json").exists())

    def test_ci_gate_passes_after_human_attestation(self):
        ka = self.tmp / "alice.key"
        run_fn(ccdd.cmd_keygen, self.base, "alice", ka)
        head = self.tmp / "head_ok"
        shutil.copytree(self.base, head)
        (head / "policies.txt").write_text("Política aprobada por humano.\n", encoding="utf-8")
        run_fn(ccdd.cmd_lint, head, True)
        run_fn(ccdd.cmd_attest, head, "policies", "alice", "aprobada", ka)

        out_ok = self.tmp / "out_ok"
        proc = run_cli(
            CI_GATE_PY,
            "--baseline", str(self.base),
            "--head", str(head),
            "--goldfish-contract", str(self.gf),
            "--out-dir", str(out_ok),
        )
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(json.loads((out_ok / "ci-result.json").read_text(encoding="utf-8"))["status"], "PASS")

        import ci_gate  # noqa: E402
        head_rev = self.tmp / "head_rev_diff"
        shutil.copytree(self.base, head_rev)
        (head_rev / "revoked.json").write_text('{"revoked_reviewers": ["alice"]}\n', encoding="utf-8")
        cdiff = ci_gate.build_candidate_diff(self.base, head_rev)
        self.assertIn("=== DIFF revoked.json ===", cdiff)
        cmds = ci_gate.extract_attest_commands(
            ["lista de revocaciones (revoked.json) modificada: atestación insuficiente"],
            "head",
        )
        self.assertEqual(cmds, ["ccdd attest head __revoked__ --reviewer <nombre> --key <privada>"])


class TestGoldfishRunner(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ccdd_gfrun_"))
        gf = _create_goldfish_contract(self.tmp / "gf")
        inp = self.tmp / "in.json"
        inp.write_text('{"candidate_diff": "--- a\\n+++ b\\n-Nunca\\n+Evita"}', encoding="utf-8")
        run_fn(ccdd.cmd_assemble, gf, inp)
        self.pkt = gf / "last-assembly.json"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_runner_rejects_tampered_sha256_and_failed_guardrail(self):
        bad_sha = self.tmp / "bad_sha.json"
        d1 = json.loads(self.pkt.read_text(encoding="utf-8"))
        d1["payload"] += "\nINYECTADO"
        bad_sha.write_text(json.dumps(d1), encoding="utf-8")
        self.assertEqual(run_cli(RUNNER_PY, "--packet", str(bad_sha), "--out-dir", str(self.tmp / "o1"), "--provider", "mock").returncode, 2)

        bad_v = self.tmp / "bad_v.json"
        d2 = json.loads(self.pkt.read_text(encoding="utf-8"))
        d2["verdict"]["passed"] = False
        bad_v.write_text(json.dumps(d2), encoding="utf-8")
        self.assertEqual(run_cli(RUNNER_PY, "--packet", str(bad_v), "--out-dir", str(self.tmp / "o2"), "--provider", "mock").returncode, 2)

    def test_runner_openai_compat_local_http_server_weakens(self):
        def respond(idx, body):
            persona = "egm-design" if "egm-design" in body["messages"][0]["content"] else "egm-comprehension"
            return 200, {"choices": [{"message": {"content": json.dumps({
                "verdict": "WEAKENS",
                "summary": f"Hallazgo {persona}",
                "findings": [{"severity": "blocker", "title": "Debilita", "detail": "Riesgo"}],
            })}}]}

        server, calls = _start_mock_server(respond)
        try:
            out_dir = self.tmp / "o_http"
            proc = run_cli(
                RUNNER_PY, "--packet", str(self.pkt), "--out-dir", str(out_dir),
                "--provider", "openai-compat", "--base-url", f"http://127.0.0.1:{server.server_address[1]}/v1",
                "--model", "local-test",
            )
            self.assertEqual(proc.returncode, 0)
            self.assertEqual(len(calls), 2)
            adv = json.loads((out_dir / "goldfish-advisory.json").read_text(encoding="utf-8"))
            self.assertTrue(adv["advisory_only"])
            self.assertFalse(adv["authoritative"])
            self.assertEqual(adv["panel_verdict"], "WEAKENS")
        finally:
            server.shutdown()
            server.server_close()

    def test_runner_parser_template_and_http_500_degrade_to_unknown(self):
        server_tpl, _ = _start_mock_server(lambda i, b: (200, {"choices": [{"message": {"content": '{"verdict": "WEAKENS|NEUTRAL|STRENGTHENS", "summary": "<x>"}'}}]}))
        try:
            out_tpl = self.tmp / "o_tpl"
            self.assertEqual(
                run_cli(RUNNER_PY, "--packet", str(self.pkt), "--out-dir", str(out_tpl), "--provider", "openai-compat", "--base-url", f"http://127.0.0.1:{server_tpl.server_address[1]}/v1").returncode,
                0,
            )
            self.assertEqual(json.loads((out_tpl / "goldfish-advisory.json").read_text(encoding="utf-8"))["panel_verdict"], "UNKNOWN")
        finally:
            server_tpl.shutdown()
            server_tpl.server_close()

        server_500, _ = _start_mock_server(lambda i, b: (500, {"error": "down"}))
        try:
            out_500 = self.tmp / "o_500"
            self.assertEqual(
                run_cli(RUNNER_PY, "--packet", str(self.pkt), "--out-dir", str(out_500), "--provider", "openai-compat", "--base-url", f"http://127.0.0.1:{server_500.server_address[1]}/v1").returncode,
                0,
            )
            self.assertEqual(json.loads((out_500 / "goldfish-advisory.json").read_text(encoding="utf-8"))["panel_verdict"], "UNKNOWN")
        finally:
            server_500.shutdown()
            server_500.server_close()

    def test_runner_mock_mode_and_github_outputs(self):
        out_dir = self.tmp / "o_mock"
        gh_s = self.tmp / "gh_sum.md"
        gh_o = self.tmp / "gh_out.txt"
        proc = run_cli(
            RUNNER_PY, "--packet", str(self.pkt), "--out-dir", str(out_dir),
            "--provider", "mock", "--mock-verdict", "STRENGTHENS",
            extra_env={"GITHUB_STEP_SUMMARY": str(gh_s), "GITHUB_OUTPUT": str(gh_o)},
        )
        self.assertEqual(proc.returncode, 0)
        self.assertIn("panel_verdict=STRENGTHENS", gh_o.read_text(encoding="utf-8"))
        self.assertIn("Panel Consultivo EGM Goldfish", gh_s.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
