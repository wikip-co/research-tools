# Research Tools (Archived)

> **This monorepo has been retired and archived.** Each tool has been rebuilt from first principles as an independent, public, zero-internal-dependency repository in the `wikip-co` organization with its own tests and benchmarks.

## Standalone Repositories

| Repository | Purpose | Replaces |
| --- | --- | --- |
| [`wikip-co/cloudinary-uploader`](https://github.com/wikip-co/cloudinary-uploader) | Single & batch/multi-file image uploader for Cloudinary | `image_upload` |
| [`wikip-co/source-archiver`](https://github.com/wikip-co/source-archiver) | Academic PDF/HTML archival + Proton Drive upload + optional PNG screenshot | `source_archive` |
| [`wikip-co/study-type-classifier`](https://github.com/wikip-co/study-type-classifier) | Zero-dependency study-type & subject-scope classifier (library + CLI) | `study_type.py` |
| [`wikip-co/scholar-scraper`](https://github.com/wikip-co/scholar-scraper) | Academic article extraction, validation & enrichment with pluggable fetch backends (`http`, `browse`, `firecrawl`, `scrapling`, `agent-browser`, `flaresolverr`, `browser-use`) + Backend Benchmark Arena | `web_scraper` |
| [`wikip-co/scholar-alerts`](https://github.com/wikip-co/scholar-alerts) | Domain-agnostic Google Scholar alert email ingestion, SQLite WAL catalog & JSON ruleset scoring | `gmail_reader` |
| [`wikip-co/markdown-wiki-tools`](https://github.com/wikip-co/markdown-wiki-tools) | Fast Markdown wiki search, tag audit & frontmatter linter (`PyYAML` only, opt-in SQLite cache) | `wiki_automation` |
| [`wikip-co/wiki-research-publisher`](https://github.com/wikip-co/wiki-research-publisher) | Structured JSON-packet to Markdown wiki research publisher (`PyYAML` only) | `research_publisher` / `distill-pr` |

## Historical Branches & Documentation

- Previous in-flight work remains preserved in git history (including `feat/pipeline-v2-archive-revise-distill`).
- Project documentation continues to live in the [Agent Wiki guide](https://agent.wikip.co/research-tools-guide/) and [Research documentation index](https://agent.wikip.co/research-documentation-index/).
