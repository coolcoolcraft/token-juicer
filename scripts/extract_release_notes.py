"""Extract version-specific release notes from CHANGELOG.md for GitHub Releases."""

from __future__ import annotations

import argparse
import re
from pathlib import Path

HEADING_RE = re.compile(r"^##\s+\[?v?([0-9]+\.[0-9]+\.[0-9]+[^\s\]]*)\]?(?:\s.*)?$")


def extract_notes(changelog_text: str, tag: str) -> str:
    """Return the Markdown body under the section matching `tag`, or empty string."""
    target = tag.strip().lstrip("vV")
    if not target:
        return ""

    lines = changelog_text.splitlines()
    collecting = False
    collected: list[str] = []

    for line in lines:
        m = HEADING_RE.match(line.strip())
        if m:
            if collecting:
                break
            if m.group(1) == target:
                collecting = True
            continue
        if collecting:
            collected.append(line)

    body = "\n".join(collected).strip()
    if not body:
        return ""

    display_tag = tag.strip()
    if not display_tag.startswith(("v", "V")):
        display_tag = f"v{display_tag}"
    return f"## {display_tag} 更新内容\n\n{body}\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Extract release notes for a tag from CHANGELOG.md.")
    parser.add_argument("--tag", required=True, help="Git tag name, e.g. v0.2.8")
    parser.add_argument("--changelog", default="CHANGELOG.md", help="Path to CHANGELOG.md")
    parser.add_argument("--output", default="release_notes.md", help="Path to write extracted notes")
    parser.add_argument("--github-output", default="", help="Optional $GITHUB_OUTPUT file path")
    args = parser.parse_args()

    changelog_path = Path(args.changelog)
    output_path = Path(args.output)
    notes = ""
    if changelog_path.is_file():
        notes = extract_notes(changelog_path.read_text(encoding="utf-8"), args.tag)

    has_notes = bool(notes)
    if has_notes:
        output_path.write_text(notes, encoding="utf-8")
    elif output_path.exists():
        output_path.unlink()

    if args.github_output:
        with Path(args.github_output).open("a", encoding="utf-8") as fh:
            fh.write(f"has_notes={'true' if has_notes else 'false'}\n")

    print(f"tag={args.tag} has_notes={has_notes}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
