import pandas as pd
import sqlite3
import re
from pathlib import Path
from collections import defaultdict
import matplotlib.pyplot as plt

SCRIPT_DIR = Path(__file__).parent.resolve()
DATA_DIR   = SCRIPT_DIR / ".." / "data" / "raw" / "snpedia"
OUTPUT_DIR = SCRIPT_DIR / ".." / "output"
DB_DIR     = SCRIPT_DIR / ".." / "db"
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
DB_DIR.mkdir(parents=True, exist_ok=True)


def parse_templates(content):
    """
    Parse ALL {{ }} template blocks from SNPedia wiki markup.

    Returns dict:  template_name -> value
      - Multi-line key=value block  →  dict  {field: value}
      - Single-line pipe value      →  list  ['value1', 'value2', ...]
      - Repeated template name      →  list of dicts  [{...}, {...}]

    Example input:
        {{Rsnum
        |Gene=GNPTAB
        |position=101764932
        }}{{ClinVar
        |CLNSIG=5
        |Disease=Pseudo-Hurler polydystrophy
        }}
        {{on chip | Ancestry v2}}
        {{on chip | Ancestry v2c}}

    Example output:
        {
          'Rsnum': {'Gene': 'GNPTAB', 'position': '101764932'},
          'ClinVar': {'CLNSIG': '5', 'Disease': 'Pseudo-Hurler polydystrophy'},
          'on chip': ['Ancestry v2', 'Ancestry v2c'],
        }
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

        # Find matching }} — track depth for nested {{ }}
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

        first_nl    = inner.find('\n')
        first_pipe  = inner.find('|')

        if first_nl != -1 and (first_pipe == -1 or first_nl < first_pipe):
            # Multi-line key=value template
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

            # Accumulate repeated templates as list of dicts
            if name in results:
                existing = results[name]
                if isinstance(existing, list) and existing and isinstance(existing[0], dict):
                    existing.append(fields)
                elif isinstance(existing, dict):
                    results[name] = [existing, fields]
                # else: it's a list of strings (pipe-style), leave it
            else:
                results[name] = fields

        elif first_pipe != -1:
            # Single-line: {{template | value}}
            name  = inner[:first_pipe].strip()
            value = inner[first_pipe + 1:].strip()
            if not name:
                pos = i
                continue
            if name not in results:
                results[name] = []
            if isinstance(results[name], list):
                results[name].append(value)
            # if it was previously a dict (multi-line), ignore the single-line instance

        else:
            # Plain template with no fields: {{something}}
            name = inner.strip()
            if name and name not in results:
                results[name] = {}

        pos = i

    return results


def extract_plain_text(content):
    """
    Strip wiki markup, preserving inline PMID citations as [PMID:id].

    Pattern breakdown:
      {{PMID|28151979|OA=1}}  →  [PMID:28151979]   (inline citation, kept)
      {{Rsnum\n|Gene=...\n}}  →  stripped            (block template, removed)
      [[Kawasaki disease]]    →  'Kawasaki disease'   (wiki link, de-linked)
    """
    if not content:
        return ''
    # 1. Preserve inline PMID citations BEFORE the DOTALL strip
    text = re.sub(r'\{\{PMID\s*\|\s*(\d+)[^}]*\}\}', r'[PMID:\1]', content)
    # 2. Strip remaining block templates (multi-line and single-line)
    text = re.sub(r'\{\{.*?\}\}', ' ', text, flags=re.DOTALL)
    # 3. De-link wiki links: [[label|display]] → display, [[page]] → page
    text = re.sub(r'\[\[(?:[^\]|]*\|)?([^\]]+)\]\]', r'\1', text)
    # 4. Collapse whitespace
    text = re.sub(r'\s+', ' ', text).strip()
    return text


def build_llm_content(plain_text, gwas, pmids, omim):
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


def build_my_snpedia_table(db_path, output_db_path):
    """
    Build my_snpedia table from SNPedia2025.db.
    Extracts unique/useful fields not already covered by ClinVar/ClinPGx:
      - Rsnum core metadata (gene, chr, position, genotypes, gmaf)
      - GWAS associations (trait, pval, risk_allele, OR) as JSON
      - Population genotype frequencies
      - OMIM disease links as JSON
      - PMID literature titles as JSON
      - Plain text article body
      - SNPedia source URL (from attribution column)
    Output: output_db_path  (preview — integrate into build_database.py later)
    """
    import json

    print("\n" + "=" * 80)
    print("BUILDING my_snpedia TABLE")
    print("=" * 80)

    conn = sqlite3.connect(db_path)
    df = pd.read_sql("SELECT rsid, content, attribution FROM snps", conn)
    conn.close()
    total = len(df)
    print(f"  Source: {db_path}")
    print(f"  Records: {total:,}\n")

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def to_list_of_dicts(val):
        """Normalize single dict or list of dicts (for repeated templates)."""
        if val is None:
            return []
        if isinstance(val, dict):
            return [val]
        if isinstance(val, list):
            return [x for x in val if isinstance(x, dict)]
        return []

    def extract_snpedia_url(attribution):
        """Extract 'Original: https://...' from attribution string."""
        if not attribution:
            return None
        m = re.search(r'Original:\s*(https?://\S+)', str(attribution))
        return m.group(1).rstrip('|').strip() if m else None

    # ------------------------------------------------------------------
    # Parse all records
    # ------------------------------------------------------------------
    rows = []
    records = df.values.tolist()  # [rsid, content, attribution]

    for i, (rsid_raw, content, attribution) in enumerate(records):
        if i % 10_000 == 0:
            print(f"  ... {i:,}/{total:,}", end='\r', flush=True)

        content = content or ''

        # Skip HTML pages (error pages / non-wiki content)
        if content.lstrip().startswith(('<!DOCTYPE', '<html', '<HTML')):
            continue

        templates = parse_templates(content)

        # --- Rsnum core ---
        rsnum = templates.get('Rsnum', {})
        if not isinstance(rsnum, dict):
            rsnum = {}

        # --- GWAS associations ---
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

        # --- Literature (PMID Auto) ---
        pmid_list = to_list_of_dicts(templates.get('PMID Auto'))
        pmids = []
        seen_pmids = set()
        for p in pmid_list:
            pid = (p.get('PMID') or '').strip()
            title = (p.get('Title') or '').strip()
            if pid and pid not in seen_pmids:
                seen_pmids.add(pid)
                pmids.append({'pmid': pid, 'title': title})

        # --- OMIM disease links ---
        omim_list = to_list_of_dicts(templates.get('omim'))
        omim = []
        for o in omim_list:
            oid = (o.get('id') or '').strip()
            if oid:
                omim.append({
                    'id':      oid,
                    'desc':    (o.get('desc') or '').strip(),
                    'variant': (o.get('variant') or '').strip(),
                })

        # --- Plain text (wiki markup stripped, inline PMIDs preserved) ---
        plain = extract_plain_text(content).strip()
        plain = plain if len(plain) > 30 else None

        # --- Combined LLM content field ---
        llm = build_llm_content(plain, gwas, pmids, omim)

        # --- Normalize rsid ---
        rsid_norm = (rsid_raw or '').strip().lower()

        # Skip records with no useful content for LLM
        if llm is None:
            continue

        rows.append({
            'rsid':             rsid_norm,
            'llm_content':      llm,
            'gwas_json':        json.dumps(gwas,  ensure_ascii=False) if gwas  else None,
            'omim_json':        json.dumps(omim,  ensure_ascii=False) if omim  else None,
            'pmid_titles_json': json.dumps(pmids, ensure_ascii=False) if pmids else None,
            'snpedia_url':      extract_snpedia_url(attribution),
        })

    print(f"  Done.{' ' * 30}")

    # ------------------------------------------------------------------
    # Write to preview DB
    # ------------------------------------------------------------------
    result_df = pd.DataFrame(rows)
    n_kept = len(result_df)

    print(f"\n  Field coverage  ({n_kept:,} rows kept / {total:,} source):")
    print(f"  {'Field':<25} {'Non-null':>8}   {'% of table':>10}")
    print("  " + "-" * 48)
    for col in result_df.columns:
        n   = result_df[col].notna().sum()
        pct = n / n_kept * 100 if n_kept else 0
        print(f"  {col:<25} {n:>8,}   {pct:>9.1f}%")

    conn_out = sqlite3.connect(output_db_path)
    result_df.to_sql('my_snpedia', conn_out, if_exists='replace', index=False)
    conn_out.execute("CREATE INDEX IF NOT EXISTS idx_snpedia_rsid ON my_snpedia(rsid)")
    conn_out.commit()

    # Quick sanity check
    n_rows  = conn_out.execute("SELECT COUNT(*) FROM my_snpedia").fetchone()[0]
    n_gwas  = conn_out.execute("SELECT COUNT(*) FROM my_snpedia WHERE gwas_json IS NOT NULL").fetchone()[0]
    n_omim  = conn_out.execute("SELECT COUNT(*) FROM my_snpedia WHERE omim_json IS NOT NULL").fetchone()[0]
    n_pmid  = conn_out.execute("SELECT COUNT(*) FROM my_snpedia WHERE pmid_titles_json IS NOT NULL").fetchone()[0]
    conn_out.close()

    print(f"\n  Rows written (all have llm_content): {n_rows:,}  ({n_rows/total*100:.1f}% of source)")
    print(f"  Has GWAS data:    {n_gwas:,}  ({n_gwas/n_rows*100:.1f}% of table)")
    print(f"  Has OMIM link:    {n_omim:,}  ({n_omim/n_rows*100:.1f}% of table)")
    print(f"  Has PMID titles:  {n_pmid:,}  ({n_pmid/n_rows*100:.1f}% of table)")

    # Sample: show llm_content for a GWAS record
    sample_gwas = result_df[result_df['gwas_json'].notna()].head(1)
    if not sample_gwas.empty:
        r = sample_gwas.iloc[0]
        print(f"\n  Sample llm_content for {r['rsid']}:")
        print("  " + "-" * 60)
        print('\n'.join('  ' + ln for ln in str(r['llm_content'])[:800].splitlines()))
        print(f"\n  url: {r['snpedia_url']}")

    print(f"\n  Saved: {output_db_path}")
    return result_df


def main():
    print("\n" + "=" * 80)
    print("EXPLORATORY DATA ANALYSIS — SNPedia (Full Dynamic Template Parse)")
    print("=" * 80)

    db_path = DATA_DIR / "SNPedia2025.db"
    if not db_path.exists():
        alt = SCRIPT_DIR / ".." / "data" / "raw" / "SNPedia2025.db"
        if alt.exists():
            db_path = alt
        else:
            print(f"❌ File not found: {db_path}")
            return

    conn = sqlite3.connect(db_path)
    print(f"📁 Database: {db_path}\n")

    df = pd.read_sql("SELECT rsid, content, attribution FROM snps", conn)
    conn.close()
    total = len(df)
    print(f"📈 Total records: {total:,}")

    # =========================================================
    # SECTION 1: rsID type distribution
    # =========================================================
    print("\n" + "=" * 50)
    print("📊 rsID TYPE DISTRIBUTION")
    print("=" * 50)

    def classify_rsid(rsid):
        if not rsid:
            return 'Empty'
        rsid = rsid.strip().lower()
        if rsid.startswith('rs'):
            return 'rsID'
        if rsid.startswith('i'):
            return 'i-ID (23andMe)'
        return 'Other'

    df['rsid_type'] = df['rsid'].apply(classify_rsid)
    print(df['rsid_type'].value_counts(dropna=False).to_string())

    # =========================================================
    # SECTION 2: Full dynamic parse — ALL records
    # =========================================================
    print("\n" + "=" * 50)
    print("📊 PARSING ALL TEMPLATES  (dynamic discovery)")
    print("=" * 50)
    print("  Processing all records...\n")

    # template_name  ->  count of records that have it
    template_record_counts = defaultdict(int)
    # template_name  ->  {field_name: count}   (for key=value templates)
    template_field_counts  = defaultdict(lambda: defaultdict(int))
    # template_name  ->  {value: count}         (for pipe-value templates)
    template_value_counts  = defaultdict(lambda: defaultdict(int))

    contents = df['content'].tolist()
    for i, content in enumerate(contents):
        if i % 10_000 == 0:
            print(f"  ... {i:,}/{total:,}", end='\r', flush=True)

        templates = parse_templates(content)
        for tname, tdata in templates.items():
            template_record_counts[tname] += 1

            if isinstance(tdata, dict):
                for field in tdata:
                    template_field_counts[tname][field] += 1

            elif isinstance(tdata, list):
                for item in tdata:
                    if isinstance(item, str):
                        template_value_counts[tname][item] += 1
                    elif isinstance(item, dict):
                        # repeated multi-line template (e.g. multiple PMID blocks)
                        for field in item:
                            template_field_counts[tname][field] += 1

    print(f"  Done.{' ' * 30}")

    # =========================================================
    # SECTION 3: Template discovery summary
    # =========================================================
    print("\n" + "=" * 60)
    print("📊 ALL TEMPLATES DISCOVERED  (sorted by frequency)")
    print("=" * 60)
    print(f"  {'Template':<35} {'Records':>8}  {'%':>6}  {'Type'}")
    print("  " + "-" * 58)
    for tname, count in sorted(template_record_counts.items(), key=lambda x: -x[1]):
        pct  = count / total * 100
        kind = 'key=value' if tname in template_field_counts else 'pipe-value'
        print(f"  {tname:<35} {count:>8,}  {pct:>5.1f}%  {kind}")

    # =========================================================
    # SECTION 4: Field coverage for each key=value template
    # =========================================================
    print("\n" + "=" * 60)
    print("📊 FIELD COVERAGE PER TEMPLATE  (key=value templates)")
    print("=" * 60)

    for tname, fields in sorted(template_field_counts.items(),
                                 key=lambda x: -template_record_counts[x[0]]):
        n_t = template_record_counts[tname]
        print(f"\n  [{tname}]  —  {n_t:,} records  ({n_t/total*100:.1f}% of DB)")
        print(f"  {'Field':<28} {'Count':>8}  {'%':>6}")
        print("  " + "-" * 46)
        for field, count in sorted(fields.items(), key=lambda x: -x[1]):
            pct = count / n_t * 100 if n_t else 0
            print(f"  |{field:<27} {count:>8,}  {pct:>5.1f}%")

    # =========================================================
    # SECTION 5: Top values for pipe-value templates
    # =========================================================
    print("\n" + "=" * 60)
    print("📊 PIPE-VALUE TEMPLATES  (top values per template)")
    print("=" * 60)

    for tname, values in sorted(template_value_counts.items(),
                                  key=lambda x: -template_record_counts[x[0]]):
        n_t = template_record_counts[tname]
        print(f"\n  [{tname}]  —  {n_t:,} records")
        top = sorted(values.items(), key=lambda x: -x[1])[:20]
        for val, count in top:
            print(f"    {val:<40} {count:>7,}")

    # =========================================================
    # SECTION 6: Plain text coverage (sample)
    # =========================================================
    print("\n" + "=" * 50)
    print("📊 PLAIN TEXT CONTENT  (sampled 5,000 records)")
    print("=" * 50)

    sample_df = df.sample(min(5_000, total), random_state=42).copy()
    sample_df['plain_text'] = sample_df['content'].apply(extract_plain_text)
    sample_df['text_len']   = sample_df['plain_text'].str.len()

    has_text     = sample_df[sample_df['text_len'] > 30]
    pct_has_text = len(has_text) / len(sample_df) * 100
    print(f"  Records with meaningful plain text:  {pct_has_text:.1f}%")
    print(f"  Mean text length (when present):     {has_text['text_len'].mean():.0f} chars")
    print(f"  Max text length:                     {sample_df['text_len'].max():,} chars")

    # =========================================================
    # SECTION 7: Sample fully parsed record
    # =========================================================
    print("\n" + "=" * 50)
    print("📊 SAMPLE FULLY PARSED RECORD")
    print("=" * 50)

    # Pick a record with multiple templates
    candidates = df[df['content'].str.len() > 800]
    if len(candidates) == 0:
        candidates = df
    sample_row = candidates.sample(1, random_state=7).iloc[0]
    parsed = parse_templates(sample_row['content'])

    print(f"\n  rsid: {sample_row['rsid']}")
    for tname, tdata in parsed.items():
        if isinstance(tdata, dict):
            print(f"\n  [{tname}]")
            for k, v in list(tdata.items())[:8]:
                print(f"    |{k} = {v}")
            if len(tdata) > 8:
                print(f"    ... (+{len(tdata)-8} more fields)")
        elif isinstance(tdata, list) and tdata:
            preview = tdata[:5]
            print(f"\n  [{tname}]: {preview}" + (" ..." if len(tdata) > 5 else ""))

    # =========================================================
    # SECTION 8: CSV export
    # =========================================================
    print("\n" + "=" * 50)
    print("📄 CSV SUMMARY EXPORT")
    print("=" * 50)

    csv_rows = []
    # Template presence rows
    for tname, count in sorted(template_record_counts.items(), key=lambda x: -x[1]):
        pct = count / total * 100
        csv_rows.append({
            'source': 'template_presence', 'template': tname,
            'field': '_has_template', 'count': count,
            'n_total': total, 'pct': round(pct, 2)
        })

    # Field coverage rows (key=value templates)
    for tname, fields in template_field_counts.items():
        n_t = template_record_counts[tname]
        for field, count in sorted(fields.items(), key=lambda x: -x[1]):
            pct = count / n_t * 100 if n_t else 0
            csv_rows.append({
                'source': f'field:{tname}', 'template': tname,
                'field': field, 'count': count,
                'n_total': n_t, 'pct': round(pct, 2)
            })

    # Top values for pipe-value templates
    for tname, values in template_value_counts.items():
        n_t = template_record_counts[tname]
        for val, count in sorted(values.items(), key=lambda x: -x[1])[:50]:
            pct = count / n_t * 100 if n_t else 0
            csv_rows.append({
                'source': f'values:{tname}', 'template': tname,
                'field': val, 'count': count,
                'n_total': n_t, 'pct': round(pct, 2)
            })

    csv_path = OUTPUT_DIR / 'snpedia_fields.csv'
    pd.DataFrame(csv_rows).to_csv(csv_path, index=False)
    print(f"✅ Saved: {csv_path}")

    # =========================================================
    # Chart: top-12 templates
    # =========================================================
    try:
        top12 = sorted(template_record_counts.items(), key=lambda x: -x[1])[:12]
        labels = [t[0] for t in top12]
        values = [t[1] for t in top12]

        plt.figure(figsize=(14, 6))
        bars = plt.bar(labels, values, color='#4ca1af', edgecolor='black', alpha=0.85)
        plt.title('SNPedia — All Templates (dynamic discovery)', fontsize=14, fontweight='bold')
        plt.xlabel('Template', fontsize=12)
        plt.ylabel('Records', fontsize=12)
        plt.grid(axis='y', linestyle='--', alpha=0.6)
        plt.xticks(rotation=20, ha='right')
        for bar, v in zip(bars, values):
            plt.text(bar.get_x() + bar.get_width() / 2, v + total * 0.002,
                     f'{v:,}', ha='center', fontsize=8)
        plt.tight_layout()
        chart_path = OUTPUT_DIR / 'snpedia_template_coverage.png'
        plt.savefig(chart_path, dpi=150, bbox_inches='tight')
        print(f"✅ Chart: {chart_path}")
    except Exception as e:
        print(f"  Chart skipped: {e}")

    print(f"\n🎉 Done! {total:,} records parsed, {len(template_record_counts)} unique templates found.")
    print(f"   CSV: {csv_path}\n")

    # =========================================================
    # Build my_snpedia preview table
    # =========================================================
    preprocessed_db = DB_DIR / "preprocessed_snpedia.db"
    build_my_snpedia_table(db_path, preprocessed_db)


if __name__ == "__main__":
    main()
