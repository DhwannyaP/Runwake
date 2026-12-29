"""Offline, advisory, allowlisted explanation of one Runwake report."""
import argparse
import json
from pathlib import Path
import re
import sys

from regression import check_map, load_p95, valid_number


def evidence(report):
    run_id = report["run_id"]
    if not isinstance(run_id, str) or not re.fullmatch("[a-f0-9]{32}", run_id):
        raise ValueError("Invalid run ID")
    verdict = report.get("verdict")
    choices = {
        "pass": ("Selected checks passed", "Repeat the same workload"),
        "failure": ("A defined check failed", "Inspect the failed check"),
        "inconclusive": ("Performance comparison is inconclusive", "Check baseline compatibility and measured delivery"),
        "infrastructure": ("Runner did not finish the checks", "Inspect runner setup"),
    }
    if not isinstance(verdict, str) or verdict not in choices:
        raise ValueError("Invalid verdict")
    issue, check = choices[verdict]
    identifier = "verdict"
    facts = {"run_id": run_id, "verdict": verdict}
    smoke = report.get("smoke")
    smoke_verdict = smoke.get("verdict") if isinstance(smoke, dict) else None
    observed_checks = check_map(report)
    failed = [] if observed_checks is None else sorted(k for k, v in observed_checks.items()
                                                       if v["verdict"] == "failure")
    p95 = load_p95(report)
    budget = report.get("p95_budget_ms")
    measured = report.get("measured")
    errors = measured.get("errors") if isinstance(measured, dict) else None
    timeouts = measured.get("timeouts") if isinstance(measured, dict) else None
    response_error = any(valid_number(x) and x > 0 for x in (errors, timeouts))
    if report.get("superseded") is True:
        issue, check, identifier = "Generation was superseded", "Read the current generation", "superseded"
    elif observed_checks is None or (verdict == "pass" and (smoke_verdict == "failure" or response_error
            or (p95 is not None and valid_number(budget) and p95 > budget))):
        issue, check, identifier = "Report evidence is inconsistent", "Inspect the raw report before relying on its verdict", "consistency"
    elif verdict == "failure" and failed:
        issue, check, identifier = "One or more HTTP contracts failed", "Inspect the failed HTTP contracts", "contracts"
        facts["failed_check_count"] = len(failed)
    elif verdict == "failure" and smoke_verdict == "failure":
        issue, check, identifier = "Smoke check failed", "Repeat the fixture smoke check", "smoke"
    elif verdict == "failure" and response_error:
        issue, check, identifier = "Measured response errors or timeouts", "Inspect the response failures and repeat the same workload", "responses"
    elif verdict == "failure" and p95 is not None and valid_number(budget) and p95 > budget:
        issue, check, identifier = "Measured latency exceeded a threshold", "Repeat the same load comparison", "latency"
        facts.update(p95_ms=p95, p95_budget_ms=budget)
    # A detail string alone cannot establish thresholds or causes. Legacy p95 is a measurement only.
    if p95 is not None:
        facts["p95_ms"] = p95
    facts["evidence_id"] = identifier
    rule = dict(observed_issue=issue, evidence_ids=[identifier], possible_cause="unknown", next_check=check)
    return facts, rule


def validate(candidate, rule):
    if type(candidate) is not dict or candidate != rule:
        raise ValueError("Unsupported model explanation")
    return candidate


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("report", type=Path)
    parser.add_argument("--model", type=Path, help="Explicitly selected local GGUF file")
    args = parser.parse_args()
    facts, rule = evidence(json.loads(args.report.read_text("utf-8-sig")))
    output = {"run_id": facts["run_id"], "method": "rules", "facts": facts, "explanation": rule}
    if args.model:
        if not args.model.is_file():
            raise ValueError("Local GGUF file required")
        try:
            from llama_cpp import Llama
            model = Llama(model_path=str(args.model), n_ctx=2048, verbose=False)
            prompt = "Return a JSON explanation from the supplied evidence. Use only the allowed values. " + json.dumps(
                {"evidence": facts, "allowed_fields_and_values": rule})
            answer = model.create_chat_completion(messages=[{"role": "user", "content": prompt}],
                        response_format={"type": "json_object"}, temperature=0, max_tokens=240)
            candidate = json.loads(answer["choices"][0]["message"]["content"])
            output["explanation"] = validate(candidate, rule)
            output["method"] = "validated local model"
        except (ValueError, KeyError, IndexError, TypeError, ImportError, RuntimeError, OSError):
            output["model_status"] = "local model unavailable or unsupported output rejected"
    print(json.dumps(output, indent=2, allow_nan=False))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, OSError, ImportError, RuntimeError) as e:
        sys.exit(f"Explanation unavailable: {e}")
