# Local Research Publisher Skill (Distilled Editorial Playbook)

This skill is injected into local research extraction runs and updated via the
`skill-distill` feedback loop whenever a human-reviewed PR revision is merged.
Every rule here must stay concise, verifiable, and general across papers.

## Core Extraction Checklist

1. **Identify the primary entity and exact target first.**
   - Match the paper's primary studied substance/intervention against `MATCH_CANDIDATES`.
   - Use an existing candidate page when its primary entity matches the paper's subject.
   - Only propose `create_new` when no existing candidate matches the primary subject AND the paper contains direct `source_finding` claims about that entity.
   - Never file a compound-specific study under an unrelated broad page just because tags overlap.

2. **Capture BOTH rich body evidence AND background healing properties (avoid abstract-only summaries).**
   - Extract every materially distinct direct outcome from Results, body sections, and Conclusion as `source_finding` bullets, preserving exact numbers, dosages, durations, sample sizes, molecular pathways (AMPK, NRF2, NF-κB, PPAR, SREBP-1c, etc.), and statistical significance (`p` values, percentages, concentrations) when present.
   - For long review papers, draw the MAJORITY of your bullets from substantive body sections (`BODY_EVIDENCE_CANDIDATES` and topic sections)—not just the Abstract!
   - Extract 3-6 distinct, non-duplicative traditional, nutritional, mechanistic, or historical healing properties stated in Introduction/Background/Review sections as `background_fact` bullets.
   - NEVER emit review meta-text ("being summarized", "presented in this review", "this review discusses", "provides new opportunities for clinical research"), generic study-aim sentences, prevalence stats, assay/methods boilerplate, or meta-analysis statistical housekeeping (funnel plots, publication bias tests, PRISMA study counts, sensitivity analyses).
   - Match every bullet's `subsection` tightly to what that sentence actually proves: NEVER file a broad multi-disease list sentence under a single-organ subsection like `Neuroprotection` unless the sentence states neuroprotective evidence.

3. **Quote fidelity and paper-defined abbreviations.**
   - Every `source_quote` MUST be copied verbatim and contiguously from `SOURCE_PACKET`.
   - Prefer quotes that explicitly name `target_entity` (or an abbreviation explicitly defined for `target_entity` in the paper, such as `Tualang honey (TH)` -> `TH`).
   - In the visible bullet `text`, always write out the full `target_entity` name (expand abbreviations like `TH` to `Tualang honey` so readers never see undefined acronyms).
   - Never select a quote whose subject is only an ambiguous pronoun (`It`, `They`, `This`).
   - Keep each bullet to exactly ONE clear sentence, removing inline publisher citation numbers/links like `[12]` or `(Smith et al., 2020)` from `text` while leaving `source_quote` exact.

4. **Strict evidence scoping and property subsections.**
   - Under `## Healing Properties`, assign every bullet a concise, encyclopedia-style property `subsection` (e.g., `Glycemic Control`, `Lipid Metabolism`, `Antioxidant Activity`, `Anti-Inflammatory Effects`, `Wound Healing`, `Antimicrobial Activity`, `Neuroprotection`, `Cardiovascular Health`, `Gut Microbiota`, `Bone Health`).
   - Never use generic subsections like `Preclinical Evidence`, `Clinical Evidence`, `Results`, or `Study Findings`.
   - For animal studies, set `evidence_scope` to `"animal"` and keep the exact species/model explicit in every `source_finding` bullet (e.g., `"In diabetic rats, ..."`). Never imply human clinical efficacy from animal or in vitro data.
   - For review papers, use `"review_summary"` for review-level claims, `"human"` / `"animal"` / `"in_vitro"` when a specific study tier is stated in that sentence.

5. **Clean optional fields.**
   - Omit `section_summary` completely if no exact objective/thesis sentence in the paper names the target entity. Never emit an empty `section_summary` object.
   - Set `study_type` strictly per `JSON_CONTRACT` (copy recorded study type verbatim when supplied).
   - Keep `heading` with its exact Markdown hashes (e.g., `"## Healing Properties"`) and `parent_heading` as `""` for top-level `##` headings.

<!-- DISTILLED_LESSONS_START -->
<!-- Distilled lessons from merged human-reviewed PR revisions are appended below. -->
<!-- DISTILLED_LESSONS_END -->
