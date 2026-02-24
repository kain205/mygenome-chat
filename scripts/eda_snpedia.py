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


def parse_template_fields(content, template_name):
    """Extract key=value fields from a named wiki template block."""
    if not content:
        return {}
    pattern = r'\{\{' + re.escape(template_name) + r'\s*\n(.*?)\}\}'
    m = re.search(pattern, content, re.DOTALL | re.IGNORECASE)
    if not m:
        return {}
    fields = {}
    for line in m.group(1).splitlines():
        kv = re.match(r'\s*\|(\w+)\s*=\s*(.+)', line)
        if kv:
            fields[kv.group(1).strip()] = kv.group(2).strip()
    return fields


def extract_plain_text(content):
    """Plain text between template blocks = the human-readable article summary."""
    if not content:
        return ''
    text = re.sub(r'\{\{.*?\}\}', ' ', content, flags=re.DOTALL)
    text = re.sub(r'\[\[(?:[^\]|]*\|)?([^\]]+)\]\]', r'\1', text)
    text = re.sub(r'\s+', ' ', text).strip()
    return text


def main():
    print("\n" + "="*80)
    print("EXPLORATORY DATA ANALYSIS - SNPedia Database (Wiki Markup)")
    print("="*80)

    db_path = DATA_DIR / "SNPedia2025.db"
    if not db_path.exists():
        print(f"❌ File not found: {db_path}")
        print("   Please ensure SNPedia2025.db is in the data/raw/ directory.")
        return

    conn = sqlite3.connect(db_path)
    print(f"📁 Database: {db_path}\n")

    # === Data Overview ===
    print("="*50)
    print("📊 DATA OVERVIEW")
    print("="*50)

    total = pd.read_sql("SELECT COUNT(*) as c FROM snps", conn).iloc[0]['c']
    print(f"📈 Total records: {total:,}")

    df = pd.read_sql("SELECT rsid, content FROM snps", conn)

    def classify_rsid(rsid):
        if not rsid: return 'Empty'
        rsid = rsid.strip().lower()
        if rsid.startswith('rs'): return 'rsID'
        elif rsid.startswith('i'): return 'i-ID (23andMe)'
        return 'Other'

    df['rsid_type'] = df['rsid'].apply(classify_rsid)
    print("\n> rsID Type Distribution:")
    print(df['rsid_type'].value_counts(dropna=False).to_string())

    # === Template Type Coverage ===
    print("\n" + "="*50)
    print("📊 TEMPLATE TYPE COVERAGE")
    print("="*50)

    templates = {
        '{{Rsnum':              r'\{\{Rsnum',
        '{{population divers': r'\{\{\s*population\s+diversity',
        '{{ClinVar':           r'\{\{ClinVar',
        '{{PMID':              r'\{\{PMID',
        '{{on chip':           r'\{\{on chip',
        '{{Genotype':          r'\{\{Genotype',
    }

    template_counts = {}
    for name, pattern in templates.items():
        count = df['content'].str.contains(pattern, case=False, na=False, regex=True).sum()
        template_counts[name] = int(count)
        pct = count / total * 100
        print(f"  {name:25s}: {count:7,}  ({pct:.1f}%)")

    # === Rsnum Field Coverage (full dataset) ===
    print("\n" + "="*50)
    print("📊 {{Rsnum}} TEMPLATE — FIELD COVERAGE (full dataset)")
    print("="*50)

    rsnum_records = df[df['content'].str.contains(
        r'\{\{Rsnum', case=False, na=False, regex=True)].copy()
    n_rsnum = len(rsnum_records)
    print(f"✓ Records with {{{{Rsnum}}}}: {n_rsnum:,}")

    key_fields = ['Gene', 'Chromosome', 'position', 'geno1', 'geno2', 'geno3',
                  'GMAF', 'Orientation', 'Assembly']
    field_counts = {f: 0 for f in key_fields}
    for content in rsnum_records['content']:
        fields = parse_template_fields(content, 'Rsnum')
        for f in key_fields:
            if fields.get(f):
                field_counts[f] += 1

    print()
    for field, count in field_counts.items():
        pct = count / n_rsnum * 100 if n_rsnum else 0
        print(f"  |{field:<15}: {count:7,}  ({pct:.1f}%)")

    # === Gene Distribution ===
    print("\n" + "="*50)
    print("📊 TOP GENES IN {{Rsnum}}")
    print("="*50)

    genes = []
    for content in rsnum_records['content'].head(20000):
        fields = parse_template_fields(content, 'Rsnum')
        gene = fields.get('Gene') or fields.get('Gene_s')
        if gene:
            genes.append(gene)

    gene_series = pd.Series(genes) if genes else pd.Series([], dtype=str)
    if not gene_series.empty:
        gene_top20 = gene_series.value_counts().head(20)
        print(f"✓ Parsed {len(genes):,} Gene values (first 20,000 Rsnum records)")
        print("\n> Top 20 Genes:")
        print(gene_top20.to_string())

    # === Plain Text Content ===
    print("\n" + "="*50)
    print("📊 PLAIN TEXT CONTENT (Article Body Between Templates)")
    print("="*50)
    print("  (Text between }} and {{ blocks = human-readable summary)")
    print()

    sample_df = df.sample(min(5000, len(df)), random_state=42).copy()
    sample_df['plain_text'] = sample_df['content'].apply(extract_plain_text)
    sample_df['text_len']   = sample_df['plain_text'].str.len()

    has_text     = sample_df[sample_df['text_len'] > 30]
    pct_has_text = len(has_text) / len(sample_df) * 100
    print(f"✓ Records with meaningful plain text: {pct_has_text:.1f}% (sampled {len(sample_df):,})")
    print(f"  Mean text length (when present): {has_text['text_len'].mean():.0f} chars")
    print(f"  Max text length:                 {sample_df['text_len'].max():,} chars")

    # === Sample Fully Parsed Record ===
    print("\n" + "="*50)
    print("📊 SAMPLE FULLY PARSED RECORD")
    print("="*50)

    candidates = rsnum_records[rsnum_records['content'].str.len() > 500]
    sample = candidates.sample(1, random_state=1).iloc[0]
    fields = parse_template_fields(sample['content'], 'Rsnum')
    plain  = extract_plain_text(sample['content'])

    print(f"\n  rsid:        {sample['rsid']}")
    print(f"  Gene:        {fields.get('Gene', 'n/a')}")
    print(f"  Chromosome:  {fields.get('Chromosome', 'n/a')}")
    print(f"  Position:    {fields.get('position', 'n/a')}")
    print(f"  Genotypes:   {fields.get('geno1','?')}  {fields.get('geno2','?')}  {fields.get('geno3','?')}")
    print(f"  GMAF:        {fields.get('GMAF', 'n/a')}")
    print(f"\n  Article text (first 400 chars):")
    print(f"  {plain[:400]}")

    # === CSV Export ===
    print("\n" + "="*50)
    print("📄 CSV SUMMARY EXPORT")
    print("="*50)

    csv_rows = []
    for field, count in field_counts.items():
        pct = count / n_rsnum * 100 if n_rsnum else 0
        csv_rows.append({'source': '{{Rsnum}} fields', 'name': field,
                         'count': count, 'n_total': n_rsnum, 'pct': round(pct, 2)})
    for name, count in template_counts.items():
        pct = count / total * 100
        csv_rows.append({'source': 'template coverage', 'name': name,
                         'count': count, 'n_total': total, 'pct': round(pct, 2)})
    csv_rows.append({'source': 'plain_text', 'name': 'has_content (>30 chars)',
                     'count': len(has_text), 'n_total': len(sample_df),
                     'pct': round(pct_has_text, 2)})

    csv_path = OUTPUT_DIR / 'snpedia_fields.csv'
    pd.DataFrame(csv_rows).to_csv(csv_path, index=False)
    print(f"✅ Saved: {csv_path}")

    # === Chart ===
    try:
        labels = list(template_counts.keys())
        values = list(template_counts.values())

        plt.figure(figsize=(12, 6))
        bars = plt.bar(labels, values, color='#4ca1af', edgecolor='black', alpha=0.8)
        plt.title('SNPedia — Template Type Coverage', fontsize=14, fontweight='bold')
        plt.xlabel('Template', fontsize=12, fontweight='bold')
        plt.ylabel('Number of Records', fontsize=12, fontweight='bold')
        plt.grid(axis='y', linestyle='--', alpha=0.7)
        plt.xticks(rotation=15, ha='right')
        for bar, v in zip(bars, values):
            plt.text(bar.get_x() + bar.get_width()/2, v + total * 0.002,
                     f'{v:,}', ha='center', fontsize=9)
        plt.tight_layout()
        chart_path = OUTPUT_DIR / 'snpedia_template_coverage.png'
        plt.savefig(chart_path, dpi=150, bbox_inches='tight')
        print(f"✅ Chart saved: {chart_path}")
    except Exception as e:
        print(f"Could not generate chart: {e}")

    # === Schema Recommendation ===
    print("\n" + "="*80)
    print("📐 SCHEMA RECOMMENDATION  →  TABLE: my_snpedia")
    print("="*80)
    schema = [
        ("rsid",             "TEXT PRIMARY KEY", ""),
        ("magnitude",        "REAL",             "from |magnitude= (sparse, ~80 rows only)"),
        ("repute",           "TEXT",             "from |repute= (Good/Bad)"),
        ("summary",          "TEXT",             "from |summary= template field"),
        ("gene",             "TEXT",             "from extract_gene() helper"),
        ("pmids",            "TEXT",             ""),
        ("content",          "TEXT",             "full wiki markup (truncated ~1500 chars)"),
        ("gene_rsnum",       "TEXT",             "← NEW: {{Rsnum|Gene=}}"),
        ("chromosome_rsnum", "TEXT",             "← NEW: {{Rsnum|Chromosome=}}"),
        ("position_rsnum",   "INTEGER",          "← NEW: {{Rsnum|position=}}"),
        ("gmaf",             "TEXT",             "← NEW: {{Rsnum|GMAF=}} global minor allele freq"),
        ("plain_summary",    "TEXT",             "← NEW: plain text between templates (richest field)"),
        ("geno1",            "TEXT",             "← NEW: {{Rsnum|geno1=}} e.g. (C;C)"),
        ("geno2",            "TEXT",             "← NEW: {{Rsnum|geno2=}}"),
        ("geno3",            "TEXT",             "← NEW: {{Rsnum|geno3=}}"),
    ]
    for col, dtype, note in schema:
        print(f"  {col:<20} {dtype:<20} {note}")
    print()
    print("  NOTE: plain_summary is the most valuable field for the DNA Chat LLM context.")
    print("        It contains the full human-readable article body stripped of all wiki markup.")
    print("        gene_rsnum + geno1/2/3 provide structured metadata for filtering.")

    conn.close()
    print(f"\n🎉 Done! SNPedia has {total:,} records.")
    print(f"   CSV summary: {csv_path}")


if __name__ == "__main__":
    main()
