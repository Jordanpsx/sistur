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
    # Timeout padrão generoso por step: execuções com várias chamadas de
    # ferramenta + avaliador LLM passam fácil de 120s em momentos de latência.
    steps = [
        {**s, "timeout_seconds": int(s.get("timeout_seconds", 180))}
        for s in scenario.get("steps", [])
    ]
    payload = {
        "scenario_id": scenario["scenario_id"],
        "harness_url": harness_url,
        "inbox_id": INBOX_ID,
        "cleanup_after": True,
        "initial_draft": scenario.get("initial_draft", {}),
        "steps": steps,
    }

    # Timeout do request = soma dos timeouts dos steps + folga
    steps_budget = sum(int(s["timeout_seconds"]) for s in steps)
    request_timeout = steps_budget + 60

    try:
        result = _req(f"{sistur_url}/api/v1/bot/harness/run", payload, api_key, timeout=request_timeout)
        return result
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        return {"status": "error", "passed": False, "error": f"HTTP {exc.code}: {body}"}
    except Exception as exc:
        return {"status": "error", "passed": False, "error": str(exc)}


def _is_infra_failure(result: dict) -> bool:
    """Indica se a reprovação veio de erro de infraestrutura, não de comportamento.

    Erros de step (timeout, resposta não-JSON do webhook, HTTP) não dizem nada
    sobre o bot — o cenário merece uma nova tentativa com conversa nova.
    """
    if result.get("error"):
        return True
    return any(s.get("error") for s in result.get("steps", []))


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

        tools = [tc.get("tool") for tc in report.get("tool_calls", []) if tc.get("tool")]

        print(f"   Step {step_n}: {step_icon}")
        print(f"      Contextos selecionados : {slugs}")
        print(f"      Intenção               : {intent}")
        print(f"      Ferramentas chamadas   : {', '.join(tools) if tools else '—'}")
        print(f"      Score semântico         : {sem_score}")
        if sem_reason:
            print(f"      Avaliador              : {sem_reason}")

        if not det.get("category_passed", True):
            print(f"      {YELLOW}⚠ Categoria não passou no check determinístico{RESET}")
        if not det.get("tools_required_passed", True):
            print(f"      {YELLOW}⚠ Ferramenta obrigatória não foi chamada{RESET}")
        for ft in det.get("forbidden_tool_results", []):
            if ft.get("matched"):
                print(f"      {RED}⚠ Ferramenta proibida chamada: {ft['tool']}{RESET}")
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


def persist_results(
    runs: list[list[tuple[dict, dict]]],
    started_at: datetime,
    args: argparse.Namespace,
) -> str:
    """Salva o resultado consolidado em tests/harness/results/<timestamp>.json.

    Args:
        runs: Lista de execuções; cada execução é uma lista de (cenário, resultado).
        started_at: Início da suíte (UTC).
        args: Argumentos da linha de comando (urls e nº de runs).

    Returns:
        Caminho do arquivo gravado.
    """
    results_dir = _here / "results"
    results_dir.mkdir(exist_ok=True)
    stamp = started_at.strftime("%Y%m%dT%H%M%SZ")
    path = results_dir / f"regression-{stamp}.json"

    by_scenario: dict[str, dict] = {}
    for run in runs:
        for scenario, result in run:
            sid = scenario["scenario_id"]
            entry = by_scenario.setdefault(sid, {"runs": 0, "passed": 0, "results": []})
            entry["runs"] += 1
            entry["passed"] += 1 if result.get("passed") else 0
            entry["results"].append(result)

    for entry in by_scenario.values():
        entry["pass_rate"] = round(entry["passed"] / entry["runs"], 3) if entry["runs"] else 0.0

    doc = {
        "started_at": started_at.isoformat(),
        "finished_at": datetime.now(timezone.utc).isoformat(),
        "sistur_url": args.sistur_url,
        "harness_url": args.harness_url,
        "runs": len(runs),
        "scenarios": by_scenario,
    }
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    return str(path)


def main() -> None:
    parser = argparse.ArgumentParser(description="Harness regression runner")
    parser.add_argument("--scenario", help="ID do cenário a executar (padrão: todos)")
    parser.add_argument("--sistur-url", default=DEFAULT_SISTUR_URL)
    parser.add_argument("--harness-url", default=DEFAULT_HARNESS_URL)
    parser.add_argument("--api-key", default=DEFAULT_BOT_API_KEY)
    parser.add_argument("--runs", type=int, default=1,
                        help="Número de repetições da suíte para medir taxa de aprovação (padrão: 1)")
    parser.add_argument("--no-save", action="store_true",
                        help="Não persistir resultados em tests/harness/results/")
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
    print(f"Cenários: {len(scenarios)}  |  Runs: {args.runs}")
    print(f"Iniciado: {started_at.strftime('%Y-%m-%d %H:%M:%S')} UTC\n")

    all_runs: list[list[tuple[dict, dict]]] = []
    for run_n in range(1, args.runs + 1):
        if args.runs > 1:
            print(f"{BOLD}--- Run {run_n}/{args.runs} ---{RESET}")
        results = []
        for scenario in scenarios:
            sid = scenario["scenario_id"]
            print(f"{DIM}Executando {sid}...{RESET}", end="", flush=True)
            result = run_scenario(scenario, args.harness_url, args.sistur_url, args.api_key)
            if not result.get("passed") and _is_infra_failure(result):
                print(f"\r{DIM}[ERRO INFRA — retry] {sid}{' ' * 10}{RESET}")
                result = run_scenario(scenario, args.harness_url, args.sistur_url, args.api_key)
            results.append((scenario, result))
            status = "OK" if result.get("passed") else "FALHOU"
            print(f"\r{DIM}[{status}] {sid}{' ' * 20}{RESET}")
        all_runs.append(results)

    # Print detailed results (último run)
    for scenario, result in all_runs[-1]:
        print_scenario_result(scenario, result)

    # Aggregate pass rate per scenario
    agg: dict[str, dict] = {}
    for run in all_runs:
        for scenario, result in run:
            sid = scenario["scenario_id"]
            entry = agg.setdefault(sid, {"runs": 0, "passed": 0})
            entry["runs"] += 1
            entry["passed"] += 1 if result.get("passed") else 0

    elapsed = (datetime.now(timezone.utc) - started_at).total_seconds()
    total_execs = sum(e["runs"] for e in agg.values())
    total_passed = sum(e["passed"] for e in agg.values())
    pct = int(total_passed / total_execs * 100) if total_execs else 0
    all_green = total_passed == total_execs

    print(f"\n{'=' * 50}")
    print(f"{BOLD}RESUMO{RESET}")
    if args.runs > 1:
        print(f"  Taxa de aprovação por cenário ({args.runs} runs):")
        for sid, entry in agg.items():
            rate = entry["passed"] / entry["runs"] * 100
            color = GREEN if entry["passed"] == entry["runs"] else (YELLOW if entry["passed"] else RED)
            print(f"    {color}{entry['passed']}/{entry['runs']} ({rate:.0f}%){RESET}  {sid}")
    print(f"  Execuções: {total_execs}")
    print(f"  {GREEN}Aprovadas{RESET} : {total_passed} ({pct}%)")
    if total_execs - total_passed:
        print(f"  {RED}Reprovadas{RESET}: {total_execs - total_passed}")
    print(f"  Duração  : {elapsed:.1f}s")
    print(f"{'=' * 50}")

    if not args.no_save:
        path = persist_results(all_runs, started_at, args)
        print(f"Resultados salvos em: {path}\n")
    else:
        print()

    sys.exit(0 if all_green else 1)


if __name__ == "__main__":
    main()
