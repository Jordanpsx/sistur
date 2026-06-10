#!/usr/bin/env python3
# Copyright (c) 2026 Jordan Barbosa Machado — All Rights Reserved

"""Runner de regressão do bot — executa todos os cenários via harness.

Uso:
    # Todos os cenários:
    python tests/harness/run_regression.py

    # Cenário específico:
    python tests/harness/run_regression.py --scenario 816-comida-churrasqueira

    # URL customizada do Sistur (padrão: localhost:8083):
    python tests/harness/run_regression.py --sistur-url http://sistur-flask:5000

    # URL do harness (padrão: localhost:5678):
    python tests/harness/run_regression.py --harness-url http://n8n_app:5678/webhook/sistur-bot-harness
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone

import importlib.util, pathlib
_here = pathlib.Path(__file__).parent
_spec = importlib.util.spec_from_file_location("scenarios", _here / "scenarios.py")
_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)
SCENARIOS = _mod.SCENARIOS

# ── Defaults ──────────────────────────────────────────────────────────────────
DEFAULT_SISTUR_URL = os.environ.get("SISTUR_TESTE_API_URL", "http://localhost:8083")
DEFAULT_HARNESS_URL = os.environ.get(
    "HARNESS_URL", "http://localhost:5678/webhook/sistur-bot-harness"
)
DEFAULT_BOT_API_KEY = os.environ.get("BOT_API_KEY", "")
INBOX_ID = int(os.environ.get("HARNESS_INBOX_ID", "2"))

RESET = "\033[0m"
GREEN = "\033[92m"
RED = "\033[91m"
YELLOW = "\033[93m"
BOLD = "\033[1m"
DIM = "\033[2m"


def _req(url: str, payload: dict, api_key: str, timeout: int = 120) -> dict:
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=body, method="POST")
    req.add_header("Content-Type", "application/json")
    if api_key:
        req.add_header("X-Bot-Api-Key", api_key)

    import ssl
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE

    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
        return json.loads(resp.read().decode("utf-8"))


def run_scenario(
    scenario: dict,
    harness_url: str,
    sistur_url: str,
    api_key: str,
) -> dict:
    payload = {
        "scenario_id": scenario["scenario_id"],
        "harness_url": harness_url,
        "inbox_id": INBOX_ID,
        "cleanup_after": True,
        "initial_draft": scenario.get("initial_draft", {}),
        "steps": scenario.get("steps", []),
    }

    try:
        result = _req(f"{sistur_url}/api/v1/bot/harness/run", payload, api_key)
        return result
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        return {"status": "error", "passed": False, "error": f"HTTP {exc.code}: {body}"}
    except Exception as exc:
        return {"status": "error", "passed": False, "error": str(exc)}


def print_scenario_result(scenario: dict, result: dict) -> None:
    sid = scenario["scenario_id"]
    desc = scenario.get("description", "")
    passed = result.get("passed", False)

    icon = f"{GREEN}✓{RESET}" if passed else f"{RED}✗{RESET}"
    status = f"{GREEN}PASSED{RESET}" if passed else f"{RED}FAILED{RESET}"
    print(f"\n{BOLD}{icon} [{status}] {sid}{RESET}")
    if desc:
        print(f"   {DIM}{desc}{RESET}")

    if result.get("error"):
        print(f"   {RED}Erro: {result['error']}{RESET}")
        return

    summary = result.get("summary", "")
    if summary:
        print(f"   Resultado: {summary}")

    for step in result.get("steps", []):
        step_n = step.get("step", "?")
        step_passed = step.get("passed", False)
        step_icon = f"{GREEN}✓{RESET}" if step_passed else f"{RED}✗{RESET}"

        if step.get("error"):
            print(f"   Step {step_n}: {step_icon} Erro — {step['error']}")
            continue

        report = step.get("report", {})
        det = report.get("deterministic_evaluation", {})
        sem = report.get("semantic_evaluation", {})
        answer = report.get("answer", "")
        slugs = report.get("selected_category", "—")
        intent = report.get("intent", "—")
        sem_score = sem.get("score", "—")
        sem_reason = sem.get("reason", "")

        print(f"   Step {step_n}: {step_icon}")
        print(f"      Contextos selecionados : {slugs}")
        print(f"      Intenção               : {intent}")
        print(f"      Score semântico         : {sem_score}")
        if sem_reason:
            print(f"      Avaliador              : {sem_reason}")

        if not det.get("category_passed", True):
            print(f"      {YELLOW}⚠ Categoria não passou no check determinístico{RESET}")
        for fr in det.get("forbidden_results", []):
            if fr.get("matched"):
                print(f"      {RED}⚠ Afirmação proibida encontrada: \"{fr['claim']}\"{RESET}")

        violations = sem.get("violations", [])
        for v in violations:
            print(f"      {RED}✗ {v}{RESET}")

        if answer:
            short = answer[:200].replace("\n", " ")
            ellipsis = "…" if len(answer) > 200 else ""
            print(f"      {DIM}Resposta: {short}{ellipsis}{RESET}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Harness regression runner")
    parser.add_argument("--scenario", help="ID do cenário a executar (padrão: todos)")
    parser.add_argument("--sistur-url", default=DEFAULT_SISTUR_URL)
    parser.add_argument("--harness-url", default=DEFAULT_HARNESS_URL)
    parser.add_argument("--api-key", default=DEFAULT_BOT_API_KEY)
    args = parser.parse_args()

    scenarios = SCENARIOS
    if args.scenario:
        scenarios = [s for s in SCENARIOS if s["scenario_id"] == args.scenario]
        if not scenarios:
            print(f"{RED}Cenário '{args.scenario}' não encontrado.{RESET}")
            available = "\n".join(f"  • {s['scenario_id']}" for s in SCENARIOS)
            print(f"Cenários disponíveis:\n{available}")
            sys.exit(1)

    started_at = datetime.now(timezone.utc)
    print(f"\n{BOLD}=== Harness Regression Suite ==={RESET}")
    print(f"Sistur : {args.sistur_url}")
    print(f"Harness: {args.harness_url}")
    print(f"Cenários: {len(scenarios)}")
    print(f"Iniciado: {started_at.strftime('%Y-%m-%d %H:%M:%S')} UTC\n")

    results = []
    for scenario in scenarios:
        sid = scenario["scenario_id"]
        print(f"{DIM}Executando {sid}...{RESET}", end="", flush=True)
        result = run_scenario(scenario, args.harness_url, args.sistur_url, args.api_key)
        results.append((scenario, result))
        status = "OK" if result.get("passed") else "FALHOU"
        print(f"\r{DIM}[{status}] {sid}{' ' * 20}{RESET}")

    # Print detailed results
    for scenario, result in results:
        print_scenario_result(scenario, result)

    # Summary
    total = len(results)
    passed = sum(1 for _, r in results if r.get("passed"))
    failed = total - passed
    pct = int(passed / total * 100) if total else 0
    elapsed = (datetime.now(timezone.utc) - started_at).total_seconds()

    print(f"\n{'=' * 50}")
    print(f"{BOLD}RESUMO{RESET}")
    print(f"  Total    : {total}")
    print(f"  {GREEN}Aprovados{RESET} : {passed} ({pct}%)")
    if failed:
        print(f"  {RED}Reprovados{RESET}: {failed}")
    print(f"  Duração  : {elapsed:.1f}s")
    print(f"{'=' * 50}\n")

    sys.exit(0 if failed == 0 else 1)


if __name__ == "__main__":
    main()
