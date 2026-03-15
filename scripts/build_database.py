"""
build_database.py — One-time script to build db/dna_analysis.db
"""

import argparse
import json
import os
import re
import sqlite3
import time
from pathlib import Path

import pandas as pd

# ─── Paths ────────────────────────────────────────────────────────────────────
SCRIPT_DIR = Path(__file__).parent.resolve()
ROOT       = SCRIPT_DIR.parent
DB_PATH    = ROOT / "db" / "dna_analysis.db"
GENOME_CSV = ROOT / "data" / "raw" / "genome_zeeshan_usmani.csv" / "genome_zeeshan_usmani.csv"
CLINVAR_SUMMARY      = ROOT / "data" / "raw" / "variant_summary.txt.gz"
CLINVAR_RAW_DB       = ROOT / "db" / "clinvar_raw.db"
CLINVAR_PREPROCESSED = ROOT / "db" / "preprocessed_clinvar.db"
SNPEDIA_DB           = ROOT / "data" / "raw" / "snpedia" / "SNPedia2025.db"
SNPEDIA_PREPROCESSED = ROOT / "db" / "preprocessed_snpedia.db"
CLINPGX_DIR      = ROOT / "data" / "raw" / "clinpgx" / "summaryAnnotations"
CLINPGX_ANN      = CLINPGX_DIR / "summary_annotations.tsv"
CLINPGX_ALLELES  = CLINPGX_DIR / "summary_ann_alleles.tsv"


# ─── SNPedia template parser (ported from eda_snpedia.py) ─────────────────────

def parse_templates(content: str) -> dict:
    """
    Parse ALL {{ }} template blocks from SNPedia wiki markup.
    Returns dict: template_name -> value
      - Multi-line key=value block  ->  dict {field: value}
      - Single-line pipe value      ->  list ['value1', 'value2', ...]
      - Repeated template name      ->  list of dicts [{...}, {...}]
    """
    if not content:
        return {}

    results = {}
    pos = 0
    length = len(content)

    while pos < length:
        start = content.find('{{', pos)
        if start == -1:
            break

        depth = 1
        i = start + 2
        while i < length - 1 and depth > 0:
            if content[i:i+2] == '{{':
                depth += 1
                i += 2
            elif content[i:i+2] == '}}':
                depth -= 1
                i += 2
            else:
                i += 1

        if depth != 0:
            pos = start + 2
            continue

        block = content[start:i]
        inner = block[2:-2].strip('\n')

        first_nl   = inner.find('\n')
        first_pipe = inner.find('|')

        if first_nl != -1 and (first_pipe == -1 or first_nl < first_pipe):
            name = inner[:first_nl].strip()
            if not name:
                pos = i
                continue
            rest = inner[first_nl + 1:]
            fields = {}
            for line in rest.splitlines():
                m = re.match(r'\s*\|([^=|]+?)\s*=\s*(.*)', line)
                if m:
                    key = m.group(1).strip()
                    val = m.group(2).strip()
                    if key:
                        fields[key] = val

            if name in results:
                existing = results[name]
                if isinstance(existing, list) and existing and isinstance(existing[0], dict):
                    existing.append(fields)
                elif isinstance(existing, dict):
                    results[name] = [existing, fields]
            else:
                results[name] = fields

        elif first_pipe != -1:
            name  = inner[:first_pipe].strip()
            value = inner[first_pipe + 1:].strip()
            if not name:
                pos = i
                continue
            if name not in results:
                results[name] = []
            if isinstance(results[name], list):
                results[name].append(value)

        else:
            name = inner.strip()
            if name and name not in results:
                results[name] = {}

        pos = i

    return results


def extract_plain_text(content: str) -> str:
    """Strip wiki markup, preserving inline PMID citations as [PMID:id]."""
    if not content:
        return ''
    text = re.sub(r'\{\{PMID\s*\|\s*(\d+)[^}]*\}\}', r'[PMID:\1]', content)
    text = re.sub(r'\{\{.*?\}\}', ' ', text, flags=re.DOTALL)
    text = re.sub(r'\[\[(?:[^\]|]*\|)?([^\]]+)\]\]', r'\1', text)
    text = re.sub(r'\s+', ' ', text).strip()
    return text


def to_list_of_dicts(val) -> list[dict]:
    """Normalize single dict or list of dicts (for repeated templates)."""
    if val is None:
        return []
    if isinstance(val, dict):
        return [val]
    if isinstance(val, list):
        return [x for x in val if isinstance(x, dict)]
    return []


def extract_snpedia_url(attribution: str) -> str | None:
    """Extract 'Original: https://...' from attribution string."""
    if not attribution:
        return None
    m = re.search(r'Original:\s*(https?://\S+)', str(attribution))
    return m.group(1).rstrip('|').strip() if m else None


def build_llm_content(plain_text: str, gwas: list, pmids: list, omim: list) -> str | None:
    """
    Build a single rich text field for LLM context by concatenating:
      1. Plain text article body (with inline [PMID:id] markers)
      2. GWAS associations summary
      3. Literature references (PMID titles, top 5)
      4. OMIM disease links
    Returns None if no meaningful content is available.
    """
    parts = []

    if plain_text and len(plain_text) > 30:
        parts.append(plain_text)

    if gwas:
        lines = ['GWAS Associations:']
        for g in gwas:
            line = f"  - {g['trait']}"
            if g.get('risk_allele'): line += f", risk allele: {g['risk_allele']}"
            if g.get('or'):          line += f", OR={g['or']}"
            if g.get('pval'):        line += f", p={g['pval']}"
            if g.get('title'):       line += f" ({g['title'][:80]})"
            lines.append(line)
        parts.append('\n'.join(lines))

    if pmids:
        lines = ['Literature:']
        for p in pmids[:5]:
            title = p.get('title', '')
            pmid  = p.get('pmid', '')
            if title:
                lines.append(f"  - {title[:120]} [PMID:{pmid}]")
            elif pmid:
                lines.append(f"  - [PMID:{pmid}]")
        parts.append('\n'.join(lines))

    if omim:
        lines = ['OMIM:']
        for o in omim[:3]:
            desc = o.get('desc', '')
            oid  = o.get('id', '')
            if desc:
                lines.append(f"  - {desc} (OMIM:{oid})")
            else:
                lines.append(f"  - OMIM:{oid}")
        parts.append('\n'.join(lines))

    return '\n\n'.join(parts) if parts else None


# ─── ClinVar helpers ─────────────────────────────────────────────────────────

def parse_review_stars(review_status: str) -> int:
    """Map ClinVar ReviewStatus string to NCBI star rating (0–4)."""
    if not review_status:
        return 0
    rs = str(review_status).lower()
    if 'practice guideline' in rs or 'reviewed by expert panel' in rs:
        return 4
    if 'multiple submitters, no conflicts' in rs:
        return 3
    if 'conflicting interpretations' in rs or 'conflicting classifications' in rs:
        return 2
    if 'single submitter' in rs:
        return 1
    return 0

# ──────────────────────────────────────────────────────────────────────────────


# ─── Step 1: Load genome (unchanged) ─────────────────────────────────────────
def load_genome(conn: sqlite3.Connection, genome_csv: Path = None, log=print) -> set:
    csv_path = genome_csv or GENOME_CSV
    log("\n[1/6] Loading genome CSV...")
    t0 = time.time()

    conn.execute("""CREATE TABLE IF NOT EXISTS genome (
            rsid        TEXT PRIMARY KEY,
            chromosome  TEXT,
            position    INTEGER,
            genotype    TEXT)""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_genome_rsid ON genome(rsid)")

    df = pd.read_csv(csv_path, comment="#", names=["rsid", "chromosome", "position", "genotype"],
                     dtype=str, low_memory=False)
    df = df.dropna(subset=["rsid"])
    df["rsid"] = df["rsid"].str.strip().str.lower()
    df["position"] = pd.to_numeric(df["position"], errors="coerce")

    df.to_sql("genome", conn, if_exists="replace", index=False, chunksize=10_000)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_genome_rsid ON genome(rsid)")
    conn.commit()

    rs_set = set(df[df.rsid.str.startswith("rs")].rsid.values)
    log(f"    Loaded {len(df):,} variants | {len(rs_set):,} with rsID  [{time.time()-t0:.1f}s]")
    return rs_set


# ─── Step 2a: ClinVar — build preprocessed cache if missing ──────────────────
def ensure_preprocessed_clinvar(log=print) -> None:
    """
    Build preprocessed_clinvar.db (slim filtered cache) from the best available source:
      1. clinvar_raw.db  (SQLite, fastest)
      2. variant_summary.txt.gz (gzip fallback, ~3 min)
    Keeps only: Pathogenic/Likely pathogenic/drug_response/risk_factor
                AND review criteria provided/expert panel/practice guideline.
    """
    if CLINVAR_PREPROCESSED.exists():
        log(f"    [ClinVar] Using cached preprocessed DB: {CLINVAR_PREPROCESSED.name}")
        return

    CLINVAR_PREPROCESSED.parent.mkdir(parents=True, exist_ok=True)
    pre_conn = sqlite3.connect(CLINVAR_PREPROCESSED)
    pre_conn.execute("""
        CREATE TABLE IF NOT EXISTS clinvar_filtered (
            rsid         TEXT PRIMARY KEY,
            clnsig       TEXT,
            review_stars INTEGER,
            gene         TEXT,
            phenotypes   TEXT
        )
    """)

    sig_pat = r'Pathogenic|Likely pathogenic|drug response|Risk factor'
    rev_pat = r'criteria provided|expert panel|practice guideline'
    seen    = set()
    inserted = 0
    t0 = time.time()

    if CLINVAR_RAW_DB.exists():
        log(f"    [ClinVar] Building preprocessed cache from {CLINVAR_RAW_DB.name}...")
        raw_conn = sqlite3.connect(CLINVAR_RAW_DB)
        query = """
            SELECT 'rs' || "RS# (dbSNP)" AS rsid,
                   ClinicalSignificance, ReviewStatus, GeneSymbol, PhenotypeList
            FROM variant_summary
            WHERE ClinicalSignificance LIKE '%Pathogenic%'
               OR ClinicalSignificance LIKE '%drug response%'
               OR ClinicalSignificance LIKE '%Risk factor%'
        """
        rows_raw = raw_conn.execute(query).fetchall()
        raw_conn.close()

        rows = []
        for rsid, clnsig, review_status, gene, phenotypes in rows_raw:
            if not rsid.startswith('rs') or rsid == 'rsnan':
                continue
            clnsig_s = str(clnsig)
            rev_s    = str(review_status)
            if not re.search(sig_pat, clnsig_s, re.IGNORECASE):
                continue
            if not re.search(rev_pat, rev_s, re.IGNORECASE):
                continue
            if rsid not in seen:
                seen.add(rsid)
                rows.append((rsid, clnsig_s, parse_review_stars(rev_s), gene, phenotypes))

        if rows:
            pre_conn.executemany("INSERT OR IGNORE INTO clinvar_filtered VALUES (?,?,?,?,?)", rows)
            inserted = len(rows)

    elif CLINVAR_SUMMARY.exists():
        log(f"    [ClinVar] Building preprocessed cache from {CLINVAR_SUMMARY.name} (slow)...")
        usecols = ['RS# (dbSNP)', 'ClinicalSignificance', 'ReviewStatus',
                   'GeneSymbol', 'PhenotypeList']
        for chunk in pd.read_csv(CLINVAR_SUMMARY, compression='gzip', sep='\t',
                                 usecols=usecols, chunksize=200_000, low_memory=False):
            chunk['rsid'] = 'rs' + chunk['RS# (dbSNP)'].astype(str).str.replace(r'\.0$', '', regex=True)
            chunk = chunk[chunk['rsid'].str.startswith('rs')]
            chunk = chunk[
                chunk['ClinicalSignificance'].astype(str).str.contains(sig_pat, case=False, na=False) &
                chunk['ReviewStatus'].astype(str).str.contains(rev_pat, case=False, na=False)
            ]
            if chunk.empty:
                continue
            chunk['review_stars'] = chunk['ReviewStatus'].apply(parse_review_stars)
            rows = []
            for _, row in chunk.iterrows():
                r = row['rsid']
                if r not in seen:
                    seen.add(r)
                    rows.append((r, row['ClinicalSignificance'], row['review_stars'],
                                 row['GeneSymbol'], row['PhenotypeList']))
            if rows:
                pre_conn.executemany("INSERT OR IGNORE INTO clinvar_filtered VALUES (?,?,?,?,?)", rows)
                inserted += len(rows)

    pre_conn.execute("CREATE INDEX IF NOT EXISTS idx_pre_rsid ON clinvar_filtered(rsid)")
    pre_conn.commit()
    pre_conn.close()
    log(f"    [ClinVar] Preprocessed: {inserted:,} rows → {CLINVAR_PREPROCESSED.name}  [{time.time()-t0:.1f}s]")


# ─── Step 2b: ClinVar — load from preprocessed cache into my_clinvar ─────────
def build_clinvar(conn: sqlite3.Connection, rs_set: set, log=print) -> None:
    log("\n[2/6] Processing ClinVar...")
    t0 = time.time()

    ensure_preprocessed_clinvar(log=log)

    conn.execute("DROP TABLE IF EXISTS my_clinvar")
    conn.execute("""
        CREATE TABLE my_clinvar (
            rsid         TEXT PRIMARY KEY,
            clnsig       TEXT,
            review_stars INTEGER,
            gene         TEXT,
            phenotypes   TEXT,
            llm_summary  TEXT
        )
    """)

    pre_conn = sqlite3.connect(CLINVAR_PREPROCESSED)
    rs_list  = list(rs_set)
    rows_raw = []
    CHUNK    = 500
    for i in range(0, len(rs_list), CHUNK):
        batch        = rs_list[i:i + CHUNK]
        placeholders = ",".join("?" * len(batch))
        rows_raw    += pre_conn.execute(
            f"SELECT rsid, clnsig, review_stars, gene, phenotypes "
            f"FROM clinvar_filtered WHERE rsid IN ({placeholders})",
            batch
        ).fetchall()
    pre_conn.close()

    rows = []
    for rsid, clnsig, review_stars, gene, phenotypes in rows_raw:
        parts = []
        if gene and rsid:
            parts.append(f"{gene} ({rsid}):")
        if clnsig:
            parts.append(clnsig + ".")
        if phenotypes:
            parts.append(f"Associated with: {phenotypes}.")
        parts.append(f"Review quality: {review_stars}/4 stars.")
        llm_summary = " ".join(parts)
        rows.append((rsid, clnsig, review_stars, gene, phenotypes, llm_summary))

    if rows:
        conn.executemany("INSERT OR REPLACE INTO my_clinvar VALUES (?,?,?,?,?,?)", rows)

    conn.execute("CREATE INDEX IF NOT EXISTS idx_clinvar_rsid ON my_clinvar(rsid)")
    conn.commit()
    log(f"    Done: {len(rows):,} ClinVar variants inserted  [{time.time()-t0:.1f}s]")


# ─── Step 3a: SNPedia — build preprocessed cache if missing ───────────────────
def ensure_preprocessed_snpedia(log=print) -> None:
    """
    Build preprocessed_snpedia.db from SNPedia2025.db using the full template parser.
    Extracts: magnitude, repute, llm_content (plain text + GWAS + literature + OMIM),
    and snpedia_url. Cached — subsequent builds skip this step.
    """
    if SNPEDIA_PREPROCESSED.exists():
        log(f"    [SNPedia] Using cached preprocessed DB: {SNPEDIA_PREPROCESSED.name}")
        return

    SNPEDIA_PREPROCESSED.parent.mkdir(parents=True, exist_ok=True)
    pre_conn = sqlite3.connect(SNPEDIA_PREPROCESSED)
    pre_conn.execute("""
        CREATE TABLE IF NOT EXISTS snpedia_preprocessed (
            rsid         TEXT PRIMARY KEY,
            llm_content  TEXT,
            snpedia_url  TEXT
        )
    """)

    log(f"    [SNPedia] Building preprocessed cache from {SNPEDIA_DB.name}...")
    t0 = time.time()

    snp_conn = sqlite3.connect(SNPEDIA_DB)
    cursor = snp_conn.execute("SELECT rsid, content, attribution FROM snps")

    inserted = 0
    batch = []
    BATCH_SIZE = 2000

    for rsid_raw, content, attribution in cursor:
        if not content:
            continue
        # Skip HTML error pages
        if content.lstrip().startswith(('<!DOCTYPE', '<html', '<HTML')):
            continue

        rsid_norm = (rsid_raw or '').strip().lower()
        if not rsid_norm:
            continue

        # Parse all templates
        templates = parse_templates(content)

        # GWAS associations
        gwas_list = to_list_of_dicts(templates.get('PMID Auto GWAS'))
        gwas = []
        for g in gwas_list:
            trait = (g.get('Trait') or '').strip()
            if trait:
                gwas.append({
                    'trait':       trait,
                    'pval':        g.get('Pval', ''),
                    'risk_allele': g.get('RiskAllele', ''),
                    'or':          g.get('OR', ''),
                    'pmid':        g.get('PMID', ''),
                    'title':       g.get('Title', ''),
                })

        # Literature (PMID Auto)
        pmid_list = to_list_of_dicts(templates.get('PMID Auto'))
        pmids = []
        seen_pmids = set()
        for p in pmid_list:
            pid = (p.get('PMID') or '').strip()
            title = (p.get('Title') or '').strip()
            if pid and pid not in seen_pmids:
                seen_pmids.add(pid)
                pmids.append({'pmid': pid, 'title': title})

        # OMIM disease links
        omim_list = to_list_of_dicts(templates.get('omim'))
        omim = []
        for o in omim_list:
            oid = (o.get('id') or '').strip()
            if oid:
                omim.append({
                    'id':   oid,
                    'desc': (o.get('desc') or '').strip(),
                })

        # Plain text (wiki markup stripped, inline PMIDs preserved)
        plain = extract_plain_text(content).strip()
        plain = plain if len(plain) > 30 else None

        # Combined LLM content field
        llm = build_llm_content(plain, gwas, pmids, omim)

        # URL from attribution
        url = extract_snpedia_url(attribution)

        # Skip records with no useful content
        if llm is None:
            continue

        batch.append((rsid_norm, llm, url))

        if len(batch) >= BATCH_SIZE:
            pre_conn.executemany(
                "INSERT OR IGNORE INTO snpedia_preprocessed VALUES (?,?,?)", batch)
            inserted += len(batch)
            batch = []

    if batch:
        pre_conn.executemany(
            "INSERT OR IGNORE INTO snpedia_preprocessed VALUES (?,?,?)", batch)
        inserted += len(batch)

    snp_conn.close()
    pre_conn.execute("CREATE INDEX IF NOT EXISTS idx_pre_snp_rsid ON snpedia_preprocessed(rsid)")
    pre_conn.commit()
    pre_conn.close()
    log(f"    [SNPedia] Preprocessed: {inserted:,} rows -> {SNPEDIA_PREPROCESSED.name}  [{time.time()-t0:.1f}s]")


# ─── Step 3b: SNPedia — load from preprocessed cache into my_snpedia ─────────
def build_snpedia(conn: sqlite3.Connection, rs_set: set, log=print) -> None:
    log("\n[3/6] Processing SNPedia...")
    t0 = time.time()

    ensure_preprocessed_snpedia(log=log)

    conn.execute("DROP TABLE IF EXISTS my_snpedia")
    conn.execute("""
        CREATE TABLE my_snpedia (
            rsid         TEXT PRIMARY KEY,
            llm_content  TEXT,
            snpedia_url  TEXT
        )
    """)

    pre_conn = sqlite3.connect(SNPEDIA_PREPROCESSED)
    rs_list  = list(rs_set)
    inserted = 0
    CHUNK    = 500

    for i in range(0, len(rs_list), CHUNK):
        batch        = rs_list[i:i + CHUNK]
        placeholders = ",".join("?" * len(batch))
        rows         = pre_conn.execute(
            f"SELECT rsid, llm_content, snpedia_url "
            f"FROM snpedia_preprocessed WHERE rsid IN ({placeholders})",
            batch
        ).fetchall()

        if rows:
            conn.executemany(
                "INSERT OR REPLACE INTO my_snpedia VALUES (?,?,?)", rows)
            inserted += len(rows)

    pre_conn.close()
    conn.execute("CREATE INDEX IF NOT EXISTS idx_snpedia_rsid ON my_snpedia(rsid)")
    conn.commit()
    log(f"    Done: {inserted:,} SNPedia entries matched  [{time.time()-t0:.1f}s]")


# ─── Step 4: ClinPGx ──────────────────────────────────────────────────────────
def make_llm_summary(gene: str, rsid: str, user_gt: str, annotation_text: str,
                     drugs: str, phenotype_category: str, phenotypes: str,
                     evidence_level: str) -> str:
    parts = []
    if gene and rsid:
        parts.append(f"{gene} ({rsid}, {user_gt})")
    if annotation_text:
        parts.append(annotation_text)
    if drugs:
        parts.append(f"Drug: {drugs}.")
    if phenotype_category:
        parts.append(f"Type: {phenotype_category}.")
    if phenotypes:
        parts.append(f"Disease context: {phenotypes}.")
    parts.append(f"Evidence: {evidence_level}.")
    return " ".join(parts)


def build_clinpgx(conn: sqlite3.Connection, rs_set: set, log=print) -> None:
    log("\n[4/6] Processing ClinPGx...")
    t0 = time.time()

    conn.execute("DROP TABLE IF EXISTS my_clinpgx")
    conn.execute("""
        CREATE TABLE my_clinpgx (
            rsid                TEXT,
            user_genotype       TEXT,
            gene                TEXT,
            drugs               TEXT,
            evidence_level      TEXT,
            phenotype_category  TEXT,
            annotation_text     TEXT,
            llm_summary         TEXT,
            clinpgx_url         TEXT
        )
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_clinpgx_rsid ON my_clinpgx(rsid)")

    ann_df = pd.read_csv(CLINPGX_ANN, sep="\t", dtype=str).fillna("")
    ann_df["rsid"] = ann_df["Variant/Haplotypes"].str.extract(r'(rs\d+)', flags=re.IGNORECASE)
    ann_df["rsid"] = ann_df["rsid"].str.lower()
    ann_df = ann_df[ann_df["rsid"].isin(rs_set)].copy()

    if ann_df.empty:
        log("    No ClinPGx matches found for your genome.")
        return

    alleles_df = pd.read_csv(CLINPGX_ALLELES, sep="\t", dtype=str).fillna("")

    rsids_str = "','".join(ann_df["rsid"].unique())
    user_genome_df = pd.read_sql(
        f"SELECT rsid, genotype FROM genome WHERE rsid IN ('{rsids_str}')", conn)
    user_genotypes = dict(zip(user_genome_df["rsid"], user_genome_df["genotype"]))

    # Index alleles by annotation ID for fast lookup
    alleles_idx = alleles_df.groupby("Summary Annotation ID")

    rows = []
    for _, ann_row in ann_df.iterrows():
        rsid           = ann_row["rsid"]
        ann_id         = ann_row["Summary Annotation ID"]
        user_gt        = user_genotypes.get(rsid, "")
        if not user_gt:
            continue

        gene               = ann_row["Gene"]
        drugs              = ann_row["Drug(s)"]
        phenotypes         = ann_row["Phenotype(s)"]
        evidence_level     = ann_row["Level of Evidence"]
        phenotype_category = ann_row["Phenotype Category"]
        clinpgx_url        = ann_row.get("URL", "")

        # Match annotation text to user's actual genotype
        annotation_text = ""
        if ann_id in alleles_idx.groups:
            matched = alleles_idx.get_group(ann_id)
            best = None
            for _, al in matched.iterrows():
                row_gt = al["Genotype/Allele"].replace("/", "").replace(";", "").replace(" ", "")
                if set(row_gt) == set(user_gt) and len(row_gt) == len(user_gt):
                    best = al
                    break
            if best is None:
                best = matched.iloc[0]
            annotation_text = best["Annotation Text"]

        llm_summary = make_llm_summary(
            gene, rsid, user_gt, annotation_text,
            drugs, phenotype_category, phenotypes, evidence_level
        )

        rows.append((rsid, user_gt, gene, drugs, evidence_level,
                     phenotype_category, annotation_text, llm_summary, clinpgx_url))

    conn.executemany(
        "INSERT INTO my_clinpgx VALUES (?,?,?,?,?,?,?,?,?)",
        rows
    )
    conn.commit()
    log(f"    Done: {len(rows):,} ClinPGx rows inserted  [{time.time()-t0:.1f}s]")


# ─── Step 5: my_variants — unified denormalized table ─────────────────────────
def build_my_variants(conn: sqlite3.Connection, log=print) -> None:
    log("\n[5/6] Building my_variants denormalized table...")
    t0 = time.time()

    conn.execute("DROP TABLE IF EXISTS my_variants")
    conn.execute("""
        CREATE TABLE my_variants AS
        SELECT
            g.rsid,
            g.genotype,
            g.chromosome,
            g.position,
            -- Sources present
            CASE WHEN cv.rsid IS NOT NULL THEN 1 ELSE 0 END AS in_clinvar,
            CASE WHEN sp.rsid IS NOT NULL THEN 1 ELSE 0 END AS in_snpedia,
            CASE WHEN cp.rsid IS NOT NULL THEN 1 ELSE 0 END AS in_clinpgx,
            -- ClinVar fields
            cv.clnsig,
            cv.gene         AS cv_gene,
            cv.phenotypes   AS cv_disease,
            cv.review_stars,
            -- Per-source LLM content columns (NULL = source has no data for this rsID)
            cv.llm_summary                  AS cv_llm_content,
            sp.llm_content                  AS sp_llm_content,
            cp.best_cp_llm_summary          AS cpgx_llm_content,
            -- Unified URL: prefer clinpgx (most actionable) > snpedia > clinvar fallback
            COALESCE(cp.best_url, sp.snpedia_url) AS url,
            -- ClinPGx drug info
            cp.drugs,
            cp.evidence_level,
            cp.phenotype_categories,
            cp.best_url     AS clinpgx_url
        FROM genome g
        LEFT JOIN my_clinvar cv ON g.rsid = cv.rsid
        LEFT JOIN my_snpedia sp ON g.rsid = sp.rsid
        LEFT JOIN (
            SELECT rsid,
                   GROUP_CONCAT(DISTINCT drugs) AS drugs,
                   MIN(CASE evidence_level
                       WHEN '1A' THEN 1 WHEN '1B' THEN 2
                       WHEN '2A' THEN 3 WHEN '2B' THEN 4
                       WHEN '3'  THEN 5 WHEN '4'  THEN 6 ELSE 7
                   END) AS ev_rank,
                   -- Keep the best evidence_level string
                   CASE MIN(CASE evidence_level
                       WHEN '1A' THEN 1 WHEN '1B' THEN 2
                       WHEN '2A' THEN 3 WHEN '2B' THEN 4
                       WHEN '3'  THEN 5 WHEN '4'  THEN 6 ELSE 7
                   END)
                       WHEN 1 THEN '1A' WHEN 2 THEN '1B'
                       WHEN 3 THEN '2A' WHEN 4 THEN '2B'
                       WHEN 5 THEN '3'  WHEN 6 THEN '4'
                       ELSE NULL
                   END AS evidence_level,
                   GROUP_CONCAT(DISTINCT phenotype_category) AS phenotype_categories,
                   -- Pick URL from the best-evidence row
                   (SELECT clinpgx_url FROM my_clinpgx c2
                    WHERE c2.rsid = my_clinpgx.rsid
                    ORDER BY CASE c2.evidence_level
                        WHEN '1A' THEN 1 WHEN '1B' THEN 2
                        WHEN '2A' THEN 3 WHEN '2B' THEN 4
                        WHEN '3'  THEN 5 WHEN '4'  THEN 6 ELSE 7
                    END LIMIT 1) AS best_url,
                   -- Pick llm_summary from the best-evidence row
                   (SELECT llm_summary FROM my_clinpgx c3
                    WHERE c3.rsid = my_clinpgx.rsid
                    ORDER BY CASE c3.evidence_level
                        WHEN '1A' THEN 1 WHEN '1B' THEN 2
                        WHEN '2A' THEN 3 WHEN '2B' THEN 4
                        WHEN '3'  THEN 5 WHEN '4'  THEN 6 ELSE 7
                    END LIMIT 1) AS best_cp_llm_summary
            FROM my_clinpgx GROUP BY rsid
        ) cp ON g.rsid = cp.rsid
        WHERE cv.rsid IS NOT NULL
           OR sp.rsid IS NOT NULL
           OR cp.rsid IS NOT NULL
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_mv_rsid ON my_variants(rsid)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_mv_clnsig ON my_variants(clnsig)")
    conn.commit()

    count = conn.execute("SELECT COUNT(*) FROM my_variants").fetchone()[0]
    log(f"    Done: {count:,} annotated variants  [{time.time()-t0:.1f}s]")


# ─── Step 6: Views (unchanged) ────────────────────────────────────────────────
def create_views(conn: sqlite3.Connection, log=print) -> None:
    conn.execute("DROP VIEW IF EXISTS my_drug_interactions")
    conn.execute("""
        CREATE VIEW my_drug_interactions AS
        SELECT
            cp.rsid,
            cp.user_genotype       AS genotype,
            cp.gene,
            cp.drugs,
            cp.evidence_level,
            cp.phenotype_category,
            cp.annotation_text,
            cp.llm_summary,
            cp.clinpgx_url
        FROM my_clinpgx cp
        ORDER BY
            CASE cp.evidence_level
                WHEN '1A' THEN 1 WHEN '1B' THEN 2
                WHEN '2A' THEN 3 WHEN '2B' THEN 4
                WHEN '3'  THEN 5 WHEN '4'  THEN 6
                ELSE 7
            END
    """)

    conn.execute("DROP VIEW IF EXISTS my_pathogenic_variants")
    conn.execute("""
        CREATE VIEW my_pathogenic_variants AS
        SELECT rsid, genotype, cv_gene AS gene, clnsig, cv_disease AS disease,
               review_stars, url
        FROM my_variants
        WHERE clnsig IS NOT NULL
        ORDER BY review_stars DESC
    """)

    conn.commit()
    log("\n    Views created: my_drug_interactions, my_pathogenic_variants")


# ─── Run build ────────────────────────────────────────────────────────────────
def run_build(genome_csv: Path = None, log=print) -> None:
    csv_path = Path(genome_csv) if genome_csv else GENOME_CSV

    log("=" * 60)
    log("DNA Analysis Database Builder")
    log("=" * 60)

    required = {"Genome CSV": csv_path, "SNPedia DB": SNPEDIA_DB,
                "ClinPGx Ann": CLINPGX_ANN, "ClinPGx Alleles": CLINPGX_ALLELES}
    for name, p in required.items():
        if not p.exists():
            log(f"ERROR: Missing {name}: {p}")
            raise FileNotFoundError(f"Missing {name}: {p}")

    # ClinVar: need at least one source
    if not CLINVAR_PREPROCESSED.exists() and not CLINVAR_RAW_DB.exists() and not CLINVAR_SUMMARY.exists():
        log(f"ERROR: Missing ClinVar source — need one of:\n"
            f"  {CLINVAR_PREPROCESSED}\n  {CLINVAR_RAW_DB}\n  {CLINVAR_SUMMARY}")
        raise FileNotFoundError("Missing ClinVar data")

    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    if DB_PATH.exists():
        DB_PATH.unlink()

    t_total = time.time()
    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")

    try:
        rs_set = load_genome(conn, genome_csv=csv_path, log=log)
        build_clinvar(conn, rs_set, log=log)
        build_snpedia(conn, rs_set, log=log)
        build_clinpgx(conn, rs_set, log=log)
        build_my_variants(conn, log=log)
        create_views(conn, log=log)

        log("\n" + "=" * 60)
        log("DATABASE SUMMARY")
        log("=" * 60)
        tables = ["genome", "my_clinvar", "my_snpedia", "my_clinpgx", "my_variants"]
        for table in tables:
            n = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            log(f"  {table:<25} {n:>10,} rows")

        db_size = DB_PATH.stat().st_size / 1_048_576
        log(f"\n  Database size: {db_size:.1f} MB")
        log(f"  Total time:   {time.time()-t_total:.1f}s")
        log(f"\n  Output: {DB_PATH}")
        log("\nBUILD_COMPLETE")

    except Exception as e:
        import traceback
        traceback.print_exc()
        log(f"\nBUILD_ERROR: {e}")
        conn.close()
        if DB_PATH.exists():
            DB_PATH.unlink()
        raise
    finally:
        conn.close()


# ─── CLI (unchanged) ──────────────────────────────────────────────────────────
def main():
    parser = argparse.ArgumentParser(description="Build DNA analysis database")
    parser.add_argument("--genome-csv", type=str, default=None,
                        help="Path to genome CSV file")
    args = parser.parse_args()

    try:
        run_build(
            genome_csv=Path(args.genome_csv) if args.genome_csv else None,
            log=print,
        )
    except FileNotFoundError:
        pass
    except Exception as e:
        print(f"Build failed: {e}")


if __name__ == "__main__":
    main()
