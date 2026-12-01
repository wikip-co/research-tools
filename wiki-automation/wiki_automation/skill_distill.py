from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .local_publish import (
    AgentCLIClient,
    configured_client_values,
    extract_json_object,
    load_local_research_skill,
    run_command,
    run_local_publish,
)
from .pr_revise import _locate_cached_source_run, fetch_pr_review_context

DISTILLED_START = "<!-- DISTILLED_LESSONS_START -->"
DISTILLED_END = "<!-- DISTILLED_LESSONS_END -->"


def _git_show_diff(repo: Path, base_ref: str, head_ref: str) -> str:
    return run_command(["git", "diff", f"{base_ref}..{head_ref}"], cwd=repo)


def prepare_distill_case(
    *,
    pr_number: int,
    content_repo: Path,
    tools_root: Path,
    repo_slug: str = "wikip-co/content",
    allow_unmerged: bool = False,
    trace_path: Path | None = None,
) -> dict[str, Any]:
    """Capture a reproducible skill-distill benchmark case from a merged/revised PR."""
    from .cli import scrape_source_packet

    pr_context = fetch_pr_review_context(
        pr_number=pr_number,
        content_repo=content_repo,
        repo_slug=repo_slug,
    )
    pr = pr_context["pr"]
    state = str(pr.get("state") or "").upper()
    if state != "MERGED" and not allow_unmerged:
        raise RuntimeError(
            f"PR #{pr_number} is in state '{state}', not MERGED. "
            "Only human-approved merged PRs should teach the local model (pass --allow-unmerged to override for testing)."
        )

    commits = pr.get("commits") or []
    base_sha = str(pr.get("baseRefOid") or "")
    head_sha = str(pr.get("headRefOid") or "")
    initial_sha = str((commits[0] or {}).get("oid") or head_sha) if commits else head_sha

    trace_data: dict[str, Any] = {}
    if trace_path and trace_path.is_file():
        trace_data = json.loads(trace_path.read_text(encoding="utf-8"))
    else:
        traces_dir = tools_root / "runtime" / "distill" / "traces"
        if traces_dir.is_dir():
            matches = sorted(traces_dir.glob(f"pr-{pr_number}-*.json"), reverse=True)
            if matches:
                trace_data = json.loads(matches[0].read_text(encoding="utf-8"))

    source_url = str(trace_data.get("source_url") or pr_context.get("source_url") or "")
    if not source_url:
        raise RuntimeError(f"Could not determine Source URL for PR #{pr_number}")

    case_dir = tools_root / "runtime" / "distill" / "cases" / f"pr-{pr_number}"
    case_dir.mkdir(parents=True, exist_ok=True)
    case_packet_path = case_dir / "packet.json"
    case_source_md = case_dir / "source.md"

    # Load or scrape the source packet once so student trials run offline and deterministically
    cached_pkt, cached_md = _locate_cached_source_run(tools_root, source_url)
    if trace_data.get("packet_path") and Path(trace_data["packet_path"]).is_file():
        cached_pkt = Path(trace_data["packet_path"])
    if trace_data.get("source_markdown_path") and Path(trace_data["source_markdown_path"]).is_file():
        cached_md = Path(trace_data["source_markdown_path"])

    if cached_pkt and cached_pkt.is_file():
        shutil.copy2(cached_pkt, case_packet_path)
        if cached_md and cached_md.is_file():
            shutil.copy2(cached_md, case_source_md)
    elif not case_packet_path.is_file():
        packet = scrape_source_packet(source_url, case_source_md)
        case_packet_path.write_text(json.dumps(packet, indent=2), encoding="utf-8")

    # Compute initial local commit diff vs final approved reference diff
    initial_diff = str(trace_data.get("before_pr_diff") or "")
    final_diff = str(pr_context.get("diff") or "")
    if trace_data.get("revision_diff") and not initial_diff:
        initial_diff = str(pr_context.get("diff") or "")
    if not initial_diff and base_sha and initial_sha:
        try:
            run_command(["git", "fetch", "origin"], cwd=content_repo)
            initial_diff = _git_show_diff(content_repo, base_sha, initial_sha)
        except Exception:
            initial_diff = final_diff

    (case_dir / "initial_local.patch").write_text(initial_diff, encoding="utf-8")
    (case_dir / "approved_reference.patch").write_text(final_diff, encoding="utf-8")
    (case_dir / "human_feedback.json").write_text(
        json.dumps(
            {
                "reviews_and_comments": pr_context["feedback_items"],
                "operator_instruction": trace_data.get("operator_instruction") or "",
                "frontier_summary": trace_data.get("frontier_summary") or "",
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    case_meta = {
        "pr_number": pr_number,
        "pr_title": pr.get("title"),
        "pr_url": pr.get("url"),
        "pr_state": state,
        "source_url": source_url,
        "base_sha": base_sha,
        "initial_sha": initial_sha,
        "head_sha": head_sha,
        "domain": "Natural Healing",
        "packet_path": str(case_packet_path),
        "source_markdown_path": str(case_source_md) if case_source_md.is_file() else "",
        "case_dir": str(case_dir),
        "prepared_at": datetime.now(timezone.utc).isoformat(),
    }
    (case_dir / "case.json").write_text(json.dumps(case_meta, indent=2) + "\n", encoding="utf-8")
    return case_meta


def propose_skill_update(
    *,
    teacher_backend: str,
    teacher_model: str,
    tools_root: Path,
    current_skill: str,
    case_meta: dict[str, Any],
    initial_diff: str,
    reference_diff: str,
    feedback_json: str,
) -> dict[str, Any]:
    """Ask the frontier teacher to diagnose the student->reference gap and propose a general skill lesson."""
    teacher = AgentCLIClient(teacher_backend, teacher_model, tools_root)
    system = (
        "You are a skill-distill teacher (modeled after sybil-solutions/skill-distill). "
        "Your job is to compare an open-weight local student model's initial research PR draft "
        "against the human-approved reference PR after frontier revisions, identify the FIRST concrete "
        "editorial or structural divergence, and write a concise, GENERAL lesson to add to the "
        "student's skill playbook so it handles future papers better.\n\n"
        "STRICT SKILL-DISTILL RULES:\n"
        "- NEVER copy paper-specific facts, claims, URLs, or answers into the skill.\n"
        "- Write short, imperative, verifiable rules, traps, and general patterns (1-4 bullets max).\n"
        "- Keep the total skill compact so the local model follows every rule reliably.\n"
        "- Return ONLY valid JSON matching the requested schema."
    )
    user = json.dumps(
        {
            "task": "distill_pr_revision_into_local_skill",
            "pr_number": case_meta["pr_number"],
            "current_local_research_skill": current_skill,
            "initial_local_draft_diff": initial_diff[:20000],
            "human_feedback_and_frontier_summary": feedback_json[:10000],
            "approved_reference_diff": reference_diff[:20000],
            "required_json_schema": {
                "divergence_summary": "exact first place the local draft fell short of the approved reference",
                "lesson_title": "short 3-7 word title for the new reusable rule",
                "lesson_markdown": "concise markdown bullet(s) to append to the distilled lessons section (general, no paper-specific content)",
                "acceptance_criteria": ["3-6 observable criteria to compare the student trial against the reference"],
            },
        },
        indent=2,
    )
    return teacher.json_completion(system=system, user=user, max_tokens=2000)


def apply_lesson_to_skill(current_skill: str, pr_number: int, lesson_title: str, lesson_markdown: str) -> str:
    """Append a distilled lesson inside the DISTILLED_LESSONS block without duplicating."""
    block = f"\n### Lesson (from PR #{pr_number}): {lesson_title.strip()}\n\n{lesson_markdown.strip()}\n"
    if DISTILLED_END in current_skill:
        return current_skill.replace(DISTILLED_END, block + "\n" + DISTILLED_END, 1)
    return current_skill.rstrip() + "\n\n" + DISTILLED_START + block + "\n" + DISTILLED_END + "\n"


def judge_student_trial(
    *,
    teacher_backend: str,
    teacher_model: str,
    tools_root: Path,
    reference_diff: str,
    student_diff: str,
    student_report: dict[str, Any],
    acceptance_criteria: list[str],
) -> dict[str, Any]:
    """Have the teacher score a local student trial against the approved reference."""
    teacher = AgentCLIClient(teacher_backend, teacher_model, tools_root)
    system = (
        "You are a strict skill-distill evaluator. Compare the local student model's produced patch "
        "against the human-approved reference patch. Return ONLY valid JSON.\n"
        "Verdicts: 'match' (equal quality you would present to the user), 'close' (minor gaps), "
        "'miss' (missing key findings, wrong structure, or weaker craft), 'broken' (failed validation or empty)."
    )
    user = json.dumps(
        {
            "acceptance_criteria": acceptance_criteria,
            "student_status": student_report.get("status"),
            "student_reason": student_report.get("reason"),
            "student_validation": student_report.get("plan_validation"),
            "approved_reference_diff": reference_diff[:20000],
            "student_produced_diff": student_diff[:20000],
            "required_json_schema": {
                "verdict": "match | close | miss | broken",
                "score": "integer 0-10",
                "divergence": "concrete gap or 'none'",
                "note": "what the student got right and wrong",
                "next_fix": "what to adjust if not match",
            },
        },
        indent=2,
    )
    raw = teacher.json_completion(system=system, user=user, max_tokens=1500)
    if isinstance(raw, dict):
        return raw
    return extract_json_object(str(raw))


def run_skill_distill(
    *,
    pr_number: int,
    content_repo: Path,
    tools_root: Path,
    teacher_backend: str = "codex",
    teacher_model: str = "",
    trials: int = 1,
    promote: bool = False,
    allow_unmerged: bool = False,
    repo_slug: str = "wikip-co/content",
    trace_path: Path | None = None,
) -> dict[str, Any]:
    """Run one complete skill-distill cycle on a merged/revised PR:
    1. Prepare reproducible case from PR commits + feedback + packet.json.
    2. Frontier teacher extracts a generalized lesson into a candidate skill.
    3. Run N clean local student trials (Qwen3.8-Flash-Next) with the candidate skill.
    4. Score trials deterministically + via teacher verdict and log to ledger.jsonl.
    5. Optionally promote candidate skill if deterministic gates pass and verdict is match/close.
    """
    case_meta = prepare_distill_case(
        pr_number=pr_number,
        content_repo=content_repo,
        tools_root=tools_root,
        repo_slug=repo_slug,
        allow_unmerged=allow_unmerged,
        trace_path=trace_path,
    )
    case_dir = Path(case_meta["case_dir"])
    packet = json.loads(Path(case_meta["packet_path"]).read_text(encoding="utf-8"))
    initial_diff = (case_dir / "initial_local.patch").read_text(encoding="utf-8")
    reference_diff = (case_dir / "approved_reference.patch").read_text(encoding="utf-8")
    feedback_json = (case_dir / "human_feedback.json").read_text(encoding="utf-8")

    current_skill, canonical_skill_path, base_skill_sha = load_local_research_skill()
    proposal = propose_skill_update(
        teacher_backend=teacher_backend,
        teacher_model=teacher_model,
        tools_root=tools_root,
        current_skill=current_skill,
        case_meta=case_meta,
        initial_diff=initial_diff,
        reference_diff=reference_diff,
        feedback_json=feedback_json,
    )

    candidate_skill_text = apply_lesson_to_skill(
        current_skill,
        pr_number,
        str(proposal.get("lesson_title") or f"PR #{pr_number} refinement"),
        str(proposal.get("lesson_markdown") or ""),
    )
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    cand_dir = tools_root / "runtime" / "distill" / "candidates" / f"pr-{pr_number}-{ts}"
    cand_dir.mkdir(parents=True, exist_ok=True)
    candidate_skill_path = cand_dir / "local_research_skill.md"
    candidate_skill_path.write_text(candidate_skill_text, encoding="utf-8")
    candidate_sha = hashlib.sha256(candidate_skill_text.encode("utf-8")).hexdigest()

    base_url, local_model = configured_client_values()
    base_ref = case_meta.get("base_sha") or "origin/main"
    trial_results: list[dict[str, Any]] = []

    for trial_idx in range(1, max(1, trials) + 1):
        trial_out = Path(tempfile.mkdtemp(prefix=f"distill-pr{pr_number}-t{trial_idx}-"))
        report = run_local_publish(
            source=case_meta["source_url"],
            alert_name="",
            content_repo=content_repo,
            tools_root=tools_root,
            output_dir=trial_out,
            base_url=base_url,
            model=local_model,
            backend="local",
            publish=False,
            base_ref=base_ref,
            pipeline="simple",
            domain=case_meta.get("domain") or "Natural Healing",
            skill_path=candidate_skill_path,
            preloaded_packet=packet,
        )
        patch_path = Path(report.get("artifacts", {}).get("proposed_patch") or "")
        student_diff = patch_path.read_text(encoding="utf-8") if patch_path.is_file() else ""
        verdict = judge_student_trial(
            teacher_backend=teacher_backend,
            teacher_model=teacher_model,
            tools_root=tools_root,
            reference_diff=reference_diff,
            student_diff=student_diff,
            student_report=report,
            acceptance_criteria=list(proposal.get("acceptance_criteria") or []),
        )
        trial_results.append(
            {
                "trial": trial_idx,
                "status": report.get("status"),
                "reason": report.get("reason"),
                "duration_seconds": report.get("duration_seconds"),
                "validation_ok": bool((report.get("plan_validation") or {}).get("ok")),
                "verdict": verdict,
                "report_path": report.get("report_path"),
                "patch_path": str(patch_path) if patch_path.is_file() else "",
            }
        )

    best_score = max(
        (int((t.get("verdict") or {}).get("score") or 0) for t in trial_results),
        default=0,
    )
    all_validated = all(t["status"] == "validated_draft" for t in trial_results)
    any_match_or_close = any(
        str((t.get("verdict") or {}).get("verdict") or "") in {"match", "close"}
        for t in trial_results
    )
    promoted = False
    if promote and all_validated and any_match_or_close and canonical_skill_path:
        Path(canonical_skill_path).write_text(candidate_skill_text, encoding="utf-8")
        promoted = True

    ledger_dir = tools_root / "runtime" / "distill"
    ledger_dir.mkdir(parents=True, exist_ok=True)
    ledger_entry = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "pr_number": pr_number,
        "teacher_backend": teacher_backend,
        "student_model": local_model,
        "base_skill_sha": base_skill_sha,
        "candidate_skill_sha": candidate_sha,
        "candidate_skill_path": str(candidate_skill_path),
        "lesson_title": proposal.get("lesson_title"),
        "divergence_summary": proposal.get("divergence_summary"),
        "trials": trial_results,
        "best_score": best_score,
        "all_validated": all_validated,
        "promoted": promoted,
    }
    with (ledger_dir / "ledger.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(ledger_entry) + "\n")

    reports_dir = ledger_dir / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    report_md_path = reports_dir / f"pr-{pr_number}-{ts}.md"
    lines = [
        f"# Skill-Distill Report: PR #{pr_number}",
        "",
        f"- **Student model:** `{local_model}`",
        f"- **Teacher backend:** `{teacher_backend}`",
        f"- **Lesson title:** {proposal.get('lesson_title')}",
        f"- **Divergence:** {proposal.get('divergence_summary')}",
        f"- **Candidate skill:** `{candidate_skill_path}` (`{candidate_sha[:12]}`)",
        f"- **Promoted:** `{promoted}`",
        "",
        "## Proposed Lesson",
        "",
        str(proposal.get("lesson_markdown") or ""),
        "",
        "## Student Trials",
        "",
        "| Trial | Status | Validated | Verdict | Score | Duration (s) | Note |",
        "| --- | --- | --- | --- | ---: | ---: | --- |",
    ]
    for t in trial_results:
        v = t.get("verdict") or {}
        lines.append(
            f"| {t['trial']} | `{t['status']}` | {t['validation_ok']} | `{v.get('verdict')}` | {v.get('score')} | {t['duration_seconds']} | {str(v.get('note') or '').replace('|', '/')} |"
        )
    report_md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    return {
        "status": "promoted" if promoted else ("validated" if all_validated else "needs_iteration"),
        "pr_number": pr_number,
        "lesson_title": proposal.get("lesson_title"),
        "divergence_summary": proposal.get("divergence_summary"),
        "candidate_skill_path": str(candidate_skill_path),
        "report_markdown_path": str(report_md_path),
        "best_score": best_score,
        "all_validated": all_validated,
        "promoted": promoted,
        "trials": trial_results,
    }
