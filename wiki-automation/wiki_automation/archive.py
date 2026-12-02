from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote, urljoin, urlparse
from urllib.request import Request

from content_agent_core.url_safety import public_urlopen, validate_public_url

DEFAULT_PROTON_REMOTE_ROOT = "/my-files/wikip-co/research"
DEFAULT_HTML2SVG_IMAGE = "fathyb/html2svg"
DEFAULT_UNPAYWALL_EMAIL = "research@wikip.co"
BROWSER_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
CHALLENGE_MARKERS = (
    "recaptchachallengepageui",
    "google.com/recaptcha/challengepage",
    "cf-challenge",
    "challenge-platform",
    "just a moment...",
    "verify you are human",
    "attention required! | cloudflare",
    "access denied | cloudflare",
    "enable javascript and cookies to continue",
)
DEFAULT_PROTON_CLI_CANDIDATES = (
    Path.home() / "Projects" / "proton-sdk" / "cli" / "release" / "proton-drive",
    Path.home() / ".local" / "bin" / "proton-drive",
)


def _slugify(value: str, *, max_len: int = 72) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "-", value.strip().lower()).strip("-")
    return (cleaned[:max_len].strip("-") or "source")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def resolve_proton_drive_cli(configured: str | None = None) -> str | None:
    """Locate the proton-drive CLI binary if installed."""
    candidates = [
        configured or "",
        os.environ.get("PROTON_DRIVE_CLI", "").strip(),
        shutil.which("proton-drive") or "",
        *(str(p) for p in DEFAULT_PROTON_CLI_CANDIDATES),
    ]
    for candidate in candidates:
        if candidate and Path(candidate).is_file() and os.access(candidate, os.X_OK):
            return str(Path(candidate).resolve())
    return None


def _is_pmc_url(url: str) -> bool:
    return bool(
        re.search(
            r"(?:pmc\.ncbi\.nlm\.nih\.gov|ncbi\.nlm\.nih\.gov/pmc)/articles/PMC\d+",
            str(url or ""),
            re.IGNORECASE,
        )
    )


def _looks_like_challenge_or_interstitial(content: bytes | str, title: str = "") -> bool:
    """Detect anti-bot challenge/interstitial pages so they are never saved as valid archives."""
    if isinstance(content, bytes):
        sample = content[:8192].decode("utf-8", errors="ignore").lower()
    else:
        sample = content[:8192].lower()
    combined = f"{title.lower()}\n{sample}"
    return any(marker in combined for marker in CHALLENGE_MARKERS)


def fetch_unpaywall_pdf_urls(
    doi: str,
    *,
    email: str | None = None,
    timeout: int = 20,
) -> list[str]:
    """Query Unpaywall for open-access PDF URLs across all OA locations for a DOI."""
    cleaned_doi = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", str(doi or "").strip(), flags=re.IGNORECASE).strip()
    if not cleaned_doi:
        return []
    contact = (email or os.environ.get("UNPAYWALL_EMAIL") or DEFAULT_UNPAYWALL_EMAIL).strip()
    if not contact:
        return []
    api_url = f"https://api.unpaywall.org/v2/{quote(cleaned_doi, safe='')}?email={quote(contact)}"
    try:
        payload, _, _ = _fetch_public_bytes(
            api_url,
            headers={"User-Agent": BROWSER_USER_AGENT, "Accept": "application/json"},
            timeout=timeout,
            max_bytes=2 * 1024 * 1024,
        )
        data = json.loads(payload.decode("utf-8", errors="replace"))
    except Exception:
        return []
    if not isinstance(data, dict):
        return []
    urls: list[str] = []
    seen: set[str] = set()
    locations = [data.get("best_oa_location"), *(data.get("oa_locations") or [])]
    for loc in locations:
        if not isinstance(loc, dict):
            continue
        pdf_url = str(loc.get("url_for_pdf") or "").strip()
        if pdf_url.startswith(("http://", "https://")) and pdf_url not in seen:
            seen.add(pdf_url)
            urls.append(pdf_url)
    return urls


def candidate_pdf_urls(source: str, packet: dict[str, Any] | None = None) -> list[str]:
    """Return ordered candidate direct-PDF URLs for an article."""
    urls: list[str] = []
    source_str = str(source or "").strip()
    if source_str.lower().endswith(".pdf") and source_str.startswith(("http://", "https://")):
        urls.append(source_str)

    if isinstance(packet, dict):
        for key in ("pdf_url", "citation_pdf_url"):
            val = str(packet.get(key) or "").strip()
            if val.startswith(("http://", "https://")):
                urls.append(val)
        external = packet.get("external_metadata")
        if isinstance(external, dict):
            unpaywall = external.get("unpaywall")
            if isinstance(unpaywall, dict):
                for oa_url in unpaywall.get("oa_pdf_urls") or []:
                    val = str(oa_url or "").strip()
                    if val.startswith(("http://", "https://")):
                        urls.append(val)
                oa_pdf = str(unpaywall.get("url_for_pdf") or unpaywall.get("best_open_access_url") or "").strip()
                if oa_pdf.startswith(("http://", "https://")) and (
                    oa_pdf.lower().endswith(".pdf") or "/pdf" in oa_pdf.lower()
                ):
                    urls.append(oa_pdf)

        resolved_url = str(packet.get("url") or packet.get("requested_url") or source_str).strip()
        # PMC articles expose a predictable PDF endpoint
        pmc_match = re.search(r"(?:pmc\.ncbi\.nlm\.nih\.gov|ncbi\.nlm\.nih\.gov/pmc)/articles/(PMC\d+)", resolved_url, re.IGNORECASE)
        if pmc_match:
            pmcid = pmc_match.group(1).upper()
            urls.append(f"https://pmc.ncbi.nlm.nih.gov/articles/{pmcid}/pdf/")
        # MDPI articles expose /pdf
        if "mdpi.com/" in resolved_url and not resolved_url.rstrip("/").endswith("/pdf"):
            urls.append(resolved_url.rstrip("/") + "/pdf")
        # BioMedCentral / SpringerLink / SpringerOpen articles expose predictable PDF paths
        doi = str(packet.get("doi") or "").strip()
        parsed = urlparse(resolved_url)
        host = (parsed.hostname or "").lower()
        if doi and ("link.springer.com" in host or "springer.com" in host):
            urls.append(f"https://link.springer.com/content/pdf/{doi}.pdf")
        if doi and "biomedcentral.com" in host:
            urls.append(f"https://{host}/counter/pdf/{doi}.pdf")
            urls.append(f"https://link.springer.com/content/pdf/{doi}.pdf")

    deduped: list[str] = []
    seen: set[str] = set()
    for url in urls:
        if url not in seen:
            seen.add(url)
            deduped.append(url)
    return deduped


def _fetch_public_bytes(
    url: str,
    *,
    headers: dict[str, str],
    timeout: int = 45,
    max_bytes: int = 60 * 1024 * 1024,
) -> tuple[bytes, str, str]:
    validate_public_url(url)
    request = Request(url, headers=headers)
    with public_urlopen(request, timeout=timeout) as response:
        payload = response.read(max_bytes + 1)
        if len(payload) > max_bytes:
            raise ValueError(f"Response exceeded {max_bytes} byte limit")
        content_type = str(response.headers.get_content_type() or "")
        final_url = str(response.geturl() or url)
    return payload, content_type, final_url


def _download_pdf(url: str, destination: Path, *, timeout: int = 45) -> tuple[bool, str]:
    """Download a candidate PDF URL safely and verify the %PDF header."""
    try:
        payload, content_type, final_url = _fetch_public_bytes(
            url,
            headers={
                "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
                "Accept": "application/pdf,*/*;q=0.8",
            },
            timeout=timeout,
            max_bytes=60 * 1024 * 1024,
        )
        if payload.startswith(b"%PDF-") and len(payload) > 1024:
            destination.write_bytes(payload)
            return True, final_url
        # Some publisher endpoints return a small HTML redirect containing a meta/link PDF URL
        if b"<html" in payload[:1024].lower():
            text = payload.decode("utf-8", errors="ignore")
            meta_pdf = re.search(r'<meta[^>]+name=["\']citation_pdf_url["\'][^>]+content=["\']([^"\']+)["\']', text, re.IGNORECASE)
            if meta_pdf:
                nested = urljoin(final_url, meta_pdf.group(1).strip())
                if nested != url:
                    payload2, _, final_url2 = _fetch_public_bytes(
                        nested,
                        headers={"User-Agent": "Mozilla/5.0", "Accept": "application/pdf,*/*;q=0.8"},
                        timeout=timeout,
                        max_bytes=60 * 1024 * 1024,
                    )
                    if payload2.startswith(b"%PDF-") and len(payload2) > 1024:
                        destination.write_bytes(payload2)
                        return True, final_url2
        return False, f"not_pdf:{content_type}"
    except Exception as exc:
        return False, str(exc)


def capture_with_html2svg(
    url: str,
    destination: Path,
    *,
    fmt: str = "svg",
    wait_seconds: int = 2,
    image: str | None = None,
    timeout: int = 120,
) -> tuple[bool, str]:
    """Render a URL to vector SVG or PDF using the fathyb/html2svg Docker image."""
    docker = shutil.which("docker")
    if not docker:
        return False, "docker_not_found"
    validate_public_url(url)
    docker_image = image or os.environ.get("HTML2SVG_DOCKER_IMAGE", DEFAULT_HTML2SVG_IMAGE)
    container_name = f"html2svg-{os.getpid()}-{abs(hash(url)) % 100000}"
    cmd = [
        docker,
        "run",
        "--rm",
        "--name",
        container_name,
        docker_image,
        url,
        "--full",
        "--wait",
        str(wait_seconds),
        "--format",
        fmt,
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
        if proc.returncode != 0:
            err = proc.stderr.decode("utf-8", errors="replace").strip()[:500]
            return False, f"html2svg_exit_{proc.returncode}: {err}"
        payload = proc.stdout
        if fmt == "svg":
            head = payload[:512].lstrip()
            if (b"<svg" not in head and b"<?xml" not in head) or len(payload) < 512:
                return False, "html2svg_invalid_svg"
        elif fmt == "pdf":
            if not payload.startswith(b"%PDF-") or len(payload) < 1024:
                return False, "html2svg_invalid_pdf"
        destination.write_bytes(payload)
        return True, f"html2svg:{fmt}"
    except subprocess.TimeoutExpired:
        subprocess.run([docker, "rm", "-f", container_name], capture_output=True, check=False)
        return False, f"html2svg_timeout_{timeout}s"
    except Exception as exc:
        return False, str(exc)


def capture_with_chromium_pdf(
    url: str,
    destination: Path,
    *,
    wait_ms: int = 1500,
    timeout: int = 60,
) -> tuple[bool, str]:
    """Render a public article page to a searchable PDF via local Playwright headless Chromium."""
    validate_public_url(url)
    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:
        return False, f"playwright_unavailable:{exc}"

    timeout_ms = max(10, int(timeout)) * 1000
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                context = browser.new_context(user_agent=BROWSER_USER_AGENT)
                page = context.new_page()
                resp = page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
                if wait_ms > 0:
                    page.wait_for_timeout(wait_ms)
                title = page.title() or ""
                html = page.content() or ""
                if _looks_like_challenge_or_interstitial(html, title):
                    return False, "chromium_pdf_blocked_challenge"
                body_text = (page.inner_text("body") or "").strip()
                if len(body_text) < 400:
                    return False, f"chromium_pdf_thin_body:{len(body_text)}"
                pdf_bytes = page.pdf(format="Letter", print_background=True)
                if not pdf_bytes.startswith(b"%PDF-") or len(pdf_bytes) < 4096:
                    return False, "chromium_pdf_invalid_pdf"
                destination.write_bytes(pdf_bytes)
                status = resp.status if resp else 0
                return True, f"chromium_pdf:status={status},body_chars={len(body_text)}"
            finally:
                browser.close()
    except Exception as exc:
        return False, f"chromium_pdf_error:{str(exc)[:300]}"


def capture_source_archive(
    source: str,
    *,
    archive_root: Path,
    packet: dict[str, Any] | None = None,
    html2svg_mode: str = "auto",
    html2svg_format: str = "svg",
    chromium_pdf_mode: str = "auto",
    unpaywall_retry: bool = True,
    timeout: int = 90,
) -> dict[str, Any]:
    """Preserve a faithful archival copy of a scientific article.

    Strategy:
      1. Local PDF/file copy if source is a local file.
      2. Direct PDF download (source PDF URL, citation_pdf_url, packet Unpaywall, MDPI/BMC/PMC PDF).
      3. Unpaywall API OA-PDF retry across all OA locations when a DOI is known.
      4. Headless Chromium page.pdf() via local Playwright (preferred for PMC URLs and used as
         fallback when html2svg fails or times out).
      5. Full-page vector SVG (or PDF) via fathyb/html2svg Docker image for non-PMC HTML pages.
      6. Safe public_urlopen raw HTML fallback (rejecting anti-bot challenge interstitials).
    """
    now = datetime.now(timezone.utc)
    timestamp = now.strftime("%Y%m%dT%H%M%SZ")
    doi = str((packet or {}).get("doi") or "").strip()
    title = str((packet or {}).get("title") or "").strip()
    base_label = doi or title or source
    slug = _slugify(base_label, max_len=64)
    archive_dir = archive_root / timestamp[:4] / timestamp[4:6] / f"{timestamp}-{slug}"
    archive_dir.mkdir(parents=True, exist_ok=True)

    metadata: dict[str, Any] = {
        "archived_at": now.strftime("%Y-%m-%d %H:%M:%SZ"),
        "requested_source": source,
        "doi": doi,
        "title": title,
        "attempts": [],
    }

    archive_path: Path | None = None
    capture_method = ""

    if not source.startswith(("http://", "https://")):
        local_path = Path(source).expanduser().resolve()
        if not local_path.is_file():
            raise FileNotFoundError(f"Archive source not found: {source}")
        ext = local_path.suffix or ".bin"
        archive_path = archive_dir / f"{slug}{ext}"
        shutil.copy2(local_path, archive_path)
        capture_method = "local_copy"
        metadata["final_url"] = ""
    else:
        resolved_url = str((packet or {}).get("url") or source).strip()
        metadata["final_url"] = resolved_url

        # 1. Try native PDF URLs first
        tried_pdf_urls: set[str] = set()
        for pdf_url in candidate_pdf_urls(source, packet):
            tried_pdf_urls.add(pdf_url)
            pdf_dest = archive_dir / f"{slug}.pdf"
            ok, detail = _download_pdf(pdf_url, pdf_dest, timeout=min(timeout, 60))
            metadata["attempts"].append({"method": "native_pdf", "url": pdf_url, "ok": ok, "detail": detail})
            if ok:
                archive_path = pdf_dest
                capture_method = "native_pdf"
                metadata["final_url"] = detail
                break

        # 1b. Unpaywall API OA-PDF retry across all oa_locations when DOI is available
        if archive_path is None and unpaywall_retry and doi:
            for oa_pdf_url in fetch_unpaywall_pdf_urls(doi, timeout=min(timeout, 25)):
                if oa_pdf_url in tried_pdf_urls:
                    continue
                tried_pdf_urls.add(oa_pdf_url)
                pdf_dest = archive_dir / f"{slug}.pdf"
                ok, detail = _download_pdf(oa_pdf_url, pdf_dest, timeout=min(timeout, 60))
                metadata["attempts"].append(
                    {"method": "unpaywall_pdf", "url": oa_pdf_url, "ok": ok, "detail": detail}
                )
                if ok:
                    archive_path = pdf_dest
                    capture_method = "unpaywall_pdf"
                    metadata["final_url"] = detail
                    break

        # 2a. For PMC URLs (or chromium_pdf_mode == "prefer"), render PDF with local Playwright Chromium first
        prefer_chromium = chromium_pdf_mode == "prefer" or (
            chromium_pdf_mode != "off" and _is_pmc_url(resolved_url)
        )
        if archive_path is None and prefer_chromium:
            pdf_dest = archive_dir / f"{slug}.pdf"
            ok, detail = capture_with_chromium_pdf(resolved_url, pdf_dest, timeout=min(timeout, 60))
            metadata["attempts"].append(
                {"method": "chromium_pdf", "url": resolved_url, "ok": ok, "detail": detail}
            )
            if ok:
                archive_path = pdf_dest
                capture_method = "chromium_pdf"

        # 2b. If still no archive, try fathyb/html2svg vector capture
        if archive_path is None and html2svg_mode != "off":
            ext = "pdf" if html2svg_format == "pdf" else "svg"
            vec_dest = archive_dir / f"{slug}.{ext}"
            ok, detail = capture_with_html2svg(
                resolved_url,
                vec_dest,
                fmt=ext,
                timeout=timeout,
            )
            metadata["attempts"].append({"method": f"html2svg_{ext}", "url": resolved_url, "ok": ok, "detail": detail})
            if ok:
                archive_path = vec_dest
                capture_method = f"html2svg_{ext}"

        # 2c. If html2svg failed/timed out (or was off) and Chromium PDF wasn't tried yet, try Chromium PDF
        if archive_path is None and chromium_pdf_mode != "off" and not prefer_chromium:
            pdf_dest = archive_dir / f"{slug}.pdf"
            ok, detail = capture_with_chromium_pdf(resolved_url, pdf_dest, timeout=min(timeout, 60))
            metadata["attempts"].append(
                {"method": "chromium_pdf", "url": resolved_url, "ok": ok, "detail": detail}
            )
            if ok:
                archive_path = pdf_dest
                capture_method = "chromium_pdf"

        # 3. Fallback: safe raw HTML capture (rejecting anti-bot challenge interstitials)
        if archive_path is None:
            payload, content_type, final_url = _fetch_public_bytes(
                resolved_url,
                headers={"User-Agent": BROWSER_USER_AGENT, "Accept": "text/html,application/xhtml+xml,*/*;q=0.8"},
                timeout=min(timeout, 60),
                max_bytes=25 * 1024 * 1024,
            )
            if _looks_like_challenge_or_interstitial(payload):
                metadata["attempts"].append(
                    {"method": "http_raw", "url": resolved_url, "ok": False, "detail": "blocked_challenge_page"}
                )
                raise RuntimeError(f"Source archival blocked by challenge/interstitial page for {resolved_url}")
            ext = ".pdf" if content_type == "application/pdf" or payload.startswith(b"%PDF-") else ".html"
            raw_dest = archive_dir / f"{slug}{ext}"
            raw_dest.write_bytes(payload)
            archive_path = raw_dest
            capture_method = "http_raw"
            metadata["final_url"] = final_url
            metadata["content_type"] = content_type
            metadata["attempts"].append({"method": "http_raw", "url": resolved_url, "ok": True, "detail": content_type})

    assert archive_path is not None
    metadata.update(
        {
            "archive_path": str(archive_path),
            "archive_filename": archive_path.name,
            "archive_kind": archive_path.suffix.lstrip(".").lower(),
            "capture_method": capture_method,
            "bytes": archive_path.stat().st_size,
            "sha256": _sha256_file(archive_path),
        }
    )
    (archive_dir / "metadata.json").write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf-8")
    return metadata


def _parse_proton_json(stdout: str) -> Any:
    text = stdout.strip()
    if not text:
        return {}
    # proton-drive sometimes emits a banner or status line before JSON
    for idx, ch in enumerate(text):
        if ch in "{[":
            return json.loads(text[idx:])
    return json.loads(text)


def _run_proton(cli: str, args: list[str], *, timeout: int = 120) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [cli, *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def upload_archive_to_proton_drive(
    local_path: Path,
    *,
    remote_root: str | None = None,
    subdir: str = "",
    create_public_url: bool = True,
    proton_cli: str | None = None,
    timeout: int = 180,
) -> dict[str, Any]:
    """Upload a preserved source file to Proton Drive and optionally return its public viewer URL."""
    cli = resolve_proton_drive_cli(proton_cli)
    if not cli:
        raise FileNotFoundError(
            "proton-drive CLI not found; build /home/anthony/Projects/proton-sdk/cli or set PROTON_DRIVE_CLI"
        )
    local_file = Path(local_path).expanduser().resolve()
    if not local_file.is_file():
        raise FileNotFoundError(f"Archive file not found: {local_file}")

    root = (remote_root or os.environ.get("PROTON_DRIVE_RESEARCH_ROOT") or DEFAULT_PROTON_REMOTE_ROOT).rstrip("/")
    target_folder = root
    if subdir.strip("/"):
        for segment in subdir.strip("/").split("/"):
            # Best-effort create-folder (ignore already-exists errors)
            _run_proton(cli, ["filesystem", "create-folder", target_folder, segment, "--json"], timeout=60)
            target_folder = f"{target_folder}/{segment}"

    upload_proc = _run_proton(
        cli,
        [
            "filesystem",
            "upload",
            "-f",
            "skip",
            "-d",
            "merge",
            "-t",
            str(local_file),
            target_folder,
            "--json",
        ],
        timeout=timeout,
    )
    if upload_proc.returncode != 0:
        detail = (upload_proc.stderr or upload_proc.stdout).strip()[:1000]
        raise RuntimeError(f"proton-drive upload failed ({upload_proc.returncode}): {detail}")

    remote_path = f"{target_folder}/{local_file.name}"
    result: dict[str, Any] = {
        "uploaded": True,
        "cli": cli,
        "local_path": str(local_file),
        "remote_path": remote_path,
        "sha256": _sha256_file(local_file),
        "bytes": local_file.stat().st_size,
        "public_url": "",
    }

    if create_public_url:
        share_proc = _run_proton(
            cli,
            ["sharing", "set-url", "--role", "viewer", remote_path, "--json"],
            timeout=60,
        )
        public_url = ""
        if share_proc.returncode == 0:
            try:
                share_data = _parse_proton_json(share_proc.stdout)
                if isinstance(share_data, dict):
                    public_url = str(
                        share_data.get("url")
                        or (share_data.get("urlAccess") or {}).get("url")
                        or ""
                    ).strip()
            except Exception:
                public_url = ""
        if not public_url:
            status_proc = _run_proton(cli, ["sharing", "status", remote_path, "--json"], timeout=60)
            if status_proc.returncode == 0:
                try:
                    status_data = _parse_proton_json(status_proc.stdout)
                    if isinstance(status_data, dict):
                        public_url = str((status_data.get("urlAccess") or {}).get("url") or "").strip()
                except Exception:
                    public_url = ""
        result["public_url"] = public_url

    return result
