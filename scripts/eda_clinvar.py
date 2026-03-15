"""
EDA & raw database builder for ClinVar data.
Loads every file as-is (no transformation) so you can see
exactly what's in data/raw/clinvar/.

Output DB: db/clinvar_raw.db
Tables:
  clinvar_vcf      <- clinvar/clinvar.vcf.gz          (VCF; INFO kept as raw string)
  variant_summary  <- clinvar/variant_summary.txt.gz  (tab-delimited)
"""

import gzip
import pandas as pd
import sqlite3
from pathlib import Path

SCRIPT_DIR = Path(__file__).parent.resolve()
BASE_DIR   = SCRIPT_DIR / ".." / "data" / "raw" / "clinvar"
DB_PATH    = SCRIPT_DIR / ".." / "db" / "clinvar_raw.db"

(SCRIPT_DIR / ".." / "db").mkdir(parents=True, exist_ok=True)

# (table_name, file_path, format)
FILES = [
    ("clinvar_vcf",     BASE_DIR / "clinvar.vcf.gz",         "vcf"),
    ("variant_summary", BASE_DIR / "variant_summary.txt.gz", "tsv"),
]


def sep(title="", char="=", width=80):
    if title:
        print(f"\n{char*4} {title} {char*(width - len(title) - 6)}")
    else:
        print(char * width)


def load_vcf(file_path: Path) -> pd.DataFrame:
    """Parse a gzipped VCF: skip ## meta-lines, use #CHROM as header."""
    header = None
    rows = []
    with gzip.open(file_path, "rt", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if line.startswith("##"):
                continue
            if line.startswith("#CHROM"):
                header = line.lstrip("#").strip().split("\t")
                continue
            if header is None:
                continue
            rows.append(line.rstrip("\n").split("\t"))
    return pd.DataFrame(rows, columns=header)


def load_and_inspect(table_name: str, file_path: Path, fmt: str,
                     conn: sqlite3.Connection):
    sep(f"TABLE: {table_name}")
    if not file_path.exists():
        print(f"  File not found: {file_path}")
        return None

    if fmt == "vcf":
        print(f"  Parsing VCF (skipping ## meta-comment lines)...")
        df = load_vcf(file_path)
    else:
        df = pd.read_csv(
            file_path, sep="\t", compression="gzip",
            low_memory=False, keep_default_na=False, na_values=[""],
        )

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

    # Value distributions for low-cardinality columns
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

    return df


def main():
    sep("ClinVar RAW DATABASE BUILDER", char="=")
    print(f"  DB: {DB_PATH.resolve()}")

    conn = sqlite3.connect(DB_PATH)

    tables = {}
    for table_name, file_path, fmt in FILES:
        df = load_and_inspect(table_name, file_path, fmt, conn)
        if df is not None:
            tables[table_name] = df

    conn.close()
    sep("DONE")
    print(f"  DB saved to: {DB_PATH.resolve()}")
    print(f"  Tables     : {', '.join(t for t, _, _ in FILES)}")


if __name__ == "__main__":
    main()
