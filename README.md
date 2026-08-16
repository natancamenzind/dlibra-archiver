# dlibra-archiver

Harvest metadata, download files, and extract searchable text from [dLibra](https://dingo.psnc.pl/en/dlibra-en/) digital libraries. `config.yaml` already has **DBC** (Dolnośląska Biblioteka Cyfrowa) and **MBC** (Mazowiecka Biblioteka Cyfrowa). Adding another instance is a config change, not a code change.

This tool is meant to be driven by an agent (or a person following the agent). The intended first job in a new environment is **not** a tiny demo harvest: it is to **catalog a large body of journals**, inspect what arrived, and only then download and extract the titles you actually need.

Each command prints **one JSON object** on stdout. Progress and warnings go to stderr. Parse stdout; do not mix the two streams.

## For agents (read this first)

You are operating a local pipeline against public institutional servers. Be conservative.

1. Work from the repository root. `files/` and `archiver.db` are created relative to the current working directory.
2. Activate `.venv` before any `dlibra-archiver` or `pytest` command.
3. **Harvest first, download later.** Harvest writes metadata only. Downloading every pending edition after a large harvest can take days and will stress small library servers. After harvest, query SQLite, pick titles, then download.
4. Treat exit code `0` as “the command ran”. Check the `failed` array in the JSON. Exit code `1` is fatal (bad config, unknown library, unreachable OAI, or an `--edition` that does not exist). On fatal errors stdout is empty.
5. `download` and `extract` require **exactly one** of `--pending` or `--edition`. Both or neither is fatal.
6. Do not harvest OAI sets whose `setSpec` ends with `:criteria` — those are empty gateways, not collections.
7. Harvesting a parent set includes all descendant sets. Prefer the parent when the goal is “all journals in this library”.
8. Do not commit `archiver.db` or `files/`. They are gitignored runtime output.
9. Do not lower `rate_limit_seconds` below `1.5` unless the user explicitly asks. These hosts return high-load HTML pages when rushed; the tool already retries with pauses.
10. Re-running `harvest` on the same set is safe (idempotent upsert). Re-running `download --pending` / `extract --pending` skips work that is already done.

## Requirements

- Python 3.10+
- For `extract` only: DjVuLibre, Poppler, and Tesseract with a Polish language pack

## Install

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
```

System tools used by `extract` (skip until you are ready to OCR/extract):

```bash
# macOS
brew install djvulibre poppler tesseract tesseract-lang

# Debian / Ubuntu
sudo apt install djvulibre-bin poppler-utils tesseract-ocr tesseract-ocr-pol
```

Confirm the CLI:

```bash
dlibra-archiver
```

That creates `archiver.db` (if missing) and prints help, not JSON.

## Start here: harvest a lot of journals

Real work starts with a **catalog**, not with files on disk. Harvest the main periodical collections, then look at what you have before downloading anything.

```bash
source .venv/bin/activate

# DBC — all magazines (contemporary + historical XVIII–XX c., plus institutional titles)
dlibra-archiver harvest --library dbc --set "DBC:dbc:resources:magazines"

# MBC — formal-division Press collection (the bulk of MBC periodicals)
dlibra-archiver harvest --library mbc --set "MDL:FD:press"
```

Each of those can take a long time (DBC serves about 20 records per OAI page and pauses between bursts). Progress looks like this on **stderr**:

```
harvest: 20 records (20 new)
harvest: 40 records (40 new)
```

When a harvest finishes, **stdout** is one JSON object, for example:

```json
{
  "library": "dbc",
  "set_spec": "DBC:dbc:resources:magazines",
  "new": 18420,
  "updated": 0,
  "unchanged": 0,
  "failed": []
}
```

If the process dies mid-harvest, run the same command again. Already-stored records come back as `unchanged` (or `updated` if the library datestamp moved).

Optional extra MBC press collections (thematic; overlap with `MDL:FD:press` is possible, harvest is still safe):

```bash
dlibra-archiver harvest --library mbc --set "MDL:CD:PtWU"   # Press of the Warsaw Uprising
dlibra-archiver harvest --library mbc --set "MDL:CD:PO"     # Occupation press
```

Narrower DBC subsets if you do not want the full magazines tree:

| `--set` | What it is |
|---|---|
| `DBC:dbc:resources:magazines:journals` | Czasopisma XVIII–XX w. (historical) |
| `DBC:dbc:resources:magazines:modernMagazines` | Czasopisma współczesne |

### Discover other sets

There is no `list-sets` subcommand. Ask the library via OAI-PMH `ListSets` (paginated; follow `resumptionToken` until it is empty):

```bash
curl -sS "https://www.dbc.wroc.pl/dlibra/oai-pmh-repository.xml?verb=ListSets"
curl -sS "https://mbc.cyfrowemazowsze.pl/dlibra/oai-pmh-repository.xml?verb=ListSets"
```

Use `setSpec` as `--set`. Skip names that end with `(Gateway for dynamic set)` / specs ending `:criteria`.

## After harvest: inspect, then download only what you need

```bash
sqlite3 archiver.db
```

How many editions per library and title:

```sql
SELECT library, press_title, COUNT(*) AS n
FROM editions
GROUP BY library, press_title
ORDER BY n DESC
LIMIT 50;
```

One title’s years:

```sql
SELECT year, COUNT(*) AS n
FROM editions
WHERE press_title = 'Gazeta Warszawska'
GROUP BY year
ORDER BY year;
```

Harvested but not downloaded (do **not** blindly download this whole list after a large harvest):

```sql
SELECT e.library, e.press_title, COUNT(*) AS pending
FROM editions e
WHERE NOT EXISTS (SELECT 1 FROM files f WHERE f.edition_oai_id = e.oai_id)
GROUP BY e.library, e.press_title
ORDER BY pending DESC
LIMIT 50;
```

Download **one** edition you care about:

```bash
dlibra-archiver download --library dbc --edition "oai:dbc.wroc.pl:NUMERIC_ID"
```

Download **every** not-yet-downloaded edition for a library (slow; only when the user asked for a full pull):

```bash
dlibra-archiver download --library dbc --pending
```

To pull one title without a title flag, query `oai_id`s and loop `--edition`:

```sql
SELECT oai_id FROM editions
WHERE library = 'dbc'
  AND press_title = 'Gazeta Korrespondenta Warszawskiego i Zagranicznego'
  AND NOT EXISTS (SELECT 1 FROM files f WHERE f.edition_oai_id = editions.oai_id);
```

```bash
dlibra-archiver download --library dbc --edition "oai:dbc.wroc.pl:142607"
```

Files land under `files/<press_title>/<year>/<month>/` unless `files_layout` in `config.yaml` says otherwise. Year-only dates (common on DBC) use month `00`.

Then extract text (needs the system tools above). Same pending-vs-edition rule:

```bash
dlibra-archiver extract --library dbc --edition "oai:dbc.wroc.pl:142607"
dlibra-archiver extract --library dbc --pending
```

Extract tries the built-in text layer first (`djvutxt` / `pdftotext`), then Tesseract OCR (`-l pol`) for empty pages. OCR is slow; prefer `--edition` until you know the corpus.

A row in `files` means downloaded. A row in `page_text` means extracted. “Ready for real work” for a title means both exist and you can `MATCH` against `page_text`.

## Pipeline

```
OAI-PMH ListRecords  →  editions (metadata)
content URL          →  files/ + files table
djvu/pdf/ocr         →  page_text (FTS5)
```

Commands are independent. You can harvest for hours, stop, inspect, download a handful of issues, extract those, and come back to harvest another set later.

## Configuration

`config.yaml` at the repo root (override with `--config`):

```yaml
files_layout: "{press_title}/{year}/{month}"
libraries:
  dbc:
    oai_endpoint: "https://www.dbc.wroc.pl/dlibra/oai-pmh-repository.xml"
    content_template: "https://www.dbc.wroc.pl/Content/{id}/download/"
    rate_limit_seconds: 1.5
  mbc:
    oai_endpoint: "https://mbc.cyfrowemazowsze.pl/dlibra/oai-pmh-repository.xml"
    content_template: "https://mbc.cyfrowemazowsze.pl/Content/{id}/download/"
    rate_limit_seconds: 1.5
```

To add a library, copy an entry. `{id}` in `content_template` is the numeric tail of the OAI identifier (`oai:dbc.wroc.pl:1503` → `1503`).

`files_layout` is relative to `files/`. Placeholders:

| Placeholder | Source | Fallback |
|---|---|---|
| `press_title` | First `;`-separated DC title, trailing issue suffixes stripped (`. R.1790 Nr 11`, `, 1911`, ` nr 12`, ` Jg. 3`), path-unsafe characters replaced | `unknown` |
| `year` | First 4-digit year in `date` | `0000` |
| `month` | From `YYYY-MM` / `YYYY-MM-DD` | `00` when the date is year-only |

Harvest writes `press_title`, `year`, `month` on `editions`. Download recomputes them before choosing the destination and stores the relative path in `files.path`.

Global flags (before the subcommand): `--config PATH` (default `config.yaml`), `--db PATH` (default `archiver.db`).

## Commands and JSON contracts

Always: `dlibra-archiver [--config PATH] [--db PATH] <command> ...`

Capture stdout as JSON. Example:

```bash
dlibra-archiver harvest --library dbc --set "DBC:dbc:resources:magazines:journals" 2>/tmp/harvest.err
```

### `harvest --library <key> --set <set_spec>`

Fetches `oai_dc` records for that set (and descendants) and upserts `editions`.

```json
{
  "library": "dbc",
  "set_spec": "DBC:dbc:resources:magazines",
  "new": 100,
  "updated": 2,
  "unchanged": 50,
  "failed": [{"oai_id": "oai:dbc.wroc.pl:1", "error": "..."}]
}
```

`failed` items did not abort the run. An OAI protocol / HTTP failure for the whole request is fatal (exit 1).

### `download --library <key> --pending` or `--edition <oai_id>`

```json
{
  "library": "dbc",
  "processed": 3,
  "succeeded": ["oai:dbc.wroc.pl:1503"],
  "failed": [{"oai_id": "oai:dbc.wroc.pl:99", "error": "HTTP 404 on content endpoint"}]
}
```

`--pending` means “editions in this library with no `files` row”. Per-item HTTP/high-load failures go into `failed`; the command still exits 0.

### `extract --library <key> --pending` or `--edition <oai_id>`

`--pending` means “downloaded editions in this library with no `page_text` rows”. `--edition` is fatal if that edition has no downloaded file.

```json
{
  "library": "dbc",
  "processed": 2,
  "succeeded": ["oai:dbc.wroc.pl:1503"],
  "ocr_fallback_used": ["oai:dbc.wroc.pl:1504"],
  "failed": []
}
```

`succeeded` used the native text layer on every page. `ocr_fallback_used` needed Tesseract on at least one page (those editions are still fully stored). Supported files: `.pdf` and `.djvu`.

## Database

`archiver.db` is SQLite. Schema is applied automatically on every CLI invocation.

**`editions`** — harvested metadata

| Column | Meaning |
|---|---|
| `oai_id` | Primary key, e.g. `oai:dbc.wroc.pl:1503` |
| `library` | Config key (`dbc`, `mbc`, …) |
| `numeric_id` | Tail of `oai_id`, used in the content URL |
| `title`, `creator`, `date`, `subject` | Dublin Core; multi-value fields joined with `"; "` |
| `set_spec` | First setSpec from the record header (may differ from the `--set` you passed) |
| `harvested_at` | OAI datestamp; compared on re-harvest to decide update vs unchanged |
| `press_title`, `year`, `month` | Derived path fields |

**`files`** — one row per downloaded edition path (`edition_oai_id`, `path`, `sha256`, `downloaded_at`). `path` is relative to the directory that contains `files/` (usually `files/<press_title>/...`).

**`page_text`** — FTS5 virtual table: `content`, `edition_oai_id`, `page_number`.

Full-text search:

```sql
SELECT e.oai_id, e.press_title, e.date, pt.page_number,
       snippet(page_text, 0, '[', ']', '...', 10) AS snippet
FROM page_text pt
JOIN editions e ON e.oai_id = pt.edition_oai_id
WHERE pt.content MATCH 'górnictwo'
ORDER BY rank;
```

Downloaded but not yet extracted:

```sql
SELECT e.oai_id, e.press_title, f.path
FROM editions e
JOIN files f ON f.edition_oai_id = e.oai_id
WHERE e.library = 'dbc'
  AND NOT EXISTS (SELECT 1 FROM page_text pt WHERE pt.edition_oai_id = e.oai_id);
```

## Behaviour agents should expect

- **Working directory.** `Path("files")` is relative to CWD. Run from the repo root unless you pass a custom `--db` and understand where files will appear.
- **TLS.** The process injects the OS certificate store (`truststore`) so institutional HTTPS chains verify the same way browsers/`curl` do.
- **Harvest pacing.** DBC: pause every 8 OAI pages (~2s), and if the endpoint returns a high-load HTML page, wait 20s and retry that page.
- **Download pacing.** Minimum gap per host is `rate_limit_seconds`. High-load / Cloudflare HTML is retried up to 6 times with 20s sleeps, then that edition fails.
- **Filenames.** Prefer `Content-Disposition` (RFC 5987 `filename*` or quoted `filename`). Fallback is `{numeric_id}.pdf` / `{numeric_id}.djvu` from `Content-Type`.
- **No queue, no daemon.** Long harvests are foreground processes. If you background them, keep stderr so you can see progress.

## Troubleshooting

| Symptom | What to do |
|---|---|
| Exit 1, empty stdout, “Unknown library” | Check the `--library` key against `config.yaml` |
| Exit 1, “harvest failed” | OAI rejected the set or the host is down; verify `setSpec` with `ListSets` |
| Exit 1, “Exactly one of --edition or --pending” | Pass one of them, not both |
| Harvest JSON has `new: 0` and a large `unchanged` | Catalog already has this set; that is success |
| `failed` mentions high-load HTML | Wait and re-run `download --pending` or that `--edition`; do not drop the rate limit |
| Extract: `required binary not found on PATH` | Install DjVuLibre / Poppler / Tesseract; activate the same environment |
| `page_text MATCH` returns nothing | That edition was never extracted, or the query needs Polish stemming-unaware exact tokens |
| Files in `files/<library>/<id>/` | Wrong `files_layout`. Default is `{press_title}/{year}/{month}` |

## Development

```bash
pip install -e ".[dev]"
pytest
```

Default `pytest` skips `@pytest.mark.integration` tests (they hit live DBC/MBC). Run those with `pytest -m integration` only when the user wants a live check.

## License

[PolyForm Noncommercial License 1.0.0](https://polyformproject.org/licenses/noncommercial/1.0.0). You may use, modify, and share this software for noncommercial purposes, including personal research, teaching, and use by educational or public research organizations. Commercial use is not allowed. See [LICENSE](LICENSE) for the full terms.
