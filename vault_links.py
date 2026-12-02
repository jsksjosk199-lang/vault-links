"""Audit Obsidian wikilinks and optionally show only new problems."""

import argparse
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from fnmatch import fnmatchcase
import json
from pathlib import Path, PurePosixPath
import os
import posixpath
import re
import stat
import sys
import unicodedata


VERSION = "0.1.0"
FENCE = re.compile(r"^ {0,3}(\x60{3,}|~{3,})(.*)$")
ATX = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.+?)\s*$")
SETEXT = re.compile(r"^ {0,3}(=+|-+)[ \t]*$")
WIKILINK = re.compile(r"(?<!\\)\[\[([^\[\]\n]+?)\]\]")
BLOCK_ID = re.compile(r"(?:^|\s)\^([a-zA-Z0-9-]+)\s*$")
INLINE_CODE = re.compile(r"(?<!\x60)(\x60+)(?!\x60).*?(?<!\x60)\1(?!\x60)")
COMMENT_TOKENS = {"%%": "%%", "<!--": "-->"}
YAML_ALIAS = re.compile(r"^(aliases|alias):[ \t]*(.*)$")
YAML_ITEM = re.compile(r"^[ \t]*-[ \t]+(.+)$")
FLOW_ITEMS = re.compile(r'''[ \t]*("(?:\\.|[^"\\])*"|'(?:''|[^'])*'|[^,'"\s][^,]*?)[ \t]*(?:,|$)''')


@dataclass(frozen=True)
class Finding:
    source: str
    line: int
    target: str
    code: str
    candidates: tuple = ()

    def fingerprint(self):
        return self.source, norm(self.target), self.code


@dataclass
class Note:
    aliases: set
    headings: set
    blocks: set
    links: list


def norm(value):
    return unicodedata.normalize("NFC", value.strip()).casefold()


def yaml_scalar(raw):
    value = raw.strip()
    if len(value) >= 2 and value.startswith("'") and value.endswith("'"):
        return value[1:-1].replace("''", "'")
    if len(value) >= 2 and value.startswith('"') and value.endswith('"'):
        try:
            return json.loads(value)
        except ValueError:
            return value[1:-1]
    return re.split(r"[ \t]+#", value, maxsplit=1)[0].strip()


def frontmatter(lines):
    if not lines or lines[0].strip() != "---":
        return 0, set()
    end = next((index for index, line in enumerate(lines[1:], 1) if line.strip() == "---"), None)
    if end is None:
        return 0, set()

    aliases = set()
    within_aliases = False
    for line in lines[1:end]:
        alias = YAML_ALIAS.fullmatch(line)
        if alias:
            raw = alias[2].strip()
            within_aliases = not raw
            if raw.startswith("[") and raw.endswith("]"):
                aliases.update(yaml_scalar(item[1]) for item in FLOW_ITEMS.finditer(raw[1:-1]))
            elif raw:
                aliases.add(yaml_scalar(raw))
        elif within_aliases and (item := YAML_ITEM.fullmatch(line)):
            aliases.add(yaml_scalar(item[1]))
        elif line.strip() and not line.lstrip().startswith("#"):
            within_aliases = False
    return end + 1, {norm(alias) for alias in aliases if alias}


def body_lines(lines, start):
    fence = None
    comment_end = None
    for number, original in enumerate(lines[start:], start + 1):
        if fence is not None:
            match = FENCE.fullmatch(original)
            if match and match[1][0] == fence[0] and len(match[1]) >= len(fence) and not match[2].strip():
                fence = None
            yield number, ""
            continue
        if comment_end is None:
            match = FENCE.fullmatch(original)
            if match and (match[1].startswith("~") or "\x60" not in match[2]):
                fence = match[1]
                yield number, ""
                continue

        line = INLINE_CODE.sub(lambda match: " " * len(match[0]), original)
        visible = []
        while line:
            if comment_end is not None:
                index = line.find(comment_end)
                if index < 0:
                    break
                line = line[index + len(comment_end):]
                comment_end = None
                continue
            match = re.search(r"%%|<!--", line)
            if not match:
                visible.append(line)
                break
            visible.append(line[:match.start()])
            line = line[match.end():]
            comment_end = COMMENT_TOKENS[match[0]]
        yield number, " ".join(visible)


def parse_note(text):
    lines = text.splitlines()
    start, aliases = frontmatter(lines)
    headings = set()
    stack = []
    blocks = set()
    links = []
    previous = ""
    for number, line in body_lines(lines, start):
        heading = ATX.fullmatch(line)
        title = None
        if heading:
            level = len(heading[1])
            title = re.sub(r"[ \t]+#+$", "", heading[2])
        elif previous and SETEXT.fullmatch(line) and not ATX.fullmatch(previous):
            level = 1 if line.strip().startswith("=") else 2
            title = previous
        if title:
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, norm(title)))
            chain = tuple(item[1] for item in stack)
            headings.update(chain[index:] for index in range(len(chain)))
        if block := BLOCK_ID.search(line):
            blocks.add(norm(block[1]))
        for match in WIKILINK.finditer(line):
            target = re.split(r"\\?\|", match[1], maxsplit=1)[0].strip()
            if target:
                links.append((number, target))
        previous = line.strip()
    return Note(aliases, headings, blocks, links)


def short_keys(path):
    for index in range(len(path.parts)):
        yield norm(PurePosixPath(*path.parts[index:]).as_posix())


def add_path(index, path):
    target = PurePosixPath(path)
    for form in (target, target.with_suffix("")) if target.suffix.lower() == ".md" else (target,):
        for key in short_keys(form):
            index[key].add(path)


def report_walk_error(error):
    raise error


def read_vault(root, excludes):
    if not root.is_dir():
        raise ValueError(f"vault directory does not exist: {root}")
    notes = {}
    entries = defaultdict(set)
    aliases = defaultdict(set)
    for folder, directories, filenames in os.walk(root, onerror=report_walk_error):
        directories[:] = [name for name in directories if not name.startswith(".")
                          and (os.name != "nt" or getattr(Path(folder, name).lstat(), "st_reparse_tag", None)
                               != stat.IO_REPARSE_TAG_MOUNT_POINT)]
        for filename in filenames:
            path = Path(folder, filename)
            if path.is_symlink() or not path.is_file():
                continue
            relative = path.relative_to(root).as_posix()
            if filename.startswith(".") or any(fnmatchcase(relative, pattern) for pattern in excludes):
                continue
            add_path(entries, relative)
            if path.suffix.lower() == ".md":
                note = parse_note(path.read_text(encoding="utf-8-sig"))
                notes[relative] = note
                for alias in note.aliases:
                    aliases[alias].add(relative)
    return notes, entries, aliases


def target_paths(source, name, entries):
    if not name:
        return [source]

    relative = name.startswith(("./", "../"))
    rooted = name.startswith("/")
    if relative:
        name = posixpath.join(posixpath.dirname(source), name)
    name = posixpath.normpath(name).lstrip("/")
    if name.startswith("../") or name == "..":
        return []

    indexed = sorted(entries.get(norm(name), []))
    if relative or rooted or "/" in name:
        exact = [path for path in indexed
                 if norm(path) == norm(name)
                 or (path.lower().endswith(".md") and norm(path[:-3]) == norm(name))]
        if exact or relative or rooted:
            return exact
    return indexed


def scan(root, excludes):
    notes, entries, aliases = read_vault(root, excludes)
    for source, note in sorted(notes.items()):
        for line, target in note.links:
            name, has_anchor, anchor = target.partition("#")
            name = name.strip()
            candidates = target_paths(source, name, entries)
            if not candidates:
                alternate = sorted(aliases.get(norm(name), []))
                if len(alternate) > 1:
                    yield Finding(source, line, target, "AMBIGUOUS_ALIAS", tuple(alternate))
                elif alternate:
                    yield Finding(source, line, target, "BARE_ALIAS", tuple(alternate))
                else:
                    yield Finding(source, line, target, "MISSING_TARGET")
            elif len(candidates) > 1:
                yield Finding(source, line, target, "AMBIGUOUS_TARGET", tuple(candidates))
            elif has_anchor and anchor.strip() and candidates[0] in notes:
                destination = notes[candidates[0]]
                if anchor.startswith("^"):
                    if norm(anchor[1:]) not in destination.blocks:
                        yield Finding(source, line, target, "MISSING_BLOCK", tuple(candidates))
                elif tuple(norm(part) for part in anchor.split("#")) not in destination.headings:
                    yield Finding(source, line, target, "MISSING_HEADING", tuple(candidates))


def new_findings(findings, baseline):
    remaining = Counter(item.fingerprint() for item in baseline)
    for item in findings:
        key = item.fingerprint()
        if remaining[key]:
            remaining[key] -= 1
        else:
            yield item


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("vault", type=Path, help="root directory of the current vault")
    parser.add_argument("--baseline", type=Path, help="only report new problems since this older vault directory")
    parser.add_argument("--exclude", action="append", default=[], metavar="GLOB",
                        help="omit repository-relative paths matching this glob, repeatable")
    parser.add_argument("--format", choices=("text", "json"), default="text")
    parser.add_argument("--version", action="version", version=f"%(prog)s {VERSION}")
    args = parser.parse_args(argv)
    try:
        findings = list(scan(args.vault, args.exclude))
        selected = (list(new_findings(findings, scan(args.baseline, args.exclude)))
                    if args.baseline is not None else findings)
    except (OSError, UnicodeError, ValueError) as error:
        print(f"vault-links: {error}", file=sys.stderr)
        return 2

    pre_existing = len(findings) - len(selected)
    if args.format == "json":
        print(json.dumps({"format_version": 1, "pre_existing_count": pre_existing,
                          "findings": [asdict(finding) for finding in selected]}, indent=2))
    else:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8")
        for finding in selected:
            suggestions = f" -> {', '.join(finding.candidates)}" if finding.candidates else ""
            print(f"{finding.source}:{finding.line}: {finding.code} [[{finding.target}]]{suggestions}")
        print(f"{len(selected)} finding(s), {pre_existing} pre-existing finding(s) filtered out.")
    return int(bool(selected))


if __name__ == "__main__":
    raise SystemExit(main())
