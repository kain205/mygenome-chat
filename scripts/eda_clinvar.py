import pandas as pd
import sqlite3
import re
import os
from pathlib import Path
import matplotlib.pyplot as plt

# Dynamic paths based on script location
SCRIPT_DIR = Path(__file__).parent.resolve()
DATA_DIR   = SCRIPT_DIR / ".." / "data" / "raw"
OUTPUT_DIR = SCRIPT_DIR / ".." / "output"
DB_DIR     = SCRIPT_DIR / ".." / "db"
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
DB_DIR.mkdir(parents=True, exist_ok=True)


def main():
    print("\n" + "="*80)
    print("EXPLORATORY DATA ANALYSIS - ClinVar (variant_summary)")
    print("="*80)

    variant_summary_gz = DATA_DIR / "variant_summary.txt.gz"
    if not variant_summary_gz.exists():
        print(f"❌ File not found: {variant_summary_gz}")
        print("   Download from: https://ftp.ncbi.nlm.nih.gov/pub/clinvar/tab_delimited/")
        return

    db_path = DB_DIR / "clinvar_eda.db"
    conn = sqlite3.connect(db_path)
    print(f"📁 EDA database: {db_path}\n")

    # --- Build / reuse EDA table ---
    expected_cols = ['rsid', 'clnsig', 'clnvc', 'chromosome', 'position',
                     'gene', 'phenotypes', 'review_status']
    cursor = conn.cursor()
    cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='clinvar_annotations'")
    table_exists = cursor.fetchone() is not None

    rebuild = True
    if table_exists:
        existing_cols = [row[1] for row in cursor.execute(
            "PRAGMA table_info(clinvar_annotations)").fetchall()]
        if all(col in existing_cols for col in expected_cols):
            count = pd.read_sql("SELECT COUNT(*) as c FROM clinvar_annotations", conn).iloc[0]['c']
            print(f"✓ Table exists with {count:,} records — skipping rebuild.")
            print("   Delete clinvar_eda.db to force rebuild.")
            rebuild = False
        else:
            print("⚠️  Table missing expected columns → rebuilding...")

    if rebuild:
        print(f"🔄 Parsing {variant_summary_gz.name} (2–4 min)...")
        conn.execute("DROP TABLE IF EXISTS clinvar_annotations")

        usecols = ['RS# (dbSNP)', 'Type', 'ClinicalSignificance',
                   'Chromosome', 'PositionVCF', 'GeneSymbol',
                   'PhenotypeList', 'ReviewStatus']
        chunksize = 200_000
        inserted = 0

        for chunk in pd.read_csv(variant_summary_gz, compression='gzip', sep='\t',
                                  usecols=usecols, chunksize=chunksize, low_memory=False):
            chunk = chunk[chunk['RS# (dbSNP)'] != -1].copy()
            chunk = chunk[chunk['RS# (dbSNP)'].notna()].copy()
            chunk = chunk.rename(columns={
                'RS# (dbSNP)': 'rsid', 'ClinicalSignificance': 'clnsig',
                'Type': 'clnvc', 'Chromosome': 'chromosome',
                'PositionVCF': 'position', 'GeneSymbol': 'gene',
                'PhenotypeList': 'phenotypes', 'ReviewStatus': 'review_status'
            })
            chunk['rsid'] = 'rs' + chunk['rsid'].astype(str).str.replace(r'\.0$', '', regex=True)
            chunk.to_sql('clinvar_annotations', conn, if_exists='append', index=False)
            inserted += len(chunk)
            print(f"    Inserted {inserted:,} variants...")

        conn.execute("CREATE INDEX IF NOT EXISTS idx_clinvar_rsid ON clinvar_annotations(rsid)")
        print(f"✅ Saved {inserted:,} variants to 'clinvar_annotations'")

    # === EDA ===
    print("\n" + "="*50)
    print("📊 EXPLORATORY DATA ANALYSIS")
    print("="*50)

    df = pd.read_sql(
        "SELECT clnsig, clnvc, gene, review_status FROM clinvar_annotations LIMIT 6000000", conn)
    total = len(df)
    print(f"📈 Total variants analysed: {total:,}\n")

    def clean_sig(x):
        if not isinstance(x, str): return None
        return x.split(',')[0].split('/')[0].strip()

    cleaned_sig  = df['clnsig'].apply(clean_sig)
    clnsig_top15 = cleaned_sig.value_counts().head(15)
    print("> Top 15 Clinical Significances:")
    print(clnsig_top15.to_string())

    print("\n> Top 10 Variant Types:")
    print(df['clnvc'].value_counts().head(10).to_string())

    gene_col   = df[df['gene'].notna() & (df['gene'] != '-1')]['gene']
    gene_top15 = gene_col.value_counts().head(15)
    print("\n> Top 15 Genes:")
    print(gene_top15.to_string())

    # Review Stars — NCBI 0–4 star scheme
    def parse_review_stars(rs):
        if not isinstance(rs, str): return 0
        rs = rs.lower()
        if 'practice guideline' in rs or 'reviewed by expert panel' in rs: return 4
        if 'multiple submitters, no conflicts' in rs: return 3
        if 'conflicting interpretations' in rs or 'conflicting classifications' in rs: return 2
        if 'single submitter' in rs: return 1
        return 0

    df['review_stars'] = df['review_status'].apply(parse_review_stars)
    stars_dist = df['review_stars'].value_counts().sort_index()
    print("\n> Review Stars Distribution (0 = no assertion … 4 = expert/guideline):")
    print(stars_dist.to_string())

    # === CSV Export ===
    print("\n" + "="*50)
    print("📄 CSV SUMMARY EXPORT")
    print("="*50)

    rows = []
    for sig, cnt in cleaned_sig.value_counts().head(20).items():
        rows.append({'category': 'clnsig', 'value': str(sig),
                     'count': cnt, 'pct': round(cnt / total * 100, 2)})
    for gene, cnt in gene_top15.items():
        rows.append({'category': 'gene', 'value': gene,
                     'count': cnt, 'pct': round(cnt / total * 100, 2)})
    for stars, cnt in stars_dist.items():
        rows.append({'category': 'review_stars', 'value': f'{stars} stars',
                     'count': int(cnt), 'pct': round(cnt / total * 100, 2)})

    csv_path = OUTPUT_DIR / 'clinvar_summary.csv'
    pd.DataFrame(rows).to_csv(csv_path, index=False)
    print(f"✅ Saved: {csv_path}")

    # === Chart ===
    try:
        top10 = cleaned_sig.value_counts().head(10)
        plt.figure(figsize=(14, 8))
        top10.plot(kind='bar', color='#4ca1af', edgecolor='black')
        plt.title('ClinVar — Top 10 Clinical Significances', fontsize=16, fontweight='bold')
        plt.xlabel('Clinical Significance', fontsize=12, fontweight='bold')
        plt.ylabel('Number of Variants', fontsize=12, fontweight='bold')
        plt.xticks(rotation=45, ha='right')
        for i, v in enumerate(top10):
            plt.text(i, v + 10000, f"{v:,}", ha='center', fontsize=10)
        plt.tight_layout()
        chart_path = OUTPUT_DIR / 'clinvar_top_significances.png'
        plt.savefig(chart_path, dpi=150, bbox_inches='tight')
        print(f"✅ Chart saved: {chart_path}")
    except Exception as e:
        print(f"Could not generate chart: {e}")

    # === Schema Recommendation ===
    print("\n" + "="*80)
    print("📐 SCHEMA RECOMMENDATION  →  TABLE: my_clinvar")
    print("="*80)
    schema = [
        ("rsid",          "TEXT PRIMARY KEY", ""),
        ("variation_id",  "INTEGER",          ""),
        ("clnsig",        "TEXT",             ""),
        ("review_status", "TEXT",             ""),
        ("review_stars",  "INTEGER",          "← NEW: 0–4 stars from ReviewStatus"),
        ("gene",          "TEXT",             ""),
        ("phenotypes",    "TEXT",             ""),
        ("chromosome",    "TEXT",             ""),
        ("position",      "INTEGER",          ""),
        ("clnvc",         "TEXT",             ""),
        ("clinvar_url",   "TEXT",             ""),
    ]
    for col, dtype, note in schema:
        print(f"  {col:<20} {dtype:<25} {note}")
    print("\n  NOTE: review_stars enables quality-based sorting/filtering.")
    print(f"  Stars distribution in this dataset: {dict(stars_dist)}")

    conn.close()
    print(f"\n🎉 Done! EDA database: {db_path}")
    print(f"   CSV summary:       {csv_path}")


if __name__ == "__main__":
    main()
