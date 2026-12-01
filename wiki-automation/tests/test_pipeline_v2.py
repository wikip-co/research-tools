from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from wiki_automation.archive import (
    candidate_pdf_urls,
    capture_source_archive,
    upload_archive_to_proton_drive,
)
from wiki_automation.local_publish import (
    duplicate_identifiers,
    entity_mentioned_in_quote,
    expand_entity_aliases,
    extract_entity_aliases,
    load_local_research_skill,
    normalize_simple_draft_plan,
    simple_prompt_source_packet,
    validate_simple_draft_plan,
)
from wiki_automation.pr_revise import extract_source_url_from_pr_body
from wiki_automation.skill_distill import apply_lesson_to_skill


class PipelineV2Tests(unittest.TestCase):
    def test_extract_entity_aliases_handles_paper_defined_abbreviation(self) -> None:
        packet = {
            "title": "Review of the Medicinal Effects of Tualang Honey",
            "abstract": "Tualang honey (TH) is a Malaysian multifloral jungle honey. Findings thus far show that, TH has antimicrobial and wound-healing attributes.",
            "body_markdown": "## Abstract\n\nTualang honey (TH) is a Malaysian honey.\n\n## Conclusion\n\nTH shows bactericidal and bacteriostatic activity against gram-positive and gram-negative bacteria.",
        }
        aliases = extract_entity_aliases(packet, "Tualang Honey")
        self.assertIn("TH", aliases)
        gt_packet = {
            "abstract": "We evaluated green tea extract (GTE) and green tea polyphenol-enriched product (GTP) in mouse models.",
        }
        gt_aliases = extract_entity_aliases(gt_packet, "Green Tea")
        self.assertIn("GTE", gt_aliases)
        self.assertIn("GTP", gt_aliases)
        quote = "TH shows bactericidal and bacteriostatic activity against gram-positive and gram-negative bacteria."
        self.assertTrue(entity_mentioned_in_quote("Tualang Honey", quote, aliases))
        expanded = expand_entity_aliases(quote, "Tualang Honey", aliases)
        self.assertIn("Tualang Honey shows bactericidal", expanded)

    def test_simple_validator_accepts_paper_abbreviation_in_quote_with_expanded_text(self) -> None:
        packet = {
            "title": "Review of Tualang Honey",
            "url": "https://pmc.ncbi.nlm.nih.gov/articles/PMC3743976/",
            "study_type": "Review",
            "abstract": "Tualang honey (TH) is a Malaysian multifloral jungle honey.",
            "body_markdown": (
                "## Abstract\n\nTualang honey (TH) is a Malaysian multifloral jungle honey.\n\n"
                "## Antimicrobial Activity\n\n"
                "TH shows bactericidal and bacteriostatic activity against a number of gram-positive and gram-negative bacteria.\n"
            ),
        }
        plan = {
            "decision": "publish_changes",
            "study_type": "Review",
            "target_proposals": [
                {
                    "operation": "append_existing",
                    "target_path": "Natural Healing/Bee Products/tualang-honey.md",
                    "target_entity": "Tualang Honey",
                    "heading": "## Healing Properties",
                    "rationale": "Direct review findings for Tualang Honey.",
                    "section_summary": {"text": "", "source_quote": "", "source_section": ""},
                    "bullets": [
                        {
                            "text": "Tualang honey shows bactericidal and bacteriostatic activity against a number of gram-positive and gram-negative bacteria.",
                            "source_quote": "TH shows bactericidal and bacteriostatic activity against a number of gram-positive and gram-negative bacteria.",
                            "source_section": "Antimicrobial Activity",
                            "claim_kind": "source_finding",
                            "evidence_scope": "review_summary",
                            "subsection": "Antimicrobial",
                        }
                    ],
                }
            ],
        }
        actions = normalize_simple_draft_plan(plan, packet=packet)
        self.assertTrue(any(a["action"] == "dropped_empty_section_summary" for a in actions))
        self.assertNotIn("section_summary", plan["target_proposals"][0])
        result = validate_simple_draft_plan(
            plan,
            packet=packet,
            candidate_paths={"Natural Healing/Bee Products/tualang-honey.md"},
            candidate_metadata={"Natural Healing/Bee Products/tualang-honey.md": {"title": "Tualang Honey"}},
            existing_paths={"Natural Healing/Bee Products/tualang-honey.md"},
            domain="Natural Healing",
        )
        self.assertTrue(result.ok, f"Unexpected issues: {result.issues}")

    def test_simple_prompt_source_packet_retains_review_body_sections_and_skips_methods(self) -> None:
        packet = {
            "title": "Medicinal Review",
            "body_markdown": (
                "## Abstract\n\nAbstract text.\n\n"
                "## Materials and Methods\n\nAssay buffer details.\n\n"
                "## Antimicrobial Activity\n\nSubstantive review finding about antimicrobial activity.\n\n"
                "## Wound Healing\n\nSubstantive review finding about wound healing.\n\n"
                "## References\n\n1. Ref one.\n"
            ),
        }
        prompt_pkt = simple_prompt_source_packet(packet)
        headings = [s["heading"] for s in prompt_pkt["claim_sections"]]
        self.assertIn("Antimicrobial Activity", headings)
        self.assertIn("Wound Healing", headings)
        self.assertNotIn("Materials and Methods", headings)
        self.assertNotIn("References", headings)

    def test_duplicate_identifiers_canonicalizes_pmc_urls(self) -> None:
        ids = duplicate_identifiers(
            {"url": "https://pmc.ncbi.nlm.nih.gov/articles/PMC3743976/"},
            "https://pmc.ncbi.nlm.nih.gov/articles/PMC3743976/",
        )
        self.assertIn("https://www.ncbi.nlm.nih.gov/pmc/articles/PMC3743976/", ids)
        self.assertIn("https://pmc.ncbi.nlm.nih.gov/articles/PMC3743976/", ids)

    def test_local_research_skill_loads(self) -> None:
        text, path, digest = load_local_research_skill()
        self.assertTrue(len(text) > 100)
        self.assertTrue(path.endswith("local_research_skill.md"))
        self.assertEqual(len(digest), 64)

    def test_candidate_pdf_urls_detects_pmc_and_mdpi(self) -> None:
        pmc_urls = candidate_pdf_urls(
            "https://pmc.ncbi.nlm.nih.gov/articles/PMC123456/",
            {"url": "https://pmc.ncbi.nlm.nih.gov/articles/PMC123456/"},
        )
        self.assertIn("https://pmc.ncbi.nlm.nih.gov/articles/PMC123456/pdf/", pmc_urls)
        mdpi_urls = candidate_pdf_urls(
            "https://www.mdpi.com/2072-6643/16/1/10",
            {"url": "https://www.mdpi.com/2072-6643/16/1/10"},
        )
        self.assertIn("https://www.mdpi.com/2072-6643/16/1/10/pdf", mdpi_urls)

    def test_capture_source_archive_local_file_and_mocked_proton_upload(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "paper.pdf"
            src.write_bytes(b"%PDF-1.4\n" + b"0" * 2048)
            archive_root = Path(tmp) / "archives"
            meta = capture_source_archive(str(src), archive_root=archive_root, packet={"title": "Test Paper"})
            self.assertEqual(meta["capture_method"], "local_copy")
            self.assertEqual(meta["archive_kind"], "pdf")
            self.assertTrue(Path(meta["archive_path"]).is_file())

            fake_cli = Path(tmp) / "proton-drive"
            fake_cli.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            fake_cli.chmod(0o755)

            class FakeProc:
                def __init__(self, stdout: str) -> None:
                    self.returncode = 0
                    self.stdout = stdout
                    self.stderr = ""

            with patch("wiki_automation.archive._run_proton") as mock_run:
                mock_run.side_effect = [
                    FakeProc("{}"),  # create-folder
                    FakeProc('{"ok": true}'),  # upload
                    FakeProc('{"url": "https://drive.proton.me/urls/TEST123#abc"}'),  # set-url
                ]
                res = upload_archive_to_proton_drive(
                    Path(meta["archive_path"]),
                    subdir="2026",
                    proton_cli=str(fake_cli),
                )
                self.assertTrue(res["uploaded"])
                self.assertEqual(res["public_url"], "https://drive.proton.me/urls/TEST123#abc")

    def test_pr_revise_and_skill_distill_helpers(self) -> None:
        url = extract_source_url_from_pr_body("Local update.\n\nSource: https://pmc.ncbi.nlm.nih.gov/articles/PMC999/\n")
        self.assertEqual(url, "https://pmc.ncbi.nlm.nih.gov/articles/PMC999/")
        skill, _, _ = load_local_research_skill()
        updated = apply_lesson_to_skill(skill, 42, "Preserve quantitative p-values", "- Always retain p-values.")
        self.assertIn("PR #42", updated)
        self.assertIn("Always retain p-values.", updated)

    def test_springer_citation_cleanup_and_title_stripping(self) -> None:
        from wiki_automation.local_publish import clean_source_title, dead_anchor_links, simple_bullet_text_from_quote

        raw = (
            'Furthermore, curcumin has been shown to improve glycemic control and lipid metabolism '
            '[[8](/article/10.1186/s12906-025-04951-6#ref-CR8 "Chien YJ, et al. Effects of Curcumin. Nutrients. 2021;13(2):684.")].'
        )
        cleaned = simple_bullet_text_from_quote(raw)
        self.assertEqual(
            cleaned,
            "Furthermore, curcumin has been shown to improve glycemic control and lipid metabolism.",
        )
        self.assertEqual(
            clean_source_title(
                {
                    "title": "Effects of curcumin on knee OA | BMC Complementary Medicine and Therapies | Springer Nature Link",
                    "journal": "BMC Complementary Medicine and Therapies",
                }
            ),
            "Effects of curcumin on knee OA",
        )
        self.assertTrue(dead_anchor_links("Broken [(/article/10.1186/s12906-025-04951-6#ref-CR5"))

    def test_normalization_prunes_stray_off_entity_bullets_when_valid_ones_exist(self) -> None:
        packet = {
            "title": "Curcumin meta-analysis",
            "study_type": "Meta Analysis",
            "body_markdown": (
                "## Results\n\n"
                "Curcumin significantly lowered serum CRP and TNF-alpha levels in patients with knee OA.\n"
                "The visual analysis of the funnel plots revealed no publication bias.\n"
            ),
        }
        plan = {
            "decision": "publish_changes",
            "study_type": "Meta Analysis",
            "target_proposals": [
                {
                    "operation": "append_existing",
                    "target_path": "Natural Healing/Chemicals/curcumin.md",
                    "target_entity": "Curcumin",
                    "heading": "## Healing Properties",
                    "rationale": "Curcumin OA meta-analysis.",
                    "bullets": [
                        {
                            "text": "Curcumin significantly lowered serum CRP and TNF-alpha levels in patients with knee OA.",
                            "source_quote": "Curcumin significantly lowered serum CRP and TNF-alpha levels in patients with knee OA.",
                            "source_section": "Results",
                            "claim_kind": "source_finding",
                            "evidence_scope": "review_summary",
                            "subsection": "Anti-Inflammatory Effects",
                        },
                        {
                            "text": "The visual analysis of the funnel plots revealed no publication bias.",
                            "source_quote": "The visual analysis of the funnel plots revealed no publication bias.",
                            "source_section": "Results",
                            "claim_kind": "source_finding",
                            "evidence_scope": "review_summary",
                            "subsection": "Anti-Inflammatory Effects",
                        },
                    ],
                }
            ],
        }
        actions = normalize_simple_draft_plan(plan, packet=packet)
        self.assertEqual(len(plan["target_proposals"][0]["bullets"]), 1)
        self.assertTrue(any(a["action"] == "dropped_off_entity_bullet" for a in actions))

    def test_rendered_heading_nesting_empty_stub_and_footnote_cleanup(self) -> None:
        from wiki_automation.local_publish import (
            apply_draft_plan,
            rendered_heading_issues,
            validate_rendered_markdown,
        )

        original = (
            "---\ntitle: Curcumin\ntags:\n- Bone Health\n---\n\n"
            "Curcumin is a polyphenolic compound.\n\n"
            "## Healing Properties\n\n"
            "### Bone Health\n\n"
            "## Disease / Symptom Treatment\n\n"
            "### Osteoporosis\n\n"
            "Curcumin supports bone health.\n\n"
            "[^1]: \n"
            "**Title:** [ ]( )<br>\n"
            "**Publication:** [ ]( )<br>\n"
            "**Date:** <br>\n"
            "**Copy:** [archive](https://ipfs.io/ipfs/), [archive-mirror](https://cloudflare-ipfs.com/ipfs/)\n\n"
            "<!-- [^1]: \n"
            "**Title:** [ ]( )<br>\n"
            "**Publication:** [ ]( )<br>\n"
            " -->\n"
        )
        packet = {
            "title": "Curcumin OA Meta-Analysis",
            "doi": "10.1186/s12906-025-04951-6",
            "url": "https://link.springer.com/article/10.1186/s12906-025-04951-6",
            "journal": "BMC Complementary Medicine and Therapies",
            "pub_date": "2025-12",
            "study_type": "Meta Analysis",
            "authors": "Hsueh et al.",
            "abstract": "Curcumin reduced CRP in knee OA.",
        }
        plan_healing = {
            "heading": "## Healing Properties",
            "parent_heading": "",
            "bullets": [
                {
                    "text": "Curcumin significantly reduced serum CRP in knee OA.",
                    "source_quote": "Curcumin significantly reduced serum CRP in knee OA.",
                    "source_section": "Results",
                    "claim_kind": "source_finding",
                    "evidence_scope": "review_summary",
                    "subsection": "Anti-Inflammatory Effects",
                }
            ],
        }
        updated1 = apply_draft_plan(original, plan_healing, packet)
        # Inserted BEFORE trailing empty ### Bone Health stub
        self.assertLess(
            updated1.index("### Anti-Inflammatory Effects"),
            updated1.index("### Bone Health"),
        )
        # Empty [^1] stub replaced cleanly with real [^1] citation
        self.assertIn("[^1]: **Title:** [Curcumin OA Meta-Analysis]", updated1)
        self.assertNotIn("**Title:** [ ]( )", updated1)
        self.assertEqual(rendered_heading_issues(original, updated1), [])

        # Adding ### Osteoarthritis with child Knee Osteoarthritis must NOT emit empty ### Osteoarthritis + sibling ### Knee Osteoarthritis
        plan_disease = {
            "heading": "### Osteoarthritis",
            "parent_heading": "## Disease / Symptom Treatment",
            "bullets": [
                {
                    "text": "Curcumin led to a decrease in serum CRP in patients with knee OA.",
                    "source_quote": "Curcumin led to a decrease in serum CRP in patients with knee OA.",
                    "source_section": "Conclusion",
                    "claim_kind": "source_finding",
                    "evidence_scope": "review_summary",
                    "subsection": "Knee Osteoarthritis",
                }
            ],
        }
        updated2 = apply_draft_plan(updated1, plan_disease, packet)
        self.assertIn("### Osteoarthritis", updated2)
        self.assertNotIn("### Knee Osteoarthritis", updated2)
        self.assertEqual(rendered_heading_issues(updated1, updated2), [])
        val = validate_rendered_markdown(updated1, updated2, plan=plan_disease, packet=packet)
        self.assertTrue(val.ok, f"Unexpected rendered issues: {val.issues}")

        # Verify rendered_heading_issues catches an artificially introduced empty sibling heading
        broken = updated1 + "\n### Empty Section\n\n### Sibling Section\n\n- Content.[^1]\n"
        self.assertTrue(any("empty_added_heading" in i for i in rendered_heading_issues(updated1, broken)))

    def test_review_meta_statement_filtered_and_body_evidence_candidates_extracted(self) -> None:
        from wiki_automation.local_publish import (
            body_evidence_candidates,
            is_review_meta_statement,
            results_quantitative_sentences,
        )

        self.assertTrue(
            is_review_meta_statement(
                "The effect of lipoic acid on the accumulation of fat in the liver is emphasized following different diet models, with the main mechanisms being summarized."
            )
        )
        self.assertTrue(
            is_review_meta_statement(
                "Lipoic acid possesses excellent preventive effects on MASLD, which can provide new opportunities for clinical research."
            )
        )
        self.assertFalse(
            is_review_meta_statement(
                "Lipoic acid activates AMPK and downregulates SREBP-1c expression to reduce hepatic triglyceride accumulation by 42% in high-fat-diet rats."
            )
        )
        packet = {
            "title": "Lipoic acid in MASLD: a review",
            "study_type": "Review",
            "abstract": "Lipoic acid (LA) alleviates MASLD. The main mechanisms are being summarized.",
            "body_markdown": (
                "## Abstract\n\nLipoic acid (LA) alleviates MASLD. The main mechanisms are being summarized.\n\n"
                "## Lipoic acid and lipid metabolism\n\n"
                "In high-fat diet rats, supplementation with LA at 100 mg/kg for 8 weeks reduced hepatic triglyceride content by 42% and downregulated SREBP-1c expression.\n"
                "LA activates the AMPK signaling pathway to inhibit de novo lipogenesis and promote fatty acid beta-oxidation.\n\n"
                "## Oxidation mechanism of lipoic acid\n\n"
                "LA maintains cellular redox homeostasis through activating the NRF2 pathway and increasing superoxide dismutase activity.\n"
            ),
        }
        body_cands = body_evidence_candidates(packet, preferred_entity="Lipoic Acid")
        self.assertGreaterEqual(len(body_cands), 3)
        # Quantitative sentence prioritized first, and alias LA expanded to Lipoic Acid
        self.assertIn("42%", body_cands[0]["text"])
        self.assertIn("Lipoic Acid", body_cands[0]["text"])
        quant = results_quantitative_sentences(packet)
        self.assertTrue(any("42%" in s for s in quant))

        # Review meta bullet should be pruned during normalization when valid bullets exist
        plan = {
            "decision": "publish_changes",
            "study_type": "Review",
            "target_proposals": [
                {
                    "operation": "append_existing",
                    "target_path": "Natural Healing/Chemicals/lipoic-acid.md",
                    "target_entity": "Lipoic Acid",
                    "heading": "## Healing Properties",
                    "rationale": "Lipoic acid MASLD review.",
                    "bullets": [
                        {
                            "text": "Lipoic acid activates the AMPK signaling pathway to inhibit de novo lipogenesis and promote fatty acid beta-oxidation.",
                            "source_quote": "LA activates the AMPK signaling pathway to inhibit de novo lipogenesis and promote fatty acid beta-oxidation.",
                            "source_section": "Lipoic acid and lipid metabolism",
                            "claim_kind": "source_finding",
                            "evidence_scope": "review_summary",
                            "subsection": "Lipid Metabolism",
                        },
                        {
                            "text": "Lipoic acid mechanisms in MASLD are being summarized in this review.",
                            "source_quote": "LA activates the AMPK signaling pathway to inhibit de novo lipogenesis and promote fatty acid beta-oxidation.",
                            "source_section": "Lipoic acid and lipid metabolism",
                            "claim_kind": "source_finding",
                            "evidence_scope": "review_summary",
                            "subsection": "Liver Health",
                        },
                    ],
                }
            ],
        }
        # Give the meta bullet its own exact quote in packet to test meta pruning specifically
        meta_quote = "The main mechanisms are being summarized."
        packet["body_markdown"] += f"\nLipoic acid: {meta_quote}\n"
        plan["target_proposals"][0]["bullets"][1]["source_quote"] = f"Lipoic acid: {meta_quote}"
        plan["target_proposals"][0]["bullets"][1]["text"] = f"Lipoic acid: {meta_quote}"
        actions = normalize_simple_draft_plan(plan, packet=packet)
        self.assertEqual(len(plan["target_proposals"][0]["bullets"]), 1)
        self.assertTrue(any(a["action"] == "dropped_review_meta_bullet" for a in actions))

    def test_source_is_preclinical_distinguishes_mixed_reviews_from_animal_only(self) -> None:
        from wiki_automation.local_publish import source_is_preclinical

        mixed_review = {
            "title": "Specialized Pro-Resolving Lipid Mediators and Dietary Omega-3/6 Fatty Acids in Selected Inflammatory Skin Diseases: A Systematic Review",
            "study_type": "Systematic Review",
            "abstract": "Eligible studies included experimental, animal, mechanistic human, and interventional research examining omega-3 fatty acids.",
        }
        self.assertFalse(source_is_preclinical(mixed_review))

        preclinical_review = {
            "title": "A systematic review and meta-analysis of the effects of green tea in preclinical animal models of cancer",
            "study_type": "Systematic Review",
            "abstract": "Preclinical rodent studies were synthesized to assess tumor volume in mice and rats.",
        }
        self.assertTrue(source_is_preclinical(preclinical_review))

        human_rct = {
            "title": "Efficacy of garlic in women with PCOS: a randomized controlled trial",
            "study_type": "Randomized Controlled Trial",
            "abstract": "Building on prior animal studies, 80 patients were randomized to garlic or placebo for 12 weeks.",
        }
        self.assertFalse(source_is_preclinical(human_rct))

        rat_experiment = {
            "title": "Effects of omega-3 supplementation on hepatic steatosis",
            "study_type": "Research Article",
            "abstract": "High-fat diet rats received omega-3 fatty acids for 8 weeks.",
        }
        self.assertTrue(source_is_preclinical(rat_experiment))

    def test_archive_unpaywall_retry_chromium_pdf_fallback_and_challenge_guard(self) -> None:
        from wiki_automation import archive as archive_mod

        self.assertTrue(
            archive_mod._looks_like_challenge_or_interstitial(
                b"<!doctype html><base href='https://www.google.com/recaptcha/challengepage/'>"
            )
        )
        self.assertFalse(
            archive_mod._looks_like_challenge_or_interstitial(
                b"<!doctype html><html><body><h1>Resveratrol in Cancer</h1></body></html>"
            )
        )

        # 1) Unpaywall OA-PDF retry succeeds when primary PMC /pdf/ fails
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            def fake_download(url: str, dest: Path, *, timeout: int = 45) -> tuple[bool, str]:
                if "frontiersin.org" in url:
                    dest.write_bytes(b"%PDF-1.7\n" + b"0" * 4096)
                    return True, url
                return False, "not_pdf:text/html"

            with (
                patch.object(archive_mod, "_download_pdf", side_effect=fake_download),
                patch.object(
                    archive_mod,
                    "fetch_unpaywall_pdf_urls",
                    return_value=["https://www.frontiersin.org/articles/10.3389/fonc.2025.1579470/pdf"],
                ),
            ):
                meta = archive_mod.capture_source_archive(
                    "https://pmc.ncbi.nlm.nih.gov/articles/PMC12497591/",
                    archive_root=root,
                    packet={
                        "url": "https://pmc.ncbi.nlm.nih.gov/articles/PMC12497591/",
                        "doi": "10.3389/fonc.2025.1579470",
                        "title": "Green tea cancer meta-analysis",
                    },
                )
            self.assertEqual(meta["capture_method"], "unpaywall_pdf")
            self.assertEqual(meta["archive_kind"], "pdf")
            self.assertTrue(Path(meta["archive_path"]).is_file())

        # 2) PMC URL prefers chromium_pdf when native/Unpaywall PDF fail (skips 90s html2svg timeout)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            def fake_chromium(url: str, dest: Path, *, wait_ms: int = 1500, timeout: int = 60) -> tuple[bool, str]:
                dest.write_bytes(b"%PDF-1.4\n" + b"1" * 8192)
                return True, "chromium_pdf:status=200,body_chars=45000"

            with (
                patch.object(archive_mod, "_download_pdf", return_value=(False, "not_pdf:text/html")),
                patch.object(archive_mod, "fetch_unpaywall_pdf_urls", return_value=[]),
                patch.object(archive_mod, "capture_with_chromium_pdf", side_effect=fake_chromium) as mock_chr,
                patch.object(archive_mod, "capture_with_html2svg") as mock_svg,
            ):
                meta = archive_mod.capture_source_archive(
                    "https://pmc.ncbi.nlm.nih.gov/articles/PMC12953729/",
                    archive_root=root,
                    packet={
                        "url": "https://pmc.ncbi.nlm.nih.gov/articles/PMC12953729/",
                        "doi": "10.1002/hsr2.71995",
                        "title": "Resveratrol cancer review",
                    },
                )
            self.assertEqual(meta["capture_method"], "chromium_pdf")
            self.assertEqual(mock_chr.call_count, 1)
            self.assertEqual(mock_svg.call_count, 0)

        # 3) Non-PMC page falls back from html2svg timeout to chromium_pdf
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            def fake_chromium2(url: str, dest: Path, *, wait_ms: int = 1500, timeout: int = 60) -> tuple[bool, str]:
                dest.write_bytes(b"%PDF-1.4\n" + b"2" * 8192)
                return True, "chromium_pdf:status=200,body_chars=12000"

            with (
                patch.object(archive_mod, "_download_pdf", return_value=(False, "not_pdf:text/html")),
                patch.object(archive_mod, "fetch_unpaywall_pdf_urls", return_value=[]),
                patch.object(archive_mod, "capture_with_html2svg", return_value=(False, "html2svg_timeout_90s")),
                patch.object(archive_mod, "capture_with_chromium_pdf", side_effect=fake_chromium2),
            ):
                meta = archive_mod.capture_source_archive(
                    "https://example.org/study/123",
                    archive_root=root,
                    packet={"url": "https://example.org/study/123", "doi": "10.1000/test", "title": "Study"},
                )
            self.assertEqual(meta["capture_method"], "chromium_pdf")

        # 4) Raw HTML fallback refuses to archive a reCAPTCHA challenge page
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with (
                patch.object(archive_mod, "_download_pdf", return_value=(False, "not_pdf:text/html")),
                patch.object(archive_mod, "fetch_unpaywall_pdf_urls", return_value=[]),
                patch.object(archive_mod, "capture_with_html2svg", return_value=(False, "html2svg_timeout_90s")),
                patch.object(archive_mod, "capture_with_chromium_pdf", return_value=(False, "chromium_pdf_blocked_challenge")),
                patch.object(
                    archive_mod,
                    "_fetch_public_bytes",
                    return_value=(
                        b"<!doctype html><base href='https://www.google.com/recaptcha/challengepage/'>",
                        "text/html",
                        "https://example.org/study/123",
                    ),
                ),
            ):
                with self.assertRaisesRegex(RuntimeError, "blocked by challenge"):
                    archive_mod.capture_source_archive(
                        "https://example.org/study/123",
                        archive_root=root,
                        packet={"url": "https://example.org/study/123", "title": "Blocked"},
                    )


if __name__ == "__main__":
    unittest.main()
