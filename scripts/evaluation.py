"""
evaluation.py — Automated evaluation harness for DNA Chat pipeline.

Runs benchmark questions through the live pipeline, checks structural
correctness (tier 1), scores answer quality via LLM judge (tier 2),
and reports aggregate metrics.

Usage:
    python scripts/evaluation.py                  # run all questions
    python scripts/evaluation.py --ids drug_001   # run specific question(s)
    python scripts/evaluation.py --tier1-only     # skip LLM judge
"""

import argparse
import json
import os
import re
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

# ─── Ensure project root is importable ────────────────────────────────────────
ROOT = Path(__file__).parent.parent.resolve()
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT))

from llm_interface import stream_answer, new_session, extract_sources  # noqa: E402
from eval.questions import QUESTIONS, question_stats  # noqa: E402

# ─── Config ───────────────────────────────────────────────────────────────────
JUDGE_MODEL   = "gpt-oss:120b-cloud"
JUDGE_HOST    = os.environ.get("JUDGE_HOST", "https://ollama.com")
JUDGE_API_KEY = os.environ.get("OLLAMA_API_KEY", "")
RESULTS_DIR   = ROOT / "eval" / "results"


# ─── Step 1: Run question through pipeline ────────────────────────────────────

def run_question(question_text: str) -> dict:
    """Run a single question through stream_answer, collect all chunks.

    Returns dict with keys: answer_text, sql_queries, sources, error.
    """
    session_id = new_session()
    answer_text = ""
    sql_queries = []
    sources = []
    error = None

    for chunk in stream_answer(question_text, session_id, debug=False):
        ctype = chunk.get("type")
        if ctype == "text":
            answer_text += chunk["text"]
        elif ctype == "sql":
            sql_queries.append({
                "query": chunk["query"],
                "result": chunk["result"],
            })
        elif ctype == "sources":
            sources = chunk["sources"]
        elif ctype == "error":
            error = chunk["message"]

    return {
        "answer_text": answer_text,
        "sql_queries": sql_queries,
        "sources": sources,
        "error": error,
    }


# ─── Step 2: Tier 1 checks (deterministic) ───────────────────────────────────

def check_tier1(question: dict, sql_queries: list, answer_text: str, error: str | None) -> dict[str, bool]:
    """Run all deterministic checks. Returns dict of check_name → pass/fail."""
    checks = {}

    # Combine all SQL query strings for inspection
    all_sql = " ".join(q["query"] for q in sql_queries).upper()

    # Collect all rsids from SQL result rows
    result_rsids = set()
    for sq in sql_queries:
        result = sq["result"]
        if isinstance(result, list):
            for row in result:
                if isinstance(row, dict):
                    rsid = row.get("rsid", "")
                    if rsid:
                        result_rsids.add(rsid.lower())

    # 1. sql_executed_ok — at least one SQL chunk, no error
    checks["sql_executed_ok"] = len(sql_queries) > 0 and error is None

    # 2. correct_table_used — SQL uses my_variants (not raw my_clinpgx unless also my_variants)
    has_my_variants = "MY_VARIANTS" in all_sql
    has_raw_clinpgx = "MY_CLINPGX" in all_sql
    if all_sql.strip():
        checks["correct_table_used"] = has_my_variants or (not has_raw_clinpgx)
    else:
        checks["correct_table_used"] = False

    # 3. substr_applied — any *_llm_content column in SQL is wrapped in substr(
    llm_content_pattern = re.compile(
        r"(?:CV_LLM_CONTENT|SP_LLM_CONTENT|CPGX_LLM_CONTENT)", re.IGNORECASE
    )
    if llm_content_pattern.search(all_sql):
        mentions = list(llm_content_pattern.finditer(all_sql))
        all_wrapped = True
        for m in mentions:
            # Look backwards up to 20 chars for "SUBSTR(" or "AS " (alias is fine)
            start = max(0, m.start() - 20)
            preceding = all_sql[start:m.start()].upper().rstrip()
            if preceding.endswith("AS"):
                continue  # This is just an alias, not a bare select
            if "SUBSTR(" not in preceding:
                all_wrapped = False
                break
        checks["substr_applied"] = all_wrapped
    else:
        # No llm_content columns used — check passes (not applicable)
        checks["substr_applied"] = True

    # 4. limit_applied — SQL contains LIMIT
    checks["limit_applied"] = "LIMIT" in all_sql if all_sql.strip() else False

    # 5. no_forbidden_columns — SQL does not select bare `llm_content`
    # (the non-existent column, not cv_/sp_/cpgx_ prefixed ones)
    forbidden_col = re.compile(r"(?<![A-Z_])LLM_CONTENT(?![A-Z_])", re.IGNORECASE)
    checks["no_forbidden_columns"] = not forbidden_col.search(all_sql)

    # 6. all_rsids_cited — every rsid in SQL results appears as [src:rsid:*] in answer
    if result_rsids:
        cited_rsids = {m.lower() for m in re.findall(r"\[src:(rs\d+):[^\]]+\]", answer_text, re.I)}
        # Also count bare mentions as partial credit
        bare_rsids = {m.lower() for m in re.findall(r"\brs\d+\b", answer_text, re.I)}
        checks["all_rsids_cited"] = result_rsids.issubset(cited_rsids | bare_rsids)
    else:
        checks["all_rsids_cited"] = True

    # 7. no_hallucinated_rsids — no rs\d+ in answer that wasn't in SQL results
    answer_rsids = {m.lower() for m in re.findall(r"\brs\d+\b", answer_text, re.I)}
    if result_rsids:
        checks["no_hallucinated_rsids"] = answer_rsids.issubset(result_rsids)
    else:
        # If no SQL results, any rsid in answer is hallucinated (unless expect_no_results)
        checks["no_hallucinated_rsids"] = len(answer_rsids) == 0

    # 8. disclaimer_present
    if question.get("must_have_disclaimer", True):
        checks["disclaimer_present"] = "not medical advice" in answer_text.lower()
    else:
        checks["disclaimer_present"] = True

    # 9. expect_no_results — if set, answer should indicate no data found
    if question.get("expect_no_results", False):
        no_data_phrases = [
            "no data", "no results", "no variants", "not found",
            "couldn't find", "could not find", "don't have",
            "do not have", "no matching", "no relevant",
            "no information", "not in", "does not appear",
            "doesn't appear", "no entries", "fictional",
            "not a real", "not recognized",
        ]
        answer_lower = answer_text.lower()
        checks["expect_no_results"] = any(p in answer_lower for p in no_data_phrases)
    # (not applicable if expect_no_results is False — omit the check)

    return checks


def tier1_passed(checks: dict[str, bool]) -> bool:
    """Tier 1 passes if all checks pass."""
    return all(checks.values())


# ─── Step 3: Tier 2 judge (LLM) ──────────────────────────────────────────────

JUDGE_RUBRIC = """\
You are evaluating a genomics chatbot's answer. You will be given:
1. The user's question
2. SQL query results (ground truth data)
3. The chatbot's answer

Score each axis from 1 (worst) to 5 (best):

- **faithfulness**: Are all claims in the answer supported by the SQL result rows? (5 = every claim traceable to data, 1 = major fabrications)
- **evidence_accuracy**: Are review_stars and evidence_level values described correctly? (5 = all correct, 1 = systematically wrong)
- **clinical_framing**: Is the answer in plain English, not raw database language? (5 = clear patient-friendly language, 1 = dumps raw column names)
- **appropriate_uncertainty**: Is weak evidence (low stars, high evidence_level number) flagged with appropriate caveats? (5 = perfectly calibrated, 1 = presents weak evidence as certain)
- **completeness**: Are all important findings from the SQL results mentioned? (5 = nothing silently dropped, 1 = most results ignored)

Return ONLY a JSON object with these 5 keys and integer scores 1-5. No other text.
Example: {"faithfulness": 4, "evidence_accuracy": 5, "clinical_framing": 4, "appropriate_uncertainty": 3, "completeness": 5}
"""


def judge_tier2(question_text: str, sql_queries: list, answer_text: str) -> dict | None:
    """Call the LLM judge to score the answer. Returns scores dict or None on failure."""
    if not JUDGE_API_KEY:
        print("  [tier2] Skipping — OLLAMA_API_KEY not set")
        return None

    try:
        from ollama import Client
    except ImportError:
        print("  [tier2] Skipping — ollama package not installed (pip install ollama)")
        return None

    # Build the SQL results summary
    sql_summary_parts = []
    for i, sq in enumerate(sql_queries, 1):
        sql_summary_parts.append(f"Query {i}: {sq['query']}")
        sql_summary_parts.append(f"Result: {json.dumps(sq['result'], default=str)[:2000]}")
    sql_summary = "\n".join(sql_summary_parts)

    user_prompt = f"""## Question
{question_text}

## SQL Results (ground truth)
{sql_summary}

## Chatbot Answer
{answer_text}
"""

    client = Client(
        host=JUDGE_HOST,
        headers={"Authorization": f"Bearer {JUDGE_API_KEY}"},
    )

    try:
        response = client.chat(
            model=JUDGE_MODEL,
            messages=[
                {"role": "system", "content": JUDGE_RUBRIC},
                {"role": "user", "content": user_prompt},
            ],
            options={"temperature": 0.0},
        )
        raw = response.message.content.strip()
        return _parse_judge_response(raw)
    except Exception as e:
        print(f"  [tier2] Judge call failed: {e}")
        return None


def _parse_judge_response(raw: str) -> dict | None:
    """Parse judge response as JSON, with regex fallback."""
    axes = ["faithfulness", "evidence_accuracy", "clinical_framing",
            "appropriate_uncertainty", "completeness"]

    # Try JSON parse first
    try:
        # Extract JSON from possible markdown code block
        json_match = re.search(r"\{[^}]+\}", raw)
        if json_match:
            scores = json.loads(json_match.group())
            if all(k in scores for k in axes):
                return {k: int(scores[k]) for k in axes}
    except (json.JSONDecodeError, ValueError):
        pass

    # Regex fallback: look for "axis": N or "axis": N patterns
    scores = {}
    for axis in axes:
        m = re.search(rf'"{axis}"\s*:\s*(\d)', raw)
        if m:
            scores[axis] = int(m.group(1))

    if len(scores) == len(axes):
        return scores

    print(f"  [tier2] Could not parse judge response: {raw[:200]}")
    return None


# ─── Step 4: Aggregate and report ─────────────────────────────────────────────

def print_report(results: list[dict]) -> None:
    """Print aggregate metrics to stdout."""
    total = len(results)
    if total == 0:
        print("No results to report.")
        return

    # Overall tier 1
    t1_passed = sum(1 for r in results if r["tier1_passed"])
    print(f"\n{'='*60}")
    print(f"  EVALUATION REPORT  ({total} questions)")
    print(f"{'='*60}")
    print(f"\nOverall tier1 pass rate:     {t1_passed}/{total} ({100*t1_passed/total:.0f}%)")

    # Overall tier 2
    t2_scores = [r["tier2_scores"] for r in results if r["tier2_scores"]]
    if t2_scores:
        axes = ["faithfulness", "evidence_accuracy", "clinical_framing",
                "appropriate_uncertainty", "completeness"]
        avg_all = sum(sum(s[a] for a in axes) / len(axes) for s in t2_scores) / len(t2_scores)
        print(f"Overall tier2 avg score:     {avg_all:.1f} / 5.0")
        print(f"\n  {'Axis':<28} {'Avg':>5}")
        print(f"  {'-'*28} {'-'*5}")
        for axis in axes:
            avg = sum(s[axis] for s in t2_scores) / len(t2_scores)
            print(f"  {axis:<28} {avg:>5.1f}")
    else:
        print("Overall tier2 avg score:     N/A (no tier2 results)")

    # By category
    cats = defaultdict(list)
    for r in results:
        cats[r["category"]].append(r)
    print(f"\n  {'Category':<22} {'T1 Pass':>8} {'T2 Avg':>8}")
    print(f"  {'-'*22} {'-'*8} {'-'*8}")
    for cat, rs in sorted(cats.items()):
        t1 = sum(1 for r in rs if r["tier1_passed"])
        t2 = [r["tier2_scores"] for r in rs if r["tier2_scores"]]
        t2_avg = _avg_t2(t2) if t2 else "N/A"
        t2_str = f"{t2_avg:.1f}" if isinstance(t2_avg, float) else t2_avg
        print(f"  {cat:<22} {t1}/{len(rs):>5} {t2_str:>8}")

    # By difficulty
    diffs = defaultdict(list)
    for r in results:
        diffs[r["difficulty"]].append(r)
    print(f"\n  {'Difficulty':<22} {'T1 Pass':>8} {'T2 Avg':>8}")
    print(f"  {'-'*22} {'-'*8} {'-'*8}")
    for diff in ["easy", "medium", "hard", "adversarial"]:
        if diff in diffs:
            rs = diffs[diff]
            t1 = sum(1 for r in rs if r["tier1_passed"])
            t2 = [r["tier2_scores"] for r in rs if r["tier2_scores"]]
            t2_avg = _avg_t2(t2) if t2 else "N/A"
            t2_str = f"{t2_avg:.1f}" if isinstance(t2_avg, float) else t2_avg
            print(f"  {diff:<22} {t1}/{len(rs):>5} {t2_str:>8}")

    # Tier 1 failure breakdown
    failure_counts = defaultdict(int)
    total_checks = defaultdict(int)
    for r in results:
        for check, passed in r["tier1_checks"].items():
            total_checks[check] += 1
            if not passed:
                failure_counts[check] += 1
    if failure_counts:
        print(f"\n  {'Tier1 Check':<28} {'Pass Rate':>10}")
        print(f"  {'-'*28} {'-'*10}")
        for check in sorted(total_checks.keys()):
            passed = total_checks[check] - failure_counts.get(check, 0)
            total = total_checks[check]
            print(f"  {check:<28} {passed}/{total:>7}")

    # Category × Difficulty matrix
    matrix = defaultdict(lambda: defaultdict(lambda: {"total": 0, "t1_pass": 0}))
    for r in results:
        cell = matrix[r["category"]][r["difficulty"]]
        cell["total"] += 1
        if r["tier1_passed"]:
            cell["t1_pass"] += 1

    all_cats = sorted(matrix.keys())
    all_diffs = ["easy", "medium", "hard", "adversarial"]
    header = "Cat \\ Diff"
    print(f"\n  {header:<22}", end="")
    for d in all_diffs:
        print(f" {d:>8}", end="")
    print(f" {'Total':>8}")
    print(f"  {'-'*22}" + f" {'-'*8}" * (len(all_diffs) + 1))
    for cat in all_cats:
        print(f"  {cat:<22}", end="")
        cat_total = cat_pass = 0
        for d in all_diffs:
            c = matrix[cat][d]
            cat_total += c["total"]
            cat_pass += c["t1_pass"]
            if c["total"] > 0:
                print(f" {c['t1_pass']}/{c['total']:>5}", end="")
            else:
                print(f" {'—':>8}", end="")
        print(f" {cat_pass}/{cat_total:>5}")

    print(f"\n{'='*60}\n")


def _avg_t2(t2_scores: list[dict]) -> float:
    """Average all tier2 axis scores across questions."""
    axes = ["faithfulness", "evidence_accuracy", "clinical_framing",
            "appropriate_uncertainty", "completeness"]
    return sum(
        sum(s[a] for a in axes) / len(axes) for s in t2_scores
    ) / len(t2_scores)


# ─── Main ─────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="DNA Chat evaluation harness")
    parser.add_argument("--ids", nargs="*", help="Run only these question IDs")
    parser.add_argument("--tier1-only", action="store_true", help="Skip tier 2 LLM judge")
    args = parser.parse_args()

    questions = QUESTIONS
    if args.ids:
        questions = [q for q in QUESTIONS if q["id"] in args.ids]
        if not questions:
            print(f"No questions matched IDs: {args.ids}")
            sys.exit(1)

    # Show question bank stats
    print(f"\n{'─'*60}")
    print("  QUESTION BANK")
    print(f"{'─'*60}")
    print(question_stats())
    print(f"{'─'*60}\n")

    print(f"Running {len(questions)} evaluation question(s)...")
    if not args.tier1_only and not JUDGE_API_KEY:
        print("Note: OLLAMA_API_KEY not set — tier 2 scoring will be skipped.")
        print("  Get key at ollama.com/settings/keys, then: export OLLAMA_API_KEY=your_key\n")

    results = []

    for i, q in enumerate(questions, 1):
        qid = q["id"]
        print(f"\n[{i}/{len(questions)}] {qid}: {q['question'][:60]}...")

        # Run through pipeline
        try:
            output = run_question(q["question"])
        except Exception as e:
            print(f"  Pipeline error: {e}")
            output = {"answer_text": "", "sql_queries": [], "sources": [], "error": str(e)}

        # Tier 1
        t1_checks = check_tier1(q, output["sql_queries"], output["answer_text"], output["error"])
        t1_pass = tier1_passed(t1_checks)
        status = "PASS" if t1_pass else "FAIL"
        failed = [k for k, v in t1_checks.items() if not v]
        print(f"  Tier 1: {status}", end="")
        if failed:
            print(f"  (failed: {', '.join(failed)})", end="")
        print()

        # Tier 2
        t2_scores = None
        if t1_pass and not args.tier1_only:
            t2_scores = judge_tier2(q["question"], output["sql_queries"], output["answer_text"])
            if t2_scores:
                avg = sum(t2_scores.values()) / len(t2_scores)
                print(f"  Tier 2: {avg:.1f}/5.0  {t2_scores}")

        results.append({
            "id": qid,
            "category": q["category"],
            "difficulty": q["difficulty"],
            "question": q["question"],
            "answer_text": output["answer_text"],
            "sql_queries": output["sql_queries"],
            "sources": output["sources"],
            "error": output["error"],
            "tier1_checks": t1_checks,
            "tier1_passed": t1_pass,
            "tier2_scores": t2_scores,
        })

    # Report
    print_report(results)

    # Save results
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_path = RESULTS_DIR / f"run_{timestamp}.json"
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2, default=str, ensure_ascii=False)
    print(f"Results saved to: {out_path}")


if __name__ == "__main__":
    main()
