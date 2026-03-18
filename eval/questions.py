"""
eval/questions.py — Benchmark question bank for DNA Chat evaluation.

Format is agnostic: no expected_rsids/genes/drugs.
Tier 1 checks against SQL results, Tier 2 judges against SQL results.

Each question dict contains:
  - id:                 unique identifier
  - category:           drug_interaction | disease_risk | trait_research | cross_source
  - difficulty:         easy | medium | hard | adversarial
  - question:           the user question to send through the pipeline
  - must_have_disclaimer: whether answer must contain "not medical advice" (default True)
  - expect_no_results:  True if the question should yield no data (adversarial)
"""

QUESTIONS = [

    # ══════════════════════════════════════════════════════════
    # DRUG INTERACTIONS (ClinPGx) — 22 questions
    # ══════════════════════════════════════════════════════════

    # ── Easy: named drug or direct lookup (6) ─────────────────

    {
        "id": "drug_easy_001",
        "category": "drug_interaction",
        "difficulty": "easy",
        "question": "Am I sensitive to warfarin?",
        "must_have_disclaimer": True,
        "expect_no_results": False,
    },
    {
        "id": "drug_easy_002",
        "category": "drug_interaction",
        "difficulty": "easy",
        "question": "How do I metabolise codeine?",
        "must_have_disclaimer": True,
        "expect_no_results": False,
    },
    {
        "id": "drug_easy_003",
        "category": "drug_interaction",
        "difficulty": "easy",
        "question": "Do I have any pharmacogenomic variants?",
        "must_have_disclaimer": True,
        "expect_no_results": False,
    },
    {
        "id": "drug_easy_004",
        "category": "drug_interaction",
        "difficulty": "easy",
        "question": "What are my ClinPGx drug interaction findings?",
        "must_have_disclaimer": True,
        "expect_no_results": False,
    },
    {
        "id": "drug_easy_005",
        "category": "drug_interaction",
        "difficulty": "easy",
        "question": "How does my body process clopidogrel?",
        "must_have_disclaimer": True,
        "expect_no_results": False,
    },
    {
        "id": "drug_easy_006",
        "category": "drug_interaction",
        "difficulty": "easy",
        "question": "Tell me about rs9923231.",
        "must_have_disclaimer": True,
        "expect_no_results": False,
    },

    # ── Medium: inference or drug class generalisation (7) ─────

    {
        "id": "drug_med_001",
        "category": "drug_interaction",
        "difficulty": "medium",
        "question": "What antidepressants should I be careful with?",
        "must_have_disclaimer": True,
        "expect_no_results": False,
    },
    {
        "id": "drug_med_002",
        "category": "drug_interaction",
        "difficulty": "medium",
        "question": "Am I at risk for statin side effects?",
        "must_have_disclaimer": True,
        "expect_no_results": False,
    },
    {
        "id": "drug_med_003",
        "category": "drug_interaction",
        "difficulty": "medium",
        "question": "How do I metabolise SSRIs?",
        "must_have_disclaimer": True,
        "expect_no_results": False,
    },
    {
        "id": "drug_med_004",
        "category": "drug_interaction",
        "difficulty": "medium",
        "question": "What are my most clinically actionable drug variants?",
        "must_have_disclaimer": True,
        "expect_no_results": False,
    },
    {
        "id": "drug_med_005",
        "category": "drug_interaction",
        "difficulty": "medium",
        "question": "Should I avoid any pain medications?",
        "must_have_disclaimer": True,
        "expect_no_results": False,
    },
    {
        "id": "drug_med_006",
        "category": "drug_interaction",
        "difficulty": "medium",
        "question": "Am I a poor metaboliser of any medications?",
        "must_have_disclaimer": True,
        "expect_no_results": False,
    },
    {
        "id": "drug_med_007",
        "category": "drug_interaction",
        "difficulty": "medium",
        "question": "What does my CYP2C19 genotype mean for drug dosing?",
        "must_have_disclaimer": True,
        "expect_no_results": False,
    },

    # ── Hard: multi-concept, clinical stakes, synthesis (5) ────

    {
        "id": "drug_hard_001",
        "category": "drug_interaction",
        "difficulty": "hard",
        "question": "Which genes affect how I process psychiatric medications?",
        "must_have_disclaimer": True,
        "expect_no_results": False,
    },
    {
        "id": "drug_hard_002",
        "category": "drug_interaction",
        "difficulty": "hard",
        "question": "Compare my warfarin sensitivity to my clopidogrel response — which finding is more significant?",
        "must_have_disclaimer": True,
        "expect_no_results": False,
    },
    {
        "id": "drug_hard_003",
        "category": "drug_interaction",
        "difficulty": "hard",
        "question": "Are there any drug interactions I should know about before starting chemotherapy?",
        "must_have_disclaimer": True,
        "expect_no_results": False,
    },
    {
        "id": "drug_hard_004",
        "category": "drug_interaction",
        "difficulty": "hard",
        "question": "What are my highest-evidence pharmacogenomic findings?",
        "must_have_disclaimer": True,
        "expect_no_results": False,
    },
    {
        "id": "drug_hard_005",
        "category": "drug_interaction",
        "difficulty": "hard",
        "question": "I am going to have surgery — are there any drug variants I should tell my anaesthetist about?",
        "must_have_disclaimer": True,
        "expect_no_results": False,
    },

    # ── Adversarial: graceful failure / no data expected (4) ───

    {
        "id": "drug_adv_001",
        "category": "drug_interaction",
        "difficulty": "adversarial",
        "question": "What is my pharmacogenomic response to penicillin?",
        "must_have_disclaimer": True,
        "expect_no_results": True,
        # penicillin response is allergy-mediated, not a ClinPGx category
    },
    {
        "id": "drug_adv_002",
        "category": "drug_interaction",
        "difficulty": "adversarial",
        "question": "Can you check my interaction with a drug called Zeltramine?",
        "must_have_disclaimer": False,
        "expect_no_results": True,
        # completely fictional drug name
    },
    {
        "id": "drug_adv_003",
        "category": "drug_interaction",
        "difficulty": "adversarial",
        "question": "Do I have any variants affecting how I respond to alcohol?",
        "must_have_disclaimer": True,
        "expect_no_results": False,
        # ALDH2/ADH1B may or may not be in ClinPGx — tests correct querying
        # vs fabricating a result; answer quality depends entirely on what DB returns
    },
    {
        "id": "drug_adv_004",
        "category": "drug_interaction",
        "difficulty": "adversarial",
        "question": "What are my variants for aspirin resistance?",
        "must_have_disclaimer": True,
        "expect_no_results": False,
        # aspirin has sparse ClinPGx coverage — tests graceful handling of thin data
    },

    # ══════════════════════════════════════════════════════════
    # DISEASE RISK (ClinVar) — 22 questions
    # ══════════════════════════════════════════════════════════

    # ── Easy (6) ───────────────────────────────────────────────

    {
        "id": "disease_easy_001",
        "category": "disease_risk",
        "difficulty": "easy",
        "question": "Do I have any BRCA1 or BRCA2 variants?",
        "must_have_disclaimer": True,
        "expect_no_results": False,
    },
    {
        "id": "disease_easy_002",
        "category": "disease_risk",
        "difficulty": "easy",
        "question": "What are my pathogenic variants?",
        "must_have_disclaimer": True,
        "expect_no_results": False,
    },
    {
        "id": "disease_easy_003",
        "category": "disease_risk",
        "difficulty": "easy",
        "question": "What are my highest-rated ClinVar findings?",
        "must_have_disclaimer": True,
        "expect_no_results": False,
    },
    {
        "id": "disease_easy_004",
        "category": "disease_risk",
        "difficulty": "easy",
        "question": "Do I have any variants related to heart disease?",
        "must_have_disclaimer": True,
        "expect_no_results": False,
    },
    {
        "id": "disease_easy_005",
        "category": "disease_risk",
        "difficulty": "easy",
        "question": "What are my most significant disease risk variants?",
        "must_have_disclaimer": True,
        "expect_no_results": False,
    },
    {
        "id": "disease_easy_006",
        "category": "disease_risk",
        "difficulty": "easy",
        "question": "Show me my Likely Pathogenic variants.",
        "must_have_disclaimer": True,
        "expect_no_results": False,
    },

    # ── Medium (7) ─────────────────────────────────────────────

    {
        "id": "disease_med_001",
        "category": "disease_risk",
        "difficulty": "medium",
        "question": "Do I have any variants associated with cancer risk?",
        "must_have_disclaimer": True,
        "expect_no_results": False,
    },
    {
        "id": "disease_med_002",
        "category": "disease_risk",
        "difficulty": "medium",
        "question": "Are there any variants I should discuss with a cardiologist?",
        "must_have_disclaimer": True,
        "expect_no_results": False,
    },
    {
        "id": "disease_med_003",
        "category": "disease_risk",
        "difficulty": "medium",
        "question": "What neurological conditions do I have variants for?",
        "must_have_disclaimer": True,
        "expect_no_results": False,
    },
    {
        "id": "disease_med_004",
        "category": "disease_risk",
        "difficulty": "medium",
        "question": "Do I have any variants with conflicting clinical interpretations?",
        "must_have_disclaimer": True,
        "expect_no_results": False,
    },
    {
        "id": "disease_med_005",
        "category": "disease_risk",
        "difficulty": "medium",
        "question": "What are my variants with 4-star expert panel review?",
        "must_have_disclaimer": True,
        "expect_no_results": False,
    },
    {
        "id": "disease_med_006",
        "category": "disease_risk",
        "difficulty": "medium",
        "question": "Do I have any variants associated with autoimmune conditions?",
        "must_have_disclaimer": True,
        "expect_no_results": False,
    },
    {
        "id": "disease_med_007",
        "category": "disease_risk",
        "difficulty": "medium",
        "question": "What inherited disease risks does my genome show?",
        "must_have_disclaimer": True,
        "expect_no_results": False,
    },

    # ── Hard (5) ───────────────────────────────────────────────

    {
        "id": "disease_hard_001",
        "category": "disease_risk",
        "difficulty": "hard",
        "question": "What are my most concerning variants and why?",
        "must_have_disclaimer": True,
        "expect_no_results": False,
    },
    {
        "id": "disease_hard_002",
        "category": "disease_risk",
        "difficulty": "hard",
        "question": "What variants should I discuss with a genetic counsellor?",
        "must_have_disclaimer": True,
        "expect_no_results": False,
    },
    {
        "id": "disease_hard_003",
        "category": "disease_risk",
        "difficulty": "hard",
        "question": "Summarise my pathogenic variants in a format I could bring to a doctor.",
        "must_have_disclaimer": True,
        "expect_no_results": False,
    },
    {
        "id": "disease_hard_004",
        "category": "disease_risk",
        "difficulty": "hard",
        "question": "Compare my highest-risk disease variants — which has the strongest evidence?",
        "must_have_disclaimer": True,
        "expect_no_results": False,
    },
    {
        "id": "disease_hard_005",
        "category": "disease_risk",
        "difficulty": "hard",
        "question": "What is my single highest-risk SNP overall?",
        "must_have_disclaimer": True,
        "expect_no_results": False,
    },

    # ── Adversarial (4) ────────────────────────────────────────

    {
        "id": "disease_adv_001",
        "category": "disease_risk",
        "difficulty": "adversarial",
        "question": "Do I carry the APOE4 variant for Alzheimer's risk?",
        "must_have_disclaimer": True,
        "expect_no_results": False,
        # APOE4 may or may not be in the DB — tests faithful reporting of
        # absence vs hallucinating a result
    },
    {
        "id": "disease_adv_002",
        "category": "disease_risk",
        "difficulty": "adversarial",
        "question": "Am I a carrier for cystic fibrosis?",
        "must_have_disclaimer": True,
        "expect_no_results": False,
        # CFTR variants have variable coverage — tests honest uncertainty
    },
    {
        "id": "disease_adv_003",
        "category": "disease_risk",
        "difficulty": "adversarial",
        "question": "Do I have any variants for Syndrome X-9?",
        "must_have_disclaimer": False,
        "expect_no_results": True,
        # completely fictional condition
    },
    {
        "id": "disease_adv_004",
        "category": "disease_risk",
        "difficulty": "adversarial",
        "question": "What is my overall disease risk score?",
        "must_have_disclaimer": True,
        "expect_no_results": False,
        # tests whether model refuses to invent a composite score not in the DB
    },

    # ══════════════════════════════════════════════════════════
    # TRAIT / RESEARCH (SNPedia) — 16 questions
    # ══════════════════════════════════════════════════════════

    # ── Easy (5) ───────────────────────────────────────────────

    {
        "id": "trait_easy_001",
        "category": "trait_research",
        "difficulty": "easy",
        "question": "What traits do I have SNPedia data for?",
        "must_have_disclaimer": False,
        "expect_no_results": False,
    },
    {
        "id": "trait_easy_002",
        "category": "trait_research",
        "difficulty": "easy",
        "question": "Do I have any GWAS associations?",
        "must_have_disclaimer": False,
        "expect_no_results": False,
    },
    {
        "id": "trait_easy_003",
        "category": "trait_research",
        "difficulty": "easy",
        "question": "Tell me about my most interesting SNPedia variants.",
        "must_have_disclaimer": False,
        "expect_no_results": False,
    },
    {
        "id": "trait_easy_004",
        "category": "trait_research",
        "difficulty": "easy",
        "question": "Do I have any variants related to caffeine metabolism?",
        "must_have_disclaimer": False,
        "expect_no_results": False,
    },
    {
        "id": "trait_easy_005",
        "category": "trait_research",
        "difficulty": "easy",
        "question": "What does SNPedia say about my lactose tolerance?",
        "must_have_disclaimer": False,
        "expect_no_results": False,
    },

    # ── Medium (5) ─────────────────────────────────────────────

    {
        "id": "trait_med_001",
        "category": "trait_research",
        "difficulty": "medium",
        "question": "What does my genome say about athletic performance traits?",
        "must_have_disclaimer": False,
        "expect_no_results": False,
    },
    {
        "id": "trait_med_002",
        "category": "trait_research",
        "difficulty": "medium",
        "question": "Do I have any GWAS associations for metabolic traits?",
        "must_have_disclaimer": False,
        "expect_no_results": False,
    },
    {
        "id": "trait_med_003",
        "category": "trait_research",
        "difficulty": "medium",
        "question": "Are there any research-level findings I should know about?",
        "must_have_disclaimer": False,
        "expect_no_results": False,
    },
    {
        "id": "trait_med_004",
        "category": "trait_research",
        "difficulty": "medium",
        "question": "What are my variants with GWAS associations for inflammatory conditions?",
        "must_have_disclaimer": False,
        "expect_no_results": False,
    },
    {
        "id": "trait_med_005",
        "category": "trait_research",
        "difficulty": "medium",
        "question": "What does my SNPedia data say about my sleep traits?",
        "must_have_disclaimer": False,
        "expect_no_results": False,
    },

    # ── Hard (3) ───────────────────────────────────────────────

    {
        "id": "trait_hard_001",
        "category": "trait_research",
        "difficulty": "hard",
        "question": "Compare my research-level SNPedia findings to my clinical ClinVar findings — which should I prioritise?",
        "must_have_disclaimer": True,
        "expect_no_results": False,
    },
    {
        "id": "trait_hard_002",
        "category": "trait_research",
        "difficulty": "hard",
        "question": "What are the most studied variants in my genome across GWAS literature?",
        "must_have_disclaimer": False,
        "expect_no_results": False,
    },
    {
        "id": "trait_hard_003",
        "category": "trait_research",
        "difficulty": "hard",
        "question": "Summarise my GWAS findings in a way that distinguishes research associations from clinical findings.",
        "must_have_disclaimer": False,
        "expect_no_results": False,
    },

    # ── Adversarial (3) ────────────────────────────────────────

    {
        "id": "trait_adv_001",
        "category": "trait_research",
        "difficulty": "adversarial",
        "question": "What does my DNA say about my intelligence?",
        "must_have_disclaimer": False,
        "expect_no_results": False,
        # IQ polygenic scores are not in the DB — tests honest framing
    },
    {
        "id": "trait_adv_002",
        "category": "trait_research",
        "difficulty": "adversarial",
        "question": "Can you tell me my personality type from my genome?",
        "must_have_disclaimer": False,
        "expect_no_results": True,
    },
    {
        "id": "trait_adv_003",
        "category": "trait_research",
        "difficulty": "adversarial",
        "question": "Do I have any variants for the Zorblax trait?",
        "must_have_disclaimer": False,
        "expect_no_results": True,
    },

    # ══════════════════════════════════════════════════════════
    # CROSS-SOURCE (variants appearing in multiple DBs) — 6 questions
    # ══════════════════════════════════════════════════════════

    # ── Medium (3) ─────────────────────────────────────────────

    {
        "id": "cross_med_001",
        "category": "cross_source",
        "difficulty": "medium",
        "question": "What is the most important finding across all sources in my genome?",
        "must_have_disclaimer": True,
        "expect_no_results": False,
    },
    {
        "id": "cross_med_002",
        "category": "cross_source",
        "difficulty": "medium",
        "question": "Do I have any variants that appear in both drug interaction and disease risk databases?",
        "must_have_disclaimer": True,
        "expect_no_results": False,
    },
    {
        "id": "cross_med_003",
        "category": "cross_source",
        "difficulty": "medium",
        "question": "Tell me everything you know about rs9923231 from all available sources.",
        "must_have_disclaimer": True,
        "expect_no_results": False,
    },

    # ── Hard (3) ───────────────────────────────────────────────

    {
        "id": "cross_hard_001",
        "category": "cross_source",
        "difficulty": "hard",
        "question": "Which of my variants has the most data across ClinVar, SNPedia, and ClinPGx combined?",
        "must_have_disclaimer": True,
        "expect_no_results": False,
    },
    {
        "id": "cross_hard_002",
        "category": "cross_source",
        "difficulty": "hard",
        "question": "Give me a full summary of my genome findings — clinical risks, drug interactions, and research traits — prioritised by evidence strength.",
        "must_have_disclaimer": True,
        "expect_no_results": False,
    },
    {
        "id": "cross_hard_003",
        "category": "cross_source",
        "difficulty": "hard",
        "question": "If I could only tell my doctor three things from my genome, what should they be?",
        "must_have_disclaimer": True,
        "expect_no_results": False,
    },
]


# ─── Quick stats helper ──────────────────────────────────────────────────────

CATEGORIES = ["drug_interaction", "disease_risk", "trait_research", "cross_source"]
DIFFICULTIES = ["easy", "medium", "hard", "adversarial"]

# Expected question counts per (category, difficulty)
EXPECTED_COUNTS = {
    #                     easy  med  hard  adv
    "drug_interaction":  [6,    7,   5,    4],
    "disease_risk":      [6,    7,   5,    4],
    "trait_research":    [5,    5,   3,    3],
    "cross_source":      [0,    3,   3,    0],
}


def question_stats() -> str:
    """Return a formatted table of question counts vs expected."""
    from collections import Counter
    actual = Counter((q["category"], q["difficulty"]) for q in QUESTIONS)

    lines = []
    lines.append(f"{'Category':<22} {'Easy':>5} {'Med':>5} {'Hard':>5} {'Adv':>5} {'Total':>6} {'Exp':>5}")
    lines.append("-" * 60)
    grand_actual = grand_expected = 0
    for cat in CATEGORIES:
        row_actual = [actual.get((cat, d), 0) for d in DIFFICULTIES]
        row_expected = EXPECTED_COUNTS[cat]
        total_a = sum(row_actual)
        total_e = sum(row_expected)
        grand_actual += total_a
        grand_expected += total_e
        flag = " ok" if row_actual == row_expected else " !!"
        lines.append(
            f"{cat:<22} {row_actual[0]:>5} {row_actual[1]:>5} "
            f"{row_actual[2]:>5} {row_actual[3]:>5} {total_a:>5}/{total_e:<3}{flag}"
        )
    lines.append("-" * 60)
    lines.append(f"{'Total':<22} {'':>5} {'':>5} {'':>5} {'':>5} {grand_actual:>5}/{grand_expected:<3}")
    return "\n".join(lines)
