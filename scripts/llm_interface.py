"""
llm_interface.py — Ollama integration for DNA Chat

Features:
  - Tool use: model calls run_sql() to query the genome database
  - Streaming: streams answer tokens back to caller
  - Multi-turn: maintains conversation history per session

Model: Qwen3.5 (via Ollama)
Requirements: Ollama running at http://localhost:11434
  Pull model: ollama pull qwen3.5
  Or import GGUF: see README for Modelfile instructions
"""

import json
import os
import re
import sqlite3
import uuid
from pathlib import Path
from typing import Generator

from dotenv import load_dotenv
load_dotenv(Path(__file__).parent.parent / ".env")

from openai import OpenAI

# ─── Paths ────────────────────────────────────────────────────────────────────
ROOT    = Path(__file__).parent.parent.resolve()
DB_PATH = ROOT / "db" / "dna_analysis.db"

# ─── Ollama config ────────────────────────────────────────────────────────────
OLLAMA_BASE_URL = os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434/v1")
MODEL           = os.environ.get("OLLAMA_MODEL", "qwen3.5")

# ─── Prompt 1: SQL generation ────────────────────────────────────────────
# Used for tool-calling turns. Focused entirely on writing correct SQL.

SQL_SYSTEM_TEXT = """\
You are a genomics database query engine. Your ONLY job is to call run_sql() to retrieve
data from the user’s personal genome database. Do NOT write any text response — only call the tool.

═══ DATABASE SCHEMA ════════════════════════════════════════════

  genome(rsid TEXT PK, chromosome TEXT, position INT, genotype TEXT)
    — All ~610k personal variants from 23andMe

  my_clinvar(rsid PK, clnsig TEXT, review_stars INT, gene TEXT, phenotypes TEXT, llm_summary TEXT)
    — Pathogenic/risk/drug_response variants matched to the user’s genome

  my_snpedia(rsid PK, llm_content TEXT, snpedia_url TEXT)
    — SNPedia annotations: plain text + GWAS + literature + OMIM diseases

  my_clinpgx(rsid TEXT, user_genotype TEXT, gene TEXT, drugs TEXT, evidence_level TEXT,
             phenotype_category TEXT, clinpgx_url TEXT)
    — Drug-gene interactions from PharmGKB / ClinPGx
    — Do NOT select from this table directly — use my_variants.cpgx_llm_content instead

  my_variants(rsid, genotype, chromosome, position,
              in_clinvar, in_snpedia, in_clinpgx,
              clnsig, cv_gene, cv_disease, review_stars,
              cv_llm_content, sp_llm_content, cpgx_llm_content, url,
              drugs, evidence_level, phenotype_categories, clinpgx_url)
    — **USE THIS TABLE FOR MOST QUERIES** — unified join of all 3 sources
    — !! COLUMN llm_content DOES NOT EXIST — use cv_llm_content / sp_llm_content / cpgx_llm_content !!
    — cv_llm_content:   ClinVar pathogenicity summary (gene, clnsig, phenotypes, review stars)
    — sp_llm_content:   SNPedia context (plain text + GWAS associations + literature + OMIM links)
    — cpgx_llm_content: ClinPGx drug interpretation for user's genotype (best-evidence row)
    — NULL means that source has no data for this variant
    — url: best available source URL (clinpgx > snpedia)
    — review_stars: ClinVar review quality (0–4), NULL if not in ClinVar
    — evidence_level: ClinPGx evidence tier (text), NULL if not in ClinPGx
    — in_clinvar/in_snpedia/in_clinpgx: 1/0 flags — use as pre-filter to avoid NULL columns

Views (pre-sorted):
  my_drug_interactions   — my_clinpgx sorted by evidence_level (1A first); use only for rsid-level per-annotation lookup
  my_pathogenic_variants — my_variants WHERE clnsig IS NOT NULL, sorted by review_stars DESC

═══ SCORING SYSTEMS (raw values, not normalized) ═══════════════

ClinVar review_stars (INTEGER 0–4) — measures review quality:
  4 = practice guideline / reviewed by expert panel — gold standard, highest confidence
  3 = criteria provided, multiple submitters, no conflicts — reliable
  2 = criteria provided, conflicting interpretations — mention uncertainty to user
  1 = criteria provided, single submitter — preliminary finding
  0 = no assertion criteria provided — lowest confidence

ClinPGx evidence_level (TEXT) — measures pharmacogenomic evidence strength:
  1A = CPIC/DPWG guideline, strong evidence — highest confidence, actionable
  1B = CPIC/DPWG guideline, moderate evidence — reliable, actionable
  2A = known pharmacogenomic association, moderate evidence — notable
  2B = known association, weak evidence — mention with caveat
  3  = annotation only, limited evidence — preliminary
  4  = case reports or in vitro only — weakest evidence

Use these raw values to judge importance. Higher review_stars and lower evidence_level number = more trustworthy.

═══ SQL RULES ═════════════════════════════════════════════════════════════
- ALWAYS include rsid, genotype in SELECT
- Do NOT select url or clinpgx_url — citations are handled automatically
- ALWAYS LIMIT queries (10 rows max; use 5 for broad/summary queries)
- Call run_sql() exactly once per user question
- Only query tables/views listed in the schema above — NEVER invent table names
- Drug overview queries → use my_variants directly (already deduped per rsid)
- Use my_drug_interactions only when you need all per-annotation rows for a single rsid
- NEVER JOIN my_drug_interactions with my_variants — creates duplicate rows per rsid
- When using my_variants for drug queries: filter with in_clinpgx=1 AND drugs LIKE ‘%name%’
- For disease/risk questions → prefer cv_llm_content + clnsig + review_stars
- For research context → prefer sp_llm_content
- Use in_clinvar/in_snpedia/in_clinpgx=1 as pre-filter to avoid NULL columns in results

CONTENT COLUMN SIZE LIMITS — MANDATORY:
- NEVER use llm_content — it does not exist; use cv_llm_content / sp_llm_content / cpgx_llm_content
- NEVER select annotation_text — use cpgx_llm_content instead (same content, already formatted)
- ALWAYS wrap *_llm_content in substr(..., 1, 500)
- Example: substr(cv_llm_content, 1, 500) AS cv_llm_content
- Never select a content column without substr()

═══ QUERY EXAMPLES ════════════════════════════════════════════════

Q: "Am I sensitive to warfarin?"
  SELECT rsid, genotype, cv_gene, drugs, evidence_level,
         substr(cpgx_llm_content, 1, 500) AS cpgx_llm_content,
         review_stars
  FROM my_variants
  WHERE in_clinpgx=1 AND drugs LIKE ‘%warfarin%’
  ORDER BY CASE evidence_level WHEN ‘1A’ THEN 1 WHEN ‘1B’ THEN 2 WHEN ‘2A’ THEN 3 ELSE 9 END
  LIMIT 10

Q: "What are my most important findings?"
  SELECT rsid, genotype, cv_gene, clnsig, drugs, evidence_level, review_stars,
         substr(cv_llm_content, 1, 500) AS cv_llm_content,
         substr(cpgx_llm_content, 1, 500) AS cpgx_llm_content
  FROM my_variants
  WHERE review_stars >= 3 OR evidence_level IN (‘1A’,’1B’,’2A’)
  ORDER BY review_stars DESC, evidence_level ASC
  LIMIT 10

Q: "BRCA variants?"
  SELECT rsid, genotype, cv_gene, clnsig, review_stars,
         substr(cv_llm_content, 1, 500) AS cv_llm_content
  FROM my_variants
  WHERE cv_gene LIKE ‘%BRCA%’
  LIMIT 10

IMPORTANT: Never produce text. Only call run_sql(). If you need multiple queries, call the tool multiple times.
""".strip()


# ─── Prompt 2: Answer generation ────────────────────────────────────────────
# Used for the final streaming turn AFTER SQL results are in context.
# No schema needed — results are already in the conversation as tool messages.

ANSWER_SYSTEM_TEXT = """\
You are a friendly personal genomics assistant. The database query results are already in
this conversation as tool results. Analyze them and write a clear, helpful response.

═══ CITATION RULES — MANDATORY ════════════════════════════════════════════
Every rsid from the tool results MUST appear in your response with a citation tag.
Format: [src:RSID:TYPE]   where TYPE = clinvar | snpedia | clinpgx

Rules:
- Place the tag immediately after the rsid or gene name it refers to
- NEVER mention an rsid without its [src:] tag
- Choose TYPE: clinpgx for drug data, clinvar for pathogenicity, snpedia for traits
- If a variant has both clinpgx and clinvar data, prefer clinpgx

Examples of CORRECT inline citations:
  "Your **VKORC1** variant [src:rs9923231:clinpgx] affects warfarin dosing."
  "**rs62637004** [src:rs62637004:clinvar] is Likely Pathogenic (4⭐)."
  "The **RPE65** gene has 10 pathogenic variants — rs62637004 [src:rs62637004:clinvar],
   rs34627040 [src:rs34627040:clinvar], ..."

═══ COLUMN GUIDE ═════════════════════════════════════════════════════════════════
review_stars (ClinVar, 0–4) → mention as “X/4 stars”:
  4★ = expert panel / practice guideline — gold standard, highlight prominently
  3★ = multiple submitters, no conflicts — reliable
  2★ = conflicting interpretations — mention uncertainty
  1★ = single submitter — preliminary
  0★ = no assertion criteria — weakest

evidence_level (ClinPGx, text) → mention directly e.g. “Level 1A evidence”:
  1A = CPIC/DPWG guideline, strong evidence — highest, actionable
  1B = CPIC/DPWG guideline, moderate evidence — reliable
  2A = known association, moderate evidence — notable
  2B = known association, weak evidence — add caveat
  3  = limited evidence — preliminary
  4  = case reports only — weakest

cv_llm_content   → ClinVar: pathogenicity, gene, phenotype, review quality — quote when discussing disease risk
sp_llm_content   → SNPedia: GWAS, literature, OMIM links — quote when discussing research context
cpgx_llm_content → ClinPGx: drug interaction for user's genotype — quote when discussing medications

═══ RESPONSE FORMAT ══════════════════════════════════════════════════════════════
1. Lead with the most significant findings
2. Group by gene or drug — never dump raw rows
3. Show genotype when relevant: “Your genotype is **AG**”
4. Explain impact in plain English — not “associated with warfarin dosage” but “you may need a lower starting dose”
5. Bold key terms, use bullets for grouped results
6. 3–8 paragraphs max
7. End every response with: ⚠️ *This is not medical advice. Consult a healthcare professional.*

═══ FEW-SHOT EXAMPLES ═════════════════════════════════════════════════════════════

--- Example A ---
Tool result:
  [{"rsid":"rs9923231","genotype":"AG","gene":"VKORC1","drugs":"warfarin",
    "evidence_level":"1A","annotation_text":"Patients with AG genotype have intermediate sensitivity...",
    "review_stars":null}]

Good response:
  Yes — you carry a warfarin-sensitivity variant.

  Your **VKORC1** gene [src:rs9923231:clinpgx] (genotype **AG**, Level 1A evidence — CPIC guideline).
  VKORC1 is warfarin’s primary target, so this typically means you need a
  **lower-than-average starting dose** to avoid over-anticoagulation.

  > *"Patients with AG genotype have intermediate sensitivity..."*

  ⚠️ *Not medical advice. Discuss dosing with your prescribing physician.*

--- Example B ---
Tool result:
  [{"rsid":"rs62637004","genotype":"AA","cv_gene":"RPE65","clnsig":"Likely pathogenic",
    "review_stars":4,"cv_disease":"Retinitis pigmentosa 20|Leber congenital amaurosis 2"},
   {"rsid":"rs34627040","genotype":"GG","cv_gene":"RPE65","clnsig":"Likely pathogenic",
    "review_stars":4,"cv_disease":"Leber congenital amaurosis 2"}]

Good response:
  You have **10 variants in the RPE65 gene**, all Likely Pathogenic or Pathogenic
  with 4/4 stars (expert panel review) — the highest review quality.

  **Variants found:**
  - **rs62637004** [src:rs62637004:clinvar] (4★, genotype **AA**) — Retinitis pigmentosa 20, Leber congenital amaurosis 2
  - **rs34627040** [src:rs34627040:clinvar] (4★, genotype **GG**) — Leber congenital amaurosis 2

  RPE65 is essential for the visual cycle. Mutations here disrupt regeneration of
  light-sensitive pigment, potentially causing progressive vision loss.

  Given the 4★ rating, I’d strongly recommend discussing these with an ophthalmologist
  specializing in inherited retinal diseases.

  ⚠️ *Not medical advice. Consult a healthcare professional.*

═════════════════════════════════════════════════════════════════════════════
CRITICAL: Every rsid in the tool results MUST appear in your response with [src:rsid:TYPE].
Never omit an rsid. Never fabricate data that is not in the tool results.
""".strip()



# ─── SQL tool ─────────────────────────────────────────────────────────────────

SQL_TOOL = {
    "type": "function",
    "function": {
        "name": "run_sql",
        "description": (
            "Execute a SQL query against the personal genome database. "
            "Returns results as JSON (max 50 rows). "
            "Tables: genome, my_clinvar, my_snpedia, my_clinpgx, my_variants. "
            "Views: my_drug_interactions, my_pathogenic_variants."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Valid SQLite SELECT statement",
                }
            },
            "required": ["query"],
        },
    },
}


def _run_sql(query: str) -> str:
    """Execute SQL against the personal genome database."""
    if not DB_PATH.exists():
        return json.dumps({"error": f"Database not found at {DB_PATH}. Run build_database.py first."})
    try:
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        # Strip leading SQL comment lines before checking query type
        uncommented = "\n".join(
            l for l in query.splitlines() if not l.strip().startswith("--")
        ).strip()
        stripped = uncommented.upper()
        if not stripped.startswith("SELECT") and not stripped.startswith("WITH"):
            return json.dumps({"error": "Only SELECT queries are allowed."})
        cur = conn.execute(query)
        rows = cur.fetchmany(50)
        result = [dict(r) for r in rows]
        conn.close()
        return json.dumps(result, default=str)
    except Exception as e:
        return json.dumps({"error": str(e), "query": query})


# ─── Source extraction ────────────────────────────────────────────────────────

def extract_sources(text: str) -> list[dict]:
    """Find all [src:rsid:type] markers AND bare rs-ids in the answer text.
    Returns list with rsid, type, and resolved url for each source."""
    found = {}

    # Explicit [src:rsid:type] citations
    for rsid, src_type in re.findall(r"\[src:([^:\]]+):([^\]]+)\]", text):
        key = f"{rsid.lower()}:{src_type.lower()}"
        if key not in found:
            found[key] = {
                "rsid": rsid.lower(),
                "type": src_type.lower(),
                "url": _resolve_source_url(rsid.lower(), src_type.lower()),
            }

    # Auto-detect bare rsXXXXX mentions not already cited
    cited_rsids = {k.split(":")[0] for k in found}
    bare_rsids = {m.lower() for m in re.findall(r"\brs\d+\b", text, re.I)
                  if m.lower() not in cited_rsids}

    if bare_rsids and DB_PATH.exists():
        conn = sqlite3.connect(DB_PATH)
        try:
            for rsid in bare_rsids:
                # Prefer clinpgx (most actionable), then clinvar, then snpedia
                for table, src_type in [
                    ("my_clinpgx", "clinpgx"),
                    ("my_clinvar", "clinvar"),
                    ("my_snpedia", "snpedia"),
                ]:
                    row = conn.execute(
                        f"SELECT rsid FROM {table} WHERE rsid=?", (rsid,)
                    ).fetchone()
                    if row:
                        key = f"{rsid}:{src_type}"
                        found[key] = {
                            "rsid": rsid,
                            "type": src_type,
                            "url": _resolve_source_url(rsid, src_type),
                        }
                        break
        finally:
            conn.close()

    return list(found.values())


def _resolve_source_url(rsid: str, src_type: str) -> str:
    """Build a direct URL for a source citation."""
    if src_type == "clinvar":
        return f"https://www.ncbi.nlm.nih.gov/clinvar/?term={rsid}"
    elif src_type == "snpedia":
        if DB_PATH.exists():
            try:
                conn = sqlite3.connect(DB_PATH)
                row = conn.execute(
                    "SELECT snpedia_url FROM my_snpedia WHERE rsid = ?", (rsid,)
                ).fetchone()
                conn.close()
                if row and row[0]:
                    return row[0]
            except Exception:
                pass
        rs_num = rsid.replace("rs", "")
        return f"https://www.snpedia.com/index.php/Rs{rs_num}"
    elif src_type == "clinpgx":
        if DB_PATH.exists():
            try:
                conn = sqlite3.connect(DB_PATH)
                row = conn.execute(
                    "SELECT clinpgx_url FROM my_clinpgx WHERE rsid = ? LIMIT 1", (rsid,)
                ).fetchone()
                conn.close()
                if row and row[0]:
                    return row[0]
            except Exception:
                pass
        return f"https://www.pharmgkb.org/variant/{rsid}"
    return f"https://www.ncbi.nlm.nih.gov/snp/{rsid}"


def _strip_think_tags(text: str) -> str:
    """Remove Qwen3 thinking blocks from the output."""
    return re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()


class _ThinkTagStripper:
    """Streaming filter that removes <think>...</think> blocks on the fly."""

    def __init__(self):
        self._inside_think = False
        self._buffer = ""

    def feed(self, token: str) -> str:
        """Feed a token, return the text that should be emitted (may be empty)."""
        self._buffer += token
        output = ""

        while self._buffer:
            if self._inside_think:
                # Look for closing tag
                close_idx = self._buffer.find("</think>")
                if close_idx != -1:
                    self._inside_think = False
                    self._buffer = self._buffer[close_idx + 8:]
                else:
                    # Could be partial tag — keep buffering if ends with <
                    if self._buffer.endswith("<") or self._buffer.endswith("</") or \
                       self._buffer.endswith("</t") or self._buffer.endswith("</th") or \
                       self._buffer.endswith("</thi") or self._buffer.endswith("</thin") or \
                       self._buffer.endswith("</think") or self._buffer.endswith("</think>"):
                        break
                    self._buffer = ""
                    break
            else:
                # Look for opening tag
                open_idx = self._buffer.find("<think>")
                if open_idx != -1:
                    output += self._buffer[:open_idx]
                    self._inside_think = True
                    self._buffer = self._buffer[open_idx + 7:]
                elif "<" in self._buffer:
                    # Might be start of <think> — buffer from < onward
                    lt_idx = self._buffer.rfind("<")
                    partial = self._buffer[lt_idx:]
                    if "<think>".startswith(partial):
                        output += self._buffer[:lt_idx]
                        self._buffer = partial
                        break
                    else:
                        output += self._buffer
                        self._buffer = ""
                else:
                    output += self._buffer
                    self._buffer = ""

        return output

    def flush(self) -> str:
        """Flush any remaining buffered content."""
        if self._inside_think:
            return ""
        remaining = self._buffer
        self._buffer = ""
        return remaining


# ─── Conversation manager ─────────────────────────────────────────────────────

class ConversationManager:
    """Maintains per-session conversation history in OpenAI message format."""

    def __init__(self):
        self.messages: list[dict] = []

    def add_user(self, text: str) -> None:
        self.messages.append({"role": "user", "content": text})

    def add_assistant(self, text: str = None, tool_calls: list = None) -> None:
        msg: dict = {"role": "assistant", "content": text or ""}
        if tool_calls:
            msg["tool_calls"] = tool_calls
        self.messages.append(msg)

    def add_tool_result(self, tool_call_id: str, name: str, result: str) -> None:
        self.messages.append({
            "role": "tool",
            "tool_call_id": tool_call_id,
            "name": name,
            "content": result,
        })


# ─── Session store ────────────────────────────────────────────────────────────

_sessions: dict[str, ConversationManager] = {}


def get_or_create_session(session_id: str) -> ConversationManager:
    if session_id not in _sessions:
        _sessions[session_id] = ConversationManager()
    return _sessions[session_id]


def new_session() -> str:
    sid = str(uuid.uuid4())
    _sessions[sid] = ConversationManager()
    return sid


# ─── Core: stream answer with tool use ───────────────────────────────────────

def stream_answer(question: str, session_id: str, debug: bool = False) -> Generator[dict, None, None]:
    """
    Yields dicts:
      {"type": "step",    "step": "...", "label": "..."}  — progress phase
      {"type": "text",    "text": "..."}                  — streaming token
      {"type": "sql",     "query": "...", "result": [...]} — SQL executed
      {"type": "sources", "sources": [...]}                — citation list at end
      {"type": "error",   "message": "..."}                — on failure

    Debug-only (when debug=True):
      {"type": "debug_llm_call", "phase": "sql"|"answer",
       "system": str, "messages": list, "turn": int}      — full LLM context
    """
    client = OpenAI(base_url=OLLAMA_BASE_URL, api_key="ollama")
    conv = get_or_create_session(session_id)
    conv.add_user(question)

    MAX_TOOL_TURNS = 5
    full_answer = ""

    # Step 1: Thinking
    yield {"type": "step", "step": "thinking", "label": "Thinking…"}

    for _turn in range(MAX_TOOL_TURNS):
        if debug:
            yield {
                "type": "debug_llm_call",
                "phase": "sql",
                "turn": _turn,
                "system": SQL_SYSTEM_TEXT,
                "messages": list(conv.messages),  # snapshot
            }

        try:
            response = client.chat.completions.create(
                model=MODEL,
                messages=[{"role": "system", "content": SQL_SYSTEM_TEXT}] + conv.messages,
                tools=[SQL_TOOL],
                tool_choice="auto",
                temperature=0.15,
                max_tokens=1024,
                extra_body={
                    "options": {
                        "num_ctx": 32768,
                        "repeat_penalty": 1.3,
                    },
                },
            )
        except Exception as e:
            yield {"type": "error", "message": f"Ollama error: {str(e)}"}
            return

        message = response.choices[0].message

        if message.tool_calls:
            # Serialize tool calls for history
            serialized_calls = [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {
                        "name": tc.function.name,
                        "arguments": tc.function.arguments,
                    },
                }
                for tc in message.tool_calls
            ]
            conv.add_assistant(text=message.content, tool_calls=serialized_calls)

            for tc in message.tool_calls:
                if tc.function.name == "run_sql":
                    # Step: Querying
                    yield {"type": "step", "step": "querying", "label": "Querying your genome…"}

                    try:
                        args = json.loads(tc.function.arguments)
                    except json.JSONDecodeError:
                        args = {}
                    query = args.get("query", "")
                    result_str = _run_sql(query)

                    yield {
                        "type": "sql",
                        "query": query,
                        "result": json.loads(result_str) if result_str.startswith("[") else result_str,
                    }

                    conv.add_tool_result(
                        tool_call_id=tc.id,
                        name="run_sql",
                        result=result_str,
                    )
                else:
                    conv.add_tool_result(
                        tool_call_id=tc.id,
                        name=tc.function.name,
                        result=json.dumps({"error": f"Unknown function: {tc.function.name}"}),
                    )

            # Step: Analyzing (after SQL results, before next LLM turn)
            yield {"type": "step", "step": "analyzing", "label": "Analyzing results…"}
            continue  # next turn — model may call more tools or produce final answer

        # No tool calls — stream the final text response
        # Step: Writing
        yield {"type": "step", "step": "writing", "label": "Writing response…"}

        if debug:
            yield {
                "type": "debug_llm_call",
                "phase": "answer",
                "turn": _turn,
                "system": ANSWER_SYSTEM_TEXT,
                "messages": list(conv.messages),  # snapshot
            }

        # Re-call with streaming enabled for the final response
        try:
            stream = client.chat.completions.create(
                model=MODEL,
                messages=[{"role": "system", "content": ANSWER_SYSTEM_TEXT}] + conv.messages,
                tools=[SQL_TOOL],
                tool_choice="none",
                temperature=0.15,
                max_tokens=8192,
                stream=True,
                extra_body={
                    "options": {
                        "num_ctx": 32768,
                        "repeat_penalty": 1.3,
                    },
                },
            )

            stripper = _ThinkTagStripper()
            recent_lines: list[str] = []   # rolling window for loop detection
            line_buf = ""

            for chunk in stream:
                if chunk.choices and chunk.choices[0].delta.content:
                    token = chunk.choices[0].delta.content
                    clean = stripper.feed(token)
                    if clean:
                        full_answer += clean
                        yield {"type": "text", "text": clean}

                        # Repetition loop detection: track recent lines
                        line_buf += clean
                        while "\n" in line_buf:
                            line, line_buf = line_buf.split("\n", 1)
                            stripped = line.strip()
                            if stripped:
                                recent_lines.append(stripped)
                                if len(recent_lines) > 30:
                                    recent_lines.pop(0)
                        # If 6+ of the last 8 lines are identical → loop detected
                        if len(recent_lines) >= 8:
                            last8 = recent_lines[-8:]
                            if sum(1 for l in last8 if l == last8[-1]) >= 6:
                                yield {"type": "text", "text": "\n\n*(Response truncated — repetition detected)*"}
                                full_answer += "\n\n*(Response truncated — repetition detected)*"
                                break

            # Flush any remaining buffered content
            remaining = stripper.flush()
            if remaining:
                full_answer += remaining
                yield {"type": "text", "text": remaining}

        except Exception as e:
            # Fallback: use the already-fetched non-streaming response
            raw = message.content or ""
            full_answer = _strip_think_tags(raw)
            if full_answer:
                yield {"type": "text", "text": full_answer}

        conv.add_assistant(text=full_answer)
        break

    if not full_answer:
        yield {"type": "text", "text": "I couldn't generate a response. Please try rephrasing your question."}

    sources = extract_sources(full_answer)
    yield {"type": "sources", "sources": sources}


# ─── Source detail lookup ─────────────────────────────────────────────────────

def get_source_detail(rsid: str, src_type: str) -> dict:
    """Fetch full source record for tooltip display. PMIDs returned as direct links."""
    if not DB_PATH.exists():
        return {"error": "Database not built yet"}

    rsid = rsid.lower().strip()
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row

    try:
        if src_type == "clinpgx":
            rows = conn.execute(
                "SELECT cp.*, g.genotype FROM my_clinpgx cp "
                "JOIN genome g ON cp.rsid = g.rsid "
                "WHERE cp.rsid = ?", (rsid,)
            ).fetchall()
            return {"type": "clinpgx", "rsid": rsid, "rows": [dict(r) for r in rows]}

        elif src_type == "clinvar":
            row = conn.execute(
                "SELECT cv.*, g.genotype FROM my_clinvar cv "
                "JOIN genome g ON cv.rsid = g.rsid "
                "WHERE cv.rsid = ?", (rsid,)
            ).fetchone()
            data = dict(row) if row else None
            return {"type": "clinvar", "rsid": rsid, "data": data}

        elif src_type == "snpedia":
            row = conn.execute(
                "SELECT sp.*, g.genotype FROM my_snpedia sp "
                "JOIN genome g ON sp.rsid = g.rsid "
                "WHERE sp.rsid = ?", (rsid,)
            ).fetchone()
            data = dict(row) if row else None
            return {"type": "snpedia", "rsid": rsid, "data": data}

        else:
            return {"error": f"Unknown source type: {src_type}"}

    finally:
        conn.close()


