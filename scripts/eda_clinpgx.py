"""
EDA & raw database builder for all ClinPGx TSV files.
Loads every file as-is (no transformation) so you can see
exactly what's in data/raw/clinpgx/.

Output DB: db/clinpgx_raw.db
Tables:
  clinical_variants      ← clinicalVariants/clinicalVariants.tsv
  summary_annotations    ← summaryAnnotations/summary_annotations.tsv
  summary_ann_alleles    ← summaryAnnotations/summary_ann_alleles.tsv
  summary_ann_evidence   ← summaryAnnotations/summary_ann_evidence.tsv
  summary_ann_history    ← summaryAnnotations/summary_ann_history.tsv
"""

import pandas as pd
import sqlite3
from pathlib import Path

SCRIPT_DIR = Path(__file__).parent.resolve()
BASE_DIR   = SCRIPT_DIR / ".." / "data" / "raw" / "clinpgx"
DB_PATH    = SCRIPT_DIR / ".." / "db" / "clinpgx_raw.db"

(SCRIPT_DIR / ".." / "db").mkdir(parents=True, exist_ok=True)

FILES = [
    ("clinical_variants",   BASE_DIR / "clinicalVariants"   / "clinicalVariants.tsv"),
    ("summary_annotations", BASE_DIR / "summaryAnnotations" / "summary_annotations.tsv"),
    ("summary_ann_alleles", BASE_DIR / "summaryAnnotations" / "summary_ann_alleles.tsv"),
    ("summary_ann_evidence",BASE_DIR / "summaryAnnotations" / "summary_ann_evidence.tsv"),
    # summary_ann_history  → audit trail only, no variant data
    # drug_labels_by_gene  → gene-level only, no rsIDs
    ("relationships",       BASE_DIR / "relationships"      / "relationships.tsv"),
    ("drug_labels",         BASE_DIR / "drugLabels"         / "drugLabels.tsv"),
    ("occurrences",         BASE_DIR / "occurrences"        / "occurrences.tsv"),
    ("var_drug_ann",        BASE_DIR / "variantAnnotations" / "var_drug_ann.tsv"),
    ("var_fa_ann",          BASE_DIR / "variantAnnotations" / "var_fa_ann.tsv"),
    ("var_pheno_ann",       BASE_DIR / "variantAnnotations" / "var_pheno_ann.tsv"),
    # study_parameters → no rsIDs, only statistical metadata
]


def sep(title="", char="=", width=80):
    if title:
        print(f"\n{char*4} {title} {char*(width - len(title) - 6)}")
    else:
        print(char * width)


def load_and_inspect(table_name: str, file_path: Path, conn: sqlite3.Connection):
    sep(f"TABLE: {table_name}")
    if not file_path.exists():
        print(f"  ❌ File not found: {file_path}")
        return None

    df = pd.read_csv(file_path, sep="\t", low_memory=False, keep_default_na=False, na_values=[""])
    df.to_sql(table_name, conn, if_exists="replace", index=False)

    print(f"  File   : {file_path.name}")
    print(f"  Rows   : {len(df):,}")
    print(f"  Columns: {len(df.columns)}")

    # Schema
    print("\n  COLUMNS (name | dtype | non-null | unique | sample values)")
    print("  " + "-"*76)
    for col in df.columns:
        non_null = df[col].notna().sum()
        n_unique = df[col].nunique(dropna=True)
        samples  = df[col].dropna().unique()[:3]
        sample_s = " | ".join(str(s)[:40] for s in samples)
        print(f"  {col:<35} {str(df[col].dtype):<8} {non_null:>6}/{len(df):<6} u={n_unique:<6} e.g.: {sample_s}")

    # Value distribution for low-cardinality columns (<=30 unique non-null)
    print("\n  VALUE DISTRIBUTIONS (columns with <=30 unique values)")
    print("  " + "-"*76)
    printed_any = False
    for col in df.columns:
        n_unique = df[col].nunique(dropna=True)
        if 0 < n_unique <= 30:
            counts = df[col].value_counts(dropna=False)
            print(f"\n  [{col}]")
            for val, cnt in counts.items():
                pct = cnt / len(df) * 100
                print(f"    {str(val):<45} {cnt:>6}  ({pct:5.1f}%)")
            printed_any = True
    if not printed_any:
        print("  (none — all columns have >30 unique values)")

    # Sample rows
    #print("\n  FIRST 3 ROWS (transposed)")
    #print("  " + "-"*76)
    #for i, row in df.head(3).iterrows():
    #    print(f"\n  -- Row {i} --")
    #    for col, val in row.items():
    #        print(f"    {col:<35}: {str(val)[:80]}")

    return df


def main():
    sep("ClinPGx RAW DATABASE BUILDER", char="=")
    print(f"  DB: {DB_PATH.resolve()}")

    conn = sqlite3.connect(DB_PATH)

    tables = {}
    for table_name, file_path in FILES:
        df = load_and_inspect(table_name, file_path, conn)
        if df is not None:
            tables[table_name] = df

    # Cross-table join health check
    if "summary_annotations" in tables and "summary_ann_alleles" in tables:
        sep("JOIN HEALTH CHECK", char="-")
        ann_ids   = set(tables["summary_annotations"]["Summary Annotation ID"].dropna().astype(str))
        allele_ids= set(tables["summary_ann_alleles"]["Summary Annotation ID"].dropna().astype(str))
        print(f"  summary_annotations IDs    : {len(ann_ids):,}")
        print(f"  summary_ann_alleles IDs    : {len(allele_ids):,}")
        print(f"  Matched (inner join)       : {len(ann_ids & allele_ids):,}")
        print(f"  Only in annotations        : {len(ann_ids - allele_ids):,}")
        print(f"  Only in alleles            : {len(allele_ids - ann_ids):,}")

    conn.close()
    sep("DONE")
    print(f"  DB saved to: {DB_PATH.resolve()}")
    print(f"  Tables     : {', '.join(t for t, _ in FILES)}")


if __name__ == "__main__":
    main()
