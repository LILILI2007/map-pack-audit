"""Check JS, TypeScript and CSS source maps in an npm pack tarball."""
import argparse
import base64
import json
import posixpath
import re
import sys
import tarfile
from urllib.parse import unquote
import zlib

SUFFIXES = (".js.map", ".mjs.map", ".cjs.map", ".ts.map", ".mts.map", ".cts.map")
LIMIT = 16 * 1024 * 1024
CODE = (".js", ".cjs", ".mjs", ".ts", ".cts", ".mts")
DIRECTIVE = re.compile(rb"//[#@][ \t]*sourceMappingURL=([^\s]+)")
CSS_DIRECTIVE = re.compile(rb"/\*[#@][ \t]*sourceMappingURL=([^\s*]+)[ \t]*\*/$")


def inventory(filename, links_only=False, css=False):
    suffixes = CODE if links_only else SUFFIXES
    if css:
        suffixes = (".css",) if links_only else (".css.map",)
    files, selected = set(), {}
    size = 0
    with tarfile.open(filename, "r|gz") as archive:
        for i, item in enumerate(archive):
            if i >= 100000 or item.offset_data + item.size > 512 * 1024 * 1024:
                raise ValueError("archive exceeds limits")
            name = item.name
            if item.isdir():
                continue
            if (not item.isfile() or not name.startswith("package/") or "\\" in name
                    or any(part in ("", ".", "..") for part in name.split("/"))):
                raise ValueError("expected regular files under package/")
            path = name[8:]
            if path in files:
                raise ValueError("duplicate member")
            files.add(path)
            if path.endswith(suffixes):
                size += item.size
                if item.size > LIMIT or size > LIMIT * 4:
                    raise ValueError("size limit")
                with archive.extractfile(item) as stream:
                    selected[path] = stream.read()
    if "package.json" not in files:
        raise ValueError("missing package.json")
    return files, selected


def resolve(path, root, source):
    if not source:
        return "unnamed", None
    for part in (root, source):
        if (part.startswith("/") or re.match(r"^[a-zA-Z][\w+.-]*:", part)
                or any(c in part for c in "\\?#") or re.search(r"%(?![a-fA-F0-9]{2})", part)):
            return "nonlocal-or-unsupported", None
    try:
        decoded = [unquote(p, errors="strict") for p in (root, source)]
    except UnicodeError:
        return "invalid-encoding", None
    if any("\0" in p or "\\" in p or p.startswith("/") for p in decoded):
        return "nonlocal-or-unsupported", None
    target = posixpath.normpath(posixpath.join(posixpath.dirname(path), *decoded))
    if target == ".." or target.startswith("../"):
        return "outside-package", None
    return None, target


def entries(raw):
    data = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(data, dict) or data.get("version") != 3 or "sections" in data:
        raise ValueError
    sources = data.get("sources")
    contents = data.get("sourcesContent")
    root = data.get("sourceRoot")
    if not isinstance(sources, list) or (root is not None and not isinstance(root, str)):
        raise ValueError
    if contents is None:
        contents = []
    if not isinstance(contents, list) or len(contents) > len(sources):
        raise ValueError
    if any(x is not None and not isinstance(x, str) for seq in (sources, contents) for x in seq):
        raise ValueError
    return root or "", sources, contents


def directives(code):
    for path, raw in sorted(code.items()):
        line = raw.rstrip().replace(b"\r", b"\n").rsplit(b"\n", 1)[-1].strip()
        match = CSS_DIRECTIVE.search(line) if path.endswith(".css") else DIRECTIVE.fullmatch(line)
        if match:
            yield path, match[1]


def inline_bytes(url):
    header, sep, payload = url.partition(b",")
    if not sep or header.lower() not in (
            b"data:application/json;base64", b"data:application/json;charset=utf-8;base64"):
        raise ValueError
    raw = base64.b64decode(payload, validate=True)
    if base64.b64encode(raw) != payload:
        raise ValueError
    return raw


def check_links(filename, css=False):
    files, code = inventory(filename, links_only=True, css=css)
    issues = []
    inline = linked = 0
    if not code:
        issues.append(dict(reason="no-code"))
    for path, url in directives(code):
        if url[:5].lower() == b"data:":
            inline += 1
            continue
        try:
            reason, target = resolve(path, "", url.decode("utf-8"))
        except UnicodeError:
            reason, target = "invalid-encoding", None
        if not reason and target in files:
            linked += 1
            continue
        issue = dict(file=path, reason=reason or "missing-map")
        if target is not None:
            issue["target"] = target
        issues.append(issue)
    return dict(files=len(code), inline=inline, linked=linked, issues=issues, ok=not issues)


def audit(filename, strict_empty=False, inline_only=False, css=False):
    files, selected = inventory(filename, links_only=inline_only, css=css)
    if inline_only:
        maps = {path: url for path, url in directives(selected) if url[:5].lower() == b"data:"}
    else:
        maps = selected
    issues = []
    embedded = packed = 0
    if not maps:
        issues.append(dict(reason="no-maps"))
    for path, raw in sorted(maps.items()):
        try:
            root, sources, contents = entries(inline_bytes(raw) if inline_only else raw)
        except (ValueError, RecursionError):
            issues.append(dict(map=path, reason="invalid-or-unsupported-map"))
            continue
        for i, source in enumerate(sources):
            text = contents[i] if i < len(contents) else None
            if text is not None and (text or not strict_empty):
                embedded += 1
                continue
            reason, target = resolve(path, root, source)
            if not reason and target in files:
                packed += 1
                continue
            issue = dict(map=path, index=i, reason=reason or "missing-source")
            if target is not None:
                issue["target"] = target
            issues.append(issue)
    return dict(maps=len(maps), embedded=embedded, packed=packed, issues=issues, ok=not issues)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tarball")
    parser.add_argument("--css", action="store_true",
                        help="select CSS files and maps instead of JS and TypeScript")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--links-only", action="store_true",
                      help="check final sourceMappingURL line targets instead of source lists")
    mode.add_argument("--inline-only", action="store_true",
                      help="check sources in final inline base64 JSON maps only")
    parser.add_argument("--strict-empty", action="store_true",
                        help="require a packed source for empty embedded strings")
    args = parser.parse_args(argv)
    if args.links_only and args.strict_empty:
        parser.error("--strict-empty cannot be used with --links-only")
    try:
        report = (check_links(args.tarball, args.css) if args.links_only else
                  audit(args.tarball, args.strict_empty, args.inline_only, args.css))
    except (OSError, EOFError, tarfile.TarError, ValueError, zlib.error, OverflowError):
        print("Cannot read npm tarball. Check layout, format and size limits.", file=sys.stderr)
        return 2
    print(json.dumps(report, sort_keys=True))
    return int(not report["ok"])


if __name__ == "__main__":
    sys.exit(main())
