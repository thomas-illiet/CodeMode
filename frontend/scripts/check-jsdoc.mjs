import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const sourceRoot = fileURLToPath(new URL("../src/", import.meta.url));
const rejectedDescriptions = [
  /\b(?:applies apply|removes remove|closes close|creates create|clears clear)\b/i,
  /\b(?:handles use|opens or updates|moves or updates)\b/i,
  /\bcomputed .+ value\b/i,
  /\bapi API\b/,
  /\bin the .+ workflow\b/i,
];

/** Recursively returns handwritten TypeScript and Vue source files beneath a directory. */
function sourceFiles(directory) {
  return fs.readdirSync(directory, { withFileTypes: true }).flatMap((entry) => {
    const target = path.join(directory, entry.name);
    if (entry.isDirectory()) return sourceFiles(target);
    return /\.(?:ts|vue)$/.test(entry.name) && entry.name !== "schema.ts" ? [target] : [];
  });
}

const failures = [];
for (const file of sourceFiles(sourceRoot)) {
  const lines = fs.readFileSync(file, "utf8").split("\n");
  lines.forEach((line, index) => {
    if (line.includes("/**") && rejectedDescriptions.some((pattern) => pattern.test(line))) {
      failures.push(`${path.relative(sourceRoot, file)}:${index + 1}: ${line.trim()}`);
    }
  });
}

if (failures.length) {
  console.error(`Tautological JSDoc descriptions are not allowed:\n${failures.join("\n")}`);
  process.exitCode = 1;
}
