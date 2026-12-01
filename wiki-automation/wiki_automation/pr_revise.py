from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .local_publish import (
    dead_anchor_links,
    publishing_policy,
    run_command,
    style_context,
)


def _gh_json(args: list[str], *, cwd: Path) -> Any:
    gh = shutil.which("gh")
    if not gh:
        raise FileNotFoundError("gh CLI is required for PR revision workflows")
    output = run_command([gh, *args], cwd=cwd)
    return json.loads(output) if output.strip() else {}


def extract_source_url_from_pr_body(body: str) -> str:
    match = re.search(r"(?im)^Source:\s*(https?://\S+)", body or "")
    return match.group(1).strip() if match else ""


def fetch_pr_review_context(
    *,
    pr_number: int,
    content_repo: Path,
    repo_slug: str = "wikip-co/content",
) -> dict[str, Any]:
    """Fetch PR metadata, reviews, inline diff comments, issue comments, and current diff."""
    pr = _gh_json(
        [
            "pr",
            "view",
            str(pr_number),
            "-R",
            repo_slug,
            "--json",
            "number,title,body,state,isDraft,url,headRefName,baseRefName,headRefOid,baseRefOid,files,commits,reviews,comments,reviewDecision",
        ],
        cwd=content_repo,
    )
    review_comments = _gh_json(
        ["api", f"repos/{repo_slug}/pulls/{pr_number}/comments"],
        cwd=content_repo,
    )
    gh = shutil.which("gh") or "gh"
    diff_text = run_command(
        [gh, "pr", "diff", str(pr_number), "-R", repo_slug],
        cwd=content_repo,
    )
    feedback_items: list[dict[str, Any]] = []
    for review in pr.get("reviews") or []:
        body = str(review.get("body") or "").strip()
        state = str(review.get("state") or "")
        author = str((review.get("author") or {}).get("login") or "")
        if body or state == "CHANGES_REQUESTED":
            feedback_items.append(
                {
                    "kind": "review",
                    "state": state,
                    "author": author,
                    "submitted_at": review.get("submittedAt") or "",
                    "body": body,
                }
            )
    if isinstance(review_comments, list):
        for item in review_comments:
            body = str(item.get("body") or "").strip()
            if not body:
                continue
            feedback_items.append(
                {
                    "kind": "inline_comment",
                    "path": str(item.get("path") or ""),
                    "line": item.get("line") or item.get("original_line"),
                    "author": str((item.get("user") or {}).get("login") or ""),
                    "created_at": item.get("created_at") or "",
                    "diff_hunk": str(item.get("diff_hunk") or ""),
                    "body": body,
                }
            )
    for comment in pr.get("comments") or []:
        body = str(comment.get("body") or "").strip()
        if not body or body.startswith("<!-- pr-revise-summary -->"):
            continue
        feedback_items.append(
            {
                "kind": "pr_comment",
                "author": str((comment.get("author") or {}).get("login") or ""),
                "created_at": comment.get("createdAt") or "",
                "body": body,
            }
        )
    return {
        "pr": pr,
        "source_url": extract_source_url_from_pr_body(str(pr.get("body") or "")),
        "feedback_items": feedback_items,
        "diff": diff_text,
    }


def list_pending_revision_prs(
    *,
    content_repo: Path,
    repo_slug: str = "wikip-co/content",
) -> list[dict[str, Any]]:
    """Return open PRs that have CHANGES_REQUESTED or unaddressed review comments."""
    prs = _gh_json(
        [
            "pr",
            "list",
            "-R",
            repo_slug,
            "--state",
            "open",
            "--json",
            "number,title,headRefName,isDraft,reviewDecision,reviews,comments,url",
        ],
        cwd=content_repo,
    )
    pending: list[dict[str, Any]] = []
    for pr in prs or []:
        has_changes_requested = pr.get("reviewDecision") == "CHANGES_REQUESTED" or any(
            str(r.get("state") or "") == "CHANGES_REQUESTED"
            for r in (pr.get("reviews") or [])
        )
        has_human_comment = any(
            not str(c.get("body") or "").startswith("<!-- pr-revise-summary -->")
            for c in (pr.get("comments") or [])
        )
        if has_changes_requested or has_human_comment:
            pending.append(pr)
    return pending


def _locate_cached_source_run(
    tools_root: Path, source_url: str
) -> tuple[Path | None, Path | None]:
    """Search local output run directories for a cached packet.json + source.md matching source_url."""
    if not source_url:
        return None, None
    normalized = source_url.strip().lower().rstrip("/")
    out_root = tools_root / "out"
    if not out_root.is_dir():
        return None, None
    for packet_path in sorted(
        out_root.rglob("packet.json"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    ):
        try:
            packet = json.loads(packet_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        urls = {
            str(packet.get(k) or "").strip().lower().rstrip("/")
            for k in ("url", "requested_url", "reference_url")
        }
        if normalized in urls:
            src_md = packet_path.with_name("source.md")
            return packet_path, (src_md if src_md.is_file() else None)
    return None, None


def _run_frontier_revision_agent(
    *,
    backend: str,
    model: str,
    worktree: Path,
    prompt: str,
    timeout_seconds: int = 900,
) -> tuple[str, list[str]]:
    """Invoke a frontier coding harness (codex, agy, or claude) inside the isolated PR worktree."""
    if backend not in {"codex", "agy", "claude"}:
        raise ValueError("PR revision backend must be one of: codex, agy, claude")
    env_var = f"{backend.upper()}_BIN"
    binary = os.environ.get(env_var, "").strip() or shutil.which(backend)
    if not binary:
        raise FileNotFoundError(f"{backend} CLI not found; install it or set {env_var}")

    if backend == "codex":
        cmd = [
            binary,
            "exec",
            "--ephemeral",
            "--sandbox",
            "workspace-write",
            "--color",
            "never",
            "--cd",
            str(worktree),
        ]
        if model:
            cmd.extend(["--model", model])
        cmd.append("-")
    elif backend == "agy":
        cmd = [
            binary,
            "--print",
            "--mode",
            "accept-edits",
            "--output-format",
            "text",
            "--disable-slash-commands",
        ]
        if model:
            cmd.extend(["--model", model])
    else:
        cmd = [
            binary,
            "--print",
            "--permission-mode",
            "acceptEdits",
            "--no-session-persistence",
            "--output-format",
            "text",
        ]
        if model:
            cmd.extend(["--model", model])

    proc = subprocess.run(
        cmd,
        cwd=worktree,
        input=prompt,
        text=True,
        capture_output=True,
        timeout=timeout_seconds,
        check=False,
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout).strip()[:2000]
        raise RuntimeError(f"{backend} revision failed ({proc.returncode}): {detail}")
    return proc.stdout.strip(), cmd


def build_revision_prompt(
    *,
    pr_context: dict[str, Any],
    instruction: str,
    source_markdown: str,
    tools_root: Path,
) -> str:
    pr = pr_context["pr"]
    changed_files = [str(f.get("path") or "") for f in (pr.get("files") or [])]
    feedback_json = json.dumps(pr_context["feedback_items"], indent=2)
    extra = f"\nADDITIONAL OPERATOR INSTRUCTION:\n{instruction.strip()}\n" if instruction.strip() else ""
    source_excerpt = source_markdown[:90000] if source_markdown else "(Source markdown unavailable; inspect existing provenance comments and citations carefully.)"
    return f"""You are revising an open research pull request in `wikip-co/content` to address human reviewer feedback.

PULL REQUEST: #{pr.get('number')} — {pr.get('title')}
SOURCE URL: {pr_context.get('source_url') or 'unknown'}
CHANGED FILES IN PR:
{json.dumps(changed_files, indent=2)}

HUMAN REVIEW FEEDBACK (address EVERY requested change accurately):
{feedback_json}
{extra}
CURRENT PR DIFF:
```diff
{pr_context.get('diff', '')[:30000]}
```

STYLE GUIDES (canonical policy):
{style_context(tools_root)}

FULL SCRAPED SOURCE ARTICLE:
{source_excerpt}

STRICT RULES:
1. Edit ONLY Markdown files in this repository worktree that are needed to satisfy the review feedback.
2. Preserve exact or near-verbatim scientific wording from the supplied source article. Never invent statistics, quotes, dosages, or citations not present in the source.
3. Preserve adjacent `<!-- provenance | ... -->` HTML comments with exact `source_quote` and `source_section` for every added or updated bullet.
4. Keep one shared bibliographic footnote for the paper; never add dead internal publisher anchors like `(#bb0010)`.
5. Do NOT run git commit or git push; leave clean edits in the worktree so the orchestrator can validate and commit them.
6. End your final response with a concise bulleted summary of each change made in response to the feedback.
"""


def run_pr_revision(
    *,
    pr_number: int,
    content_repo: Path,
    tools_root: Path,
    backend: str = "codex",
    model: str = "",
    instruction: str = "",
    repo_slug: str = "wikip-co/content",
    publish: bool = False,
) -> dict[str, Any]:
    """Revise an open content PR using a frontier harness and record a RevisionTrace for skill-distill."""
    from .cli import scrape_source_packet

    # Ensure policy integrity before invoking any model
    publishing_policy()
    pr_context = fetch_pr_review_context(
        pr_number=pr_number,
        content_repo=content_repo,
        repo_slug=repo_slug,
    )
    if not pr_context["feedback_items"] and not instruction.strip():
        return {
            "status": "no_feedback",
            "pr_number": pr_number,
            "message": "No review comments or operator instruction found for this PR.",
        }

    pr = pr_context["pr"]
    head_branch = str(pr.get("headRefName") or "")
    if not head_branch:
        raise RuntimeError(f"PR #{pr_number} has no headRefName")

    source_url = pr_context["source_url"]
    packet_path, source_md_path = _locate_cached_source_run(tools_root, source_url)
    source_markdown = ""
    if source_md_path and source_md_path.is_file():
        source_markdown = source_md_path.read_text(encoding="utf-8", errors="replace")
    elif source_url:
        tmp_md = Path(tempfile.mkdtemp(prefix="pr-revise-src-")) / "source.md"
        try:
            packet = scrape_source_packet(source_url, tmp_md)
            packet_path = tmp_md.with_name("packet.json")
            packet_path.write_text(json.dumps(packet, indent=2), encoding="utf-8")
            source_md_path = tmp_md
            source_markdown = tmp_md.read_text(encoding="utf-8", errors="replace")
        except Exception:
            source_markdown = ""

    run_command(["git", "fetch", "origin", head_branch], cwd=content_repo)
    worktree_dir = Path(tempfile.mkdtemp(prefix=f"pr-revise-{pr_number}-"))
    run_command(
        ["git", "worktree", "add", "--detach", str(worktree_dir), f"origin/{head_branch}"],
        cwd=content_repo,
    )
    try:
        before_sha = run_command(["git", "rev-parse", "HEAD"], cwd=worktree_dir)
        prompt = build_revision_prompt(
            pr_context=pr_context,
            instruction=instruction,
            source_markdown=source_markdown,
            tools_root=tools_root,
        )
        summary_text, _ = _run_frontier_revision_agent(
            backend=backend,
            model=model,
            worktree=worktree_dir,
            prompt=prompt,
        )

        status_out = run_command(["git", "status", "--porcelain"], cwd=worktree_dir)
        changed_paths: list[str] = []
        for line in status_out.splitlines():
            if not line.strip():
                continue
            rel = line[3:].strip().strip('"')
            if " -> " in rel:
                rel = rel.split(" -> ", 1)[1].strip('"')
            changed_paths.append(rel)

        if not changed_paths:
            return {
                "status": "no_changes",
                "pr_number": pr_number,
                "backend": backend,
                "summary": summary_text,
            }

        # Deterministic safety gates on revised files
        validation_issues: list[str] = []
        for rel in changed_paths:
            if not rel.endswith(".md"):
                validation_issues.append(f"non_markdown_file_modified:{rel}")
                continue
            target = worktree_dir / rel
            if target.is_file():
                md = target.read_text(encoding="utf-8")
                dead = dead_anchor_links(md)
                if dead:
                    validation_issues.append(f"dead_anchor_links:{rel}:{','.join(dead[:5])}")
                if not md.startswith("---\n"):
                    validation_issues.append(f"missing_frontmatter:{rel}")

        run_command(["git", "add", "-N", "--", *changed_paths], cwd=worktree_dir)
        revision_diff = run_command(["git", "diff"], cwd=worktree_dir)

        trace_dir = tools_root / "runtime" / "distill" / "traces"
        trace_dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        trace_path = trace_dir / f"pr-{pr_number}-{ts}.json"
        trace: dict[str, Any] = {
            "recorded_at": datetime.now(timezone.utc).isoformat(),
            "pr_number": pr_number,
            "pr_url": pr.get("url"),
            "repo_slug": repo_slug,
            "head_branch": head_branch,
            "base_sha": pr.get("baseRefOid"),
            "before_sha": before_sha,
            "source_url": source_url,
            "packet_path": str(packet_path) if packet_path else "",
            "source_markdown_path": str(source_md_path) if source_md_path else "",
            "feedback_items": pr_context["feedback_items"],
            "operator_instruction": instruction,
            "frontier_backend": backend,
            "frontier_model": model or "cli-default",
            "changed_paths": changed_paths,
            "validation_issues": validation_issues,
            "before_pr_diff": pr_context["diff"],
            "revision_diff": revision_diff,
            "frontier_summary": summary_text,
            "published": False,
            "after_sha": "",
        }

        if validation_issues:
            trace_path.write_text(json.dumps(trace, indent=2) + "\n", encoding="utf-8")
            return {
                "status": "validation_failed",
                "pr_number": pr_number,
                "validation_issues": validation_issues,
                "trace_path": str(trace_path),
            }

        if publish:
            run_command(["git", "add", "--", *changed_paths], cwd=worktree_dir)
            commit_msg = f"Revise PR #{pr_number} per review feedback ({backend})"
            run_command(["git", "commit", "-m", commit_msg], cwd=worktree_dir)
            after_sha = run_command(["git", "rev-parse", "HEAD"], cwd=worktree_dir)
            run_command(
                ["git", "push", "origin", f"HEAD:refs/heads/{head_branch}"],
                cwd=worktree_dir,
            )
            gh = shutil.which("gh") or "gh"
            comment_body = (
                "<!-- pr-revise-summary -->\n"
                f"### Frontier Revision Applied (`{backend}` — `{after_sha[:8]}`)\n\n"
                f"{summary_text}\n\n"
                f"_Revision trace recorded for post-merge `skill-distill` learning: `{trace_path.name}`._"
            )
            run_command(
                [gh, "pr", "comment", str(pr_number), "-R", repo_slug, "--body", comment_body],
                cwd=content_repo,
            )
            trace["published"] = True
            trace["after_sha"] = after_sha

        trace_path.write_text(json.dumps(trace, indent=2) + "\n", encoding="utf-8")
        return {
            "status": "revised_pushed" if publish else "revised_dry_run",
            "pr_number": pr_number,
            "backend": backend,
            "changed_paths": changed_paths,
            "trace_path": str(trace_path),
            "after_sha": trace["after_sha"],
            "summary": summary_text,
        }
    finally:
        subprocess.run(
            ["git", "worktree", "remove", "--force", str(worktree_dir)],
            cwd=content_repo,
            capture_output=True,
            check=False,
        )
        shutil.rmtree(worktree_dir, ignore_errors=True)
