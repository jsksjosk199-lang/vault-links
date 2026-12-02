# Vault Links

Find new broken or ambiguous wikilinks after moving, renaming, or merging notes in an Obsidian vault. Point it at the current vault and, optionally, an older checkout. The report includes the source path and line for each link and lists matching paths when a target is ambiguous.

## Try it

Requires Python 3.10+ with no third-party runtime packages.

```sh
python vault_links.py examples/current --baseline examples/previous
```

```text
Index.md:4: AMBIGUOUS_TARGET [[Reference]] -> Guides/Reference.md, Notes/Reference.md
Index.md:5: MISSING_HEADING [[Roadmap#Archive]] -> Roadmap.md
Index.md:7: BARE_ALIAS [[Plan]] -> Roadmap.md
3 finding(s), 1 pre-existing finding(s) filtered out.
```

Use your own directories for the same check:

```sh
python vault_links.py path/to/vault --format json
python vault_links.py path/to/current --baseline path/to/previous --exclude 'Archive/*'
```

Install locally with `python -m pip install .`, then run `vault-links path/to/vault`.

## How links are checked

- Short names with multiple matches are flagged. Use a folder-qualified path to choose a note. A path beginning with `./` or `../` is relative to the source file, and `/` anchors it at the vault root.
- The destination of `[[Note|Display name]]` is `Note`. When a bare alias has one match, use the candidate as the destination and the alias as its display text, for example `[[Note|Alias]]`.
- The checker recognizes ATX and Setext headings, nested heading references, block IDs, and file attachments. It checks anchors inside Markdown notes.
- A baseline filters out the same number of findings with matching source paths, targets, and diagnostic codes, even if line numbers changed. A source note rename can appear as a new finding.
- Exclusion globs match vault-relative paths and can span `/`. Dot paths and symlinks are skipped. Notes are read locally as UTF-8 and kept unchanged.

The checker audits wikilinks and wiki embeds. It uses portable path diagnostics. It treats names case-insensitively and flags ambiguous short names even when a specific Obsidian installation would choose one of them. It reads common plain YAML alias lists, including simple inline lists, and handles ordinary code fences, inline code, and comments. It does not load plugins, resolve Markdown inline links, or reproduce Obsidian's complete parser.

Exit status is **0** for no reported findings, **1** for findings, and **2** for an input error. Treat reports as vault data because they include paths and link targets.

## Development

```sh
python -m unittest discover -s tests -v
```
