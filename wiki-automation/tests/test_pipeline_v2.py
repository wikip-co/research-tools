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

    def test_skill_distill_multi_case_regression_gating(self) -> None:
        import json

        from wiki_automation import skill_distill as sd

        self.assertEqual(sd.parse_pr_number_list(["34,35", "#36", "35, 37"]), [34, 35, 36, 37])

        baseline = {
            "total_cases": 3,
            "validated_cases": 3,
            "all_validated": True,
            "mean_score": 8.0,
            "cases": [
                {"pr_number": 34, "validation_ok": True, "best_score": 8, "status": "validated_draft", "reason": None},
                {"pr_number": 35, "validation_ok": True, "best_score": 8, "status": "validated_draft", "reason": None},
                {"pr_number": 36, "validation_ok": True, "best_score": 8, "status": "validated_draft", "reason": None},
            ],
        }
        improved = {
            "total_cases": 3,
            "validated_cases": 3,
            "all_validated": True,
            "mean_score": 8.67,
            "cases": [
                {"pr_number": 34, "validation_ok": True, "best_score": 9, "status": "validated_draft", "reason": None},
                {"pr_number": 35, "validation_ok": True, "best_score": 9, "status": "validated_draft", "reason": None},
                {"pr_number": 36, "validation_ok": True, "best_score": 8, "status": "validated_draft", "reason": None},
            ],
        }
        ok_check = sd.compare_regression_results(baseline, improved)
        self.assertTrue(ok_check["passed"])
        self.assertEqual(len(ok_check["improvements"]), 2)
        self.assertEqual(ok_check["regressions"], [])

        # Candidate drops PR #36 by 3 points -> fails regression gate
        score_regressed = {
            "total_cases": 3,
            "validated_cases": 3,
            "all_validated": True,
            "mean_score": 7.67,
            "cases": [
                {"pr_number": 34, "validation_ok": True, "best_score": 9, "status": "validated_draft", "reason": None},
                {"pr_number": 35, "validation_ok": True, "best_score": 9, "status": "validated_draft", "reason": None},
                {"pr_number": 36, "validation_ok": True, "best_score": 5, "status": "validated_draft", "reason": None},
            ],
        }
        bad_score = sd.compare_regression_results(baseline, score_regressed, max_case_drop=1)
        self.assertFalse(bad_score["passed"])
        self.assertTrue(any(r["kind"] == "score_drop" and r["pr_number"] == 36 for r in bad_score["regressions"]))

        # Candidate breaks deterministic validation on PR #35 even without baseline -> fails gate
        broken = {
            "total_cases": 2,
            "validated_cases": 1,
            "all_validated": False,
            "mean_score": 4.5,
            "cases": [
                {"pr_number": 34, "validation_ok": True, "best_score": 9, "status": "validated_draft", "reason": None},
                {"pr_number": 35, "validation_ok": False, "best_score": 0, "status": "needs_review", "reason": "deterministic_quality_gate_failed"},
            ],
        }
        bad_val = sd.compare_regression_results(None, broken)
        self.assertFalse(bad_val["passed"])
        self.assertTrue(any(r["kind"] == "validation_failed" and r["pr_number"] == 35 for r in bad_val["regressions"]))

        # End-to-end mocked multi-case run_skill_distill must NOT promote when regression case fails
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            skill_file = root / "local_research_skill.md"
            original_skill = "# Skill\n<!-- DISTILLED_LESSONS_START -->\n<!-- DISTILLED_LESSONS_END -->\n"
            skill_file.write_text(original_skill, encoding="utf-8")

            def fake_prepare(*, pr_number: int, **kwargs) -> dict:
                cdir = root / "runtime" / "distill" / "cases" / f"pr-{pr_number}"
                cdir.mkdir(parents=True, exist_ok=True)
                pkt = cdir / "packet.json"
                pkt.write_text(json.dumps({"title": f"Paper {pr_number}", "body_markdown": "Body"}), encoding="utf-8")
                (cdir / "initial_local.patch").write_text("diff a", encoding="utf-8")
                (cdir / "approved_reference.patch").write_text("diff b", encoding="utf-8")
                (cdir / "human_feedback.json").write_text("{}", encoding="utf-8")
                meta = {
                    "pr_number": pr_number,
                    "pr_title": f"PR {pr_number}",
                    "source_url": f"https://example.org/{pr_number}",
                    "alert_name": "",
                    "base_sha": "origin/main",
                    "domain": "Natural Healing",
                    "packet_path": str(pkt),
                    "case_dir": str(cdir),
                }
                (cdir / "case.json").write_text(json.dumps(meta), encoding="utf-8")
                return meta

            def fake_publish(**kwargs) -> dict:
                if kwargs["source"].endswith("/34"):
                    return {"status": "validated_draft", "reason": None, "duration_seconds": 1.0, "plan_validation": {"ok": True}, "artifacts": {}}
                return {"status": "needs_review", "reason": "deterministic_quality_gate_failed", "duration_seconds": 1.0, "plan_validation": {"ok": False}, "artifacts": {}}

            def fake_judge(**kwargs) -> dict:
                if kwargs["student_report"]["status"] == "validated_draft":
                    return {"verdict": "match", "score": 9, "note": "great"}
                return {"verdict": "broken", "score": 1, "note": "failed"}

            with (
                patch.object(sd, "prepare_distill_case", side_effect=fake_prepare),
                patch.object(sd, "load_local_research_skill", return_value=(original_skill, skill_file, "abc123")),
                patch.object(
                    sd,
                    "propose_skill_update",
                    return_value={
                        "lesson_title": "Test rule",
                        "divergence_summary": "gap",
                        "lesson_markdown": "- Do better.",
                        "acceptance_criteria": ["valid"],
                    },
                ),
                patch.object(sd, "configured_client_values", return_value=("http://127.0.0.1:8080/v1", "test-model")),
                patch.object(sd, "run_local_publish", side_effect=fake_publish),
                patch.object(sd, "judge_student_trial", side_effect=fake_judge),
            ):
                res = sd.run_skill_distill(
                    pr_number=34,
                    regression_prs=[35],
                    content_repo=root,
                    tools_root=root,
                    promote=True,
                    allow_unmerged=True,
                )
            self.assertFalse(res["promoted"])
            self.assertEqual(res["suite_prs"], [34, 35])
            self.assertEqual(res["suite_validated_cases"], 1)
            self.assertEqual(res["suite_total_cases"], 2)
            self.assertEqual(skill_file.read_text(encoding="utf-8"), original_skill)
            self.assertTrue(Path(res["report_markdown_path"]).is_file())
            self.assertTrue(Path(res["report_json_path"]).is_file())

    def test_distill_harness_fixes_springer_link_animal_scope_and_fatty_acid_aliases(self) -> None:
        from wiki_automation.local_publish import (
            SIMPLE_MAX_DRAFT_OUTPUT_TOKENS,
            entity_mentioned_in_quote,
            extract_entity_aliases,
            normalize_simple_draft_plan,
            phrase_in_text,
            simple_bullet_text_from_quote,
            validate_simple_draft_plan,
        )

        # 1) Token ceiling raised to avoid truncating rich review-paper plans at 6000 tokens
        self.assertGreaterEqual(SIMPLE_MAX_DRAFT_OUTPUT_TOKENS, 10000)

        # 2) Bare / half-stripped / multiline Springer tooltip anchor link is cleaned cleanly
        dirty = (
            'Specifically, 100 mg Lipoic Acid/kg/day for 2 weeks i.p. '
            '[[38](/article/10.1186/s12986-025-00954-9#ref-CR38 "U. Cakatay; Biogerontology 2005, 6 (2), 87–93.\n'
            '                  https://doi.org/10.1007/s10522-005-3462-x\n\n                ")] '
            'showed prooxidant effects.'
        )
        cleaned = simple_bullet_text_from_quote(dirty)
        self.assertNotIn("/article/", cleaned)
        self.assertNotIn("#ref-CR38", cleaned)
        self.assertIn("prooxidant effects.", cleaned)
        dirty_bare = (
            'Aged individuals [(/article/10.1186/s12986-025-00954-9#ref-CR61 "U. Cakatay; 2005.\n'
            '  https://doi.org/10.1016/j.archger.2004.09.001 ")] may experience side effects.'
        )
        cleaned_bare = simple_bullet_text_from_quote(dirty_bare)
        self.assertNotIn("/article/", cleaned_bare)
        self.assertNotIn("#ref-CR61", cleaned_bare)
        self.assertIn("may experience side effects.", cleaned_bare)

        # 3) Plural entity matches singular AND omega-3 PUFA / omega-3 FAs shorthands
        self.assertTrue(phrase_in_text("Omega-3 Fatty Acids", "genetically predicted omega-3 fatty acid levels"))
        fa_packet = {
            "title": "Dietary Omega-3 Fatty Acids in Skin Disease: A Systematic Review",
            "study_type": "Systematic Review",
            "abstract": "Interventional studies examined omega-3 PUFA and dietary omega-3 FAs in human psoriasis.",
            "body_markdown": "Dietary omega-3 FAs reduced skin inflammation and omega-3 PUFA supplementation improved outcomes.",
        }
        aliases = extract_entity_aliases(fa_packet, "Omega-3 Fatty Acids")
        self.assertTrue(any(a.lower() == "omega-3 pufa" for a in aliases))
        self.assertTrue(any(a.lower() == "omega-3 fas" for a in aliases))
        self.assertTrue(entity_mentioned_in_quote("Omega-3 Fatty Acids", "Dietary omega-3 FAs reduced inflammation.", aliases))

        # 4) Animal-scope normalization on preclinical packet prepends whitelisted prefix
        preclinical_packet = {
            "title": "Green tea in preclinical cancer models: a systematic review",
            "study_type": "Systematic Review",
            "abstract": "Preclinical animal studies evaluated green tea on tumor volume.",
            "body_markdown": "Green tea significantly decreased tumor volume across pooled studies (Hedge's g = -1.76, p = 0.01).",
        }
        plan_pre = {
            "decision": "publish_changes",
            "study_type": "Systematic Review",
            "target_proposals": [
                {
                    "operation": "append_existing",
                    "target_path": "Natural Healing/Botanicals/Teas/green-tea.md",
                    "target_entity": "Green Tea",
                    "heading": "### Cancer",
                    "parent_heading": "## Disease / Symptom Treatment",
                    "rationale": "Preclinical meta-analysis.",
                    "bullets": [
                        {
                            "text": "Green tea significantly decreased tumor volume across pooled studies (Hedge's g = -1.76, p = 0.01).",
                            "source_quote": "Green tea significantly decreased tumor volume across pooled studies (Hedge's g = -1.76, p = 0.01).",
                            "source_section": "Abstract",
                            "claim_kind": "source_finding",
                            "evidence_scope": "animal",
                            "subsection": "Anticancer",
                        }
                    ],
                }
            ],
        }
        actions_pre = normalize_simple_draft_plan(plan_pre, packet=preclinical_packet)
        self.assertTrue(any(a["action"] == "added_preclinical_scope_prefix" for a in actions_pre))
        self.assertTrue(plan_pre["target_proposals"][0]["bullets"][0]["text"].startswith("In preclinical models, "))
        val_pre = validate_simple_draft_plan(
            plan_pre,
            packet=preclinical_packet,
            candidate_paths={"Natural Healing/Botanicals/Teas/green-tea.md"},
            existing_paths={"Natural Healing/Botanicals/Teas/green-tea.md"},
            domain="Natural Healing",
            candidate_metadata={"Natural Healing/Botanicals/Teas/green-tea.md": {"title": "Green Tea"}},
        )
        self.assertTrue(val_pre.ok, val_pre.issues)

        # 5) Mis-tagged animal bullet with no species cue on mixed review normalizes to review_summary
        mixed_packet = {
            "title": "Resveratrol in Cancer: A Narrative Review",
            "study_type": "Review",
            "abstract": "Resveratrol acts across clinical and preclinical cancer studies.",
            "body_markdown": "Resveratrol therapy results in a marked upregulation of HER2 expression and decreased ERa protein.",
        }
        plan_mix = {
            "decision": "publish_changes",
            "study_type": "Review",
            "target_proposals": [
                {
                    "operation": "append_existing",
                    "target_path": "Natural Healing/Chemicals/Polyphenols/resveratrol.md",
                    "target_entity": "Resveratrol",
                    "heading": "## Healing Properties",
                    "rationale": "Review mechanism.",
                    "bullets": [
                        {
                            "text": "Resveratrol therapy results in a marked upregulation of HER2 expression and decreased ERa protein.",
                            "source_quote": "Resveratrol therapy results in a marked upregulation of HER2 expression and decreased ERa protein.",
                            "source_section": "Abstract",
                            "claim_kind": "source_finding",
                            "evidence_scope": "animal",
                            "subsection": "Anticancer",
                        }
                    ],
                }
            ],
        }
        actions_mix = normalize_simple_draft_plan(plan_mix, packet=mixed_packet)
        self.assertTrue(any(a["action"] == "normalized_unscoped_animal_bullet_on_mixed_review" for a in actions_mix))
        self.assertEqual(plan_mix["target_proposals"][0]["bullets"][0]["evidence_scope"], "review_summary")

    def test_recover_truncated_simple_draft_json_salvages_complete_bullets(self) -> None:
        from wiki_automation.local_publish import recover_truncated_simple_draft_json

        truncated = """{
  "decision": "publish_changes",
  "study_type": "Systematic Review",
  "target_proposals": [
    {
      "operation": "append_existing",
      "target_path": "Natural Healing/Chemicals/Polyphenols/Flavonoids/Flavonols/quercetin.md",
      "target_entity": "Quercetin",
      "parent_heading": "## Disease / Symptom Treatment",
      "heading": "### MASLD",
      "rationale": "MASLD meta-analysis.",
      "bullets": [
        {
          "text": "Quercetin significantly reduced liver enzymes (ALT, AST, GGT).",
          "source_quote": "Quercetin significantly reduced liver enzymes (ALT, AST, GGT).",
          "source_section": "Abstract",
          "claim_kind": "source_finding",
          "evidence_scope": "review_summary",
          "subsection": "Liver Health"
        },
        {
          "text": "According to EFSA guidelines, 1000 mg/day for 3 months is safe.",
          "source_quote": "According to the European Food Safety Authority (EFSA) Guidelines, a daily dose of 1000 mg of"""
        recovered = recover_truncated_simple_draft_json(truncated)
        self.assertIsNotNone(recovered)
        assert recovered is not None
        self.assertEqual(recovered["decision"], "publish_changes")
        self.assertEqual(len(recovered["target_proposals"]), 1)
        self.assertEqual(len(recovered["target_proposals"][0]["bullets"]), 1)
        self.assertIn("ALT, AST, GGT", recovered["target_proposals"][0]["bullets"][0]["text"])

        # Truncated before any complete bullet returns None instead of fabricating data
        too_early = '{"decision": "publish_changes", "target_proposals": [{"target_path": "a.md", "bullets": [{"text": "half'
        self.assertIsNone(recover_truncated_simple_draft_json(too_early))


if __name__ == "__main__":
    unittest.main()
