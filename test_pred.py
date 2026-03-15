"""
test_pred.py — Debug runner for the DNA Chat pipeline

Edit QUESTION below, then run:
  python test_pred.py
"""

import json
import sys
import time
from pathlib import Path

# Allow importing from scripts/
sys.path.insert(0, str(Path(__file__).parent / "scripts"))
import llm_interface

# ─── EDIT THIS ────────────────────────────────────────────────────────────────

QUESTION = "Am I sensitive to warfarin?"

# ──────────────────────────────────────────────────────────────────────────────

# ─── ANSI colors ──────────────────────────────────────────────────────────────
RESET  = "\033[0m"
BOLD   = "\033[1m"
DIM    = "\033[2m"
CYAN   = "\033[36m"
GREEN  = "\033[32m"
YELLOW = "\033[33m"
RED    = "\033[31m"
BLUE   = "\033[34m"
MAGENTA= "\033[35m"

def h(color, text): return f"{color}{text}{RESET}"
def hr(char="─", width=70): print(h(DIM, char * width))

question = QUESTION

# ─── Run ──────────────────────────────────────────────────────────────────────

session_id = "test-debug"
sql_count  = 0
full_text  = ""
sources    = []
t_start    = time.time()

print()
hr("═")
print(h(BOLD, f"  DNA Chat — Debug Run"))
hr("═")
print(f"  {h(CYAN, 'Question:')} {question}")
print(f"  {h(CYAN, 'Model:')}    {llm_interface.MODEL}")
print(f"  {h(CYAN, 'Ollama:')}   {llm_interface.OLLAMA_BASE_URL}")
hr("═")
print()

for chunk in llm_interface.stream_answer(question, session_id):

    if chunk["type"] == "sql":
        sql_count += 1
        elapsed = time.time() - t_start
        print(h(YELLOW, f"[SQL #{sql_count}]") + h(DIM, f"  ({elapsed:.1f}s)"))
        hr()
        # Pretty-print query
        for line in chunk["query"].strip().splitlines():
            print(f"  {h(CYAN, line)}")
        hr()
        # Pretty-print result
        result = chunk["result"]
        if isinstance(result, list):
            if result:
                # Print column headers + rows
                cols = list(result[0].keys())
                print(h(DIM, f"  → {len(result)} row(s)  |  columns: {', '.join(cols)}"))
                print()
                for i, row in enumerate(result):
                    print(h(DIM, f"  [{i+1}] ") + json.dumps(row, default=str, ensure_ascii=False))
            else:
                print(h(DIM, "  → 0 rows returned"))
        else:
            # Error or raw string
            print(h(RED, f"  → {result}"))
        print()

    elif chunk["type"] == "text":
        if not full_text:
            elapsed = time.time() - t_start
            print(h(GREEN, "[RESPONSE]") + h(DIM, f"  ({elapsed:.1f}s)"))
            hr()
        full_text += chunk["text"]
        print(chunk["text"], end="", flush=True)

    elif chunk["type"] == "step":
        elapsed = time.time() - t_start
        print(h(BLUE, f"[STEP] {chunk['label']}") + h(DIM, f"  ({elapsed:.1f}s)"))

    elif chunk["type"] == "sources":
        sources = chunk["sources"]

    elif chunk["type"] == "error":
        print()
        print(h(RED, f"[ERROR] {chunk['message']}"))
        sys.exit(1)

# ─── Summary ──────────────────────────────────────────────────────────────────

elapsed_total = time.time() - t_start
print()
print()
hr("─")
print(h(BOLD, "  Summary"))
hr("─")
print(f"  {h(CYAN, 'SQL queries:')}  {sql_count}")
print(f"  {h(CYAN, 'Response:')}     {len(full_text)} chars")
print(f"  {h(CYAN, 'Time:')}         {elapsed_total:.1f}s")
if sources:
    print(f"  {h(CYAN, 'Sources:')}      {len(sources)} citation(s)")
    for s in sources:
        print(f"    {h(MAGENTA, s['rsid'])}  [{s['type']}]")
hr("─")
print()
