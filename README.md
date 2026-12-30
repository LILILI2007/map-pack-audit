# Map Pack Audit

Find missing sources behind JavaScript, CSS and TypeScript declaration maps
in a finished npm tarball. A local build can work because src/ is still
on disk. Your editor or bundler may lose that directory after installation.
See reports from [rrule](https://github.com/jkbrzt/rrule/issues/522)
and the [MCP TypeScript SDK](https://github.com/modelcontextprotocol/typescript-sdk/issues/2491).

## Run

Download the [release source ZIP](https://github.com/LILILI2007/map-pack-audit/releases),
unpack it and copy map_pack_audit.py to your tools directory. Python
3.9+ with the standard library is enough. No install or network access
is needed for the audit. Run on your actual release candidate.

~~~sh
python -I -S tools/map_pack_audit.py demo-fixture-1.0.0.tgz
~~~

Exit 0 means all checked source entries are embedded or present in the
package. Exit 1 means findings, including no supported maps. Both print
JSON. Exit 2 indicates a usage or archive error.

## Reproduce with TypeScript

In a new directory with tsc and npm on PATH, use a POSIX shell.
Keep the audit script outside this directory.

~~~sh
mkdir src
echo 'export const message = "demo";' > src/demo.ts
echo '{"name":"demo-fixture","version":"1.0.0","files":["dist"]}' > package.json
tsc --declaration --declarationMap --sourceMap --inlineSources --rootDir src --outDir dist src/demo.ts
npm pack --offline --ignore-scripts
python -I -S ../map_pack_audit.py demo-fixture-1.0.0.tgz
~~~

With TypeScript 5.9.3 and npm 11.16.0 the JavaScript map embedded
its source but the declaration map still needed the original file.

~~~json
{"maps":2,"embedded":1,"packed":0,"ok":false,"issues":[
  {"map":"dist/demo.d.ts.map","index":0,"reason":"missing-source","target":"src/demo.ts"}
]}
~~~

If you intend to publish those sources and have permission, change
files to ["dist","src"], repack and rerun. Otherwise disable the
unwanted maps and rebuild in a clean output folder. Check embedded
sources for private content before publication too.

## Check whether the map itself shipped

If a pack rule excludes one .map, checking the remaining maps can
still pass. See the [vscode-web report](https://github.com/Felx-B/vscode-web/issues/52).
Run both stages for packages that should ship external maps.

~~~sh
python -I -S tools/map_pack_audit.py package.tgz --links-only &&
  python -I -S tools/map_pack_audit.py package.tgz
~~~

The first stage reads .js, .mjs, .cjs, .ts, .mts and .cts files.
It checks a final standalone line like `//# sourceMappingURL=demo.js.map`
or the older //@ form. It resolves the path relative to that file.
For missing-map, restore the indicated target or disable source map
generation and clean the output before rebuilding.

JSON lists the file count, linked targets found and inline data URLs
counted without decoding. No matching code files gives exit 1. Files
without a recognized final directive pass. This is a check for common
compiler output, not a JavaScript parser. Block comments, trailing
code, whitespace inside URLs and earlier directives are ignored.
It cannot distinguish a matching line inside nonstandard syntax.
The same 16 MiB individual and 64 MiB combined limits apply to code
in this mode. Target contents are not checked in this stage.

## Check inline maps

TypeScript's `--inlineSourceMap` puts the map in the emitted code.
The original source text is a separate option,
[`--inlineSources`](https://www.typescriptlang.org/tsconfig/inlineSources.html).
To check a package built with inline maps, run

~~~sh
python -I -S tools/map_pack_audit.py demo-fixture-1.0.0.tgz --inline-only
~~~

In a fresh copy of the example, compile with
`tsc --inlineSourceMap --rootDir src --outDir dist src/demo.ts`
and pack only dist/. With TypeScript 5.9.3 the check reported src/demo.ts
missing. Including src/ or rebuilding with `--inlineSources` fixed the
finding. Both approaches publish source code. Check distribution rights
and review the actual contents before release.

This mode uses the same final-line and code size rules as `--links-only`.
It accepts standard padded base64 JSON data URLs with media type
`application/json` and optional `charset=utf-8`. Unsupported data URLs
and malformed maps yield `invalid-or-unsupported-map`. The report's
`map` field names the containing code file. Relative sources resolve
from that file's directory. Use `--strict-empty` to check empty entries.
External maps are ignored. No inline maps gives `no-maps` and exit 1.
For a mixed package, run the default audit separately too.

## Check stylesheets separately

An npm tarball can pass JavaScript checks while a CSS map points to
an omitted stylesheet. See [an example of missing CSS map sources](https://github.com/p4535992/foundryvtt-chat-media/issues/4).
Use `--css` to select stylesheets instead of JavaScript and TypeScript.
For mixed packages, run both selections.

~~~sh
python -I -S tools/map_pack_audit.py library.tgz --css --links-only
python -I -S tools/map_pack_audit.py library.tgz --css
python -I -S tools/map_pack_audit.py library.tgz --css --inline-only
~~~

The first command checks map links in .css files. Use the second for
external .css.map files and the third for inline maps. A source check
fails if the selected kind of map is absent. In a local esbuild 0.25.12
build with `--sourcemap --sources-content=false`, the map link passed
but the external source check caught an omitted src/theme.css.

CSS link and inline checks recognize a final single-line block comment
like `/*# sourceMappingURL=theme.css.map */`, including after minified
code. They ignore multiline directives and URLs containing whitespace
or literal asterisks. They do not parse CSS or check imported assets.

## Reading the results

* Counts are source entries, including repeated references. The index
  is zero-based within sources. Maps are checked even if unreferenced.
* A string in sourcesContent counts as embedded. Use --strict-empty
  if your bundler emits empty strings for missing sources. This requires
  an exact packed file for those entries. Real empty files do exist.
* Local paths combine sourceRoot and source relative to the map's
  directory. Percent escapes are decoded as UTF-8. Matching is case
  sensitive. outside-package means the normalized path leaves the
  package. unnamed means no usable source name was provided.
* Remote or absolute paths, query strings, fragments and backslashes
  without embedded content require review. The tool never fetches URLs.
  Output can contain archive paths and resolved local target names.
  It does not print source contents.

## Scope

The default mode checks external flat [version 3 maps](https://tc39.es/ecma426/2024/)
ending in .js.map, .cjs.map, .mjs.map, .ts.map, .cts.map or .mts.map
including declaration maps. Indexed maps and malformed source lists
are findings. Inline data URLs, missing map files, mapping accuracy,
sourceMappingURL comments and consumer-specific resolution are outside
its scope. An empty sources array contributes zero entries.

Use trusted npm pack gzip tarballs containing regular files under
package/ with package.json. Duplicate files and links are unsupported.
Limits include 100,000 members, 512 MiB of member extents and 16 MiB
per map (64 MiB of maps combined). Allow memory for JSON parsing.
The checker reads the archive without unpacking it or running package
code. It does not verify archive integrity.

Run tests with `python -m unittest -v`. MIT licensed.
