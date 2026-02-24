import pandas as pd
import sqlite3
import os
from pathlib import Path
import matplotlib.pyplot as plt

# Dynamic paths based on script location
SCRIPT_DIR = Path(__file__).parent.resolve()
DATA_DIR   = SCRIPT_DIR / ".." / "data" / "raw" / "summaryAnnotations"
OUTPUT_DIR = SCRIPT_DIR / ".." / "output"
DB_DIR     = SCRIPT_DIR / ".." / "db"
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
DB_DIR.mkdir(parents=True, exist_ok=True)


def main():
    print("\n" + "="*80)
    print("EXPLORATORY DATA ANALYSIS - ClinPGx Summary Annotations")
    print("="*80)

    if not DATA_DIR.exists():
        print(f"❌ Directory not found: {DATA_DIR}")
        print("   Download summaryAnnotations.zip from PharmGKB and extract there.")
        return

    db_path = DB_DIR / "clinpgx_summary.db"
    conn = sqlite3.connect(db_path)
    print(f"📁 EDA database: {db_path}\n")

    files_to_process = [
        "summary_annotations.tsv",
        "summary_ann_alleles.tsv",
        "summary_ann_evidence.tsv",
        "summary_ann_history.tsv",
    ]

    for file_name in files_to_process:
        file_path = DATA_DIR / file_name
        if not file_path.exists():
            print(f"⚠️  File not found: {file_name}")
            continue

        print(f"--- Processing {file_name} ---")
        try:
            df = pd.read_csv(file_path, sep='\t', low_memory=False)
            table_name = file_name.replace('.tsv', '')
            df.to_sql(table_name, conn, if_exists='replace', index=False)
            print(f"✓ Saved {len(df):,} rows × {len(df.columns)} cols → table '{table_name}'")
            print(f"  Columns: {', '.join(df.columns)}")

            if table_name == 'summary_annotations':
                if 'Level of Evidence' in df.columns:
                    print("\n> Level of Evidence Distribution:")
                    print(df['Level of Evidence'].value_counts(dropna=False).to_string())
                if 'Phenotype Category' in df.columns:
                    print("\n> Phenotype Category Distribution:")
                    print(df['Phenotype Category'].value_counts(dropna=False).to_string())
                if 'Drug(s)' in df.columns:
                    print("\n> Top 15 Drugs:")
                    print(df['Drug(s)'].value_counts().head(15).to_string())

            elif table_name == 'summary_ann_alleles':
                if 'Allele Function' in df.columns:
                    print("\n> Allele Function Distribution:")
                    print(df['Allele Function'].value_counts(dropna=False).to_string())
                if 'Annotation Text' in df.columns:
                    non_null = df['Annotation Text'].notna().sum()
                    pct = non_null / len(df) * 100
                    print(f"\n> Annotation Text: {non_null:,}/{len(df):,} rows have text ({pct:.1f}%)")
                    sample = df[df['Annotation Text'].notna()]['Annotation Text'].iloc[0]
                    print(f"  Sample: {sample[:300]}")
                if 'Summary Annotation ID' in df.columns:
                    print(f"\n> Unique annotation IDs in alleles table: "
                          f"{df['Summary Annotation ID'].nunique():,}")

            elif table_name == 'summary_ann_evidence':
                if 'Evidence Type' in df.columns:
                    print("\n> Evidence Type Distribution:")
                    print(df['Evidence Type'].value_counts(dropna=False).to_string())

            print("\n> First Record Sample:")
            print(df.head(1).T.to_string(header=False))
            print("-"*80 + "\n")

        except Exception as e:
            print(f"❌ Error processing {file_name}: {e}")

    # === CSV Export ===
    print("="*50)
    print("📄 CSV SUMMARY EXPORT")
    print("="*50)

    csv_path = None
    try:
        df_ann    = pd.read_sql("SELECT * FROM summary_annotations",  conn)
        df_allele = pd.read_sql("SELECT * FROM summary_ann_alleles",  conn)

        rows = []

        if 'Level of Evidence' in df_ann.columns:
            for val, cnt in df_ann['Level of Evidence'].value_counts(dropna=False).items():
                rows.append({'file': 'summary_annotations', 'column': 'Level of Evidence',
                             'value': str(val), 'count': int(cnt),
                             'pct': round(cnt / len(df_ann) * 100, 2)})

        if 'Phenotype Category' in df_ann.columns:
            for val, cnt in df_ann['Phenotype Category'].value_counts(dropna=False).head(20).items():
                rows.append({'file': 'summary_annotations', 'column': 'Phenotype Category',
                             'value': str(val), 'count': int(cnt),
                             'pct': round(cnt / len(df_ann) * 100, 2)})

        if 'Drug(s)' in df_ann.columns:
            for val, cnt in df_ann['Drug(s)'].value_counts().head(20).items():
                rows.append({'file': 'summary_annotations', 'column': 'Drug(s)',
                             'value': str(val), 'count': int(cnt),
                             'pct': round(cnt / len(df_ann) * 100, 2)})

        if 'Allele Function' in df_allele.columns:
            for val, cnt in df_allele['Allele Function'].value_counts(dropna=False).items():
                rows.append({'file': 'summary_ann_alleles', 'column': 'Allele Function',
                             'value': str(val), 'count': int(cnt),
                             'pct': round(cnt / len(df_allele) * 100, 2)})

        if 'Annotation Text' in df_allele.columns:
            non_null = int(df_allele['Annotation Text'].notna().sum())
            rows.append({'file': 'summary_ann_alleles', 'column': 'Annotation Text',
                         'value': 'has_text', 'count': non_null,
                         'pct': round(non_null / len(df_allele) * 100, 2)})

        csv_path = OUTPUT_DIR / 'clinpgx_key_columns.csv'
        pd.DataFrame(rows).to_csv(csv_path, index=False)
        print(f"✅ Saved: {csv_path}")

    except Exception as e:
        print(f"❌ CSV export failed: {e}")

    # === Chart ===
    try:
        df_ann = pd.read_sql("SELECT * FROM summary_annotations", conn)
        if 'Level of Evidence' in df_ann.columns:
            counts = df_ann['Level of Evidence'].value_counts().sort_index()
            plt.figure(figsize=(10, 6))
            counts.plot(kind='bar', color='#6c63ff', edgecolor='black', alpha=0.8)
            plt.title('ClinPGx — Annotations by Level of Evidence', fontsize=14, fontweight='bold')
            plt.xlabel('Level of Evidence', fontsize=12, fontweight='bold')
            plt.ylabel('Number of Annotations', fontsize=12, fontweight='bold')
            plt.grid(axis='y', linestyle='--', alpha=0.7)
            plt.xticks(rotation=0)
            for i, v in enumerate(counts):
                plt.text(i, v + counts.max() * 0.01, str(v), ha='center')
            plt.tight_layout()
            chart_path = OUTPUT_DIR / 'clinpgx_evidence_levels.png'
            plt.savefig(chart_path, dpi=150, bbox_inches='tight')
            print(f"✅ Chart saved: {chart_path}")
    except Exception as e:
        print(f"Could not generate chart: {e}")

    # === Schema Recommendation ===
    print("\n" + "="*80)
    print("📐 SCHEMA RECOMMENDATION  →  TABLE: my_clinpgx")
    print("="*80)
    schema = [
        ("id",              "INTEGER PRIMARY KEY AUTOINCREMENT", ""),
        ("rsid",            "TEXT",    ""),
        ("user_genotype",   "TEXT",    "genotype observed in this person's genome"),
        ("gene",            "TEXT",    "from summary_annotations.Gene"),
        ("drugs",           "TEXT",    "from summary_annotations.Drug(s)"),
        ("phenotypes",      "TEXT",    "from summary_annotations.Phenotype(s)"),
        ("evidence_level",  "TEXT",    "1A/1B/2A/2B/3/4 — sort by this first"),
        ("annotation_text", "TEXT",    "← from summary_ann_alleles.Annotation Text (per-genotype text)"),
        ("allele_function", "TEXT",    "← from summary_ann_alleles.Allele Function"),
        ("pmids",           "TEXT",    "from summary_ann_evidence.PMID"),
    ]
    for col, dtype, note in schema:
        print(f"  {col:<20} {dtype:<40} {note}")
    print()
    print("  JOIN KEY:  summary_annotations.Summary Annotation ID")
    print("             ↕  summary_ann_alleles.Summary Annotation ID")
    print("  Match allele by: Genotype/Allele column ↔ user genotype")
    print("  annotation_text + allele_function are per-genotype — most valuable for LLM context.")

    conn.close()
    print(f"\n🎉 Done! EDA database: {db_path}")
    if csv_path:
        print(f"   CSV summary:       {csv_path}")


if __name__ == "__main__":
    main()
