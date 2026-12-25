// ECMA-262 equivalence of the JSON Schema's patterns (CI only).
//
// JSON Schema names the ECMA-262 regular-expression dialect. This script
// proves that a rewrite of the schema's `pattern` values left the language
// an ECMA-262 validator accepts unchanged: every pattern of the v1.4.0
// schema (the oracle, pinned by sha256) and the pattern at the same location
// in the schema under test are compiled with `new RegExp(p)` and
// `new RegExp(p, "u")` and must give the same verdict on every corpus string.
//
// Usage:
//   git show v1.4.0:schemas/forgeproof-rpack-1.schema.json > OLD
//   node stress/ecma_patterns.js OLD schemas/forgeproof-rpack-1.schema.json
//
// Exit code: 0 when every verdict is identical; 1 on any mismatch, on a
// pattern added or removed, or when the corpus does not both match and fail
// some pattern; 2 when the arguments are wrong or OLD is not the pinned
// schema. Node built-ins only.
"use strict";

const crypto = require("crypto");
const fs = require("fs");

const ORACLE_SHA256 =
  "12157ddf916b6fea416b2e0855d5aa315b5eac51911609f6f6d23e54bc9100e2";

const HEX = "0123456789abcdef".repeat(4);
const KEY =
  "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIEZvcmdlUHJvb2ZFY21hQ29ycHVzS2V5";
const ARMOR =
  "-----BEGIN SSH SIGNATURE-----\nU1NIU0lHAAAAAQ==\nAAAA\n" +
  "-----END SSH SIGNATURE-----";

// Valid values of the five patterned members, near misses, and the empty
// string. Every pattern is run over the whole corpus.
const BASES = [
  "",
  "1.0.0", "1.1.0", "1.01.0", "2.0.0", "1.0",
  HEX, HEX.toUpperCase(), HEX.slice(1),
  "QUJD", "QUI=", "QQ==", "QQ===",
  KEY, KEY + " ", KEY + " forgeproof@example", KEY + " two words",
  "ssh-rsa AAAA",
  ARMOR, ARMOR.replace("\n", ""),
];
// LF, CR, U+2028 and U+2029 are the four ECMA-262 line terminators.
const SUFFIXES = ["", "\n", "\r", "\u2028", "\u2029", "\r\n", "\n\n"];
// Inside the public_key comment: the line terminators, a character outside
// the BMP, and a lone surrogate (`.` and a negated class must agree on both
// with and without the `u` flag).
const IN_COMMENT = ["\r", "\n", "\u2028", "\u2029", "\u{1F600}", "\uD83D"];

function corpus() {
  const strings = [];
  for (const base of BASES) {
    for (const suffix of SUFFIXES) strings.push(base + suffix);
  }
  for (const inside of IN_COMMENT) strings.push(KEY + " a" + inside + "b");
  return strings;
}

function patterns(node, path, found) {
  if (node === null || typeof node !== "object") return found;
  if (!Array.isArray(node) && typeof node.pattern === "string") {
    found[path + "/pattern"] = node.pattern;
  }
  for (const key of Object.keys(node)) {
    patterns(node[key], path + "/" + key, found);
  }
  return found;
}

function show(value) {
  return JSON.stringify(value).replace(/[\u007f-\uffff]/g, (c) =>
    "\\u" + ("000" + c.charCodeAt(0).toString(16)).slice(-4));
}

function main() {
  const args = process.argv.slice(2);
  if (args.length !== 2) {
    console.error("usage: node stress/ecma_patterns.js OLD_SCHEMA NEW_SCHEMA");
    return 2;
  }
  const oldBytes = fs.readFileSync(args[0]);
  const oldSha = crypto.createHash("sha256").update(oldBytes).digest("hex");
  if (oldSha !== ORACLE_SHA256) {
    console.error("refusing to run: OLD_SCHEMA is not the v1.4.0 schema\n" +
      "  expected sha256 " + ORACLE_SHA256 + "\n" +
      "  got             " + oldSha);
    return 2;
  }
  const oldPatterns = patterns(JSON.parse(oldBytes.toString("utf8")), "", {});
  const newPatterns = patterns(
    JSON.parse(fs.readFileSync(args[1], "utf8")), "", {});
  const strings = corpus();
  let failures = 0;

  for (const where of Object.keys(newPatterns)) {
    if (!(where in oldPatterns)) {
      failures += 1;
      console.log("FAIL " + where + ": not in the v1.4.0 schema");
    }
  }
  for (const where of Object.keys(oldPatterns)) {
    if (!(where in newPatterns)) {
      failures += 1;
      console.log("FAIL " + where + ": gone from the schema under test");
      continue;
    }
    console.log(where);
    console.log("  old " + show(oldPatterns[where]));
    console.log("  new " + show(newPatterns[where]));
    for (const flags of ["", "u"]) {
      const oldRe = new RegExp(oldPatterns[where], flags);
      const newRe = new RegExp(newPatterns[where], flags);
      const differing = [];
      let matched = 0;
      for (const s of strings) {
        const verdict = oldRe.test(s);
        matched += verdict;
        if (newRe.test(s) !== verdict) differing.push([s, verdict]);
      }
      const vacuous = matched === 0 || matched === strings.length;
      failures += differing.length + vacuous;
      console.log("  " + (differing.length || vacuous ? "FAIL" : "ok  ") +
        " flags " + show(flags) + ": old matches " + matched + " of " +
        strings.length + ", " + differing.length + " verdicts differ");
      if (vacuous) console.log("       the corpus does not exercise it");
      for (const [s, verdict] of differing) {
        console.log("       " + show(s) + ": old " + verdict + ", new " +
          !verdict);
      }
    }
  }

  console.log(Object.keys(oldPatterns).length + " patterns, " +
    strings.length + " corpus strings, flags \"\" and \"u\", " + failures +
    " failures (node " + process.version + ")");
  return failures ? 1 : 0;
}

process.exit(main());
