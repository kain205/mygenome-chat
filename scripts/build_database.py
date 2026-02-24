"""
build_database.py — One-time script to build db/dna_analysis.db
"""

import argparse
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
CLINVAR_SUMMARY = ROOT / "data" / "raw" / "variant_summary.txt.gz"
SNPEDIA_DB  = ROOT / "data" / "raw" / "SNPedia2025.db"
CLINPGX_DIR = ROOT / "data" / "raw" / "summaryAnnotations"
CLINPGX_ANN = CLINPGX_DIR / "summary_annotations.tsv"
CLINPGX_ALLELES = CLINPGX_DIR / "summary_ann_alleles.tsv"
CLINPGX_EVIDENCE = CLINPGX_DIR / "summary_ann_evidence.tsv"


# ─── Helpers ──────────────────────────────────────────────────────────────────

def extract_magnitude(content: str) -> float | None:
    if not content:
        return None
    m = re.search(r'\|magnitude\s*=\s*(\d+(?:\.\d+)?)', content, re.IGNORECASE)
    if m:
        try:
            return float(m.group(1))
        except ValueError:
            return None
    return None


def extract_repute(content: str) -> str | None:
    if not content:
        return None
    m = re.search(r'\|repute\s*=\s*([^\|\n\}]+)', content, re.IGNORECASE)
    if m:
        val = m.group(1).strip()
        return val if val else None
    return None


def extract_summary(content: str) -> str | None:
    if not content:
        return None
    m = re.search(r'\|summary\s*=\s*([^\|\n\}]+)', content, re.IGNORECASE)
    if m:
        val = m.group(1).strip()
        return val if val else None
    return None


def extract_gene(content: str) -> str | None:
    if not content:
        return None
    m = re.search(r'\|Gene\s*=\s*([^\|\n\}]+)', content, re.IGNORECASE)
    if m:
        return m.group(1).strip()
    return None


def extract_pmids(content: str) -> str:
    if not content:
        return ""
    # Match both {{PMID|12345}} and {{PMID Auto|PMID=12345|...}}
    pmids = re.findall(r'\{\{PMID[^|]*\|(?:PMID=)?(\d+)', content, re.IGNORECASE)
    return ",".join(sorted(set(pmids)))


def genotype_to_snpedia(genotype: str) -> list[str]:
    """Convert genome genotype 'AG' → SNPedia pairs ['(A;G)', '(G;A)']."""
    if not genotype or len(genotype) != 2:
        return []
    a, b = genotype[0].upper(), genotype[1].upper()
    if a == b:
        return [f'({a};{b})']
    return [f'({a};{b})', f'({b};{a})']


def find_genotype_summary(content: str, genotype: str) -> str | None:
    """Find per-genotype summary from {{Genotype|rs...|geno||summary=text}} blocks."""
    if not content or not genotype:
        return None
    for var in genotype_to_snpedia(genotype):
        escaped = re.escape(var)
        m = re.search(
            r'\{\{Genotype[^}]*' + escaped + r'[^}]*\|summary\s*=\s*([^\|\n\}]+)',
            content, re.IGNORECASE
        )
        if m:
            return m.group(1).strip()
    return None


def clean_wiki_text(content: str, max_len: int = 1000) -> str:
    """Strip wiki markup to plain readable text."""
    if not content:
        return ""
    text = re.sub(r'\{\{.*?\}\}', ' ', content, flags=re.DOTALL)
    text = re.sub(r'\[\[(?:[^\]|]*\|)?([^\]]+)\]\]', r'\1', text)
    text = re.sub(r'\s+', ' ', text).strip()
    return text[:max_len]


# UPDATED FROM EDA INSIGHTS ────────────────────────────────────────────────────

def parse_rsnum_fields(content: str) -> dict:
    """Extract all key=value pairs from the {{Rsnum}} template block."""
    if not content:
        return {}
    m = re.search(r'\{\{Rsnum\s*\n(.*?)\}\}', content, re.DOTALL | re.IGNORECASE)
    if not m:
        return {}
    fields = {}
    for line in m.group(1).splitlines():
        kv = re.match(r'\s*\|(\w+)\s*=\s*(.+)', line)
        if kv:
            fields[kv.group(1).strip()] = kv.group(2).strip()
    return fields


def extract_plain_summary(content: str, max_len: int = 1500) -> str:
    """
    Extract the human-readable article body — plain text between template blocks.
    This is the richest field for LLM context in the DNA Chat tool.
    """
    if not content:
        return ""
    text = re.sub(r'\{\{.*?\}\}', ' ', content, flags=re.DOTALL)
    text = re.sub(r'\[\[(?:[^\]|]*\|)?([^\]]+)\]\]', r'\1', text)
    text = re.sub(r'\s+', ' ', text).strip()
    return text[:max_len]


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


# ─── Step 2: ClinVar — UPDATED FROM EDA INSIGHTS (added review_stars) ────────
def build_clinvar(conn: sqlite3.Connection, rs_set: set, log=print) -> None:
    """Collect all rows first → INSERT OR REPLACE to avoid duplicate rsid error."""
    log("\n[2/6] Processing ClinVar variant_summary...")
    t0 = time.time()

    conn.execute("DROP TABLE IF EXISTS my_clinvar")
    conn.execute("""
        CREATE TABLE my_clinvar (
            rsid            TEXT PRIMARY KEY,
            variation_id    INTEGER,
            clnsig          TEXT,
            review_status   TEXT,
            review_stars    INTEGER,
            gene            TEXT,
            phenotypes      TEXT,
            chromosome      TEXT,
            position        INTEGER,
            clnvc           TEXT,
            clinvar_url     TEXT
        )
    """)

    usecols = ['RS# (dbSNP)', 'VariationID', 'ClinicalSignificance', 'ReviewStatus',
               'GeneSymbol', 'PhenotypeList', 'Chromosome', 'PositionVCF', 'Type']

    all_rows = []
    seen = set()
    chunksize = 200_000
    processed_chunks = 0

    for chunk in pd.read_csv(CLINVAR_SUMMARY, compression='gzip', sep='\t',
                             usecols=usecols, chunksize=chunksize, low_memory=False):
        processed_chunks += 1
        chunk = chunk.copy()

        chunk['rsid'] = 'rs' + chunk['RS# (dbSNP)'].astype(str).str.replace(r'\.0$', '', regex=True)
        chunk = chunk[chunk['rsid'].str.startswith('rs') & chunk['rsid'].isin(rs_set)]

        if chunk.empty:
            continue

        sig_mask = chunk['ClinicalSignificance'].astype(str).str.contains(
            'Pathogenic|Likely pathogenic|drug response|Risk factor', case=False, na=False)
        rev_mask = chunk['ReviewStatus'].astype(str).str.contains(
            'criteria provided|expert panel|practice guideline', case=False, na=False)
        chunk = chunk[sig_mask & rev_mask]

        if chunk.empty:
            continue

        chunk = chunk.rename(columns={
            'VariationID': 'variation_id',
            'ClinicalSignificance': 'clnsig',
            'ReviewStatus': 'review_status',
            'GeneSymbol': 'gene',
            'PhenotypeList': 'phenotypes',
            'Chromosome': 'chromosome',
            'PositionVCF': 'position',
            'Type': 'clnvc'
        })
        chunk['variation_id'] = pd.to_numeric(chunk['variation_id'], errors='coerce').astype('Int64')
        chunk['position']     = pd.to_numeric(chunk['position'],     errors='coerce').astype('Int64')
        chunk['clinvar_url']  = ("https://www.ncbi.nlm.nih.gov/clinvar/variation/"
                                 + chunk['variation_id'].astype(str) + "/")
        # UPDATED FROM EDA INSIGHTS: compute 0–4 quality stars from ReviewStatus
        chunk['review_stars'] = chunk['review_status'].apply(parse_review_stars)

        cols = ['rsid', 'variation_id', 'clnsig', 'review_status', 'review_stars',
                'gene', 'phenotypes', 'chromosome', 'position', 'clnvc', 'clinvar_url']

        for _, row in chunk[cols].iterrows():
            r = row['rsid']
            if r not in seen:
                seen.add(r)
                all_rows.append(tuple(row))

    if all_rows:
        conn.executemany(
            "INSERT OR REPLACE INTO my_clinvar VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            all_rows
        )
        inserted = len(all_rows)
    else:
        inserted = 0

    conn.execute("CREATE INDEX IF NOT EXISTS idx_clinvar_rsid ON my_clinvar(rsid)")
    conn.commit()
    log(f"    Done: {inserted:,} ClinVar variants inserted (from {processed_chunks} chunks)  [{time.time()-t0:.1f}s]")


# ─── Step 3: SNPedia — UPDATED FROM EDA INSIGHTS (new columns + real parsers) ─
def build_snpedia(conn: sqlite3.Connection, rs_set: set, log=print) -> None:
    log("\n[3/6] Processing SNPedia...")
    t0 = time.time()

    conn.execute("DROP TABLE IF EXISTS my_snpedia")
    conn.execute("""
        CREATE TABLE my_snpedia (
            rsid             TEXT PRIMARY KEY,
            magnitude        REAL,
            repute           TEXT,
            summary          TEXT,
            gene             TEXT,
            pmids            TEXT,
            content          TEXT,
            gene_rsnum       TEXT,
            chromosome_rsnum TEXT,
            position_rsnum   INTEGER,
            gmaf             TEXT,
            plain_summary    TEXT,
            geno1            TEXT,
            geno2            TEXT,
            geno3            TEXT
        )
    """)

    snp_conn = sqlite3.connect(SNPEDIA_DB)
    rs_list = sorted(rs_set)
    inserted = 0
    CHUNK = 900

    for i in range(0, len(rs_list), CHUNK):
        chunk = rs_list[i:i + CHUNK]
        placeholders = ",".join("?" * len(chunk))
        rows = snp_conn.execute(
            f"SELECT rsid, content FROM snps WHERE LOWER(rsid) IN ({placeholders})",
            chunk
        ).fetchall()

        batch = []
        for snp_rsid, content in rows:
            if not content:
                continue
            rsid_lower = snp_rsid.lower()
            magnitude  = extract_magnitude(content)
            repute     = extract_repute(content)
            summary    = extract_summary(content)
            gene       = extract_gene(content)
            pmids      = extract_pmids(content)
            cleaned    = clean_wiki_text(content, max_len=1500)

            # UPDATED FROM EDA INSIGHTS: parse {{Rsnum}} fields + plain article summary
            rsnum       = parse_rsnum_fields(content)
            gene_rsnum  = rsnum.get('Gene') or rsnum.get('Gene_s')
            chrom_rsnum = rsnum.get('Chromosome')
            try:
                pos_rsnum = int(rsnum['position']) if rsnum.get('position') else None
            except (ValueError, TypeError):
                pos_rsnum = None
            gmaf       = rsnum.get('GMAF')
            plain_summ = extract_plain_summary(content, max_len=1500)
            geno1      = rsnum.get('geno1')
            geno2      = rsnum.get('geno2')
            geno3      = rsnum.get('geno3')

            batch.append((
                rsid_lower, magnitude, repute, summary, gene, pmids, cleaned,
                gene_rsnum, chrom_rsnum, pos_rsnum, gmaf, plain_summ,
                geno1, geno2, geno3
            ))

        if batch:
            conn.executemany(
                "INSERT OR REPLACE INTO my_snpedia VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                batch
            )
            conn.commit()
            inserted += len(batch)

        if i % 50_000 == 0 and i > 0:
            log(f"    Processed {i:,} rsIDs… matched {inserted:,}")

    snp_conn.close()
    log(f"    Done: {inserted:,} SNPedia entries matched  [{time.time()-t0:.1f}s]")


# ─── Step 4: ClinPGx (unchanged) ──────────────────────────────────────────────
def build_clinpgx(conn: sqlite3.Connection, rs_set: set, log=print) -> None:
    log("\n[4/6] Processing ClinPGx...")
    t0 = time.time()

    conn.execute("""
        CREATE TABLE IF NOT EXISTS my_clinpgx (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            rsid            TEXT,
            user_genotype   TEXT,
            gene            TEXT,
            drugs           TEXT,
            phenotypes      TEXT,
            evidence_level  TEXT,
            annotation_text TEXT,
            allele_function TEXT,
            pmids           TEXT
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
    evidence_df = pd.read_csv(CLINPGX_EVIDENCE, sep="\t", dtype=str).fillna("")

    ev_pmids = evidence_df[evidence_df["PMID"] != ""]
    pmids_grouped = ev_pmids.groupby("Summary Annotation ID")["PMID"].apply(
        lambda x: ",".join(x.unique())
    ).reset_index()

    rsids_str = "','".join(ann_df["rsid"].unique())
    user_genome_df = pd.read_sql(f"SELECT rsid, genotype FROM genome WHERE rsid IN ('{rsids_str}')", conn)
    user_genotypes = dict(zip(user_genome_df["rsid"], user_genome_df["genotype"]))

    rows = []
    pmid_map = dict(zip(pmids_grouped["Summary Annotation ID"], pmids_grouped["PMID"]))

    for _, ann_row in ann_df.iterrows():
        rsid = ann_row["rsid"]
        ann_id = ann_row["Summary Annotation ID"]
        user_gt = user_genotypes.get(rsid, "")
        if not user_gt:
            continue

        gene = ann_row["Gene"]
        drugs = ann_row["Drug(s)"]
        phenotypes = ann_row["Phenotype(s)"]
        evidence_level = ann_row["Level of Evidence"]
        pmids = pmid_map.get(ann_id, "")

        matched_alleles = alleles_df[alleles_df["Summary Annotation ID"] == ann_id]

        annotation_text = ""
        allele_function = ""

        if not matched_alleles.empty:
            user_alleles = set(user_gt)
            best_match = None
            for _, al_row in matched_alleles.iterrows():
                row_gt = al_row["Genotype/Allele"].replace("/", "").replace(";", "").replace(" ", "")
                if set(row_gt) == user_alleles and len(row_gt) == len(user_gt):
                    best_match = al_row
                    break
            if best_match is not None:
                annotation_text = best_match["Annotation Text"]
                allele_function = best_match.get("Allele Function", "")
            else:
                annotation_text = matched_alleles.iloc[0]["Annotation Text"]
                allele_function = matched_alleles.iloc[0].get("Allele Function", "")

        rows.append((
            rsid, user_gt, gene, drugs, phenotypes,
            evidence_level, annotation_text, allele_function, pmids
        ))

    conn.executemany(
        "INSERT INTO my_clinpgx (rsid, user_genotype, gene, drugs, phenotypes, evidence_level, annotation_text, allele_function, pmids) "
        "VALUES (?,?,?,?,?,?,?,?,?)",
        rows
    )
    conn.commit()
    log(f"    Done: {len(rows):,} ClinPGx rows inserted  [{time.time()-t0:.1f}s]")


# ─── Step 5: my_variants — UPDATED FROM EDA INSIGHTS (new denormalized cols) ──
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
            cv.clnsig,
            cv.gene         AS cv_gene,
            cv.phenotypes   AS cv_disease,
            NULL            AS cv_pmids,
            cv.clinvar_url  AS cv_url,
            cv.review_stars,
            sp.magnitude,
            sp.repute,
            sp.summary      AS snp_summary,
            sp.gene         AS snp_gene,
            sp.gene_rsnum,
            sp.plain_summary,
            sp.gmaf,
            CASE WHEN cp.cnt > 0 THEN 1 ELSE 0 END AS has_drug_interaction,
            cp.allele_function
        FROM genome g
        LEFT JOIN my_clinvar cv ON g.rsid = cv.rsid
        LEFT JOIN my_snpedia sp ON g.rsid = sp.rsid
        LEFT JOIN (
            SELECT rsid,
                   COUNT(*) AS cnt,
                   GROUP_CONCAT(allele_function, '; ') AS allele_function
            FROM my_clinpgx GROUP BY rsid
        ) cp ON g.rsid = cp.rsid
        WHERE cv.rsid IS NOT NULL
           OR sp.rsid IS NOT NULL
           OR cp.rsid IS NOT NULL
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_mv_rsid ON my_variants(rsid)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_mv_clnsig ON my_variants(clnsig)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_mv_magnitude ON my_variants(magnitude)")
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
            cp.user_genotype AS genotype,
            cp.gene,
            cp.drugs,
            cp.phenotypes,
            cp.evidence_level,
            cp.annotation_text,
            cp.allele_function,
            cp.pmids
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
        SELECT rsid, genotype, cv_gene AS gene, clnsig, cv_disease AS disease, cv_pmids AS pmids, cv_url AS clinvar_url
        FROM my_variants
        WHERE clnsig IS NOT NULL
        ORDER BY
            CASE
                WHEN clnsig LIKE '%Pathogenic%' THEN 1
                WHEN clnsig LIKE '%risk_factor%' THEN 2
                WHEN clnsig LIKE '%drug_response%' THEN 3
                ELSE 4
            END
    """)

    conn.execute("DROP VIEW IF EXISTS my_snpedia_hits")
    conn.execute("""
        CREATE VIEW my_snpedia_hits AS
        SELECT rsid, genotype, snp_gene AS gene, magnitude, repute, snp_summary AS summary
        FROM my_variants
        WHERE magnitude IS NOT NULL
        ORDER BY magnitude DESC
    """)

    conn.commit()
    log("\n    Views created: my_drug_interactions, my_pathogenic_variants, my_snpedia_hits")


# ─── Run build ────────────────────────────────────────────────────────────────
def run_build(genome_csv: Path = None, log=print) -> None:
    csv_path = Path(genome_csv) if genome_csv else GENOME_CSV

    log("=" * 60)
    log("DNA Analysis Database Builder")
    log("=" * 60)

    required = {"Genome CSV": csv_path, "ClinVar Summary": CLINVAR_SUMMARY,
                "SNPedia DB": SNPEDIA_DB, "ClinPGx Ann": CLINPGX_ANN,
                "ClinPGx Alleles": CLINPGX_ALLELES, "ClinPGx Ev": CLINPGX_EVIDENCE}
    for name, p in required.items():
        if not p.exists():
            log(f"ERROR: Missing {name}: {p}")
            raise FileNotFoundError(f"Missing {name}: {p}")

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
