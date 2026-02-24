# DNA Chat — Personal Genome Analysis

Chat with your 23andMe genome data in natural language. Ask questions like *"Am I sensitive to warfarin?"* or *"What are my highest-risk variants?"* — the model queries your local SQLite database and answers with inline citations linking to ClinVar, SNPedia, ClinPGx, and PubMed.

Runs fully **locally** via Ollama. No cloud API keys required.

---

## Stack

| Component | Tech |
|---|---|
| LLM | Qwen3-32B Q3_K_M via Ollama |
| Backend | Flask + SSE streaming |
| Database | SQLite (pre-built from raw data) |
| Frontend | Vanilla JS + CSS, hoverable source chips |

---

## Quick Start

### 1. Install Ollama and pull the model
```bash
# Install Ollama: https://ollama.com
ollama pull qwen3:32b-q3_k_m
```

### 2. Install Python dependencies
```bash
pip install -r requirements.txt
```

### 3. Build the database (one-time, ~3–5 min)
```bash
python scripts/build_database.py
# Creates db/dna_analysis.db (~30MB)
```

### 4. Start the server
```bash
python scripts/chat_server.py
# → http://localhost:5000
```

Make sure Ollama is running (`ollama serve`) before starting the server.

---

## Environment Variables

Copy `.env.example` to `.env` and fill in:

```env
OLLAMA_BASE_URL=http://localhost:11434/v1   # default, change if Ollama runs elsewhere
OLLAMA_MODEL=qwen3:32b-q3_k_m              # model name registered in Ollama
NCBI_API_KEY=your_key_here                 # optional — free at ncbi.nlm.nih.gov/account
                                           # 10 req/s vs 3 req/s for PubMed fetches
```

---

## File Structure

```
DNA_analyze/
├── scripts/
│   ├── build_database.py      ← One-time: raw data → db/dna_analysis.db
│   ├── chat_server.py         ← Flask server (main entry point)
│   └── llm_interface.py       ← Ollama tool-use loop + streaming + sessions
├── templates/
│   └── index.html             ← Chat UI with SSE + hover tooltips
├── static/
│   ├── style.css
│   └── chat.js
├── db/
│   └── dna_analysis.db        ← Generated (gitignored, ~30MB)
├── data/raw/                  ← Raw source files (gitignored, large)
│   ├── genome_zeeshan_usmani.csv/
│   ├── clinvar.vcf.gz
│   ├── SNPedia2025.db
│   └── clinicalVariants/
├── .env                       ← API keys (gitignored)
├── requirements.txt
└── README.md
```

---

## Database

Built once from raw files. Stores only the **intersection** of your genome with each clinical database — fast, focused, no noise.

```
610,544 genome variants
    ↓ intersect with each source
my_clinvar    — 3,422 rows  (pathogenic / risk_factor / drug_response)
my_snpedia    — 21,141 rows
my_clinpgx    — 2,605 rows  (drug-gene interactions)
my_variants   — 22,611 rows (denormalized join — main query table)
```

### Schema

```sql
genome(rsid, chromosome, position, genotype)
my_clinvar(rsid, clnsig, review_stars, gene, phenotypes, clinvar_url, ...)
my_snpedia(rsid, magnitude, repute, plain_summary, gene, pmids, ...)
my_clinpgx(id, rsid, gene, drugs, evidence_level, annotation_text, allele_function, ...)
my_variants(rsid, genotype, clnsig, review_stars, magnitude, plain_summary,
            has_drug_interaction, allele_function, ...)

-- Views (pre-sorted)
my_drug_interactions    -- evidence_level 1A first
my_pathogenic_variants  -- severity sorted
my_snpedia_hits         -- magnitude DESC
```

---

## Data Sources

| Source | File | Rows in DB |
|---|---|---|
| 23andMe genome | `genome_zeeshan_usmani.csv` | 610,544 |
| ClinVar | `clinvar.vcf.gz` | 3,422 matched |
| SNPedia | `SNPedia2025.db` | 21,141 matched |
| ClinPGx / PharmGKB | `clinicalVariants.tsv` | 2,605 matched |
| PubMed abstracts | fetched at build time | pre-cached locally |

---

## How It Works

```
User question
    ↓
Flask POST /chat
    ↓
Ollama (Qwen3-32B) — tool-use loop (max 5 turns)
    ↓ calls run_sql()
SQLite query → JSON rows
    ↓
Model formats answer with [src:rsid:TYPE] citation markers
    ↓ SSE stream
Browser renders markdown + hoverable source chips with tooltips
```

### Tool use
The model is given a single `run_sql(query: str)` tool. It generates and executes its own SQL queries rather than outputting SQL as text — more reliable, supports follow-up queries in the same turn.

### Thinking mode
Qwen3 produces `<think>...</think>` reasoning blocks internally. These are stripped before the answer reaches the browser — the model uses them for better SQL reasoning without cluttering the chat.

### Multi-turn
Conversation history is stored server-side per `session_id`. Enables follow-up questions like *"What about that BRCA1 variant you mentioned?"*

---

## Example Queries

- *"What drug interactions do I have?"*
- *"Is it safe for me to take warfarin?"*
- *"Do I have any BRCA1 or BRCA2 variants?"*
- *"What's my highest-risk SNP?"*
- *"Tell me about rs9923231"*
- *"How do I metabolize antidepressants?"*

---

## Dependencies

```
pandas         # database build
flask          # web server
openai         # Ollama OpenAI-compatible API client
requests       # PubMed API calls at build time
python-dotenv  # .env loading
```

---

> **Disclaimer:** This tool is for educational and research purposes only. It is not a substitute for professional medical advice, diagnosis, or treatment.
