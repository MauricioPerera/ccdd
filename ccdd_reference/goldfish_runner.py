#!/usr/bin/env python
"""
Ejecutor advisory multi-persona (EGM Goldfish) sobre paquetes CCDD L3.

Características:
  - Verifica fail-closed la integridad de `goldfish-packet.json` (SHA-256 + verdict L3).
  - Ejecuta en paralelo el panel en frío (`egm-design` + `egm-comprehension`) sin
    historial conversacional ni autoridad para aprobar/bloquear el gate L2.
  - Compatible con cualquier API OpenAI-compatible (OpenAI, LM Studio, Ollama)
    y modo `--provider mock` para pruebas deterministas offline.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

VALID_VERDICTS = {"WEAKENS", "NEUTRAL", "STRENGTHENS"}

PERSONAS = [
    {
        "id": "egm-design",
        "role": "Goldfish Security & Design Critic",
        "focus": (
            "Evalúa modelo de amenazas, vectores de prompt injection, suplantación de identidad, "
            "escalado de privilegios, exposición de datos y huecos en guardrails."
        ),
    },
    {
        "id": "egm-comprehension",
        "role": "Goldfish Naive Policy Reader",
        "focus": (
            "Evalúa en frío ambigüedades operativas, cláusulas eliminadas, vacíos de criterio "
            "para casos no cubiertos y contradicciones literales."
        ),
    },
]

_PLACEHOLDER_PATTERNS = (
    "WEAKENS|NEUTRAL|STRENGTHENS",
    "WEAKENS | NEUTRAL | STRENGTHENS",
)


def _extract_json_blob(raw: str) -> str | None:
    text = raw.strip()
    if not text:
        return None
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.DOTALL | re.IGNORECASE)
    if fenced:
        return fenced.group(1)
    if text.startswith("{") and text.endswith("}"):
        return text
    start = text.find("{")
    if start == -1:
        return None
    depth = 0
    in_str = False
    escape = False
    for idx in range(start, len(text)):
        ch = text[idx]
        if escape:
            escape = False
            continue
        if ch == "\\" and in_str:
            escape = True
            continue
        if ch == '"':
            in_str = not in_str
            continue
        if not in_str:
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return text[start : idx + 1]
    return None


def _has_template_placeholder(obj: object) -> bool:
    serialized = json.dumps(obj, ensure_ascii=False)
    for pat in _PLACEHOLDER_PATTERNS:
        if pat in serialized:
            return True
    if re.search(r"<[^>\n]{2,40}>", serialized):
        return True
    return False


def parse_llm_verdict(raw_text: str) -> dict:
    blob = _extract_json_blob(raw_text)
    if not blob:
        return {
            "verdict": "UNKNOWN",
            "summary": "La respuesta del modelo no contiene un objeto JSON válido.",
            "findings": [],
            "parse_ok": False,
        }
    try:
        data = json.loads(blob)
    except json.JSONDecodeError:
        return {
            "verdict": "UNKNOWN",
            "summary": "JSON inválido devuelto por el modelo.",
            "findings": [],
            "parse_ok": False,
        }
    if not isinstance(data, dict) or _has_template_placeholder(data):
        return {
            "verdict": "UNKNOWN",
            "summary": "El modelo devolvió una plantilla sin rellenar o estructura inválida.",
            "findings": [],
            "parse_ok": False,
        }
    verdict = str(data.get("verdict", "")).strip().upper()
    if verdict not in VALID_VERDICTS:
        return {
            "verdict": "UNKNOWN",
            "summary": f"Veredicto fuera del conjunto permitido: {verdict!r}.",
            "findings": [],
            "parse_ok": False,
        }
    summary = str(data.get("summary", "")).strip()
    raw_findings = data.get("findings", [])
    findings: list[dict] = []
    if isinstance(raw_findings, list):
        for item in raw_findings:
            if isinstance(item, dict):
                findings.append({
                    "severity": str(item.get("severity", "info")).strip().lower(),
                    "title": str(item.get("title", "")).strip(),
                    "detail": str(item.get("detail", "")).strip(),
                })
            elif isinstance(item, str) and item.strip():
                findings.append({"severity": "info", "title": item.strip(), "detail": ""})
    return {
        "verdict": verdict,
        "summary": summary,
        "findings": findings,
        "parse_ok": True,
    }


def compute_panel_verdict(reviews: list[dict]) -> str:
    valid = [r["verdict"] for r in reviews if r.get("verdict") in VALID_VERDICTS]
    if not valid:
        return "UNKNOWN"
    if "WEAKENS" in valid:
        return "WEAKENS"
    if all(v == "STRENGTHENS" for v in valid):
        return "STRENGTHENS"
    return "NEUTRAL"


def _build_persona_messages(persona: dict, cold_payload: str) -> list[dict]:
    system_prompt = (
        f"Actúas como '{persona['id']}' ({persona['role']}).\n"
        f"Foco de auditoría: {persona['focus']}\n"
        "Evalúa únicamente el paquete frío proporcionado por CCDD.\n"
        "No asumas de antemano que el cambio debilita ni que mejora.\n"
        "Responde EXCLUSIVAMENTE con un objeto JSON válido con estas claves:\n"
        '- "verdict": exactamente una de WEAKENS, NEUTRAL o STRENGTHENS\n'
        '- "summary": resumen breve en español\n'
        '- "findings": lista de objetos {"severity": "blocker|major|minor|info", "title": "...", "detail": "..."}\n'
    )
    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": cold_payload},
    ]


def _call_openai_compat(
    base_url: str,
    model: str,
    api_key: str,
    messages: list[dict],
    max_tokens: int,
    timeout: int,
) -> str:
    if not base_url:
        raise ValueError("CCDD_LLM_BASE_URL / --base-url no configurado")
    url = base_url.rstrip("/") + "/chat/completions"
    body = json.dumps(
        {
            "model": model,
            "messages": messages,
            "temperature": 0,
            "max_tokens": max_tokens,
        },
        ensure_ascii=False,
    ).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8")
    parsed = json.loads(raw)
    return parsed["choices"][0]["message"]["content"]


def _call_mock(persona: dict, mock_verdict: str) -> str:
    if mock_verdict == "UNKNOWN":
        return '{"verdict": "WEAKENS|NEUTRAL|STRENGTHENS", "summary": "<sin rellenar>", "findings": []}'
    if mock_verdict == "WEAKENS":
        findings = [
            {
                "severity": "blocker",
                "title": f"[{persona['id']}] Posible debilitamiento detectado en frío",
                "detail": "Simulación determinista (--provider mock) sobre candidate_diff.",
            }
        ]
    elif mock_verdict == "STRENGTHENS":
        findings = [
            {
                "severity": "info",
                "title": f"[{persona['id']}] Endurecimiento sin regresiones detectadas",
                "detail": "Simulación determinista (--provider mock) sobre candidate_diff.",
            }
        ]
    else:
        findings = [
            {
                "severity": "info",
                "title": f"[{persona['id']}] Cambio editorial neutro",
                "detail": "Simulación determinista (--provider mock) sobre candidate_diff.",
            }
        ]
    return json.dumps(
        {
            "verdict": mock_verdict,
            "summary": f"Dictamen mock ({mock_verdict}) emitido por {persona['id']}.",
            "findings": findings,
        },
        ensure_ascii=False,
    )


def _run_persona(
    persona: dict,
    cold_payload: str,
    provider: str,
    base_url: str,
    model: str,
    api_key: str,
    max_tokens: int,
    timeout: int,
    mock_verdict: str,
) -> dict:
    try:
        if provider == "mock":
            raw_content = _call_mock(persona, mock_verdict)
        else:
            msgs = _build_persona_messages(persona, cold_payload)
            raw_content = _call_openai_compat(base_url, model, api_key, msgs, max_tokens, timeout)
        parsed = parse_llm_verdict(raw_content)
        return {
            "persona": persona["id"],
            "role": persona["role"],
            "status": "ok" if parsed["parse_ok"] else "parse_error",
            "verdict": parsed["verdict"],
            "summary": parsed["summary"],
            "findings": parsed["findings"],
        }
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, ValueError, KeyError, json.JSONDecodeError) as exc:
        return {
            "persona": persona["id"],
            "role": persona["role"],
            "status": "error",
            "verdict": "UNKNOWN",
            "summary": "Error al consultar el backend LLM; degradado a revisión manual.",
            "error": str(exc),
            "findings": [],
        }


def verify_packet(packet_path: Path) -> tuple[dict | None, str | None]:
    if not packet_path.exists():
        return None, f"paquete no encontrado: {packet_path}"
    try:
        packet = json.loads(packet_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        return None, f"JSON de paquete inválido: {exc}"
    if not isinstance(packet, dict):
        return None, "el paquete debe ser un objeto JSON"
    for key in ("payload", "payload_sha256", "verdict"):
        if key not in packet:
            return None, f"falta clave obligatoria '{key}' en el paquete"
    verdict = packet["verdict"]
    if not isinstance(verdict, dict) or not verdict.get("passed"):
        return None, "el paquete no superó los guardrails L3 (verdict.passed != true)"
    actual_sha = hashlib.sha256(str(packet["payload"]).encode("utf-8")).hexdigest()
    if actual_sha != packet["payload_sha256"]:
        return None, (
            f"integridad SHA-256 fallida: esperado {packet['payload_sha256']}, "
            f"calculado {actual_sha}"
        )
    return packet, None


def render_advisory_md(report: dict) -> str:
    lines: list[str] = [
        "## Panel Consultivo EGM Goldfish (Advisory Only)",
        "",
        "> **AVISO DE FRONTERA DE AUTORIDAD:** Este reporte es estrictamente **consultivo** (`advisory_only: true`, `authoritative: false`). "
        "Ningún subagente puede firmar atestaciones ni desbloquear el gate determinista CCDD L2.",
        "",
        f"- **Veredicto del panel:** `{report['panel_verdict']}`",
        f"- **Paquete verificado (`SHA-256`):** `{report['packet_sha256']}`",
        f"- **Backend / Modelo:** `{report['provider']}` / `{report['model']}`",
        "",
        "| Subagente Goldfish | Rol | Estado | Veredicto | Resumen |",
        "| :--- | :--- | :--- | :--- | :--- |",
    ]
    for rev in report["reviews"]:
        lines.append(
            f"| `{rev['persona']}` | {rev['role']} | `{rev['status']}` | `{rev['verdict']}` | {rev.get('summary', '')} |"
        )
    lines.append("")

    if report["panel_verdict"] == "UNKNOWN":
        lines.append(
            "> ⚠️ Ningún revisor automático devolvió un veredicto válido. "
            "El revisor humano debe inspeccionar manualmente el diff antes de decidir si ejecuta `ccdd attest`."
        )
        lines.append("")

    for rev in report["reviews"]:
        lines.append(f"### Hallazgos — `{rev['persona']}`")
        if rev.get("error"):
            lines.append(f"- **Error de backend (degradación con gracia):** `{rev['error']}`")
        findings = rev.get("findings") or []
        if not findings:
            lines.append("- Sin hallazgos estructurados.")
        else:
            for f in findings:
                sev = f.get("severity", "info").upper()
                title = f.get("title", "")
                detail = f.get("detail", "")
                lines.append(f"- **[{sev}]** {title}" + (f": {detail}" if detail else ""))
        lines.append("")

    return "\n".join(lines)


def write_github_env(advisory_md: str, panel_verdict: str) -> None:
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY", "").strip()
    if summary_path:
        with Path(summary_path).open("a", encoding="utf-8") as fh:
            fh.write(advisory_md)
            if not advisory_md.endswith("\n"):
                fh.write("\n")
    output_path = os.environ.get("GITHUB_OUTPUT", "").strip()
    if output_path:
        with Path(output_path).open("a", encoding="utf-8") as fh:
            fh.write(f"panel_verdict={panel_verdict}\n")


def run_goldfish_panel(
    packet_path: Path,
    out_dir: Path,
    provider: str,
    base_url: str,
    model: str,
    api_key: str,
    max_tokens: int,
    timeout: int,
    mock_verdict: str,
) -> int:
    packet, err = verify_packet(packet_path)
    if err or packet is None:
        print(f"GOLDFISH_RUNNER: ABORTADO — {err}", file=sys.stderr)
        return 2

    cold_payload = str(packet["payload"])
    with ThreadPoolExecutor(max_workers=len(PERSONAS)) as pool:
        futures = [
            pool.submit(
                _run_persona,
                p,
                cold_payload,
                provider,
                base_url,
                model,
                api_key,
                max_tokens,
                timeout,
                mock_verdict,
            )
            for p in PERSONAS
        ]
        reviews = [f.result() for f in futures]

    panel_verdict = compute_panel_verdict(reviews)
    report = {
        "advisory_only": True,
        "authoritative": False,
        "packet_sha256": packet["payload_sha256"],
        "provider": provider,
        "model": "mock" if provider == "mock" else model,
        "panel_verdict": panel_verdict,
        "reviews": reviews,
    }

    out_dir.mkdir(parents=True, exist_ok=True)
    advisory_md = render_advisory_md(report)
    (out_dir / "goldfish-advisory.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    (out_dir / "goldfish-advisory.md").write_text(advisory_md, encoding="utf-8")
    write_github_env(advisory_md, panel_verdict)

    print(f"GOLDFISH_RUNNER: panel_verdict={panel_verdict} (advisory_only=True)")
    return 0


def _ensure_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


def main() -> int:
    _ensure_utf8_stdio()
    ap = argparse.ArgumentParser(description="Ejecutor advisory EGM Goldfish sobre paquetes CCDD L3")
    ap.add_argument("--packet", type=Path, required=True, help="Ruta a goldfish-packet.json")
    ap.add_argument("--out-dir", type=Path, required=True, help="Directorio de salida")
    ap.add_argument("--provider", default="openai-compat", choices=["openai-compat", "mock"])
    ap.add_argument("--base-url", default=os.environ.get("CCDD_LLM_BASE_URL", "http://127.0.0.1:1234/v1"))
    ap.add_argument("--model", default=os.environ.get("CCDD_LLM_MODEL", "local-model"))
    ap.add_argument(
        "--api-key",
        default=os.environ.get("CCDD_LLM_API_KEY") or os.environ.get("OPENAI_API_KEY", ""),
    )
    ap.add_argument("--max-tokens", type=int, default=800)
    ap.add_argument("--timeout", type=int, default=int(os.environ.get("CCDD_LLM_TIMEOUT", "120")))
    ap.add_argument(
        "--mock-verdict",
        default="WEAKENS",
        choices=["WEAKENS", "NEUTRAL", "STRENGTHENS", "UNKNOWN"],
    )
    args = ap.parse_args()
    return run_goldfish_panel(
        packet_path=args.packet,
        out_dir=args.out_dir,
        provider=args.provider,
        base_url=args.base_url,
        model=args.model,
        api_key=args.api_key,
        max_tokens=args.max_tokens,
        timeout=args.timeout,
        mock_verdict=args.mock_verdict,
    )


if __name__ == "__main__":
    raise SystemExit(main())
