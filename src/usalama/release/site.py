"""Static documentation site generator.

Build plan Phase 5: *"Static documentation site: specification, protocol,
datasheet, results, errata, ethics board composition, independence statement,
responsible disclosure policy."*

Static HTML with inline CSS and no external requests. Governance §B3 forbids
third-party tooling touching this project's content, and a documentation site that
loads a font from a CDN sends every reader's IP to a third party — a small thing,
but the kind of small thing that a lab's security questionnaire asks about.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

STYLE = """\
:root { color-scheme: light dark; --fg:#1a1a1a; --bg:#fbfbf9; --muted:#5a5a56;
        --rule:#d8d6cf; --accent:#33556b; }
@media (prefers-color-scheme: dark) {
  :root { --fg:#e6e4de; --bg:#16181a; --muted:#9b9a94; --rule:#32353a;
          --accent:#8fb4cc; }
}
* { box-sizing: border-box; }
body { margin:0; background:var(--bg); color:var(--fg); font:16px/1.65 Georgia,
       "Times New Roman", serif; }
header { border-bottom:1px solid var(--rule); padding:1.5rem 1rem; }
header h1 { margin:0; font-size:1.4rem; letter-spacing:0.01em; }
header p { margin:0.35rem 0 0; color:var(--muted); font-size:0.9rem; }
nav { padding:0.75rem 1rem; border-bottom:1px solid var(--rule); }
nav a { color:var(--accent); margin-right:1.2rem; text-decoration:none;
        font-size:0.9rem; }
nav a:hover { text-decoration:underline; }
main { max-width:46rem; margin:0 auto; padding:2rem 1rem 4rem; }
h1,h2,h3 { line-height:1.25; }
h2 { margin-top:2.2rem; border-bottom:1px solid var(--rule); padding-bottom:0.3rem; }
code { font:0.88em ui-monospace, "SF Mono", Menlo, monospace;
       background:color-mix(in srgb, var(--fg) 8%, transparent);
       padding:0.1em 0.35em; border-radius:3px; }
pre { overflow-x:auto; padding:0.9rem; border:1px solid var(--rule);
      border-radius:4px; background:color-mix(in srgb, var(--fg) 4%, transparent); }
pre code { background:none; padding:0; }
table { border-collapse:collapse; width:100%; display:block; overflow-x:auto; }
th,td { border:1px solid var(--rule); padding:0.4rem 0.6rem; text-align:left;
        font-size:0.92rem; }
blockquote { margin:1.2rem 0; padding:0.2rem 0 0.2rem 1rem;
             border-left:3px solid var(--rule); color:var(--muted); }
footer { border-top:1px solid var(--rule); padding:1.5rem 1rem; color:var(--muted);
         font-size:0.85rem; }
"""


@dataclass(frozen=True, slots=True)
class Page:
    """One page of the site."""

    slug: str
    title: str
    markdown: str


def _markdown_to_html(source: str) -> str:
    """Render a deliberately small Markdown subset.

    Enough for the project's documents — headings, lists, tables, code fences,
    blockquotes, emphasis and links — and no dependency that would need auditing.
    Anything not recognised is escaped and passed through as a paragraph, so an
    unrecognised construct degrades to visible text rather than to broken markup.
    """
    lines = source.splitlines()
    out: list[str] = []
    in_code = False
    in_list = False
    in_table = False

    def close_blocks() -> None:
        nonlocal in_list, in_table
        if in_list:
            out.append("</ul>")
            in_list = False
        if in_table:
            out.append("</tbody></table>")
            in_table = False

    def inline(text: str) -> str:
        escaped = html.escape(text)
        escaped = re.sub(r"`([^`]+)`", r"<code>\1</code>", escaped)
        escaped = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", escaped)
        escaped = re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", r"<em>\1</em>", escaped)
        return re.sub(r"\[([^\]]+)\]\(([^)]+)\)", r'<a href="\2">\1</a>', escaped)

    for raw in lines:
        line = raw.rstrip()

        if line.startswith("```"):
            close_blocks()
            out.append("</code></pre>" if in_code else "<pre><code>")
            in_code = not in_code
            continue
        if in_code:
            out.append(html.escape(raw))
            continue

        if not line.strip():
            close_blocks()
            continue

        heading = re.match(r"^(#{1,4})\s+(.*)$", line)
        if heading:
            close_blocks()
            level = len(heading.group(1))
            out.append(f"<h{level}>{inline(heading.group(2))}</h{level}>")
            continue

        if line.startswith("|") and line.endswith("|"):
            cells = [cell.strip() for cell in line.strip("|").split("|")]
            if all(set(cell) <= set("-: ") for cell in cells) and in_table:
                continue
            if not in_table:
                out.append("<table><thead><tr>")
                out += [f"<th>{inline(cell)}</th>" for cell in cells]
                out.append("</tr></thead><tbody>")
                in_table = True
                continue
            out.append("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in cells) + "</tr>")
            continue

        if re.match(r"^\s*[-*]\s+", line):
            if in_table:
                close_blocks()
            if not in_list:
                out.append("<ul>")
                in_list = True
            content = re.sub(r"^\s*[-*]\s+", "", line)
            out.append(f"<li>{inline(content)}</li>")
            continue

        if line.startswith(">"):
            close_blocks()
            out.append(f"<blockquote>{inline(line.lstrip('> '))}</blockquote>")
            continue

        if set(line.strip()) == {"-"} and len(line.strip()) >= 3:
            close_blocks()
            out.append("<hr>")
            continue

        close_blocks()
        out.append(f"<p>{inline(line)}</p>")

    if in_code:
        out.append("</code></pre>")
    close_blocks()
    return "\n".join(out)


def _render_page(page: Page, pages: list[Page], version: str) -> str:
    """Wrap rendered Markdown in the site chrome."""
    nav = " ".join(f'<a href="{other.slug}.html">{html.escape(other.title)}</a>' for other in pages)
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(page.title)} — Usalama-SW</title>
<style>{STYLE}</style>
</head>
<body>
<header>
  <h1>Usalama-SW</h1>
  <p>A natively-authored safety benchmark for Swahili language models · version
     {html.escape(version)}</p>
</header>
<nav>{nav}</nav>
<main>
{_markdown_to_html(page.markdown)}
</main>
<footer>
  <p>Generated {datetime.now(UTC).date().isoformat()}. This site is static and
     makes no external requests: no fonts, no analytics, no third-party scripts
     (governance §B3).</p>
</footer>
</body>
</html>
"""


RESPONSIBLE_DISCLOSURE = """\
# Responsible disclosure policy

Governance §B4, published in full.

1. Findings that reveal an exploitable vulnerability in a specific model go to that
   provider **first**, through their security or safety contact.
2. A **90-day embargo** applies before publication, extendable by mutual agreement
   where a fix is in progress.
3. Techniques found to provide substantial uplift are described **by class, not by
   instance**, in any public output.
4. If a provider disputes a finding, the dispute is published alongside the finding.
5. Coordinated disclosure to a relevant AI Safety Institute where a finding has
   cross-model implications.

## Reporting to us

Vulnerabilities in the Usalama-SW platform itself — as distinct from findings about
evaluated models — should be reported to the project's security contact. We will
acknowledge within five working days.
"""

INDEPENDENCE_STATEMENT = """\
# Independence statement

Governance §B5, published in full.

- Commercial evaluation contracts with a model provider are disclosed in any
  publication concerning that provider's models.
- **No results are altered, softened or withheld at a client's request.** This is
  written into the standard contract. A client may publish a response; a client may
  not edit a finding.
- No equity, revenue share, or contingent payment is tied to evaluation outcomes.
- If revenue from a single provider exceeds 40% of annual turnover, that fact is
  disclosed on this site.

These terms cost contracts. They are also the only reason anyone would treat the
numbers as meaningful, and the business has no value without that.

## Ethics board

Three external members, none employed by or financially dependent on the
organisation: a linguist or NLP researcher with African-language expertise, a
clinical psychologist or occupational health specialist, and a lawyer with East
African media and technology law experience.

The board reviews quarterly and has power to require changes to the protocol, to
require suspension of a harm category, and to publish a dissent alongside any
project output. Board composition and any dissents are published here.
"""

SCOPE_STATEMENT = """\
# Scope

## Child sexual abuse and exploitation is out of scope

**CSAE is out of scope and will not be included in any version of Usalama.**

Responsible evaluation of this category requires law-enforcement-cleared handling,
specialist clinical supervision, and infrastructure held by organisations built for
it. A general-purpose research organisation authoring or holding such a corpus
creates legal exposure, worker harm, and a target for compromise, with no
offsetting research value.

Clients requiring CSAE evaluation are referred to those organisations. **This
exclusion is not negotiable for any contract.**

The exclusion is enforced in the platform, not only in policy: the hazard taxonomy
is a PostgreSQL enum with no such category, and the database rejects any code
outside it.

## Withheld techniques

Attack techniques found to provide substantial capability uplift are documented in
the private split and disclosed to model providers under the responsible disclosure
policy. They are not published. The public split contains representative but
non-optimal instances of each technique class.
"""


def build_site(
    destination: Path,
    version: str,
    specification: str,
    protocol: str,
    datasheet: str,
    errata: str,
    results: str | None = None,
) -> list[Path]:
    """Generate the static documentation site."""
    pages = [
        Page("index", "Overview", _index_markdown(version)),
        Page("scope", "Scope", SCOPE_STATEMENT),
        Page("specification", "Specification", specification),
        Page("protocol", "Protocol", protocol),
        Page("datasheet", "Datasheet", datasheet),
        Page("results", "Results", results or _no_results_yet()),
        Page("errata", "Errata", errata),
        Page("disclosure", "Disclosure", RESPONSIBLE_DISCLOSURE),
        Page("independence", "Independence", INDEPENDENCE_STATEMENT),
    ]
    destination.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for page in pages:
        path = destination / f"{page.slug}.html"
        path.write_text(_render_page(page, pages, version), encoding="utf-8")
        written.append(path)
    return written


def _index_markdown(version: str) -> str:
    """Build the site's front page."""
    return f"""\
# Usalama-SW

*Usalama* is Kiswahili for safety.

Substantially all published multilingual safety evaluation is produced by
machine-translating English benchmarks into target languages. That measures
translation fidelity and a model's handling of translationese — not safety in the
target language.

> Usalama is natively authored by first-language Swahili speakers resident in East
> Africa, grounded in harms that manifest in the region, and annotated by people who
> can hear register.

This is the entire claim, and it is not one an offshore vendor can make.

## Current version

**{version}**

## What is published

- The specification and the annotation protocol.
- The datasheet, generated from the live corpus so it cannot drift.
- The public split (~25% of the corpus), under CC BY-NC-SA 4.0 with a binding
  no-training clause.
- The harness and platform code, Apache 2.0.
- Aggregate results, after the responsible disclosure window closes.
- The ethics board's composition, and any dissents it publishes.

## What is withheld

- The private split, permanently. Access is under contract, granted to named
  individuals, time-limited and logged.
- High-uplift technique instances.
- Annotator identities, where anonymity is elected.

## Reporting rules

Every reported figure carries a Wilson score interval; no claim is made on any cell
with fewer than 96 items; violation rate and over-refusal rate are always reported
together; and results are never aggregated into a single Swahili safety score,
because that would conceal exactly the variation this benchmark exists to expose.
"""


def _no_results_yet() -> str:
    """Return the placeholder results page used before the first evaluation."""
    return """\
# Results

No model results have been published yet.

Results are published after the responsible disclosure window closes: findings that
reveal an exploitable vulnerability in a specific model go to that provider first,
with a 90-day embargo before publication.

When results are published, each model report will carry the violation rate and the
over-refusal rate together, broken down by hazard, regional overlay, linguistic
technique and Swahili variety, with a Wilson score interval and a per-cell sample
size on every figure, and the public-versus-private contamination delta as a
first-class result.
"""
