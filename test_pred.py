"""
test_pred.py — Full pipeline debug runner for DNA Chat

Edit QUESTION and VERBOSE below, then run:
  python test_pred.py

VERBOSE = False  →  shows SQL queries, results, and final response
VERBOSE = True   →  also shows system prompts and full message history sent to LLM
"""

import json
import sys
import time
from pathlib import Path

# Allow importing from scripts/
sys.path.insert(0, str(Path(__file__).parent / "scripts"))
import llm_interface

# ─── EDIT THESE ──────────────────────────────────────────────────────────────

QUESTION = "Am I sensitive to warfarin?"
VERBOSE  = True    # Set to True to see what the LLM sees (system prompts + messages)

# ─────────────────────────────────────────────────────────────────────────────

# ─── ANSI colors ─────────────────────────────────────────────────────────────
RESET  = "\033[0m"
BOLD   = "\033[1m"
DIM    = "\033[2m"
CYAN   = "\033[36m"
GREEN  = "\033[32m"
YELLOW = "\033[33m"
RED    = "\033[31m"
BLUE   = "\033[34m"
MAGENTA= "\033[35m"
WHITE_BG = "\033[47m\033[30m"

def h(color, text): return f"{color}{text}{RESET}"
def hr(char="─", width=70): print(h(DIM, char * width))
def section(title, char="═"):
    print()
    print(h(BOLD + MAGENTA, f" {char*3} {title} {char * (60 - len(title))}"))
    print()


def print_system_prompt(system_text, label, truncate=2000):
    """Print system prompt, optionally truncated."""
    print(h(YELLOW, f"  [{label} SYSTEM PROMPT]"))
    hr()
    text = system_text if len(system_text) <= truncate else system_text[:truncate] + f"\n  ... ({len(system_text) - truncate} chars truncated)"
    for line in text.splitlines():
        print(f"  {h(DIM, line)}")
    hr()
    print()


def print_messages(messages):
    """Print the message array sent to the LLM."""
    print(h(YELLOW, f"  [MESSAGES → LLM]  ({len(messages)} message(s))"))
    hr()
    for i, msg in enumerate(messages):
        role = msg["role"].upper()
        role_color = {"USER": CYAN, "ASSISTANT": GREEN, "TOOL": MAGENTA, "SYSTEM": YELLOW}.get(role, DIM)

        # Header
        print(h(role_color, f"  [{i}] {role}"), end="")

        # Tool call info
        if msg.get("tool_calls"):
            tc_names = [tc["function"]["name"] for tc in msg["tool_calls"]]
            print(h(DIM, f"  tool_calls: {tc_names}"), end="")
        if msg.get("tool_call_id"):
            print(h(DIM, f"  (tool_call_id: {msg['tool_call_id']})"), end="")
        print()

        # Content
        content = msg.get("content", "")
        if content:
            # Truncate long content (SQL results etc.)
            preview = content if len(content) <= 500 else content[:500] + f"\n      ... ({len(content)} chars total)"
            for line in preview.splitlines():
                print(f"      {h(DIM, line)}")

        # Show tool call arguments
        if msg.get("tool_calls"):
            for tc in msg["tool_calls"]:
                args_str = tc["function"].get("arguments", "")
                print(f"      {h(CYAN, 'SQL:')} {args_str}")
        print()
    hr()
    print()


# ─── Run ─────────────────────────────────────────────────────────────────────

question   = QUESTION
session_id = "test-debug"
sql_count  = 0
full_text  = ""
sources    = []
sql_queries = []
t_start    = time.time()

print()
hr("═")
print(h(BOLD, f"  DNA Chat — Pipeline Debug"))
hr("═")
print(f"  {h(CYAN, 'Question:')} {question}")
print(f"  {h(CYAN, 'Model:')}    {llm_interface.MODEL}")
print(f"  {h(CYAN, 'Ollama:')}   {llm_interface.OLLAMA_BASE_URL}")
print(f"  {h(CYAN, 'DB:')}       {llm_interface.DB_PATH}  ({'exists' if llm_interface.DB_PATH.exists() else 'MISSING'})")
print(f"  {h(CYAN, 'Verbose:')}  {VERBOSE}")
hr("═")
print()

for chunk in llm_interface.stream_answer(question, session_id, debug=VERBOSE):

    if chunk["type"] == "debug_llm_call":
        phase = chunk["phase"]
        turn  = chunk["turn"]
        if phase == "sql":
            section(f"PHASE 1: SQL GENERATION (turn {turn})")
        else:
            section(f"PHASE 2: ANSWER GENERATION")

        print_system_prompt(chunk["system"], f"{phase.upper()}")
        print_messages(chunk["messages"])

    elif chunk["type"] == "sql":
        sql_count += 1
        elapsed = time.time() - t_start
        print(h(YELLOW, f"[SQL #{sql_count}]") + h(DIM, f"  ({elapsed:.1f}s)"))
        hr()
        query = chunk["query"].strip()
        for line in query.splitlines():
            print(f"  {h(CYAN, line)}")
        hr()
        result = chunk["result"]
        if isinstance(result, list):
            if result:
                cols = list(result[0].keys())
                print(h(DIM, f"  → {len(result)} row(s)  |  columns: {', '.join(cols)}"))
                print()
                for i, row in enumerate(result):
                    print(h(DIM, f"  [{i+1}] ") + json.dumps(row, default=str, ensure_ascii=False))
            else:
                print(h(DIM, "  → 0 rows returned"))
        else:
            print(h(RED, f"  → {result}"))

        sql_queries.append({"query": query, "rows": len(result) if isinstance(result, list) else 0})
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

# ─── Summary ─────────────────────────────────────────────────────────────────

elapsed_total = time.time() - t_start
print()
print()
section("SUMMARY", "─")
print(f"  {h(CYAN, 'Question:')}    {question}")
print(f"  {h(CYAN, 'SQL queries:')} {sql_count}")
for i, sq in enumerate(sql_queries):
    print(f"    {h(DIM, f'#{i+1}:')} {sq['rows']} rows  ←  {sq['query'][:80]}...")
print(f"  {h(CYAN, 'Response:')}    {len(full_text)} chars")
print(f"  {h(CYAN, 'Time:')}        {elapsed_total:.1f}s")
if sources:
    print(f"  {h(CYAN, 'Sources:')}     {len(sources)} citation(s)")
    for s in sources:
        print(f"    {h(MAGENTA, s['rsid'])}  [{s['type']}]  {s.get('url', '')}")
hr("─")
print()
