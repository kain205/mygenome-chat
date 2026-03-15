# DNA Chat — Personal Genome Analysis

Chat with your 23andMe genome data in natural language. Ask questions like *"Am I sensitive to warfarin?"* or *"What are my highest-risk variants?"* — the model queries your local SQLite database and answers with inline citations linking to ClinVar, SNPedia, ClinPGx, and PubMed.

Runs fully **locally** via Ollama. No cloud API keys required.

---

## Stack

| Component | Tech |
|---|---|
| LLM | Any Ollama-compatible model (default: Mistral-Small-3.2-24B IQ4_XS) |
| Backend | Flask + SSE streaming |
| Database | SQLite (built from raw data, ~30 MB) |
| Frontend | Vanilla JS + CSS, hoverable source chips |

---

## Quick Start

### 1. Install Ollama and pull a model
```bash
# Install Ollama: https://ollama.com
ollama pull mistral-small  # or any compatible GGUF model
```

### 2. Install Python dependencies
```bash
pip install -r requirements.txt
```

### 3. Prepare raw data files

Place the following files in `data/raw/` before building the database:

| File | Source | Notes |
|---|---|---|
| `genome_<name>.csv` or `.txt` | 23andMe download | Your personal genome export |
| `variant_summary.txt.gz` | [ClinVar FTP](https://ftp.ncbi.nlm.nih.gov/pub/clinvar/tab_delimited/) | ~200 MB |
| `snpedia/SNPedia2025.db` | SNPedia dump | ~163 MB SQLite |
| `clinpgx/summaryAnnotations/summary_annotations.tsv` | [PharmGKB](https://www.pharmgkb.org/downloads) | ClinPGx annotations |
| `clinpgx/summaryAnnotations/summary_ann_alleles.tsv` | [PharmGKB](https://www.pharmgkb.org/downloads) | ClinPGx allele data |

### 4. Start the server
```bash
cp .env.example .env   # edit OLLAMA_MODEL if needed
python scripts/chat_server.py
# → http://localhost:5000
```

Make sure `ollama serve` is running before starting the server.

### 5. Build the database (first-time, in browser)

Open `http://localhost:5000` — if no database exists, a setup screen appears:
1. Upload your genome CSV/TXT file via the browser
2. Click **Build Database** — a live progress log streams in (~3–5 min)
3. When complete, the chat interface loads automatically

Alternatively, build from the command line:
```bash
python scripts/build_database.py
```

---

## Environment Variables

Copy `.env.example` to `.env` and edit:

```env
OLLAMA_BASE_URL=http://localhost:11434/v1   # Ollama endpoint
OLLAMA_MODEL=hf.co/unsloth/Mistral-Small-3.2-24B-Instruct-2506-GGUF:IQ4_XS
NCBI_API_KEY=your_key_here                 # optional — free at ncbi.nlm.nih.gov/account
                                           # raises PubMed rate limit from 3 → 10 req/s
```

---

## File Structure

```
DNA_analyze/
├── scripts/
│   ├── build_database.py      ← Build db/dna_analysis.db from raw data
│   ├── chat_server.py         ← Flask server (main entry point)
│   ├── llm_interface.py       ← Ollama tool-use loop + streaming + sessions
│   ├── eda_clinvar.py         ← ClinVar exploratory analysis
│   ├── eda_snpedia.py         ← SNPedia exploratory analysis
│   └── eda_clinpgx.py         ← ClinPGx exploratory analysis
├── templates/
│   └── index.html             ← Chat UI (upload screen + chat view)
├── static/
│   ├── style.css
│   └── chat.js
├── db/
│   └── dna_analysis.db        ← Generated (gitignored, ~30 MB)
├── data/raw/                  ← Raw source files (gitignored, large)
│   ├── genome_<name>.csv
│   ├── variant_summary.txt.gz
│   ├── snpedia/SNPedia2025.db
│   └── clinpgx/summaryAnnotations/
├── .env                       ← Secrets (gitignored)
├── .env.example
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

my_clinvar(rsid, clnsig, review_stars, gene, phenotypes, llm_summary, clinvar_url, ...)

my_snpedia(rsid, llm_content, snpedia_url)

my_clinpgx(rsid, user_genotype, gene, drugs, evidence_level,
           phenotype_category, annotation_text, clinpgx_url, ...)

my_variants(rsid, genotype, chromosome, position,
            in_clinvar, in_snpedia, in_clinpgx,
            clnsig, cv_gene, cv_disease, review_stars,
            cv_llm_content,   -- ClinVar summary
            sp_llm_content,   -- SNPedia context
            cpgx_llm_content, -- ClinPGx drug interpretation
            url, drugs, evidence_level, phenotype_categories, clinpgx_url)

-- Views (pre-sorted)
my_drug_interactions    -- ClinPGx rows sorted by evidence_level (1A first)
my_pathogenic_variants  -- my_variants WHERE clnsig IS NOT NULL, sorted by review_stars DESC
```

### Scoring systems

**ClinVar `review_stars`** (0–4) — review quality:
- 4 = expert panel / practice guideline
- 3 = multiple submitters, no conflicts
- 2 = conflicting interpretations
- 1 = single submitter
- 0 = no assertion criteria

**ClinPGx `evidence_level`** — pharmacogenomic evidence strength:
- 1A = CPIC/DPWG guideline, strong evidence (actionable)
- 1B = CPIC/DPWG guideline, moderate evidence (actionable)
- 2A/2B = known association, moderate/weak evidence
- 3/4 = limited evidence / case reports only

---

## How It Works

```
User question
    ↓
Flask POST /chat
    ↓
Ollama — SQL phase (tool-use loop, max 5 calls to run_sql())
    ↓
SQLite query → JSON rows returned to model
    ↓
Ollama — Answer phase (streaming SSE)
    ↓
Browser renders markdown + hoverable [src:rsid:TYPE] citation chips
```

### Two-prompt architecture
The LLM runs in two separate phases:
1. **SQL phase** — given only the schema + rules, the model calls `run_sql()` to fetch data. No text output.
2. **Answer phase** — given only the query results, the model writes the user-facing answer with citations.

Separating these phases prevents schema reasoning from leaking into the answer and improves SQL accuracy.

### Citation system
The model embeds `[src:rsid:TYPE]` markers in its answer text. The browser resolves these into hoverable chips that fetch tooltip details from `/source/<rsid>/<type>`.

### Multi-turn sessions
Conversation history is stored server-side per `session_id`. Supports follow-up questions like *"What about that BRCA1 variant you mentioned?"*

---

## API Routes

| Method | Route | Description |
|---|---|---|
| `GET` | `/` | Chat UI (or setup screen if no DB) |
| `POST` | `/chat` | SSE stream of answer chunks |
| `POST` | `/upload` | Accept genome CSV upload (max 200 MB) |
| `GET` | `/build` | SSE stream of database build progress |
| `GET` | `/source/<rsid>/<type>` | JSON tooltip data for citations |
| `GET` | `/session/new` | Create a new session ID |
| `GET` | `/db/status` | Database ready flag + row counts |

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
pandas>=2.0        # database build
flask>=3.0         # web server
openai>=1.0        # Ollama OpenAI-compatible API client
requests>=2.31     # PubMed API calls at build time
python-dotenv>=1.0 # .env loading
```

---

> **Disclaimer:** This tool is for educational and research purposes only. It is not a substitute for professional medical advice, diagnosis, or treatment.
