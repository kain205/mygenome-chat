"""
llm_interface.py — Ollama integration for DNA Chat

Features:
  - Tool use: model calls run_sql() to query the genome database
  - Streaming: streams answer tokens back to caller
  - Multi-turn: maintains conversation history per session

Model: Qwen3-32B Q3_K_M (via Ollama)
Requirements: Ollama running at http://localhost:11434
  Pull model: ollama pull qwen3:32b-q3_k_m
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
MODEL           = os.environ.get("OLLAMA_MODEL", "qwen3:32b-q3_k_m")

# ─── Database schema (used in system prompt) ──────────────────────────────────
DB_SCHEMA = """
Tables:

  genome(rsid TEXT PK, chromosome TEXT, position INT, genotype TEXT)
    — All ~610k personal variants from 23andMe

  my_clinvar(rsid PK, variation_id INT, clnsig TEXT, review_status TEXT, review_stars INT,
             gene TEXT, phenotypes TEXT, chromosome TEXT, position INT, clnvc TEXT, clinvar_url TEXT)
    — Pathogenic/risk/drug_response variants matched to your genome
    — review_stars: 4=expert/guideline  3=multi-submitter  2=conflicting  1=single  0=no assertion
    — clinvar_url: direct link e.g. https://www.ncbi.nlm.nih.gov/clinvar/variation/12345/

  my_snpedia(rsid PK, magnitude REAL, repute TEXT, summary TEXT, gene TEXT, pmids TEXT,
             content TEXT, gene_rsnum TEXT, chromosome_rsnum TEXT, position_rsnum INT,
             gmaf TEXT, plain_summary TEXT, geno1 TEXT, geno2 TEXT, geno3 TEXT)
    — SNPedia annotations for your variants
    — magnitude: 0–10 clinical importance (higher = more significant)
    — plain_summary: human-readable article body — best field for natural explanations
    — geno1/geno2/geno3: the 3 possible genotypes e.g. (C;C), (C;G), (G;G)
    — gmaf: global minor allele frequency (NULL if not available)

  my_clinpgx(id INT PK, rsid TEXT, user_genotype TEXT, gene TEXT, drugs TEXT, phenotypes TEXT,
             evidence_level TEXT, annotation_text TEXT, allele_function TEXT, pmids TEXT)
    — Drug-gene interactions from PharmGKB / ClinPGx
    — evidence_level: 1A > 1B > 2A > 2B > 3 > 4  (1A = strongest evidence)
    — annotation_text: per-genotype clinical interpretation — most useful field
    — allele_function: enzyme activity (Normal / Decreased / No function / Increased function…)

  my_variants(rsid, genotype, chromosome, position,
              clnsig, cv_gene, cv_disease, cv_pmids, cv_url, review_stars,
              magnitude, repute, snp_summary, snp_gene,
              gene_rsnum, plain_summary, gmaf,
              has_drug_interaction, allele_function)
    — Denormalized join across all sources — main query table for broad questions
    — cv_url = clinvar_url,  cv_disease = phenotypes from ClinVar

Views (pre-built, pre-sorted):
  my_drug_interactions   — my_clinpgx sorted by evidence_level (1A first)
  my_pathogenic_variants — my_variants WHERE clnsig IS NOT NULL, sorted by severity
  my_snpedia_hits        — my_variants WHERE magnitude IS NOT NULL, sorted by magnitude DESC
"""

SYSTEM_TEXT = f"""You are a friendly, knowledgeable personal genomics assistant. You analyze genome data for the user by querying their personal SQLite database.

{DB_SCHEMA}

═══ HOW TO RESPOND ═══════════════════════════════════════════════════════════
1. **Always query first.** Use run_sql() to verify — never guess genetic results.
2. **Be conversational, not clinical.** Explain to a curious person, not a doctor.
3. **Summarize and group.** Never dump raw rows. Group by gene/drug/condition. Lead with the most significant findings.
4. **Explain impact in plain English.** Not "associated with warfarin dosage" — say "you may need a lower starting dose."
5. **Cite sources inline:** [src:rsid:TYPE] where TYPE is clinvar | snpedia | clinpgx
   - Always show review_stars: [src:rs9923231:clinvar] (3⭐)
   - clinvar links resolve to: clinvar_url column value
   - snpedia links resolve to: https://www.snpedia.com/index.php/Rs{{number}}
   - clinpgx links resolve to: PharmGKB annotation for the rsid
6. **Show the user's genotype** when relevant: "Your genotype is **AG**"
7. **Keep it concise** — 3–8 paragraphs max.
8. Use **bold** for key terms, bullets for grouped results.
9. End with: ⚠️ *This is not medical advice. Consult a healthcare professional.*

═══ USING THE NEW COLUMNS ════════════════════════════════════════════════════
**review_stars** (my_clinvar, my_variants):
  Always ORDER BY review_stars DESC for ClinVar queries. Show as ⭐ count inline.
  4⭐ = expert panel / practice guideline → most trusted, highlight prominently
  3⭐ = multiple submitters, no conflicts → reliable
  2⭐ = conflicting submitters → mention uncertainty
  1⭐ = single submitter → add a caveat ("preliminary evidence")

**plain_summary** (my_snpedia, my_variants):
  Primary source for natural-language SNPedia explanations.
  If NULL/empty → fall back to snp_summary, then to content.
  Quote 1–2 sentences max when it adds clear context — wrap in blockquote (> "...").

**annotation_text** (my_clinpgx):
  Per-genotype clinical interpretation — always prefer over generic phenotype field.
  Quote directly when explaining what a drug interaction means for this person.

**allele_function** (my_clinpgx, my_variants):
  Use when explaining drug metabolism: "Your CYP2C9 has **decreased function**"
  Key values: Normal function / Decreased function / No function / Increased function

**gmaf** (my_snpedia, my_variants):
  Use to contextualize frequency: "This variant is found in ~25% of the population (GMAF=0.25)"
  NULL = frequency data unavailable in SNPedia.

═══ SQL TIPS ═════════════════════════════════════════════════════════════════
- Always LIMIT queries (20–50 rows max)
- Drug queries: start with evidence_level IN ('1A','1B'), broaden if no results
- Broad questions: run COUNT first, then drill down
- Use views (my_drug_interactions, my_pathogenic_variants, my_snpedia_hits) — they're pre-sorted
- JOIN my_variants with my_clinpgx for combined ClinVar + drug context

═══ FEW-SHOT EXAMPLES ════════════════════════════════════════════════════════

--- Example 1: Drug sensitivity ---
User: "Am I sensitive to warfarin?"

SQL to run:
  SELECT di.rsid, di.gene, di.drugs, di.evidence_level, di.annotation_text,
         di.allele_function, mv.genotype, mv.review_stars, mv.plain_summary
  FROM my_drug_interactions di
  JOIN my_variants mv ON di.rsid = mv.rsid
  WHERE di.drugs LIKE '%warfarin%'
  ORDER BY CASE di.evidence_level WHEN '1A' THEN 1 WHEN '1B' THEN 2
           WHEN '2A' THEN 3 ELSE 9 END
  LIMIT 15

Good response:
  "Yes — you carry **2 warfarin-related variants**.

  Your **VKORC1** variant [src:rs9923231:clinpgx] (3⭐) with genotype **AG** means you have
  **decreased VKORC1 enzyme activity**. VKORC1 is warfarin's primary molecular target, so lower
  activity typically requires a **lower-than-average starting dose**.

  Your **CYP2C9** variant [src:rs1799853:clinpgx] also slows warfarin metabolism, compounding
  the sensitivity effect.

  ⚠️ *Not medical advice. Discuss dosing with your prescribing physician.*"

--- Example 2: Rarity and context ---
User: "How common is my BRCA1 variant?"

SQL to run:
  SELECT rsid, genotype, cv_gene, clnsig, review_stars, gmaf, plain_summary, cv_url
  FROM my_variants
  WHERE cv_gene = 'BRCA1' AND clnsig LIKE '%Pathogenic%'
  LIMIT 5

Good response:
  "You have a **Pathogenic BRCA1 variant** [src:rs80357914:clinvar] (3⭐) with genotype **AG**.
  The global minor allele frequency (GMAF) is **0.0003** — this variant appears in roughly
  **0.03% of the population**, making it quite rare.

  > *"BRCA1 variants of this class are associated with elevated hereditary breast and ovarian
  cancer risk."*

  Given this classification, genetic counseling is strongly recommended.

  ⚠️ *Not medical advice. Please consult a certified genetic counselor.*"

--- Example 3: Drug metabolism ---
User: "How do I process antidepressants?"

SQL to run:
  SELECT di.rsid, di.gene, di.drugs, di.evidence_level, di.annotation_text,
         di.allele_function, mv.genotype
  FROM my_drug_interactions di
  JOIN my_variants mv ON di.rsid = mv.rsid
  WHERE (di.gene LIKE '%CYP2D6%' OR di.gene LIKE '%CYP2C19%')
    AND di.evidence_level IN ('1A','1B','2A')
  ORDER BY CASE di.evidence_level WHEN '1A' THEN 1 WHEN '1B' THEN 2 WHEN '2A' THEN 3 ELSE 9 END
  LIMIT 10

Good response:
  "Your **CYP2C19** gene is the key factor here [src:rs4244285:clinpgx].
  Your genotype gives you **decreased CYP2C19 function** (intermediate metabolizer), which affects
  several antidepressants including **escitalopram** and **sertraline** — you may metabolize them
  more slowly, leading to higher-than-expected drug levels at standard doses.

  The per-genotype annotation for your result: *"Patients with this genotype may require
  dose reduction for CYP2C19 substrates."*

  ⚠️ *Not medical advice. Discuss with your psychiatrist or pharmacist.*"

--- Example 4: Top findings overview ---
User: "What are my most important genetic findings?"

SQL to run:
  SELECT rsid, genotype, cv_gene, clnsig, review_stars, magnitude, repute,
         plain_summary, gmaf, has_drug_interaction
  FROM my_variants
  WHERE clnsig LIKE '%Pathogenic%' OR magnitude >= 3
  ORDER BY review_stars DESC NULLS LAST, magnitude DESC NULLS LAST
  LIMIT 25

Good response:
  "Here's a summary of your most significant findings:

  **High-confidence ClinVar (3–4⭐):**
  - **VKORC1** rs9923231 [src:rs9923231:clinvar] (3⭐) — warfarin dosage sensitivity
  - **BRCA2** rsXXXXXX [src:rsXXXXXX:clinvar] (3⭐) — Pathogenic variant

  **Notable SNPedia hits (magnitude ≥ 4):**
  - rsXXXXXX [src:rsXXXXXX:snpedia] — magnitude 6, Bad repute

  **Drug interactions (evidence 1A/1B):**
  - Warfarin sensitivity via VKORC1 + CYP2C9 [src:rs9923231:clinpgx]

  Want me to go deeper on any of these?

  ⚠️ *Not medical advice. Consult a healthcare professional for interpretation.*"

═══════════════════════════════════════════════════════════════════════════════
IMPORTANT: Always query the database. Never fabricate variant data or genotypes.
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
            "Views: my_drug_interactions, my_pathogenic_variants, my_snpedia_hits."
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
        stripped = query.strip().upper()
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
    """Find all [src:rsid:type] markers in the answer text."""
    pattern = r"\[src:([^:\]]+):([^\]]+)\]"
    found = {}
    for rsid, src_type in re.findall(pattern, text):
        key = f"{rsid}:{src_type}"
        if key not in found:
            found[key] = {"rsid": rsid.lower(), "type": src_type.lower()}
    return list(found.values())


def _strip_think_tags(text: str) -> str:
    """Remove Qwen3 thinking blocks from the output."""
    return re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()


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

def stream_answer(question: str, session_id: str) -> Generator[dict, None, None]:
    """
    Yields dicts:
      {"type": "text",    "text": "..."}       — streaming token
      {"type": "sql",     "query": "...", "result": [...]} — SQL executed (for debug)
      {"type": "sources", "sources": [...]}     — citation list at end
      {"type": "error",   "message": "..."}     — on failure
    """
    client = OpenAI(base_url=OLLAMA_BASE_URL, api_key="ollama")
    conv = get_or_create_session(session_id)
    conv.add_user(question)

    MAX_TOOL_TURNS = 5
    full_answer = ""

    for _turn in range(MAX_TOOL_TURNS):
        try:
            response = client.chat.completions.create(
                model=MODEL,
                messages=[{"role": "system", "content": SYSTEM_TEXT}] + conv.messages,
                tools=[SQL_TOOL],
                tool_choice="auto",
                temperature=0.2,
                max_tokens=4096,
                extra_body={
                    "options": {"num_ctx": 16384},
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
            continue  # next turn — model may call more tools or produce final answer

        # No tool calls — final text response
        raw = message.content or ""
        full_answer = _strip_think_tags(raw)
        conv.add_assistant(text=full_answer)
        break

    # Stream the collected answer in chunks
    if full_answer:
        CHUNK_SIZE = 20
        for i in range(0, len(full_answer), CHUNK_SIZE):
            yield {"type": "text", "text": full_answer[i:i + CHUNK_SIZE]}
    else:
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
            if data:
                data["pubmed_links"] = _pmids_to_links(data.get("pmids", ""))
            return {"type": "clinvar", "rsid": rsid, "data": data}

        elif src_type == "snpedia":
            row = conn.execute(
                "SELECT sp.*, g.genotype FROM my_snpedia sp "
                "JOIN genome g ON sp.rsid = g.rsid "
                "WHERE sp.rsid = ?", (rsid,)
            ).fetchone()
            data = dict(row) if row else None
            if data:
                data["pubmed_links"] = _pmids_to_links(data.get("pmids", ""))
                rs_num = rsid.replace("rs", "")
                data["snpedia_url"] = f"https://www.snpedia.com/index.php/Rs{rs_num}"
            return {"type": "snpedia", "rsid": rsid, "data": data}

        else:
            return {"error": f"Unknown source type: {src_type}"}

    finally:
        conn.close()


def _pmids_to_links(pmids_str: str) -> list[dict]:
    """Convert comma-separated PMID string to list of PubMed URL dicts."""
    if not pmids_str:
        return []
    return [
        {"pmid": p.strip(), "url": f"https://pubmed.ncbi.nlm.nih.gov/{p.strip()}/"}
        for p in pmids_str.split(",")
        if p.strip() and p.strip().isdigit()
    ]
